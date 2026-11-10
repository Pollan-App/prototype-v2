const auth = makeAuth('pollan.host', 'host');
const app = $('#app');
let ws = null, openSid = null;

$('#logout').onclick = () => { auth.clear(); location.reload(); };
$('#home').onclick = () => { location.hash = ''; };

function closeSocket() { if (ws) { ws.onclose = null; ws.close(); ws = null; } }

// ---- dashboard: start a session, list every session ----
async function dashboard() {
  closeSocket(); openSid = null;
  const data = await auth.api('/api/host/overview');
  const poll = h('select', {}, data.polls.map(p => h('option', { value: p.poll_id }, `${p.title} (${p.questions} questions)`)));
  const group = h('select', {}, data.groups.map(g => h('option', { value: g.group_name }, `${g.group_name} (${g.size} members)`)));
  const error = h('div', { class: 'error' });
  const start = h('button', {
    onclick: async () => {
      try {
        const r = await auth.api('/api/host/sessions', { method: 'POST', body: { poll_id: +poll.value, group: group.value } });
        location.hash = '#/session/' + r.session_id;
      } catch (e) { error.textContent = e.message; }
    },
  }, 'Start session');
  const rows = data.sessions.map(s => h('tr', { class: 'click', onclick: () => { location.hash = '#/session/' + s.session_id; } },
    h('td', {}, s.session_id), h('td', {}, s.title), h('td', {}, s.group_name), h('td', {}, fmtTime(s.start_time)),
    h('td', { class: s.status === 'running' ? 'warn' : '' }, s.status), h('td', {}, `${s.present} / ${s.total}`)));
  app.replaceChildren(
    h('div', { class: 'card' }, h('h2', {}, 'Start a session'),
      data.polls.length ? [h('label', {}, 'Poll'), poll, h('label', {}, 'Group'), group, error, h('div', { class: 'row' }, start)]
        : h('p', { class: 'muted' }, 'No polls yet: run `pollan.py upload FILE.md` first.')),
    h('div', { class: 'card' }, h('h2', {}, 'Sessions'),
      rows.length ? h('div', { class: 'scroll' }, h('table', {},
        h('thead', {}, h('tr', {}, ['id', 'poll', 'group', 'started', 'status', 'took part'].map(x => h('th', {}, x)))),
        h('tbody', {}, rows))) : h('p', { class: 'muted' }, 'No sessions yet.')));
}

// ---- a running session: live view ----
// Few answer choices: horizontal bars. Many (a slider, a long list): a histogram with the axes flipped.
function chart(labels, counts, good, scale, markCorrect = false) {
  const biggest = Math.max(1, ...counts);
  if (labels.length > 6) {
    const step = Math.ceil(labels.length / 12);  // thin out the labels so they stay readable
    return h('div', { class: 'hist' }, labels.map((label, i) => h('div', { class: 'hist-col', title: `${label}: ${counts[i]}` },
      h('div', { class: 'hist-count' }, counts[i] || ''),
      h('div', { class: 'hist-bar-wrap' }, h('div', { class: 'hist-bar' + (good.includes(i) ? ' correct' : ''),
        style: `height:${(counts[i] / biggest) * 100}%` })),
      h('div', { class: 'hist-label' }, i % step === 0 ? label : ''))));
  }
  return h('div', { class: 'bars' }, labels.map((opt, i) => h('div', { class: 'bar-row' },
    h('div', { class: 'bar-label' }, h('span', { class: markCorrect && good.includes(i) ? 'good' : '' },
      opt + (markCorrect && good.includes(i) ? '  (correct)' : '')), h('strong', {}, counts[i])),
    h('div', { class: 'bar-track' }, h('div', { class: 'bar-fill' + (good.includes(i) ? ' correct' : ''),
      style: `width:${(counts[i] / scale) * 100}%` })))));
}

// Free-response answers as a list: "name: text".
function responseList(responses) {
  return responses.map(([email, text]) => h('p', {}, h('span', { class: 'muted' }, shortName(email) + ': '), text));
}

function renderLive(view) {
  const s = view.session, live = view.live;
  const body = [h('h2', {}, `${s.title} · group ${s.group_name}`)];
  if (!live) body.push(h('p', { class: 'muted' }, 'Moving to the next question…'));
  else {
    const q = live.question;
    body.push(h('div', { class: 'qhead' }, h('span', { class: 'muted' }, `Question ${q.position} of ${s.n_questions}`), tagPill(q.type)),
      h('div', { class: 'big' }, q.prompt),
      h('p', { class: 'muted' }, `answered ${live.answered} / ${live.total} group members`));
    body.push(live.counts ? chart(live.labels, live.counts, live.good, Math.max(1, ...live.counts))
      : h('div', {}, h('h2', {}, 'Latest responses'), responseList(live.responses)));
  }
  const last = live && live.question.position === s.n_questions;
  body.push(h('div', { class: 'row' },
    h('button', { onclick: () => act('next') }, last ? 'Finish' : 'Next question'),
    h('button', { class: 'danger', onclick: () => act('end') }, 'End session')));
  app.replaceChildren(h('div', { class: 'card' }, body));
}

async function act(what) {
  try { await auth.api(`/api/host/sessions/${openSid}/${what}`, { method: 'POST' }); }
  catch (e) { alert(e.message); }
}

// ---- an ended session: results and exports ----
async function download(kind) {
  const res = await auth.api(`/api/host/sessions/${openSid}/export/${kind}`, { raw: true });
  const url = URL.createObjectURL(await res.blob());
  const a = h('a', { href: url, download: res.headers.get('Content-Disposition').match(/filename="(.+)"/)[1] });
  document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
}

async function summary() {
  closeSocket();
  const s = await auth.api(`/api/host/sessions/${openSid}/summary`);
  const sess = s.session;
  const questions = s.questions.map(q => h('div', { class: 'card' },
    h('h2', {}, `Q${q.position}. ${q.prompt} `, tagPill(q.type)), h('div', { class: 'muted' }, `${q.n_answered} answers`),
    q.counts ? [chart(q.labels, q.counts, q.graded ? q.good : [], q.n_answered || 1, true),
      !q.graded ? h('p', { class: 'muted' }, 'No correct answer marked: not scored.') : '']
      : h('div', {}, responseList(q.responses))));
  const students = h('div', { class: 'scroll' }, h('table', {},
    h('thead', {}, h('tr', {}, ['student', 'email', `score (of ${s.graded_total})`, 'answered', 'fingerprints'].map(x => h('th', {}, x)))),
    h('tbody', {}, s.students.map(st => h('tr', { class: st.answered ? '' : 'muted' },
      h('td', {}, st.name), h('td', {}, st.email), h('td', {}, st.score), h('td', {}, `${st.answered} / ${s.questions.length}`),
      h('td', {}, Object.entries(st.fingerprints).map(([f, n]) => `${f} ×${n}`).join(', ') || '-'))))));
  const collisions = Object.entries(s.collisions);
  app.replaceChildren(
    h('div', { class: 'card' }, h('h2', {}, `${sess.title} · group ${sess.group_name} · session ${sess.session_id}`),
      h('p', {}, `${s.present} / ${s.total} took part, ${s.absent.length} absent`, sess.status === 'running' ? '  (still running)' : ''),
      h('div', { class: 'chips' }, s.students.map(st => h('span', { class: 'chip' + (st.answered ? ' on' : ''), title: st.name }, shortName(st.email)))),
      h('div', { class: 'row' },
        h('button', { onclick: () => download('results') }, 'Export results (CSV)'),
        h('button', { onclick: () => download('attendance') }, 'Export attendance (CSV)'),
        h('button', { onclick: () => download('xlsx') }, 'Export workbook (Excel)'))),
    ...questions,
    h('div', { class: 'card' }, h('h2', {}, 'Students'), students),
    h('div', { class: 'card' }, h('h2', {}, 'Fingerprint collisions'),
      h('p', { class: 'muted' }, 'The same fingerprint seen under two different users.'),
      collisions.length ? collisions.map(([f, users]) => h('p', { class: 'warn' }, `${f}: ${users.join(', ')}`))
        : h('p', { class: 'muted' }, 'none')));
}

async function session(sid) {
  openSid = sid;
  const view = await auth.api(`/api/host/sessions/${sid}`);
  if (view.session.status !== 'running') return summary();
  closeSocket();
  ws = new WebSocket(auth.wsUrl(`/ws/host/${sid}`));
  ws.onmessage = (e) => {
    const v = JSON.parse(e.data);
    if (v.session.status !== 'running') summary(); else renderLive(v);
  };
  ws.onclose = () => { if (openSid === sid) setTimeout(() => route(), 1500); };
}

function route() {
  const m = location.hash.match(/^#\/session\/(\d+)/);
  $('#home').hidden = !m;
  (m ? session(+m[1]) : dashboard()).catch(e => app.replaceChildren(h('div', { class: 'card error' }, e.message)));
}

async function start(user) {
  $('#who').textContent = user.name;
  $('#logout').hidden = false;
  window.onhashchange = route;
  route();
}

(async () => {
  const user = await auth.user();
  if (user) start(user); else app.replaceChildren(loginCard(auth, 'host', start));
})();
