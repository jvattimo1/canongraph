// Applies the saved skin (world + light/dark + reduced motion) to <html> BEFORE the first paint, so
// a themed world never flashes the default skin. A classic script (the CSP allows 'self' scripts,
// not inline ones). Mirrors src/lib/skin.ts bootSkin/stampSkin — tests/skin-boot.test.ts keeps them equal.
(function () {
  var WORLDS = ["default", "forerunner", "matrix", "westeros", "beach"];
  function get(k) {
    try {
      return window.localStorage.getItem(k);
    } catch (e) {
      return null;
    }
  }
  var light = false;
  try {
    light = window.matchMedia("(prefers-color-scheme: light)").matches;
  } catch (e) {
    light = false;
  }
  var w = get("cg.world");
  var t = get("cg.theme");
  var root = document.documentElement;
  root.dataset.world = WORLDS.indexOf(w) >= 0 ? w : "default";
  root.dataset.theme = t === "light" ? "light" : t === "system" ? (light ? "light" : "dark") : "dark";
  root.dataset.reducedMotion = String(get("cg.reducedMotion") === "true");
})();
