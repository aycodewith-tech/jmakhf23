#!/usr/bin/env python3
"""JMAK HF – GUI test for the Downloads section + downloads that outlive the app.

Runs in two phases, each in its own process (a real pywebview window each time):

  phase 1  open the window, download SmolLM2-135M-Q8_0 from the store UI, check
           that the Downloads section lists it live (progress, MB/s, badge),
           Cancel it, Resume it, then close the window mid-download.
  between  the orchestrator proves the worker is still downloading with no app.
  phase 2  open a brand-new window (the app "reopened"), confirm the Downloads
           section re-attaches to the running download, watch it reach
           "Installed", confirm it is in My models, then Clear finished.

    python tools/gui_downloads_test.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REPO_ID = "unsloth/SmolLM2-135M-Instruct-GGUF"
REPO_NAME = "SmolLM2-135M-Instruct-GGUF"
FILE = "SmolLM2-135M-Instruct-Q8_0.gguf"
PHASE_FILE = ROOT / ".scratch" / "gui_dl_job.txt"

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  →  {detail}" if detail else ""), flush=True)
    return bool(ok)


def report(title):
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [(n, d) for n, ok, d in RESULTS if not ok]
    print("\n" + "=" * 66, flush=True)
    print(f"{title}: {passed}/{len(RESULTS)} checks passed", flush=True)
    for n, d in failed:
        print(f"  · FAILED: {n} — {d}", flush=True)
    print("=" * 66, flush=True)
    return 1 if failed else 0


# ────────────────────────────────────────────────────────────── phases
def phase(which: int) -> int:
    from app.api import Api
    from app.config import UI_INDEX, ensure_dirs

    ensure_dirs()
    api = Api()
    import webview  # type: ignore
    window = webview.create_window(
        f"JMAK HF — gui downloads test (phase {which})", url=str(UI_INDEX), js_api=api,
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

    ROW_JS = """JSON.stringify([...document.querySelectorAll('#downloads-list .dl-row')].map(r => ({
            id: r.dataset.jobId,
            name: r.querySelector('.dl-name').textContent.trim(),
            state: r.querySelector('.dl-state').textContent.trim(),
            width: r.querySelector('.progress > i').style.width,
            meta: r.querySelector('.dl-meta').textContent,
            cancelHidden: r.querySelector('[data-dl-action="cancel"]').classList.contains('hidden'),
            resumeHidden: r.querySelector('[data-dl-action="retry"]').classList.contains('hidden'),
            removeHidden: r.querySelector('[data-dl-action="remove"]').classList.contains('hidden')
        })))"""

    def rows():
        raw = js(ROW_JS)
        if not isinstance(raw, str) or not raw.strip().startswith("["):
            print(f"      rows() probe returned: {raw!r}", flush=True)
            return []
        try:
            return json.loads(raw)
        except Exception as exc:
            print(f"      rows() parse failed: {exc} {raw[:200]!r}", flush=True)
            return []

    def worker() -> None:
        try:
            if not wait(lambda: js("document.querySelectorAll('.theme-dot').length") == 5, 30):
                check("front-end booted", False, "theme dots never appeared")
                return
            check("front-end booted", True)

            # ── Downloads section exists and is reachable from the sidebar ──
            check("sidebar has a Downloads entry",
                  js("!!document.querySelector('.nav-item[data-view=\"downloads\"]')") is True)
            js("document.querySelector('.nav-item[data-view=\"downloads\"]').click()")
            time.sleep(0.8)
            check("Downloads view opens",
                  js("!document.querySelector('#view-downloads').classList.contains('hidden')") is True)
            check("view title says Downloads",
                  str(js("document.querySelector('#view-title').textContent")) == "Downloads",
                  str(js("document.querySelector('#view-title').textContent")))

            if which == 1:
                empty_text = str(js("document.querySelector('#downloads-list').textContent"))
                banner_text = str(js("document.querySelector('#dl-banner').textContent"))
                check("empty state explains that downloads continue after closing",
                      "keeps running in the background" in empty_text, empty_text[:90].strip())
                check("banner says the downloads survive closing the app",
                      "background worker" in banner_text, banner_text[:90].strip())

                # ── start a download from the store UI ──
                js("document.querySelector('.nav-item[data-view=\"store\"]').click()")
                time.sleep(0.8)
                js(f"""(() => {{
                    const i = document.querySelector('#store-search');
                    i.value = {REPO_NAME!r};
                    i.dispatchEvent(new Event('input', {{bubbles: true}}));
                    i.dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', bubbles: true}}));
                    return true; }})()""")
                found = wait(lambda: js(f"""(() => {{
                    const cards = [...document.querySelectorAll('.repo-card')];
                    return cards.some(c => c.querySelector('.repo-author')?.textContent.startsWith('unsloth'));
                }})()"""), 45)
                check("store search finds the repo", bool(found))
                js("""(() => {
                    const cards = [...document.querySelectorAll('.repo-card')];
                    const c = cards.find(c => c.querySelector('.repo-author')?.textContent.startsWith('unsloth'));
                    if (c) c.click();
                    return !!c; })()""")
                n = wait(lambda: js("document.querySelectorAll('#modal-body .file-row').length") or 0, 45)
                check("repo modal lists the gguf files", n >= 3, f"{n} files")
                clicked = js(f"""(() => {{
                    const rows = [...document.querySelectorAll('#modal-body .file-row')];
                    const row = rows.find(r => r.querySelector('.file-name').textContent.trim() === {FILE!r});
                    if (!row) return 'missing';
                    const b = row.querySelector('button[data-install]');
                    if (!b || b.disabled) return 'disabled';
                    b.click();
                    return 'clicked'; }})()""")
                check("Download button clicked in the store", clicked == "clicked", str(clicked))
                if clicked != "clicked":
                    return

                # existing modal progress still works after the rewire
                note = wait(lambda: js(f"""(() => {{
                    const rows = [...document.querySelectorAll('#modal-body .file-row')];
                    const row = rows.find(r => r.querySelector('.file-name').textContent.trim() === {FILE!r});
                    return row && row.querySelector('.file-note').textContent; }})()"""), 30)
                grew = wait(lambda: "MB/s" in str(js(f"""(() => {{
                    const rows = [...document.querySelectorAll('#modal-body .file-row')];
                    const row = rows.find(r => r.querySelector('.file-name').textContent.trim() === {FILE!r});
                    return row ? row.querySelector('.file-note').textContent : ''; }})()""")), 45, 0.3)
                check("store modal still shows live MB/s progress", bool(grew),
                      str(js(f"""(() => {{
                        const rows = [...document.querySelectorAll('#modal-body .file-row')];
                        const row = rows.find(r => r.querySelector('.file-name').textContent.trim() === {FILE!r});
                        return row ? row.querySelector('.file-note').textContent : ''; }})()""")))

                # ── the Downloads section shows it live ──
                js("document.querySelector('#modal-backdrop').classList.add('hidden')")
                js("document.querySelector('.nav-item[data-view=\"downloads\"]').click()")
                got = wait(lambda: len(rows()) == 1, 30)
                check("Downloads section lists the running download", bool(got), f"{len(rows())} row(s)")
                r0 = rows()[0] if rows() else {}
                check("row shows the file name", r0.get("name") == FILE, r0.get("name"))
                check("row shows 'Downloading'", r0.get("state") == "Downloading", r0.get("state"))
                check("row has a progress bar that is not empty",
                      r0.get("width") not in ("", "0%", None), r0.get("width"))
                speed_ok = wait(lambda: rows() and "MB/s" in (rows()[0].get("meta") or ""), 25, 0.4)
                r_speed = rows()[0] if rows() else {}
                check("row shows transferred/total + MB/s", bool(speed_ok), r_speed.get("meta"))
                check("sidebar badge shows 1 active download",
                      str(js("document.querySelector('#nav-download-badge').textContent")) == "1"
                      and js("document.querySelector('#nav-download-badge').classList.contains('hidden')") is False,
                      str(js("document.querySelector('#nav-download-badge').textContent")))
                check("summary badge reports an active download",
                      "downloading" in str(js("document.querySelector('#dl-summary').textContent")),
                      str(js("document.querySelector('#dl-summary').textContent")))
                # progress must advance on its own (polling, not a one-off paint)
                w0 = r0.get("width")
                advanced = wait(lambda: (rows()[0].get("width") if rows() else w0) != w0, 30, 0.4)
                check("progress advances live in the list", bool(advanced),
                      f"{w0} → {rows()[0].get('width') if rows() else '?'}")
                check("Cancel button is offered while downloading",
                      rows() and rows()[0].get("cancelHidden") is False)

                # ── Cancel → Cancelled, then Resume ──
                js("document.querySelector('#downloads-list .dl-row [data-dl-action=\"cancel\"]').click()")
                cancelled = wait(lambda: rows() and rows()[0].get("state") == "Cancelled", 30, 0.4)
                r1 = rows()[0] if rows() else {}
                check("Cancel stops the download", bool(cancelled), r1.get("state"))
                check("cancelled row explains that Resume continues from here",
                      "Resume continues" in (r1.get("meta") or ""), r1.get("meta"))
                check("Resume button appears for a cancelled download",
                      r1.get("resumeHidden") is False)
                check("Cancel button hides for a cancelled download",
                      r1.get("cancelHidden") is True)
                js("document.querySelector('#downloads-list .dl-row [data-dl-action=\"retry\"]').click()")
                resumed = wait(lambda: rows() and rows()[0].get("state") in ("Downloading", "Starting", "Queued"), 30, 0.4)
                check("Resume restarts the download", bool(resumed),
                      rows()[0].get("state") if rows() else "?")

                # ── remember the job, then close the app mid-download ──
                job_id = rows()[0]["id"] if rows() else ""
                PHASE_FILE.write_text(job_id, encoding="utf-8")
                print(f"      closing the window mid-download (job {job_id})", flush=True)
                time.sleep(1.0)
                window.destroy()
                return

            # ── phase 2: the app was reopened ──
            job_id = PHASE_FILE.read_text(encoding="utf-8").strip() if PHASE_FILE.exists() else ""
            got = wait(lambda: len(rows()) >= 1, 20)
            check("reopened app re-attaches to the download started before it closed",
                  bool(got), f"{len(rows())} row(s)")
            r = rows()[0] if rows() else {}
            check("the same job is shown after the restart", r.get("id") == job_id, f"{r.get('id')} vs {job_id}")
            check("it is still downloading when the app comes back",
                  r.get("state") in ("Downloading", "Starting"), r.get("state"))
            check("its progress bar already shows the earlier progress",
                  r.get("width") not in ("", "0%", "2%", None), r.get("width"))
            check("badge shows the active download again",
                  str(js("document.querySelector('#nav-download-badge').textContent")) == "1",
                  str(js("document.querySelector('#nav-download-badge').textContent")))

            done = wait(lambda: rows() and rows()[0].get("state") == "Installed", 300, 0.6)
            r2 = rows()[0] if rows() else {}
            check("the download finishes while the Downloads section is open", bool(done), r2.get("state"))
            check("finished row shows the full size and 'installed'",
                  "installed" in (r2.get("meta") or "") and "MB" in (r2.get("meta") or ""), r2.get("meta"))
            check("progress bar is full", r2.get("width") == "100%", r2.get("width"))
            check("badge disappears when nothing is downloading",
                  js("document.querySelector('#nav-download-badge').classList.contains('hidden')") is True)
            check("finished row offers Clear instead of Resume/Cancel",
                  r2.get("resumeHidden") is True and r2.get("cancelHidden") is True
                  and r2.get("removeHidden") is False)

            lib = api.models_list()
            hit = next((m for m in lib["models"] if m["file"] == FILE), None)
            check("the model is in My models", bool(hit),
                  (hit or {}).get("name", "not found"))
            if hit:
                check("library knows which repo it came from", hit.get("repo_id") == REPO_ID, hit.get("repo_id"))
                check("library shows the right size", hit.get("size_bytes") == 144811072, f"{hit.get('size_bytes')} bytes")

            js("document.querySelector('.nav-item[data-view=\"models\"]').click()")
            time.sleep(1.0)
            check("My models view lists the new model",
                  "SmolLM2" in str(js("document.querySelector('#models-list').textContent")), "ok")

            # ── Clear finished ──
            js("document.querySelector('.nav-item[data-view=\"downloads\"]').click()")
            time.sleep(0.8)
            js("document.querySelector('[data-action=\"downloads-clear\"]').click()")
            cleared = wait(lambda: len(rows()) == 0, 20)
            check("Clear finished empties the list", bool(cleared), f"{len(rows())} row(s)")
            check("empty state comes back",
                  "No downloads yet" in str(js("document.querySelector('#downloads-list').textContent")), "ok")

            # cleanup: remove the test model from the library
            try:
                for m in api.models_list()["models"]:
                    if m["file"] == FILE:
                        api.models_remove(m["key"])
            except Exception as exc:
                print("      cleanup failed:", exc, flush=True)
        except Exception as exc:
            import traceback
            check("downloads GUI test crashed", False, f"{exc}\n{traceback.format_exc()[-600:]}")
        finally:
            time.sleep(0.4)
            try:
                window.destroy()
            except Exception:
                pass

    webview.start(worker)
    return report(f"JMAK HF downloads GUI test (phase {which})")


# ────────────────────────────────────────────────────────────── orchestrator
def main() -> int:
    from app import downloads

    PHASE_FILE.unlink(missing_ok=True)
    # clean slate
    for j in downloads.all_jobs():
        if j.get("key", "").endswith(FILE):
            downloads.remove(j["job_id"])
    try:
        from app import config
        from app.registry import ModelRegistry
        reg = ModelRegistry(config.MODELS_DIR)
        for m in reg.scan():
            if m["file"] == FILE:
                reg.remove(m["key"])
    except Exception:
        pass

    print("\n════ phase 1 — real window: start, watch, cancel, resume, close ════", flush=True)
    p1 = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--phase", "1"])
    if p1.returncode != 0:
        return p1.returncode

    job_id = PHASE_FILE.read_text(encoding="utf-8").strip() if PHASE_FILE.exists() else ""
    job = downloads.read_job(job_id) or {}
    print("\n════ between the two windows — no JMAK HF app is running ════", flush=True)
    check("phase 1 left a job behind", bool(job), job_id)
    check("the app window process is gone but the worker is alive",
          downloads.pid_alive(job.get("pid")), f"worker pid={job.get('pid')}")
    before = job.get("downloaded") or 0
    time.sleep(2.5)
    now = downloads.read_job(job_id) or {}
    check("download keeps growing with no app running",
          (now.get("downloaded") or 0) > before,
          f"{before / 1048576:.1f} MB → {(now.get('downloaded') or 0) / 1048576:.1f} MB")

    print("\n════ phase 2 — a brand-new window re-attaches and finishes ════", flush=True)
    p2 = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--phase", "2"])
    PHASE_FILE.unlink(missing_ok=True)
    return p2.returncode


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--phase":
        sys.exit(phase(int(sys.argv[2])))
    sys.exit(main())
