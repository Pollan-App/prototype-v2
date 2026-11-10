// Shared by the student and host pages.
const $ = (sel, el = document) => el.querySelector(sel);

// Tiny element builder. Text goes in with textContent, never innerHTML: answers are user input.
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (v !== false && v !== null && v !== undefined) el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return el;
}

// The Obsidian-style pill shown on every question, so people know how to answer it.
const TYPE_TAGS = { mcq: '#choose-one', msq: '#choose-all', frq: '#free-response', slider: '#slider', order: '#ordering' };
function tagPill(type) {
  return h('span', { class: 'tag' }, TYPE_TAGS[type] || '#' + type);
}

// The part of an email before the @, used as a short name.
const shortName = (email) => email.split('@')[0];

function fmtTime(iso) {
  return new Date(iso).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' });
}

function makeAuth(storageKey, role) {
  const auth = {
    token: sessionStorage.getItem(storageKey),
    set(user) { auth.token = user.token; sessionStorage.setItem(storageKey, user.token); },
    clear() { auth.token = null; sessionStorage.removeItem(storageKey); },
  };
  auth.api = async function (path, opts = {}) {
    const res = await fetch(path, {
      method: opts.method || 'GET',
      headers: { 'Content-Type': 'application/json', ...(auth.token ? { Authorization: 'Bearer ' + auth.token } : {}) },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    if (res.status === 401 && auth.token) { auth.clear(); location.reload(); }
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || res.statusText);
    }
    return opts.raw ? res : res.json();
  };
  auth.wsUrl = (path) => `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${path}`
    + `${path.includes('?') ? '&' : '?'}token=${encodeURIComponent(auth.token)}`;
  // Returns the logged-in user, or null if there is no valid login.
  auth.user = async function () {
    if (!auth.token) return null;
    try {
      const me = await auth.api('/api/me');
      return me.role === role ? me : null;
    } catch { return null; }
  };
  return auth;
}

function loginCard(auth, role, onLogin) {
  const email = h('input', { type: 'email', autocomplete: 'username', placeholder: role === 'host' ? 'host@gmail.com' : '0@gmail.com' });
  const pass = h('input', { type: 'password', autocomplete: 'current-password' });
  const error = h('div', { class: 'error' });
  const go = async (e) => {
    e.preventDefault();
    try {
      const user = await auth.api('/api/login', { method: 'POST', body: { email: email.value, password: pass.value } });
      if (user.role !== role) throw new Error(role === 'host' ? 'this page is for hosts' : 'hosts use /host');
      auth.set(user);
      onLogin(user);
    } catch (err) { error.textContent = err.message; }
  };
  return h('form', { class: 'card login', onsubmit: go },
    h('h2', {}, role === 'host' ? 'Host sign in' : 'Sign in to answer'),
    h('label', {}, 'Email'), email, h('label', {}, 'Password'), pass, error,
    h('div', { class: 'row' }, h('button', { type: 'submit' }, 'Sign in')));
}

// Stand-in for FingerprintJS (which would be vendored locally, since the router has no internet):
// a hash of a few browser properties and a canvas rendering. Good enough to tell devices apart.
function cyrb53(str, seed = 0) {
  let h1 = 0xdeadbeef ^ seed, h2 = 0x41c6ce57 ^ seed;
  for (let i = 0, ch; i < str.length; i++) {
    ch = str.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 2654435761);
    h2 = Math.imul(h2 ^ ch, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507); h1 ^= Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507); h2 ^= Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return 4294967296 * (2097151 & h2) + (h1 >>> 0);
}

function fingerprint() {
  let canvas = '';
  try {
    const c = document.createElement('canvas');
    const g = c.getContext('2d');
    g.font = '16px Arial'; g.fillText('Pollan fingerprint \u{1F600}', 4, 20);
    canvas = c.toDataURL();
  } catch { /* some browsers block canvas reads */ }
  const parts = [navigator.userAgent, navigator.language, navigator.platform,
    `${screen.width}x${screen.height}x${screen.colorDepth}`,
    Intl.DateTimeFormat().resolvedOptions().timeZone, navigator.hardwareConcurrency, canvas];
  return cyrb53(parts.join('|')).toString(16);
}
