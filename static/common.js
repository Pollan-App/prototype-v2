// Shared by the participant and host pages.
const $ = (sel, el = document) => el.querySelector(sel);

// Tiny element builder. Text goes in with textContent, never innerHTML: answers are user input.
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (v !== false && v !== null && v !== undefined) el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    if (kid instanceof Node) el.append(kid);
    else el.append(...withMath(String(kid)));
  }
  return el;
}

// ---- Lightweight LaTeX: $inline$ and $$display$$ become DOM nodes (never innerHTML, so answers stay safe) ----
// Covers what poll questions use: ^ _ \frac \sqrt \mathbb/\mathbf/\mathrm/\text, greek, \log-style operators, common symbols.
const TEX_SYMBOLS = {
  alpha: 'α', beta: 'β', gamma: 'γ', delta: 'δ', epsilon: 'ε', varepsilon: 'ε', zeta: 'ζ', eta: 'η', theta: 'θ', iota: 'ι',
  kappa: 'κ', lambda: 'λ', mu: 'μ', nu: 'ν', xi: 'ξ', pi: 'π', rho: 'ρ', sigma: 'σ', tau: 'τ', phi: 'φ', varphi: 'φ',
  chi: 'χ', psi: 'ψ', omega: 'ω', Gamma: 'Γ', Delta: 'Δ', Theta: 'Θ', Lambda: 'Λ', Xi: 'Ξ', Pi: 'Π', Sigma: 'Σ',
  Phi: 'Φ', Psi: 'Ψ', Omega: 'Ω', infty: '∞', partial: '∂', nabla: '∇', emptyset: '∅', forall: '∀', exists: '∃',
  times: '×', cdot: '·', div: '÷', pm: '±', mp: '∓', leq: '≤', le: '≤', geq: '≥', ge: '≥', neq: '≠', ne: '≠',
  approx: '≈', equiv: '≡', sim: '∼', propto: '∝', in: '∈', notin: '∉', subset: '⊂', subseteq: '⊆', supset: '⊃',
  cup: '∪', cap: '∩', land: '∧', lor: '∨', neg: '¬', to: '→', rightarrow: '→', leftarrow: '←', Rightarrow: '⇒',
  Leftarrow: '⇐', leftrightarrow: '↔', Leftrightarrow: '⇔', mapsto: '↦', sum: '∑', prod: '∏', int: '∫', sqrt: '√',
  ldots: '…', dots: '…', cdots: '⋯', ell: 'ℓ', hbar: 'ℏ', angle: '∠', degree: '°', circ: '∘', star: '⋆', oplus: '⊕',
  otimes: '⊗', lceil: '⌈', rceil: '⌉', lfloor: '⌊', rfloor: '⌋', langle: '⟨', rangle: '⟩', Theta_: 'Θ',
  '{': '{', '}': '}', '%': '%', '$': '$', '&': '&', '#': '#', '_': '_', ' ': ' ', ',': '\u2009', ';': '\u2004', ':': '\u2005', '!': '',
};
const TEX_OPS = new Set(['log', 'ln', 'lg', 'exp', 'sin', 'cos', 'tan', 'cot', 'sec', 'csc', 'min', 'max', 'lim', 'sup', 'inf', 'gcd', 'det', 'deg', 'arg', 'mod']);
const TEX_FONTS = new Set(['mathbb', 'mathbf', 'mathrm', 'mathit', 'mathcal', 'mathsf', 'mathtt', 'text', 'textbf', 'textit', 'operatorname', 'boldsymbol']);
const BB = { C: 'ℂ', H: 'ℍ', N: 'ℕ', P: 'ℙ', Q: 'ℚ', R: 'ℝ', Z: 'ℤ' };
function blackboard(s) {  // double-struck letters, so \mathbb{O} looks like O with a doubled stroke
  return [...s].map(ch => {
    if (BB[ch]) return BB[ch];
    if (/[A-Z]/.test(ch)) return String.fromCodePoint(0x1D538 + ch.charCodeAt(0) - 65);
    if (/[a-z]/.test(ch)) return String.fromCodePoint(0x1D552 + ch.charCodeAt(0) - 97);
    if (/[0-9]/.test(ch)) return String.fromCodePoint(0x1D7D8 + ch.charCodeAt(0) - 48);
    return ch;
  }).join('');
}

function renderTex(src) {
  let i = 0;
  const span = (cls, ...kids) => { const e = document.createElement('span'); e.className = cls; e.append(...kids); return e; };
  const txt = (s, cls = '') => span(cls, document.createTextNode(s));
  const skipSpace = () => { while (src[i] === ' ') i++; };

  // one argument: {group} or a single character/command
  function arg() {
    skipSpace();
    if (src[i] === '{') { i++; const nodes = seq('}'); i++; return nodes; }
    const a = atom();
    return a ? [a] : [];
  }
  function rawGroup() {  // the literal text of {…}, for \text and font commands
    skipSpace();
    if (src[i] !== '{') return src[i++] || '';
    let depth = 1, out = '';
    i++;
    while (i < src.length && depth) {
      if (src[i] === '{') depth++;
      else if (src[i] === '}' && !--depth) break;
      out += src[i++];
    }
    i++;
    return out;
  }
  function command() {
    let name = '';
    if (/[a-zA-Z]/.test(src[i])) { while (/[a-zA-Z]/.test(src[i] || '')) name += src[i++]; }
    else name = src[i++] || '';
    if (name === 'frac' || name === 'dfrac' || name === 'tfrac') {
      const top = arg(), bottom = arg();
      return span('tex-frac', span('tex-num', ...top), span('tex-den', ...bottom));
    }
    if (name === 'sqrt') {
      skipSpace();
      let index = null;
      if (src[i] === '[') { const end = src.indexOf(']', i); index = txt(src.slice(i + 1, end), 'tex-index'); i = end + 1; }
      const body = arg();
      return span('tex-sqrt', ...(index ? [index] : []), txt('√', 'tex-radic'), span('tex-radicand', ...body));
    }
    if (TEX_FONTS.has(name)) {
      const s = rawGroup();
      if (name === 'mathbb') return txt(blackboard(s));
      if (name === 'text' || name === 'textit' || name === 'textbf' || name === 'mathrm' || name === 'operatorname' || name === 'mathbf') {
        return txt(s, name === 'textbf' || name === 'mathbf' || name === 'boldsymbol' ? 'tex-bold' : name === 'textit' ? 'tex-it' : 'tex-rm');
      }
      return txt(s, name === 'mathcal' ? 'tex-cal' : name === 'mathit' ? 'tex-it' : name === 'mathtt' ? 'tex-tt' : 'tex-rm');
    }
    if (name === 'left' || name === 'right' || name === 'big' || name === 'Big' || name === 'bigg') return txt('');
    if (name === 'quad') return txt('\u2003');
    if (name === 'qquad') return txt('\u2003\u2003');
    if (name === '\\') return document.createElement('br');
    if (TEX_OPS.has(name)) return txt(name, 'tex-op');
    if (name in TEX_SYMBOLS) return txt(TEX_SYMBOLS[name], name === 'sum' || name === 'prod' || name === 'int' ? 'tex-big' : '');
    return txt('\\' + name);  // unknown: show it as typed rather than hide it
  }
  function atom() {
    const ch = src[i];
    if (ch === undefined) return null;
    if (ch === '\\') { i++; return command(); }
    if (ch === '{') { i++; const nodes = seq('}'); i++; return span('tex-group', ...nodes); }
    i++;
    if (/[a-zA-Z]/.test(ch)) return txt(ch, 'tex-var');
    if (ch === '-') return txt('−');
    if (ch === "'") return txt('′');
    return txt(ch);
  }
  // a sequence of atoms, each followed by any ^ and _ scripts
  function seq(stop) {
    const out = [];
    while (i < src.length && src[i] !== stop) {
      if (src[i] === ' ') { i++; continue; }
      let base = src[i] === '^' || src[i] === '_' ? txt('') : atom();
      if (!base) break;
      let sup = null, sub = null;
      for (;;) {
        skipSpace();
        if (src[i] === '^' && !sup) { i++; sup = arg(); }
        else if (src[i] === '_' && !sub) { i++; sub = arg(); }
        else break;
      }
      if (sup && sub) base = span('tex-scripted', base, span('tex-stack', span('tex-sup', ...sup), span('tex-sub', ...sub)));
      else if (sup) base = span('tex-scripted', base, span('tex-sup', ...sup));
      else if (sub) base = span('tex-scripted', base, span('tex-sub', ...sub));
      out.push(base);
    }
    return out;
  }
  return seq(null);
}

// Split plain text into text nodes and rendered math. $…$ needs a non-space just inside each $ and no digit right after
// the closing one, so "costs $5 and $6" stays text. \$ is a literal dollar sign.
// next(), when given, supplies the node for each blank in turn, in plain text and inside math alike: a math span with
// blanks in it is drawn as its pieces of math with the blanks between them, so `$2x + 3 = ___$` keeps both.
const MATH_RE = /\$\$([^$]+?)\$\$|(?<!\\)\$(?=\S)((?:[^$\\]|\\.)*?[^\s$\\])\$(?!\d)/g;
function withMath(text, next = null) {
  const plain = (s) => withBlanks(s, (piece) => [document.createTextNode(piece)], next);
  if (!text.includes('$')) return plain(text);
  const out = [];
  let last = 0;
  for (const m of text.matchAll(MATH_RE)) {
    if (m.index > last) out.push(...plain(text.slice(last, m.index)));
    const display = m[1] !== undefined;
    let node;
    try {
      node = Object.assign(document.createElement('span'), { className: display ? 'tex tex-display' : 'tex', title: m[0] });
      node.append(...withBlanks(m[1] ?? m[2], (piece) => piece.trim() ? renderTex(piece.trim()) : [], next));
    } catch { node = null; }
    out.push(...(node ? [node] : plain(m[0])));  // math that can't be drawn stays text, its blanks included
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(...plain(text.slice(last)));
  return out;
}

// A blank in a fill-in-the-blank prompt: three or more underscores, counted as src/logic/questions/fib.py does.
// (A "g" regex keeps its position between calls, so use it with match and matchAll only, never .test().)
const BLANKS = /_{3,}/g;
const blankCount = (text) => (String(text).match(BLANKS) || []).length;

// The text between blanks drawn by draw(piece), with next() at each blank; without next, just draw(text).
function withBlanks(text, draw, next) {
  if (!next) return draw(text);
  const nodes = [];
  let last = 0;
  for (const m of text.matchAll(BLANKS)) {
    if (m.index > last) nodes.push(...draw(text.slice(last, m.index)));
    nodes.push(next());
    last = m.index + m[0].length;
  }
  if (last < text.length) nodes.push(...draw(text.slice(last)));
  return nodes;
}

// A prompt or answer as nodes: ``` fenced blocks become code (never math), other lines keep their line breaks.
// blank(i), when given, supplies the node that takes the place of blank i, numbered as the server numbers them
// (0, 1, 2… through prose, math and code). A blank on a ``` fence line is counted but has no place on screen,
// since fence lines aren't drawn; a caller can tell by the numbers it was never asked for.
function rich(text, blank = null) {
  const out = [];
  let seen = 0;
  const next = blank && (() => blank(seen++));
  const code = (s) => withBlanks(s, (piece) => [document.createTextNode(piece)], next);
  // the fence lines are kept (odd parts), only to count their blanks: [prose, fence, code, fence, prose, …]
  const parts = String(text).split(/^([ \t]*(?:```|~~~)[^\n]*)$/m);
  parts.forEach((part, i) => {
    if (i % 2) { seen += blank ? blankCount(part) : 0; return; }
    if (i % 4 === 2) {
      out.push(h('pre', { class: 'code' }, ...code(part.replace(/^\n|\n$/g, ''))));
      return;
    }
    const lines = part.replace(/^\n+|\n+$/g, '').split('\n');
    if (lines.length === 1 && !lines[0]) return;
    const span = h('span', {});
    lines.forEach((line, j) => { if (j) span.append(h('br')); span.append(...withMath(line, next)); });
    out.push(span);
  });
  return out;
}

// The Obsidian-style pill shown on every question, so people know how to answer it.
const TYPE_TAGS = { mcq: '#choose-one', msq: '#choose-all', frq: '#free-response', slider: '#slider', order: '#ordering', fib: '#fill-in-the-blank' };
const TYPE_NAMES = { mcq: 'Multiple choice', msq: 'Choose all that apply', frq: 'Free response', slider: 'Slider', order: 'Ordering', fib: 'Fill in the blank' };
function tagPill(type) {
  return h('span', { class: 'tag' }, TYPE_TAGS[type] || '#' + type);
}

// "First Last" for anyone with first_name and last_name (accounts, people, roster entries).
const fullName = (p) => `${p.first_name} ${p.last_name}`;

// Last name, then first name, ignoring case: the order the server lists people in.
const byName = (a, b) => a.last_name.toLowerCase().localeCompare(b.last_name.toLowerCase())
  || a.first_name.toLowerCase().localeCompare(b.first_name.toLowerCase());

function fmtTime(iso) {
  return iso ? new Date(iso).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' }) : '';
}

// The address participants should open, in the top bar (#net). Left empty when the server can't tell.
async function showAddress(label) {
  const el = $('#net');
  if (!el) return;
  try {
    const info = await (await fetch('/info')).json();
    if (!info.participant_url) return;
    el.replaceChildren(label + ' ', h('b', {}, info.participant_url.replace(/^https?:\/\//, '')));
  } catch { /* the header just stays empty */ }
}

// A login kept per tab (sessionStorage), so two participants can sign in from two tabs of one browser.
function makeAuth(storageKey, role) {
  const store = {
    get() { try { return sessionStorage.getItem(storageKey); } catch { return null; } },
    set(v) { try { sessionStorage.setItem(storageKey, v); } catch { } },
    clear() { try { sessionStorage.removeItem(storageKey); } catch { } },
  };
  const auth = {
    token: store.get(),
    set(login) { auth.token = login.token; store.set(login.token); },  // login: {token, expires_at, account}
    clear() { auth.token = null; store.clear(); },
  };
  auth.api = async function (path, opts = {}) {
    const res = await fetch(path, {
      method: opts.method || 'GET',
      headers: { 'Content-Type': 'application/json', ...(auth.token ? { Authorization: 'Bearer ' + auth.token } : {}) },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    if (res.status === 401 && auth.token && !opts.noReload) { auth.clear(); location.reload(); }
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      const err = new Error(body.error || res.statusText);
      err.field = body.field;  // the input at fault, when there is one
      err.status = res.status;
      throw err;
    }
    if (opts.raw) return res;
    return res.status === 204 ? null : res.json();
  };
  // A websocket that sends the login as its first message (tokens stay out of URLs, which end up in logs).
  auth.socket = function (path, extra = {}) {
    const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${path}`);
    ws.onopen = () => ws.send(JSON.stringify({ type: 'auth', token: auth.token, ...extra }));
    return ws;
  };
  auth.logout = async function () {
    try { await auth.api('/auth/logout', { method: 'POST', noReload: true }); } catch { /* already signed out */ }
    auth.clear();
    location.reload();
  };
  // Returns the signed-in account, or null if there is no valid login (or it is for the other page).
  auth.account = async function () {
    if (!auth.token) return null;
    try {
      const me = await auth.api('/auth/me', { noReload: true });
      if (me.role === role) return me;
    } catch { /* expired */ }
    auth.clear();
    return null;
  };
  return auth;
}

function field(label, input) {
  const id = 'f-' + Math.random().toString(36).slice(2);
  input.id = id;
  return h('div', { class: 'field' }, h('label', { for: id }, label), input);
}

// Shows a server error under a form; marks the input named by the error's `field` (inputs: {field: element}).
function formError(errorEl, err, inputs = {}) {
  Object.values(inputs).forEach(i => i.classList.remove('invalid'));
  errorEl.textContent = err.message;
  const input = inputs[err.field];
  if (input) { input.classList.add('invalid'); input.focus(); }
}

// Sign-in form. For participants it sits in the phone card and links to the registration form.
function signInForm(auth, role, onLogin, onRegister) {
  const email = h('input', { type: 'email', autocomplete: 'username', required: true, placeholder: role === 'host' ? 'host@gmail.com' : 'you@stevens.edu' });
  const pass = h('input', { type: 'password', autocomplete: 'current-password', required: true });
  const error = h('div', { class: 'err', role: 'alert' });
  const go = async (e) => {
    e.preventDefault();
    error.textContent = '';
    try {
      const login = await auth.api('/auth/login', { method: 'POST', body: { email: email.value, password: pass.value } });
      if (login.account.role !== role) throw new Error(role === 'host' ? 'This page is for hosts. Participants sign in at /.' : 'Hosts sign in at /host.');
      auth.set(login);
      onLogin(login.account);
    } catch (err) { formError(error, err, { email, password: pass }); }
  };
  const phone = role !== 'host';  // the participant page's phone-card layout
  return h('form', { class: phone ? 'phone' : 'card stack', style: phone ? '' : 'max-width:420px;margin:40px auto', onsubmit: go },
    phone ? h('div', { class: 'logo' }, h('span', { class: 'dot' }), 'Pollan') : '',
    h('div', {}, h('h1', {}, phone ? 'Join a session' : 'Host sign in'),
      h('p', { class: 'mute', style: 'margin:0' }, phone ? 'Sign in to answer your host’s polls.' : 'Only host accounts can run polls and export data.')),
    field('Email', email), field('Password', pass), error,
    h('button', { class: 'btn pri', type: 'submit' }, 'Sign in'),
    onRegister ? h('p', { class: 'mute small', style: 'margin:0' }, 'New here? ',
      h('button', { class: 'link', type: 'button', onclick: onRegister }, 'Create an account'), '.') : '');
}

function registerForm(auth, onLogin, onBack) {
  const first = h('input', { type: 'text', autocomplete: 'given-name', required: true });
  const last = h('input', { type: 'text', autocomplete: 'family-name', required: true });
  const email = h('input', { type: 'email', autocomplete: 'email', required: true, placeholder: 'you@stevens.edu' });
  const pass = h('input', { type: 'password', autocomplete: 'new-password', required: true, minlength: 8 });
  const error = h('div', { class: 'err', role: 'alert' });
  const go = async (e) => {
    e.preventDefault();
    error.textContent = '';
    try {
      // registering also signs in: the answer is the same as a login's
      const login = await auth.api('/auth/register', { method: 'POST', body: { email: email.value, password: pass.value, first_name: first.value, last_name: last.value } });
      auth.set(login);
      onLogin(login.account);
    } catch (err) { formError(error, err, { email, password: pass, first_name: first, last_name: last }); }
  };
  return h('form', { class: 'phone', onsubmit: go },
    h('div', { class: 'logo' }, h('span', { class: 'dot' }), 'Pollan'),
    h('div', {}, h('h1', {}, 'Create an account'), h('p', { class: 'mute', style: 'margin:0' }, 'Use your school email.')),
    h('div', { class: 'row', style: 'flex-wrap:nowrap' }, field('First name', first), field('Last name', last)),
    field('Email', email), field('Password (at least 8 characters)', pass), error,
    h('button', { class: 'btn pri', type: 'submit' }, 'Create account'),
    h('p', { class: 'mute small', style: 'margin:0' }, 'Already have one? ',
      h('button', { class: 'link', type: 'button', onclick: onBack }, 'Sign in'), '.'));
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
