"""FastAPI web server for afterZERO Canon RAW culling."""

from __future__ import annotations

import platform
import subprocess
from pathlib import Path
from typing import Optional

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.batch_editor import (
    BatchEditError,
    EditApplyRequest,
    EditPreviewRequest,
    EditScanRequest,
    EditSession,
    EditUndoRequest,
    read_edit_undo_log,
    undo_last_batch_edit,
)
from backend.config import (
    CACHE_DIR_NAME,
    FACE_LANDMARKER_MODEL_PATH,
    FRONTEND_DIR,
    find_exiftool,
)
from backend.exif_extractor import ExifToolError
from backend.file_ops import (
    FileOperationError,
    move_highlights,
    read_undo_log,
    undo_last_move,
)
from backend.models import (
    BulkHighlightRequest,
    MoveHighlightsRequest,
    ScanRequest,
    ToggleHighlightRequest,
    UndoMoveRequest,
)
from backend.photometry import RAWPY_AVAILABLE
from backend.pipeline import CullingSession

app = FastAPI(title="afterZERO — Triagem & Edição em Lote", version="2.0.0")
session = CullingSession()
edit_session = EditSession()

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


def _get_exiftool_version() -> Optional[str]:
    bin_path = find_exiftool()
    if not bin_path:
        return None
    try:
        out = subprocess.run([bin_path, "-ver"], capture_output=True, text=True, check=False)
        return out.stdout.strip() if out.returncode == 0 else None
    except OSError:
        return None


@app.get("/", response_class=HTMLResponse)
def serve_index() -> FileResponse:
    index_file = FRONTEND_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=500, detail="Frontend index.html não encontrado.")
    return FileResponse(index_file)


@app.get("/manifest.json")
def serve_manifest() -> FileResponse:
    manifest_file = FRONTEND_DIR / "manifest.json"
    if not manifest_file.exists():
        raise HTTPException(status_code=404, detail="manifest.json não encontrado.")
    return FileResponse(manifest_file, media_type="application/manifest+json")


@app.get("/sw.js")
def serve_sw() -> FileResponse:
    sw_file = FRONTEND_DIR / "sw.js"
    if not sw_file.exists():
        raise HTTPException(status_code=404, detail="sw.js não encontrado.")
    return FileResponse(
        sw_file,
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


def _find_lightroom_app(variant: str) -> Optional[Path]:
    if variant == "cc":
        candidates = [
            Path("/Applications/Adobe Lightroom CC/Adobe Lightroom.app"),
            Path("/Applications/Adobe Lightroom.app"),
            Path("/Applications/Adobe Lightroom CC/Adobe Lightroom CC.app"),
            Path("/Applications/Adobe Lightroom CC.app"),
        ]
    else:
        candidates = [
            Path("/Applications/Adobe Lightroom Classic/Adobe Lightroom Classic.app"),
            Path("/Applications/Adobe Lightroom Classic.app"),
        ]
    return next((p for p in candidates if p.exists()), None)


@app.get("/api/health")
def health() -> dict:
    exiftool_path = find_exiftool()
    return {
        "status": "ok",
        "exiftool_available": exiftool_path is not None,
        "exiftool_path": exiftool_path,
        "exiftool_version": _get_exiftool_version(),
        "rawpy_available": RAWPY_AVAILABLE,
        "face_model_ready": FACE_LANDMARKER_MODEL_PATH.exists(),
        "active_root_dir": str(session.root_dir) if session.root_dir else None,
        "active_edit_root_dir": str(edit_session.root_dir) if edit_session.root_dir else None,
        "lightroom_classic_installed": _find_lightroom_app("classic") is not None,
        "lightroom_cc_installed": _find_lightroom_app("cc") is not None,
        "platform": platform.system(),
    }


class PickFolderRequest(BaseModel):
    prompt: Optional[str] = None


class OpenPathRequest(BaseModel):
    path: str


class OpenLightroomRequest(BaseModel):
    variant: str = "classic"


@app.get("/api/drives")
def list_drives() -> dict:
    """List mounted drives in /Volumes and quick user folder shortcuts."""
    drives: list[dict] = []
    volumes_dir = Path("/Volumes")
    if volumes_dir.exists() and volumes_dir.is_dir():
        for entry in sorted(volumes_dir.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.startswith(".") or entry.name in {"Recovery", "Preboot", "VM", "Update"}:
                continue
            try:
                resolved = entry.resolve()
                is_internal = str(resolved) == "/"
                drives.append(
                    {
                        "name": entry.name,
                        "path": str(entry),
                        "kind": "internal" if is_internal else "external",
                    }
                )
            except OSError:
                continue

    shortcuts: list[dict] = []
    home = Path.home()
    for label, p in [
        ("Imagens", home / "Pictures"),
        ("Mesa", home / "Desktop"),
        ("Documentos", home / "Documents"),
    ]:
        if p.exists() and p.is_dir():
            shortcuts.append({"name": label, "path": str(p), "kind": "shortcut"})

    return {"drives": drives, "shortcuts": shortcuts}


@app.post("/api/open-in-finder")
def open_in_finder(req: OpenPathRequest) -> dict:
    target = Path(req.path).expanduser().resolve()
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"Caminho não encontrado: {target}")
    if platform.system() != "Darwin":
        return {"ok": False, "unsupported": True}
    subprocess.Popen(["open", str(target)])
    return {"ok": True, "path": str(target)}


@app.post("/api/open-lightroom")
def open_lightroom(req: OpenLightroomRequest) -> dict:
    if platform.system() != "Darwin":
        return {"ok": False, "unsupported": True}

    app_label = "Adobe Lightroom" if req.variant == "cc" else "Adobe Lightroom Classic"
    existing = _find_lightroom_app(req.variant)
    if not existing:
        raise HTTPException(
            status_code=404,
            detail=f"{app_label} não foi encontrado em /Applications.",
        )
    subprocess.Popen(["open", str(existing)])
    return {"ok": True, "app": app_label}


@app.post("/api/pick-folder")
def pick_folder(req: Optional[PickFolderRequest] = Body(default=None)) -> dict:
    """Open native macOS folder picker dialog so the photographer can choose a RAW folder."""
    if platform.system() != "Darwin":
        return {"cancelled": True, "path": None, "unsupported": True}

    prompt_text = (
        (req.prompt if req and req.prompt else None)
        or "Selecione a pasta com arquivos RAW (.CR2 / .CR3)"
    ).replace('"', "'")
    script = (
        'try\n'
        f'  set chosenFolder to choose folder with prompt "{prompt_text}"\n'
        '  return POSIX path of chosenFolder\n'
        'on error number -128\n'
        '  return "__CANCELLED__"\n'
        'end try'
    )
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
    output = proc.stdout.strip()
    if proc.returncode != 0 or not output or output == "__CANCELLED__":
        return {"cancelled": True, "path": None}

    cleaned = str(Path(output).resolve())
    return {"cancelled": False, "path": cleaned}


@app.post("/api/scan")
def start_scan(req: ScanRequest) -> dict:
    try:
        progress = session.start_scan(req)
        return {"ok": True, "progress": progress.model_dump()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ExifToolError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/progress")
def get_progress() -> dict:
    return session.get_progress().model_dump()


@app.get("/api/session")
def get_session() -> dict:
    return session.get_session_payload()


@app.get("/api/undo-status")
def get_undo_status(root_dir: str = Query(..., description="Caminho da pasta raiz")) -> dict:
    root = Path(root_dir).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        return {"has_undo_log": False, "undo_summary": None}
    log_data = read_undo_log(root)
    if not log_data:
        return {"has_undo_log": False, "undo_summary": None}
    return {
        "has_undo_log": True,
        "undo_summary": {
            "timestamp": log_data.get("timestamp"),
            "total_raw_moved": log_data.get("total_raw_moved", 0),
            "total_xmp_moved": log_data.get("total_xmp_moved", 0),
            "highlights_dir": log_data.get("highlights_dir"),
        },
    }


@app.get("/api/image/{kind}/{filename}")
def serve_cached_image(kind: str, filename: str) -> FileResponse:
    """Serve extracted PreviewImage or thumbnail from <root_dir>/.culling_cache."""
    if kind not in ("previews", "thumbs"):
        raise HTTPException(status_code=400, detail="Tipo de imagem inválido.")
    if Path(filename).name != filename:
        raise HTTPException(status_code=400, detail="Nome de arquivo inválido.")
    if not session.root_dir:
        raise HTTPException(status_code=404, detail="Nenhuma sessão ativa.")

    target = (session.root_dir / CACHE_DIR_NAME / kind / filename).resolve()
    cache_root = (session.root_dir / CACHE_DIR_NAME / kind).resolve()
    try:
        target.relative_to(cache_root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Acesso negado.") from exc

    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Imagem de preview não encontrada no cache.")

    return FileResponse(
        target,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@app.post("/api/highlight/toggle")
def toggle_highlight(req: ToggleHighlightRequest) -> dict:
    try:
        return session.toggle_highlight(req.photo_id, req.is_highlight)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/highlight/bulk")
def bulk_highlight(req: BulkHighlightRequest) -> dict:
    return session.bulk_highlight(req.photo_ids, req.is_highlight)


@app.post("/api/highlight/reset-auto")
def reset_auto() -> dict:
    return session.reset_auto_highlights()


@app.post("/api/move-highlights")
def api_move_highlights(req: MoveHighlightsRequest) -> dict:
    root = Path(req.root_dir).expanduser().resolve()

    if req.photo_ids is not None:
        id_set = set(req.photo_ids)
        selected_filenames = [p.filename for p in session.photos if p.id in id_set]
    else:
        selected_filenames = [p.filename for p in session.photos if p.is_highlight]

    if not selected_filenames:
        raise HTTPException(
            status_code=400,
            detail="Nenhuma foto marcada como Highlight para mover.",
        )

    try:
        result = move_highlights(root, selected_filenames)
        session.mark_move_completed(result)
        return result
    except FileOperationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/undo-move")
def api_undo_move(req: UndoMoveRequest) -> dict:
    root = Path(req.root_dir).expanduser().resolve()
    try:
        result = undo_last_move(root)
        session.mark_undo_completed()
        return result
    except FileOperationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ==================== Batch Edit Endpoints ====================


@app.post("/api/edit/scan")
def start_edit_scan(req: EditScanRequest) -> dict:
    try:
        progress = edit_session.start_scan(req)
        return {"ok": True, "progress": progress.model_dump()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ExifToolError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/edit/progress")
def get_edit_progress() -> dict:
    return edit_session.get_progress().model_dump()


@app.get("/api/edit/session")
def get_edit_session() -> dict:
    return edit_session.get_session_payload()


@app.post("/api/edit/preview-plan")
def preview_edit_plan(req: EditPreviewRequest) -> dict:
    return edit_session.recalculate_plan(req.options)


@app.post("/api/edit/apply")
def apply_edit_batch(req: EditApplyRequest) -> dict:
    try:
        return edit_session.apply(req)
    except BatchEditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/edit/undo-status")
def get_edit_undo_status(root_dir: str = Query(..., description="Caminho da pasta raiz")) -> dict:
    root = Path(root_dir).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        return {"has_undo_log": False, "undo_summary": None}
    log_data = read_edit_undo_log(root)
    if not log_data:
        return {"has_undo_log": False, "undo_summary": None}
    return {
        "has_undo_log": True,
        "undo_summary": {
            "timestamp": log_data.get("timestamp"),
            "total_created": log_data.get("total_created", 0),
            "total_overwritten": log_data.get("total_overwritten", 0),
        },
    }


@app.post("/api/edit/undo")
def api_edit_undo(req: EditUndoRequest) -> dict:
    root = Path(req.root_dir).expanduser().resolve()
    try:
        result = undo_last_batch_edit(root)
        edit_session.mark_undo_completed()
        return result
    except BatchEditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/edit/image/{kind}/{filename}")
def serve_edit_cached_image(kind: str, filename: str) -> FileResponse:
    """Serve extracted PreviewImage or thumbnail from <edit_session.root_dir>/.culling_cache."""
    if kind not in ("previews", "thumbs"):
        raise HTTPException(status_code=400, detail="Tipo de imagem inválido.")
    if Path(filename).name != filename:
        raise HTTPException(status_code=400, detail="Nome de arquivo inválido.")
    if not edit_session.root_dir:
        raise HTTPException(status_code=404, detail="Nenhuma sessão de edição ativa.")

    target = (edit_session.root_dir / CACHE_DIR_NAME / kind / filename).resolve()
    cache_root = (edit_session.root_dir / CACHE_DIR_NAME / kind).resolve()
    try:
        target.relative_to(cache_root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Acesso negado.") from exc

    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Imagem de preview não encontrada no cache.")

    return FileResponse(
        target,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )
