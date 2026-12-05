output "site_bucket" {
  value = aws_s3_bucket.site.bucket
}

output "distribution_id" {
  value = aws_cloudfront_distribution.site.id
}

output "distribution_domain" {
  value = aws_cloudfront_distribution.site.domain_name
}

output "github_deploy_role_arn" {
  value = aws_iam_role.github_deploy.arn
}

output "user_pool_id" {
  value = aws_cognito_user_pool.family.id
}

output "api_function_name" {
  value = aws_lambda_function.api.function_name
}
