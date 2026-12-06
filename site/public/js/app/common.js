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

// How this session signed in: passkey true/false, or null when Cognito didn't say (then the
// app bar keeps its plain "add a passkey" link).
function showPasskey(passkey) {
  const slot = document.getElementById('passkey');
  if (!slot || passkey === null || passkey === undefined) return;
  const link = slot.querySelector('a');
  const mark = document.createElement('span');
  mark.className = passkey ? 'passkey-yes' : 'passkey-no';
  mark.textContent = passkey ? 'passkey ✓' : 'passkey ✗';
  if (passkey) {
    slot.title = 'You signed in with a passkey on this device.';
    slot.replaceChildren(mark);
  } else {
    slot.title = 'You signed in with an email code. Add a passkey so this device can use Face ID, Touch ID '
      + 'or Windows Hello. After adding one, it shows ✓ the next time you sign in with it.';
    link.textContent = 'add one';
    slot.replaceChildren(mark, ' ', link);
  }
}

const who = document.getElementById('whoami');
if (who) {
  api('GET', '/api/me')
    .then((me) => { who.textContent = me.name || me.email; showPasskey(me.passkey); })
    .catch(() => { who.textContent = '?'; });
}
