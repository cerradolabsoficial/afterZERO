/* afterZERO 2.0 — Batch Edit Workspace, Drives, Lightroom Guidance & PWA Registration */

(() => {
  "use strict";

  const LS_LR_MODE = "afterzero.lr_mode";
  const LS_RECENT_FOLDERS = "afterzero.recent_edit_folders";
  const LS_GUIDE_CHECKS = "afterzero.guide_checks";

  const editState = {
    activeTab: "culling", // "culling" | "edit"
    lrMode: localStorage.getItem(LS_LR_MODE) || "classic",
    rootDir: "",
    anchors: [],
    contexts: [],
    plans: [],
    counts: { total: 0, anchors: 0, targets: 0, selected: 0, orphans: 0, existing_xmp: 0 },
    targetFilter: "all", // "all" | "selected" | "orphans" | "has_xmp"
    selectedIds: new Set(),
    hasUndoLog: false,
    undoSummary: null,
    pollTimer: null,
    options: {
      adapt_exposure: true,
      adapt_wb: true,
      adapt_tone: true,
      smooth_bursts: true,
      prioritize_faces: true,
      overwrite_existing_xmp: false,
      copy_local_masks: false,
      copy_crop: false,
      strength: "balanced",
      anchor_enabled: {},
      anchor_labels: {},
      manual_overrides: {},
    },
  };

  const $ = (id) => document.getElementById(id);

  const els = {
    modeBtnCulling: $("modeBtnCulling"),
    modeBtnEdit: $("modeBtnEdit"),
    cullingWorkspace: $("cullingWorkspace"),
    editWorkspace: $("editWorkspace"),

    editStatusPill: $("editStatusPill"),
    editTopAnchors: $("editTopAnchors"),
    editTopSelected: $("editTopSelected"),
    editTopTargets: $("editTopTargets"),
    editTopbarActions: $("editTopbarActions"),
    btnEditTopUndo: $("btnEditTopUndo"),
    btnEditTopApply: $("btnEditTopApply"),
    btnEditTopCount: $("btnEditTopCount"),

    btnGoToBatchEdit: $("btnGoToBatchEdit"),
    btnQuickGuide: $("btnQuickGuide"),
    quickGuideModal: $("quickGuideModal"),
    closeQuickGuide: $("closeQuickGuide"),
    btnCloseQuickGuideFooter: $("btnCloseQuickGuideFooter"),
    btnResetGuideChecklist: $("btnResetGuideChecklist"),
    guideChecklist: $("guideChecklist"),

    editStepper: $("editStepper"),
    editSetupPanel: $("editSetupPanel"),
    editProgressPanel: $("editProgressPanel"),
    editReviewPanel: $("editReviewPanel"),
    editCompletePanel: $("editCompletePanel"),

    editDrivesChips: $("editDrivesChips"),
    btnRefreshDrives: $("btnRefreshDrives"),
    editRecentWrap: $("editRecentWrap"),
    editRecentChips: $("editRecentChips"),
    editScanForm: $("editScanForm"),
    editRootDirInput: $("editRootDirInput"),
    btnEditPickFolder: $("btnEditPickFolder"),
    btnEditOpenFinder: $("btnEditOpenFinder"),
    editSetupUndoBanner: $("editSetupUndoBanner"),
    editSetupUndoText: $("editSetupUndoText"),
    btnEditSetupUndo: $("btnEditSetupUndo"),
    lrModeCards: $("lrModeCards"),
    editReminderBox: $("editReminderBox"),
    btnEditLaunchLr: $("btnEditLaunchLr"),

    editProgressMessage: $("editProgressMessage"),
    editProgressBarFill: $("editProgressBarFill"),
    editProgressCount: $("editProgressCount"),
    editProgressPercent: $("editProgressPercent"),
    editProgressElapsed: $("editProgressElapsed"),

    editActiveFolderLabel: $("editActiveFolderLabel"),
    btnEditChangeFolder: $("btnEditChangeFolder"),
    btnEditReviewFinder: $("btnEditReviewFinder"),
    btnEditReviewLr: $("btnEditReviewLr"),
    btnEditRescan: $("btnEditRescan"),

    editNoAnchorsCard: $("editNoAnchorsCard"),
    editNoAnchorsSteps: $("editNoAnchorsSteps"),
    btnNoAnchorLr: $("btnNoAnchorLr"),
    btnNoAnchorFinder: $("btnNoAnchorFinder"),
    btnNoAnchorRescan: $("btnNoAnchorRescan"),

    editHasAnchorsContent: $("editHasAnchorsContent"),
    editAnchorsGrid: $("editAnchorsGrid"),
    editContextsGrid: $("editContextsGrid"),
    editOrphanBanner: $("editOrphanBanner"),
    editOrphanText: $("editOrphanText"),
    btnFilterOrphans: $("btnFilterOrphans"),

    editStrengthGroup: $("editStrengthGroup"),
    optAdaptExposure: $("optAdaptExposure"),
    optAdaptWb: $("optAdaptWb"),
    optAdaptTone: $("optAdaptTone"),
    optSmoothBursts: $("optSmoothBursts"),
    optPrioritizeFaces: $("optPrioritizeFaces"),
    optOverwriteXmp: $("optOverwriteXmp"),
    optCopyLocalMasks: $("optCopyLocalMasks"),

    editTargetFilters: $("editTargetFilters"),
    efCountAll: $("efCountAll"),
    efCountSelected: $("efCountSelected"),
    efCountOrphans: $("efCountOrphans"),
    efCountXmp: $("efCountXmp"),
    btnEditSelectAll: $("btnEditSelectAll"),
    btnEditSelectNone: $("btnEditSelectNone"),
    btnEditApplyMain: $("btnEditApplyMain"),
    btnEditApplyCount: $("btnEditApplyCount"),
    editTargetsGrid: $("editTargetsGrid"),

    editCompleteSummary: $("editCompleteSummary"),
    editCompleteChecklist: $("editCompleteChecklist"),
    btnEditCompleteUndo: $("btnEditCompleteUndo"),
    btnEditCompleteFinder: $("btnEditCompleteFinder"),
    btnEditCompleteLr: $("btnEditCompleteLr"),
    btnEditNewFolder: $("btnEditNewFolder"),
    toastContainer: $("toastContainer"),
  };

  function toast(msg, type = "info") {
    if (!els.toastContainer) return;
    const div = document.createElement("div");
    div.className = `toast ${type}`;
    div.textContent = msg;
    els.toastContainer.appendChild(div);
    setTimeout(() => div.remove(), 4200);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function api(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `Erro HTTP ${resp.status}`);
    }
    return data;
  }

  function fmtSigned(val, decimals = 0, suffix = "") {
    const n = Number(val || 0);
    if (decimals > 0) {
      const s = n.toFixed(decimals);
      return `${n > 0 ? "+" : ""}${s}${suffix}`;
    }
    const r = Math.round(n);
    return `${r > 0 ? "+" : ""}${r}${suffix}`;
  }

  /* ==================== Tab Switching & Stepper ==================== */

  function switchTab(mode, prefillFolder = "") {
    editState.activeTab = mode === "edit" ? "edit" : "culling";
    const isEdit = editState.activeTab === "edit";

    els.modeBtnCulling.classList.toggle("active", !isEdit);
    els.modeBtnCulling.setAttribute("aria-selected", String(!isEdit));
    els.modeBtnEdit.classList.toggle("active", isEdit);
    els.modeBtnEdit.setAttribute("aria-selected", String(isEdit));

    els.cullingWorkspace.classList.toggle("hidden", isEdit);
    els.editWorkspace.classList.toggle("hidden", !isEdit);

    document.querySelectorAll(".culling-only").forEach((el) => el.classList.toggle("hidden", isEdit));
    document.querySelectorAll(".edit-only").forEach((el) => el.classList.toggle("hidden", !isEdit));

    if (isEdit) {
      if (prefillFolder) {
        els.editRootDirInput.value = prefillFolder;
        checkEditUndoStatus(prefillFolder);
      }
      loadDrives();
      renderRecentFolders();
      updateTopEditControls();
    }
  }

  window.afterZeroSwitchTab = switchTab;

  function showEditPanel(panel) {
    els.editSetupPanel.classList.toggle("hidden", panel !== "setup");
    els.editProgressPanel.classList.toggle("hidden", panel !== "progress");
    els.editReviewPanel.classList.toggle("hidden", panel !== "review");
    els.editCompletePanel.classList.toggle("hidden", panel !== "complete");

    let activeStep = 1;
    if (panel === "progress") activeStep = 2;
    else if (panel === "review") {
      activeStep = editState.anchors.length === 0 ? 2 : 3;
    } else if (panel === "complete") {
      activeStep = 4;
    }

    els.editStepper.querySelectorAll(".step-pill").forEach((pill) => {
      const step = Number(pill.dataset.step);
      pill.classList.toggle("active", step === activeStep);
      pill.classList.toggle("done", step < activeStep);
    });
  }

  /* ==================== Lightroom Mode & Reminders ==================== */

  function getLrVariant() {
    return editState.lrMode === "classic" ? "classic" : "cc";
  }

  function renderLrReminder() {
    els.lrModeCards.querySelectorAll(".lr-card").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.lrMode === editState.lrMode);
    });

    if (editState.lrMode === "classic") {
      els.editReminderBox.innerHTML = `
        <strong>Fluxo rápido no Lightroom Classic:</strong>
        <ol>
          <li>Importe a pasta escolhida usando <strong>"Adicionar"</strong> (não mover).</li>
          <li>Edite de <strong>2 a 5 fotos-âncora</strong> (1 por clima de luz: ex. externo, sombra, flash).</li>
          <li>Selecione só essas 2–5 fotos e aperte <kbd>Cmd</kbd>+<kbd>S</kbd> para gravar os <code>.xmp</code>, depois clique em <strong>Escanear Pasta</strong> abaixo.</li>
        </ol>
      `;
      els.editNoAnchorsSteps.innerHTML = `
        <ol>
          <li>Clique em <strong>Abrir Lightroom</strong> e importe esta pasta usando <strong>"Adicionar"</strong>.</li>
          <li>Edite de <strong>2 a 5 fotos</strong> (uma de cada clima de luz).</li>
          <li>Selecione só essas fotos editadas e aperte <kbd>Cmd</kbd>+<kbd>S</kbd>.</li>
          <li>Volte aqui e clique em <strong>Já editei! Re-escanear agora</strong>.</li>
        </ol>
      `;
    } else if (editState.lrMode === "cc_local") {
      els.editReminderBox.innerHTML = `
        <strong>Fluxo rápido no Lightroom Normal (aba Local):</strong>
        <ol>
          <li>No Lightroom, clique na aba <strong>Local</strong> e abra esta pasta.</li>
          <li>Edite de <strong>2 a 5 fotos-âncora</strong> (ele já salva o <code>.xmp</code> sozinho!).</li>
          <li>Volte aqui e clique em <strong>Escanear Pasta</strong> abaixo.</li>
        </ol>
      `;
      els.editNoAnchorsSteps.innerHTML = `
        <ol>
          <li>Clique em <strong>Abrir Lightroom</strong> e entre na aba <strong>Local</strong>.</li>
          <li>Navegue até esta pasta e edite de <strong>2 a 5 fotos</strong>.</li>
          <li>Volte aqui e clique em <strong>Já editei! Re-escanear agora</strong>.</li>
        </ol>
      `;
    } else {
      els.editReminderBox.innerHTML = `
        <strong>⚠️ Atenção para Lightroom Normal na Nuvem:</strong>
        <ol>
          <li><strong>NÃO importe para a Nuvem ainda!</strong> Primeiro abra a pasta na aba <strong>Local</strong> do Lightroom.</li>
          <li>Edite <strong>2 a 5 fotos-âncora</strong> lá na aba Local e rode o afterZERO aqui.</li>
          <li>Depois que o afterZERO gerar todos os <code>.xmp</code>, aí sim importe/copie a pasta para a <strong>Nuvem</strong> — ela já sobe inteira editada!</li>
        </ol>
      `;
      els.editNoAnchorsSteps.innerHTML = `
        <ol>
          <li>Abra o Lightroom na aba <strong>Local</strong> (antes de enviar pra Nuvem).</li>
          <li>Edite de <strong>2 a 5 fotos</strong> nesta pasta.</li>
          <li>Volte aqui e clique em <strong>Já editei! Re-escanear agora</strong>.</li>
        </ol>
      `;
    }
  }

  async function launchLightroom() {
    try {
      const res = await api("/api/open-lightroom", {
        method: "POST",
        body: JSON.stringify({ variant: getLrVariant() }),
      });
      toast(`Abrindo ${res.app || "Lightroom"}...`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function openInFinder(pathStr) {
    const p = (pathStr || "").trim();
    if (!p) {
      toast("Informe ou escolha uma pasta primeiro.", "error");
      return;
    }
    try {
      await api("/api/open-in-finder", {
        method: "POST",
        body: JSON.stringify({ path: p }),
      });
    } catch (err) {
      toast(err.message, "error");
    }
  }

  /* ==================== Drives & Recent Folders ==================== */

  function saveRecentFolder(pathStr) {
    const clean = (pathStr || "").trim();
    if (!clean) return;
    let list = [];
    try {
      list = JSON.parse(localStorage.getItem(LS_RECENT_FOLDERS) || "[]");
    } catch {
      list = [];
    }
    list = [clean, ...list.filter((p) => p !== clean)].slice(0, 6);
    localStorage.setItem(LS_RECENT_FOLDERS, JSON.stringify(list));
    renderRecentFolders();
  }

  function renderRecentFolders() {
    let list = [];
    try {
      list = JSON.parse(localStorage.getItem(LS_RECENT_FOLDERS) || "[]");
    } catch {
      list = [];
    }
    if (!list.length) {
      els.editRecentWrap.classList.add("hidden");
      return;
    }
    els.editRecentWrap.classList.remove("hidden");
    els.editRecentChips.innerHTML = "";
    list.forEach((p) => {
      const parts = p.split("/").filter(Boolean);
      const label = parts.slice(-2).join("/") || p;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "drive-chip";
      btn.title = p;
      btn.textContent = `🕘 ${label}`;
      btn.addEventListener("click", () => {
        els.editRootDirInput.value = p;
        checkEditUndoStatus(p);
      });
      els.editRecentChips.appendChild(btn);
    });
  }

  async function loadDrives() {
    try {
      const data = await api("/api/drives");
      els.editDrivesChips.innerHTML = "";
      const items = [...(data.drives || []), ...(data.shortcuts || [])];
      items.forEach((d) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `drive-chip ${d.kind === "external" ? "external" : ""}`;
        btn.title = d.path;
        const icon = d.kind === "external" ? "💾" : d.kind === "internal" ? "🖥" : "📂";
        btn.textContent = `${icon} ${d.name}`;
        btn.addEventListener("click", async () => {
          // If it's a drive or shortcut, open native picker or fill path directly
          els.editRootDirInput.value = d.path;
          checkEditUndoStatus(d.path);
          toast(`Selecionado: ${d.path} — escolha a subpasta com "Escolher Pasta…" se precisar.`, "info");
        });
        els.editDrivesChips.appendChild(btn);
      });
    } catch {
      // Ignore quietly
    }
  }

  async function checkEditUndoStatus(pathStr) {
    const trimmed = (pathStr || "").trim();
    if (!trimmed) {
      els.editSetupUndoBanner.classList.add("hidden");
      return;
    }
    try {
      const data = await api(`/api/edit/undo-status?root_dir=${encodeURIComponent(trimmed)}`);
      if (data.has_undo_log) {
        editState.hasUndoLog = true;
        editState.undoSummary = data.undo_summary;
        const created = data.undo_summary?.total_created ?? 0;
        const over = data.undo_summary?.total_overwritten ?? 0;
        els.editSetupUndoText.textContent =
          `Última edição em lote registrada: ${created} .xmp criado(s)` +
          (over ? ` e ${over} restaurável(eis).` : ".");
        els.editSetupUndoBanner.classList.remove("hidden");
      } else {
        editState.hasUndoLog = false;
        editState.undoSummary = null;
        els.editSetupUndoBanner.classList.add("hidden");
      }
      updateTopEditControls();
    } catch {
      els.editSetupUndoBanner.classList.add("hidden");
    }
  }

  /* ==================== Scan & Progress Polling ==================== */

  async function startEditScan(event) {
    if (event) event.preventDefault();
    const rootDir = els.editRootDirInput.value.trim();
    if (!rootDir) {
      toast("Informe a pasta com as fotos RAW.", "error");
      return;
    }

    saveRecentFolder(rootDir);
    if (editState.pollTimer) {
      clearInterval(editState.pollTimer);
      editState.pollTimer = null;
    }

    try {
      await api("/api/edit/scan", {
        method: "POST",
        body: JSON.stringify({ root_dir: rootDir }),
      });
      editState.rootDir = rootDir;
      showEditPanel("progress");
      startEditPolling();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function startEditPolling() {
    if (editState.pollTimer) clearInterval(editState.pollTimer);
    const poll = async () => {
      try {
        const prog = await api("/api/edit/progress");
        els.editProgressMessage.textContent = prog.message || "Processando...";
        els.editProgressBarFill.style.width = `${prog.percent || 0}%`;
        els.editProgressCount.textContent = `${prog.current || 0} / ${prog.total || 0}`;
        els.editProgressPercent.textContent = `${Math.round(prog.percent || 0)}%`;
        els.editProgressElapsed.textContent = `${(prog.elapsed_seconds || 0).toFixed(1)}s`;

        if (prog.status === "completed") {
          clearInterval(editState.pollTimer);
          editState.pollTimer = null;
          await loadEditSession(true);
        } else if (prog.status === "error") {
          clearInterval(editState.pollTimer);
          editState.pollTimer = null;
          showEditPanel("setup");
          toast(prog.error || "Erro ao escanear pasta.", "error");
        }
      } catch (err) {
        clearInterval(editState.pollTimer);
        editState.pollTimer = null;
        toast(err.message, "error");
      }
    };
    poll();
    editState.pollTimer = setInterval(poll, 350);
  }

  async function loadEditSession(resetSelection = false) {
    const data = await api("/api/edit/session");
    applySessionData(data, resetSelection);

    if (data.apply_completed && data.last_apply_result) {
      renderEditComplete(data.last_apply_result);
    } else if (data.plans && data.plans.length > 0) {
      showEditPanel("review");
    } else if (data.progress?.status === "completed") {
      showEditPanel("setup");
      toast(data.progress.message || "Nenhum RAW encontrado nesta pasta.", "error");
    }
  }

  function applySessionData(data, resetSelection = false) {
    editState.rootDir = data.root_dir || editState.rootDir;
    editState.anchors = data.anchors || [];
    editState.contexts = data.contexts || [];
    editState.plans = data.plans || [];
    editState.counts = data.counts || {
      total: 0,
      anchors: 0,
      targets: 0,
      selected: 0,
      orphans: 0,
      existing_xmp: 0,
    };
    editState.hasUndoLog = Boolean(data.has_undo_log);
    editState.undoSummary = data.undo_summary || null;

    if (data.options) {
      editState.options = data.options;
      syncOptionsToUI();
    }

    const targets = editState.plans.filter((p) => !p.is_anchor);
    if (resetSelection) {
      editState.selectedIds = new Set(targets.filter((p) => p.selected).map((p) => p.photo_id));
    } else {
      // Keep user's checkmarks, but auto-uncheck existing_xmp if overwrite is disabled
      const next = new Set();
      targets.forEach((p) => {
        if (editState.selectedIds.has(p.photo_id)) {
          if (!p.has_existing_xmp || editState.options.overwrite_existing_xmp) {
            next.add(p.photo_id);
          }
        } else if (resetSelection && p.selected) {
          next.add(p.photo_id);
        }
      });
      if (editState.selectedIds.size === 0 && targets.some((p) => p.selected)) {
        // Fallback when initializing from session resume
        targets.filter((p) => p.selected).forEach((p) => next.add(p.photo_id));
      }
      editState.selectedIds = next;
    }

    renderReview();
    updateTopEditControls();
  }

  function syncOptionsToUI() {
    const o = editState.options;
    els.optAdaptExposure.checked = Boolean(o.adapt_exposure);
    els.optAdaptWb.checked = Boolean(o.adapt_wb);
    els.optAdaptTone.checked = Boolean(o.adapt_tone);
    els.optSmoothBursts.checked = Boolean(o.smooth_bursts);
    els.optPrioritizeFaces.checked = Boolean(o.prioritize_faces);
    els.optOverwriteXmp.checked = Boolean(o.overwrite_existing_xmp);
    els.optCopyLocalMasks.checked = Boolean(o.copy_local_masks);

    els.editStrengthGroup.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.strength === (o.strength || "balanced"));
    });
  }

  let recalcTimer = null;
  function scheduleRecalculate(resetExistingCheckboxes = false) {
    clearTimeout(recalcTimer);
    recalcTimer = setTimeout(async () => {
      try {
        const data = await api("/api/edit/preview-plan", {
          method: "POST",
          body: JSON.stringify({ options: editState.options }),
        });
        applySessionData(data, resetExistingCheckboxes);
      } catch (err) {
        toast(err.message, "error");
      }
    }, 120);
  }

  /* ==================== Render Review UI ==================== */

  function updateTopEditControls() {
    const targets = editState.plans.filter((p) => !p.is_anchor);
    const selCount = targets.filter((p) => editState.selectedIds.has(p.photo_id)).length;

    els.editTopAnchors.textContent = String(editState.anchors.length);
    els.editTopSelected.textContent = String(selCount);
    els.editTopTargets.textContent = String(targets.length);
    els.btnEditApplyCount.textContent = String(selCount);
    els.btnEditTopCount.textContent = String(selCount);

    const hasAnchors = editState.anchors.length > 0 && targets.length > 0;
    const canApply = hasAnchors && selCount > 0;

    els.btnEditApplyMain.disabled = !canApply;
    els.btnEditTopApply.disabled = !canApply;
    els.btnEditTopApply.classList.toggle(
      "hidden",
      els.editReviewPanel.classList.contains("hidden") || !hasAnchors
    );
    els.btnEditTopUndo.classList.toggle("hidden", !editState.hasUndoLog);
  }

  function renderReview() {
    els.editActiveFolderLabel.textContent = editState.rootDir || "";

    if (editState.anchors.length === 0) {
      els.editNoAnchorsCard.classList.remove("hidden");
      els.editHasAnchorsContent.classList.add("hidden");
      return;
    }

    els.editNoAnchorsCard.classList.add("hidden");
    els.editHasAnchorsContent.classList.remove("hidden");

    renderAnchorsGrid();
    renderContextsGrid();
    renderTargetsGrid();
  }

  function renderAnchorsGrid() {
    els.editAnchorsGrid.innerHTML = "";
    editState.anchors.forEach((a) => {
      const s = a.sliders || {};
      const card = document.createElement("div");
      card.className = `anchor-card ${a.enabled ? "" : "disabled"}`;
      card.innerHTML = `
        <div class="anchor-thumb-wrap">
          ${a.thumb_url ? `<img src="${escapeHtml(a.thumb_url)}" alt="${escapeHtml(a.filename)}" loading="lazy" />` : ""}
          <label class="anchor-enable-pill">
            <input type="checkbox" ${a.enabled ? "checked" : ""} data-anchor-toggle="${escapeHtml(a.photo_id)}" />
            <span>${a.enabled ? "★ Âncora ativa" : "Inativa"}</span>
          </label>
        </div>
        <div class="anchor-body">
          <div class="anchor-title-row">
            <span><code>${escapeHtml(a.filename)}</code></span>
            <span>${a.assigned_count} foto(s)</span>
          </div>
          <input
            type="text"
            class="anchor-label-input"
            value="${escapeHtml(a.label)}"
            placeholder="Apelido (ex: Cerimônia)"
            data-anchor-label="${escapeHtml(a.photo_id)}"
          />
          <div class="slider-pills">
            <span class="slider-pill">Exp <strong>${fmtSigned(s.exposure, 2)}</strong></span>
            <span class="slider-pill">WB <strong>${Math.round(s.temperature || 5500)}K</strong></span>
            <span class="slider-pill">Tint <strong>${fmtSigned(s.tint)}</strong></span>
            <span class="slider-pill">High <strong>${fmtSigned(s.highlights)}</strong></span>
            <span class="slider-pill">Shad <strong>${fmtSigned(s.shadows)}</strong></span>
          </div>
        </div>
      `;

      const cb = card.querySelector("[data-anchor-toggle]");
      cb.addEventListener("change", () => {
        editState.options.anchor_enabled[a.photo_id] = cb.checked;
        scheduleRecalculate(false);
      });

      const labelInput = card.querySelector("[data-anchor-label]");
      labelInput.addEventListener("change", () => {
        editState.options.anchor_labels[a.photo_id] = labelInput.value.trim();
        scheduleRecalculate(false);
      });

      els.editAnchorsGrid.appendChild(card);
    });
  }

  function renderContextsGrid() {
    els.editContextsGrid.innerHTML = "";
    editState.contexts.forEach((ctx) => {
      const card = document.createElement("div");
      card.className = "context-card";
      card.innerHTML = `
        ${ctx.thumb_url ? `<img src="${escapeHtml(ctx.thumb_url)}" alt="" />` : ""}
        <div class="context-meta">
          <div class="context-title">${escapeHtml(ctx.label)} ${ctx.flash_fired ? "⚡" : ""}</div>
          <div class="context-sub">${ctx.target_count} foto(s) pareadas · Confiança média ${ctx.avg_confidence}%</div>
        </div>
      `;
      els.editContextsGrid.appendChild(card);
    });

    const targets = editState.plans.filter((p) => !p.is_anchor);
    const orphans = targets.filter((p) => p.is_orphan);
    if (orphans.length > 0) {
      els.editOrphanBanner.classList.remove("hidden");
      els.editOrphanText.textContent =
        `${orphans.length} foto(s) têm iluminação bem diferente das âncoras atuais (ex: flash ou mudança forte de ambiente). Confira se vale editar +1 âncora no Lightroom.`;
    } else {
      els.editOrphanBanner.classList.add("hidden");
    }
  }

  function getFilteredTargets() {
    const targets = editState.plans.filter((p) => !p.is_anchor);
    if (editState.targetFilter === "selected") {
      return targets.filter((p) => editState.selectedIds.has(p.photo_id));
    }
    if (editState.targetFilter === "orphans") {
      return targets.filter((p) => p.is_orphan);
    }
    if (editState.targetFilter === "has_xmp") {
      return targets.filter((p) => p.has_existing_xmp);
    }
    return targets;
  }

  function renderTargetsGrid() {
    const targets = editState.plans.filter((p) => !p.is_anchor);
    const selCount = targets.filter((p) => editState.selectedIds.has(p.photo_id)).length;
    const orphanCount = targets.filter((p) => p.is_orphan).length;
    const xmpCount = targets.filter((p) => p.has_existing_xmp).length;

    els.efCountAll.textContent = String(targets.length);
    els.efCountSelected.textContent = String(selCount);
    els.efCountOrphans.textContent = String(orphanCount);
    els.efCountXmp.textContent = String(xmpCount);

    const visible = getFilteredTargets();
    els.editTargetsGrid.innerHTML = "";

    if (visible.length === 0) {
      els.editTargetsGrid.innerHTML =
        `<div class="empty-state"><p>Nenhuma foto neste filtro.</p></div>`;
      return;
    }

    const activeAnchors = editState.anchors.filter((a) => a.enabled);

    visible.forEach((p) => {
      const isChecked = editState.selectedIds.has(p.photo_id);
      const d = p.deltas || {};
      const ps = p.predicted_sliders || {};
      const card = document.createElement("div");
      card.className = `target-card ${isChecked ? "selected" : "unselected"} ${p.is_orphan ? "orphan" : ""}`;

      const optionsHtml = activeAnchors
        .map(
          (a) =>
            `<option value="${escapeHtml(a.photo_id)}" ${a.photo_id === p.assigned_anchor_id ? "selected" : ""}>↳ ${escapeHtml(a.label)} (${escapeHtml(a.filename)})</option>`
        )
        .join("");

      card.innerHTML = `
        <div class="target-thumb-wrap">
          ${p.thumb_url ? `<img src="${escapeHtml(p.thumb_url)}" alt="${escapeHtml(p.filename)}" loading="lazy" />` : ""}
          <label class="target-check-pill">
            <input type="checkbox" ${isChecked ? "checked" : ""} />
            <span>${isChecked ? "Aplicar" : "Ignorar"}</span>
          </label>
          <span class="conf-badge ${p.is_orphan ? "warn" : "good"}">
            ${p.is_orphan ? `⚠ ${p.confidence}%` : `${p.confidence}%`}
          </span>
        </div>
        <div class="target-body">
          <div class="target-name-row">
            <span>${escapeHtml(p.filename)}${p.flash_fired ? " ⚡" : ""}</span>
            ${p.has_existing_xmp ? `<span class="xmp-existing-tag">Já tem XMP</span>` : ""}
          </div>
          <select class="target-anchor-select" title="Trocar âncora usada nesta foto">
            ${optionsHtml}
          </select>
          <div class="slider-pills">
            <span class="slider-pill">Exp <strong>${fmtSigned(ps.Exposure2012, 2)}</strong> (${fmtSigned(d.exposure, 2)})</span>
            <span class="slider-pill">WB <strong>${Math.round(ps.Temperature || 5500)}K</strong> (${fmtSigned(d.temperature, 0, "K")})</span>
            <span class="slider-pill">Shad <strong>${fmtSigned(ps.Shadows2012)}</strong></span>
            <span class="slider-pill">High <strong>${fmtSigned(ps.Highlights2012)}</strong></span>
          </div>
          ${p.is_orphan && p.warning_reason ? `<div class="target-warning-msg">⚠ ${escapeHtml(p.warning_reason)}</div>` : ""}
        </div>
      `;

      const cb = card.querySelector(".target-check-pill input");
      const thumbWrap = card.querySelector(".target-thumb-wrap");
      const toggleItem = () => {
        if (p.has_existing_xmp && !editState.options.overwrite_existing_xmp && !editState.selectedIds.has(p.photo_id)) {
          toast("Ative a caixa 'Sobrescrever fotos que já têm .xmp' acima para editar esta foto.", "info");
          cb.checked = false;
          return;
        }
        if (editState.selectedIds.has(p.photo_id)) {
          editState.selectedIds.delete(p.photo_id);
        } else {
          editState.selectedIds.add(p.photo_id);
        }
        renderTargetsGrid();
        updateTopEditControls();
      };

      cb.addEventListener("click", (e) => e.stopPropagation());
      cb.addEventListener("change", toggleItem);
      thumbWrap.addEventListener("click", (e) => {
        if (!e.target.closest(".target-check-pill")) {
          toggleItem();
        }
      });

      const select = card.querySelector(".target-anchor-select");
      select.addEventListener("change", () => {
        editState.options.manual_overrides[p.photo_id] = select.value;
        scheduleRecalculate(false);
      });

      els.editTargetsGrid.appendChild(card);
    });
  }

  /* ==================== Apply & Undo ==================== */

  async function applyBatchEdit() {
    const selectedIds = Array.from(editState.selectedIds);
    if (!selectedIds.length) {
      toast("Nenhuma foto selecionada para aplicar.", "error");
      return;
    }

    els.btnEditApplyMain.disabled = true;
    els.btnEditTopApply.disabled = true;
    els.btnEditApplyMain.textContent = "Gravando .xmp...";

    try {
      const res = await api("/api/edit/apply", {
        method: "POST",
        body: JSON.stringify({
          root_dir: editState.rootDir,
          photo_ids: selectedIds,
          options: editState.options,
        }),
      });
      editState.hasUndoLog = true;
      renderEditComplete(res);
      updateTopEditControls();
      toast(`${res.total_written} arquivo(s) .xmp gravados com sucesso!`, "success");
    } catch (err) {
      toast(err.message, "error");
      updateTopEditControls();
    } finally {
      els.btnEditApplyMain.innerHTML = `✨ Aplicar Edição em Lote (<span id="btnEditApplyCount">${selectedIds.length}</span>)`;
      els.btnEditApplyCount = $("btnEditApplyCount");
    }
  }

  function renderEditComplete(res) {
    showEditPanel("complete");
    els.editCompleteSummary.textContent =
      `${res.total_written} arquivo(s) .xmp foram gravados (${res.total_created} novos, ${res.total_overwritten} atualizados). ` +
      `Todas as fotos-âncora foram preservadas intactas e um backup de segurança foi salvo.`;

    if (editState.lrMode === "classic") {
      els.editCompleteChecklist.innerHTML = `
        <li>Clique em <strong>Abrir Lightroom agora</strong> (ou volte para a janela do Lightroom Classic).</li>
        <li>Aperte <kbd>Cmd</kbd>+<kbd>A</kbd> para selecionar todas as fotos da pasta.</li>
        <li>No menu superior: <strong>Metadados → Ler metadados de arquivos</strong> (todas as fotos atualizam na sua frente!).</li>
        <li>Faça o pente-fino nas fotos principais e exporte para o cliente.</li>
      `;
    } else if (editState.lrMode === "cc_local") {
      els.editCompleteChecklist.innerHTML = `
        <li>Clique em <strong>Abrir Lightroom agora</strong> e vá para a aba <strong>Local</strong>.</li>
        <li>Os ajustes já aparecem aplicados automaticamente em todas as fotos!</li>
        <li>Se alguma foto demorar a atualizar a miniatura, clique nela uma vez ou troque de pasta e volte.</li>
      `;
    } else {
      els.editCompleteChecklist.innerHTML = `
        <li>Abra o Lightroom na aba <strong>Local</strong> para conferir que todas as fotos já estão editadas.</li>
        <li><strong>Agora sim:</strong> clique em <strong>Adicionar fotos / Copiar para a Nuvem</strong> se quiser sincronizar esse álbum na nuvem da Adobe.</li>
        <li>Os ajustes <code>.xmp</code> já serão importados junto com cada RAW!</li>
      `;
    }
  }

  async function undoBatchEdit() {
    const targetRoot = editState.rootDir || els.editRootDirInput.value.trim();
    if (!targetRoot) return;
    if (!window.confirm("Desfazer a última edição em lote nesta pasta? Novos .xmp gerados serão removidos e backups restaurados.")) {
      return;
    }

    try {
      const res = await api("/api/edit/undo", {
        method: "POST",
        body: JSON.stringify({ root_dir: targetRoot }),
      });
      editState.hasUndoLog = false;
      editState.undoSummary = null;
      els.editSetupUndoBanner.classList.add("hidden");
      updateTopEditControls();
      toast(
        `Edição desfeita! ${res.deleted_count} .xmp removidos e ${res.restored_count} restaurados.`,
        "success"
      );
      if (!els.editCompletePanel.classList.contains("hidden")) {
        showEditPanel("setup");
        els.editRootDirInput.value = targetRoot;
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  /* ==================== ADHD Quick Guide Modal ==================== */

  function initQuickGuide() {
    let saved = {};
    try {
      saved = JSON.parse(localStorage.getItem(LS_GUIDE_CHECKS) || "{}");
    } catch {
      saved = {};
    }

    els.guideChecklist.querySelectorAll(".guide-check-item").forEach((item) => {
      const cb = item.querySelector("input[type='checkbox']");
      const key = cb.dataset.guideStep;
      cb.checked = Boolean(saved[key]);
      item.classList.toggle("checked", cb.checked);

      cb.addEventListener("change", () => {
        saved[key] = cb.checked;
        item.classList.toggle("checked", cb.checked);
        localStorage.setItem(LS_GUIDE_CHECKS, JSON.stringify(saved));
      });
    });

    els.btnResetGuideChecklist.addEventListener("click", () => {
      saved = {};
      localStorage.removeItem(LS_GUIDE_CHECKS);
      els.guideChecklist.querySelectorAll(".guide-check-item").forEach((item) => {
        item.querySelector("input").checked = false;
        item.classList.remove("checked");
      });
      toast("Checklist zerado para o próximo evento!", "info");
    });

    const openGuide = () => els.quickGuideModal.classList.remove("hidden");
    const closeGuide = () => els.quickGuideModal.classList.add("hidden");

    els.btnQuickGuide.addEventListener("click", openGuide);
    els.closeQuickGuide.addEventListener("click", closeGuide);
    els.btnCloseQuickGuideFooter.addEventListener("click", closeGuide);
    els.quickGuideModal.addEventListener("click", (e) => {
      if (e.target === els.quickGuideModal) closeGuide();
    });

    window.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !els.quickGuideModal.classList.contains("hidden")) {
        closeGuide();
      }
    });
  }

  /* ==================== Bind Events & PWA ==================== */

  function bindEvents() {
    els.modeBtnCulling.addEventListener("click", () => switchTab("culling"));
    els.modeBtnEdit.addEventListener("click", () => switchTab("edit"));

    if (els.btnGoToBatchEdit) {
      els.btnGoToBatchEdit.addEventListener("click", async () => {
        let targetPath = "";
        try {
          const sess = await api("/api/session");
          targetPath = sess.last_move_result?.highlights_dir || sess.undo_summary?.highlights_dir || "";
        } catch {
          targetPath = "";
        }
        if (!targetPath) {
          const rootVal = document.getElementById("rootDirInput")?.value?.trim();
          if (rootVal) targetPath = `${rootVal.replace(/\/+$/, "")}/highlights`;
        }
        switchTab("edit", targetPath);
        showEditPanel("setup");
      });
    }

    els.lrModeCards.querySelectorAll(".lr-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        editState.lrMode = btn.dataset.lrMode;
        localStorage.setItem(LS_LR_MODE, editState.lrMode);
        renderLrReminder();
      });
    });

    els.btnRefreshDrives.addEventListener("click", loadDrives);

    els.btnEditPickFolder.addEventListener("click", async () => {
      try {
        els.btnEditPickFolder.disabled = true;
        const res = await api("/api/pick-folder", {
          method: "POST",
          body: JSON.stringify({ prompt: "Selecione a pasta com as fotos para edição em lote (ex: /highlights)" }),
        });
        if (!res.cancelled && res.path) {
          els.editRootDirInput.value = res.path;
          checkEditUndoStatus(res.path);
        }
      } catch (err) {
        toast(err.message, "error");
      } finally {
        els.btnEditPickFolder.disabled = false;
      }
    });

    let undoTimeout = null;
    els.editRootDirInput.addEventListener("input", () => {
      clearTimeout(undoTimeout);
      undoTimeout = setTimeout(() => checkEditUndoStatus(els.editRootDirInput.value), 450);
    });

    els.btnEditOpenFinder.addEventListener("click", () => openInFinder(els.editRootDirInput.value));
    els.btnEditReviewFinder.addEventListener("click", () => openInFinder(editState.rootDir));
    els.btnNoAnchorFinder.addEventListener("click", () => openInFinder(editState.rootDir));
    els.btnEditCompleteFinder.addEventListener("click", () => openInFinder(editState.rootDir));

    els.btnEditLaunchLr.addEventListener("click", launchLightroom);
    els.btnEditReviewLr.addEventListener("click", launchLightroom);
    els.btnNoAnchorLr.addEventListener("click", launchLightroom);
    els.btnEditCompleteLr.addEventListener("click", launchLightroom);

    els.editScanForm.addEventListener("submit", startEditScan);
    els.btnEditRescan.addEventListener("click", () => {
      if (editState.rootDir) {
        els.editRootDirInput.value = editState.rootDir;
        startEditScan();
      }
    });
    els.btnNoAnchorRescan.addEventListener("click", () => {
      if (editState.rootDir) {
        els.editRootDirInput.value = editState.rootDir;
        startEditScan();
      }
    });

    els.btnEditChangeFolder.addEventListener("click", () => {
      showEditPanel("setup");
      updateTopEditControls();
    });
    els.btnEditNewFolder.addEventListener("click", () => {
      showEditPanel("setup");
      updateTopEditControls();
    });

    // Checkboxes & Strength
    const bindOpt = (el, key, resetSel = false) => {
      el.addEventListener("change", () => {
        editState.options[key] = el.checked;
        scheduleRecalculate(resetSel);
      });
    };
    bindOpt(els.optAdaptExposure, "adapt_exposure");
    bindOpt(els.optAdaptWb, "adapt_wb");
    bindOpt(els.optAdaptTone, "adapt_tone");
    bindOpt(els.optSmoothBursts, "smooth_bursts");
    bindOpt(els.optPrioritizeFaces, "prioritize_faces");
    bindOpt(els.optOverwriteXmp, "overwrite_existing_xmp", true);
    bindOpt(els.optCopyLocalMasks, "copy_local_masks");

    els.editStrengthGroup.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        editState.options.strength = btn.dataset.strength;
        els.editStrengthGroup.querySelectorAll(".seg-btn").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        scheduleRecalculate(false);
      });
    });

    // Target filters
    els.editTargetFilters.querySelectorAll(".filter-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        editState.targetFilter = btn.dataset.efilter;
        els.editTargetFilters.querySelectorAll(".filter-tab").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        renderTargetsGrid();
      });
    });

    els.btnFilterOrphans.addEventListener("click", () => {
      editState.targetFilter = "orphans";
      els.editTargetFilters.querySelectorAll(".filter-tab").forEach((b) =>
        b.classList.toggle("active", b.dataset.efilter === "orphans")
      );
      renderTargetsGrid();
    });

    els.btnEditSelectAll.addEventListener("click", () => {
      const targets = editState.plans.filter((p) => !p.is_anchor);
      let skippedExisting = 0;
      targets.forEach((p) => {
        if (p.has_existing_xmp && !editState.options.overwrite_existing_xmp) {
          skippedExisting += 1;
        } else {
          editState.selectedIds.add(p.photo_id);
        }
      });
      if (skippedExisting > 0) {
        toast(`${skippedExisting} foto(s) que já têm .xmp foram preservadas (ative 'Sobrescrever' se quiser incluí-las).`, "info");
      }
      renderTargetsGrid();
      updateTopEditControls();
    });

    els.btnEditSelectNone.addEventListener("click", () => {
      editState.selectedIds.clear();
      renderTargetsGrid();
      updateTopEditControls();
    });

    els.btnEditApplyMain.addEventListener("click", applyBatchEdit);
    els.btnEditTopApply.addEventListener("click", applyBatchEdit);

    els.btnEditSetupUndo.addEventListener("click", undoBatchEdit);
    els.btnEditTopUndo.addEventListener("click", undoBatchEdit);
    els.btnEditCompleteUndo.addEventListener("click", undoBatchEdit);
  }

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => undefined);
    }
  }

  async function init() {
    renderLrReminder();
    initQuickGuide();
    bindEvents();
    registerServiceWorker();

    // Resume existing edit session if page was reloaded
    try {
      const data = await api("/api/edit/session");
      if (data.root_dir) {
        els.editRootDirInput.value = data.root_dir;
      }
      if (data.progress?.status === "running") {
        switchTab("edit");
        showEditPanel("progress");
        startEditPolling();
      } else if (data.plans && data.plans.length > 0) {
        applySessionData(data, true);
        if (data.apply_completed && data.last_apply_result) {
          renderEditComplete(data.last_apply_result);
        } else {
          showEditPanel("review");
        }
      }
    } catch {
      // Fresh edit session
    }
  }

  init();
})();
