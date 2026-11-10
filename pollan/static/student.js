const auth = makeAuth('pollan.student', 'user');
const app = $('#app');
const fp = fingerprint();
let ws = null, current = null;  // current = the question message on screen, plus its input

$('#logout').onclick = () => { auth.clear(); location.reload(); };

function status(text, cls = 'muted') {
  const el = $('#status');
  if (el) { el.textContent = text; el.className = 'status ' + cls; }
}

function show(...nodes) { app.replaceChildren(...nodes); }

function waiting(text) {
  current = null;
  show(h('div', { class: 'card' }, h('h2', {}, text), h('p', { class: 'muted' }, 'This page updates by itself.')));
}

function send(msg) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(msg)); }

function submit() {
  const q = current.question;
  const { submission, error } = current.input.read();
  if (error) return status(error, 'warn');
  send({ type: 'answer', question_id: q.question_id, submission, fingerprint: fp });
}

// ---- one input per question type: input(q, mine) returns { node, read() }, and read() returns
// { submission } for the server or { error } for the student. Add a type here and in qtypes.py. ----

function choices(q, mine) {
  const multi = q.type === 'msq';
  let picked = new Set(Array.isArray(mine) ? mine : []);
  const node = h('div', {}, q.options.map((text, i) => {
    const b = h('button', { class: 'option' + (picked.has(i) ? ' on' : ''), type: 'button', 'aria-pressed': String(picked.has(i)) }, text);
    b.onclick = () => {
      if (multi) picked.has(i) ? picked.delete(i) : picked.add(i);
      else picked = new Set([i]);
      b.parentNode.querySelectorAll('.option').forEach((x, j) => {
        x.classList.toggle('on', picked.has(j));
        x.setAttribute('aria-pressed', picked.has(j));
      });
    };
    return b;
  }));
  return {
    node,
    read() {
      const submission = [...picked].sort((a, b) => a - b);
      return submission.length ? { submission } : { error: 'Pick an option.' };
    },
  };
}

function freeResponse(q, mine) {
  const box = h('textarea', { rows: 4, maxlength: 512, placeholder: 'Your answer (up to 512 characters)' });
  box.value = typeof mine === 'string' ? mine : '';
  return { node: box, read: () => ({ submission: box.value }) };
}

// min on the left, max on the right, plus a number box for anyone who cannot use a slider
function slider(q, mine) {
  const [lo, hi] = q.options;
  let sliderVal = Array.isArray(mine) ? mine[0] : Math.round((lo + hi) / 2);
  const range = h('input', { type: 'range', min: lo, max: hi, step: 1, value: sliderVal, 'aria-label': `Slider from ${lo} to ${hi}` });
  const typed = h('input', { type: 'number', min: lo, max: hi, step: 1, value: sliderVal, id: 'typed', inputmode: 'numeric' });
  range.oninput = () => { sliderVal = Number(range.value); typed.value = sliderVal; typed.classList.remove('invalid'); };
  typed.oninput = () => {
    const v = typed.value.trim() === '' ? NaN : Number(typed.value);
    const ok = Number.isInteger(v) && v >= lo && v <= hi;
    sliderVal = ok ? v : null;
    typed.classList.toggle('invalid', !ok);
    if (ok) range.value = v;
  };
  const node = h('div', {},
    h('div', { class: 'slider-row' }, h('strong', { class: 'end' }, lo), range, h('strong', { class: 'end' }, hi)),
    h('div', { class: 'slider-type' }, h('label', { for: 'typed' }, 'Or type a number:'), typed,
      h('span', { class: 'muted' }, `(${lo} to ${hi})`)));
  return {
    node,
    read: () => sliderVal === null ? { error: `Enter a whole number from ${lo} to ${hi}.` } : { submission: [sliderVal] },
  };
}

// blocks you drag into order; the arrow buttons do the same thing from the keyboard or a screen reader
function orderList(q, mine) {
  let ordered = Array.isArray(mine) ? [...mine] : [...q.ids];
  const list = h('div', { class: 'blocks' });
  const label = (id) => q.options[q.ids.indexOf(id)];
  function draw(focusId, focusDir) {
    list.replaceChildren(...ordered.map((id, pos) => {
      const up = h('button', { class: 'secondary', type: 'button', 'aria-label': `Move "${label(id)}" up`, disabled: pos === 0, onclick: () => move(pos, -1) }, '↑');
      const down = h('button', { class: 'secondary', type: 'button', 'aria-label': `Move "${label(id)}" down`, disabled: pos === ordered.length - 1, onclick: () => move(pos, 1) }, '↓');
      const block = h('div', { class: 'block', 'data-id': id },
        h('span', { class: 'grip', 'aria-hidden': 'true' }, '⠿'), h('span', { class: 'muted' }, pos + 1 + '.'),
        h('span', { class: 'text' }, label(id)), up, down);
      if (id === focusId) setTimeout(() => (focusDir < 0 && !up.disabled ? up : down.disabled ? up : down).focus());
      return block;
    }));
  }
  function move(pos, d) {
    const id = ordered[pos];
    [ordered[pos], ordered[pos + d]] = [ordered[pos + d], ordered[pos]];
    draw(id, d);
  }
  let dragging = null;
  list.addEventListener('pointerdown', (e) => {
    const block = e.target.closest('.block');
    if (!block || e.target.closest('button')) return;
    dragging = block;
    block.classList.add('dragging');
    list.setPointerCapture(e.pointerId);  // capture on the list: the block itself moves in the DOM
  });
  list.addEventListener('pointermove', (e) => {
    if (!dragging) return;
    const others = [...list.children].filter(c => c !== dragging);
    const next = others.find(c => { const r = c.getBoundingClientRect(); return e.clientY < r.top + r.height / 2; });
    if ((next || null) !== dragging.nextElementSibling) list.insertBefore(dragging, next || null);
  });
  const drop = () => {
    if (!dragging) return;
    ordered = [...list.children].map(c => Number(c.dataset.id));
    dragging = null;
    draw();
  };
  list.addEventListener('pointerup', drop);
  list.addEventListener('pointercancel', drop);
  draw();
  const node = h('div', {}, h('div', { class: 'muted' }, 'Drag the blocks into order, first at the top (or use the arrow buttons).'), list);
  return { node, read: () => ({ submission: ordered }) };
}

const inputs = { mcq: choices, msq: choices, frq: freeResponse, slider, order: orderList };

function question(msg) {
  const q = msg.question;
  if (current && current.question.question_id === q.question_id) return;  // keep what they are typing
  const input = inputs[q.type](q, msg.my_answer);
  current = { ...msg, input };
  show(h('div', { class: 'card' },
    h('div', { class: 'qhead' }, h('span', { class: 'muted' }, `Question ${q.position}`), tagPill(q.type)),
    h('div', { class: 'question' }, q.prompt), input.node,
    h('div', { class: 'row' }, h('button', { onclick: submit }, msg.my_answer ? 'Change answer' : 'Submit')),
    h('div', { id: 'status', class: 'status muted' },
      msg.my_answer ? 'Your answer is saved. You can change it until the question closes.' : '')));
}

const ackText = {
  ok: ['Answer saved. You can change it until the question closes.', 'good'],
  closed: ['Too late: that question is closed.', 'bad'],
  not_member: ['You are not in this session’s group.', 'bad'],
  invalid: ['That answer is not valid.', 'warn'],
  no_session: ['There is no session for you right now.', 'bad'],
};

function connect() {
  ws = new WebSocket(auth.wsUrl('/ws/student'));
  ws.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    if (msg.type === 'waiting') waiting('Waiting for your session to start…');
    else if (msg.type === 'ended') waiting('This session has ended. Thank you!');
    else if (msg.type === 'question') question(msg);
    else if (msg.type === 'ack') status(...(ackText[msg.result] || [msg.result, 'muted']));
  };
  ws.onclose = (e) => {
    if (e.code === 4401) { auth.clear(); return location.reload(); }
    waiting('Connection lost, reconnecting…');
    setTimeout(connect, 1500);
  };
}

async function start(user) {
  $('#who').textContent = user.name;
  $('#logout').hidden = false;
  waiting('Connecting…');
  connect();
}

(async () => {
  const user = await auth.user();
  if (user) start(user); else show(loginCard(auth, 'user', start));
})();
