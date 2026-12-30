"""JMAK HF – application entry point.

Creates the native pywebview window and starts the GUI event loop.
Cross platform: macOS (Cocoa/WebKit), Windows (WebView2), Linux (GTK/Qt).
"""
from __future__ import annotations

import os
import sys
import time
import traceback

from . import config
from .api import Api
from .config import APP_NAME, APP_TAGLINE, APP_VERSION, LOGS_DIR, UI_INDEX, ensure_dirs
from .settings import settings


def _log(msg: str) -> None:
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOGS_DIR / "jmak-hf.log", "a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def run() -> int:
    ensure_dirs()
    try:
        import webview  # type: ignore
    except Exception as exc:  # pragma: no cover
        print(f"[{APP_NAME}] pywebview is not installed: {exc}\n"
              f"Install it with:  pip install pywebview")
        return 2

    if not UI_INDEX.exists():
        print(f"[{APP_NAME}] UI files are missing: {UI_INDEX}")
        return 3

    api = Api()
    ui = settings.get("ui", {}) or {}
    win_cfg = ui.get("window", {}) or {}
    width = int(win_cfg.get("width", 1320))
    height = int(win_cfg.get("height", 860))

    window = webview.create_window(
        f"{APP_NAME} — {APP_TAGLINE}",
        url=str(UI_INDEX),
        js_api=api,
        width=width,
        height=height,
        min_size=(980, 640),
        resizable=True,
        background_color="#0b0f17",
        text_select=True,
        zoomable=True,
        confirm_close=False,
    )
    api.bind_window(window)

    def on_closing() -> None:
        try:
            settings.update({"ui": {"window": {"width": int(window.width),
                                               "height": int(window.height)}}})
        except Exception:
            pass
        try:
            api.chat_cancel_all()
            api.engine.unload()
        except Exception:
            pass
        _log("window closing; state saved")

    try:
        window.events.closing += on_closing
    except Exception:
        pass

    _log(f"starting {APP_NAME} {APP_VERSION} on {config.platform_label()}")

    debug = os.environ.get("JMAKHF_DEBUG") == "1"
    # pywebview serves the local UI through its own tiny HTTP server.  We keep
    # private_mode=True (the app persists its state in JSON files, not in the
    # web engine's storage) so that pywebview picks a FREE random port instead of
    # a fixed one — which means several JMAK HF windows can run side by side.
    try:
        webview.start(debug=debug, private_mode=True, http_server=True)
    except Exception:
        _log("webview.start failed:\n" + traceback.format_exc())
        raise

    _log("exit")
    return 0


def main() -> None:
    try:
        code = run()
    except Exception:
        _log("fatal:\n" + traceback.format_exc())
        traceback.print_exc()
        code = 1
    sys.exit(code)
