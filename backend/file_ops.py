"""Safe file movement for Canon RAW highlights, .xmp sidecars, undo_log.json, and cache cleanup."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional

from backend.config import (
    CACHE_DIR_NAME,
    HIGHLIGHTS_DIR_NAME,
    SUPPORTED_RAW_EXTENSIONS,
    UNDO_LOG_FILENAME,
)
from backend.exif_extractor import find_matching_xmps


class FileOperationError(RuntimeError):
    """Raised when a file move or undo cannot be performed safely."""


def get_undo_log_path(root_dir: Path) -> Path:
    return root_dir / UNDO_LOG_FILENAME


def read_undo_log(root_dir: Path) -> Optional[dict]:
    """Return parsed undo_log.json if present in root_dir, otherwise None."""
    log_path = get_undo_log_path(root_dir)
    if not log_path.exists() or not log_path.is_file():
        return None
    try:
        return json.loads(log_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def cleanup_cache(root_dir: Path) -> bool:
    """Remove the hidden temporary .culling_cache directory inside root_dir."""
    cache_dir = root_dir / CACHE_DIR_NAME
    if cache_dir.exists() and cache_dir.is_dir():
        shutil.rmtree(cache_dir)
        return True
    return False


def move_highlights(root_dir: Path, raw_filenames: list[str]) -> dict:
    """
    Safely move ONLY selected Canon RAW files (.CR2/.CR3) and their matching .xmp sidecars
    into `<root_dir>/highlights/`, record `undo_log.json`, and remove `.culling_cache`.
    All unselected files remain completely untouched in `root_dir`.
    """
    root_dir = root_dir.resolve()
    if not root_dir.exists() or not root_dir.is_dir():
        raise FileOperationError(f"Pasta raiz não encontrada: {root_dir}")

    if not raw_filenames:
        raise FileOperationError("Nenhuma foto selecionada como Highlight para mover.")

    # Build lookup of top-level files in root_dir for case-insensitive sidecar matching
    dir_entries_lower: dict[str, Path] = {}
    for entry in root_dir.iterdir():
        if entry.is_file():
            dir_entries_lower[entry.name.lower()] = entry

    # Validate every requested filename before moving anything
    move_plan: list[tuple[Path, str]] = []  # (source_path, kind: "raw" | "xmp")
    seen_sources: set[Path] = set()

    for name in raw_filenames:
        # Guard against path traversal
        if Path(name).name != name:
            raise FileOperationError(f"Nome de arquivo inválido: {name}")

        raw_path = root_dir / name
        if not raw_path.exists() or not raw_path.is_file():
            raise FileOperationError(f"Arquivo RAW não encontrado na pasta raiz: {name}")
        if raw_path.suffix.lower() not in SUPPORTED_RAW_EXTENSIONS:
            raise FileOperationError(f"Arquivo não é RAW Canon (.CR2/.CR3): {name}")

        if raw_path not in seen_sources:
            move_plan.append((raw_path, "raw"))
            seen_sources.add(raw_path)

        # Include matching .xmp sidecars if present
        for xmp_path in find_matching_xmps(raw_path, dir_entries_lower):
            if xmp_path not in seen_sources:
                move_plan.append((xmp_path, "xmp"))
                seen_sources.add(xmp_path)

    highlights_dir = root_dir / HIGHLIGHTS_DIR_NAME
    highlights_dir.mkdir(parents=True, exist_ok=True)

    # Check for destination collisions before modifying anything
    collisions: list[str] = []
    for src, _ in move_plan:
        dst = highlights_dir / src.name
        if dst.exists():
            collisions.append(src.name)
    if collisions:
        sample = ", ".join(collisions[:5])
        raise FileOperationError(
            f"Conflito: os arquivos já existem na pasta '{HIGHLIGHTS_DIR_NAME}': {sample}"
        )

    # Perform atomic/safe moves and record each move
    moved_records: list[dict] = []
    raw_count = 0
    xmp_count = 0

    try:
        for src, kind in move_plan:
            dst = highlights_dir / src.name
            shutil.move(str(src), str(dst))
            moved_records.append(
                {
                    "source": str(src),
                    "destination": str(dst),
                    "filename": src.name,
                    "kind": kind,
                }
            )
            if kind == "raw":
                raw_count += 1
            else:
                xmp_count += 1
    except Exception as exc:
        # Roll back partial moves on unexpected OS error
        for rec in reversed(moved_records):
            try:
                if Path(rec["destination"]).exists() and not Path(rec["source"]).exists():
                    shutil.move(rec["destination"], rec["source"])
            except Exception:
                pass
        raise FileOperationError(f"Falha ao mover arquivos (alterações revertidas): {exc}") from exc

    # Write undo_log.json
    undo_payload = {
        "version": 1,
        "timestamp": datetime.now().astimezone().isoformat(),
        "root_dir": str(root_dir),
        "highlights_dir": str(highlights_dir),
        "total_raw_moved": raw_count,
        "total_xmp_moved": xmp_count,
        "moved_files": moved_records,
    }
    undo_log_path = get_undo_log_path(root_dir)
    undo_log_path.write_text(
        json.dumps(undo_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # Clean up temporary .culling_cache folder upon completion
    cache_removed = cleanup_cache(root_dir)

    return {
        "ok": True,
        "root_dir": str(root_dir),
        "highlights_dir": str(highlights_dir),
        "total_raw_moved": raw_count,
        "total_xmp_moved": xmp_count,
        "total_files_moved": len(moved_records),
        "undo_log_path": str(undo_log_path),
        "cache_removed": cache_removed,
    }


def undo_last_move(root_dir: Path) -> dict:
    """
    Revert the last highlight move recorded in `<root_dir>/undo_log.json`,
    moving files safely back from `highlights/` to `root_dir`.
    """
    root_dir = root_dir.resolve()
    undo_log_path = get_undo_log_path(root_dir)
    log_data = read_undo_log(root_dir)
    if not log_data:
        raise FileOperationError("Nenhum registro undo_log.json encontrado nesta pasta.")

    moved_files = log_data.get("moved_files", [])
    if not moved_files:
        raise FileOperationError("O arquivo undo_log.json não contém movimentações para desfazer.")

    restored = 0
    skipped: list[str] = []
    conflicts: list[str] = []

    for rec in moved_files:
        src = Path(rec["source"])
        dst = Path(rec["destination"])

        if not dst.exists():
            skipped.append(dst.name)
            continue
        if src.exists():
            conflicts.append(src.name)
            continue

        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dst), str(src))
        restored += 1

    # Remove undo_log.json once restored without conflicts
    if not conflicts and undo_log_path.exists():
        undo_log_path.unlink()

    # Remove highlights directory only if it is completely empty
    highlights_dir = Path(log_data.get("highlights_dir", root_dir / HIGHLIGHTS_DIR_NAME))
    highlights_removed = False
    if highlights_dir.exists() and highlights_dir.is_dir():
        try:
            if not any(highlights_dir.iterdir()):
                highlights_dir.rmdir()
                highlights_removed = True
        except OSError:
            pass

    return {
        "ok": True,
        "restored_count": restored,
        "skipped": skipped,
        "conflicts": conflicts,
        "highlights_removed": highlights_removed,
    }
