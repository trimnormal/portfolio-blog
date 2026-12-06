#!/usr/bin/env bash
# Build the Astro site and publish it to the private S3 bucket behind CloudFront.
# Usage: SITE_BUCKET=... DISTRIBUTION_ID=... scripts/deploy-site.sh
# Locally:  AWS_PROFILE=Admin scripts/deploy-site.sh   (values are read from terraform outputs)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if [[ -z "${SITE_BUCKET:-}" || -z "${DISTRIBUTION_ID:-}" ]]; then
  SITE_BUCKET="$(terraform -chdir="$ROOT/terraform" output -raw site_bucket)"
  DISTRIBUTION_ID="$(terraform -chdir="$ROOT/terraform" output -raw distribution_id)"
fi

cd "$ROOT/site"
if [[ "${SKIP_BUILD:-}" != "1" ]]; then
  npm ci --no-audit --no-fund
  npm run build
fi

# Safety net: `s3 sync --delete` mirrors dist/ exactly, so an incomplete build would delete
# live pages. Refuse to deploy unless the key outputs exist.
for f in index.html 404.html blog/index.html rss.xml app/index.html app/docs/index.html pagefind/pagefind.js; do
  if [[ ! -s "dist/$f" ]]; then
    echo "Refusing to deploy: dist/$f is missing (did the build fail?)" >&2
    exit 1
  fi
done

# Fingerprinted assets: cache for a year.
aws s3 sync dist/_astro "s3://$SITE_BUCKET/_astro" \
  --cache-control "public, max-age=31536000, immutable" --delete --only-show-errors

# Private app pages: always revalidate, so every load goes through the edge session check.
aws s3 sync dist/app "s3://$SITE_BUCKET/app" \
  --cache-control "private, no-cache" --delete --only-show-errors

# Everything else (HTML, feeds, search index, images): short browser cache, invalidated on deploy.
aws s3 sync dist "s3://$SITE_BUCKET" \
  --exclude "_astro/*" --exclude "app/*" \
  --cache-control "public, max-age=300" --delete --only-show-errors

aws cloudfront create-invalidation --distribution-id "$DISTRIBUTION_ID" --paths "/*" \
  --query 'Invalidation.Id' --output text >/dev/null

echo "Deployed site and invalidated the CloudFront cache."
