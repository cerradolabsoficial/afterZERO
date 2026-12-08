#!/usr/bin/env python3
"""afterZERO launcher — starts local FastAPI server and opens the web UI automatically."""

from __future__ import annotations

import argparse
import socket
import threading
import time
import webbrowser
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


def _open_browser_when_ready(url: str, host: str, port: int) -> None:
    deadline = time.time() + 15.0
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.3):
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
            args=(url, args.host, port),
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
