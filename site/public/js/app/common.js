// Shared helpers for /app pages. Session lives in an HttpOnly cookie; JS never sees tokens.

export function signIn() {
  location.href = '/api/auth/login?return_to=' + encodeURIComponent(location.pathname);
}

export async function api(method, path, body) {
  const options = { method, credentials: 'same-origin', headers: {} };
  if (body !== undefined) {
    options.headers['content-type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const res = await fetch(path, options);
  if (res.status === 401) {
    signIn();
    throw new Error('Signed out');
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(err.error || 'Request failed');
  }
  return res.status === 204 ? null : res.json();
}

const who = document.getElementById('whoami');
if (who) {
  api('GET', '/api/me')
    .then((me) => { who.textContent = me.name || me.email; })
    .catch(() => { who.textContent = '?'; });
}
