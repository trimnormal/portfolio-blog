---
title: "Site architecture v1: the Cloud Resume Challenge"
summary: "How the first version of this site was built: two public S3 website buckets, two CloudFront distributions and a hello-world API."
date: 2025-01-20
tags: [aws, architecture, cloud-resume-challenge]
---

The first version of this site was my take on the
[Cloud Resume Challenge](https://cloudresumechallenge.dev/). The motto was
**KISS: keep it simple, stupid.**

![v1 architecture diagram](/images/site-architecture-v1.svg)

## What it was

- **Two S3 buckets** with static website hosting turned on: `www.zacharycorbishley.com`
  held the HTML, and `zacharycorbishley.com` existed only to redirect the bare domain to `www`.
- **Both buckets were public**, because S3 *website* endpoints don't work any other way.
- **Two CloudFront distributions**, one in front of each bucket, sharing a wildcard ACM certificate.
- **Route 53** for DNS.
- A **hello-world Lambda** behind API Gateway at `api.zacharycorbishley.com`, called from
  the page with `fetch()`.
- Terraform for most of it, partly reverse-engineered from the console with `import` blocks.

## What I'd change

Quite a lot, as it turns out. See [v2](/blog/site-architecture-v2/).
