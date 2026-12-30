#!/usr/bin/env python3
"""JMAK HF – download persistence test (head-less, no window).

Proves the two promises of the Downloads feature:

1. A download keeps going after the app process that started it is gone
   (the app process is SIGKILLed mid-download – the harshest possible "closed").
2. A download that was stopped (cancel / crash) resumes from its .part file
   when the app is started again, and finishes.

    python tools/download_survive_test.py
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import config, downloads                 # noqa: E402
from app.api import Api                           # noqa: E402
from app.registry import ModelRegistry            # noqa: E402

RESULTS = []
REPO = "unsloth/SmolLM2-135M-Instruct-GGUF"
FILE = "SmolLM2-135M-Instruct-Q8_0.gguf"
SIZE = 144811072

APP_PROC = ROOT / ".scratch" / "fake_app_process.py"
APP_PROC.write_text('''#!/usr/bin/env python3
"""Stands in for a running JMAK HF app: starts a download, then idles."""
import json, os, sys, time
sys.path.insert(0, %r)
from app.api import Api
repo, filename, size = sys.argv[1], sys.argv[2], int(sys.argv[3])
api = Api()
res = api.store_install(repo, filename, size)
print(json.dumps({"job_id": res.get("job_id"), "pid": os.getpid()}), flush=True)
while True:
    time.sleep(0.4)
''' % str(ROOT), encoding="utf-8")


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  →  {detail}" if detail else ""))
    return bool(ok)


def start_fake_app() -> tuple:
    proc = subprocess.Popen([sys.executable, str(APP_PROC), REPO, FILE, str(SIZE)],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    line = proc.stdout.readline()
    info = json.loads(line)
    return proc, info["job_id"]


def wait_for(pred, timeout=180, interval=0.4):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(interval)
    return None


def cleanup_model() -> None:
    try:
        reg = ModelRegistry(config.MODELS_DIR)
        for m in reg.scan():
            if m["file"] == FILE:
                reg.remove(m["key"])
    except Exception as exc:
        print("      cleanup:", exc)


def part_of(job: dict) -> Path:
    dest = Path(job["models_dir"], *job["key"].split("/"))
    return dest.with_suffix(dest.suffix + ".part")


def main() -> int:
    cleanup_model()
    # remove any leftover job records from earlier runs
    for j in downloads.all_jobs():
        if j.get("key", "").endswith(FILE):
            downloads.remove(j["job_id"])

    # ─────────────────────────────────────────────────────────────── part 1
    print("\n[1] download must survive the app being closed")
    proc, job_id = start_fake_app()
    print(f"      fake app pid={proc.pid} started job {job_id}")
    first = wait_for(lambda: (downloads.read_job(job_id) or {}).get("percent", 0) >= 5, 90)
    job = downloads.read_job(job_id)
    worker_pid = job.get("pid")
    check("download is running inside a separate worker process",
          bool(worker_pid) and int(worker_pid) != proc.pid and downloads.pid_alive(worker_pid),
          f"app pid={proc.pid} worker pid={worker_pid}")
    check("progress is being written to the job file", bool(first), f"{job.get('percent')}% · {job.get('speed_mbps')} MB/s")

    before = job.get("downloaded") or 0
    os.kill(proc.pid, signal.SIGKILL)          # hard-kill the "app"
    proc.wait(timeout=10)
    print(f"      SIGKILLed the app process (pid={proc.pid}) at {job.get('percent')}%")
    check("app process is really gone", not downloads.pid_alive(proc.pid))
    check("worker process survived the app being killed", downloads.pid_alive(worker_pid),
          f"worker pid={worker_pid} still alive")

    time.sleep(2.0)
    later = downloads.read_job(job_id)
    check("download keeps transferring after the app is gone",
          (later.get("downloaded") or 0) > before + 1024 * 1024,
          f"{before / 1048576:.1f} MB → {(later.get('downloaded') or 0) / 1048576:.1f} MB "
          f"({later.get('percent')}%, {later.get('speed_mbps')} MB/s)")

    finished = wait_for(lambda: (downloads.read_job(job_id) or {}).get("state") in
                        ("installed", "error", "cancelled"), 240)
    final = downloads.read_job(job_id)
    check("download completes to 'installed' with nobody watching",
          final.get("state") == "installed", f"{final.get('state')} · {final.get('error') or 'ok'}")
    check("the finished file is registered in the library",
          bool(ModelRegistry(config.MODELS_DIR).find(final.get("key", ""))),
          final.get("key", ""))
    path = Path(final.get("path", ""))
    check("the file on disk is the full size", path.exists() and path.stat().st_size == SIZE,
          f"{path.stat().st_size if path.exists() else 0} bytes")
    cleanup_model()

    # ─────────────────────────────────────────────────────────────── part 2
    print("\n[2] a stopped download resumes from its .part file after a restart")
    for j in downloads.all_jobs():
        if j.get("key", "").endswith(FILE):
            downloads.remove(j["job_id"])
    proc2, job2 = start_fake_app()
    wait_for(lambda: (downloads.read_job(job2) or {}).get("percent", 0) >= 18, 90)
    os.kill(proc2.pid, signal.SIGKILL)
    proc2.wait(timeout=10)
    res = downloads.cancel(job2)
    check("stopping a download is possible while the app is closed", res.get("ok") is True, str(res))
    stopped = wait_for(lambda: (downloads.read_job(job2) or {}).get("state") in ("cancelled", "interrupted"), 40)
    job = downloads.read_job(job2)
    part = part_of(job)
    check("state becomes 'cancelled' and the partial file is kept",
          job.get("state") == "cancelled" and part.exists(),
          f"{job.get('state')} · .part {part.stat().st_size / 1048576 if part.exists() else 0:.1f} MB "
          f"({job.get('percent')}%)")

    # a completely fresh app instance — exactly what happens on the next launch
    api = Api()
    listed = api.downloads_list()
    resumed_row = next((j for j in listed["jobs"] if j["job_id"] == job2), None)
    check("the new app session still sees the stopped download",
          bool(resumed_row) and resumed_row["state"] == "cancelled",
          f"{resumed_row['state']} at {resumed_row['percent']}%" if resumed_row else "missing")
    retry = api.downloads_retry(job2)
    check("Resume is accepted after the restart", retry.get("ok") is True, str(retry.get("error", "ok")))

    started_from = {}
    def first_after_resume():
        j = downloads.read_job(job2) or {}
        if j.get("state") == "downloading" and (j.get("downloaded") or 0) > 0:
            started_from.update(j)
            return True
        return False
    wait_for(first_after_resume, 60, 0.2)
    check("the resumed download starts from the existing .part (not from zero)",
          (started_from.get("downloaded") or 0) >= 20 * 1024 * 1024,
          f"first progress after Resume: {(started_from.get('downloaded') or 0) / 1048576:.1f} MB "
          f"({started_from.get('percent')}%)")

    wait_for(lambda: (downloads.read_job(job2) or {}).get("state") in ("installed", "error"), 240)
    final2 = downloads.read_job(job2)
    check("the resumed download finishes as 'installed'", final2.get("state") == "installed",
          f"{final2.get('state')} · {final2.get('error') or 'ok'}")
    check("resumed file has the full size and no .part left",
          Path(final2.get("path", "")).stat().st_size == SIZE and not part_of(final2).exists(),
          f"{Path(final2.get('path', '')).stat().st_size} bytes")
    check("resumed model is in the library",
          bool(ModelRegistry(config.MODELS_DIR).find(final2.get("key", ""))), final2.get("key", ""))
    api.downloads.stop()

    # leave the machine clean
    cleanup_model()
    for j in downloads.all_jobs():
        if j.get("key", "").endswith(FILE):
            downloads.remove(j["job_id"])

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [(n, d) for n, ok, d in RESULTS if not ok]
    print("\n" + "=" * 66)
    print(f"JMAK HF download persistence test: {passed}/{len(RESULTS)} checks passed")
    for n, d in failed:
        print(f"  · FAILED: {n} — {d}")
    print("=" * 66)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
