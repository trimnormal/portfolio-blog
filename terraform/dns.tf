# Existing hosted zone and certificate: imported, never recreated
# (the zone's name servers are registered with the domain).

import {
  to = aws_route53_zone.main
  id = "Z05378613P9MZWMQQ1EW7"
}

import {
  to = aws_acm_certificate.cert
  id = "arn:aws:acm:us-east-1:000000000000:certificate/cc4e6330-397f-4c77-a556-ab3fec6d5ae4"
}

resource "aws_route53_zone" "main" {
  #checkov:skip=CKV2_AWS_38:DNSSEC needs a KMS key (~$1/mo) + registrar DS record; revisit later.
  #checkov:skip=CKV2_AWS_39:DNS query logging isn't covered by the flat-rate plan and isn't needed here.
  name    = var.domain_name
  comment = "Managed by Terraform"

  lifecycle {
    prevent_destroy = true
  }
}

# Covers apex, www and auth (wildcard).
resource "aws_acm_certificate" "cert" {
  domain_name               = var.domain_name
  subject_alternative_names = ["*.${var.domain_name}", var.domain_name]
  validation_method         = "DNS"
  key_algorithm             = "RSA_2048"

  options {
    certificate_transparency_logging_preference = "ENABLED"
  }

  lifecycle {
    prevent_destroy       = true
    create_before_destroy = true
  }
}

# Apex + www alias records (A + AAAA) to the distribution.
locals {
  site_hostnames = toset([var.domain_name, "www.${var.domain_name}"])
  site_records = {
    for pair in setproduct(local.site_hostnames, ["A", "AAAA"]) : "${pair[0]}-${pair[1]}" => {
      name = pair[0]
      type = pair[1]
    }
  }
}

resource "aws_route53_record" "site" {
  for_each = local.site_records

  zone_id         = aws_route53_zone.main.zone_id
  name            = each.value.name
  type            = each.value.type
  allow_overwrite = true

  alias {
    name                   = aws_cloudfront_distribution.site.domain_name
    zone_id                = aws_cloudfront_distribution.site.hosted_zone_id
    evaluate_target_health = false
  }
}

# ACM DNS validation record (one CNAME covers apex + wildcard). Keeps the cert auto-renewing.
import {
  to = aws_route53_record.cert_validation["zacharycorbishley.com"]
  id = "Z05378613P9MZWMQQ1EW7__3129559c8eeafbd17969231dd302895c.zacharycorbishley.com._CNAME"
}

resource "aws_route53_record" "cert_validation" {
  for_each = {
    for dvo in aws_acm_certificate.cert.domain_validation_options : dvo.domain_name => dvo
    if dvo.domain_name == var.domain_name
  }

  zone_id         = aws_route53_zone.main.zone_id
  name            = each.value.resource_record_name
  type            = each.value.resource_record_type
  records         = [each.value.resource_record_value]
  ttl             = 300
  allow_overwrite = true
}
