/* afterZERO — ponte JS <-> Swift (só ativa dentro do app nativo) e limpeza do antigo PWA */
(() => {
  "use strict";

  // Limpa service workers de instalações antigas (PWA foi removido).
  if (navigator.serviceWorker) {
    navigator.serviceWorker.getRegistrations().then((rs) => rs.forEach((r) => r.unregister())).catch(() => {});
    if (window.caches) caches.keys().then((ks) => ks.forEach((k) => caches.delete(k))).catch(() => {});
  }

  const handler = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.afterzero;
  if (!handler) return; // modo navegador (dev): comportamento padrão

  document.documentElement.classList.add("is-native");
  window.azNative = (cmd, args = {}) => handler.postMessage({ cmd, ...args });

  // Seletor de pasta nativo (NSOpenPanel) no lugar do osascript do servidor.
  const origFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input.url;
    if (url && url.includes("/api/pick-folder")) {
      const path = await window.azNative("pickFolder");
      const body = path ? { cancelled: false, path } : { cancelled: true, path: null };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return origFetch(input, init);
  };

  // Pasta solta na janela ou no ícone do Dock.
  window.azOpenFolder = (path) => {
    const setup = document.getElementById("setupSection");
    const input = document.getElementById("rootDirInput");
    if (!input) return;
    if (setup && setup.classList.contains("hidden")) document.getElementById("btnNewFolder")?.click();
    input.value = path;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    window.azNative("recent.add", { path });
  };

  const hidden = (id) => document.getElementById(id)?.classList.contains("hidden") ?? true;
  let lastSection = "";
  let lastPct = -1;

  function sync() {
    const analysing = !hidden("progressSection");
    const pctText = document.getElementById("progressPercent")?.textContent || "0";
    const pct = analysing ? parseInt(pctText, 10) || 0 : -1;
    if (pct !== lastPct) {
      lastPct = pct;
      window.azNative("progress", { value: pct < 0 ? null : pct / 100 });
    }
    const section = !hidden("progressSection") ? "progress"
      : !hidden("gallerySection") ? "gallery"
      : !hidden("completeSection") ? "complete" : "other";
    if (section !== lastSection) {
      if (lastSection === "progress" && section === "gallery") {
        window.azNative("notify", { title: "Análise concluída", body: "A triagem está pronta para revisão." });
      } else if (section === "complete") {
        window.azNative("notify", { title: "Triagem concluída", body: "Os destaques foram movidos." });
      }
      lastSection = section;
    }
    const n = document.getElementById("countHighlights")?.textContent || "";
    window.azNative("badge", { text: section === "gallery" && n !== "0" ? n : "" });
  }

  new MutationObserver(sync).observe(document.body, {
    subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["class"],
  });

  // Tema salvo no app (UserDefaults) -> aplica antes de a UI aparecer.
  window.azNative("prefs.get", { key: "az-theme" }).then((v) => {
    if (v && window.azSkin && window.azSkin.setTheme) window.azSkin.setTheme(v, true);
  }).catch(() => {});
})();
