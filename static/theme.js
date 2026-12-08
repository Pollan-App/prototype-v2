// The light and dark themes (spec: *Pages*): Auto / Light / Dark, stored per browser in localStorage
// and shared by every tab. Loaded in <head> so the saved theme is set before the first paint.
// style.css holds the colors; no data-theme attribute means "follow the device".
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
  // kept apart from saved() so the switch still shows the choice when localStorage is blocked
  let current = saved();
  apply(current);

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
        set(mode);
      };
      return b;
    });
    const set = (mode) => {
      current = mode;
      apply(mode);
      buttons.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === mode)));
    };
    box.append(...buttons);
    set(current);
    window.addEventListener('storage', (e) => { if (e.key === KEY) set(saved()); });  // another tab changed it
    return box;
  }

  document.addEventListener('DOMContentLoaded', () => {
    const slot = document.querySelector('.top-right');
    if (slot) slot.prepend(control());
  });
})();
