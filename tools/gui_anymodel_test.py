#!/usr/bin/env python3
"""JMAK HF – GUI test for models with brand-new architectures (gemma4, qwen35, …).

Opens the real pywebview window, selects a model whose architecture the old
engine (llama-cpp-python 0.3.16) could not read, loads it through the UI,
sends a chat message and verifies that a real streamed answer lands in the
transcript and that *no* error toast / error card appears.

    python tools/gui_anymodel_test.py                  # auto-pick the newest arch
    python tools/gui_anymodel_test.py --model gemma    # filter by filename
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api import Api                                    # noqa: E402
from app.config import UI_INDEX, ensure_dirs               # noqa: E402
from app.engine import gguf_architecture                    # noqa: E402
from app.registry import ModelRegistry                      # noqa: E402
from app.settings import settings                           # noqa: E402

RESULTS = []

# architectures that the pinned 0.3.16 engine could NOT load – the whole point
NEW_ARCHS = ("gemma4", "qwen35", "qwen35moe", "deepseek4", "kimi-k3", "glm5-next")


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ->  {detail}" if detail else ""), flush=True)
    return bool(ok)


def pick_model(filter_text: str):
    models = ModelRegistry().scan()
    if filter_text:
        models = [m for m in models if filter_text.lower() in m["file"].lower()]
        return models[0] if models else None
    # prefer a model whose architecture is new (i.e. the previously broken ones)
    for m in models:
        if gguf_architecture(m["path"]) in NEW_ARCHS:
            return m
    return models[0] if models else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="")
    args = ap.parse_args()

    ensure_dirs()
    target = pick_model(args.model)
    if not target:
        print("no matching installed model")
        return 2
    arch = gguf_architecture(target["path"])
    print(f"target model: {target['file']}  (arch={arch})", flush=True)

    prev_active = settings.get("active_model")
    api = Api()
    import webview  # type: ignore
    window = webview.create_window(
        "JMAK HF — any-model GUI test", url=str(UI_INDEX), js_api=api,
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

    def err_toasts():
        n = js("document.querySelectorAll('#toast-root .toast.err').length")
        return n if isinstance(n, (int, float)) else -1

    def worker() -> None:
        try:
            if not wait(lambda: js("document.querySelectorAll('.theme-dot').length") >= 5, 30):
                check("front-end booted", False, "theme dots never appeared")
                return
            check("front-end booted", True)

            # the model must be listed in the UI picker
            opts = js("""(() => Array.from(document.querySelectorAll('#model-select option'))
                              .map(o => ({v: o.value, t: o.textContent})))()""")
            key = target["key"]
            listed = isinstance(opts, list) and any(o["v"] == key for o in opts)
            check("model is listed in the UI picker", listed,
                  f"{arch} · " + str(target["name"])[:60])

            # select it -> the UI calls engine_load()
            js(f"""(() => {{
                const s = document.querySelector('#model-select');
                s.value = {key!r};
                s.dispatchEvent(new Event('change', {{bubbles: true}}));
                return true;
            }})()""")

            loaded = wait(lambda: js("!!document.querySelector('.model-pill .dot.loaded')"), 240, 0.5)
            check("model loads through the UI", bool(loaded),
                  str(js("document.querySelector('#model-pill-name').textContent")) + " · " +
                  str(js("document.querySelector('#model-pill-sub').textContent")))
            check("no error toast after loading", err_toasts() == 0, f"{err_toasts()} error toasts")
            has_err_card = js("document.querySelector('#messages')?.textContent"
                              ".includes('Could not load the model')")
            check("no 'Could not load the model' card", has_err_card is False,
                  str(js("document.querySelector('#messages')?.textContent || ''"))[:120])
            if not loaded:
                return

            # start from a clean transcript so we can never read a reloaded chat
            js("document.dispatchEvent(new KeyboardEvent('keydown', "
               "{key: 'n', ctrlKey: true, bubbles: true}))")
            time.sleep(0.6)
            base = js("document.querySelectorAll('.message.assistant').length")
            check("new chat started (empty transcript)", base == 0, f"{base} assistant messages")

            # send a message
            js("""(() => {
                const i = document.querySelector('#input');
                i.value = 'Reply with exactly: JMAK HF is working';
                i.dispatchEvent(new Event('input', {bubbles: true}));
                document.querySelector('#btn-send').click();
                return true;
            })()""")
            time.sleep(0.8)
            check("user message rendered", js("document.querySelectorAll('.message.user').length") >= 1)

            def reply_len():
                v = js("(() => {const b = document.querySelectorAll('.message.assistant .bubble');"
                       " return b.length ? (b[b.length - 1].dataset.raw || '').length : 0;})()")
                return v if isinstance(v, (int, float)) else 0

            grew = wait(lambda: reply_len() > 0, 180, 0.4)
            check("streamed tokens appear in the transcript", bool(grew), f"{reply_len()} chars so far")

            done = wait(lambda: js("document.querySelector('#btn-stop').classList.contains('hidden')") is True,
                        300, 0.4)
            check("generation finishes and UI returns to idle", bool(done))

            text = str(js("(() => {const b = document.querySelectorAll('.message.assistant .bubble');"
                          " return b.length ? (b[b.length - 1].dataset.raw || '') : '';})()"))
            meta = str(js("(() => {const m = document.querySelectorAll('.message.assistant .msg-meta');"
                          " return m.length ? m[m.length - 1].textContent : '';})()"))
            print(f"      reply -> {text[:200]!r}")
            check("reply is real text", len(text.strip()) > 4, f"{len(text)} chars")
            check("tokens/sec + timing shown under the reply", "tok/s" in meta, meta.strip()[:120])
            check("no error toast during the whole chat", err_toasts() == 0, f"{err_toasts()} error toasts")
            check("model pill still shows the loaded model",
                  str(js("document.querySelector('#model-pill-name').textContent || ''")).strip() != "",
                  str(js("document.querySelector('#model-pill-name').textContent")))
        except Exception as exc:
            import traceback
            check("gui any-model test crashed", False, f"{exc}\n{traceback.format_exc()[-600:]}")
        finally:
            time.sleep(0.5)
            try:
                api.chat_cancel_all()
                api.engine.unload()
            except Exception:
                pass
            try:
                if prev_active:
                    settings.set("active_model", prev_active)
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
    print(f"JMAK HF any-model GUI test: {passed}/{len(RESULTS)} checks passed")
    for n, d in failed:
        print(f"  · FAILED: {n} — {d}")
    print("=" * 66)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
