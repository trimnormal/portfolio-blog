// CloudFront Function (cloudfront-js-2.0), viewer-response. Rendered by Terraform templatefile().
// Security headers (the Free flat-rate plan has no custom response-headers policies).
// The site ships no inline scripts or styles, so the CSP can stay strict.
// 'wasm-unsafe-eval' is needed by Pagefind's search index (WebAssembly).
var CSP = [
  "default-src 'self'",
  "script-src 'self' 'wasm-unsafe-eval'",
  "style-src 'self'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self'",
  "form-action 'self' https://auth.${domain}",
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "object-src 'none'",
  "upgrade-insecure-requests"
].join('; ');

function handler(event) {
  var headers = event.response.headers;
  headers['strict-transport-security'] = { value: 'max-age=63072000; includeSubDomains' };
  headers['content-security-policy'] = { value: CSP };
  headers['x-content-type-options'] = { value: 'nosniff' };
  headers['x-frame-options'] = { value: 'DENY' };
  headers['referrer-policy'] = { value: 'strict-origin-when-cross-origin' };
  headers['permissions-policy'] = { value: 'camera=(), microphone=(), geolocation=(), interest-cohort=()' };
  headers['cross-origin-opener-policy'] = { value: 'same-origin' };
  return event.response;
}
