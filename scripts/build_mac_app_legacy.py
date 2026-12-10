#!/usr/bin/env python3
"""Build a standalone macOS afterZERO.app bundle with .icns icon and install to /Applications."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from scripts.generate_icons import draw_afterzero_icon, main as generate_pwa_icons  # noqa: E402


def _build_icns(out_icns: Path) -> bool:
    """Create an Apple .icns icon file using iconutil if available."""
    iconutil = shutil.which("iconutil")
    if not iconutil:
        return False

    with tempfile.TemporaryDirectory() as tmp:
        iconset_dir = Path(tmp) / "AppIcon.iconset"
        iconset_dir.mkdir(parents=True, exist_ok=True)
        sizes = [
            (16, "icon_16x16.png"),
            (32, "icon_16x16@2x.png"),
            (32, "icon_32x32.png"),
            (64, "icon_32x32@2x.png"),
            (128, "icon_128x128.png"),
            (256, "icon_128x128@2x.png"),
            (256, "icon_256x256.png"),
            (512, "icon_256x256@2x.png"),
            (512, "icon_512x512.png"),
            (1024, "icon_512x512@2x.png"),
        ]
        cache: dict[int, object] = {}
        for px, filename in sizes:
            if px not in cache:
                cache[px] = draw_afterzero_icon(px)
            cache[px].save(iconset_dir / filename, format="PNG")  # type: ignore[attr-defined]

        proc = subprocess.run(
            [iconutil, "-c", "icns", str(iconset_dir), "-o", str(out_icns)],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode == 0 and out_icns.exists()


def build_mac_app() -> Path:
    generate_pwa_icons()

    app_bundle = BASE_DIR / "afterZERO.app"
    if app_bundle.exists():
        shutil.rmtree(app_bundle)

    contents = app_bundle / "Contents"
    macos_dir = contents / "MacOS"
    resources_dir = contents / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=True)
    resources_dir.mkdir(parents=True, exist_ok=True)

    icns_path = resources_dir / "AppIcon.icns"
    has_icns = _build_icns(icns_path)
    if not has_icns:
        draw_afterzero_icon(512).save(resources_dir / "AppIcon.png", format="PNG")

    plist_data = {
        "CFBundleName": "afterZERO",
        "CFBundleDisplayName": "afterZERO",
        "CFBundleIdentifier": "com.cerradolabs.afterzero",
        "CFBundleVersion": "2.0.0",
        "CFBundleShortVersionString": "2.0.0",
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "afterZERO",
        "CFBundleIconFile": "AppIcon" if has_icns else "AppIcon.png",
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        "NSAppTransportSecurity": {
            "NSAllowsLocalNetworking": True,
        },
    }
    with (contents / "Info.plist").open("wb") as fp:
        plistlib.dump(plist_data, fp)

    # Create on-demand LaunchAgent so LaunchServices doesn't SIGTERM the server when the app exits
    launch_agents_dir = Path.home() / "Library" / "LaunchAgents"
    launch_agents_dir.mkdir(parents=True, exist_ok=True)
    log_dir = Path.home() / "Library" / "Logs" / "afterZERO"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "server.log"

    agent_label = "com.cerradolabs.afterzero.server"
    agent_plist_path = launch_agents_dir / f"{agent_label}.plist"
    agent_plist = {
        "Label": agent_label,
        "ProgramArguments": [
            str(BASE_DIR / ".venv" / "bin" / "python"),
            str(BASE_DIR / "app.py"),
            "--no-browser",
            "--port",
            "8765",
        ],
        "WorkingDirectory": str(BASE_DIR),
        "EnvironmentVariables": {
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        },
        "RunAtLoad": False,
        "KeepAlive": False,
        "StandardOutPath": str(log_file),
        "StandardErrorPath": str(log_file),
    }
    with agent_plist_path.open("wb") as fp:
        plistlib.dump(agent_plist, fp)
    print(f"Created LaunchAgent plist: {agent_plist_path}")

    swift_src = BASE_DIR / "scripts" / "AfterZeroApp.swift"
    exec_path = macos_dir / "afterZERO"
    swiftc = shutil.which("swiftc") or "/usr/bin/swiftc"
    compile_proc = subprocess.run(
        [
            swiftc,
            "-O",
            "-framework",
            "Cocoa",
            "-framework",
            "WebKit",
            str(swift_src),
            "-o",
            str(exec_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if compile_proc.returncode != 0:
        raise RuntimeError(
            f"Falha ao compilar AfterZeroApp.swift:\n{compile_proc.stderr}\n{compile_proc.stdout}"
        )
    os.chmod(exec_path, 0o755)
    print(f"Built native macOS bundle: {app_bundle}")

    # Install to /Applications (or ~/Applications if /Applications is not writable)
    installed_app: Path = app_bundle
    for target_parent in (Path("/Applications"), Path.home() / "Applications"):
        try:
            target_parent.mkdir(parents=True, exist_ok=True)
            dest = target_parent / "afterZERO.app"
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(app_bundle, dest)
            subprocess.run(["touch", str(dest)], check=False)
            print(f"Installed app to: {dest}")
            installed_app = dest
            break
        except PermissionError:
            continue

    pin_to_dock(installed_app)
    return app_bundle


def pin_to_dock(app_path: Path) -> None:
    """Pin afterZERO.app persistently to the macOS Dock if not already present."""
    read_proc = subprocess.run(
        ["defaults", "read", "com.apple.dock", "persistent-apps"],
        capture_output=True,
        text=True,
        check=False,
    )
    if str(app_path) in (read_proc.stdout or ""):
        print("Already pinned in Dock.")
        return

    entry = (
        f"<dict><key>tile-data</key><dict><key>file-data</key><dict>"
        f"<key>_CFURLString</key><string>{app_path}</string>"
        f"<key>_CFURLStringType</key><integer>0</integer>"
        f"</dict></dict></dict>"
    )
    add_proc = subprocess.run(
        ["defaults", "write", "com.apple.dock", "persistent-apps", "-array-add", entry],
        capture_output=True,
        text=True,
        check=False,
    )
    if add_proc.returncode == 0:
        subprocess.run(["killall", "Dock"], check=False)
        print(f"Pinned {app_path} to macOS Dock.")
    else:
        print(f"Warning: could not pin to Dock: {add_proc.stderr}")


if __name__ == "__main__":
    build_mac_app()
