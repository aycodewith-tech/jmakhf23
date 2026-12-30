"""Detached download worker for JMAK HF.

Started as ``python -m app.download_worker <job_id>`` in its **own session /
process group** (see ``app.downloads.spawn``) so that closing the app window —
or quitting the app entirely — does not stop a model download.  The worker
keeps writing progress into the job file, and when it finishes it registers the
model in the library exactly like the app used to do in-process.

It re-uses ``hub.download_model()`` unchanged: same HTTP streaming, same .part
resume, same checks.  Nothing about the download logic itself lives here.
"""
from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _log_path() -> Path:
    from app.config import LOGS_DIR
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return LOGS_DIR / "downloads.log"


def log(msg: str) -> None:
    try:
        with open(_log_path(), "a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [worker {os.getpid()}] {msg}\n")
    except Exception:
        pass


def run(job_id: str) -> int:
    from app import config, downloads, hub
    from app.registry import ModelRegistry, quant_of

    job = downloads.read_job(job_id)
    if not job:
        log(f"job {job_id} not found")
        return 2

    repo_id = job.get("repo_id", "")
    filename = job.get("filename", "")
    models_dir = Path(job.get("models_dir") or config.MODELS_DIR)
    expected = int(job.get("expected_size") or 0)

    cancel = threading.Event()
    done = threading.Event()

    def watch_cancel() -> None:
        flag = downloads.cancel_file(job_id)
        while not done.is_set():
            if flag.exists():
                cancel.set()
                log(f"{job_id}: cancel requested")
                return
            time.sleep(0.2)

    threading.Thread(target=watch_cancel, daemon=True).start()

    # one live writer per destination file – two workers appending to the same
    # .part would corrupt the model
    lock_path = downloads.part_lock_path(models_dir, job.get("key") or "")
    if not downloads.claim_part_lock(lock_path):
        msg = "Another download of this exact file is already running"
        downloads.update_job(job_id, state="error", error=msg, finished=time.time(),
                             pid=0, cancelling=False)
        log(f"{job_id}: {msg} — aborting")
        return 0

    started = time.time()
    downloads.update_job(job_id, state="downloading", pid=os.getpid(), started=started,
                         error="", cancelling=False, downloaded=0, percent=0.0)
    log(f"{job_id}: start {repo_id} :: {filename} -> {models_dir}")

    def on_progress(info: dict) -> None:
        if info.get("state") == "downloading":
            downloads.update_job(
                job_id,
                state="downloading",
                downloaded=int(info.get("downloaded") or 0),
                total=int(info.get("total") or expected or 0),
                percent=float(info.get("percent") or 0.0),
                speed_mbps=float(info.get("speed_mbps") or 0.0),
                eta=int(info.get("eta") or 0),
                resumed=bool(info.get("resumed")),
            )

    result: dict = {}
    try:
        result = hub.download_model(
            repo_id, filename, models_dir,
            progress_cb=on_progress, cancel=cancel,
            expected_size=expected)
    except Exception as exc:                                    # pragma: no cover
        result = {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"}
        log(f"{job_id}: exception {traceback.format_exc()}")

    done.set()
    finished = time.time()

    try:
        if result.get("ok"):
            # a file that is bigger than the one HuggingFace advertises can only
            # come from a leftover partial download → refuse to install it
            try:
                got_size = int(result.get("size_bytes") or Path(result["path"]).stat().st_size)
            except Exception:
                got_size = 0
            if expected and got_size and abs(got_size - expected) > 4096:
                try:
                    Path(result["path"]).unlink()
                except Exception:
                    pass
                downloads.update_job(
                    job_id, state="error", finished=finished, pid=0, cancelling=False,
                    speed_mbps=0.0, eta=0, downloaded=0, percent=0.0,
                    error=(f"Downloaded file was {got_size / 1048576:.1f} MB but HuggingFace "
                           f"lists {expected / 1048576:.1f} MB — it was discarded. Press "
                           f"Retry to download it again."))
                log(f"{job_id}: size mismatch {got_size} != {expected} — file discarded")
                return 0
        if result.get("ok"):
            p = Path(result["path"])
            try:
                key = str(p.relative_to(models_dir)).replace(os.sep, "/")
            except Exception:
                key = f"{p.parent.name}/{p.name}"
            size = int(result.get("size_bytes") or 0)
            try:
                reg = ModelRegistry(models_dir)
                reg.remember(
                    key,
                    name=ModelRegistry._pretty_name(p.name),
                    repo_id=repo_id,
                    source_url=f"{config.HF_HOST}/{repo_id}/blob/main/{filename}",
                    quant=quant_of(p.name),
                    size_bytes=size)
            except Exception:
                log(f"{job_id}: registry update failed\n{traceback.format_exc()}")
            if not size:
                try:
                    size = p.stat().st_size
                except Exception:
                    pass
            downloads.update_job(
                job_id, state="installed", key=key, path=str(p),
                size_bytes=size, downloaded=size, total=size, percent=100.0,
                avg_mbps=float(result.get("avg_mbps") or 0.0), speed_mbps=0.0, eta=0,
                error="", finished=finished, pid=0, cancelling=False)
            log(f"{job_id}: installed {key} ({size / 1024 ** 2:.1f} MB) "
                f"avg {result.get('avg_mbps', 0)} MB/s")
        elif result.get("cancelled"):
            downloads.update_job(
                job_id, state="cancelled", finished=finished, pid=0, cancelling=False,
                speed_mbps=0.0, eta=0,
                error="Cancelled — press Resume to continue")
            log(f"{job_id}: cancelled (partial file kept for resume)")
        else:
            downloads.update_job(
                job_id, state="error", finished=finished, pid=0, cancelling=False,
                speed_mbps=0.0, eta=0,
                error=result.get("error") or "download failed")
            log(f"{job_id}: error {result.get('error')}")
    except Exception:
        log(f"{job_id}: finalize failed\n{traceback.format_exc()}")
        return 1
    finally:
        downloads.release_part_lock(lock_path)
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python -m app.download_worker <job_id>")
        return 2
    try:
        return run(sys.argv[1])
    except Exception:
        log("fatal:\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
