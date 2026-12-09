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
        "LSUIElement": True,
    }
    with (contents / "Info.plist").open("wb") as fp:
        plistlib.dump(plist_data, fp)

    # Create on-demand LaunchAgent so LaunchServices doesn't SIGTERM the server when the launcher exits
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

    launcher_script = f"""#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

PORT="8765"
URL="http://127.0.0.1:${{PORT}}"
LABEL="{agent_label}"
PLIST="$HOME/Library/LaunchAgents/${{LABEL}}.plist"
UID_NUM="$(id -u)"

is_running() {{
  curl -sf "${{URL}}/api/health" >/dev/null 2>&1
}}

if ! is_running; then
  if ! launchctl print "gui/${{UID_NUM}}/${{LABEL}}" >/dev/null 2>&1; then
    launchctl bootstrap "gui/${{UID_NUM}}" "$PLIST" >/dev/null 2>&1 || true
  fi
  launchctl kickstart -k "gui/${{UID_NUM}}/${{LABEL}}" >/dev/null 2>&1 || true

  for _ in $(seq 1 60); do
    if is_running; then
      break
    fi
    sleep 0.25
  done
fi

if ! is_running; then
  osascript -e 'display alert "afterZERO" message "Não foi possível iniciar o servidor local. Veja ~/Library/Logs/afterZERO/server.log"' >/dev/null 2>&1 || true
  exit 1
fi

CHROME_PROFILE="$HOME/Library/Application Support/afterZERO/chrome-profile"
mkdir -p "$CHROME_PROFILE"

if [[ -d "/Applications/Google Chrome.app" ]]; then
  open -na "Google Chrome" --args --app="$URL" --user-data-dir="$CHROME_PROFILE" --no-first-run --no-default-browser-check --window-size=1360,880
elif [[ -d "/Applications/Brave Browser.app" ]]; then
  open -na "Brave Browser" --args --app="$URL" --user-data-dir="$CHROME_PROFILE" --no-first-run --no-default-browser-check --window-size=1360,880
elif [[ -d "/Applications/Microsoft Edge.app" ]]; then
  open -na "Microsoft Edge" --args --app="$URL" --user-data-dir="$CHROME_PROFILE" --no-first-run --no-default-browser-check --window-size=1360,880
else
  open "$URL"
fi
"""
    exec_path = macos_dir / "afterZERO"
    exec_path.write_text(launcher_script, encoding="utf-8")
    os.chmod(exec_path, 0o755)
    print(f"Built macOS bundle: {app_bundle}")

    # Install to /Applications (or ~/Applications if /Applications is not writable)
    for target_parent in (Path("/Applications"), Path.home() / "Applications"):
        try:
            target_parent.mkdir(parents=True, exist_ok=True)
            dest = target_parent / "afterZERO.app"
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(app_bundle, dest)
            print(f"Installed app to: {dest}")
            break
        except PermissionError:
            continue

    return app_bundle


if __name__ == "__main__":
    build_mac_app()
