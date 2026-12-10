/* afterZERO — Frontend State, Gallery, Zoom Loupe, Keyboard Shortcuts & Safe Move/Undo */

(() => {
  "use strict";

  const state = {
    rootDir: "",
    photos: [],
    photoById: new Map(),
    filter: "all", // "all" | "highlights" | "rejected"
    viewMode: "groups", // "groups" | "grid"
    focusedPhotoId: null,
    lightboxPhotoId: null,
    showFaceOverlay: false,
    hasUndoLog: false,
    undoSummary: null,
    moveCompleted: false,
    pollTimer: null,
    zoom: {
      scale: 1,
      tx: 0,
      ty: 0,
      dragging: false,
      dragMoved: false,
      startX: 0,
      startY: 0,
      origTx: 0,
      origTy: 0,
    },
  };

  const $ = (id) => document.getElementById(id);

  // Elements
  const els = {
    brandHome: $("brandHome"),
    activeFolderPill: $("activeFolderPill"),
    activeFolderText: $("activeFolderText"),
    btnChangeFolder: $("btnChangeFolder"),
    countHighlights: $("countHighlights"),
    countTotal: $("countTotal"),
    btnUndoMove: $("btnUndoMove"),
    btnMoveHighlights: $("btnMoveHighlights"),
    btnMoveCount: $("btnMoveCount"),

    reviewToolbar: $("reviewToolbar"),
    tabCountAll: $("tabCountAll"),
    tabCountHighlights: $("tabCountHighlights"),
    tabCountRejected: $("tabCountRejected"),
    viewGroupsBtn: $("viewGroupsBtn"),
    viewGridBtn: $("viewGridBtn"),
    thumbSizeSlider: $("thumbSizeSlider"),
    btnResetAuto: $("btnResetAuto"),

    setupSection: $("setupSection"),
    scanForm: $("scanForm"),
    rootDirInput: $("rootDirInput"),
    btnPickFolder: $("btnPickFolder"),
    btnStartScan: $("btnStartScan"),
    setupUndoBanner: $("setupUndoBanner"),
    setupUndoText: $("setupUndoText"),
    btnSetupUndo: $("btnSetupUndo"),
    paramBurstSeconds: $("paramBurstSeconds"),
    paramPhashThreshold: $("paramPhashThreshold"),
    paramEarThreshold: $("paramEarThreshold"),
    paramSharpnessThreshold: $("paramSharpnessThreshold"),
    exiftoolDot: $("exiftoolDot"),
    systemStatusText: $("systemStatusText"),

    progressSection: $("progressSection"),
    progressTitle: $("progressTitle"),
    progressMessage: $("progressMessage"),
    progressBarFill: $("progressBarFill"),
    progressCount: $("progressCount"),
    progressPercent: $("progressPercent"),
    progressElapsed: $("progressElapsed"),

    completeSection: $("completeSection"),
    completeSummary: $("completeSummary"),
    completeDetails: $("completeDetails"),
    btnCompleteUndo: $("btnCompleteUndo"),
    btnNewFolder: $("btnNewFolder"),

    gallerySection: $("gallerySection"),
    galleryContainer: $("galleryContainer"),
    emptyFilterState: $("emptyFilterState"),
    btnClearFilter: $("btnClearFilter"),

    lightboxModal: $("lightboxModal"),
    lbFilename: $("lbFilename"),
    lbGroupChip: $("lbGroupChip"),
    lbXmpChip: $("lbXmpChip"),
    lbZoomFit: $("lbZoomFit"),
    lbZoom100: $("lbZoom100"),
    lbZoom300: $("lbZoom300"),
    lbToggleOverlay: $("lbToggleOverlay"),
    lbToggleHighlight: $("lbToggleHighlight"),
    lbStarIcon: $("lbStarIcon"),
    lbStarLabel: $("lbStarLabel"),
    lbClose: $("lbClose"),
    lbPrev: $("lbPrev"),
    lbNext: $("lbNext"),
    lbCanvasWrap: $("lbCanvasWrap"),
    lbZoomSurface: $("lbZoomSurface"),
    lbImage: $("lbImage"),
    lbOverlaySvg: $("lbOverlaySvg"),
    lbZoomHint: $("lbZoomHint"),
    lbBadges: $("lbBadges"),
    lbMetrics: $("lbMetrics"),
    lbExif: $("lbExif"),

    moveConfirmModal: $("moveConfirmModal"),
    moveModalBody: $("moveModalBody"),
    closeMoveModal: $("closeMoveModal"),
    cancelMoveModal: $("cancelMoveModal"),
    confirmMoveModal: $("confirmMoveModal"),

    undoConfirmModal: $("undoConfirmModal"),
    undoModalBody: $("undoModalBody"),
    closeUndoModal: $("closeUndoModal"),
    cancelUndoModal: $("cancelUndoModal"),
    confirmUndoModal: $("confirmUndoModal"),

    toastContainer: $("toastContainer"),
  };

  /* ==================== Utilities ==================== */

  function toast(message, type = "info") {
    const node = document.createElement("div");
    node.className = `toast ${type}`;
    node.textContent = message;
    els.toastContainer.appendChild(node);
    setTimeout(() => {
      node.style.opacity = "0";
      setTimeout(() => node.remove(), 220);
    }, 3600);
  }

  async function api(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `Erro HTTP ${resp.status}`);
    }
    return data;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatTimeShort(iso) {
    if (!iso) return "";
    const parts = iso.split("T");
    if (parts.length < 2) return iso;
    return parts[1].slice(0, 8);
  }

  function badgeClass(label) {
    if (label === "Foco OK") return "ok";
    if (label === "Olho fechado") return "closed";
    if (label === "Borrada") return "blur";
    return "neutral";
  }

  function getFilteredPhotos() {
    if (state.filter === "highlights") {
      return state.photos.filter((p) => p.is_highlight);
    }
    if (state.filter === "rejected") {
      return state.photos.filter((p) => p.is_rejected);
    }
    if (state.filter === "eyes_closed") {
      return state.photos.filter((p) => p.eyes_closed || (p.badges || []).includes("Olho fechado"));
    }
    return state.photos;
  }

  /* ==================== View Switching & Counters ==================== */

  function showOnlySection(name) {
    els.setupSection.classList.toggle("hidden", name !== "setup");
    els.progressSection.classList.toggle("hidden", name !== "progress");
    els.completeSection.classList.toggle("hidden", name !== "complete");
    els.gallerySection.classList.toggle("hidden", name !== "gallery");
    els.reviewToolbar.classList.toggle("hidden", name !== "gallery");
  }

  function updateCountersAndButtons() {
    const total = state.photos.length;
    const highlights = state.photos.filter((p) => p.is_highlight).length;
    const rejected = state.photos.filter((p) => p.is_rejected).length;

    els.countHighlights.textContent = String(highlights);
    els.countTotal.textContent = String(total);
    els.btnMoveCount.textContent = String(highlights);

    els.tabCountAll.textContent = String(total);
    els.tabCountHighlights.textContent = String(highlights);
    els.tabCountRejected.textContent = String(rejected);
    const eyesTab = $("tabCountEyesClosed");
    if (eyesTab) {
      eyesTab.textContent = String(
        state.photos.filter((p) => p.eyes_closed || (p.badges || []).includes("Olho fechado")).length
      );
    }

    els.btnMoveHighlights.disabled = highlights === 0 || state.moveCompleted || total === 0;

    if (state.rootDir) {
      els.activeFolderPill.classList.remove("hidden");
      els.activeFolderPill.title = state.rootDir;
      els.activeFolderText.textContent = state.rootDir;
    } else {
      els.activeFolderPill.classList.add("hidden");
    }

    els.btnUndoMove.classList.toggle("hidden", !state.hasUndoLog);
    if (state.hasUndoLog && state.undoSummary) {
      els.btnUndoMove.title = `Desfazer movimentação de ${state.undoSummary.total_raw_moved} RAW(s)`;
    }
  }

  /* ==================== Health & Undo Discovery ==================== */

  async function checkHealth() {
    try {
      const data = await api("/api/health");
      if (data.exiftool_available) {
        els.exiftoolDot.className = "status-dot ok";
        els.systemStatusText.textContent =
          `ExifTool v${data.exiftool_version || "?"} pronto · MediaPipe FaceLandmarker ${data.face_model_ready ? "pronto" : "será baixado automaticamente"}`;
      } else {
        els.exiftoolDot.className = "status-dot err";
        els.systemStatusText.textContent =
          "ExifTool não encontrado! Instale com `brew install exiftool` antes de analisar.";
      }
      if (data.platform !== "Darwin") {
        els.btnPickFolder.classList.add("hidden");
      }
    } catch (err) {
      els.exiftoolDot.className = "status-dot err";
      els.systemStatusText.textContent = `Erro ao conectar ao backend: ${err.message}`;
    }
  }

  async function checkUndoStatusForPath(pathStr) {
    const trimmed = (pathStr || "").trim();
    if (!trimmed) {
      els.setupUndoBanner.classList.add("hidden");
      return;
    }
    try {
      const data = await api(`/api/undo-status?root_dir=${encodeURIComponent(trimmed)}`);
      if (data.has_undo_log) {
        state.hasUndoLog = true;
        state.undoSummary = data.undo_summary;
        const raws = data.undo_summary?.total_raw_moved ?? 0;
        const xmps = data.undo_summary?.total_xmp_moved ?? 0;
        els.setupUndoText.textContent =
          `Última movimentação registrada: ${raws} RAW(s)${xmps ? ` + ${xmps} XMP(s)` : ""} em highlights/.`;
        els.setupUndoBanner.classList.remove("hidden");
        els.btnUndoMove.classList.remove("hidden");
      } else {
        els.setupUndoBanner.classList.add("hidden");
        if (state.rootDir === trimmed) {
          state.hasUndoLog = false;
          state.undoSummary = null;
          updateCountersAndButtons();
        }
      }
    } catch {
      els.setupUndoBanner.classList.add("hidden");
    }
  }

  /* ==================== Scan & Progress Polling ==================== */

  async function startScan(event) {
    if (event) event.preventDefault();
    const rootDir = els.rootDirInput.value.trim();
    if (!rootDir) {
      toast("Informe o caminho da pasta com arquivos RAW da Canon.", "error");
      return;
    }

    const payload = {
      root_dir: rootDir,
      burst_seconds: parseFloat(els.paramBurstSeconds.value) || 3.0,
      phash_threshold: parseInt(els.paramPhashThreshold.value, 10) || 16,
      ear_threshold: parseFloat(els.paramEarThreshold.value) || 0.21,
      sharpness_threshold: parseFloat(els.paramSharpnessThreshold.value) || 65.0,
    };

    try {
      state.rootDir = rootDir;
      state.moveCompleted = false;
      showOnlySection("progress");
      els.progressBarFill.style.width = "4%";
      els.progressMessage.textContent = "Iniciando análise...";
      els.progressCount.textContent = "0 / 0";
      els.progressPercent.textContent = "0%";
      els.progressElapsed.textContent = "0.0s";
      setProgressRing(0);

      await api("/api/scan", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      startProgressPolling();
    } catch (err) {
      showOnlySection("setup");
      toast(err.message, "error");
    }
  }

  function setProgressRing(percent) {
    const ring = $("progressRingFill");
    if (!ring) return;
    const C = 2 * Math.PI * 118;
    const p = Math.max(0, Math.min(100, percent));
    ring.setAttribute("stroke-dasharray", `${((C * p) / 100).toFixed(1)} ${C.toFixed(1)}`);
  }

  function startProgressPolling() {
    stopProgressPolling();
    state.pollTimer = setInterval(async () => {
      try {
        const prog = await api("/api/progress");
        els.progressMessage.textContent = prog.message || "";
        els.progressBarFill.style.width = `${prog.percent || 0}%`;
        els.progressCount.textContent = `${prog.current || 0} / ${prog.total || 0}`;
        els.progressPercent.textContent = `${Math.round(prog.percent || 0)}%`;
        setProgressRing(prog.percent || 0);
        els.progressElapsed.textContent = `${(prog.elapsed_seconds || 0).toFixed(1)}s`;

        if (prog.status === "completed") {
          stopProgressPolling();
          await loadSession();
        } else if (prog.status === "error") {
          stopProgressPolling();
          showOnlySection("setup");
          toast(prog.error || "Erro durante a análise.", "error");
        }
      } catch (err) {
        stopProgressPolling();
        showOnlySection("setup");
        toast(`Erro ao acompanhar progresso: ${err.message}`, "error");
      }
    }, 350);
  }

  function stopProgressPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  async function loadSession() {
    const data = await api("/api/session");
    state.rootDir = data.root_dir || state.rootDir;
    state.photos = data.photos || [];
    state.photoById = new Map(state.photos.map((p) => [p.id, p]));
    state.hasUndoLog = Boolean(data.has_undo_log);
    state.undoSummary = data.undo_summary || null;
    state.moveCompleted = Boolean(data.move_completed);

    if (state.rootDir) {
      els.rootDirInput.value = state.rootDir;
    }

    updateCountersAndButtons();

    if (state.moveCompleted && data.last_move_result) {
      renderCompleteScreen(data.last_move_result);
      return;
    }

    if (state.photos.length === 0) {
      showOnlySection("setup");
      if (data.progress?.status === "completed") {
        toast("Nenhum arquivo .CR2 ou .CR3 foi encontrado na pasta informada.", "error");
      }
      return;
    }

    state.focusedPhotoId = state.photos[0].id;
    showOnlySection("gallery");
    renderGallery();
    toast(data.progress?.message || "Análise concluída!", "success");
  }

  /* ==================== Gallery Rendering ==================== */

  function bestIdOfGroup(groupId) {
    let best = null;
    for (const p of state.photos) {
      if (p.group_id !== groupId || p.is_rejected || p.extraction_error) continue;
      if (!best || (p.sharpness_score || 0) > (best.sharpness_score || 0)) best = p;
    }
    return best ? best.id : null;
  }

  async function keepOnlyBest(groupId) {
    const bestId = bestIdOfGroup(groupId);
    if (!bestId) {
      toast("Nenhuma foto elegível nesta rajada.", "error");
      return;
    }
    const members = state.photos.filter((p) => p.group_id === groupId);
    for (const p of members) {
      const want = p.id === bestId;
      if (p.is_highlight !== want) await setHighlight(p.id, want);
    }
    setFocusedPhoto(bestId, false);
  }

  function createPhotoCard(photo) {
    const card = document.createElement("article");
    card.className = "photo-card";
    card.dataset.photoId = photo.id;
    if (photo.is_highlight) card.classList.add("is-highlight");
    if (photo.is_rejected) card.classList.add("is-rejected");
    if (photo.id === state.focusedPhotoId) card.classList.add("is-focused");

    const starText = photo.is_highlight ? "★★★★★" : "☆";
    const starTitle = photo.is_highlight
      ? "Highlight (5 estrelas) — clique ou pressione Espaço para desmarcar"
      : "Clique ou pressione Espaço para marcar como Highlight (5 estrelas)";

    const badgesHtml = (photo.badges || [])
      .map((b) => `<span class="diag-badge ${badgeClass(b)}">${escapeHtml(b)}</span>`)
      .join("");

    const earPart = photo.min_ear !== null && photo.min_ear !== undefined
      ? `EAR ${photo.min_ear.toFixed(2)}`
      : (photo.faces_total === 0 ? "Centro" : "");
    const sharpPart = photo.sharpness_score ? `F ${Math.round(photo.sharpness_score)}` : "";
    const xmpHtml = photo.has_xmp ? `<span class="xmp-chip" title="${escapeHtml(photo.xmp_filenames.join(", "))}">XMP</span>` : "";

    const mediaHtml = photo.thumb_url
      ? `<img src="${photo.thumb_url}" alt="${escapeHtml(photo.filename)}" loading="lazy" decoding="async" />`
      : `<div class="card-error-placeholder">${escapeHtml(photo.extraction_error || "Sem preview")}</div>`;

    const bestBadge = photo.id === bestIdOfGroup(photo.group_id) && photo.group_size > 1
      ? `<span class="diag-badge ok best-badge">MELHOR</span>`
      : "";

    const groupBadge = state.viewMode === "grid" && photo.group_size > 1
      ? `<span class="mini-pill">G${photo.group_id} · ${photo.group_index + 1}/${photo.group_size}</span>`
      : "";

    card.innerHTML = `
      <div class="card-media">
        ${mediaHtml}
        <div class="card-top-left">${groupBadge}</div>
        <button type="button" class="star-toggle-btn" title="${escapeHtml(starTitle)}" aria-label="${escapeHtml(starTitle)}">
          ${starText}
        </button>
        <div class="card-badges">${bestBadge}${badgesHtml}</div>
      </div>
      <div class="card-footer">
        <span class="card-filename" title="${escapeHtml(photo.filename)}">${escapeHtml(photo.filename)}</span>
        <div class="card-stats">
          ${xmpHtml}
          ${earPart ? `<span title="Eye Aspect Ratio (top 2 rostos)">${earPart}</span>` : ""}
          ${sharpPart ? `<span title="Nitidez (Variância do Laplaciano)">${sharpPart}</span>` : ""}
        </div>
      </div>
    `;

    // Star toggle click
    const starBtn = card.querySelector(".star-toggle-btn");
    starBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      setFocusedPhoto(photo.id, false);
      toggleHighlight(photo.id);
    });

    // Card click opens lightbox zoom
    card.addEventListener("click", () => {
      setFocusedPhoto(photo.id, false);
    });
    card.addEventListener("dblclick", () => {
      setFocusedPhoto(photo.id, false);
      openLightbox(photo.id);
    });

    return card;
  }

  function renderGallery() {
    const filtered = getFilteredPhotos();
    els.galleryContainer.innerHTML = "";

    if (filtered.length === 0) {
      els.emptyFilterState.classList.remove("hidden");
      return;
    }
    els.emptyFilterState.classList.add("hidden");

    // Ensure focused photo is in filtered list
    if (!filtered.some((p) => p.id === state.focusedPhotoId)) {
      state.focusedPhotoId = filtered[0].id;
    }

    updateInspector();
    if (state.viewMode === "grid") {
      const grid = document.createElement("div");
      grid.className = "photo-grid";
      filtered.forEach((p) => grid.appendChild(createPhotoCard(p)));
      els.galleryContainer.appendChild(grid);
    } else {
      // Group by group_id preserving chronological order
      const groupsMap = new Map();
      for (const p of filtered) {
        if (!groupsMap.has(p.group_id)) groupsMap.set(p.group_id, []);
        groupsMap.get(p.group_id).push(p);
      }

      for (const [groupId, items] of groupsMap.entries()) {
        const groupEl = document.createElement("div");
        groupEl.className = "burst-group";
        groupEl.dataset.groupId = String(groupId);

        const fullGroupSize = items[0].group_size || items.length;
        const hlInGroup = state.photos.filter(
          (p) => p.group_id === groupId && p.is_highlight
        ).length;
        const tsText = formatTimeShort(items[0].exif?.timestamp_iso);

        const header = document.createElement("div");
        header.className = "group-header";
        header.innerHTML = `
          <div class="group-title-left">
            <span class="group-label">Grupo #${groupId}</span>
            <span class="group-meta">${fullGroupSize === 1 ? "Foto única" : `Rajada de ${fullGroupSize} fotos`}${tsText ? ` · ${tsText}` : ""}</span>
          </div>
          <div class="group-header-actions">
            ${fullGroupSize > 1 ? `<button type="button" class="btn btn-sm btn-keep-best">Manter só a melhor</button>` : ""}
            <span class="group-highlight-status ${hlInGroup === 0 ? "none" : ""}">
              ${hlInGroup > 0 ? `${hlInGroup} Highlight${hlInGroup > 1 ? "s" : ""}` : "Nenhuma Highlight no grupo"}
            </span>
          </div>
        `;
        const keepBtn = header.querySelector(".btn-keep-best");
        if (keepBtn) keepBtn.addEventListener("click", () => keepOnlyBest(groupId));

        const grid = document.createElement("div");
        grid.className = "photo-grid";
        items.forEach((p) => grid.appendChild(createPhotoCard(p)));

        groupEl.appendChild(header);
        groupEl.appendChild(grid);
        els.galleryContainer.appendChild(groupEl);
      }
    }
  }

  function updateInspector() {
    const panel = $("inspector");
    if (!panel) return;
    const photo = state.photoById.get(state.focusedPhotoId);
    if (!photo) return;
    const filtered = getFilteredPhotos();
    const idx = filtered.findIndex((p) => p.id === photo.id);
    $("inspectorPos").textContent = `${idx + 1} de ${filtered.length}` +
      (photo.group_size > 1 ? ` · Rajada ${photo.group_id}` : "");
    const img = $("inspectorImg");
    const src = photo.preview_url || photo.thumb_url || "";
    if (img.getAttribute("src") !== src) img.src = src;
    $("inspectorFilename").textContent = photo.filename;

    const e = photo.exif || {};
    const parts = [
      e.iso ? `ISO ${e.iso}` : null,
      e.focal_length ? `${Math.round(e.focal_length)} mm` : null,
      e.f_number ? `ƒ/${e.f_number}` : null,
      e.exposure_time ? `${e.exposure_time} s` : null,
      formatTimeShort(e.timestamp_iso) || null,
    ].filter(Boolean);
    $("inspectorExif").innerHTML = parts.length
      ? parts.map((t) => `<span>${escapeHtml(t)}</span>`).join("")
      : "<span>Sem EXIF</span>";

    const sharp = Math.round(photo.sharpness_score || 0);
    $("inspectorSharpVal").textContent = photo.sharpness_score ? String(sharp) : "—";
    $("inspectorSharpBar").style.width = `${Math.max(0, Math.min(100, (sharp / 300) * 100))}%`;
    const eyesRow = $("inspectorRowEyes");
    let eyes;
    if (photo.faces_total === 0) eyes = "Sem rostos";
    else if (photo.eyes_closed) eyes = "Olho fechado";
    else eyes = `${photo.faces_total} ${photo.faces_total > 1 ? "rostos" : "rosto"} · abertos`;
    $("inspectorEyesVal").textContent = eyes;
    eyesRow.classList.toggle("warn", !!photo.eyes_closed);
    $("inspectorExposureVal").textContent = e.exposure_time && e.iso ? `ISO ${e.iso} · ${e.exposure_time} s` : "—";
    let burst = "Foto única";
    if (photo.group_size > 1) {
      burst = photo.id === bestIdOfGroup(photo.group_id)
        ? `Melhor de ${photo.group_size}`
        : `${photo.group_index + 1}ª de ${photo.group_size}`;
    }
    $("inspectorBurstVal").textContent = burst;
    $("inspectorHlLabel").textContent = photo.is_highlight ? "Remover destaque" : "Destacar";
  }

  function jumpBurst(delta) {
    const list = getFilteredPhotos();
    const cur = state.photoById.get(state.focusedPhotoId);
    if (!cur || list.length === 0) return;
    const ids = [];
    for (const p of list) if (!ids.includes(p.group_id)) ids.push(p.group_id);
    const gi = ids.indexOf(cur.group_id);
    const next = ids[(gi + delta + ids.length) % ids.length];
    const target = list.find((p) => p.group_id === next);
    if (target) setFocusedPhoto(target.id, true);
  }

  function setFocusedPhoto(photoId, scrollIntoView = true) {
    state.focusedPhotoId = photoId;
    updateInspector();
    document.querySelectorAll(".photo-card.is-focused").forEach((el) => {
      el.classList.remove("is-focused");
    });
    const card = document.querySelector(`.photo-card[data-photo-id="${photoId}"]`);
    if (card) {
      card.classList.add("is-focused");
      if (scrollIntoView) {
        card.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "nearest" });
      }
    }
  }

  function updateCardVisualState(photo) {
    const card = document.querySelector(`.photo-card[data-photo-id="${photo.id}"]`);
    if (card) {
      card.classList.toggle("is-highlight", photo.is_highlight);
      const starBtn = card.querySelector(".star-toggle-btn");
      if (starBtn) {
        starBtn.textContent = photo.is_highlight ? "★★★★★" : "☆";
      }
      // Update parent group header count if in group view
      const groupEl = card.closest(".burst-group");
      if (groupEl) {
        const hlInGroup = state.photos.filter(
          (p) => p.group_id === photo.group_id && p.is_highlight
        ).length;
        const statusEl = groupEl.querySelector(".group-highlight-status");
        if (statusEl) {
          statusEl.classList.toggle("none", hlInGroup === 0);
          statusEl.textContent = hlInGroup > 0
            ? `${hlInGroup} Highlight${hlInGroup > 1 ? "s" : ""}`
            : "Nenhuma Highlight no grupo";
        }
      }
    }
  }

  async function toggleHighlight(photoId) {
    const photo = state.photoById.get(photoId);
    if (!photo) return;
    return setHighlight(photoId, !photo.is_highlight);
  }

  async function setHighlight(photoId, nextVal) {
    const photo = state.photoById.get(photoId);
    if (!photo) return;
    photo.is_highlight = nextVal;
    updateCountersAndButtons();
    updateCardVisualState(photo);
    updateInspector();
    if (state.lightboxPhotoId === photoId) {
      updateLightboxHighlightButton(photo);
    }

    try {
      await api("/api/highlight/toggle", {
        method: "POST",
        body: JSON.stringify({ photo_id: photoId, is_highlight: nextVal }),
      });

      // If filtering specifically by Highlights and user unmarked it, refresh gallery list gently
      if (state.filter === "highlights" && !nextVal && !state.lightboxPhotoId) {
        renderGallery();
      }
    } catch (err) {
      // Revert optimistic update on failure
      photo.is_highlight = !nextVal;
      updateCountersAndButtons();
      updateCardVisualState(photo);
      if (state.lightboxPhotoId === photoId) {
        updateLightboxHighlightButton(photo);
      }
      toast(`Erro ao atualizar Highlight: ${err.message}`, "error");
    }
  }

  /* ==================== Lightbox / Loupe Zoom ==================== */

  function resetZoom() {
    state.zoom.scale = 1;
    state.zoom.tx = 0;
    state.zoom.ty = 0;
    applyZoomTransform(false);
  }

  function applyZoomTransform(instant = false) {
    const { scale, tx, ty } = state.zoom;
    els.lbZoomSurface.classList.toggle("no-transition", instant);
    els.lbZoomSurface.style.transform = `translate(${tx}px, ${ty}px) scale(${scale})`;
    els.lbCanvasWrap.classList.toggle("zoomed", scale > 1.01);
    els.lbZoomHint.textContent = scale > 1.01
      ? `Zoom ${Math.round(scale * 100)}% · Arraste para mover · Clique para ajustar`
      : "Clique em qualquer ponto (ex: olhos) para ampliar · Scroll ajusta o zoom";
  }

  function setZoomLevel(newScale, anchorClientX = null, anchorClientY = null) {
    const clamped = Math.max(1, Math.min(5, newScale));
    if (clamped <= 1.01) {
      resetZoom();
      return;
    }

    if (anchorClientX !== null && anchorClientY !== null) {
      const rect = els.lbCanvasWrap.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const dx = anchorClientX - cx;
      const dy = anchorClientY - cy;
      const ratio = clamped / state.zoom.scale;
      state.zoom.tx = dx - (dx - state.zoom.tx) * ratio;
      state.zoom.ty = dy - (dy - state.zoom.ty) * ratio;
    }
    state.zoom.scale = clamped;
    applyZoomTransform(false);
  }

  function renderFaceOverlaySvg(photo) {
    const svg = els.lbOverlaySvg;
    svg.innerHTML = "";
    if (!state.showFaceOverlay || !photo.faces || photo.faces.length === 0) {
      svg.classList.add("hidden");
      return;
    }
    svg.classList.remove("hidden");

    const parts = [];
    for (const face of photo.faces) {
      const [x1, y1, x2, y2] = face.bbox;
      const rx = x1 * 1000;
      const ry = y1 * 1000;
      const rw = (x2 - x1) * 1000;
      const rh = (y2 - y1) * 1000;

      const color = !face.is_top2
        ? "rgba(180, 188, 204, 0.55)"
        : face.eyes_closed
          ? "#ef4444"
          : "#22c55e";
      const dash = face.is_top2 ? "" : 'stroke-dasharray="8 6"';
      const label = face.is_top2
        ? `EAR ${face.ear.toFixed(2)}${face.eyes_closed ? " (Fechado)" : ""}`
        : "Fundo (ignorado)";

      parts.push(
        `<rect x="${rx}" y="${ry}" width="${rw}" height="${rh}" fill="none" stroke="${color}" stroke-width="3" ${dash} />`
      );
      parts.push(
        `<rect x="${rx}" y="${Math.max(0, ry - 26)}" width="${Math.max(120, label.length * 9)}" height="24" rx="4" fill="rgba(10,12,16,0.82)" />`
      );
      parts.push(
        `<text x="${rx + 6}" y="${Math.max(17, ry - 9)}" fill="${color}" font-size="15" font-family="SF Mono, monospace" font-weight="700">${escapeHtml(label)}</text>`
      );

      if (face.eye_points && face.eye_points.length) {
        for (const [px, py] of face.eye_points) {
          parts.push(
            `<circle cx="${px * 1000}" cy="${py * 1000}" r="3.5" fill="${color}" />`
          );
        }
      }
    }
    svg.innerHTML = parts.join("");
  }

  function updateLightboxHighlightButton(photo) {
    els.lbToggleHighlight.classList.toggle("active", photo.is_highlight);
    els.lbStarIcon.textContent = photo.is_highlight ? "★★★★★" : "☆";
    els.lbStarLabel.textContent = photo.is_highlight ? "Highlight (5★)" : "Marcar Highlight";
  }

  function openLightbox(photoId) {
    const photo = state.photoById.get(photoId);
    if (!photo) return;

    state.lightboxPhotoId = photoId;
    setFocusedPhoto(photoId, false);
    resetZoom();

    els.lbFilename.textContent = photo.filename;
    els.lbGroupChip.textContent = photo.group_size > 1
      ? `Grupo #${photo.group_id} · Foto ${photo.group_index + 1}/${photo.group_size}`
      : `Grupo #${photo.group_id} · Foto única`;

    els.lbXmpChip.classList.toggle("hidden", !photo.has_xmp);
    els.lbImage.src = photo.preview_url || photo.thumb_url || "";
    updateLightboxHighlightButton(photo);
    renderFaceOverlaySvg(photo);

    // Diagnostic badges
    els.lbBadges.innerHTML = (photo.badges || [])
      .map((b) => `<span class="diag-badge ${badgeClass(b)}">${escapeHtml(b)}</span>`)
      .join("");

    // Technical metrics
    const regionLabel = photo.sharpness_region === "face_eyes"
      ? "Rosto/Olhos"
      : photo.sharpness_region === "center"
        ? "Centro"
        : "—";
    const earLabel = photo.min_ear !== null && photo.min_ear !== undefined
      ? photo.min_ear.toFixed(3)
      : "Sem rosto";

    els.lbMetrics.innerHTML = `
      <span class="metric-chip">Rostos: <strong>${photo.faces_analyzed}/${photo.faces_total}</strong> analisados</span>
      <span class="metric-chip">EAR mín.: <strong>${earLabel}</strong></span>
      <span class="metric-chip">Nitidez (${regionLabel}): <strong>${photo.sharpness_score.toFixed(1)}</strong></span>
    `;

    // EXIF summary
    const ex = photo.exif || {};
    const exifParts = [];
    if (ex.camera_model) exifParts.push(ex.camera_model);
    if (ex.focal_length) exifParts.push(`${ex.focal_length}mm`);
    if (ex.f_number) exifParts.push(`f/${ex.f_number}`);
    if (ex.exposure_time) exifParts.push(ex.exposure_time);
    if (ex.iso) exifParts.push(`ISO ${ex.iso}`);
    if (ex.timestamp_iso) exifParts.push(formatTimeShort(ex.timestamp_iso));
    els.lbExif.textContent = exifParts.join(" · ");

    els.lightboxModal.classList.remove("hidden");
  }

  function closeLightbox() {
    state.lightboxPhotoId = null;
    els.lightboxModal.classList.add("hidden");
    resetZoom();
    if (state.filter === "highlights") {
      renderGallery();
    }
  }

  function navigateRelative(delta) {
    const list = getFilteredPhotos();
    if (list.length === 0) return;

    const currentId = state.lightboxPhotoId || state.focusedPhotoId;
    let idx = list.findIndex((p) => p.id === currentId);
    if (idx === -1) idx = 0;
    else idx = (idx + delta + list.length) % list.length;

    const target = list[idx];
    if (state.lightboxPhotoId) {
      openLightbox(target.id);
    } else {
      setFocusedPhoto(target.id, true);
    }
  }

  /* ==================== Move Highlights & Undo ==================== */

  function openMoveModal() {
    const selected = state.photos.filter((p) => p.is_highlight);
    if (selected.length === 0) {
      toast("Selecione ao menos uma foto como Highlight.", "error");
      return;
    }

    const total = state.photos.length;
    const untouched = total - selected.length;
    const xmpCount = selected.reduce((acc, p) => acc + (p.xmp_filenames?.length || 0), 0);

    els.moveModalBody.innerHTML = `
      <p>Você está prestes a organizar os arquivos RAW selecionados da pasta raiz:</p>
      <div class="summary-box">
        <div><strong>Pasta destino:</strong> <code>${escapeHtml(state.rootDir)}/highlights</code></div>
        <div><strong>Arquivos RAW a mover:</strong> ${selected.length} arquivo(s) (.CR2 / .CR3)</div>
        <div><strong>Sidecars .XMP associados:</strong> ${xmpCount} arquivo(s)</div>
        <div><strong>Permanecem intactos na pasta raiz:</strong> ${untouched} foto(s) não selecionada(s)</div>
      </div>
      <p style="font-size:12.5px; color: var(--text-muted);">
        Um registro <code>undo_log.json</code> será criado para permitir desfazer esta movimentação com segurança, e a pasta temporária <code>.culling_cache</code> será apagada ao finalizar.
      </p>
    `;
    els.moveConfirmModal.classList.remove("hidden");
  }

  async function executeMoveHighlights() {
    const selectedIds = state.photos.filter((p) => p.is_highlight).map((p) => p.id);
    els.confirmMoveModal.disabled = true;
    els.confirmMoveModal.textContent = "Movendo...";

    try {
      const result = await api("/api/move-highlights", {
        method: "POST",
        body: JSON.stringify({
          root_dir: state.rootDir,
          photo_ids: selectedIds,
        }),
      });

      els.moveConfirmModal.classList.add("hidden");
      state.moveCompleted = true;
      state.hasUndoLog = true;
      state.undoSummary = {
        total_raw_moved: result.total_raw_moved,
        total_xmp_moved: result.total_xmp_moved,
        highlights_dir: result.highlights_dir,
      };
      updateCountersAndButtons();
      renderCompleteScreen(result);
      toast(`${result.total_raw_moved} RAW(s) movidos para highlights/!`, "success");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      els.confirmMoveModal.disabled = false;
      els.confirmMoveModal.textContent = "Confirmar e Mover";
    }
  }

  function renderCompleteScreen(result) {
    showOnlySection("complete");
    els.completeSummary.textContent =
      `${result.total_raw_moved} arquivo(s) RAW` +
      (result.total_xmp_moved ? ` e ${result.total_xmp_moved} arquivo(s) .xmp` : "") +
      ` foram movidos para a subpasta highlights. Todas as demais fotos permaneceram intactas na pasta raiz.`;

    els.completeDetails.innerHTML = `
      <div><strong>Pasta Highlights:</strong> <code>${escapeHtml(result.highlights_dir)}</code></div>
      <div><strong>Log de segurança:</strong> <code>${escapeHtml(result.undo_log_path)}</code></div>
      <div><strong>Cache temporário (.culling_cache):</strong> ${result.cache_removed ? "Removido automaticamente ✓" : "Já estava limpo ✓"}</div>
    `;
  }

  function openUndoModal() {
    const targetRoot = state.rootDir || els.rootDirInput.value.trim();
    if (!targetRoot) return;

    const raws = state.undoSummary?.total_raw_moved ?? "?";
    const xmps = state.undoSummary?.total_xmp_moved ?? 0;

    els.undoModalBody.innerHTML = `
      <p>Deseja desfazer a última movimentação registrada em <code>undo_log.json</code>?</p>
      <div class="summary-box">
        <div><strong>Pasta raiz:</strong> <code>${escapeHtml(targetRoot)}</code></div>
        <div><strong>Arquivos a restaurar:</strong> ${raws} RAW(s)${xmps ? ` + ${xmps} XMP(s)` : ""} de <code>highlights/</code> de volta para a pasta raiz.</div>
      </div>
    `;
    els.undoConfirmModal.classList.remove("hidden");
  }

  async function executeUndoMove() {
    const targetRoot = state.rootDir || els.rootDirInput.value.trim();
    els.confirmUndoModal.disabled = true;
    els.confirmUndoModal.textContent = "Restaurando...";

    try {
      const res = await api("/api/undo-move", {
        method: "POST",
        body: JSON.stringify({ root_dir: targetRoot }),
      });

      els.undoConfirmModal.classList.add("hidden");
      state.hasUndoLog = false;
      state.undoSummary = null;
      state.moveCompleted = false;
      state.photos = [];
      state.photoById.clear();
      els.setupUndoBanner.classList.add("hidden");
      updateCountersAndButtons();
      showOnlySection("setup");
      els.rootDirInput.value = targetRoot;

      toast(`Desfeito! ${res.restored_count} arquivo(s) restaurados para a pasta raiz.`, "success");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      els.confirmUndoModal.disabled = false;
      els.confirmUndoModal.textContent = "Restaurar arquivos";
    }
  }

  /* ==================== Event Bindings ==================== */

  function bindEvents() {
    // Folder picker & scan form
    els.scanForm.addEventListener("submit", startScan);

    els.btnPickFolder.addEventListener("click", async () => {
      try {
        els.btnPickFolder.disabled = true;
        const res = await api("/api/pick-folder", { method: "POST" });
        if (!res.cancelled && res.path) {
          els.rootDirInput.value = res.path;
          checkUndoStatusForPath(res.path);
        }
      } catch (err) {
        toast(`Não foi possível abrir o seletor: ${err.message}`, "error");
      } finally {
        els.btnPickFolder.disabled = false;
      }
    });

    let undoCheckTimeout = null;
    els.rootDirInput.addEventListener("input", () => {
      clearTimeout(undoCheckTimeout);
      undoCheckTimeout = setTimeout(() => checkUndoStatusForPath(els.rootDirInput.value), 450);
    });

    els.btnChangeFolder.addEventListener("click", () => {
      showOnlySection("setup");
      if (state.rootDir) {
        els.rootDirInput.value = state.rootDir;
        checkUndoStatusForPath(state.rootDir);
      }
    });

    els.brandHome.addEventListener("click", () => {
      if (state.photos.length > 0 && !state.moveCompleted) {
        showOnlySection("gallery");
      } else {
        showOnlySection("setup");
      }
    });

    els.btnNewFolder.addEventListener("click", () => {
      state.photos = [];
      state.photoById.clear();
      state.moveCompleted = false;
      updateCountersAndButtons();
      showOnlySection("setup");
      checkUndoStatusForPath(els.rootDirInput.value);
    });

    // Inspector
    $("btnInspectorHighlight")?.addEventListener("click", () => {
      if (state.focusedPhotoId) toggleHighlight(state.focusedPhotoId);
    });
    $("btnInspectorReject")?.addEventListener("click", () => {
      const p = state.photoById.get(state.focusedPhotoId);
      if (p && p.is_highlight) setHighlight(p.id, false);
    });
    $("btnInspectorZoom")?.addEventListener("click", () => {
      if (state.focusedPhotoId) openLightbox(state.focusedPhotoId);
    });
    $("btnInspectorCompare")?.classList.add("hidden");
    $("inspectorPreviewWrap")?.addEventListener("dblclick", () => {
      if (state.focusedPhotoId) openLightbox(state.focusedPhotoId);
    });
    $("btnInspectorNextBurst")?.addEventListener("click", () => jumpBurst(1));
    $("btnInspectorPrevBurst")?.addEventListener("click", () => jumpBurst(-1));

    // Filters
    document.querySelectorAll(".filter-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.filter = btn.dataset.filter;
        document.querySelectorAll(".filter-tab").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("active", active);
          b.setAttribute("aria-selected", String(active));
        });
        renderGallery();
      });
    });

    els.btnClearFilter.addEventListener("click", () => {
      state.filter = "all";
      document.querySelectorAll(".filter-tab").forEach((b) => {
        const active = b.dataset.filter === "all";
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      renderGallery();
    });

    // View mode toggle
    [els.viewGroupsBtn, els.viewGridBtn].forEach((btn) => {
      btn.addEventListener("click", () => {
        state.viewMode = btn.dataset.view;
        els.viewGroupsBtn.classList.toggle("active", state.viewMode === "groups");
        els.viewGridBtn.classList.toggle("active", state.viewMode === "grid");
        renderGallery();
      });
    });

    // Thumbnail size slider
    els.thumbSizeSlider.addEventListener("input", () => {
      document.documentElement.style.setProperty("--thumb-size", `${els.thumbSizeSlider.value}px`);
    });

    // Reset auto highlights
    els.btnResetAuto.addEventListener("click", async () => {
      try {
        await api("/api/highlight/reset-auto", { method: "POST" });
        state.photos.forEach((p) => {
          p.is_highlight = p.auto_selected;
        });
        updateCountersAndButtons();
        renderGallery();
        toast("Pré-seleção automática restaurada.", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Move & Undo buttons
    els.btnMoveHighlights.addEventListener("click", openMoveModal);
    els.closeMoveModal.addEventListener("click", () => els.moveConfirmModal.classList.add("hidden"));
    els.cancelMoveModal.addEventListener("click", () => els.moveConfirmModal.classList.add("hidden"));
    els.confirmMoveModal.addEventListener("click", executeMoveHighlights);

    els.btnUndoMove.addEventListener("click", openUndoModal);
    els.btnSetupUndo.addEventListener("click", openUndoModal);
    els.btnCompleteUndo.addEventListener("click", openUndoModal);
    els.closeUndoModal.addEventListener("click", () => els.undoConfirmModal.classList.add("hidden"));
    els.cancelUndoModal.addEventListener("click", () => els.undoConfirmModal.classList.add("hidden"));
    els.confirmUndoModal.addEventListener("click", executeUndoMove);

    // Lightbox controls
    els.lbClose.addEventListener("click", closeLightbox);
    els.lbPrev.addEventListener("click", (e) => { e.stopPropagation(); navigateRelative(-1); });
    els.lbNext.addEventListener("click", (e) => { e.stopPropagation(); navigateRelative(1); });
    els.lbToggleHighlight.addEventListener("click", () => {
      if (state.lightboxPhotoId) toggleHighlight(state.lightboxPhotoId);
    });

    els.lbToggleOverlay.addEventListener("click", () => {
      state.showFaceOverlay = !state.showFaceOverlay;
      els.lbToggleOverlay.classList.toggle("active-toggle", state.showFaceOverlay);
      if (state.lightboxPhotoId) {
        const photo = state.photoById.get(state.lightboxPhotoId);
        if (photo) renderFaceOverlaySvg(photo);
      }
    });

    els.lbZoomFit.addEventListener("click", () => resetZoom());
    els.lbZoom100.addEventListener("click", () => setZoomLevel(2.2));
    els.lbZoom300.addEventListener("click", () => setZoomLevel(3.2));

    // Lightbox mouse click-to-zoom, wheel zoom, and pan drag
    els.lbCanvasWrap.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      state.zoom.dragging = true;
      state.zoom.dragMoved = false;
      state.zoom.startX = e.clientX;
      state.zoom.startY = e.clientY;
      state.zoom.origTx = state.zoom.tx;
      state.zoom.origTy = state.zoom.ty;
      if (state.zoom.scale > 1.01) {
        els.lbCanvasWrap.classList.add("dragging");
      }
    });

    window.addEventListener("mousemove", (e) => {
      if (!state.zoom.dragging) return;
      const dx = e.clientX - state.zoom.startX;
      const dy = e.clientY - state.zoom.startY;
      if (Math.hypot(dx, dy) > 4) {
        state.zoom.dragMoved = true;
      }
      if (state.zoom.scale > 1.01) {
        state.zoom.tx = state.zoom.origTx + dx;
        state.zoom.ty = state.zoom.origTy + dy;
        applyZoomTransform(true);
      }
    });

    window.addEventListener("mouseup", (e) => {
      if (!state.zoom.dragging) return;
      const wasMoved = state.zoom.dragMoved;
      state.zoom.dragging = false;
      els.lbCanvasWrap.classList.remove("dragging");

      if (!wasMoved && els.lbCanvasWrap.contains(e.target)) {
        if (state.zoom.scale <= 1.05) {
          setZoomLevel(2.4, e.clientX, e.clientY);
        } else {
          resetZoom();
        }
      }
    });

    els.lbCanvasWrap.addEventListener(
      "wheel",
      (e) => {
        if (!state.lightboxPhotoId) return;
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.2 : 0.84;
        setZoomLevel(state.zoom.scale * factor, e.clientX, e.clientY);
      },
      { passive: false }
    );

    // Keyboard shortcuts (Arrows to navigate, Space to toggle Highlight, Enter to zoom, Esc to close)
    window.addEventListener("keydown", (e) => {
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
        return;
      }

      // Close confirmation modals with Esc
      if (e.key === "Escape") {
        if (!els.moveConfirmModal.classList.contains("hidden")) {
          els.moveConfirmModal.classList.add("hidden");
          return;
        }
        if (!els.undoConfirmModal.classList.contains("hidden")) {
          els.undoConfirmModal.classList.add("hidden");
          return;
        }
        if (state.lightboxPhotoId) {
          closeLightbox();
          return;
        }
      }

      // Only handle gallery/lightbox shortcuts when culling workspace & gallery or lightbox is active
      const cullingWrap = document.getElementById("cullingWorkspace");
      if (cullingWrap && cullingWrap.classList.contains("hidden")) return;
      const inGallery = !els.gallerySection.classList.contains("hidden");
      if (!inGallery && !state.lightboxPhotoId) return;

      if (e.key === "ArrowRight") {
        e.preventDefault();
        navigateRelative(1);
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        navigateRelative(-1);
      } else if (e.key === " ") {
        e.preventDefault();
        const targetId = state.lightboxPhotoId || state.focusedPhotoId;
        if (targetId) toggleHighlight(targetId);
      } else if (e.key === "Enter") {
        e.preventDefault();
        if (state.lightboxPhotoId) {
          closeLightbox();
        } else if (state.focusedPhotoId) {
          openLightbox(state.focusedPhotoId);
        }
      } else if ((e.key === "x" || e.key === "X") && !state.lightboxPhotoId) {
        const p = state.photoById.get(state.focusedPhotoId);
        if (p && p.is_highlight) setHighlight(p.id, false);
      } else if ((e.key === "o" || e.key === "O") && state.lightboxPhotoId) {
        els.lbToggleOverlay.click();
      } else if (e.key === "0" && state.lightboxPhotoId) {
        resetZoom();
      } else if (!state.lightboxPhotoId && ["1", "2", "3", "4"].includes(e.key)) {
        const map = { "1": "all", "2": "highlights", "3": "rejected", "4": "eyes_closed" };
        const btn = document.querySelector(`.filter-tab[data-filter="${map[e.key]}"]`);
        if (btn) btn.click();
      }
    });
  }

  /* ==================== Init ==================== */

  async function init() {
    bindEvents();
    await checkHealth();

    // Check if URL has ?folder=...
    const params = new URLSearchParams(window.location.search);
    const initialFolder = params.get("folder");
    if (initialFolder) {
      els.rootDirInput.value = initialFolder;
      checkUndoStatusForPath(initialFolder);
    }

    // Resume existing backend session if any (e.g. browser refresh)
    try {
      const data = await api("/api/session");
      if (data.progress?.status === "running") {
        state.rootDir = data.root_dir || "";
        showOnlySection("progress");
        startProgressPolling();
      } else if (data.photos && data.photos.length > 0) {
        await loadSession();
      }
    } catch {
      // Fresh session
    }
  }

  init();
})();
