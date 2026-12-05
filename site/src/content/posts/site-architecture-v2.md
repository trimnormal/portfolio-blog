---
title: "Site architecture v2: one bucket, one distribution, zero public access"
summary: "Rebuilding this site: a private S3 bucket behind CloudFront with Origin Access Control, a CloudFront Function for redirects and security headers, WAF, and the flat-rate Free plan."
date: 2026-12-05
tags: [aws, architecture, cloudfront, terraform]
---

Version 1 of this site worked, but it showed its age. Version 2 keeps the spirit
(cheap, simple, all on AWS) and fixes what I'd now flag in a design review.

## The problems with v1

1. **Public buckets.** S3 *website* endpoints only speak HTTP and require a public bucket
   policy. Anyone could bypass CloudFront and read the bucket directly.
2. **A whole bucket and distribution just to redirect** `zacharycorbishley.com` to `www`.
3. **Legacy CloudFront settings**: `forwarded_values` instead of cache policies, and TLS 1.0
   allowed toward the origin.
4. **Hand-written HTML pages** with the CSS copied into every file. Adding a post meant
   copying a page and editing the nav by hand.
5. **No Terraform state.** Most resources weren't actually under management.

## v2

```
viewer ──https──> CloudFront (WAF, CloudFront Functions)
                     │  OAC (SigV4)
                     └──> S3 bucket (private, Block Public Access on)
```

- **One private bucket.** All four Block Public Access settings are on. The bucket policy
  allows `s3:GetObject` only to the CloudFront service principal, and only when
  `AWS:SourceArn` is this distribution. That is Origin Access Control (OAC), the
  replacement for the older OAI.
- **One distribution** serves both `zacharycorbishley.com` and `www.zacharycorbishley.com`.
  A tiny **CloudFront Function** on viewer-request 301s `www` to the apex. It also maps
  `/blog/post/` to `/blog/post/index.html`, because S3 REST origins don't do index documents.
- A second CloudFront Function on **viewer-response** adds security headers: HSTS, a strict
  Content-Security-Policy, `X-Content-Type-Options`, `frame-ancestors 'none'` and friends.
  The site ships no inline scripts or styles, so the CSP can stay at `'self'`.
- **TLS 1.3 only** (`TLSv1.3_2025` security policy). CloudFront offers hybrid post-quantum key
  exchange (`X25519MLKEM768`: X25519 + ML-KEM-768), and modern browsers negotiate it automatically,
  which protects traffic against "harvest now, decrypt later". TLS 1.2 is refused outright,
  so no connection can fall back to a classical-only handshake.
- **AWS WAF** with the AWS managed common and known-bad-inputs rule sets, plus per-IP rate limits.
- **CloudFront flat-rate Free plan.** For $0/month it bundles CloudFront, WAF, the Route 53
  hosted zone and its DNS queries, and some S3 storage credit, with no overage charges. The
  catch is a few limits: managed cache policies only, no custom response-header policies
  (hence the function above) and at most five WAF rules.
- **Astro** builds the site from Markdown. A new post is one `.md` file, and the index, tag
  pages, RSS feed and sitemap update themselves.
- **Pagefind** builds a static search index at deploy time. Search runs entirely in the
  browser, so there's no server and no cost.
- **GitHub Actions** deploys with OIDC: no AWS access keys stored anywhere.
- **Terraform** state lives in a versioned, encrypted S3 bucket with native S3 state locking
  (`use_lockfile`), so the DynamoDB lock table is no longer needed.

## Cost

v1 cost about $0.52 a month: $0.50 for the Route 53 hosted zone plus pennies of S3. With
the hosted zone attached to the CloudFront Free plan, v2 should come to roughly zero,
plus the yearly domain renewal.

## Next

A private, sign-in-only corner of this domain for family apps, starting with a kitchen
inventory. More on that soon.
