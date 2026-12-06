---
title: TLS 1.3 only at the edge
summary: CloudFront uses the TLSv1.3_2025 security policy, so every viewer connection can use hybrid post-quantum key exchange.
status: Accepted
date: 2026-12-05
---

## Context

CloudFront offers hybrid post-quantum key exchange (X25519MLKEM768) on TLS 1.3. With TLS 1.2
allowed, a client could fall back to a classical-only handshake.

## Decision

`minimum_protocol_version = "TLSv1.3_2025"` on the viewer certificate. HSTS with `includeSubDomains`
for two years.

## Consequences

- Protection against "harvest now, decrypt later" for all traffic.
- Very old clients (no TLS 1.3) can't connect. Acceptable for a personal site and family apps.

## Alternatives considered

- **TLSv1.2_2021:** broader compatibility, but allows classical-only handshakes.
