#!/usr/bin/env python3
"""JMAK HF – GUI chat test.

Opens the real window, loads the installed model through the UI, types a
message in the composer, presses Send and verifies that streamed tokens land
in the transcript, that timings are shown and that the conversation is saved
to disk.  Also proves the Stop button cancels generation.

    python tools/gui_chat_test.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api import Api                          # noqa: E402
from app.config import CHATS_DIR, UI_INDEX, ensure_dirs  # noqa: E402
from app.settings import settings                # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  →  {detail}" if detail else ""))
    return bool(ok)


def main() -> int:
    ensure_dirs()
    api = Api()
    import webview  # type: ignore
    window = webview.create_window(
        "JMAK HF — gui chat test", url=str(UI_INDEX), js_api=api,
        width=1280, height=860, min_size=(980, 640), background_color="#080b12")
    api.bind_window(window)

    def js(expr):
        try:
            return window.evaluate_js(expr)
        except Exception as exc:
            return f"__ERR__ {exc}"

    def wait(pred, timeout=60, interval=0.4):
        end = time.time() + timeout
        while time.time() < end:
            v = pred()
            if v:
                return v
            time.sleep(interval)
        return None

    def worker() -> None:
        try:
            if not wait(lambda: isinstance(js("document.querySelectorAll('.theme-dot').length"), (int, float))
                        and js("document.querySelectorAll('.theme-dot').length") >= 5, 30):
                check("front-end booted", False, "theme dots never appeared")
                return
            check("front-end booted", True)

            # ── 1. load the model from the UI (select change) ──
            picked = js("""(() => {
                const s = document.querySelector('#model-select');
                if (!s.options.length || !s.value) return 'no-model';
                s.dispatchEvent(new Event('change', {bubbles: true}));
                return s.options[s.selectedIndex].textContent;
            })()""")
            check("model selected in the UI", picked not in ("no-model", None), str(picked))
            loaded = wait(lambda: js("!!document.querySelector('.model-pill .dot.loaded')"), 90)
            check("model loads through the UI", bool(loaded),
                  str(js("document.querySelector('#model-pill-name').textContent")) + " · " +
                  str(js("document.querySelector('#model-pill-sub').textContent")))
            if not loaded:
                return

            # ── 2. type + send ──
            js("""(() => {
                const i = document.querySelector('#input');
                i.value = 'In one short sentence, what is a local language model?';
                i.dispatchEvent(new Event('input', {bubbles: true}));
                document.querySelector('#btn-send').click();
                return true;
            })()""")
            time.sleep(1.0)
            check("user message rendered",
                  js("document.querySelectorAll('.message.user').length") >= 1,
                  str(js("document.querySelectorAll('.message.user').length")))
            check("stop button appears while generating",
                  js("!document.querySelector('#btn-stop').classList.contains('hidden')") is True)

            def reply_len():
                v = js("(document.querySelector('.message.assistant .bubble')?.dataset.raw || '').length")
                return v if isinstance(v, (int, float)) else 0

            grew = wait(lambda: reply_len() > 0, 60, 0.3)
            check("streamed tokens appear in the transcript", bool(grew), f"{reply_len()} chars")

            done = wait(lambda: js("document.querySelector('#btn-stop').classList.contains('hidden')") is True, 180)
            check("generation finishes and UI returns to idle", bool(done))

            text = str(js("document.querySelector('.message.assistant .bubble')?.dataset.raw || ''"))
            meta = str(js("document.querySelector('.message.assistant .msg-meta')?.textContent || ''"))
            print(f"      reply → {text[:180]!r}")
            check("reply is real text", len(text.strip()) > 8, f"{len(text)} chars")
            check("tokens/sec + timing shown under the reply", "tok/s" in meta, meta.strip()[:110])
            check("reply rendered as markdown HTML",
                  js("document.querySelector('.message.assistant .bubble').children.length") >= 1,
                  "elements=" + str(js("document.querySelector('.message.assistant .bubble').children.length")))
            check("context hint shows the loaded model",
                  "Context" in str(js("document.querySelector('#ctx-hint').textContent")),
                  str(js("document.querySelector('#ctx-hint').textContent")))

            # ── 3. persistence ──
            chats = js("document.querySelectorAll('#chat-list .chat-item').length")
            check("conversation appears in the sidebar", isinstance(chats, (int, float)) and chats >= 1, f"{chats} chats")
            title = str(js("document.querySelector('#chat-list .chat-item .ci-title')?.textContent || ''"))
            check("conversation auto-titled from the message", title.lower().startswith("in one short sentence"),
                  title)
            files = list(Path(CHATS_DIR).glob("*.json"))
            saved_ok = False
            saved_msgs = 0
            for f in files:
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if len(d.get("messages", [])) >= 2:
                    saved_ok = True
                    saved_msgs = len(d["messages"])
                    saved_stats = (d["messages"][-1].get("stats") or {})
                    break
            check("chat saved to disk with both turns", saved_ok, f"{saved_msgs} messages in {Path(CHATS_DIR).name}/")
            check("stats stored with the assistant message",
                  saved_ok and (saved_stats.get("completion_tokens") or 0) > 0,
                  f"tokens={saved_stats.get('completion_tokens')} tps={saved_stats.get('tps')}")

            # ── 4. stop button cancels generation ──
            js("""(() => {
                const i = document.querySelector('#input');
                i.value = 'Write a very long 600 word essay about the sea.';
                i.dispatchEvent(new Event('input', {bubbles: true}));
                document.querySelector('#btn-send').click();
                return true;
            })()""")
            wait(lambda: js("!document.querySelector('#btn-stop').classList.contains('hidden')") is True, 20)
            got = wait(lambda: js("(document.querySelectorAll('.message.assistant')[1]?.querySelector('.bubble')?.dataset.raw || '').length") > 0, 60, 0.3)
            js("document.querySelector('#btn-stop').click()")
            t0 = time.time()
            stopped = wait(lambda: js("document.querySelector('#btn-stop').classList.contains('hidden')") is True, 25, 0.25)
            check("Stop button cancels generation", bool(stopped), f"stopped in {time.time() - t0:.2f}s")
            time.sleep(1.0)
            final_meta = str(js("document.querySelectorAll('.message.assistant')[1]?.querySelector('.msg-meta')?.textContent || ''"))
            check("cancelled reply is labelled", "cancel" in final_meta.lower(), final_meta.strip()[:110])

            # ── 5. theme switch still works mid-session ──
            js("document.querySelector('.theme-dot[data-theme=\"ocean\"]').click()")
            time.sleep(0.5)
            check("theme switches to Ocean", js("document.body.dataset.theme") == "ocean",
                  str(js("getComputedStyle(document.body).backgroundColor")))
            js("document.querySelector('.theme-dot[data-theme=\"midnight\"]').click()")
            time.sleep(0.4)
        except Exception as exc:
            import traceback
            check("gui chat test crashed", False, f"{exc}\n{traceback.format_exc()[-600:]}")
        finally:
            time.sleep(0.5)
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
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [(n, d) for n, ok, d in RESULTS if not ok]
    print("\n" + "=" * 66)
    print(f"JMAK HF GUI chat test: {passed}/{len(RESULTS)} checks passed")
    for n, d in failed:
        print(f"  · FAILED: {n} — {d}")
    print("=" * 66)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
