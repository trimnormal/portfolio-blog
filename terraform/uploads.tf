# Photos for the household assistant ("add these to the pantry"). The browser downscales and
# re-encodes to JPEG (no EXIF/GPS), then POSTs straight to this bucket with a short-lived,
# policy-restricted pre-signed POST from the API: exact key under the page's session, JPEG only,
# 4 MB max. The agent reads them; everything expires after 7 days.

locals {
  uploads_bucket = "${replace(var.domain_name, ".", "-")}-uploads-${data.aws_caller_identity.current.account_id}"
  uploads_origin = "https://${local.uploads_bucket}.s3.amazonaws.com"
}

resource "aws_s3_bucket" "uploads" {
  #checkov:skip=CKV_AWS_18:Access logging not needed for short-lived family photo uploads.
  #checkov:skip=CKV_AWS_144:Cross-region replication not needed; objects expire after 7 days.
  #checkov:skip=CKV_AWS_145:SSE-S3 is sufficient for short-lived family photo uploads.
  #checkov:skip=CKV_AWS_21:Versioning not needed; objects are write-once and expire after 7 days.
  #checkov:skip=CKV2_AWS_62:Event notifications not needed.
  bucket = local.uploads_bucket
}

resource "aws_s3_bucket_public_access_block" "uploads" {
  bucket                  = aws_s3_bucket.uploads.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "uploads" {
  bucket = aws_s3_bucket.uploads.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "uploads" {
  bucket = aws_s3_bucket.uploads.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "uploads" {
  bucket = aws_s3_bucket.uploads.id
  rule {
    id     = "expire-uploads"
    status = "Enabled"
    filter {}
    expiration {
      days = 7
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

# The browser POSTs the form upload cross-origin; only our site may.
resource "aws_s3_bucket_cors_configuration" "uploads" {
  bucket = aws_s3_bucket.uploads.id
  cors_rule {
    allowed_origins = ["https://${var.domain_name}"]
    allowed_methods = ["POST"]
    allowed_headers = ["*"]
    max_age_seconds = 3000
  }
}

resource "aws_s3_bucket_policy" "uploads" {
  bucket = aws_s3_bucket.uploads.id
  policy = data.aws_iam_policy_document.uploads.json

  depends_on = [aws_s3_bucket_public_access_block.uploads]
}

data "aws_iam_policy_document" "uploads" {
  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.uploads.arn,
      "${aws_s3_bucket.uploads.arn}/*",
    ]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}
