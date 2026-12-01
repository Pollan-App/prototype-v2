const auth = makeAuth('pollan.host', 'host');
const app = $('#app');
let ws = null, openSid = null, reveal = false, blocked = [];
// `redraw` is how presenter mode (and anything else that changes how the page looks) re-draws the current view
// without asking the server again. null means the view on screen has nothing to redraw.
let redraw = null;  // draws the view on screen again (set by the live view and the summary: the ones presenter mode applies to)

// Presenter mode: nothing on screen says who answered or who has not. Names, the roster, shared-device warnings
// and attendance are left out, bars show percentages, and the type is bigger. It is kept for this tab.
// (It only changes what is drawn: the page is still sent the names, as it is the host's.)
let presenter = false;
try { presenter = sessionStorage.getItem('pollan.presenter') === '1'; } catch { /* not remembered */ }
// Turn presenter mode on or off and redraw straight away.
function setPresenter(on) {
  presenter = on;
  try { sessionStorage.setItem('pollan.presenter', on ? '1' : ''); } catch { /* not remembered */ }
  if (redraw) redraw();
}
// The button that toggles presenter mode (shown on the live view and on the results page)
const presenterButton = () => h('button', { class: 'btn', 'aria-pressed': String(presenter), title: 'Hide every name and show percentages (P)', onclick: () => setPresenter(!presenter) },
  presenter ? 'Exit presenter mode' : 'Presenter mode');
// Keyboard shortcuts: P toggles presenter mode, Esc leaves it. Ignored while typing in a field.
document.addEventListener('keydown', (e) => {
  if (!redraw || e.ctrlKey || e.metaKey || e.altKey || (e.target.closest && e.target.closest('input, textarea, select'))) return;
  if (e.key === 'Escape' && presenter) setPresenter(false);
  else if ((e.key === 'p' || e.key === 'P') && !(e.target.closest && e.target.closest('button, a'))) setPresenter(!presenter);
});

// How written answers are shown: as a word cloud, as a list, or both (kept in this browser).
let answersView = 'both';
try { answersView = localStorage.getItem('pollan.answersView') || 'both'; } catch { /* default */ }

$('#logout').onclick = () => auth.logout();

function closeSocket() { if (ws) { ws.onclose = null; ws.close(); ws = null; } openSid = null; }
// Draw the page. A list of answers that has been scrolled keeps its place when the next update redraws it.
function show(...nodes) {
  const old = app.querySelector('.ans');
  const top = old ? old.scrollTop : 0;
  app.replaceChildren(...nodes);
  const fresh = app.querySelector('.ans');
  if (fresh && top) fresh.scrollTop = top;
}
const groupLabel = (g) => g || 'Open to everyone';

// the header pill: is anything running?
async function refreshRunning() {
  try {
    const running = (await auth.api('/sessions')).filter(s => s.status === 'running');
    const pill = $('#running');
    pill.className = 'pill' + (running.length ? ' live' : '');
    pill.textContent = running.length ? (running.length > 1 ? `${running.length} sessions running` : 'Session running') : 'No session running';
    return running;
  } catch { return []; }
}

async function download(sid, kind) {
  const path = kind === 'answers' ? `/sessions/${sid}/export.csv` : `/sessions/${sid}/export/${kind}`;
  const res = await auth.api(path, { raw: true });
  const url = URL.createObjectURL(await res.blob());
  const a = h('a', { href: url, download: res.headers.get('Content-Disposition').match(/filename="(.+)"/)[1] });
  document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
}

function exportButtons(sid) {
  return h('div', { class: 'row' },
    h('button', { class: 'btn pri', onclick: () => download(sid, 'results') }, 'Export responses'),
    h('button', { class: 'btn', onclick: () => download(sid, 'attendance') }, 'Export attendance'),
    h('button', { class: 'btn', onclick: () => download(sid, 'xlsx') }, 'Excel workbook'),
    h('button', { class: 'btn', onclick: () => download(sid, 'answers') }, 'Raw answers'));
}

// ---- results, shared by the live view and the summary ----

// Few answer choices: horizontal bars. Many (a slider, a long list): a histogram with the axes flipped.
// With { percent: true } (presenter mode) a bar is that share of the `total` people who answered.
// Bars (or a histogram when there are more than 6 labels). `good` lists the correct bars (drawn green).
// `scale` is what a full-width bar stands for; `quiet` leaves out the "correct" text after a green label.
function chart(labels, counts, good, scale, { percent = false, total = 0, quiet = false } = {}) {
  const biggest = Math.max(1, ...counts);
  const pct = (n) => (total ? Math.round(n / total * 100) : 0);
  if (labels.length > 6) {
    const step = Math.ceil(labels.length / 12);  // thin out the labels so they stay readable
    const wide = percent && labels.length <= 20;
    return h('div', { class: 'hist' }, labels.map((label, i) => h('div', { class: 'hist-col', title: `${label}: ${counts[i]}` + (percent ? ` (${pct(counts[i])}%)` : '') },
      h('div', { class: 'hist-count' }, counts[i] ? (wide ? pct(counts[i]) + '%' : counts[i]) : ''),
      h('div', { class: 'hist-bar-wrap' }, h('div', { class: 'hist-bar' + (good.includes(i) ? ' good' : ''), style: `height:${counts[i] / biggest * 100}%` })),
      h('div', { class: 'hist-label' }, i % step === 0 ? label : ''))));
  }
  const top = percent ? Math.max(1, total) : (scale || biggest);
  return h('div', { class: 'bars' }, labels.map((label, i) => h('div', { class: 'bar' + (good.includes(i) ? ' good' + (quiet ? ' quiet' : '') : '') },
    h('div', { class: 'l' }, h('span', {}, label),
      h('span', { class: 'val' }, percent ? [h('b', {}, pct(counts[i]) + '%'), h('small', {}, ` ${counts[i]}`)] : counts[i])),
    h('div', { class: 't' }, h('div', { class: 'f', style: `width:${counts[i] / top * 100}%` })))));
}

// One entry per distinct answer, sized by how many students gave it; a long answer is cut short (the full
// text is in its tooltip and in the answer list below).
function wordCloud(counts) {
  const answers = Object.entries(counts || {}).slice(0, 40);
  if (!answers.length) return h('p', { class: 'empty' }, 'Answers will appear as a word cloud.');
  const most = answers[0][1];
  return h('div', { class: 'cloud', 'aria-label': 'Word cloud' }, answers.map(([text, n]) => {
    const chars = [...text], shown = chars.length > 60 ? chars.slice(0, 57).join('') + '…' : text;
    const size = (16 + n / most * 34) * Math.min(1, 14 / Math.max(14, [...shown].length) + 0.35);
    return h('span', { title: `${text}: ${n}`, style: `font-size:calc(${Math.max(15, size)}px * var(--cloud-scale, 1));color:var(--w${wordColor(text)})` }, shown);
  }));
}

// An answer keeps its color as the cloud updates and reorders: the color comes from its text.
function wordColor(text) {
  let hash = 0;
  for (const c of text) hash = (hash * 31 + c.codePointAt(0)) >>> 0;
  return hash % 6 + 1;
}

// The items of an order question in the correct order. Live, the host gets the shuffled copy the students
// see, each item with its stored index in `ids`; the summary has the items as stored, already in order.
function orderAnswer(q) {
  const items = q.ids ? q.ids.map((id, i) => [id, q.options[i]]).sort((a, b) => a[0] - b[0]).map(x => x[1]) : q.options;
  return h('div', { class: 'order-answer' }, h('b', {}, 'Correct order'), h('ol', {}, items.map(item => h('li', {}, ...rich(item)))));
}

// Written answers. Each shows who gave it, unless `anonymous`; with `marks` and `showMarks` a tick or cross says if it is right.
function responseList(responses, names = {}, { anonymous = false, marks = null, showMarks = false, tall = false } = {}) {
  if (!responses.length) return h('p', { class: 'mute' }, 'Answers will appear here.');
  return h('div', { class: 'ans' + (anonymous ? ' big' : '') + (tall ? ' tall' : ''), tabindex: 0, 'aria-label': 'Answers' }, responses.map(([email, text]) => h('div', {},
    showMarks && marks && email in marks ? h('span', { class: 'mark ' + (marks[email] ? 'right' : 'wrong'), title: marks[email] ? 'Correct' : 'Not correct' }, marks[email] ? '✓' : '✗') : '',
    ...rich(text), anonymous ? '' : h('small', {}, names[email] || shortName(email)))));
}

// Free response and fill in the blank: a word cloud, a list, or both, as the host chooses.
// `d` has answer_counts, responses and (when scored) marks.
function writtenAnswers(d, names, { showMarks = false, anonymous = false } = {}) {
  const holder = h('div', {});
  const draw = () => {
    const pick = (v) => { answersView = v; try { localStorage.setItem('pollan.answersView', v); } catch { /* default */ } draw(); };
    holder.replaceChildren(
      h('div', { class: 'answers-head' }, h('h2', { style: 'margin:0' }, 'Answers'),
        segmented([['cloud', 'Word cloud'], ['list', 'List'], ['both', 'Both']], answersView, pick, 'Show answers as')),
      answersView === 'list' ? '' : wordCloud(d.answer_counts),
      answersView === 'cloud' ? '' : responseList(d.responses || [], names, { anonymous, marks: d.marks, showMarks, tall: answersView === 'list' }));
  };
  draw();
  return holder;
}

// Fill in the blank: what each blank accepts.
function acceptedAnswers(correct) {
  const blanks = correct || [];
  if (!blanks.length) return '';
  return h('div', { class: 'order-answer' }, h('b', {}, 'Accepted answers'),
    h('ol', {}, blanks.map(list => h('li', {}, list.join('  ·  ')))));
}

// ---- run: start a session, or continue one ----

async function runTab() {
  closeSocket();
  const [polls, groups, running] = await Promise.all([auth.api('/polls'), auth.api('/groups'), refreshRunning()]);
  const group = h('select', {}, groups.map(g => h('option', { value: g.group_name }, `${g.group_name} (${g.size} students)`)),
    h('option', { value: '' }, 'Open to everyone (no group)'));
  const poll = h('select', {}, polls.map(p => h('option', { value: p.poll_id }, `${p.title} (${p.questions} questions)`)));
  const error = h('div', { class: 'err', role: 'alert' });
  const go = async () => {
    error.textContent = '';
    try {
      const s = await auth.api('/sessions', { method: 'POST', body: { poll_id: +poll.value, group_name: group.value || null } });
      location.hash = '#/run/' + s.session_id;
    } catch (e) { error.textContent = e.message; }
  };
  const runningRow = (s) => h('tr', {},
    h('td', {}, h('b', {}, s.title), h('div', { class: 'mute' }, `${groupLabel(s.group_name)} · started ${fmtTime(s.start_time)}`)),
    h('td', { style: 'text-align:right' }, h('div', { class: 'row', style: 'justify-content:flex-end' },
      h('a', { class: 'btn pri small', href: '#/run/' + s.session_id }, 'Continue'),
      h('button', { class: 'btn danger small', onclick: () => stop(s.session_id) }, 'End'))));
  const resume = running.length ? h('div', { class: 'card', style: 'max-width:720px;margin-bottom:16px' }, h('h2', {}, 'Running now'),
    h('p', { class: 'mute', style: 'margin-top:0' }, 'Sessions carry on after the server restarts. Continue one, or end it to see its results.'),
    h('div', { class: 'scroll' }, h('table', {}, h('tbody', {}, running.map(runningRow))))) : '';
  show(resume, h('div', { class: 'card', style: 'max-width:560px' }, h('h1', {}, 'Start a session'),
    polls.length ? h('div', { class: 'stack' },
      h('p', { class: 'mute', style: 'margin:0' }, 'Only students in the selected class can answer. An open session takes anyone signed in.'),
      field('Class', group), field('Poll', poll), error, h('div', {}, h('button', { class: 'btn pri', onclick: go }, 'Start poll')))
      : h('p', { class: 'mute' }, 'No polls yet. Upload one in the ', h('a', { href: '#/polls' }, 'Polls'), ' tab.')));
}

async function stop(sid) {
  if (!confirm('End this session? Students can no longer answer.')) return;
  try { await auth.api(`/sessions/${sid}/stop`, { method: 'POST' }); location.hash = '#/results/' + sid; }
  catch (e) { alert(e.message); }
}

async function next(sid) {
  try { await auth.api(`/sessions/${sid}/next`, { method: 'POST' }); reveal = false; }
  catch (e) { alert(e.message); }
}

function liveSession(sid) {
  closeSocket();
  openSid = sid; reveal = false; blocked = [];
  show(h('div', { class: 'card' }, h('p', { class: 'mute' }, 'Connecting…')));
  refreshRunning();
  let lastView = null, lastQid = null;
  ws = auth.socket(`/ws/session/${sid}/host`);
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.type === 'results') {
      if (m.question && m.question.question_id !== lastQid) { lastQid = m.question.question_id; reveal = false; }
      lastView = m; renderLive(m);
    } else if (m.type === 'fingerprint_alert' && m.blocked) { blocked.push(m); if (lastView) renderLive(lastView); }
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

function renderLive(v) {
  redraw = () => renderLive(v);
  document.body.classList.toggle('presenting', presenter);
  const s = v.session, q = v.question;
  const names = Object.fromEntries((v.roster || []).map(p => [p.email, p.name]));
  const nameOf = (e) => names[e] || shortName(e);
  const flags = [];
  // Warnings name students, so presenter mode shows none of them (they are still in the Results tab afterwards)
  if (presenter) { /* nothing */ } else if (v.shared_devices.length) {
    flags.push(h('div', { class: 'flag', role: 'alert' }, h('b', {}, 'Shared device detected'),
      v.shared_devices.map(d => d.emails.map(nameOf).join(' and ')).join('; '),
      ' answered from the same device. Review before exporting attendance.'));
  }
  if (!presenter && blocked.length) {
    flags.push(h('div', { class: 'flag', role: 'alert' }, h('b', {}, 'Device blocked'),
      blocked.map(a => `${nameOf(a.email)} tried to join from ${a.also_seen_as.map(nameOf).join(' and ')}’s device`).join('; '), '.'));
  }
  if (!q) {
    return show(...flags, h('div', { class: 'card' }, h('div', { class: 'row split' }, h('span', { class: 'pill live' }, 'Live'), h('span', { class: 'mute' }, s.title)),
      h('p', { class: 'mute' }, 'Moving to the next question…'), h('div', {}, presenterButton())));
  }
  const last = q.position === q.total;
  const good = reveal ? (v.good || []) : [];
  // In presenter mode bars show percentages of the people who answered instead of counts
  const shares = { percent: presenter, total: v.total_responses };
  let results;
  if (q.type === 'order') results = [chart(v.labels, v.counts, [], undefined, shares), reveal ? orderAnswer(q) : ''];
  else if (v.responses) {  // written answers (free response, fill in the blank); a scored one also has bars
    results = [v.counts ? chart(v.labels, v.counts, good, undefined, { ...shares, quiet: true }) : '',
      reveal ? acceptedAnswers(v.correct) : '',
      writtenAnswers(v, names, { showMarks: reveal, anonymous: presenter })];
  } else results = chart(v.labels, v.counts, good, undefined, shares);
  const hasAnswer = v.counts && (v.good || []).length;
  const main = h('div', { class: 'card' },
    h('div', { class: 'row split' }, h('div', { class: 'row' }, h('span', { class: 'pill live' }, 'Live'), tagPill(q.type)),
      h('span', { class: 'mute' }, `Question ${q.position} of ${q.total} · ${s.title} · ${groupLabel(s.group_name)}`)),
    h('div', { class: 'prompt host-prompt' }, ...rich(q.prompt, { blanks: q.type === 'fib' })),
    results,
    h('div', { class: 'row split footer-row' },
      h('div', {}, h('b', {}, `${v.total_responses} of ${v.roster_size} answered`),
        h('div', { class: 'mute small' }, `${v.connected_students} connected`)),
      h('div', { class: 'row' },
        presenterButton(),
        hasAnswer ? h('button', { class: 'btn', 'aria-pressed': String(reveal), onclick: () => { reveal = !reveal; renderLive(v); } }, reveal ? 'Hide answer' : 'Show answer') : '',
        h('button', { class: last ? 'btn danger' : 'btn', onclick: () => stop(s.session_id) }, 'End session'),
        last ? '' : h('button', { class: 'btn pri', onclick: () => next(s.session_id) }, 'Next question'))));
  const flagged = new Set(v.shared_devices.flatMap(d => d.emails));
  const who = h('div', { class: 'card' }, h('h2', {}, 'Who answered'),
    v.roster.length ? h('ul', { class: 'who' }, v.roster.map(p => h('li', {},
      h('span', {}, p.name, flagged.has(p.email) ? ' ⚠' : ''), h('span', { class: p.answered ? 'yes' : 'no' }, p.answered ? 'Answered' : 'Waiting'))))
      : h('p', { class: 'mute' }, s.group_name ? 'Nobody in this group.' : 'Students appear here as they join.'));
  // Presenter mode drops the "Who answered" card (the roster) and shows only the question and its results
  show(...flags, presenter ? main : h('div', { class: 'grid' }, main, who));
}

// ---- polls: upload a markdown file, see what it became ----

const EXAMPLE = `# Week 9: Concurrency check-in
1. Which data structure gives O(1) average lookup by key? #mcq_1
\t- [ ] Linked list
\t- [x] Hash table
\t- [ ] Binary search tree
2. Which of these can deadlock? #mcq_m
\t- [x] Two locks taken in opposite orders
\t- [ ] A single atomic counter
\t- [x] A thread waiting on itself
3. In one or two words: what's the hardest part of concurrency? #frq
4. How many threads did your solution use? #range
\t- 1
\t- 16
\t- 4
5. Order these from fastest to slowest #order
\t1. $O(1)$
\t2. $O(\\log n)$
\t3. $O(n)$
6. A ____ is last in, first out and a ____ is first in, first out. #fib
\t- stack
\t- queue | line
`;
let mdDraft = EXAMPLE;
let pollMode = 'build';  // which half of the Polls tab: 'build' (the poll builder) or 'upload' (Markdown)

function questionList(questions) {
  return h('ol', { class: 'preview' }, questions.map(q => h('li', {},
    h('b', {}, ...rich(q.prompt, { blanks: q.type === 'fib' })), h('br'),
    h('span', { class: 'mute' }, TYPE_NAMES[q.type] || q.type,
      q.type === 'mcq' || q.type === 'msq' ? ` · ${q.options.length} options` : '',
      q.type === 'slider' ? ` · ${q.options[0]} to ${q.options[1]}, answer ${q.correct[0]}` : '',
      q.type === 'order' ? ` · ${q.options.length} items` : '',
      q.type === 'fib' ? ` · ${blankCount(q.prompt)} blank${blankCount(q.prompt) === 1 ? '' : 's'}` +
        (q.correct.length ? ` · accepts: ${q.correct.map(l => l.join(' / ')).join('; ')}` : ' · not scored') : '',
      (q.type === 'mcq' || q.type === 'msq') && q.correct.length ? ' · correct: ' : '',
      (q.type === 'mcq' || q.type === 'msq') ? q.correct.map(i => q.options[i]).join(', ') : '',
      (q.type === 'mcq' || q.type === 'msq') && !q.correct.length ? ' · not scored' : ''))));
}

// The Polls tab: a switch between the poll builder and the Markdown upload, then the saved polls and a preview.
async function pollsTab() {
  closeSocket();
  refreshRunning();
  const polls = await auth.api('/polls');
  const preview = h('div', {}, h('p', { class: 'mute' }, 'Click a saved poll to see its questions.'));
  const previewCard = h('div', { class: 'card', style: 'margin-top:16px' }, h('h2', {}, 'Preview'), preview);
  const editCopy = (title, qs) => { loadIntoBuilder(`${title} (copy)`, qs); pollMode = 'build'; pollsTab(); };
  let list = pollTable(polls, preview, editCopy);
  const refreshList = async () => list.replaceWith(list = pollTable(await auth.api('/polls'), preview, editCopy));
  const switcher = h('div', { style: 'margin-bottom:16px' },
    segmented([['build', 'Build in the app'], ['upload', 'Upload Markdown']], pollMode, (v) => { pollMode = v; pollsTab(); }, 'How to make a poll'));

  if (pollMode === 'build') {
    const saved = h('div', {});
    const builder = pollBuilder({
      onSaved: (p) => {
        saved.replaceChildren(h('div', { class: 'ok', style: 'margin-bottom:16px' }, h('b', {}, `Saved “${p.title}”: ${p.questions.length} question${p.questions.length === 1 ? '' : 's'}. `),
          h('a', { href: '#/run' }, 'Start a session with it'), '.'));
        saved.scrollIntoView({ behavior: 'smooth', block: 'start' });
        refreshList();
      },
    });
    return show(switcher, saved, builder, list, previewCard);
  }

  const box = h('textarea', { class: 'code', 'aria-label': 'Markdown poll', spellcheck: 'false' });
  box.value = mdDraft;
  box.oninput = () => { mdDraft = box.value; };
  const hint = h('p', { class: 'mute' }, 'Your parsed questions will appear here. The tag at the end of a question picks its type: ',
    Object.entries({ mcq_1: 'choose one', mcq_m: 'choose all', frq: 'free response', range: 'slider', order: 'ordering', fib: 'fill in the blank' })
      .map(([t, n], i) => [i ? ', ' : '', h('code', {}, '#' + t), ` (${n})`]), '.');
  preview.replaceChildren(hint);
  const save = async () => {
    try {
      const p = await auth.api('/questions', { method: 'POST', body: { markdown: box.value } });
      preview.replaceChildren(h('div', { class: 'ok' }, h('b', {}, `Saved “${p.title}”: ${p.questions.length} questions`)), questionList(p.questions));
      refreshList();
    } catch (e) {
      preview.replaceChildren(h('div', { class: 'err', role: 'alert' }, h('b', {}, 'Couldn’t save this poll.'), h('br'), e.message));
    }
  };
  show(switcher, h('div', { class: 'grid halves' },
    h('div', { class: 'card' }, h('h2', {}, 'Upload a Markdown poll'),
      h('p', { class: 'mute', style: 'margin-top:0' }, 'Edit the poll below (or paste one from Obsidian), then check and save it. The first heading is the poll’s name.'),
      box, h('div', { class: 'row', style: 'margin-top:12px' },
        h('button', { class: 'btn pri', onclick: save }, 'Check and save'),
        h('button', { class: 'btn', onclick: () => { mdDraft = box.value = EXAMPLE; } }, 'Reset example'))),
    h('div', { class: 'card' }, h('h2', {}, 'Preview'), preview)),
    list);
}

// The list of saved polls. Clicking one shows its questions in `preview`, with a button that copies it into the
// builder (onCopy) because a saved poll can't be edited in place.
function pollTable(polls, preview, onCopy) {
  return h('div', { class: 'card', style: 'margin-top:16px' }, h('h2', {}, 'Saved polls'),
    polls.length ? h('div', { class: 'scroll' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Poll'), h('th', {}, 'Questions'))),
      h('tbody', {}, polls.map(p => h('tr', {
        class: 'click', tabindex: 0, onclick: async () => {
          const qs = await auth.api('/questions?poll_id=' + p.poll_id);
          preview.replaceChildren(h('div', { class: 'ok' }, h('b', {}, p.title)), questionList(qs),
            h('div', { style: 'margin-top:12px' }, h('button', { class: 'btn small', onclick: () => onCopy(p.title, qs) }, 'Edit a copy in the builder')));
          preview.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        },
      }, h('td', {}, p.title), h('td', {}, p.questions))))))
      : h('p', { class: 'mute' }, 'No polls yet.'));
}

// ---- results: every session, and one session's summary ----

function sessionTable(sessions, extra) {
  return h('div', { class: 'scroll' }, h('table', {},
    h('thead', {}, h('tr', {}, ['#', 'Poll', 'Class', 'Started', 'Status', 'Took part', ...(extra ? [''] : [])].map(x => h('th', {}, x)))),
    h('tbody', {}, sessions.map(s => h('tr', extra ? {} : { class: 'click', tabindex: 0, onclick: () => { location.hash = '#/results/' + s.session_id; } },
      h('td', {}, s.session_id), h('td', {}, s.title), h('td', {}, groupLabel(s.group_name)), h('td', {}, fmtTime(s.start_time)),
      h('td', { class: s.status === 'running' ? 'warn' : '' }, s.status), h('td', {}, s.group_name ? `${s.present} / ${s.total}` : s.present),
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
    h('button', { class: 'btn small', onclick: () => download(s.session_id, 'xlsx') }, 'Excel'),
    h('button', { class: 'btn small', onclick: () => download(s.session_id, 'answers') }, 'Raw'));
  show(h('div', { class: 'card' }, h('h1', {}, 'Export'),
    h('p', { class: 'mute' }, 'Download any session as CSV or Excel, during it or after. Responses has one row per student and a column per question; attendance marks who answered at least once; raw has every answer with its time and device.'),
    sessions.length ? sessionTable(sessions, buttons) : h('p', { class: 'mute' }, 'No sessions yet.')));
}

async function summaryView(sid) {
  closeSocket();
  refreshRunning();
  const s = await auth.api(`/sessions/${sid}/summary`);
  renderSummary(sid, s);
}

// Draw a session's results from the summary `s`. In presenter mode the names, attendance, device report and
// student table are left out and bars show percentages.
function renderSummary(sid, s) {
  redraw = () => renderSummary(sid, s);
  document.body.classList.toggle('presenting', presenter);
  const sess = s.session;
  const names = presenter ? {} : Object.fromEntries(s.students.map(st => [st.email, st.name]));
  const questions = s.questions.map(q => {
    const shares = { percent: presenter, total: q.n_answered };
    return h('div', { class: 'card' },
      h('div', { class: 'row split' }, h('div', { class: 'row' }, h('b', {}, `Q${q.position}`), tagPill(q.type)), h('span', { class: 'mute' }, `${q.n_answered} answers`)),
      h('div', { class: 'prompt' + (presenter ? ' host-prompt' : ''), style: 'margin:10px 0 0' }, ...rich(q.prompt, { blanks: q.type === 'fib' })),
      q.type === 'order' ? [chart(q.labels, q.counts, [], Math.max(1, q.n_answered), shares), orderAnswer(q)]
        : q.responses ? [q.counts ? chart(q.labels, q.counts, q.graded ? q.good : [], Math.max(1, q.n_answered), { ...shares, quiet: true }) : '',
          q.type === 'fib' ? acceptedAnswers(q.correct) : '',
          writtenAnswers(q, names, { showMarks: true, anonymous: presenter }),
          !q.graded && q.type === 'fib' ? h('p', { class: 'mute' }, 'No accepted answers given: not scored.') : '']
          : [chart(q.labels, q.counts, q.graded ? q.good : [], Math.max(1, q.n_answered), shares),
            !q.graded ? h('p', { class: 'mute' }, 'No correct answer marked: not scored.') : '']);
  });
  const toggle = h('div', { class: 'row', style: 'margin-top:12px' }, presenterButton(),
    presenter ? h('span', { class: 'presenter-note' }, 'Names, attendance and device reports are hidden. Press Esc to exit.') : '');
  if (presenter) {
    return show(h('div', { class: 'card' }, h('h1', {}, sess.title), h('p', { class: 'mute', style: 'margin:0' }, groupLabel(sess.group_name), ` · ${s.present} took part`), toggle), ...questions);
  }
  const collisions = Object.entries(s.collisions), multi = Object.entries(s.multiple_devices);
  const sharedEmails = new Set(collisions.flatMap(([, users]) => users));
  const students = h('div', { class: 'scroll' }, h('table', {},
    h('thead', {}, h('tr', {}, ['Student', 'Email', `Score (of ${s.graded_total})`, 'Answered', 'Device'].map(x => h('th', {}, x)))),
    h('tbody', {}, s.students.map(st => h('tr', { class: st.answered ? '' : 'mute' },
      h('td', {}, st.name), h('td', {}, st.email), h('td', {}, st.score), h('td', {}, `${st.answered} of ${s.questions.length}`),
      h('td', { class: sharedEmails.has(st.email) ? 'warn' : '' }, sharedEmails.has(st.email) ? 'Shared device' : (st.email in s.multiple_devices ? 'Several devices' : '–')))))));
  const allNames = Object.fromEntries(s.students.map(st => [st.email, st.name]));
  show(
    h('div', { class: 'card' },
      h('div', { class: 'row split' }, h('span', { class: 'pill' + (sess.status === 'running' ? ' live' : '') }, sess.status === 'running' ? 'Still running' : 'Session ended'),
        h('span', { class: 'mute' }, `Session ${sess.session_id} · ${fmtTime(sess.start_time)}`)),
      h('h1', { style: 'margin-top:12px' }, sess.title),
      h('p', { class: 'mute' }, groupLabel(sess.group_name), ' · ',
        s.open ? `${s.present} took part` : `${s.present} of ${s.total} took part, ${s.absent.length} absent`),
      s.students.length ? h('div', { class: 'chips', 'aria-label': 'Attendance' }, s.students.map(st => h('span', { class: 'chip' + (st.answered ? ' on' : ''), title: `${st.name}: ${st.answered ? 'present' : 'absent'}` }, shortName(st.email)))) : '',
      exportButtons(sid),
      h('div', { class: 'row', style: 'margin-top:12px' },
        sess.status === 'running' ? h('a', { class: 'btn', href: '#/run/' + sid }, 'Back to the live view') : h('a', { class: 'btn', href: '#/run' }, 'Start new session'),
        h('a', { class: 'btn', href: '#/results' }, 'All sessions'), presenterButton())),
    (collisions.length || multi.length) ? h('div', { class: 'flag', style: 'margin-top:16px', role: 'alert' }, h('b', {}, 'Device report'),
      collisions.map(([f, users]) => h('div', {}, `${users.map(e => allNames[e] || e).join(' and ')} answered from the same device (${f}).`)),
      multi.map(([e, fps]) => h('div', {}, `${allNames[e] || e} answered from ${fps.length} devices.`)),
      h('div', { class: 'small' }, 'A device check is an estimate, not proof.')) : '',
    ...questions,
    h('div', { class: 'card' }, h('h2', {}, 'Students'), s.students.length ? students : h('p', { class: 'mute' }, 'Nobody answered.')));
}

// ---- routing ----

function route() {
  redraw = null;  // the view draws itself again only if it supports presenter mode
  document.body.classList.remove('presenting');
  const [, tab = 'run', id] = location.hash.match(/^#\/(\w+)(?:\/(\d+))?/) || [];
  document.querySelectorAll('[data-tab]').forEach(a => a.toggleAttribute('aria-current', false));
  const link = $(`[data-tab="${tab}"]`);
  if (link) link.setAttribute('aria-current', 'page');
  const view = tab === 'run' && id ? () => liveSession(+id)
    : tab === 'polls' ? pollsTab
      : tab === 'results' && id ? () => summaryView(+id)
        : tab === 'results' ? resultsTab
          : tab === 'export' ? exportTab : runTab;
  Promise.resolve(view()).catch(e => show(h('div', { class: 'err', role: 'alert' }, e.message)));
}

function start(user) {
  $('#who').textContent = `Host · ${user.name}`;
  $('#bar').hidden = false;
  $('#logout').hidden = false;
  window.onhashchange = route;
  route();
}

showAddress('Students join at');
(async () => {
  const user = await auth.user();
  if (user) start(user); else show(signInForm(auth, 'host', start));
})();
