// CloudFront Function (cloudfront-js-2.0), viewer-request. Rendered by Terraform templatefile().
// 1. www.<domain> -> 301 to apex, preserving path and query string.
// 2. Directory URLs: "/blog/post/" -> "/blog/post/index.html"; "/blog/post" -> 301 "/blog/post/".
var APEX = '${domain}';

function queryString(qs) {
  var parts = [];
  for (var key in qs) {
    var p = qs[key];
    if (p.multiValue) {
      for (var i = 0; i < p.multiValue.length; i++) {
        parts.push(key + '=' + p.multiValue[i].value);
      }
    } else {
      parts.push(key + '=' + p.value);
    }
  }
  return parts.length ? '?' + parts.join('&') : '';
}

function redirect(location) {
  return {
    statusCode: 301,
    statusDescription: 'Moved Permanently',
    headers: {
      location: { value: location },
      'cache-control': { value: 'public, max-age=3600' }
    }
  };
}

function handler(event) {
  var request = event.request;
  var host = request.headers.host ? request.headers.host.value : '';
  var uri = request.uri;

  if (host === 'www.' + APEX) {
    return redirect('https://' + APEX + uri + queryString(request.querystring));
  }

  if (uri.endsWith('/')) {
    request.uri = uri + 'index.html';
    return request;
  }

  var lastSegment = uri.substring(uri.lastIndexOf('/') + 1);
  if (lastSegment.indexOf('.') === -1) {
    return redirect(uri + '/' + queryString(request.querystring));
  }

  return request;
}
