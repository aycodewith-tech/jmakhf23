#!/usr/bin/env python3
"""Regenerate the screenshots in ``screenshots/``.

The real JMAK HF window is opened against a throw-away data folder
(``.scratch/shot-home``) whose ``models/`` directory holds symlinks to the
models that are already installed.  Your own chats, settings, downloads and
model files are never read or written — the script only looks at the list of
installed ``.gguf`` files so the library is not empty.

It then drives the interface the way a person would (nav buttons, the paper
clip, the model picker, the store, the settings drawer), and captures the
window itself with macOS ``screencapture -l`` so the picture is pixel-exact:
title bar, rounded corners and no desktop behind it.

    python tools/make_screenshots.py

Screenshots are captured at 2x and saved downscaled to 1x PNG in
``screenshots/``.  Capture needs macOS; on Windows and Linux the same sequence
can be driven with ``--no-capture`` to leave the window open for a manual grab.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SHOT_HOME = ROOT / ".scratch" / "shot-home"
RAW_DIR = ROOT / ".scratch" / "shot-raw"
OUT_DIR = ROOT / "screenshots"

WIN_W, WIN_H = 1320, 820
DOWNLOAD_REPO = "Qwen/Qwen2.5-0.5B-Instruct-GGUF"
DOWNLOAD_FILE = "qwen2.5-0.5b-instruct-q2_k.gguf"
THEME_IDS = ["aurora", "graphite", "sunrise", "ocean"]

NO_CAPTURE = "--no-capture" in sys.argv
USE_REAL_HOME = "--use-real-home" in sys.argv   # capture against the real data folder



# ───────────────────────── the throw-away data folder ─────────────────────────
def real_home() -> Path:
    """Where the app normally keeps its data. Only its model list is read."""
    env = os.environ.get("JMAKHF_HOME")
    if env:
        return Path(env).expanduser()
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "JMAK HF"
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
        return (Path(base) if base else home / "AppData" / "Local") / "JMAK HF"
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else home / ".local" / "share") / "jmak-hf"


def seed_home() -> int:
    """Build the private data folder: symlinked models + the metadata index."""
    if SHOT_HOME.exists():
        shutil.rmtree(SHOT_HOME, ignore_errors=True)
    (SHOT_HOME / "models").mkdir(parents=True, exist_ok=True)
    (SHOT_HOME / "cache").mkdir(parents=True, exist_ok=True)
    src_models = real_home() / "models"
    linked = 0
    if src_models.exists():
        for gguf in sorted(src_models.rglob("*.gguf")):
            rel = gguf.relative_to(src_models)
            target = SHOT_HOME / "models" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.symlink(gguf, target)
                linked += 1
            except OSError:
                pass
    index = real_home() / "cache" / "installed.json"
    if index.exists():
        shutil.copy2(index, SHOT_HOME / "cache" / "installed.json")
    return linked


# ───────────────────────────── window capture ─────────────────────────────
def window_id(pid: int) -> int:
    import Quartz  # type: ignore

    info = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID)
    best, best_area = None, 0.0
    for w in info:
        if int(w.get("kCGWindowOwnerPID", -1)) != pid:
            continue
        b = w.get("kCGWindowBounds", {})
        width, height = float(b.get("Width", 0)), float(b.get("Height", 0))
        if width < 600 or height < 300:
            continue
        area = width * height
        if area > best_area:
            best, best_area = int(w.get("kCGWindowNumber")), area
    return best or 0


def grab(name: str) -> bool:
    """Capture the front window to screenshots/<name>.png."""
    if NO_CAPTURE:
        print(f"  (no-capture) would shoot {name}")
        return False
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    raw = RAW_DIR / f"{name}.png"
    wid = window_id(os.getpid())
    if not wid:
        print(f"  ! window id not found for {name}")
        return False
    res = subprocess.run(["screencapture", "-l", str(wid), "-o", "-x", str(raw)],
                         capture_output=True, text=True)
    if res.returncode != 0 or not raw.exists():
        print(f"  ! screencapture failed for {name}: {res.stderr.strip()}")
        return False
    from PIL import Image

    im = Image.open(raw)
    w, h = im.size
    if w > 1700:                                   # retina grab → back to 1x
        im = im.resize((w // 2, h // 2), Image.LANCZOS)
    out = OUT_DIR / f"{name}.png"
    im.save(out, optimize=True)
    print(f"  ✓ {name}.png  {im.size[0]}x{im.size[1]}  {out.stat().st_size // 1024} KB")
    return True


# ───────────────────────────── theme montage ─────────────────────────────
def font(size: int, bold: bool = False):
    from PIL import ImageFont

    for path in (
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold
        else "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ):
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def build_montage() -> None:
    """themes.png — the same chat in all five themes."""
    from PIL import Image, ImageDraw

    tiles = [("midnight", "Midnight", "chat-answer.png")] + [
        (tid, tid.capitalize(), f"theme-{tid}.png") for tid in THEME_IDS]
    tile_w, gap, pad, label_h = 470, 20, 24, 34
    images = []
    for tid, label, fname in tiles:
        path = OUT_DIR / fname
        if not path.exists():
            print(f"  ! montage: missing {fname}")
            return
        im = Image.open(path).convert("RGBA")
        im = im.resize((tile_w, round(tile_w * im.size[1] / im.size[0])), Image.LANCZOS)
        images.append((label, im))
    tile_h = images[0][1].size[1]
    cols, rows = 3, 2
    width = pad * 2 + cols * tile_w + (cols - 1) * gap
    height = pad * 2 + rows * (tile_h + label_h) + gap
    canvas = Image.new("RGBA", (width, height), (13, 17, 23, 255))
    draw = ImageDraw.Draw(canvas)
    f_label = font(19, bold=True)
    for i, (label, im) in enumerate(images):
        cx = pad + (i % cols) * (tile_w + gap)
        cy = pad + (i // cols) * (tile_h + label_h + gap)
        canvas.paste(im, (cx, cy), im)
        draw.text((cx + 3, cy + tile_h + 9), label, font=f_label, fill=(230, 237, 243, 255))
    # last cell: a small brand card instead of a sixth theme
    bx = pad + 2 * (tile_w + gap)
    by = pad + (tile_h + label_h + gap)
    draw.rounded_rectangle([bx, by, bx + tile_w, by + tile_h], radius=16,
                           fill=(22, 27, 34, 255), outline=(48, 54, 61, 255), width=2)
    f_big = font(44, bold=True)
    f_small = font(18)
    lines = [("JMAK HF", f_big, (230, 237, 243, 255), -46),
             ("Local GGUF chat for HuggingFace models", f_small, (139, 148, 158, 255), 14),
             ("Five themes · one window · 100% offline", f_small, (88, 166, 255, 255), 46)]
    for text, f, colour, dy in lines:
        w = draw.textlength(text, font=f)
        draw.text((bx + (tile_w - w) / 2, by + tile_h / 2 + dy), text, font=f, fill=colour)
    out = OUT_DIR / "themes.png"
    canvas.convert("RGB").save(out, optimize=True)
    print(f"  ✓ themes.png  {width}x{height}  {out.stat().st_size // 1024} KB")


# ───────────────────────────── the guided tour ─────────────────────────────
def main() -> int:
    global SHOT_HOME
    if USE_REAL_HOME:
        SHOT_HOME = real_home()
        linked = len(list((SHOT_HOME / "models").rglob("*.gguf"))) if (SHOT_HOME / "models").exists() else 0
        print(f"using the real data folder: {SHOT_HOME}  ({linked} model file(s) found)")
    else:
        linked = seed_home()
        print(f"shot home: {SHOT_HOME}  ({linked} model file(s) linked)")
    os.environ["JMAKHF_HOME"] = str(SHOT_HOME)     # before importing app.config

    from app.api import Api
    from app.config import APP_NAME, APP_TAGLINE, UI_INDEX, ensure_dirs

    ensure_dirs()
    api = Api()

    fixture_dir = ROOT / ".scratch" / "shot-fixtures"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    fixture = fixture_dir / "project-phoenix.md"
    fixture.write_text(
        "# Project Phoenix\n\n"
        "- Budget: 42,000 USD\n"
        "- Deadline: 2026-03-15\n"
        "- Owner: Dana Whitfield\n"
        "- Stack: offline-first, local GGUF models\n",
        encoding="utf-8")

    pending = {"files": [str(fixture)]}

    def fake_pick():                                # only the native dialog is stubbed
        return api.attachments_add_paths(list(pending["files"]))

    api.attachments_pick = fake_pick

    import webview  # type: ignore

    window = webview.create_window(
        f"{APP_NAME} — {APP_TAGLINE}", url=str(UI_INDEX), js_api=api,
        width=WIN_W, height=WIN_H, min_size=(980, 640), background_color="#0b0f17")
    api.bind_window(window)

    def js(expr):
        try:
            return window.evaluate_js(expr)
        except Exception as exc:
            return f"__ERR__ {exc}"

    def wait(pred, timeout=60, interval=0.4):
        end = time.time() + timeout
        while time.time() < end:
            try:
                v = pred()
            except Exception:
                v = None
            if v:
                return v
            time.sleep(interval)
        return None

    def nav(view: str) -> None:
        js(f"document.querySelector('.nav-item[data-view=\"{view}\"]').click()")
        time.sleep(0.7)

    def idle(timeout=180):
        return wait(lambda: js("document.querySelector('#btn-stop').classList.contains('hidden')") is True,
                    timeout)

    def send(text: str) -> None:
        payload = json.dumps(text)
        js("(() => { const i = document.querySelector('#input'); i.value = " + payload +
           "; i.dispatchEvent(new Event('input', {bubbles: true}));"
           " document.querySelector('#btn-send').click(); return true; })()")

    def shot(name: str) -> None:
        time.sleep(0.9)                              # let transitions settle
        grab(name)

    def run() -> None:
        if not wait(lambda: js("document.querySelectorAll('.theme-dot').length") == 5, 40):
            print("! front-end never booted")
            return

        # ── 1. load the smallest installed model so the pill is live ──
        picked = js("""(() => {
            const s = document.querySelector('#model-select');
            let opt = [...s.options].find(o => /0\\.5b/i.test(o.textContent)) || s.options[0];
            if (!opt) return 'no-model';
            s.value = opt.value;
            s.dispatchEvent(new Event('change', {bubbles: true}));
            return opt.textContent;
        })()""")
        print("  loading model:", picked)
        wait(lambda: js("!!document.querySelector('.model-pill .dot.loaded')"), 120)

        # ── 2. welcome screen ──
        nav("chat")
        js("document.querySelector('.new-chat').click()")
        time.sleep(0.8)
        shot("chat-welcome")

        # ── 3. a real streamed answer ──
        send("Give me three short tips for running LLMs on a laptop with 16 GB of RAM.")
        wait(lambda: (js("(document.querySelector('.message.assistant .bubble')?.dataset.raw || '').length") or 0) > 40, 90)
        idle()
        shot("chat-answer")
        print("  reply:", str(js("document.querySelector('.message.assistant .bubble')?.dataset.raw || ''"))[:120]
              .replace("\n", " "))

        # ── 4. an attachment, and a question about it ──
        js("document.querySelector('#btn-attach').click()")
        wait(lambda: js("document.querySelectorAll('#attach-tray .attach-chip').length") == 1, 25)
        shot("chat-attachments-tray")
        send("What is the budget and the deadline in the attached file? Answer in one sentence.")
        idle()
        shot("chat-attachments")
        print("  reply:", str(js("""(() => {
            const b = [...document.querySelectorAll('.message.assistant .bubble')].pop();
            return b ? b.dataset.raw : '';
        })()"""))[:160].replace("\n", " "))

        # ── 5. the store ──
        nav("store")
        wait(lambda: js("document.querySelectorAll('#store-grid .repo-card').length") >= 4, 60)

        # ── 6. file list of one repository ──
        js("""(() => {
            const q = document.querySelector('#store-search');
            q.value = 'qwen2.5 0.5b instruct';
            q.dispatchEvent(new Event('input', {bubbles: true}));
            q.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));
            return true;
        })()""")
        wait(lambda: js("[...document.querySelectorAll('#store-grid .repo-card .repo-name')]"
                        ".some(n => /0\\.5B-INSTRUCT-GGUF/i.test(n.textContent))"), 60)
        time.sleep(1.0)
        shot("model-store")
        opened = js("""(() => {
            const card = [...document.querySelectorAll('#store-grid .repo-card')]
                .find(c => /0\\.5B-INSTRUCT-GGUF/i.test((c.querySelector('.repo-name') || {}).textContent || ''));
            if (!card) return 'no-card';
            card.click();
            return card.querySelector('.repo-name').textContent;
        })()""")
        print("  opened repo:", opened)
        got_rows = wait(lambda: js("document.querySelectorAll('#modal .file-row').length") >= 3, 60)
        if not got_rows:
            print("  ! file list never rendered")
        shot("store-files")

        # ── 7. a real download, watched in the Downloads section ──
        started = js("""(() => {
            const rows = [...document.querySelectorAll('#modal .file-row')];
            const row = rows.find(r => /qwen2\\.5-0\\.5b.*q2_k/i.test((r.querySelector('.file-name') || {}).textContent || '')) || rows[0];
            if (!row) return 'no-rows';
            const btn = row.querySelector('button[data-install]');
            if (!btn) return 'no-button';
            btn.click();
            return (row.querySelector('.file-name') || {}).textContent || 'clicked';
        })()""")
        print("  download requested:", started)
        js("document.querySelector('[data-action=\"close-modal\"]').click()")
        nav("downloads")
        wait(lambda: js("document.querySelectorAll('#view-downloads .dl-row').length") >= 1, 45)
        wait(lambda: "downloading" in str(js("document.querySelector('.dl-row .dl-state')?.textContent || ''")).lower()
             or "installed" in str(js("document.querySelector('.dl-row .dl-state')?.textContent || ''")).lower(), 45)
        def progressed():
            txt = str(js("document.querySelector('.dl-row .dl-meta')?.textContent || ''"))
            part = txt.split("/")[0].strip()          # e.g. "24.5 MB"
            try:
                return float(part.split()[0]) >= 12.0
            except Exception:
                return False
        wait(progressed, 90)
        time.sleep(1.0)
        print("  download row:", str(js("document.querySelector('.dl-row .dl-meta')?.textContent || ''")))
        shot("downloads")

        # ── 8. installed models ──
        nav("models")
        wait(lambda: js("document.querySelectorAll('#view-models .model-card').length") >= 1, 30)
        shot("my-models")

        # ── 9. the per-model settings drawer ──
        js("document.querySelector('#btn-params').click()")
        wait(lambda: js("document.querySelectorAll('#drawer .param-row').length") >= 5, 30)
        shot("model-settings")
        js("document.querySelector('[data-action=\"close-drawer\"]').click()")
        time.sleep(0.6)

        # ── 10. the settings view ──
        nav("settings")
        wait(lambda: js("document.querySelectorAll('#settings-scroll .theme-card').length") >= 5, 30)
        shot("settings")

        # ── 11. the same chat in the other four themes ──
        nav("chat")
        for tid in THEME_IDS:
            js(f"document.querySelector('.theme-dot[data-theme=\"{tid}\"]').click()")
            time.sleep(1.2)
            shot(f"theme-{tid}")
        js("document.querySelector('.theme-dot[data-theme=\"midnight\"]').click()")
        time.sleep(0.6)

        # tidy: stop the demo download so nothing keeps running
        try:
            jobs = (api.downloads_list() or {}).get("jobs") or []
            for j in jobs:
                if j.get("state") in ("downloading", "starting", "queued"):
                    api.downloads_cancel(j["job_id"])
            time.sleep(1.0)
            for j in (api.downloads_list() or {}).get("jobs") or []:
                api.downloads_remove(j["job_id"])
        except Exception as exc:
            print("  ! cleanup:", exc)

    def worker() -> None:
        try:
            run()
        except Exception as exc:                    # noqa: BLE001
            print("! failed:", repr(exc))
        finally:
            time.sleep(0.6)
            try:
                api.chat_cancel_all()
                api.engine.unload()
            except Exception:
                pass
            try:
                window.destroy()
            except Exception:
                pass

    webview.start(worker)

    if not NO_CAPTURE:
        build_montage()

    files = sorted(p.name for p in OUT_DIR.glob("*.png")) if OUT_DIR.exists() else []
    print(f"\nscreenshots/ → {len(files)} file(s)")
    for f in files:
        print("  ·", f, f"{(OUT_DIR / f).stat().st_size // 1024} KB")

    if not USE_REAL_HOME and "--keep-home" not in sys.argv:
        shutil.rmtree(SHOT_HOME, ignore_errors=True)
        shutil.rmtree(RAW_DIR, ignore_errors=True)
        print("scratch data folder removed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
