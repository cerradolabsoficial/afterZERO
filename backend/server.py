"""FastAPI web server for afterZERO Canon RAW culling."""

from __future__ import annotations

import platform
import subprocess
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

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
from backend.pipeline import CullingSession

app = FastAPI(title="afterZERO — Triagem Profissional Canon RAW", version="1.0.0")
session = CullingSession()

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


@app.get("/api/health")
def health() -> dict:
    exiftool_path = find_exiftool()
    return {
        "status": "ok",
        "exiftool_available": exiftool_path is not None,
        "exiftool_path": exiftool_path,
        "exiftool_version": _get_exiftool_version(),
        "face_model_ready": FACE_LANDMARKER_MODEL_PATH.exists(),
        "active_root_dir": str(session.root_dir) if session.root_dir else None,
        "platform": platform.system(),
    }


@app.post("/api/pick-folder")
def pick_folder() -> dict:
    """Open native macOS folder picker dialog so the photographer can choose a RAW folder."""
    if platform.system() != "Darwin":
        return {"cancelled": True, "path": None, "unsupported": True}

    script = (
        'try\n'
        '  set chosenFolder to choose folder with prompt '
        '"Selecione a pasta com arquivos RAW da Canon (.CR2 / .CR3)"\n'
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
