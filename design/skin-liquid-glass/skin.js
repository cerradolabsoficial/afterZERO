/* afterZERO Cull — Skin Liquid Glass: tema e luz ambiente.
   Carregar ANTES do app.js:  <script src="/static/skin/skin.js"></script>
   API global: window.azSkin.{setTheme, toggleTheme, refresh, setAmbient}
   (A chave de tema é a mesma do afterZERO Edits: "az-theme".) */
(function () {
  const KEY = "az-theme";
  const root = document.documentElement;
  root.dataset.theme = localStorage.getItem(KEY) || "preto";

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
    root.style.setProperty("--az-ambient-img", `url("${url}")`);
  }

  /* Luz ambiente: foto em foco > primeira foto visível > âncora do lote */
  function ambientFromPage() {
    const img =
      document.querySelector(".photo-card.is-focused img") ||
      document.querySelector("#inspector img") ||
      document.querySelector(".photo-card img") ||
      document.querySelector(".anchor-thumb-wrap img");
    if (img && img.currentSrc) setAmbient(img.currentSrc);
    else if (img && img.src) setAmbient(img.src);
  }

  function refresh() { ambientFromPage(); }

  let raf = 0;
  function schedule() {
    if (raf) return;
    raf = requestAnimationFrame(() => { raf = 0; refresh(); });
  }

  function setTheme(t) {
    root.dataset.theme = t === "branco" ? "branco" : "preto";
    localStorage.setItem(KEY, root.dataset.theme);
    const btn = document.getElementById("btnTheme");
    if (btn) btn.setAttribute("aria-label", root.dataset.theme === "preto" ? "Mudar para tema Branco" : "Mudar para tema Preto");
  }
  function toggleTheme() { setTheme(root.dataset.theme === "preto" ? "branco" : "preto"); }

  function init() {
    ensureAmbient();
    new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
    const btn = document.getElementById("btnTheme");
    if (btn) btn.addEventListener("click", toggleTheme);
    setTheme(root.dataset.theme);
    refresh();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();

  window.azSkin = { setTheme, toggleTheme, refresh, setAmbient };
})();
