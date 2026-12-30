#!/usr/bin/env python3
"""JMAK HF – GUI model-store test.

Drives the real store UI: search HuggingFace, open a repository, click the
Download button on a .gguf file, watch the progress bar and the "Installed"
state, and confirm the model lands in the local library.

    python tools/gui_store_test.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api import Api                    # noqa: E402
from app.config import UI_INDEX, ensure_dirs  # noqa: E402

RESULTS = []
REPO_NAME = "Qwen2.5-0.5B-Instruct-GGUF"
FILE = "qwen2.5-0.5b-instruct-q4_0.gguf"


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  →  {detail}" if detail else ""))
    return bool(ok)


def main() -> int:
    ensure_dirs()
    api = Api()
    import webview  # type: ignore
    window = webview.create_window("JMAK HF — store test", url=str(UI_INDEX), js_api=api,
                                   width=1280, height=860, background_color="#080b12")
    api.bind_window(window)

    def js(expr):
        try:
            return window.evaluate_js(expr)
        except Exception as exc:
            return f"__ERR__ {exc}"

    def wait(pred, timeout=60, interval=0.35):
        end = time.time() + timeout
        while time.time() < end:
            v = pred()
            if v:
                return v
            time.sleep(interval)
        return None

    def worker() -> None:
        key = ""
        try:
            wait(lambda: js("document.querySelectorAll('.theme-dot').length") == 5, 30)
            # go to the store
            js("document.querySelector('.nav-item[data-view=\"store\"]').click()")
            time.sleep(0.8)
            check("store view visible",
                  js("!document.querySelector('#view-store').classList.contains('hidden')") is True)

            # search through the real input + Enter key
            js("""(() => {
                const i = document.querySelector('#store-search');
                i.value = 'Qwen2.5-0.5B-Instruct-GGUF';
                i.dispatchEvent(new Event('input', {bubbles: true}));
                i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));
                return true; })()""")
            found = wait(lambda: js(f"""(() => {{
                const cards = [...document.querySelectorAll('.repo-card')];
                return cards.some(c => c.querySelector('.repo-name')?.textContent.trim() === {REPO_NAME!r});
            }})()"""), 45)
            n_cards = js("document.querySelectorAll('.repo-card').length")
            check("search returns the repository card", bool(found), f"{n_cards} cards")

            # open the repo modal
            js(f"""(() => {{
                const cards = [...document.querySelectorAll('.repo-card')];
                const c = cards.find(c => c.querySelector('.repo-name')?.textContent.trim() === {REPO_NAME!r});
                if (c) c.click();
                return !!c; }})()""")
            rows = wait(lambda: js("document.querySelectorAll('#modal-body .file-row').length") or 0, 45)
            check("repository modal lists gguf files", rows >= 3, f"{rows} files")

            # click download on the chosen file
            clicked = js(f"""(() => {{
                const rows = [...document.querySelectorAll('#modal-body .file-row')];
                const row = rows.find(r => r.querySelector('.file-name')?.textContent.trim() === {FILE!r});
                if (!row) return 'missing';
                const b = row.querySelector('button[data-install]');
                if (!b || b.disabled) return 'disabled';
                b.click();
                return 'clicked'; }})()""")
            check("download button clicked", clicked == "clicked", str(clicked))
            if clicked != "clicked":
                return

            # watch the progress bar
            samples = []
            installed = False
            deadline = time.time() + 600
            while time.time() < deadline:
                info = js(f"""(() => {{
                    const rows = [...document.querySelectorAll('#modal-body .file-row')];
                    const row = rows.find(r => r.querySelector('.file-name')?.textContent.trim() === {FILE!r});
                    if (!row) return null;
                    return {{ w: row.querySelector('.progress > i').style.width,
                              note: row.querySelector('.file-note').textContent,
                              btn: row.querySelector('button[data-install]').textContent.trim(),
                              disabled: row.querySelector('button[data-install]').disabled }}; }})()""")
                if isinstance(info, dict):
                    samples.append(info)
                    if "Installed" in (info.get("note") or "") or "Installed" in (info.get("btn") or ""):
                        installed = True
                        break
                time.sleep(0.6)

            bar_states = [s["w"] for s in samples if s.get("w") and s["w"] not in ("0%", "2%")]
            notes = [s["note"] for s in samples if s.get("note")]
            check("progress bar animated in the UI", len(set(bar_states)) >= 3,
                  f"{len(samples)} samples · widths seen: {sorted(set(bar_states))[:6]} … {sorted(set(bar_states))[-2:] if bar_states else ''}")
            check("download shows MB/s and ETA", any("MB/s" in n for n in notes),
                  next((n for n in notes if "MB/s" in n), notes[-1] if notes else ""))
            check("file becomes 'Installed' in the UI", installed, notes[-1] if notes else "")

            # the library must now contain it
            lib = api.models_list()
            key = next((m["key"] for m in lib["models"] if m["file"] == FILE), "")
            check("downloaded model is in the local library", bool(key), key or "not found")
            if key:
                m = next(x for x in lib["models"] if x["key"] == key)
                check("installed file has the right size", m["size_bytes"] > 300 * 1024 * 1024,
                      f"{m['size_bytes'] / 1024**2:.0f} MB · quant {m['quant']}")
                check("library reports it under the right repo", m["repo_id"] == "Qwen/Qwen2.5-0.5B-Instruct-GGUF",
                      m["repo_id"])

            # close modal, verify the "My models" view shows it
            js("document.querySelector('#modal-backdrop').classList.add('hidden')")
            js("document.querySelector('.nav-item[data-view=\"models\"]').click()")
            time.sleep(1.0)
            cards = js("document.querySelectorAll('#models-list .model-card').length")
            check("My models view lists the new model", isinstance(cards, (int, float)) and cards >= 2, f"{cards} model cards")
        except Exception as exc:
            import traceback
            check("store test crashed", False, f"{exc}\n{traceback.format_exc()[-500:]}")
        finally:
            # clean up the extra download so we don't leave 400 MB lying around
            try:
                for m in api.models_list()["models"]:
                    if m["file"] == FILE:
                        res = api.models_remove(m["key"])
                        print(f"      cleanup: removed {m['file']} ({res.get('freed_mb')} MB freed)")
            except Exception as exc:
                print("      cleanup failed:", exc)
            time.sleep(0.5)
            try:
                window.destroy()
            except Exception:
                pass

    webview.start(worker)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [(n, d) for n, ok, d in RESULTS if not ok]
    print("\n" + "=" * 66)
    print(f"JMAK HF store test: {passed}/{len(RESULTS)} checks passed")
    for n, d in failed:
        print(f"  · FAILED: {n} — {d}")
    print("=" * 66)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
