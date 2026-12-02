#!/usr/bin/env python
"""Build the /wrapped story: collect -> one offline HTML file + a share image -> open it.

    python render.py [year|month|week|all|YYYY] [--no-open] [--out DIR] [--home DIR] [--ledger FILE]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

if sys.version_info < (3, 9):
    sys.exit("wrapped needs Python 3.9 or newer.")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import collect  # noqa: E402

# Only used to turn the share card into a PNG. The story itself opens in any browser.
BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
]
ON_PATH = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"]


def find_browser():
    return next((p for p in BROWSERS if os.path.exists(p)), None) or next(filter(None, map(shutil.which, ON_PATH)), None)


def page(data):
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return (HERE / "template.html").read_text(encoding="utf-8").replace("/*DATA*/", blob)


def shoot(url, png, w, h, tmp):
    exe = find_browser()
    if not exe:
        return False
    try:
        subprocess.run([exe, "--headless", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
                        "--disable-background-networking", "--disable-component-update", "--disable-sync", "--disable-extensions",
                        f"--user-data-dir={Path(tmp) / 'profile'}", "--force-device-scale-factor=1", f"--window-size={w},{h}",
                        "--virtual-time-budget=1500", f"--screenshot={png}", url],
                       check=True, capture_output=True, timeout=90)
    except (subprocess.SubprocessError, OSError) as e:
        if not Path(png).exists():  # some versions save the image and then fail to exit
            print(f"share image failed: {type(e).__name__}", file=sys.stderr)
    return Path(png).exists()


def open_story(path):
    """Open in the default browser; stay quiet on machines without a screen."""
    try:
        if os.name == "nt":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=True, capture_output=True, timeout=20)
        elif (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) and shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            return False
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("period", nargs="?", default="year")
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--home")
    ap.add_argument("--ledger")
    o = ap.parse_args()
    _, m = collect.build(o.period, o.home, o.ledger)
    if m["empty"]:
        print(f"No Claude or Copilot prompts found for {m['label']}. Nothing was created.")
        return 0
    out = Path(o.out).resolve() if o.out else Path.home() / "Documents" / "AI Wrapped" / m["slug"]
    out.mkdir(parents=True, exist_ok=True)
    html, png = out / "wrapped.html", out / "share-card.png"
    html.write_text(page(m), encoding="utf-8")
    os.chmod(html, 0o600)  # it has project names and quotes; other users of this computer should not read it
    png.unlink(missing_ok=True)
    with collect.temp_dir(out) as tmp:  # inside the output folder, because Snap browsers cannot see /tmp
        card = Path(tmp) / "card.html"  # holds only the share subset: no projects, paths or prompts
        card.write_text(page({"mode": "card", "share": m["share"]}), encoding="utf-8")
        made = shoot(card.as_uri(), png, 1080, 1920, tmp)
    print(f"{m['label']}: {m['prompts']:,} prompts on {m['days']} days. Persona: {m['persona']['name']}."
          + (f" Top model: {m['models'][0]['name']}." if m["models"] else ""))
    print(f"Story: {html}")
    print(f"Share image: {png}" if made else "Share image: not created (needs Chrome, Edge, Brave or Chromium)")
    if not o.no_open and not open_story(html):
        print("Could not open a browser here. Open the story file above yourself.")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
