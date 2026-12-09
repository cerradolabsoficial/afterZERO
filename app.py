#!/usr/bin/env python3
"""afterZERO launcher — starts local FastAPI server and opens the web UI automatically."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlencode

import uvicorn

from backend.config import find_exiftool


def _find_free_port(host: str, preferred_port: int) -> int:
    for port in range(preferred_port, preferred_port + 25):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    return preferred_port


def _open_standalone_app_window(url: str) -> bool:
    """Try opening URL in a standalone app window (Chrome/Brave/Edge --app) on macOS."""
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    for bin_path in candidates:
        if os.path.isfile(bin_path) and os.access(bin_path, os.X_OK):
            try:
                subprocess.Popen(
                    [bin_path, f"--app={url}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True
            except OSError:
                continue
    return False


def _open_browser_when_ready(url: str, host: str, port: int, app_mode: bool = False) -> None:
    deadline = time.time() + 15.0
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.3):
                if app_mode and _open_standalone_app_window(url):
                    return
                webbrowser.open(url)
                return
        except OSError:
            time.sleep(0.15)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="afterZERO — Triagem Profissional de Fotografias Canon RAW (.CR2/.CR3)"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Endereço local (padrão: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Porta HTTP (padrão: 8765)")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Não abrir automaticamente o navegador ao iniciar",
    )
    parser.add_argument(
        "--folder",
        default="",
        help="Pasta inicial opcional com arquivos .CR2/.CR3",
    )
    parser.add_argument(
        "--app-mode",
        action="store_true",
        help="Abrir em janela standalone tipo aplicativo (Chrome/Brave/Edge --app)",
    )
    args = parser.parse_args()

    exiftool_path = find_exiftool()
    if not exiftool_path:
        print(
            "[AVISO] ExifTool não foi encontrado no PATH. "
            "Instale via Homebrew: brew install exiftool"
        )

    port = _find_free_port(args.host, args.port)
    query = f"?{urlencode({'folder': args.folder})}" if args.folder else ""
    url = f"http://{args.host}:{port}{query}"

    print("=" * 64)
    print("  afterZERO — Triagem Profissional de Fotografias Canon RAW")
    print(f"  Interface Web: {url}")
    print(f"  ExifTool:      {exiftool_path or 'NÃO ENCONTRADO'}")
    print("  Pressione Ctrl+C para encerrar.")
    print("=" * 64)

    if not args.no_browser:
        threading.Thread(
            target=_open_browser_when_ready,
            args=(url, args.host, port, args.app_mode),
            daemon=True,
        ).start()

    uvicorn.run(
        "backend.server:app",
        host=args.host,
        port=port,
        log_level="info",
        reload=False,
    )


if __name__ == "__main__":
    main()
