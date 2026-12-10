/* afterZERO Cull — Skin Liquid Glass: tema e luz ambiente.
   Carregar ANTES do app.js:  <script src="/static/skin/skin.js"></script>
   API global: window.azSkin.{setTheme, toggleTheme, refresh, setAmbient}
   (A chave de tema é a mesma do afterZERO Edits: "az-theme".) */
(function () {
  const KEY = "az-theme";
  const root = document.documentElement;
  const saved = localStorage.getItem(KEY);
  root.dataset.theme = saved === "branco" ? "branco" : "preto";

  const ICON_SUN =
    '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<circle cx="12" cy="12" r="4"/>' +
    '<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>' +
    "</svg>";
  const ICON_MOON =
    '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>' +
    "</svg>";

  function ensureAmbient() {
    if (document.getElementById("az-ambient")) return;
    const el = document.createElement("div");
    el.id = "az-ambient";
    el.setAttribute("aria-hidden", "true");
    document.body.prepend(el);
  }

  let lastAmbient = "";
  function setAmbient(url) {
    if (!url || url === lastAmbient) return;
    lastAmbient = url;
    const safeUrl = String(url).replace(/"/g, '\\"');
    root.style.setProperty("--az-ambient-img", `url("${safeUrl}")`);
  }

  /* Luz ambiente: foto em foco > inspetor > primeira foto visível > âncora do lote */
  function ambientFromPage() {
    const img =
      document.querySelector(".photo-card.is-focused img") ||
      document.querySelector("#inspector img") ||
      document.querySelector(".photo-card img") ||
      document.querySelector(".context-anchor-thumb img") ||
      document.querySelector(".anchor-thumb-wrap img");
    if (img && img.currentSrc) setAmbient(img.currentSrc);
    else if (img && img.src) setAmbient(img.src);
  }

  function refresh() {
    ambientFromPage();
  }

  let raf = 0;
  function schedule() {
    if (raf) return;
    raf = requestAnimationFrame(() => {
      raf = 0;
      refresh();
    });
  }

  function updateThemeButton(theme) {
    const btn = document.getElementById("btnTheme");
    if (!btn) return;
    const isDark = theme === "preto";
    btn.setAttribute("aria-label", isDark ? "Mudar para tema Branco" : "Mudar para tema Preto");
    btn.setAttribute("title", isDark ? "Tema Branco (Shift+T)" : "Tema Preto (Shift+T)");
    btn.innerHTML = isDark ? ICON_SUN : ICON_MOON;
  }

  function setTheme(t, skipNativeSync) {
    const theme = t === "branco" ? "branco" : "preto";
    root.dataset.theme = theme;
    try {
      localStorage.setItem(KEY, theme);
    } catch {
      // ignore storage errors
    }
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) metaTheme.setAttribute("content", theme === "branco" ? "#EDEDED" : "#050505");
    updateThemeButton(theme);
    if (!skipNativeSync && typeof window.azNative === "function") {
      window.azNative("prefs.set", { key: KEY, value: theme }).catch(() => {});
    }
  }

  function toggleTheme() {
    setTheme(root.dataset.theme === "preto" ? "branco" : "preto");
  }

  function init() {
    ensureAmbient();
    new MutationObserver(schedule).observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["class", "src"],
    });

    const btn = document.getElementById("btnTheme");
    if (btn) btn.addEventListener("click", toggleTheme);

    window.addEventListener("keydown", (e) => {
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey && (e.key === "T" || e.key === "t")) {
        e.preventDefault();
        toggleTheme();
      }
    });

    setTheme(root.dataset.theme, true);
    refresh();

    // Sync theme from native UserDefaults when running inside afterZERO.app
    if (typeof window.azNative === "function") {
      window.azNative("prefs.get", { key: KEY })
        .then((res) => {
          if (res && (res.value === "branco" || res.value === "preto")) {
            setTheme(res.value, true);
          } else {
            window.azNative("prefs.set", { key: KEY, value: root.dataset.theme }).catch(() => {});
          }
        })
        .catch(() => {});
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();

  window.azSkin = { setTheme, toggleTheme, refresh, setAmbient };
})();
