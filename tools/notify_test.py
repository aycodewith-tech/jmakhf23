"""Reproduce / verify the download-notification behaviour.

Runs the REAL DownloadSupervisor against a throw-away data dir and counts how
many events the window would receive for one finished / failed / cancelled job.

Before the fix a terminal job was re-pushed on every 0.35 s tick, i.e. hundreds
of duplicate notifications for a single download.  After the fix every state
change is pushed exactly once and the toast flag fires exactly once.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="jmakhf-notify-"))
os.environ["JMAKHF_HOME"] = str(TMP)
sys.path.insert(0, str(ROOT))

from app import downloads  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def new_job(job_id: str, state: str, **extra) -> dict:
    job = {
        "job_id": job_id, "repo_id": "org/repo", "filename": "m.gguf", "key": "k/" + job_id,
        "name": "m.gguf", "models_dir": str(TMP / "models"), "expected_size": 100,
        "state": state, "downloaded": 0, "total": 100, "percent": 0.0, "speed_mbps": 0.0,
        "eta": 0, "error": "", "path": "", "size_bytes": 0, "avg_mbps": 0.0,
        "created": time.time(), "updated": time.time(), "started": 0.0,
        "finished": 0.0, "pid": 0,
    }
    job.update(extra)
    downloads.write_job(job)
    return job


def collect(sup, ticks: int, tick_sleep: float = 0.0) -> list:
    evs = []
    sup.push = lambda fn, payload: evs.append(dict(payload))
    for _ in range(ticks):
        sup.tick()
        if tick_sleep:
            time.sleep(tick_sleep)
    return evs


def main() -> int:
    print("== 1. finished download (state=installed) ==")
    sup = downloads.DownloadSupervisor(lambda *a: None)
    new_job("job_ok", "installed", percent=100.0, downloaded=100, size_bytes=100,
            finished=time.time(), path=str(TMP / "models" / "x.gguf"))
    evs = collect(sup, 20)
    ok_push = [e for e in evs if e["job_id"] == "job_ok"]
    toasts = [e for e in ok_push if e.get("notify", True)]
    check("installed job is pushed at most once in 20 ticks", len(ok_push) == 1,
          f"{len(ok_push)} pushes")
    check("installed job raises exactly one toast flag", len(toasts) == 1, f"{len(toasts)}")

    print("== 2. failed download (state=error) ==")
    sup2 = downloads.DownloadSupervisor(lambda *a: None)
    new_job("job_bad", "error", percent=63.0, downloaded=63, finished=time.time(),
            error="Network error: connection broken")
    evs = collect(sup2, 20)
    bad = [e for e in evs if e["job_id"] == "job_bad"]
    toasts = [e for e in bad if e.get("notify", True)]
    check("failed job is pushed at most once in 20 ticks", len(bad) == 1, f"{len(bad)} pushes")
    check("failed job raises exactly one toast flag", len(toasts) == 1, f"{len(toasts)}")
    check("failure reason is still delivered", bool(bad and "Network error" in bad[0]["error"]),
          bad[0]["error"] if bad else "no payload")

    print("== 3. cancelled download ==")
    sup3 = downloads.DownloadSupervisor(lambda *a: None)
    new_job("job_c", "cancelled", percent=12.0, downloaded=12,
            error="Cancelled — press Resume to continue", finished=time.time())
    evs = collect(sup3, 20)
    c = [e for e in evs if e["job_id"] == "job_c"]
    check("cancelled job is pushed at most once", len(c) == 1, f"{len(c)} pushes")
    check("cancelled job is resumable", bool(c and c[0].get("resumable")), str(c[:1]))

    print("== 4. app restarted: same terminal job must not toast again ==")
    sup4 = downloads.DownloadSupervisor(lambda *a: None)
    evs = collect(sup4, 20)
    again = [e for e in evs if e["job_id"] == "job_ok"]
    check("re-opened app re-attaches (row still updated once)", len(again) == 1,
          f"{len(again)}")
    check("re-opened app does NOT toast the old finished job again",
          all(e.get("notify") is False for e in again), str(again[:1]))

    print("== 5. resume → finish must toast again (once) ==")
    sup5 = downloads.DownloadSupervisor(lambda *a: None)
    collect(sup5, 1)                                    # baseline: sees terminal states
    downloads.update_job("job_c", state="queued", notified=False, error="", pid=0)
    for i in range(4):                                   # pretend it downloads again
        downloads.update_job("job_c", state="downloading", downloaded=10 * i, percent=i * 10.0)
        sup5.tick()
        time.sleep(0.25)
    downloads.update_job("job_c", state="installed", percent=100.0, downloaded=100,
                         notified=False)
    evs = collect(sup5, 15, 0.25)
    fin = [e for e in evs if e["job_id"] == "job_c"]
    toasts = [e for e in fin if e.get("notify", True)]
    check("resumed job pushes its progress changes", len(fin) >= 1, f"{len(fin)}")
    check("resumed job toasts exactly once when it finishes", len(toasts) == 1,
          f"{len(toasts)}")

    print("== 6. retry() resets the notification flag ==")
    downloads.update_job("job_bad", notified=True)
    real_promote = downloads.promote_queued
    downloads.promote_queued = lambda: []          # never spawn a real worker here
    try:
        downloads.retry("job_bad")
    finally:
        downloads.promote_queued = real_promote
    fresh = downloads.read_job("job_bad") or {}
    check("retry clears notified", fresh.get("notified") is False, str(fresh.get("notified")))
    check("retry queues the job again", fresh.get("state") == "queued", str(fresh.get("state")))

    print("== 7. live progress still flows (one push per change) ==")
    sup6 = downloads.DownloadSupervisor(lambda *a: None)
    new_job("job_live", "downloading", downloaded=10, percent=10.0, pid=os.getpid())
    evs = collect(sup6, 10, 0.22)
    live = [e for e in evs if e["job_id"] == "job_live"]
    check("unchanged progress is not re-pushed", len(live) == 1, f"{len(live)}")
    downloads.update_job("job_live", downloaded=40, percent=40.0)
    evs2 = collect(sup6, 10, 0.22)
    live2 = [e for e in evs2 if e["job_id"] == "job_live"]
    check("changed progress is pushed once", len(live2) == 1, f"{len(live2)}")
    check("progress value is correct", bool(live2 and live2[0]["downloaded"] == 40),
          str(live2[:1]))

    print(f"\n== RESULT: {PASS} passed, {FAIL} failed ==")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(code)
