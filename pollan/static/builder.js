// The poll builder: make a poll in the page instead of writing Markdown (the Polls tab).
// A draft is plain data, kept in this browser (localStorage) until the poll is saved. questionPayload() and
// questionProblems() are pure functions: the page only edits the draft and draws it.
const BUILDER_KEY = 'pollan.builder';  // localStorage key of the saved draft
// [type stored by the server, label in the type menu]
const BUILDER_TYPES = [
  ['mcq', 'Multiple choice (pick one)'], ['msq', 'Choose all that apply'], ['frq', 'Free response'],
  ['fib', 'Fill in the blank'], ['slider', 'Slider (a number)'], ['order', 'Ordering'],
];
// Labels of the "Add a question" buttons
const ADD_LABELS = { mcq: 'Choose one', msq: 'Choose all', frq: 'Free response', fib: 'Fill in the blank', slider: 'Slider', order: 'Ordering' };
// The same limits as pollan/qtypes.py (accepted answers per blank, characters per answer)
const MAX_ACCEPTED = 20, MAX_BLANK_CHARS = 128;

// One question being edited. It carries the fields of EVERY type at once, so switching a question's type
// in the menu doesn't throw away what was typed (only the fields of the chosen type are saved).
//   options: [{text, ok}]  multiple choice (ok = ticked as correct)
//   min/max/value          slider (the correct value is `value`)
//   items: [text]          ordering, in the correct order
//   blanks: [[text, ...]]  fill in the blank: the accepted answers of each blank
function newQuestion(type = 'mcq') {
  return { type, prompt: '', options: [{ text: '', ok: false }, { text: '', ok: false }], min: 0, max: 10, value: 5, items: ['', ''], blanks: [['']] };
}
// A whole poll being edited: a title and its questions
const newDraft = () => ({ title: '', questions: [newQuestion()] });

// What the server's POST /polls takes for one question (empty rows are dropped, texts trimmed).
function questionPayload(q) {
  const prompt = q.prompt.trim();
  if (q.type === 'mcq' || q.type === 'msq') {
    // blank option rows are ignored, and `correct` is worked out AFTER that so the indexes line up
    const rows = q.options.map(o => ({ text: o.text.trim(), ok: o.ok })).filter(o => o.text);
    return { prompt, type: q.type, options: rows.map(o => o.text), correct: rows.flatMap((o, i) => (o.ok ? [i] : [])) };
  }
  if (q.type === 'slider') return { prompt, type: 'slider', options: [q.min, q.max], correct: [q.value] };
  if (q.type === 'order') {
    const items = q.items.map(t => t.trim()).filter(Boolean);
    return { prompt, type: 'order', options: items, correct: items.map((_, i) => i) };
  }
  if (q.type === 'fib') {
    // one list of accepted answers per blank found in the text. If every list is empty the question is not scored.
    const lists = Array.from({ length: blankCount(prompt) }, (_, i) => (q.blanks[i] || []).map(t => t.trim()).filter(Boolean));
    return { prompt, type: 'fib', options: [], correct: lists.some(l => l.length) ? lists : [] };
  }
  return { prompt, type: 'frq', options: [], correct: null };
}

// Things to fix before this question can be saved (the server checks again).
function questionProblems(q) {
  const out = [];
  if (!q.prompt.trim()) out.push('Write the question.');
  if (q.type === 'mcq' || q.type === 'msq') {
    if (q.options.filter(o => o.text.trim()).length < 2) out.push('Give at least two options.');
  } else if (q.type === 'order') {
    if (q.items.filter(t => t.trim()).length < 2) out.push('Give at least two items.');
  } else if (q.type === 'slider') {
    if (![q.min, q.max, q.value].every(Number.isInteger)) out.push('Use whole numbers for the smallest, largest and correct value.');
    else if (q.min >= q.max) out.push('The smallest value must be less than the largest.');
    else if (q.max - q.min > 100) out.push('The range can be at most 100 wide.');
    else if (q.value < q.min || q.value > q.max) out.push('The correct value must be between the smallest and the largest.');
  } else if (q.type === 'fib') {
    const n = blankCount(q.prompt);
    if (q.prompt.trim() && !n) out.push('Put a blank in the question: three underscores (___) where students fill in.');
    const lists = Array.from({ length: n }, (_, i) => (q.blanks[i] || []).filter(t => t.trim()));
    if (lists.some(l => l.length) && lists.some(l => !l.length)) {
      out.push('Give every blank at least one accepted answer, or leave them all empty to collect answers without scoring.');
    }
  }
  return out;
}

function draftProblems(d) {
  const out = d.title.trim() ? [] : ['Give the poll a title.'];
  d.questions.forEach((q, i) => questionProblems(q).forEach(p => out.push(`Question ${i + 1}: ${p}`)));
  return out;
}

const toQuestions = (d) => d.questions.map(questionPayload);

// A saved poll's questions (as GET /questions returns them) back into a draft, to edit a copy.
function draftFromQuestions(title, questions) {
  return {
    title,
    questions: questions.map(q => {
      const d = newQuestion(q.type);
      d.prompt = q.prompt;
      if (q.type === 'mcq' || q.type === 'msq') d.options = q.options.map((text, i) => ({ text, ok: q.correct.includes(i) }));
      if (q.type === 'slider') { d.min = q.options[0]; d.max = q.options[1]; d.value = q.correct[0]; }
      if (q.type === 'order') d.items = [...q.options];
      if (q.type === 'fib') d.blanks = q.correct.length ? q.correct.map(l => [...l]) : [['']];
      return d;
    }),
  };
}

// Make a draft read back from localStorage safe to use: anything missing or of the wrong kind gets a default
function sanitize(q) {
  const d = newQuestion(BUILDER_TYPES.some(([t]) => t === (q && q.type)) ? q.type : 'mcq');
  if (!q) return d;
  if (typeof q.prompt === 'string') d.prompt = q.prompt;
  if (Array.isArray(q.options)) d.options = q.options.map(o => ({ text: String((o && o.text) ?? ''), ok: !!(o && o.ok) }));
  if (Array.isArray(q.items)) d.items = q.items.map(String);
  if (Array.isArray(q.blanks)) d.blanks = q.blanks.map(l => (Array.isArray(l) ? l.map(String) : ['']));
  for (const k of ['min', 'max', 'value']) if (Number.isInteger(q[k])) d[k] = q[k];
  return d;
}

function loadDraft() {
  try {
    const d = JSON.parse(localStorage.getItem(BUILDER_KEY));
    if (d && typeof d.title === 'string' && Array.isArray(d.questions) && d.questions.length) return { title: d.title, questions: d.questions.map(sanitize) };
  } catch { /* nothing saved, or unreadable */ }
  return newDraft();
}

// The draft being edited. One per page, so switching tabs and coming back keeps it; keepDraft() also saves it
// to the browser so a reload doesn't lose it.
let draft = typeof localStorage === 'undefined' ? newDraft() : loadDraft();
function keepDraft() { try { localStorage.setItem(BUILDER_KEY, JSON.stringify(draft)); } catch { /* it just won't survive a reload */ } }
function loadIntoBuilder(title, questions) { draft = draftFromQuestions(title, questions); keepDraft(); }

// ---- drawing it ----

// Builds the whole builder (title card, one card per question, the save bar) and returns it.
// onSaved(poll) is called after the server accepted the poll.
function pollBuilder({ onSaved }) {
  // Problems are only shown after the first "Save poll" click, so a half-written question isn't shouted at.
  let showProblems = false;
  // Small functions that update the error messages. Typing changes the draft but does NOT redraw the cards
  // (that would lose the cursor), so each card registers a refresher that only touches its own message box.
  let refreshers = [];
  const root = h('div', { class: 'builder stack' });
  const status = h('div', { role: 'status' });

  // swap item i with its neighbour (d is -1 for up, +1 for down)
  const move = (list, i, d) => { const j = i + d; if (j >= 0 && j < list.length) [list[i], list[j]] = [list[j], list[i]]; };
  // A text input wired to the draft: onInput(newText) updates the draft, onEnter (optional) runs when Enter is
  // pressed. focusKey goes in data-f so render() can put the cursor back here after the cards are redrawn.
  const textBox = (value, label, onInput, focusKey, onEnter) => {
    const box = h('input', {
      type: 'text', 'aria-label': label, placeholder: label, 'data-f': focusKey, maxlength: 500,
      oninput: () => { onInput(box.value); keepDraft(); refreshAll(); },
      onkeydown: (e) => { if (e.key === 'Enter' && onEnter) { e.preventDefault(); onEnter(); } },
    });
    box.value = value;
    return box;
  };
  // A small button (arrows, remove, copy). `label` is its tooltip and screen-reader name.
  const tool = (label, text, onclick, disabled) => h('button', { class: 'btn small', type: 'button', 'aria-label': label, title: label, onclick, disabled }, text);
  // The up / down / remove buttons at the end of a row. `minLeft` is the fewest rows the list may shrink to.
  const rowTools = (list, i, what, minLeft, redraw) => [
    tool(`Move ${what} up`, '↑', () => { move(list, i, -1); keepDraft(); redraw(); }, i === 0),
    tool(`Move ${what} down`, '↓', () => { move(list, i, 1); keepDraft(); redraw(); }, i === list.length - 1),
    tool(`Remove ${what}`, '✕', () => { list.splice(i, 1); keepDraft(); redraw(); }, list.length <= minLeft),
  ];
  const refreshAll = () => refreshers.forEach(f => f());

  // --- one editor per type ---
  // Multiple choice and choose-all: a tick box + text for each option. Enter in a text adds an option below it.
  function choiceEditor(q, i) {
    const redraw = (focus) => render(focus);
    return h('div', { class: 'stack', style: 'gap:8px' },
      h('div', { class: 'hint' }, q.type === 'msq' ? 'Tick every correct option. Students must pick exactly the ticked ones.'
        : 'Tick the correct option. (Tick several and any of them earns credit; tick none and the question is not scored.)'),
      q.options.map((o, j) => h('div', { class: 'opt' },
        h('input', { type: 'checkbox', checked: o.ok, title: 'Correct', 'aria-label': `Option ${j + 1} is correct`, onchange: (e) => { o.ok = e.target.checked; keepDraft(); refreshAll(); } }),
        textBox(o.text, `Option ${j + 1}`, v => { o.text = v; }, `o-${i}-${j}`, () => { q.options.splice(j + 1, 0, { text: '', ok: false }); keepDraft(); redraw(`o-${i}-${j + 1}`); }),
        rowTools(q.options, j, `option ${j + 1}`, 2, () => redraw()))),
      h('div', {}, h('button', { class: 'btn small', type: 'button', onclick: () => { q.options.push({ text: '', ok: false }); keepDraft(); redraw(`o-${i}-${q.options.length - 1}`); } }, '+ Add option')));
  }

  // Ordering: the items in their correct order (students will see them shuffled)
  function orderEditor(q, i) {
    return h('div', { class: 'stack', style: 'gap:8px' },
      h('div', { class: 'hint' }, 'List the items in the correct order, first at the top. Students see them shuffled.'),
      q.items.map((t, j) => h('div', { class: 'opt' }, h('span', { class: 'n' }, `${j + 1}.`),
        textBox(t, `Item ${j + 1}`, v => { q.items[j] = v; }, `i-${i}-${j}`, () => { q.items.splice(j + 1, 0, ''); keepDraft(); render(`i-${i}-${j + 1}`); }),
        rowTools(q.items, j, `item ${j + 1}`, 2, () => render()))),
      h('div', {}, h('button', { class: 'btn small', type: 'button', onclick: () => { q.items.push(''); keepDraft(); render(`i-${i}-${q.items.length - 1}`); } }, '+ Add item')));
  }

  // Slider: smallest, largest and the correct value. NaN means the box is empty, which questionProblems() reports.
  function sliderEditor(q) {
    const num = (label, key) => {
      const input = h('input', { type: 'number', step: 1, inputmode: 'numeric', oninput: () => { q[key] = input.value.trim() === '' ? NaN : Number(input.value); keepDraft(); refreshAll(); } });
      input.value = Number.isNaN(q[key]) ? '' : q[key];
      return field(label, input);
    };
    return h('div', { class: 'stack', style: 'gap:8px' },
      h('div', { class: 'hint' }, 'Students slide to a whole number. The correct value is the only one that scores. At most 100 apart.'),
      h('div', { class: 'nums' }, num('Smallest', 'min'), num('Largest', 'max'), num('Correct value', 'value')));
  }

  // Fill in the blank. The question text is typed in the shared textarea (`prompt`); this draws a "Insert blank"
  // button and, under it, a group of accepted-answer boxes for EACH blank found in the text.
  function fibEditor(q, i, prompt) {
    const box = h('div', { class: 'stack', style: 'gap:6px' });  // the accepted-answer groups live in here
    let shown = -1;  // how many blanks the groups currently drawn belong to
    const draw = () => {
      const n = blankCount(q.prompt);
      shown = n;
      // Grow the answer lists to match the blanks. They are never shrunk, so deleting a blank and typing it
      // again doesn't lose the answers already entered.
      while (q.blanks.length < n) q.blanks.push(['']);
      const kids = [h('div', { class: 'sub' }, n ? `${n} blank${n === 1 ? '' : 's'} in the question` : 'No blanks yet'),
        h('div', { class: 'hint' }, n ? 'Add what counts as right for each blank. Capitals and extra spaces don’t matter. Leave every blank empty to collect answers without scoring.'
          : 'Type three underscores (___) where students fill in, or press “Insert blank”.')];
      for (let k = 0; k < n; k++) {
        const list = q.blanks[k];
        const redo = (focus) => { draw(); if (focus) box.querySelector(`[data-f="${focus}"]`)?.focus(); };
        kids.push(h('div', { class: 'stack', style: 'gap:6px;margin-bottom:8px' },
          h('div', { class: 'sub', style: 'margin:0' }, n > 1 ? `Blank ${k + 1}: accepted answers` : 'Accepted answers'),
          list.map((t, j) => h('div', { class: 'opt' },
            textBox(t, j ? `Another accepted answer` : 'Accepted answer', v => { list[j] = v; }, `a-${i}-${k}-${j}`, list.length < MAX_ACCEPTED ? () => { list.splice(j + 1, 0, ''); keepDraft(); redo(`a-${i}-${k}-${j + 1}`); } : null),
            tool('Remove this answer', '✕', () => { list.splice(j, 1); if (!list.length) list.push(''); keepDraft(); redo(); }, list.length === 1 && !t))),
          list.length < MAX_ACCEPTED ? h('div', {}, h('button', { class: 'btn small', type: 'button', onclick: () => { list.push(''); keepDraft(); redo(`a-${i}-${k}-${list.length - 1}`); } }, '+ Another accepted answer')) : ''));
      }
      box.replaceChildren(...kids);
    };
    draw();
    return {
      node: h('div', { class: 'stack', style: 'gap:8px' },
        h('div', {}, h('button', { class: 'btn small', type: 'button', onclick: () => {
          // put ____ where the cursor is (replacing any selected text), then act as if the host had typed it
          const at = prompt.selectionStart ?? prompt.value.length, end = prompt.selectionEnd ?? at;
          prompt.setRangeText('____', at, end, 'end');
          prompt.dispatchEvent(new Event('input'));
          prompt.focus();
        } }, 'Insert blank')), box),
      // called on every keystroke in the question text: redraw the answer groups only if the blank count changed
      onPrompt() { if (blankCount(q.prompt) !== shown) draw(); },
    };
  }

  // --- a question's card: header (number, type menu, move/copy/delete), the text box, the type's editor ---
  function questionCard(q, i) {
    const n = draft.questions.length;
    const problems = h('div', { class: 'err', role: 'alert' });
    refreshers.push(() => problems.replaceChildren(...(showProblems ? questionProblems(q).map(t => h('div', {}, t)) : [])));
    const typeSel = h('select', { 'aria-label': `Question ${i + 1} type`, 'data-f': `t-${i}`, onchange: () => { q.type = typeSel.value; keepDraft(); render(`t-${i}`); } },
      BUILDER_TYPES.map(([value, label]) => h('option', { value, selected: value === q.type }, label)));
    let fib = null;
    const prompt = h('textarea', {
      rows: 3, 'aria-label': `Question ${i + 1} text`, 'data-f': `p-${i}`, style: 'font-size:16px',
      placeholder: q.type === 'fib' ? 'e.g. A ___ is last in, first out.' : 'Write the question. You can use $LaTeX$ and ``` code blocks.',
      oninput: () => { q.prompt = prompt.value; keepDraft(); if (fib) fib.onPrompt(); refreshAll(); },
    });
    prompt.value = q.prompt;
    let body = null;
    if (q.type === 'mcq' || q.type === 'msq') body = choiceEditor(q, i);
    else if (q.type === 'order') body = orderEditor(q, i);
    else if (q.type === 'slider') body = sliderEditor(q);
    else if (q.type === 'fib') { fib = fibEditor(q, i, prompt); body = fib.node; }
    else body = h('div', { class: 'hint' }, 'Students type a free answer (up to 512 characters). It is not scored.');
    // copy this question just below itself (a deep copy, so editing one doesn't change the other)
    const dup = () => { draft.questions.splice(i + 1, 0, JSON.parse(JSON.stringify(q))); keepDraft(); render(`p-${i + 1}`); };
    const del = () => { if (q.prompt.trim() && !confirm(`Delete question ${i + 1}?`)) return; draft.questions.splice(i, 1); keepDraft(); render(); };
    return h('div', { class: 'card' },
      h('div', { class: 'qhead' }, h('span', { class: 'num' }, `Q${i + 1}`), typeSel,
        h('div', { class: 'tools' },
          tool('Move question up', '↑', () => { move(draft.questions, i, -1); keepDraft(); render(`t-${i - 1}`); }, i === 0),
          tool('Move question down', '↓', () => { move(draft.questions, i, 1); keepDraft(); render(`t-${i + 1}`); }, i === n - 1),
          tool('Duplicate question', 'Copy', dup),
          tool('Delete question', '✕', del, n === 1))),
      h('div', { class: 'stack' }, prompt, body, problems));
  }

  // The Save poll button: check everything here first, then send the poll to the server (POST /polls).
  async function savePoll() {
    showProblems = true;
    refreshAll();
    const problems = draftProblems(draft);
    if (problems.length) {
      status.replaceChildren(h('div', { class: 'err', role: 'alert' }, h('b', {}, 'Fix these first:'), h('ul', {}, problems.map(p => h('li', {}, p)))));
      status.scrollIntoView({ behavior: 'smooth', block: 'center' });
      return;
    }
    try {
      const poll = await auth.api('/polls', { method: 'POST', body: { title: draft.title.trim(), questions: toQuestions(draft) } });
      // saved: start a fresh draft and tell the Polls tab (it shows the "Saved" message and refreshes its list)
      draft = newDraft(); keepDraft(); showProblems = false;
      render();
      onSaved(poll);
    } catch (e) {
      status.replaceChildren(h('div', { class: 'err', role: 'alert' }, h('b', {}, 'Couldn’t save this poll.'), h('br'), e.message));
    }
  }

  // Draw everything from `draft`. Called after any structural change (add/remove/move/type change).
  // `focus` is the data-f of the input that should get the cursor afterwards.
  function render(focus) {
    refreshers = [];  // the old cards are gone, so their refreshers are too
    const title = h('input', { type: 'text', maxlength: 200, placeholder: 'e.g. Week 9: Concurrency check-in', 'data-f': 'title', oninput: () => { draft.title = title.value; keepDraft(); refreshAll(); } });
    title.value = draft.title;
    const titleProblem = h('div', { class: 'err', role: 'alert' });
    refreshers.push(() => titleProblem.replaceChildren(...(showProblems && !draft.title.trim() ? ['Give the poll a title.'] : [])));
    refreshers.push(() => { if (!draftProblems(draft).length) status.replaceChildren(); });  // fixed: the warning goes away
    const add = (type) => { draft.questions.push(newQuestion(type)); keepDraft(); render(`p-${draft.questions.length - 1}`); };
    root.replaceChildren(
      h('div', { class: 'card stack' }, h('h2', { style: 'margin:0' }, 'Build a poll'),
        h('p', { class: 'mute', style: 'margin:0' }, 'Add questions, then save. Your draft is kept in this browser until you save it.'),
        field('Poll title', title), titleProblem),
      ...draft.questions.map(questionCard),
      h('div', { class: 'card stack' },
        h('div', { class: 'add-row' }, h('b', {}, 'Add a question:'), Object.entries(ADD_LABELS).map(([type, label]) => h('button', { class: 'btn small', type: 'button', onclick: () => add(type) }, label))),
        status,
        h('div', { class: 'row' },
          h('button', { class: 'btn pri', type: 'button', onclick: savePoll }, 'Save poll'),
          h('button', { class: 'btn', type: 'button', onclick: () => { if (confirm('Throw away this draft and start over?')) { draft = newDraft(); keepDraft(); showProblems = false; render(); } } }, 'Start over'),
          h('span', { class: 'mute small' }, `${draft.questions.length} question${draft.questions.length === 1 ? '' : 's'}`))));
    if (focus) { const el = root.querySelector(`[data-f="${focus}"]`); if (el) { el.focus(); el.scrollIntoView({ block: 'nearest' }); } }
    if (showProblems) refreshAll();
  }
  render();
  return root;
}
