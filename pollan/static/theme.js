// Light / dark / match-this-device, remembered in this browser (localStorage, shared by every tab).
// Loaded in <head> so the saved theme is on the page before it is painted. style.css holds the colors:
// no data-theme attribute means "follow the device".
(function () {
  const KEY = 'pollan.theme';
  const MODES = [['auto', 'Auto', 'Match this device'], ['light', 'Light', 'Light theme'], ['dark', 'Dark', 'Dark theme']];
  const root = document.documentElement;

  function saved() {
    try { const v = localStorage.getItem(KEY); return v === 'light' || v === 'dark' ? v : 'auto'; } catch { return 'auto'; }
  }
  function apply(mode) {
    if (mode === 'auto') root.removeAttribute('data-theme'); else root.setAttribute('data-theme', mode);
  }
  apply(saved());

  // the three-button switch in the top bar
  function control() {
    const box = document.createElement('div');
    box.className = 'seg theme-switch';
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', 'Color theme');
    const buttons = MODES.map(([mode, label, title]) => {
      const b = document.createElement('button');
      b.type = 'button'; b.textContent = label; b.title = title; b.dataset.mode = mode;
      b.onclick = () => {
        try { mode === 'auto' ? localStorage.removeItem(KEY) : localStorage.setItem(KEY, mode); } catch { /* private mode: it just won't be remembered */ }
        apply(mode); mark();
      };
      return b;
    });
    const mark = () => buttons.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === saved())));
    box.append(...buttons);
    mark();
    window.addEventListener('storage', (e) => { if (e.key === KEY) { apply(saved()); mark(); } });  // another tab changed it
    return box;
  }

  document.addEventListener('DOMContentLoaded', () => {
    const slot = document.querySelector('.top-right');
    if (slot) slot.prepend(control());
  });
})();
