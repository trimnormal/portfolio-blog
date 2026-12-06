# One distribution for apex + www. Built to fit the CloudFront flat-rate Free plan:
# managed cache/origin-request policies only, OAC, no ForwardedValues, WAF attached,
# security headers set in a CloudFront Function (custom response-header policies are not on Free).

data "aws_cloudfront_cache_policy" "caching_optimized" {
  name = "Managed-CachingOptimized"
}

data "aws_cloudfront_cache_policy" "caching_disabled" {
  name = "Managed-CachingDisabled"
}

# Forwards cookies, query strings and headers (except Host) to API Gateway.
data "aws_cloudfront_origin_request_policy" "all_viewer_except_host" {
  name = "Managed-AllViewerExceptHostHeader"
}

resource "aws_cloudfront_origin_access_control" "site" {
  name                              = "${var.domain_name}-site"
  description                       = "OAC for the private site bucket"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_function" "viewer_request" {
  name    = "site-viewer-request"
  runtime = "cloudfront-js-2.0"
  comment = "www -> apex redirect, directory index rewrite"
  publish = true
  code = templatefile("${path.module}/cf-functions/viewer-request.js", {
    domain = var.domain_name
  })
}

resource "aws_cloudfront_function" "viewer_response" {
  name    = "site-viewer-response"
  runtime = "cloudfront-js-2.0"
  comment = "Security headers"
  publish = true
  code = templatefile("${path.module}/cf-functions/viewer-response.js", {
    domain         = var.domain_name
    region         = "us-east-1"
    uploads_origin = local.uploads_origin
  })
}

resource "aws_cloudfront_function" "app_gate" {
  name    = "app-gate"
  runtime = "cloudfront-js-2.0"
  comment = "Require a valid session cookie for /app/*"
  publish = true
  code = templatefile("${path.module}/cf-functions/app-gate.js", {
    session_key = random_password.session_key.result
  })
}

resource "aws_cloudfront_distribution" "site" {
  #checkov:skip=CKV_AWS_86:Access logging is available on the paid flat-rate tiers only; not needed here.
  #checkov:skip=CKV_AWS_310:Origin failover not needed for a static site.
  #checkov:skip=CKV2_AWS_32:Security headers are set by the viewer-response CloudFront Function.
  #checkov:skip=CKV2_AWS_47:WAF is attached; Log4j rules are covered by KnownBadInputs.
  enabled             = true
  is_ipv6_enabled     = true
  http_version        = "http2and3"
  comment             = var.domain_name
  default_root_object = "index.html"
  aliases             = [var.domain_name, "www.${var.domain_name}"]
  web_acl_id          = aws_wafv2_web_acl.site.arn

  origin {
    origin_id                = "site-s3"
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  origin {
    origin_id   = "family-api"
    domain_name = replace(aws_apigatewayv2_api.api.api_endpoint, "https://", "")

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }

    # Lets the API reject anything that didn't come through CloudFront (and WAF).
    custom_header {
      name  = "X-Origin-Verify"
      value = random_password.origin_verify.result
    }
  }

  # Private API: never cached, every request goes to the Lambda.
  ordered_cache_behavior {
    path_pattern             = "/api/*"
    target_origin_id         = "family-api"
    viewer_protocol_policy   = "https-only"
    allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods           = ["GET", "HEAD"]
    cache_policy_id          = data.aws_cloudfront_cache_policy.caching_disabled.id
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.all_viewer_except_host.id
    compress                 = true

    function_association {
      event_type   = "viewer-response"
      function_arn = aws_cloudfront_function.viewer_response.arn
    }
  }

  # Private app pages: static files from S3, but only with a valid session cookie.
  ordered_cache_behavior {
    path_pattern           = "/app/*"
    target_origin_id       = "site-s3"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    cache_policy_id        = data.aws_cloudfront_cache_policy.caching_optimized.id
    compress               = true

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.app_gate.arn
    }
    function_association {
      event_type   = "viewer-response"
      function_arn = aws_cloudfront_function.viewer_response.arn
    }
  }

  default_cache_behavior {
    target_origin_id       = "site-s3"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    cache_policy_id        = data.aws_cloudfront_cache_policy.caching_optimized.id
    compress               = true

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.viewer_request.arn
    }
    function_association {
      event_type   = "viewer-response"
      function_arn = aws_cloudfront_function.viewer_response.arn
    }
  }

  # Distribution-wide (applies to /api/* too), so the API avoids 404 for anything the
  # client needs to read. No 403 mapping: the API's 403s must reach the browser as JSON.
  custom_error_response {
    error_code            = 404
    response_code         = 404
    response_page_path    = "/404.html"
    error_caching_min_ttl = 60
  }


  # Built-in geo restriction: free on the Free plan, no WAF rule slot, and it runs before WAF
  # and the CloudFront Functions. Blocked viewers get CloudFront's own 403 (ADR 0018).
  restrictions {
    geo_restriction {
      restriction_type = "blacklist"
      locations        = var.geo_blocked_countries
    }
  }

  viewer_certificate {
    acm_certificate_arn      = aws_acm_certificate.cert.arn
    ssl_support_method       = "sni-only"
    minimum_protocol_version = "TLSv1.3_2025" # TLS 1.3 only: every connection gets post-quantum-capable key exchange
  }
}
