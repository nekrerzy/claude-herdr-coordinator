// Sets the colour theme before first paint (a classic script in <head>; the CSP allows no inline script).
// The saved choice wins; without one the page follows the system and keeps following it.
"use strict";
(function () {
  const KEY = "coord.theme";
  const media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function saved() {
    try { const v = localStorage.getItem(KEY); return v === "light" || v === "dark" ? v : null; } catch (_) { return null; }
  }
  function apply(theme) {
    document.documentElement.dataset.theme = theme;
    window.dispatchEvent(new CustomEvent("coord-theme", { detail: theme })); // the bar's switch follows
  }
  function current() { return saved() || (media && media.matches ? "dark" : "light"); }
  apply(current());
  if (media && media.addEventListener) media.addEventListener("change", () => { if (!saved()) apply(current()); });
  window.CoordTheme = {
    current,
    set(theme) {
      try { localStorage.setItem(KEY, theme); } catch (_) { /* private mode: this page only */ }
      apply(theme);
    },
  };
})();
