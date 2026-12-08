const auth = makeAuth('pollan.participant', 'participant');
const app = $('#app');
const fp = fingerprint();
const LOBBY_EVERY = 2000;  // ms between "is there a session for me?" checks while waiting

// what the page is showing: the session it is in, the open question and this participant's saved answer
const S = { account: null, sid: null, group: null, msg: null, saved: null, editing: false, ended: false, input: null, blocked: false };
let ws = null, lobbyTimer = null;

$('#logout').onclick = () => auth.logout();

function show(...nodes) { app.replaceChildren(...nodes); }

function setStatus(text, cls = '') {
  const el = $('#status');
  if (el) { el.textContent = text; el.className = 'status ' + cls; }
}

function whoLine() {
  return h('div', { class: 'mute small' }, `Signed in as ${fullName(S.account)}`, S.group ? ` · ${S.group}` : '');
}

// ---- waiting and finished screens ----

function waitingScreen() {
  const done = S.ended;
  show(h('div', { class: 'phone' }, whoLine(),
    h('div', { class: 'center' },
      h('div', { class: 'big', 'aria-hidden': 'true' }, done ? '✓' : '⏳'),
      h('h1', {}, done ? 'Poll finished' : 'Waiting for your host'),
      h('p', { class: 'mute' }, done ? 'Your attendance and answers were saved.'
        : 'The first question will appear here when the poll starts. This page updates by itself.')),
    h('button', { class: 'btn', onclick: () => auth.logout() }, 'Sign out')));
}

function betweenScreen(text) {
  show(h('div', { class: 'phone' }, whoLine(),
    h('div', { class: 'center' }, h('div', { class: 'big', 'aria-hidden': 'true' }, '⏳'), h('h2', {}, text))));
}

// ---- finding the session, then joining it ----

async function lobby() {
  clearTimeout(lobbyTimer);
  S.sid = null; S.msg = null;
  try {
    const { session } = await auth.api('/sessions/current');
    if (session) {
      S.ended = false; S.group = session.group_name;
      if (session.allowed) return join(session.session_id);
      notInGroupScreen();
      lobbyTimer = setTimeout(lobby, LOBBY_EVERY);  // the host may still add them, or start another session
      return;
    }
  } catch { /* the server is restarting: try again shortly */ }
  waitingScreen();
  lobbyTimer = setTimeout(lobby, LOBBY_EVERY);
}

function notInGroupScreen() {
  show(h('div', { class: 'phone' }, whoLine(),
    h('div', { class: 'center' },
      h('div', { class: 'big', 'aria-hidden': 'true' }, '⚠'), h('h1', {}, 'You’re not in this session’s group'),
      h('p', { class: 'mute' }, 'Ask your host to add you. This page keeps checking by itself.')),
    h('button', { class: 'btn', onclick: () => auth.logout() }, 'Sign out')));
}

function join(sid) {
  S.sid = sid; S.blocked = false;
  betweenScreen('Joining the session…');
  ws = auth.socket('/ws/session/current', { fingerprint: fp });
  ws.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    if (msg.type === 'question') question(msg);
    else if (msg.type === 'answer_ack') saved(msg);
    else if (msg.type === 'error') {
      if (msg.code === 'device_blocked') S.blocked = true;  // the socket closes with 4403 next
      setStatus(errorText[msg.code] || msg.detail, msg.code === 'question_closed' ? 'bad' : 'warn');
    }
    else if (msg.type === 'session_ended') S.ended = true;
  };
  ws.onclose = (e) => {
    ws = null;
    if (e.code === 4401) { auth.clear(); return location.reload(); }  // signed out or expired
    if (e.code === 4403) {
      return show(h('div', { class: 'phone' }, whoLine(), h('div', { class: 'center' },
        h('div', { class: 'big', 'aria-hidden': 'true' }, '⚠'), h('h1', {}, 'You can’t join this session'),
        h('p', { class: 'mute' }, e.reason || (S.blocked ? errorText.device_blocked : 'You’re not in this session’s group.')))));
    }
    if (S.ended || e.code === 4410 || e.code === 4404) { S.ended = S.ended || e.code === 4410; return lobby(); }
    betweenScreen('Connection lost, reconnecting…');  // the server restarted, or the Wi-Fi dropped
    setTimeout(lobby, 1500);
  };
}

const errorText = {
  question_closed: 'Too late: that question is closed.',
  invalid_submission: 'That answer isn’t valid for this question.',
  unavailable: 'The server couldn’t save your answer. It’s still here: try again.',
  device_blocked: 'This device has already answered as another participant.',
};

// ---- one input per question type: input(q, mine, changed) returns { node, read() }, and read() returns
// { submission } for the server or { error } for the participant. An input that draws the prompt itself returns it
// as `prompt` too. Add a type here and in src/logic/questions/. ----

function choices(q, mine, changed) {
  const multi = q.type === 'msq';
  let picked = new Set(Array.isArray(mine) ? mine : Number.isInteger(mine) ? [mine] : []);  // mcq saves one index, msq a list
  const letter = (i) => q.options.length <= 26 ? String.fromCharCode(65 + i) : String(i + 1);
  const buttons = q.options.map((text, i) => h('button', {
    class: 'choice', type: 'button', 'aria-pressed': String(picked.has(i)),
    onclick: () => {
      if (multi) picked.has(i) ? picked.delete(i) : picked.add(i);
      else picked = new Set([i]);
      buttons.forEach((b, j) => b.setAttribute('aria-pressed', String(picked.has(j))));
      changed(picked.size > 0);
    },
  }, h('i', { 'aria-hidden': 'true' }, letter(i)), h('span', {}, text)));
  changed(picked.size > 0);
  return {
    node: h('div', { class: 'stack' }, multi ? h('div', { class: 'mute small' }, 'Choose all that apply.') : '',
      h('div', { class: 'choices' + (multi ? ' multi' : ''), role: 'group', 'aria-label': 'Options' }, buttons)),
    read() {
      const sorted = [...picked].sort((a, b) => a - b);
      if (!sorted.length) return { error: 'Pick an option first.' };
      return { submission: multi ? sorted : sorted[0] };
    },
  };
}

function freeResponse(q, mine) {
  const box = h('textarea', { rows: 4, maxlength: 512, placeholder: 'Type your answer (up to 512 characters)', 'aria-label': 'Your answer', style: 'font-size:16px' });
  box.value = typeof mine === 'string' ? mine : '';
  return { node: box, read: () => box.value.trim() ? { submission: box.value } : { error: 'Type an answer first.' } };
}

// min on the left, max on the right, plus a number box for anyone who cannot use a slider
function slider(q, mine) {
  const lo = q.min, hi = q.max;
  let value = Number.isInteger(mine) ? mine : Math.round((lo + hi) / 2);
  const range = h('input', { type: 'range', min: lo, max: hi, step: 1, value, 'aria-label': `Slider from ${lo} to ${hi}` });
  const typed = h('input', { type: 'number', min: lo, max: hi, step: 1, value, id: 'typed', inputmode: 'numeric' });
  range.oninput = () => { value = Number(range.value); typed.value = value; typed.classList.remove('invalid'); };
  typed.oninput = () => {
    const v = typed.value.trim() === '' ? NaN : Number(typed.value);
    const ok = Number.isInteger(v) && v >= lo && v <= hi;
    value = ok ? v : null;
    typed.classList.toggle('invalid', !ok);
    if (ok) range.value = v;
  };
  return {
    node: h('div', { class: 'stack' },
      h('div', { class: 'slider-row' }, h('strong', { class: 'end' }, lo), range, h('strong', { class: 'end' }, hi)),
      h('div', { class: 'slider-type' }, h('label', { for: 'typed' }, 'Or type a number:'), typed, h('span', { class: 'mute' }, `(${lo} to ${hi})`))),
    read: () => value === null ? { error: `Enter a whole number from ${lo} to ${hi}.` } : { submission: value },
  };
}

// One box per blank, in the prompt where the blank is; the answer is the list of texts. Some may stay empty, not all.
// It draws the prompt itself (`prompt`), so render() leaves its own out. Enter moves to the next box, and sends from the last.
function fillBlanks(q, mine, changed) {
  const n = q.blanks;
  const boxes = Array.from({ length: n }, (_, i) => h('input', {
    type: 'text', class: 'blank-box', maxlength: 128, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false',
    enterkeyhint: i < n - 1 ? 'next' : 'send', 'aria-label': n > 1 ? `Blank ${i + 1} of ${n}` : 'Blank',
    oninput: () => changed(filled()),
    onkeydown: (e) => {
      // the Enter that confirms a word in an input method (Japanese, Chinese…) is not a request to move on
      if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      boxes[i + 1] ? boxes[i + 1].focus() : submit();
    },
  }));
  if (Array.isArray(mine)) boxes.forEach((box, i) => { box.value = mine[i] ?? ''; });
  const filled = () => boxes.some(box => box.value.trim());
  changed(filled());
  // rich() numbers the blanks as the server does, so box i always lands in blank i. A blank on a ``` fence line is
  // never drawn: its box goes under the prompt, labelled with its number, rather than going missing.
  const placed = new Set();
  const prompt = h('div', { class: 'prompt' }, ...rich(q.prompt, (i) => boxes[i] ? (placed.add(i), boxes[i]) : '___'));
  const unplaced = boxes.map((box, i) => [box, i]).filter(([, i]) => !placed.has(i));
  if (unplaced.length) placed.forEach(i => { boxes[i].placeholder = String(i + 1); });  // so the numbers line up
  return {
    prompt,
    node: unplaced.length ? h('div', { class: 'stack' }, unplaced.map(([box, i]) =>
      h('label', { class: 'stack' }, h('span', { class: 'mute small' }, `Blank ${i + 1}`), box))) : '',
    read: () => filled() ? { submission: boxes.map(box => box.value) } : { error: 'Fill in at least one blank first.' },
  };
}

// q.options is [{index, text}] in the session's shuffled order; the answer is the list of `index` values.
// blocks you drag into order; the arrow buttons do the same thing from the keyboard or a screen reader.
// The held block eases after the pointer and grows; the rest shrink back a little and glide out of its way.
function orderList(q, mine) {
  let ordered = Array.isArray(mine) ? [...mine] : q.options.map(o => o.index);
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const ease = 'cubic-bezier(.2, .8, .2, 1)';
  const list = h('div', { class: 'blocks' });
  const slot = h('div', { class: 'slot', 'aria-hidden': 'true' });  // dashed outline where the held block will land
  const label = (id) => orderLabel(q, id);
  const blocksInList = () => [...list.querySelectorAll(':scope > .block')];

  const parts = new Map();  // id -> its block and the pieces that change
  for (const id of ordered) {
    const num = h('span', { class: 'num' });
    const up = h('button', { class: 'btn small', type: 'button', 'aria-label': `Move "${label(id)}" up`, onclick: () => move(id, -1) }, '↑');
    const down = h('button', { class: 'btn small', type: 'button', 'aria-label': `Move "${label(id)}" down`, onclick: () => move(id, 1) }, '↓');
    const block = h('div', { class: 'block', 'data-id': id },
      h('span', { class: 'grip', 'aria-hidden': 'true' }, '⠿'), num, h('span', { class: 'text' }, label(id)), up, down);
    parts.set(id, { block, num, up, down });
    list.append(block);
  }

  function renumber() {
    blocksInList().forEach((b, pos, all) => {
      const p = parts.get(Number(b.dataset.id));
      p.num.textContent = pos + 1 + '.';
      p.up.disabled = pos === 0;
      p.down.disabled = pos === all.length - 1;
    });
  }

  // FLIP: note where every block is, change the DOM, then slide each one from its old spot to its new one
  function flip(change, skip, pop) {
    const blocks = blocksInList().filter(b => b !== skip);
    const before = new Map(blocks.map(b => [b, b.getBoundingClientRect().top]));
    change();
    for (const b of blocks) {
      const dy = before.get(b) - b.getBoundingClientRect().top;
      if (!dy || calm) continue;
      b.getAnimations().forEach(a => a.cancel());
      const frames = b === pop
        ? [{ transform: `translateY(${dy}px)`, scale: 1.04 }, { transform: 'none', scale: 1 }]
        : [{ transform: `translateY(${dy}px)` }, { transform: 'none' }];
      b.animate(frames, { duration: b === pop ? 280 : 220, easing: ease });
    }
  }

  function move(id, d) {
    const pos = ordered.indexOf(id), to = pos + d;
    if (to < 0 || to >= ordered.length) return;
    [ordered[pos], ordered[to]] = [ordered[to], ordered[pos]];
    const p = parts.get(id);
    flip(() => { for (const i of ordered) list.append(parts.get(i).block); }, null, p.block);
    renumber();
    (d < 0 && !p.up.disabled ? p.up : p.down.disabled ? p.up : p.down).focus();  // moving the node drops focus
  }

  // --- dragging ---
  let held = null, grabY = 0, pointerY = 0, drawnY = 0, frame = 0;
  const listTop = () => list.getBoundingClientRect().top;

  list.addEventListener('pointerdown', (e) => {
    const block = e.target.closest('.block');
    if (!block || e.target.closest('button') || e.button !== 0) return;
    block.getAnimations().forEach(a => a.cancel());
    held = block;
    grabY = e.clientY - block.getBoundingClientRect().top;
    pointerY = drawnY = e.clientY;
    slot.style.height = block.offsetHeight + 'px';
    slot.style.top = block.offsetTop + 'px';
    list.prepend(slot);  // first in the DOM, so every block paints over it
    list.classList.add('sorting');
    block.classList.add('dragging');
    list.setPointerCapture(e.pointerId);  // capture on the list: the block itself moves in the DOM
    frame = requestAnimationFrame(tick);
  });

  list.addEventListener('pointermove', (e) => {
    if (!held) return;
    pointerY = e.clientY;
    // the held block's middle decides where it goes, so it swaps as soon as it covers half a neighbour
    const mid = pointerY - grabY + held.offsetHeight / 2 - listTop();
    const others = blocksInList().filter(b => b !== held);
    const next = others.find(b => mid < b.offsetTop + b.offsetHeight / 2) || null;
    if (next !== held.nextElementSibling) {
      flip(() => list.insertBefore(held, next), held);
      slot.style.top = held.offsetTop + 'px';
      renumber();
    }
  });

  // each frame the block covers part of the distance to the pointer, which is what makes it feel floaty
  function tick() {
    if (!held) return;
    if (pointerY < 60) window.scrollBy(0, -10);
    else if (pointerY > innerHeight - 60) window.scrollBy(0, 10);
    drawnY += (pointerY - drawnY) * (calm ? 1 : 0.3);
    held.style.transform = `translateY(${drawnY - grabY - listTop() - held.offsetTop}px)`;
    frame = requestAnimationFrame(tick);
  }

  const drop = () => {
    if (!held) return;
    cancelAnimationFrame(frame);
    const block = held;
    held = null;
    const offset = block.getBoundingClientRect().top - (listTop() + block.offsetTop);
    block.style.transform = '';
    block.classList.remove('dragging');
    list.classList.remove('sorting');
    slot.remove();
    ordered = blocksInList().map(b => Number(b.dataset.id));
    renumber();
    if (!calm && offset) {
      block.classList.add('settling');  // stay on top of the others while it lands
      block.animate([{ transform: `translateY(${offset}px)` }, { transform: 'none' }], { duration: 300, easing: 'cubic-bezier(.3, 1.3, .5, 1)' })
        .finished.then(() => block.classList.remove('settling'), () => block.classList.remove('settling'));
    }
  };
  list.addEventListener('pointerup', drop);
  list.addEventListener('pointercancel', drop);

  renumber();
  return {
    node: h('div', { class: 'stack' }, h('div', { class: 'mute small' }, 'Drag the blocks into order, first at the top (or use the arrow buttons).'), list),
    read: () => ({ submission: ordered }),
  };
}

const inputs = { mcq: choices, msq: choices, frq: freeResponse, slider, order: orderList, fib: fillBlanks };

const orderLabel = (q, index) => q.options.find(o => o.index === index).text;

// The saved answer in words, for the "Answer sent" screen.
function answerText(q, mine) {
  if (q.type === 'frq') return mine;
  if (q.type === 'slider') return String(mine);
  if (q.type === 'order') return mine.map(i => orderLabel(q, i)).join('  →  ');
  if (q.type === 'mcq') return q.options[mine];
  if (q.type === 'fib') return mine.length === 1 ? mine[0] : mine.map(t => t || '–').join(' | ');  // the spec's one-line text
  return mine.map(i => q.options[i]).join(', ');
}

// ---- the question screen ----

function question(msg) {
  const same = S.msg && S.msg.question.question_id === msg.question.question_id;
  S.msg = msg; S.group = msg.session.group_name;
  if (same && S.editing) return;  // a resend of the same question: keep what they are typing
  S.saved = msg.saved;
  S.editing = S.saved === null;
  render();
}

function saved(ack) {
  if (!S.msg || ack.question_id !== S.msg.question.question_id) return;
  S.saved = ack.submission;
  S.editing = false;
  render();
}

function render() {
  const q = S.msg.question;
  const done = S.saved !== null && !S.editing;
  const head = [whoLine(),
    h('div', { class: 'row split' }, h('span', { class: 'mute' }, `Question ${q.position} of ${q.total}`), h('span', { class: 'pill live' }, 'Live')),
    h('div', { class: 'prog', role: 'progressbar', 'aria-valuemin': 0, 'aria-valuemax': q.total, 'aria-valuenow': q.position - (done ? 0 : 1) },
      h('div', { style: `width:${(q.position - 1 + (done ? 1 : 0)) / q.total * 100}%` }))];
  if (done) {
    S.input = null;
    return show(h('div', { class: 'phone' }, ...head,
      h('div', { class: 'center stack' },
        h('div', { class: 'big', 'aria-hidden': 'true' }, '✓'), h('h2', { style: 'margin:0' }, 'Answer sent'),
        h('div', { class: 'ans', style: 'text-align:left' }, h('div', {}, h('small', {}, 'Your answer'), ...rich(answerText(q, S.saved)))),
        h('p', { class: 'mute', style: 'margin:0' }, 'Waiting for the next question. You can change your answer until the question closes.'),
        h('div', {}, h('button', { class: 'btn', onclick: () => { S.editing = true; render(); } }, 'Change answer')))));
  }
  const send = h('button', { class: 'btn pri', onclick: submit }, S.saved !== null ? 'Update answer' : 'Submit answer');
  S.input = inputs[q.type](q, S.saved, (ok) => { send.disabled = !ok; });
  show(h('div', { class: 'phone' }, ...head,
    h('div', { class: 'row' }, tagPill(q.type)),
    S.input.prompt || h('div', { class: 'prompt' }, ...rich(q.prompt)),
    S.input.node, send,
    h('div', { id: 'status', class: 'status', role: 'status' })));
}

function submit() {
  const { submission, error } = S.input.read();
  if (error) return setStatus(error, 'warn');
  if (!ws || ws.readyState !== 1) return setStatus('Not connected yet: try again in a moment.', 'warn');
  ws.send(JSON.stringify({ type: 'answer', question_id: S.msg.question.question_id, submission, fingerprint: fp }));
  setStatus('Sending…');
}

// ---- signing in ----

function start(account) {
  S.account = account;
  $('#logout').hidden = false;
  lobby();
}

function signIn() { show(signInForm(auth, 'participant', start, register)); }
function register() { show(registerForm(auth, start, signIn)); }

showAddress('Network');
(async () => {
  const account = await auth.account();
  if (account) start(account); else signIn();
})();
