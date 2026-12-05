// CloudFront Function (cloudfront-js-2.0), viewer-request on /app/*. Rendered by Terraform templatefile().
// Serves the private app pages only to visitors with a valid session cookie; everyone else is
// sent to sign in. Mirrors api/src/familyapi/session.py:verify (hex payload + HMAC-SHA256 hex).
// The data itself is protected again by the API, which re-verifies the cookie on every call.
var crypto = require('crypto');

var SESSION_KEY = '${session_key}';
var COOKIE = '__Host-session';

function safeEqual(a, b) {
  if (a.length !== b.length) return false;
  var diff = 0;
  for (var i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function hexToAscii(hex) {
  var out = '';
  for (var i = 0; i < hex.length; i += 2) out += String.fromCharCode(parseInt(hex.substr(i, 2), 16));
  return out;
}

function validSession(token) {
  var dot = token.indexOf('.');
  if (dot < 1 || dot !== token.lastIndexOf('.')) return false;
  var body = token.substring(0, dot);
  var mac = token.substring(dot + 1);
  if (!/^[0-9a-f]+$/.test(body) || body.length % 2 !== 0) return false;
  var expected = crypto.createHmac('sha256', SESSION_KEY).update(body).digest('hex');
  if (!safeEqual(mac, expected)) return false;
  try {
    var payload = JSON.parse(hexToAscii(body));
    return typeof payload.exp === 'number' && payload.exp > Date.now() / 1000;
  } catch (e) {
    return false;
  }
}

function redirect(location) {
  return {
    statusCode: 302,
    statusDescription: 'Found',
    headers: {
      location: { value: location },
      'cache-control': { value: 'no-store' }
    }
  };
}

function handler(event) {
  var request = event.request;
  var uri = request.uri;
  var cookie = request.cookies[COOKIE];

  if (!cookie || !validSession(cookie.value)) {
    return redirect('/api/auth/login?return_to=' + encodeURIComponent(uri));
  }

  if (uri.endsWith('/')) {
    request.uri = uri + 'index.html';
  } else if (uri.substring(uri.lastIndexOf('/') + 1).indexOf('.') === -1) {
    return redirect(uri + '/');
  }
  return request;
}
