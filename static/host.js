const auth = makeAuth('pollan.host', 'host');
const app = $('#app');
let ws = null, openSid = null, reveal = false, blocked = [];
let host = null;     // the signed-in host's account
let redraw = null;   // draws the view on screen again from the data it already has; null means fetch it again (route)

$('#logout').onclick = () => auth.logout();
$('#stop-server').onclick = () => stopServer();

function closeSocket() { if (ws) { ws.onclose = null; ws.close(); ws = null; } openSid = null; }
function show(...nodes) { app.replaceChildren(...nodes); }
const groupLabel = (g) => g || 'No group (anyone signed in)';
const nameWithEmail = (p) => `${fullName(p)} (${p.email})`;

// ---- presenter mode (spec: *Pages*) ----
// For sharing this screen with participants: no name, email, roster, device warning or attendance figure is drawn,
// bars show percentages and the type is bigger. Views leave those parts out rather than hiding them with CSS, so
// nothing can show while the screen is shared. The page still receives everything. Stored per browser.

const PRESENTER_KEY = 'pollan.presenter';
function savedPresenter() {
  try { return localStorage.getItem(PRESENTER_KEY) === '1'; } catch { return false; }
}
let presenter = savedPresenter();  // kept apart from storage so the mode still works when localStorage is blocked
const presenting = () => presenter;
// A person as shown on screen: name and email, or null in presenter mode. Every view that names someone uses it.
const person = (p) => (presenter ? null : nameWithEmail(p));

function setPresenter(on, remember = true) {
  presenter = on;
  if (remember) {
    try { on ? localStorage.setItem(PRESENTER_KEY, '1') : localStorage.removeItem(PRESENTER_KEY); } catch { /* just not remembered */ }
  }
  applyPresenter();
  if (redraw) redraw(); else if (host) route();
}

// The parts of the page outside the views: the body class (bigger type), the header toggle and the host's own name.
function applyPresenter() {
  document.body.classList.toggle('presenting', presenter);
  const toggle = $('#presenter');
  toggle.setAttribute('aria-pressed', String(presenter));
  toggle.textContent = presenter ? 'Exit presenter mode' : 'Presenter mode';
  $('#who').textContent = host && !presenter ? `Host · ${fullName(host)}` : 'Host';
}

$('#presenter').onclick = () => setPresenter(!presenter);
// P toggles presenter mode and Esc leaves it, except while typing in a field.
document.addEventListener('keydown', (e) => {
  if (!host || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.target.closest && e.target.closest('input, textarea, select, [contenteditable]')) return;
  if (e.key === 'Escape' && presenter) setPresenter(false);
  else if (e.key === 'p' || e.key === 'P') setPresenter(!presenter);
});
// another tab changed it
window.addEventListener('storage', (e) => { if (e.key === PRESENTER_KEY && savedPresenter() !== presenter) setPresenter(savedPresenter(), false); });
applyPresenter();

// The "storage unavailable" banner (a 503 from next or end). It stays up across re-renders until a call works.
function banner(text) {
  const el = $('#banner');
  el.hidden = !text;
  el.replaceChildren(...(text ? [h('b', {}, 'Storage unavailable'), text] : []));
}

// A server error as nodes: its message, and the input at fault when there is one.
function errorNodes(e) {
  return [e.message, e.field ? h('div', { class: 'small mute' }, 'At ', h('code', {}, e.field)) : ''];
}

// the header pill: is anything running?
async function refreshRunning() {
  try {
    const running = (await auth.api('/sessions')).filter(s => s.status === 'running');
    const pill = $('#running');
    pill.className = 'pill' + (running.length ? ' live' : '');
    pill.textContent = running.length ? 'Session running' : 'No session running';
    return running;
  } catch { return []; }
}

async function stopServer() {
  const running = await refreshRunning();
  const warning = running.length
    ? `A session is running (“${running[0].title}”). It stays running and resumes at the next start.\n\nStop the server anyway?`
    : 'Stop the server? Participants and this page lose their connection until it is started again.';
  if (!confirm(warning)) return;
  try {
    await auth.api('/server/stop', { method: 'POST' });
    closeSocket();
    host = null; redraw = null;  // nothing left to redraw, and the presenter shortcuts stop
    $('#presenter').hidden = true;
    $('#bar').hidden = true;
    show(h('div', { class: 'card', style: 'max-width:560px' }, h('h1', {}, 'Server stopping'),
      h('p', { class: 'mute' }, 'Responses are being saved and the server is shutting down. Run start again to bring it back.')));
  } catch (e) { alert(e.message); }
}

// kind: results, attendance or scores. The file name comes from the server's Content-Disposition.
async function download(sid, kind) {
  try {
    const res = await auth.api(`/sessions/${sid}/export/${kind}.csv`, { raw: true });
    const url = URL.createObjectURL(await res.blob());
    const name = (res.headers.get('Content-Disposition') || '').match(/filename="?([^";]+)"?/);
    const a = h('a', { href: url, download: name ? name[1] : `pollan-${sid}-${kind}.csv` });
    document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
  } catch (e) { alert(e.message); }
}

function exportButtons(sid, scored) {
  return h('div', { class: 'row' },
    h('button', { class: 'btn pri', onclick: () => download(sid, 'results') }, 'Export responses'),
    h('button', { class: 'btn', onclick: () => download(sid, 'attendance') }, 'Export attendance'),
    scored ? h('button', { class: 'btn', onclick: () => download(sid, 'scores') }, 'Export scores') : '');
}

// ---- results, shared by the live view and the summary ----

// Few answer choices: horizontal bars. Many (a slider, a long list): a histogram with the axes flipped.
// responded: how many answered. In presenter mode each bar shows its share of them, and a full bar means all of them.
// bars: always horizontal bars, at any number of labels (the histogram sizes its columns against the biggest count).
function chart(labels, counts, good, scale, responded, bars = false) {
  const biggest = Math.max(1, ...counts);
  const pct = (n) => `${responded ? Math.round(n / responded * 100) : 0}%`;
  if (labels.length > 6 && !bars) {
    const step = Math.ceil(labels.length / 12);  // thin out the labels so they stay readable
    const wide = presenting() && labels.length <= 20;  // room for a percentage above each column
    return h('div', { class: 'hist' }, labels.map((label, i) => h('div', { class: 'hist-col', title: `${label}: ${counts[i]}` + (presenting() ? ` (${pct(counts[i])})` : '') },
      h('div', { class: 'hist-count' }, counts[i] ? (wide ? pct(counts[i]) : counts[i]) : ''),
      h('div', { class: 'hist-bar-wrap' }, h('div', { class: 'hist-bar' + (good.includes(i) ? ' good' : ''), style: `height:${counts[i] / biggest * 100}%` })),
      h('div', { class: 'hist-label' }, i % step === 0 ? label : ''))));
  }
  const top = presenting() ? Math.max(1, responded) : scale || biggest;
  return h('div', { class: 'bars' }, labels.map((label, i) => h('div', { class: 'bar' + (good.includes(i) ? ' good' : '') },
    h('div', { class: 'l' }, h('span', {}, label),
      h('span', { class: 'val' }, presenting() ? [h('b', {}, pct(counts[i])), h('small', {}, ` ${counts[i]}`)] : counts[i])),
    h('div', { class: 't' }, h('div', { class: 'f', style: `width:${counts[i] / top * 100}%` })))));
}

// One entry per distinct answer (groups: [{text, count}]), sized by how many participants gave it; a long answer
// is cut short (the full text is in its tooltip and in the answer list below).
function wordCloud(groups) {
  const answers = [...(groups || [])].sort((a, b) => b.count - a.count).slice(0, 40);
  if (!answers.length) return h('p', { class: 'empty' }, 'Answers will appear as a word cloud.');
  const most = answers[0].count;
  return h('div', { class: 'cloud', 'aria-label': 'Word cloud' }, answers.map(({ text, count: n }) => {
    const chars = [...text], shown = chars.length > 60 ? chars.slice(0, 57).join('') + '…' : text;
    const size = (16 + n / most * 34) * Math.min(1, 14 / Math.max(14, [...shown].length) + 0.35) * (presenting() ? 1.6 : 1);
    return h('span', { title: `${text}: ${n}`, style: `font-size:${Math.max(15, size)}px;color:var(--w${wordColor(text)})` }, shown);
  }));
}

// An answer keeps its color as the cloud updates and reorders: the color comes from its text.
function wordColor(text) {
  let hash = 0;
  for (const c of text) hash = (hash * 31 + c.codePointAt(0)) >>> 0;
  return hash % 6 + 1;
}

// The items of an order question in the correct order, which is the order they were written in.
function orderAnswer(items) {
  return h('div', { class: 'order-answer' }, h('b', {}, 'Correct order'), h('ol', {}, items.map(item => h('li', {}, ...rich(item)))));
}

// A question's prompt as nodes. A fib's blanks become markers, numbered when there are several.
function promptNodes(q) {
  if (q.type !== 'fib') return rich(q.prompt);
  const total = blankCount(q.prompt);
  return rich(q.prompt, (i) => h('span', { class: 'blank', role: 'img', 'aria-label': `blank ${i + 1}` }, total > 1 ? String(i + 1) : '  '));
}

// What each blank of a fib accepts, in order. correct: one list of spellings per blank.
function acceptedAnswers(correct) {
  return h('div', { class: 'order-answer' }, h('b', {}, 'Accepted answers'),
    h('ol', {}, correct.map(spellings => h('li', {}, spellings.join('  ·  ')))));
}

// latest: [{email, first_name, last_name, text, timestamp, credit?}], newest first, up to 500; a scored fib's entries
// carry credit, shown with 2 decimals when showCredit. Presenter mode shows the texts alone.
function responseList(latest, tall = false, showCredit = false) {
  if (!latest.length) return h('p', { class: 'mute' }, 'Answers will appear here.');
  return h('div', { class: 'ans' + (tall ? ' tall' : ''), tabindex: 0, 'aria-label': 'Answers' }, latest.map(r => {
    const who = person(r);
    const credit = showCredit && r.credit !== undefined ? h('span', { class: 'credit' }, `Credit ${r.credit.toFixed(2)}`) : '';
    return h('div', {}, ...rich(r.text), who || credit ? h('small', {}, credit, who && credit ? ' · ' : '', who || '') : '');
  }));
}

// How written answers are shown: 'cloud', 'list' or 'both'. Stored per browser, like the theme.
const ANSWERS_VIEW_KEY = 'pollan.answersView';
let answersView = 'both';
try { answersView = localStorage.getItem(ANSWERS_VIEW_KEY) || 'both'; } catch { /* the default */ }

// A row of buttons, one pressed, in unit A's .seg style. options: [[value, label], ...]. Each button carries
// its value in data-value, so a caller can mark another one pressed without rebuilding the row (and losing focus).
function segmented(options, current, onPick, label) {
  return h('div', { class: 'seg', role: 'group', 'aria-label': label },
    options.map(([value, text]) => h('button', { type: 'button', 'data-value': value, 'aria-pressed': String(value === current), onclick: () => onPick(value) }, text)));
}

// The written-answer list (spec: *Tallies*): a word cloud from groups, the latest list, or both, as the host picks.
// The choice is page-wide: picking it in one card changes every card. Only the cloud and list are redrawn, so the
// button just pressed keeps focus. showCredit: show each entry's credit, when it has one.
function writtenAnswers(tally, showCredit = false) {
  const seg = segmented([['cloud', 'Word cloud'], ['list', 'List'], ['both', 'Both']], answersView, pickAnswersView, 'Show answers as');
  const body = h('div', {});
  const holder = h('div', { class: 'written' }, h('div', { class: 'answers-head' }, h('h2', {}, 'Answers'), seg), body);
  holder.showView = () => {
    for (const button of seg.children) button.setAttribute('aria-pressed', String(button.dataset.value === answersView));
    body.replaceChildren(
      answersView === 'list' ? '' : wordCloud(tally.groups),
      answersView === 'cloud' ? '' : responseList(tally.latest, answersView === 'list', showCredit));
  };
  holder.showView();
  return holder;
}

function pickAnswersView(v) {
  answersView = v;
  try { localStorage.setItem(ANSWERS_VIEW_KEY, v); } catch { /* just not remembered */ }
  for (const holder of app.querySelectorAll('.written')) holder.showView();
}

// Whether a question has an answer to show: a non-empty `correct`, a slider's number, or any order question.
function hasCorrect(q) {
  if (q.type === 'order') return true;
  return Array.isArray(q.correct) ? q.correct.length > 0 : q.correct !== null && q.correct !== undefined;
}

// Every question type's tally, for the live view and the summary. reveal: mark the correct answer.
// scale: the bar length that means "everyone" (the summary uses the number who responded).
// responded: how many answered, for presenter mode's percentages.
function tallyView(question, tally, options = {}) {
  // mean_credit is present only on a scored question, and null with no responses. It hints at the answer, so it waits for reveal.
  const credit = options.reveal === false ? null : tally.mean_credit ?? null;
  return h('div', {}, typeTally(question, tally, options),
    credit === null ? '' : h('p', { class: 'mute' }, `Average credit: ${Math.round(credit * 100)}%`));
}

function typeTally(question, tally, { reveal = true, scale, responded = 0 } = {}) {
  const type = question.type;
  if (type === 'mcq' || type === 'msq') return chart(tally.labels, tally.counts, reveal ? tally.correct : [], scale, responded);
  if (type === 'slider') {
    if (!tally.values.length) return h('p', { class: 'empty' }, 'Nobody has answered yet.');
    const good = reveal && tally.correct !== null ? tally.values.map(([v], i) => v === tally.correct ? i : -1).filter(i => i >= 0) : [];
    return h('div', {}, chart(tally.values.map(([v]) => String(v)), tally.values.map(([, n]) => n), good, scale, responded),
      reveal && tally.correct !== null ? h('p', { class: 'mute' }, `Answer: ${tally.correct}`) : '');
  }
  if (type === 'order') {
    // the participants' order, by average position; the labels come in the correct order, so that stays hidden until revealed
    const rows = tally.labels.map((label, i) => [label, tally.mean_position[i]])
      .sort((a, b) => (a[1] ?? Infinity) - (b[1] ?? Infinity));
    return h('div', {},
      h('div', { class: 'scroll' }, h('table', { class: 'order-table' },
        h('thead', {}, h('tr', {}, h('th', {}, 'Item'), h('th', {}, 'Average position'))),
        h('tbody', {}, rows.map(([label, mean]) => h('tr', {}, h('td', {}, ...rich(label)), h('td', {}, mean === null ? '–' : mean.toFixed(1))))))),
      reveal ? orderAnswer(tally.labels) : '');
  }
  if (type === 'fib' && tally.right) {
    // scored: one bar per blank, the share of those who responded that got it right. Like mean_credit, the bars,
    // each answer's credit and the accepted spellings hint at the answer, so they wait for reveal.
    if (!reveal) return writtenAnswers(tally);
    const labels = tally.right.map((_, i) => tally.blanks > 1 ? `Blank ${i + 1} right` : 'Right');
    // up to 10 blanks, each a share of those who responded: horizontal bars, whatever the count
    return h('div', {}, chart(labels, tally.right, [], Math.max(1, responded), responded, true),
      Array.isArray(question.correct) && question.correct.length ? acceptedAnswers(question.correct) : '',
      writtenAnswers(tally, true));
  }
  return writtenAnswers(tally);
}

// ---- run: start a session, or continue one ----

async function runTab() {
  closeSocket();
  const [polls, groups, running] = await Promise.all([auth.api('/polls'), auth.api('/groups'), refreshRunning()]);
  const group = h('select', {}, groups.map(g => h('option', { value: g.group_id }, `${g.name} (${g.size} participants)`)),
    h('option', { value: '' }, 'No group (anyone signed in)'));
  const poll = h('select', {}, polls.map(p => h('option', { value: p.poll_id }, `${p.title} (${p.question_count} questions)`)));
  const error = h('div', { class: 'err', role: 'alert' });
  const go = async () => {
    error.textContent = '';
    try {
      const s = await auth.api('/sessions', { method: 'POST', body: { poll_id: +poll.value, group_id: group.value ? +group.value : null } });
      location.hash = '#/run/' + s.session_id;
    } catch (e) { error.replaceChildren(...errorNodes(e)); }
  };
  const runningRow = (s) => h('tr', {},
    h('td', {}, h('b', {}, s.title), h('div', { class: 'mute' }, `${groupLabel(s.group_name)} · started ${fmtTime(s.start_time)}`)),
    h('td', { style: 'text-align:right' }, h('div', { class: 'row', style: 'justify-content:flex-end' },
      h('a', { class: 'btn pri small', href: '#/run/' + s.session_id }, 'Continue'),
      h('button', { class: 'btn danger small', onclick: () => stop(s.session_id) }, 'End'))));
  const resume = running.length ? h('div', { class: 'card', style: 'max-width:720px;margin-bottom:16px' }, h('h2', {}, 'Running now'),
    h('p', { class: 'mute', style: 'margin-top:0' }, 'Sessions carry on after the server restarts. Continue it, or end it to see its results.'),
    h('div', { class: 'scroll' }, h('table', {}, h('tbody', {}, running.map(runningRow))))) : '';
  show(resume, h('div', { class: 'card', style: 'max-width:560px' }, h('h1', {}, 'Start a session'),
    polls.length ? h('div', { class: 'stack' },
      h('p', { class: 'mute', style: 'margin:0' }, 'Only participants in the selected group can answer. A session with no group takes anyone signed in.'),
      field('Group', group), field('Poll', poll), error, h('div', {}, h('button', { class: 'btn pri', onclick: go }, 'Start poll')))
      : h('p', { class: 'mute' }, 'No polls yet. Add one in the ', h('a', { href: '#/polls' }, 'Polls'), ' tab.')));
}

async function stop(sid) {
  if (!confirm('End this session? Participants can no longer answer.')) return;
  try { await auth.api('/sessions/current/end', { method: 'POST' }); banner(null); location.hash = '#/results/' + sid; }
  catch (e) { if (e.status === 503) banner('The session couldn’t end because responses couldn’t be saved. Try again.'); else alert(e.message); }
}

async function next() {
  try { await auth.api('/sessions/current/next', { method: 'POST' }); banner(null); reveal = false; }
  catch (e) { if (e.status === 503) banner('The next question couldn’t open because responses couldn’t be saved. Try again.'); else alert(e.message); }
}

function liveSession(sid) {
  closeSocket();
  openSid = sid; reveal = false; blocked = [];
  show(h('div', { class: 'card' }, h('p', { class: 'mute' }, 'Connecting…')));
  refreshRunning();
  let lastView = null, lastQid = null, frame = 0;
  // a burst of updates is drawn once per frame, with the newest; nothing is drawn once the page has moved on
  const draw = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; if (openSid === sid) renderLive(lastView); }); };
  ws = auth.socket('/ws/session/current/host');
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.type === 'results') {
      if (m.question.question_id !== lastQid) { lastQid = m.question.question_id; reveal = false; }
      lastView = m; draw();
    } else if (m.type === 'fingerprint_alert' && m.blocked) { blocked.push(m); if (lastView) draw(); }
    else if (m.type === 'session_ended') { closeSocket(); location.hash = '#/results/' + sid; }
  };
  ws.onclose = (e) => {
    ws = null;
    if (openSid !== sid) return;
    if (e.code === 4410 || e.code === 4404) { location.hash = '#/results/' + sid; return; }
    if (e.code === 4401) { auth.clear(); location.reload(); return; }
    setTimeout(() => { if (openSid === sid) liveSession(sid); }, 1500);  // reconnect after a server restart
  };
}

// The live view is rebuilt on every `results` message. Keep the host's place in the written-answer list across it:
// how far the list is scrolled, and focus on the list or on the view switch.
function keepingPlace(render) {
  const list = app.querySelector('.live-card .written .ans');  // only the live view's, not the tab it replaces
  const top = list ? list.scrollTop : 0;
  const focused = document.activeElement;
  const onList = list !== null && focused === list;
  const button = focused && focused.closest('.live-card .written .seg') ? focused.dataset.value : null;
  render();
  const newList = app.querySelector('.live-card .written .ans');
  if (newList) newList.scrollTop = top;
  const again = onList ? newList : button ? app.querySelector(`.live-card .written .seg [data-value="${button}"]`) : null;
  if (again) again.focus({ preventScroll: true });
}

function renderLive(v) {
  keepingPlace(() => drawLive(v));
}

function drawLive(v) {
  redraw = () => renderLive(v);
  const s = v.session, q = v.question;
  const names = Object.fromEntries(v.people.map(p => [p.email, nameWithEmail(p)]));
  const nameOf = (e) => names[e] || e;
  const flags = [];
  // device warnings name people, so presenter mode draws none (the summary still has the device report)
  if (!presenting() && v.shared_devices.length) {
    flags.push(h('div', { class: 'flag', role: 'alert' }, h('b', {}, 'Shared device detected'),
      v.shared_devices.map(d => d.emails.map(nameOf).join(' and ')).join('; '),
      ' answered from the same device. Review before exporting attendance.'));
  }
  if (!presenting() && blocked.length) {
    flags.push(h('div', { class: 'flag', role: 'alert' }, h('b', {}, 'Device blocked'),
      blocked.map(a => `${nameOf(a.email)} tried to answer from ${a.also_seen_as.map(nameOf).join(' and ')}’s device`).join('; '), '.'));
  }
  const last = q.position === q.total;
  const main = h('div', { class: 'card live-card' },
    h('div', { class: 'row split' }, h('div', { class: 'row' }, h('span', { class: 'pill live' }, 'Live'), tagPill(q.type)),
      h('span', { class: 'mute' }, `Question ${q.position} of ${q.total} · ${s.title} · ${groupLabel(s.group_name)}`)),
    h('div', { class: 'prompt host-prompt' }, ...promptNodes(q)),
    tallyView(q, v.tally, { reveal, responded: v.responded }),
    h('div', { class: 'row split footer-row' },
      h('div', {}, h('b', {}, v.roster_size === null ? `${v.responded} answered` : `${v.responded} of ${v.roster_size} answered`),
        h('div', { class: 'mute small' }, `${v.connected} connected`)),
      h('div', { class: 'row' },
        hasCorrect(q) ? h('button', { class: 'btn', 'aria-pressed': String(reveal), onclick: () => { reveal = !reveal; renderLive(v); } }, reveal ? 'Hide answer' : 'Show answer') : '',
        h('button', { class: last ? 'btn danger' : 'btn', onclick: () => stop(s.session_id) }, 'End session'),
        last ? '' : h('button', { class: 'btn pri', onclick: next }, 'Next question'))));
  // presenter mode leaves out the roster: only the question and its results
  if (presenting()) return show(main);
  const flagged = new Set(v.shared_devices.flatMap(d => d.emails));
  const who = h('div', { class: 'card' }, h('h2', {}, 'Who answered'),
    v.people.length ? h('ul', { class: 'who' }, v.people.map(p => h('li', {},
      h('span', {}, fullName(p), h('span', { class: 'mute small' }, ` ${p.email}`), flagged.has(p.email) ? ' ⚠' : ''),
      h('span', { class: p.answered ? 'yes' : 'no' }, p.answered ? 'Answered' : 'Waiting'))))
      : h('p', { class: 'mute' }, v.roster_size === null ? 'Participants appear here as they join.' : 'Nobody in this group.'));
  show(...flags, h('div', { class: 'grid' }, main, who));
}

// ---- polls: the builder (builder.js) or a poll as JSON ----

const EXAMPLE = JSON.stringify({
  title: 'Week 9: Concurrency check-in',
  questions: [
    { type: 'mcq', prompt: 'Which data structure gives O(1) average lookup by key?', options: ['Linked list', 'Hash table', 'Binary search tree'], correct: [1] },
    { type: 'msq', prompt: 'Which of these can deadlock?', options: ['Two locks taken in opposite orders', 'A single atomic counter', 'A thread waiting on itself'], correct: [0, 2] },
    { type: 'frq', prompt: 'In one or two words: what\'s the hardest part of concurrency?' },
    { type: 'slider', prompt: 'How many threads did your solution use?', min: 1, max: 16, correct: 4 },
    { type: 'order', prompt: 'Order these from fastest to slowest', options: ['$O(1)$', '$O(\\log n)$', '$O(n)$'] },
    { type: 'fib', prompt: 'A ___ is last in, first out; a ___ is first in, first out.', correct: [['stack'], ['queue', 'line']] },
  ],
}, null, 2);
let draft = EXAMPLE;

// A saved poll as JSON to edit: ids and positions dropped, since the server issues them.
function editableJson(poll) {
  return JSON.stringify({ title: poll.title, questions: poll.questions.map(({ question_id, position, ...q }) => q) }, null, 2);
}

function questionList(questions) {
  const choice = (q) => q.type === 'mcq' || q.type === 'msq';
  return h('ol', { class: 'preview' }, questions.map(q => h('li', {},
    h('b', {}, ...promptNodes(q)), h('br'),
    h('span', { class: 'mute' }, TYPE_NAMES[q.type] || q.type,
      choice(q) ? ` · ${q.options.length} options` : '',
      choice(q) && q.correct.length ? ' · correct: ' + q.correct.map(i => q.options[i]).join(', ') : '',
      q.type === 'slider' ? ` · ${q.min} to ${q.max}` + (q.correct !== null ? `, answer ${q.correct}` : '') : '',
      q.type === 'order' ? ` · ${q.options.length} items` : '',
      q.type === 'fib' ? ` · ${blankCount(q.prompt)} blank${blankCount(q.prompt) === 1 ? '' : 's'}` : '',
      q.type === 'fib' && q.correct.length ? ' · accepts: ' + q.correct.map(spellings => spellings.join(' / ')).join('; ') : '',
      ((choice(q) || q.type === 'fib') && !q.correct.length) || (q.type === 'slider' && q.correct === null) ? ' · not scored' : ''))));
}

let pollsMode = 'build';  // the Polls tab's editor: 'build' (the builder) or 'json' (the JSON box)

async function pollsTab() {
  closeSocket();
  refreshRunning();
  const polls = await auth.api('/polls');
  const box = h('textarea', { class: 'code', 'aria-label': 'Poll as JSON', spellcheck: 'false' });
  box.value = draft;
  box.oninput = () => { draft = box.value; };
  const preview = h('div', {}, h('p', { class: 'mute' }, pollsMode === 'build'
    ? 'Pick a saved poll to see its questions, edit it in the builder, rename, copy or delete it.'
    : ['Pick a saved poll to edit it, or save the JSON on the left as a new poll. Each question has a ',
      h('code', {}, 'type'), ': ', Object.entries(TYPE_NAMES).map(([t, n], i) => [i ? ', ' : '', h('code', {}, t), ` (${n.toLowerCase()})`]), '.']));
  const failed = (what, e) => preview.replaceChildren(h('div', { class: 'err', role: 'alert' }, h('b', {}, what), h('br'), ...errorNodes(e)));
  const parsed = () => {
    try { return JSON.parse(box.value); }
    catch (e) { throw Object.assign(new Error('This isn’t valid JSON: ' + e.message), { field: null }); }
  };
  const refresh = async () => { list.replaceWith(list = pollTable(await auth.api('/polls'), select)); };
  const builder = pollsMode === 'build' ? pollBuilder({ onSaved: (p) => { select(p); refresh(); } }) : null;
  // a rename or delete of the poll the builder is editing
  const builderSees = (pollId, title, oldTitle) => { if (builderPollChanged(pollId, title, oldTitle) && builder) builder.redraw(); };
  const toBuilder = (p) => { editInBuilder(p); pollsMode = 'build'; pollsTab(); };

  // a poll the server sent back: show it and offer what can be done with it. The JSON box loads its JSON.
  function select(poll, note) {
    if (pollsMode === 'json') draft = box.value = editableJson(poll);
    const act = (label, attrs, fn) => h('button', { class: 'btn small', ...attrs, onclick: fn }, label);
    const usedNote = { disabled: poll.used, title: poll.used ? 'This poll was used in a session' : null };
    preview.replaceChildren(
      h('div', { class: 'ok' }, h('b', {}, note || poll.title), poll.used ? h('div', { class: 'small mute' }, 'Used in a session: its questions can’t change.') : ''),
      h('div', { class: 'row', style: 'margin:12px 0' },
        pollsMode === 'json' ? act('Save changes', usedNote, async () => {
          try { const p = await auth.api(`/polls/${poll.poll_id}`, { method: 'PUT', body: parsed() }); select(p, `Saved “${p.title}”`); refresh(); }
          catch (e) { failed('Couldn’t save the changes.', e); }
        }) : '',
        // a used poll is frozen, so the builder gets an unused copy, which its Save changes replaces
        poll.used ? act('Edit a copy in the builder', {}, async () => {
          if (!builderMayReplace()) return;
          try { const p = await auth.api(`/polls/${poll.poll_id}/duplicate`, { method: 'POST', body: {} }); toBuilder(p); }
          catch (e) { failed('Couldn’t copy the poll.', e); }
        }) : act('Edit in the builder', {}, () => { if (builderMayReplace()) toBuilder(poll); }),
        act('Rename', {}, async () => {
          const title = prompt('New name for the poll', poll.title);
          if (title === null) return;
          try {
            const p = await auth.api(`/polls/${poll.poll_id}`, { method: 'PATCH', body: { title } });
            builderSees(p.poll_id, p.title, poll.title); select(p, `Renamed to “${p.title}”`); refresh();
          } catch (e) { failed('Couldn’t rename the poll.', e); }
        }),
        act('Duplicate', {}, async () => {
          try { const p = await auth.api(`/polls/${poll.poll_id}/duplicate`, { method: 'POST', body: {} }); select(p, `Made “${p.title}”`); refresh(); }
          catch (e) { failed('Couldn’t duplicate the poll.', e); }
        }),
        act('Delete', { ...usedNote, class: 'btn small danger' }, async () => {
          if (!confirm(`Delete “${poll.title}”?`)) return;
          try {
            await auth.api(`/polls/${poll.poll_id}`, { method: 'DELETE' });
            builderSees(poll.poll_id, null); preview.replaceChildren(h('div', { class: 'ok' }, `Deleted “${poll.title}”.`)); refresh();
          } catch (e) { failed('Couldn’t delete the poll.', e); }
        })),
      questionList(poll.questions));
  }

  const save = async () => {
    try { const p = await auth.api('/polls', { method: 'POST', body: parsed() }); select(p, `Saved “${p.title}”: ${p.questions.length} questions`); refresh(); }
    catch (e) { failed('Couldn’t save this poll.', e); }
  };
  let list = pollTable(polls, select);
  const switcher = h('div', { style: 'margin-bottom:16px' },
    segmented([['build', 'Builder'], ['json', 'JSON']], pollsMode, (v) => { if (v !== pollsMode) { pollsMode = v; pollsTab(); } }, 'Write polls with'));
  const previewCard = h('div', { class: 'card' }, h('h2', {}, 'Preview'), preview);
  if (builder) return show(switcher, h('div', { class: 'grid' }, builder, h('div', {}, previewCard, list)));
  show(switcher, h('div', { class: 'grid halves' },
    h('div', { class: 'card' }, h('h2', {}, 'Poll JSON'),
      h('p', { class: 'mute', style: 'margin-top:0' }, 'Edit the poll below, then save it. Prompts and options can use $LaTeX$ and ``` code blocks.'),
      box, h('div', { class: 'row', style: 'margin-top:12px' },
        h('button', { class: 'btn pri', onclick: save }, 'Save as new poll'),
        h('button', { class: 'btn', onclick: () => { draft = box.value = EXAMPLE; } }, 'Reset example'))),
    previewCard),
    list);
}

function pollTable(polls, select) {
  return h('div', { class: 'card', style: 'margin-top:16px' }, h('h2', {}, 'Saved polls'),
    polls.length ? h('div', { class: 'scroll' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Poll'), h('th', {}, 'Questions'), h('th', {}, 'Used'))),
      h('tbody', {}, polls.map(p => h('tr', {
        class: 'click', tabindex: 0, onclick: async () => {
          select(await auth.api('/polls/' + p.poll_id));
          app.scrollIntoView({ behavior: 'smooth', block: 'start' });
        },
      }, h('td', {}, p.title), h('td', {}, p.question_count), h('td', {}, p.used ? 'yes' : ''))))))
      : h('p', { class: 'mute' }, 'No polls yet.'));
}

// ---- groups: create, rename, delete, and pick members ----

async function groupsTab(gid) {
  closeSocket();
  refreshRunning();
  const [groups, participants] = await Promise.all([auth.api('/groups'), auth.api('/participants')]);
  const name = h('input', { type: 'text', maxlength: 64, placeholder: 'e.g. CS 101 section A' });
  const error = h('div', { class: 'err', role: 'alert' });
  const create = async (e) => {
    e.preventDefault();
    try { const g = await auth.api('/groups', { method: 'POST', body: { name: name.value } }); location.hash = '#/groups/' + g.group_id; }
    catch (err) { formError(error, err, { name }); }
  };
  const list = h('div', { class: 'card' }, h('h2', {}, 'Groups'),
    groups.length ? h('div', { class: 'scroll' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Group'), h('th', {}, 'Participants'), h('th', {}, 'Used'))),
      h('tbody', {}, groups.map(g => h('tr', { class: 'click', tabindex: 0, 'aria-current': g.group_id === gid ? 'true' : null, onclick: () => { location.hash = '#/groups/' + g.group_id; } },
        h('td', {}, g.group_id === gid ? h('b', {}, g.name) : g.name), h('td', {}, g.size), h('td', {}, g.used ? 'yes' : '')))))) : h('p', { class: 'mute' }, 'No groups yet.'),
    h('form', { class: 'stack', style: 'margin-top:16px', onsubmit: create }, field('New group', name), error,
      h('div', {}, h('button', { class: 'btn pri', type: 'submit' }, 'Create group'))));
  const selected = groups.find(g => g.group_id === gid);
  show(h('div', { class: 'grid halves' }, list,
    // the member list names every participant, so presenter mode leaves it out
    presenting() ? h('div', { class: 'card' }, h('h2', {}, 'Members'), h('p', { class: 'mute' }, 'Members are hidden in presenter mode. Press Esc to leave it.'))
    : selected ? await groupEditor(selected.group_id, participants)
      : h('div', { class: 'card' }, h('h2', {}, 'Members'), h('p', { class: 'mute' }, 'Pick a group to rename it or choose its participants.'))));
}

async function groupEditor(gid, participants) {
  const g = await auth.api('/groups/' + gid);
  const members = new Set(g.members.map(m => m.email));
  const name = h('input', { type: 'text', maxlength: 64, value: g.name });
  const error = h('div', { class: 'err', role: 'alert' });
  const boxes = participants.map(p => [p.email, h('input', { type: 'checkbox', checked: members.has(p.email) })]);
  const rename = async () => {
    error.textContent = '';
    try { await auth.api('/groups/' + gid, { method: 'PATCH', body: { name: name.value } }); groupsTab(gid); }
    catch (e) { formError(error, e, { name }); }
  };
  const remove = async () => {
    if (!confirm(`Delete the group “${g.name}”?`)) return;
    try { await auth.api('/groups/' + gid, { method: 'DELETE' }); location.hash = '#/groups'; }
    catch (e) { formError(error, e); }
  };
  const saveMembers = async () => {
    error.textContent = '';
    try {
      await auth.api(`/groups/${gid}/members`, { method: 'PUT', body: { members: boxes.filter(([, b]) => b.checked).map(([email]) => email) } });
      groupsTab(gid);  // the list shows the new size
    } catch (e) { formError(error, e); }
  };
  return h('div', { class: 'card stack' }, h('h2', { style: 'margin:0' }, g.name),
    h('div', { class: 'row', style: 'align-items:flex-end' }, field('Name', name),
      h('button', { class: 'btn', onclick: rename }, 'Rename'),
      h('button', { class: 'btn danger', disabled: g.used, title: g.used ? 'A session has used this group' : null, onclick: remove }, 'Delete')),
    h('h3', { style: 'margin:0' }, 'Members'),
    participants.length ? h('div', { class: 'stack', style: 'max-height:420px;overflow:auto;gap:6px' }, participants.map((p, i) =>
      h('label', { style: 'display:flex;gap:8px;align-items:center' }, boxes[i][1], h('span', {}, fullName(p), h('span', { class: 'mute small' }, ` ${p.email}`)))))
      : h('p', { class: 'mute' }, 'No participants have registered yet.'),
    error,
    h('div', {}, h('button', { class: 'btn pri', onclick: saveMembers }, 'Save members')));
}

// ---- results: every session, and one session's summary ----

// The Present column is an attendance figure, so presenter mode leaves it out.
function sessionTable(sessions, extra) {
  const present = !presenting();
  return h('div', { class: 'scroll' }, h('table', {},
    h('thead', {}, h('tr', {}, ['#', 'Poll', 'Group', 'Started', 'Status', ...(present ? ['Present'] : []), ...(extra ? [''] : [])].map(x => h('th', {}, x)))),
    h('tbody', {}, sessions.map(s => h('tr', extra ? {} : { class: 'click', tabindex: 0, onclick: () => { location.hash = '#/results/' + s.session_id; } },
      h('td', {}, s.session_id), h('td', {}, s.title), h('td', {}, groupLabel(s.group_name)), h('td', {}, fmtTime(s.start_time)),
      h('td', { class: s.status === 'running' ? 'warn' : '' }, s.status),
      present ? h('td', {}, s.roster_size === null ? s.present : `${s.present} / ${s.roster_size}`) : '',
      extra ? h('td', {}, extra(s)) : '')))));
}

async function resultsTab() {
  closeSocket();
  const sessions = await auth.api('/sessions');
  refreshRunning();
  show(h('div', { class: 'card' }, h('h1', {}, 'Results'), h('p', { class: 'mute' }, 'Every session that has run. Pick one to see its results.'),
    sessions.length ? sessionTable(sessions) : h('p', { class: 'mute' }, 'No sessions yet.')));
}

async function exportTab() {
  closeSocket();
  const sessions = await auth.api('/sessions');
  refreshRunning();
  const buttons = (s) => h('div', { class: 'row', style: 'gap:6px;flex-wrap:nowrap' },
    h('button', { class: 'btn small', onclick: () => download(s.session_id, 'results') }, 'Responses'),
    h('button', { class: 'btn small', onclick: () => download(s.session_id, 'attendance') }, 'Attendance'),
    h('button', { class: 'btn small', onclick: () => download(s.session_id, 'scores') }, 'Scores'));
  show(h('div', { class: 'card' }, h('h1', {}, 'Export'),
    h('p', { class: 'mute' }, 'Download any session as CSV, during it or after. Responses has one row per response; attendance marks who was present under the session’s rule; scores exists only for polls with scored questions.'),
    sessions.length ? sessionTable(sessions, buttons) : h('p', { class: 'mute' }, 'No sessions yet.')));
}

function ruleText(rule, total) {
  return rule.mode === 'any' ? 'Present means answered at least one question.'
    : `Present means answered at least ${Math.round(rule.min_fraction * 100)}% of the ${total} questions.`;
}

async function summaryView(sid) {
  closeSocket();
  refreshRunning();
  renderSummary(sid, await auth.api(`/sessions/${sid}/summary`));
}

// One session's results from its summary `s`. Presenter mode keeps only the title, the group and the questions.
function renderSummary(sid, s) {
  redraw = () => renderSummary(sid, s);
  const sess = s.session, att = s.attendance;
  const questions = s.questions.map(q => h('div', { class: 'card' },
    h('div', { class: 'row split' }, h('div', { class: 'row' }, h('b', {}, `Q${q.position}`), tagPill(q.type)),
      h('span', { class: 'mute' }, q.opened ? `${q.responded} responses` : 'Not reached')),
    h('div', { class: 'prompt' + (presenting() ? ' host-prompt' : ''), style: 'margin:10px 0 0' }, ...promptNodes(q)),
    tallyView(q, q.tally, { scale: Math.max(1, q.responded), responded: q.responded }),
    ((q.type === 'mcq' || q.type === 'msq') && !q.tally.correct.length) || (q.type === 'slider' && q.tally.correct === null)
      ? h('p', { class: 'mute' }, 'No correct answer marked: not scored.')
      : q.type === 'fib' && !q.tally.right ? h('p', { class: 'mute' }, 'No accepted answers given: not scored.') : ''));
  const links = h('div', { class: 'row', style: 'margin-top:12px' },
    sess.status === 'running' ? h('a', { class: 'btn', href: '#/run/' + sid }, 'Back to the live view') : h('a', { class: 'btn', href: '#/run' }, 'Start new session'),
    h('a', { class: 'btn', href: '#/results' }, 'All sessions'));
  if (presenting()) {
    return show(h('div', { class: 'card' },
      h('h1', {}, sess.title), h('p', { class: 'mute' }, groupLabel(sess.group_name)),
      h('p', { class: 'presenter-note' }, 'Names, attendance and the device report are hidden. Press Esc to leave presenter mode.'), links),
      ...questions);
  }
  const everyone = [...att.present.map(p => ({ ...p, present: true })), ...att.absent.map(p => ({ ...p, present: false, responded: 0 }))].sort(byName);
  const names = Object.fromEntries(everyone.map(p => [p.email, nameWithEmail(p)]));
  const scores = s.scores ? Object.fromEntries(s.scores.participants.map(p => [p.email, p.score])) : null;
  const shared = new Set(s.shared_devices.flatMap(d => d.emails));
  const table = h('div', { class: 'scroll' }, h('table', {},
    h('thead', {}, h('tr', {}, ['Participant', 'Email', 'Status', 'Answered', ...(scores ? [`Score (of ${s.scores.scored_total})`] : []), 'Device'].map(x => h('th', {}, x)))),
    h('tbody', {}, everyone.map(p => h('tr', { class: p.present ? '' : 'mute' },
      h('td', {}, fullName(p)), h('td', {}, p.email), h('td', {}, p.present ? 'present' : 'absent'),
      h('td', {}, `${p.responded} of ${att.question_total}`),
      scores ? h('td', {}, (scores[p.email] ?? 0).toFixed(2)) : '',
      h('td', { class: shared.has(p.email) ? 'warn' : '' }, shared.has(p.email) ? 'Shared device' : '–'))))));
  show(
    h('div', { class: 'card' },
      h('div', { class: 'row split' }, h('span', { class: 'pill' + (sess.status === 'running' ? ' live' : '') }, sess.status === 'running' ? 'Still running' : 'Session ended'),
        h('span', { class: 'mute' }, `Session ${sess.session_id} · ${fmtTime(sess.start_time)}`)),
      h('h1', { style: 'margin-top:12px' }, sess.title),
      h('p', { class: 'mute' }, groupLabel(sess.group_name), ' · ',
        sess.group_id === null ? `${att.present.length} took part` : `${att.present.length} of ${everyone.length} present, ${att.absent.length} absent`,
        h('br'), ruleText(sess.rule, att.question_total), scores ? '' : ' This poll has no scored questions.'),
      everyone.length ? h('div', { class: 'chips', 'aria-label': 'Attendance' }, everyone.map(p => h('span', { class: 'chip' + (p.present ? ' on' : ''), title: `${names[p.email]}: ${p.present ? 'present' : 'absent'}` }, fullName(p)))) : '',
      exportButtons(sid, s.scores !== null),
      links),
    s.shared_devices.length ? h('div', { class: 'flag', style: 'margin-top:16px', role: 'alert' }, h('b', {}, 'Device report'),
      s.shared_devices.map(d => h('div', {}, `${d.emails.map(e => names[e] || e).join(' and ')} answered from the same device (${d.responses} responses).`)),
      h('div', { class: 'small' }, 'A device check is an estimate, not proof.')) : '',
    ...questions,
    h('div', { class: 'card' }, h('h2', {}, 'Participants'), everyone.length ? table : h('p', { class: 'mute' }, 'Nobody answered.')));
}

// ---- routing ----

function route() {
  redraw = null;  // set again by a view that can redraw itself without fetching (the live view and the summary)
  const [, tab = 'run', id] = location.hash.match(/^#\/(\w+)(?:\/(\d+))?/) || [];
  document.querySelectorAll('[data-tab]').forEach(a => a.toggleAttribute('aria-current', false));
  const link = $(`[data-tab="${tab}"]`);
  if (link) link.setAttribute('aria-current', 'page');
  const view = tab === 'run' && id ? () => liveSession(+id)
    : tab === 'polls' ? pollsTab
      : tab === 'groups' ? () => groupsTab(id ? +id : null)
        : tab === 'results' && id ? () => summaryView(+id)
          : tab === 'results' ? resultsTab
            : tab === 'export' ? exportTab : runTab;
  Promise.resolve(view()).catch(e => show(h('div', { class: 'err', role: 'alert' }, e.message)));
}

function start(account) {
  host = account;
  applyPresenter();
  $('#bar').hidden = false;
  $('#presenter').hidden = false;
  $('#logout').hidden = false;
  $('#stop-server').hidden = false;
  window.onhashchange = route;
  route();
}

showAddress('Participants join at');
(async () => {
  const account = await auth.account();
  if (account) start(account); else show(signInForm(auth, 'host', start));
})();
