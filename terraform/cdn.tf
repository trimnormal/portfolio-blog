# One distribution for apex + www. Built to fit the CloudFront flat-rate Free plan:
# managed cache/origin-request policies only, OAC, no ForwardedValues, WAF attached,
# security headers set in a CloudFront Function (custom response-header policies are not on Free).

data "aws_cloudfront_cache_policy" "caching_optimized" {
  name = "Managed-CachingOptimized"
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
    domain = var.domain_name
  })
}

resource "aws_cloudfront_distribution" "site" {
  #checkov:skip=CKV_AWS_86:Access logging is available on the paid flat-rate tiers only; not needed here.
  #checkov:skip=CKV_AWS_310:Origin failover not needed for a static site.
  #checkov:skip=CKV_AWS_374:No geo restriction by design.
  #checkov:skip=CKV2_AWS_32:Security headers are set by the viewer-response CloudFront Function.
  #checkov:skip=CKV2_AWS_47:WAF is attached; Log4j rules are covered by KnownBadInputs.
  enabled             = true
  is_ipv6_enabled     = true
  http_version        = "http2and3"
  comment             = var.domain_name
  default_root_object = "index.html"
  aliases             = var.cutover ? [var.domain_name, "www.${var.domain_name}"] : []
  web_acl_id          = aws_wafv2_web_acl.site.arn

  origin {
    origin_id                = "site-s3"
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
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

  custom_error_response {
    error_code            = 404
    response_code         = 404
    response_page_path    = "/404.html"
    error_caching_min_ttl = 60
  }

  custom_error_response {
    error_code            = 403
    response_code         = 404
    response_page_path    = "/404.html"
    error_caching_min_ttl = 60
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  dynamic "viewer_certificate" {
    for_each = var.cutover ? [1] : []
    content {
      acm_certificate_arn      = aws_acm_certificate.cert.arn
      ssl_support_method       = "sni-only"
      minimum_protocol_version = "TLSv1.2_2021"
    }
  }

  dynamic "viewer_certificate" {
    for_each = var.cutover ? [] : [1]
    content {
      cloudfront_default_certificate = true
    }
  }
}
