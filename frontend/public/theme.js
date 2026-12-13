// Light or dark, for every page: the app (index.html) and the docs (api/guide.py).
//
// A page follows the device until somebody picks in Settings; the pick is kept
// in this browser. Picking what the device already uses forgets the pick, so
// the page follows the device again. A file of its own, loaded before anything
// is drawn, because the security policy allows no script inside a page, and a
// later one would show a white page first.
(() => {
  const KEY = 'syntext.theme';
  const root = document.documentElement;
  const device = matchMedia('(prefers-color-scheme: dark)');

  const isDark = () => {
    let picked = null;
    try { picked = localStorage.getItem(KEY); } catch { /* storage is blocked: follow the device */ }
    return picked ? picked === 'dark' : device.matches;
  };

  const apply = (dark = isDark()) => {
    root.classList.toggle('dark-mode', dark);
    root.style.colorScheme = dark ? 'dark' : 'light';
    dispatchEvent(new Event('syntext-theme'));
  };

  window.syntextPickTheme = (dark) => {
    try {
      if (dark === device.matches) localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, dark ? 'dark' : 'light');
    } catch { /* not kept, but still used until the page closes */ }
    apply(dark);
  };

  device.addEventListener('change', () => apply());
  addEventListener('storage', () => apply()); // picked in another tab
  addEventListener('pageshow', () => apply()); // back to a page the browser kept
  apply();
})();
