// The poll builder (spec: *Changes `static/` needs* item 4, *Limits*, *Invalid definitions*): a form for every
// question type that sends the spec's poll JSON, the same JSON the JSON box takes, to the existing endpoints.
// POST /polls saves a new poll and PUT /polls/{id} replaces an unused one. The server decides what is valid: the
// builder sends what was typed, empty boxes included, so the `field` of the server's error (`title`,
// `questions[2].options[1]`, `questions[0].correct[1][0]`) names a box on screen, and the error is shown beside it.
// Every input carries that path in data-f, which also says where the cursor goes back after a redraw.

const BUILDER_KEY = 'pollan.builder';  // the draft, kept per browser until it is saved
// The spec's limits, used only to stop adding rows past them. The server checks every limit.
const BUILDER_LIMITS = { questions: 100, options: 10, spellings: 20 };
const TYPE_HINTS = {
  mcq: 'Tick the correct option. Tick several and any of them earns credit; tick none and the question is not scored.',
  msq: 'Tick every correct option. Credit is the correct ticks minus the wrong ones, divided by the correct options, never below 0. Tick none and the question is not scored.',
  frq: 'Participants write up to 512 characters. Not scored.',
  slider: 'Participants pick a whole number. The range can be at most 1000 wide. Leave the correct value empty and the question is not scored.',
  order: 'List the options in the correct order, first at the top. Participants see them shuffled. Credit is the share of options in their place.',
  fib: 'Put three underscores (___) where each blank goes. Give each blank the spellings that count as right: capitals and extra spaces don’t matter. Leave every box empty to collect answers without scoring.',
};

// A question being edited carries the fields of every type, so switching its type keeps what was typed. Only the
// chosen type's fields are sent. options: [{text, ok}] (ok: ticked as correct, for mcq and msq; order's correct
// order is the order of the rows). min, max, value: a slider's numbers as typed. blanks: per blank, its spellings.
function newQuestion(type = 'mcq') {
  return { type, prompt: '', options: [{ text: '', ok: false }, { text: '', ok: false }], min: '0', max: '10', value: '', blanks: [] };
}
// poll_id: the saved poll being edited, which "Save changes" replaces; null for a new poll.
// unsaved: something was typed since the draft was last loaded or saved.
const newDraft = () => ({ poll_id: null, title: '', questions: [newQuestion()], unsaved: false });

// A fib's spelling lists, one per blank of its prompt. Lists past the last blank are kept, not sent, so deleting a
// blank and typing it again keeps its spellings.
function blankLists(q) {
  const n = blankCount(q.prompt);
  while (q.blanks.length < n) q.blanks.push(['']);
  return q.blanks.slice(0, n);
}

// A slider's number as typed: digits become a number, and anything else is sent as text for the server to refuse.
const wholeNumber = (text) => (text.trim() === '' ? null : /^\s*-?\d+\s*$/.test(text) ? Number(text) : text);

// One question as the spec's JSON.
function questionJson(q) {
  const json = { type: q.type, prompt: q.prompt };
  if (q.type === 'mcq' || q.type === 'msq') {
    return { ...json, options: q.options.map(o => o.text), correct: q.options.flatMap((o, i) => (o.ok ? [i] : [])) };
  }
  if (q.type === 'order') return { ...json, options: q.options.map(o => o.text) };
  if (q.type === 'slider') {
    return { ...json, min: wholeNumber(q.min), max: wholeNumber(q.max), ...(q.value.trim() ? { correct: wholeNumber(q.value) } : {}) };
  }
  if (q.type === 'fib') {
    const lists = blankLists(q);
    return lists.some(list => list.some(s => s.trim())) ? { ...json, correct: lists } : json;  // all empty: not scored
  }
  return json;
}

const pollJson = (d) => ({ title: d.title, questions: d.questions.map(questionJson) });

// A poll as GET /polls/{id} returns it, as a draft that saves back over it.
function draftOf(poll) {
  return {
    poll_id: poll.poll_id,
    title: poll.title,
    unsaved: false,
    questions: poll.questions.map(q => {
      const d = newQuestion(q.type);
      d.prompt = q.prompt;
      if (q.options) d.options = q.options.map((text, i) => ({ text, ok: q.type !== 'order' && q.correct.includes(i) }));
      if (q.type === 'slider') Object.assign(d, { min: String(q.min), max: String(q.max), value: q.correct === null ? '' : String(q.correct) });
      if (q.type === 'fib') d.blanks = q.correct.map(list => [...list]);
      return d;
    }),
  };
}

// A draft read back from the browser, with anything missing or of the wrong kind replaced by its default.
function storedDraft() {
  const text = (v) => (typeof v === 'string' ? v : '');
  try {
    const d = JSON.parse(localStorage.getItem(BUILDER_KEY));
    if (!d || !Array.isArray(d.questions) || !d.questions.length) return newDraft();
    return {
      poll_id: Number.isInteger(d.poll_id) ? d.poll_id : null,
      title: text(d.title),
      unsaved: d.unsaved === true,
      questions: d.questions.map(q => {
        const clean = newQuestion(q && Object.hasOwn(TYPE_NAMES, q.type) ? q.type : 'mcq');
        if (!q) return clean;
        clean.prompt = text(q.prompt);
        if (Array.isArray(q.options) && q.options.length) clean.options = q.options.map(o => ({ text: text(o && o.text), ok: !!(o && o.ok) }));
        for (const k of ['min', 'max', 'value']) if (typeof q[k] === 'string') clean[k] = q[k];
        if (Array.isArray(q.blanks)) clean.blanks = q.blanks.map(list => (Array.isArray(list) && list.length ? list.map(text) : ['']));
        return clean;
      }),
    };
  } catch { return newDraft(); }
}

let builderDraft = storedDraft();
let builderEdits = 0;  // counts edits, so a save that returns can tell whether the draft changed meanwhile
function keepDraft() { try { localStorage.setItem(BUILDER_KEY, JSON.stringify(builderDraft)); } catch { /* just not kept past a reload */ } }

// Whether the builder's draft may be replaced: it has nothing unsaved, or the host agrees to lose it.
const builderMayReplace = () => !builderDraft.unsaved || confirm('The builder has unsaved changes. Replace them with this poll?');

// Load a saved poll into the builder. Its next "Save changes" replaces the poll, so it must be unused.
function editInBuilder(poll) { builderDraft = draftOf(poll); keepDraft(); }

// A saved poll was renamed from oldTitle to title, or deleted (title null), from the poll list: keep the draft in
// step if it edits that poll. Returns whether the draft changed.
function builderPollChanged(pollId, title, oldTitle) {
  if (builderDraft.poll_id !== pollId) return false;
  if (title === null) {
    // what was typed stays, now as a new poll, and it is the only copy left
    Object.assign(builderDraft, { poll_id: null, unsaved: true });
  } else if (builderDraft.title === oldTitle) {
    builderDraft.title = title;  // a title the host retyped and hasn't saved wins
  } else return false;
  keepDraft();
  return true;
}

// Another tab saved its draft: take it, so the last tab to save doesn't overwrite the other's work on reload.
let shownBuilder = null;  // the builder on screen, to redraw
window.addEventListener('storage', (e) => {
  if (e.key !== BUILDER_KEY) return;
  builderDraft = storedDraft();
  if (shownBuilder && shownBuilder.isConnected) shownBuilder.redraw();
});

// The builder: a title card, a card per question and a save bar. onSaved(poll) runs after the server accepts it.
// The returned node has redraw(), for when builderPollChanged changed the draft.
function pollBuilder({ onSaved }) {
  const root = h('div', { class: 'builder stack' });
  const status = h('div', { role: 'status' });
  // the input the server's error is about, the message beside it, and the part whose editing clears it
  let marked = null;  // {input, note, area}

  const draft = () => builderDraft;
  const changed = () => { builderDraft.unsaved = true; builderEdits++; keepDraft(); };
  const move = (list, i, d) => { const j = i + d; if (j >= 0 && j < list.length) [list[i], list[j]] = [list[j], list[i]]; };
  const tool = (label, text, onclick, disabled) => h('button', { class: 'btn small', type: 'button', 'aria-label': label, title: label, onclick, disabled }, text);
  // A text box wired to the draft. path: its field path (data-f). onEnter: what Enter does, if anything.
  const textBox = (value, label, path, maxlength, onInput, onEnter) => {
    const box = h('input', {
      type: 'text', 'aria-label': label, placeholder: label, 'data-f': path, maxlength,
      oninput: () => { onInput(box.value); changed(); },
      onkeydown: (e) => { if (onEnter && e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); onEnter(); } },
    });
    box.value = value;
    return box;
  };
  // ↑ ↓ ✕ at the end of a row of `list`; minLeft: the fewest rows the list may shrink to.
  const rowTools = (list, i, what, minLeft, focusAfter) => [
    tool(`Move ${what} up`, '↑', () => { move(list, i, -1); changed(); render(focusAfter(i - 1)); }, i === 0),
    tool(`Move ${what} down`, '↓', () => { move(list, i, 1); changed(); render(focusAfter(i + 1)); }, i === list.length - 1),
    tool(`Remove ${what}`, '✕', () => { list.splice(i, 1); changed(); render(); }, list.length <= minLeft),
  ];

  // mcq, msq and order: a row per option. Enter adds an option below.
  function optionsEditor(q, at) {
    const ticks = q.type !== 'order';
    const path = (j) => `${at}.options[${j}]`;
    const add = (j) => { q.options.splice(j, 0, { text: '', ok: false }); changed(); render(path(j)); };
    const full = q.options.length >= BUILDER_LIMITS.options;
    return h('div', { class: 'stack tight', 'data-f': `${at}.options` },
      q.options.map((o, j) => h('div', { class: 'opt' },
        ticks ? h('input', { type: 'checkbox', checked: o.ok, title: 'Correct', 'aria-label': `Option ${j + 1} is correct`, onchange: (e) => { o.ok = e.target.checked; changed(); } })
          : h('span', { class: 'n' }, `${j + 1}.`),
        textBox(o.text, `Option ${j + 1}`, path(j), 200, (v) => { o.text = v; }, full ? null : () => add(j + 1)),
        rowTools(q.options, j, `option ${j + 1}`, 2, path))),
      h('div', {}, h('button', { class: 'btn small', type: 'button', disabled: full, onclick: () => add(q.options.length) }, '+ Add option')));
  }

  function sliderEditor(q, at) {
    const number = (label, key, path) => {
      // a text box, not type=number, which reads "4a" as empty and would drop a mistyped correct value silently
      const input = h('input', { type: 'text', inputmode: 'numeric', 'data-f': `${at}.${path}`, oninput: () => { q[key] = input.value; changed(); } });
      input.value = q[key];
      return field(label, input);
    };
    return h('div', { class: 'nums' }, number('Smallest', 'min', 'min'), number('Largest', 'max', 'max'), number('Correct value', 'value', 'correct'));
  }

  // fib: an "Insert blank" button, then a group of spelling boxes per blank in the prompt. Typing in the prompt
  // redraws the groups only when the number of blanks changes, so the prompt keeps the cursor.
  function fibEditor(q, at, prompt) {
    const groups = h('div', { class: 'stack tight', 'data-f': `${at}.correct` });
    let shown = -1;
    const draw = () => {
      const lists = blankLists(q);
      shown = lists.length;
      groups.replaceChildren(h('div', { class: 'sub' }, shown ? `${shown} blank${shown === 1 ? '' : 's'} in the prompt` : 'No blanks yet'),
        ...lists.map((list, j) => {
          const path = (k) => `${at}.correct[${j}][${k}]`;
          const full = list.length >= BUILDER_LIMITS.spellings;
          const add = (k) => { list.splice(k, 0, ''); changed(); render(path(k)); };
          return h('div', { class: 'stack tight', 'data-f': `${at}.correct[${j}]` },
            h('div', { class: 'small mute' }, shown > 1 ? `Blank ${j + 1}: accepted spellings` : 'Accepted spellings'),
            list.map((s, k) => h('div', { class: 'opt' },
              textBox(s, `Spelling ${k + 1}`, path(k), 128, (v) => { list[k] = v; }, full ? null : () => add(k + 1)),
              tool(`Remove spelling ${k + 1}`, '✕', () => { list.splice(k, 1); changed(); render(); }, list.length === 1))),
            h('div', {}, h('button', { class: 'btn small', type: 'button', disabled: full, onclick: () => add(list.length) }, '+ Add spelling')));
        }));
    };
    draw();
    const insert = () => {
      const from = prompt.selectionStart ?? prompt.value.length, to = prompt.selectionEnd ?? from;
      prompt.setRangeText('___', from, to, 'end');
      prompt.dispatchEvent(new Event('input'));
      prompt.focus();
    };
    return {
      node: h('div', { class: 'stack tight' }, h('div', {}, h('button', { class: 'btn small', type: 'button', onclick: insert }, 'Insert blank')), groups),
      onPrompt() { if (blankCount(q.prompt) !== shown) draw(); },
    };
  }

  function questionCard(q, i) {
    const at = `questions[${i}]`, questions = draft().questions;
    const typeSelect = h('select', {
      'aria-label': `Question ${i + 1} type`, 'data-f': `${at}.type`,
      onchange: () => { q.type = typeSelect.value; changed(); render(`${at}.type`); },
    }, Object.entries(TYPE_NAMES).map(([value, name]) => h('option', { value, selected: value === q.type }, name)));
    let fib = null;
    const prompt = h('textarea', {
      rows: 3, 'aria-label': `Question ${i + 1} prompt`, 'data-f': `${at}.prompt`, maxlength: 2000,
      placeholder: q.type === 'fib' ? 'A ___ is last in, first out.' : 'The question. $LaTeX$ and ``` code blocks work.',
      oninput: () => { q.prompt = prompt.value; changed(); if (fib) fib.onPrompt(); },
    });
    prompt.value = q.prompt;
    let body = '';
    if (q.type === 'mcq' || q.type === 'msq' || q.type === 'order') body = optionsEditor(q, at);
    else if (q.type === 'slider') body = sliderEditor(q, at);
    else if (q.type === 'fib') { fib = fibEditor(q, at, prompt); body = fib.node; }
    const copy = () => { questions.splice(i + 1, 0, JSON.parse(JSON.stringify(q))); changed(); render(`questions[${i + 1}].prompt`); };
    const remove = () => {
      if (q.prompt.trim() && !confirm(`Delete question ${i + 1}?`)) return;
      questions.splice(i, 1); changed(); render();
    };
    const full = questions.length >= BUILDER_LIMITS.questions;
    return h('div', { class: 'card', 'data-f': at },
      h('div', { class: 'qhead' }, h('span', { class: 'num' }, `Q${i + 1}`), typeSelect,
        h('div', { class: 'tools' },
          tool('Move question up', '↑', () => { move(questions, i, -1); changed(); render(`questions[${i - 1}].type`); }, i === 0),
          tool('Move question down', '↓', () => { move(questions, i, 1); changed(); render(`questions[${i + 1}].type`); }, i === questions.length - 1),
          tool('Copy question', 'Copy', copy, full),
          tool('Delete question', '✕', remove, questions.length === 1))),
      // an mcq or msq has no box for `correct` itself (the ticks are), so its errors go beside the hint
      h('div', { class: 'stack' }, prompt,
        h('div', { class: 'small mute', 'data-f': q.type === 'mcq' || q.type === 'msq' ? `${at}.correct` : null }, TYPE_HINTS[q.type]), body));
  }

  // ---- the server's answer ----

  function unmark() {
    if (!marked) return;
    marked.input.classList.remove('invalid');
    marked.note.remove();
    marked = null;
  }
  // Mark the input the error's field names. A path with no box of its own (`questions[1].correct` on an mcq,
  // `questions`) falls back to the nearest enclosing part that has one.
  function mark(e) {
    let path = e.field || '', target = null;
    while (path && !(target = root.querySelector(`[data-f="${CSS.escape(path)}"]`))) {
      const outer = path.replace(/(\.\w+|\[\d+\])$/, '');
      path = outer === path ? '' : outer;  // a top-level name with no box: nothing to mark
    }
    if (!target) return false;
    const isInput = target.matches('input, textarea, select');
    const input = isInput ? target : target.querySelector('input, textarea, select') || target;
    const note = h('div', { class: 'err field-err', role: 'alert' }, e.message);
    if (isInput) (target.closest('.opt') || target.closest('.nums') || target.closest('.field') || target).after(note);
    else target.append(note);
    input.classList.add('invalid');
    // an error beside a part (an mcq's ticks, the add-question row) clears when anything in its card changes
    marked = { input, note, area: isInput ? target : target.closest('.card') || target };
    input.focus({ preventScroll: true });
    input.scrollIntoView({ behavior: 'smooth', block: 'center' });
    return true;
  }
  const unmarkFrom = (e) => { if (marked && marked.area.contains(e.target)) unmark(); };
  root.addEventListener('input', unmarkFrom);
  root.addEventListener('change', unmarkFrom);

  // While the request is out the builder is inert, so nothing typed here is lost. The draft can still change
  // elsewhere (another visit to the tab, another browser tab); then the reply only says which poll it now edits.
  async function save(asNew) {
    const d = draft(), edits = builderEdits;
    unmark();
    status.replaceChildren(h('p', { class: 'mute' }, 'Saving…'));
    root.inert = true;
    try {
      const poll = asNew || d.poll_id === null
        ? await auth.api('/polls', { method: 'POST', body: pollJson(d) })
        : await auth.api(`/polls/${d.poll_id}`, { method: 'PUT', body: pollJson(d) });
      const changedMeanwhile = builderDraft !== d || builderEdits !== edits;
      if (changedMeanwhile) d.poll_id = poll.poll_id;
      else builderDraft = draftOf(poll);  // as the server stored it (trimmed), and the next save replaces it
      keepDraft();
      root.inert = false;
      render();
      status.replaceChildren(h('div', { class: 'ok' }, h('b', {}, `Saved “${poll.title}”: ${poll.questions.length} question${poll.questions.length === 1 ? '' : 's'}. `),
        changedMeanwhile ? 'Changes made while it was saving are not saved yet. ' : '', h('a', { href: '#/run' }, 'Start a session with it'), '.'));
      onSaved(poll);
    } catch (e) {
      root.inert = false;
      const where = mark(e) ? ' It is marked above.' : '';
      status.replaceChildren(h('div', { class: 'err', role: 'alert' }, h('b', {}, 'Couldn’t save this poll.'), h('br'), e.message, where));
    }
  }

  function startOver() {
    if (draft().unsaved && !confirm('Clear the builder and start a new poll? Unsaved changes are lost; saved polls are kept.')) return;
    builderDraft = newDraft();
    keepDraft();
    status.replaceChildren();
    render('title');
  }

  // Draw everything from the draft, then put the cursor in the input whose data-f is `focus`.
  function render(focus) {
    const d = draft();
    unmark();
    const title = h('input', { type: 'text', maxlength: 120, placeholder: 'Week 9: Concurrency check-in', 'data-f': 'title', oninput: () => { d.title = title.value; changed(); } });
    title.value = d.title;
    const add = (type) => { d.questions.push(newQuestion(type)); changed(); render(`questions[${d.questions.length - 1}].prompt`); };
    const full = d.questions.length >= BUILDER_LIMITS.questions;
    const editing = d.poll_id !== null;
    root.replaceChildren(
      h('div', { class: 'card stack' },
        h('h2', { style: 'margin:0' }, editing ? 'Edit poll' : 'New poll'),
        h('p', { class: 'mute', style: 'margin:0' }, editing ? 'Save changes replaces the saved poll; save as new keeps it.'
          : 'Add questions, then save. The draft is kept in this browser until you start over.'),
        field('Poll title', title)),
      ...d.questions.map(questionCard),
      h('div', { class: 'card stack' },
        h('div', { class: 'add-row', 'data-f': 'questions' }, h('b', {}, 'Add a question:'),
          Object.entries(TYPE_NAMES).map(([type, name]) => h('button', { class: 'btn small', type: 'button', disabled: full, onclick: () => add(type) }, name))),
        status,
        h('div', { class: 'row save-row' },
          h('button', { class: 'btn pri', type: 'button', onclick: () => save(false) }, editing ? 'Save changes' : 'Save poll'),
          editing ? h('button', { class: 'btn', type: 'button', onclick: () => save(true) }, 'Save as new poll') : '',
          h('button', { class: 'btn', type: 'button', onclick: startOver }, 'New poll'),
          h('span', { class: 'mute small' }, `${d.questions.length} question${d.questions.length === 1 ? '' : 's'}`))));
    const el = focus && root.querySelector(`[data-f="${CSS.escape(focus)}"]`);
    if (el) { el.focus({ preventScroll: true }); el.scrollIntoView({ block: 'nearest' }); }
  }

  root.redraw = () => render();
  shownBuilder = root;
  render();
  return root;
}
