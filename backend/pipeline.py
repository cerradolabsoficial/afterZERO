"""Culling pipeline orchestrator and in-memory session state."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from backend.analyzer import PhotoAnalyzer
from backend.config import find_exiftool
from backend.exif_extractor import (
    ExifToolError,
    discover_canon_raws,
    extract_exif_batch,
    extract_previews_to_cache,
    find_matching_xmps,
    make_photo_id,
)
from backend.file_ops import read_undo_log
from backend.grouper import group_and_preselect
from backend.models import JobProgress, PhotoItem, ScanRequest


class CullingSession:
    """Thread-safe controller for scanning, analyzing, selecting, and moving Canon RAWs."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.root_dir: Optional[Path] = None
        self.params: Optional[ScanRequest] = None
        self.photos: list[PhotoItem] = []
        self.photo_by_id: dict[str, PhotoItem] = {}
        self.progress: JobProgress = JobProgress()
        self.move_completed: bool = False
        self.last_move_result: Optional[dict] = None
        self._worker: Optional[threading.Thread] = None
        self._scan_token: int = 0
        self._start_time: Optional[float] = None

    def is_running(self) -> bool:
        with self._lock:
            return self.progress.status == "running"

    def _update_progress(
        self,
        *,
        status: Optional[str] = None,
        phase: Optional[str] = None,
        current: Optional[int] = None,
        total: Optional[int] = None,
        percent: Optional[float] = None,
        message: Optional[str] = None,
        error: Optional[str] = None,
        start_time: Optional[float] = None,
    ) -> None:
        with self._lock:
            if status is not None:
                self.progress.status = status  # type: ignore[assignment]
            if phase is not None:
                self.progress.phase = phase
            if current is not None:
                self.progress.current = current
            if total is not None:
                self.progress.total = total
            if percent is not None:
                self.progress.percent = round(min(100.0, max(0.0, percent)), 1)
            if message is not None:
                self.progress.message = message
            if error is not None:
                self.progress.error = error
            if start_time is not None:
                self.progress.elapsed_seconds = round(time.time() - start_time, 1)

    def start_scan(self, req: ScanRequest) -> JobProgress:
        root = Path(req.root_dir).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            raise FileNotFoundError(f"Pasta não encontrada: {root}")

        if not find_exiftool():
            raise ExifToolError(
                "ExifTool não encontrado no sistema. Instale com `brew install exiftool`."
            )

        with self._lock:
            if self.progress.status == "running":
                raise RuntimeError("Já existe uma análise em andamento. Aguarde concluir.")
            self._scan_token += 1
            token = self._scan_token
            self.root_dir = root
            self.params = req
            self.photos = []
            self.photo_by_id = {}
            self.move_completed = False
            self.last_move_result = None
            self.progress = JobProgress(
                status="running",
                phase="discover",
                current=0,
                total=0,
                percent=0.0,
                message="Localizando arquivos RAW da Canon (.CR2 / .CR3)...",
                error=None,
                elapsed_seconds=0.0,
            )

        self._worker = threading.Thread(
            target=self._run_pipeline,
            args=(root, req, token),
            daemon=True,
        )
        self._worker.start()
        return self.get_progress()

    def run_scan_sync(self, req: ScanRequest) -> list[PhotoItem]:
        """Synchronous pipeline execution (used by automated tests or CLI mode)."""
        root = Path(req.root_dir).expanduser().resolve()
        with self._lock:
            self._scan_token += 1
            token = self._scan_token
            self.root_dir = root
            self.params = req
            self.photos = []
            self.photo_by_id = {}
            self.move_completed = False
            self.last_move_result = None
            self.progress = JobProgress(status="running", phase="discover")

        self._run_pipeline(root, req, token)
        if self.progress.status == "error":
            raise RuntimeError(self.progress.error or "Erro desconhecido no pipeline")
        return list(self.photos)

    def _run_pipeline(self, root: Path, req: ScanRequest, token: int) -> None:
        start_time = time.time()
        with self._lock:
            self._start_time = start_time
        try:
            exiftool_bin = find_exiftool()
            if not exiftool_bin:
                raise ExifToolError("ExifTool não encontrado.")

            # 1. Discover Canon RAWs
            raw_files = discover_canon_raws(root)
            total = len(raw_files)
            if total == 0:
                self._update_progress(
                    status="completed",
                    phase="done",
                    current=0,
                    total=0,
                    percent=100.0,
                    message="Nenhum arquivo .CR2 ou .CR3 encontrado na pasta raiz.",
                    start_time=start_time,
                )
                return

            # Build lookup of directory entries for fast .xmp sidecar discovery
            dir_entries_lower = {
                e.name.lower(): e for e in root.iterdir() if e.is_file()
            }

            # 2. Extract EXIF metadata in batch (2% -> 10%)
            self._update_progress(
                phase="exif",
                current=0,
                total=total,
                percent=2.0,
                message=f"Lendo metadados EXIF de {total} arquivos RAW...",
                start_time=start_time,
            )

            def _on_exif_progress(cur: int, tot: int, msg: str) -> None:
                pct = 2.0 + (8.0 * (cur / max(tot, 1)))
                self._update_progress(
                    phase="exif",
                    current=cur,
                    total=tot,
                    percent=pct,
                    message=msg,
                    start_time=start_time,
                )

            exif_map = extract_exif_batch(raw_files, exiftool_bin, progress_cb=_on_exif_progress)

            # 3. Extract previews via ExifTool -b -PreviewImage into .culling_cache (10% -> 45%)
            def _on_extract_progress(cur: int, tot: int, msg: str) -> None:
                pct = 10.0 + (35.0 * (cur / max(tot, 1)))
                self._update_progress(
                    phase="extract",
                    current=min(cur, total),
                    total=total,
                    percent=pct,
                    message=msg,
                    start_time=start_time,
                )

            preview_map = extract_previews_to_cache(
                root, raw_files, exif_map, progress_cb=_on_extract_progress
            )

            # 4. Technical analysis with MediaPipe FaceLandmarker + Laplacian + pHash (45% -> 92%)
            self._update_progress(
                phase="analyze",
                current=0,
                total=total,
                percent=46.0,
                message="Inicializando análise de rostos, olhos (EAR) e foco...",
                start_time=start_time,
            )

            items: list[PhotoItem] = []
            with PhotoAnalyzer(max_faces=10) as analyzer:
                for idx, raw_path in enumerate(raw_files, start=1):
                    rp = raw_path.resolve()
                    pinfo = preview_map.get(raw_path, {})
                    xmps = find_matching_xmps(raw_path, dir_entries_lower)
                    pid = make_photo_id(raw_path.name)

                    photo = PhotoItem(
                        id=pid,
                        filename=raw_path.name,
                        raw_path=str(rp),
                        extension=raw_path.suffix.upper(),
                        has_xmp=len(xmps) > 0,
                        xmp_filenames=[x.name for x in xmps],
                        exif=exif_map.get(rp),
                        width=pinfo.get("width", 0),
                        height=pinfo.get("height", 0),
                        extraction_error=pinfo.get("error"),
                    )

                    if pinfo.get("ok") and pinfo.get("preview_path"):
                        preview_path: Path = pinfo["preview_path"]
                        thumb_path: Path = pinfo["thumb_path"]
                        photo.preview_relpath = pinfo["preview_relpath"]
                        photo.thumb_relpath = pinfo["thumb_relpath"]
                        photo.preview_url = (
                            f"/api/image/previews/{quote(preview_path.name)}?t={token}"
                        )
                        photo.thumb_url = (
                            f"/api/image/thumbs/{quote(thumb_path.name)}?t={token}"
                        )

                        analysis = analyzer.analyze_image(
                            preview_path,
                            ear_threshold=req.ear_threshold,
                            sharpness_threshold=req.sharpness_threshold,
                        )
                        photo.width = analysis["width"]
                        photo.height = analysis["height"]
                        photo.phash = analysis["phash"]
                        photo.faces_total = analysis["faces_total"]
                        photo.faces_analyzed = analysis["faces_analyzed"]
                        photo.faces = analysis["faces"]
                        photo.min_ear = analysis["min_ear"]
                        photo.eyes_closed = analysis["eyes_closed"]
                        photo.sharpness_score = analysis["sharpness_score"]
                        photo.sharpness_region = analysis["sharpness_region"]
                        photo.is_blurry = analysis["is_blurry"]
                        photo.badges = analysis["badges"]
                        photo.is_rejected = analysis["is_rejected"]
                    else:
                        photo.badges = ["Erro preview"]
                        photo.is_rejected = True

                    items.append(photo)
                    pct = 46.0 + (46.0 * (idx / total))
                    self._update_progress(
                        phase="analyze",
                        current=idx,
                        total=total,
                        percent=pct,
                        message=f"Analisando rostos, olhos e nitidez ({idx}/{total}): {raw_path.name}",
                        start_time=start_time,
                    )

            # 5. Group bursts (EXIF timestamp + pHash) & auto-highlight best photo per group
            self._update_progress(
                phase="group",
                current=total,
                total=total,
                percent=95.0,
                message="Agrupando rajadas e pré-selecionando Highlights (5 estrelas)...",
                start_time=start_time,
            )

            grouped_items = group_and_preselect(
                items,
                burst_seconds=req.burst_seconds,
                phash_threshold=req.phash_threshold,
            )

            with self._lock:
                self.photos = grouped_items
                self.photo_by_id = {p.id: p for p in grouped_items}

            highlights_count = sum(1 for p in grouped_items if p.is_highlight)
            groups_count = max((p.group_id for p in grouped_items), default=0)

            self._update_progress(
                status="completed",
                phase="done",
                current=total,
                total=total,
                percent=100.0,
                message=(
                    f"Concluído! {total} fotos em {groups_count} grupos — "
                    f"{highlights_count} Highlights pré-selecionadas."
                ),
                start_time=start_time,
            )
        except Exception as exc:
            self._update_progress(
                status="error",
                phase="error",
                message=f"Erro na análise: {exc}",
                error=str(exc),
                start_time=start_time,
            )

    def get_progress(self) -> JobProgress:
        with self._lock:
            copy = self.progress.model_copy()
            if copy.status == "running" and self._start_time is not None:
                copy.elapsed_seconds = round(time.time() - self._start_time, 1)
            return copy

    def get_counts(self) -> dict:
        with self._lock:
            total = len(self.photos)
            highlights = sum(1 for p in self.photos if p.is_highlight)
            rejected = sum(1 for p in self.photos if p.is_rejected)
            groups = len({p.group_id for p in self.photos}) if self.photos else 0
            xmp_highlights = sum(len(p.xmp_filenames) for p in self.photos if p.is_highlight)
            return {
                "total": total,
                "highlights": highlights,
                "rejected": rejected,
                "groups": groups,
                "xmp_highlights": xmp_highlights,
            }

    def get_session_payload(self) -> dict:
        with self._lock:
            undo_data = read_undo_log(self.root_dir) if self.root_dir else None
            undo_summary = None
            if undo_data:
                undo_summary = {
                    "timestamp": undo_data.get("timestamp"),
                    "total_raw_moved": undo_data.get("total_raw_moved", 0),
                    "total_xmp_moved": undo_data.get("total_xmp_moved", 0),
                    "highlights_dir": undo_data.get("highlights_dir"),
                }

            return {
                "root_dir": str(self.root_dir) if self.root_dir else None,
                "params": self.params.model_dump() if self.params else None,
                "progress": self.progress.model_dump(),
                "counts": self.get_counts(),
                "photos": [p.model_dump() for p in self.photos],
                "has_undo_log": undo_data is not None,
                "undo_summary": undo_summary,
                "move_completed": self.move_completed,
                "last_move_result": self.last_move_result,
            }

    def toggle_highlight(self, photo_id: str, value: Optional[bool] = None) -> dict:
        with self._lock:
            photo = self.photo_by_id.get(photo_id)
            if not photo:
                raise KeyError(f"Foto não encontrada na sessão: {photo_id}")
            photo.is_highlight = (not photo.is_highlight) if value is None else bool(value)
            return {
                "photo_id": photo.id,
                "is_highlight": photo.is_highlight,
                "counts": self.get_counts(),
            }

    def bulk_highlight(self, photo_ids: list[str], value: bool) -> dict:
        with self._lock:
            updated = 0
            for pid in photo_ids:
                photo = self.photo_by_id.get(pid)
                if photo:
                    photo.is_highlight = value
                    updated += 1
            return {"updated": updated, "counts": self.get_counts()}

    def reset_auto_highlights(self) -> dict:
        with self._lock:
            for photo in self.photos:
                photo.is_highlight = photo.auto_selected
            return {"counts": self.get_counts()}

    def mark_move_completed(self, result: dict) -> None:
        with self._lock:
            self.move_completed = True
            self.last_move_result = result

    def mark_undo_completed(self) -> None:
        with self._lock:
            self.move_completed = False
            self.last_move_result = None
