"""Durable downloads — model downloads that outlive the app window.

Each download is described by a small JSON file in
``<data>/downloads/jobs/<job_id>.json`` and is executed by its **own detached
process** (``app/download_worker.py``).  Closing JMAK HF therefore never stops a
download: the worker keeps running, keeps updating its job file, and when the
app is opened again the Downloads section simply re-attaches to whatever is
still running.

The worker calls the very same ``hub.download_model()`` that the app used
before, so the actual downloading / .part resume / verification logic is
untouched.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import config
from .config import DATA_DIR, LOGS_DIR, ensure_dirs

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOWNLOADS_DIR = DATA_DIR / "downloads"
JOBS_DIR = DOWNLOADS_DIR / "jobs"

ACTIVE_STATES = ("queued", "starting", "downloading")
FINAL_STATES = ("installed", "error", "cancelled", "interrupted")
MAX_CONCURRENT = 3

_MEM_LOCK = threading.RLock()
_SPAWN_LOCK = threading.Lock()
_TLS = threading.local()


def _jobs_dir() -> Path:
    ensure_dirs()
    try:
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return JOBS_DIR


# ------------------------------------------------------------------- locking
@contextmanager
def _cross_process_lock():
    """Tiny re-entrant spin-lock shared by the app and its worker processes."""
    depth = getattr(_TLS, "depth", 0)
    if depth:                                   # already held by this thread
        _TLS.depth = depth + 1
        try:
            yield
        finally:
            _TLS.depth = depth
        return
    lock = _jobs_dir() / ".lock"
    got = False
    for _ in range(300):
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            got = True
            break
        except FileExistsError:
            try:                                    # stale lock from a crashed process
                if time.time() - lock.stat().st_mtime > 8:
                    lock.unlink()
                    continue
            except Exception:
                pass
            time.sleep(0.01)
        except Exception:
            break
    _TLS.depth = 1
    try:
        yield
    finally:
        _TLS.depth = 0
        if got:
            try:
                lock.unlink()
            except Exception:
                pass


# ---------------------------------------------------------------- job storage
def _safe_id(job_id: str) -> str:
    return "".join(c for c in str(job_id) if c.isalnum() or c in "-_")[:48]


def job_file(job_id: str) -> Path:
    return _jobs_dir() / f"{_safe_id(job_id)}.json"


def cancel_file(job_id: str) -> Path:
    return _jobs_dir() / f"{_safe_id(job_id)}.cancel"


def read_job(job_id: str) -> Optional[Dict[str, Any]]:
    try:
        p = job_file(job_id)
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None


def _write_job_unlocked(job: Dict[str, Any]) -> None:
    p = job_file(job["job_id"])
    tmp = p.with_name(f"{p.stem}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(job), encoding="utf-8")
        tmp.replace(p)
    except Exception:
        try:
            tmp.unlink()
        except Exception:
            pass


def write_job(job: Dict[str, Any]) -> Dict[str, Any]:
    with _MEM_LOCK, _cross_process_lock():
        _write_job_unlocked(job)
    return job


def update_job(job_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    """Merge `fields` into the stored job file (never loses the other keys)."""
    with _MEM_LOCK, _cross_process_lock():
        job = read_job(job_id)
        if not job:
            return None
        job.update(fields)
        job["updated"] = time.time()
        _write_job_unlocked(job)
        return job


def all_jobs() -> List[Dict[str, Any]]:
    jobs: List[Dict[str, Any]] = []
    try:
        for f in _jobs_dir().glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(data, dict) and data.get("job_id"):
                jobs.append(data)
    except Exception:
        pass
    jobs.sort(key=lambda j: (j.get("created") or 0), reverse=True)
    return jobs


# ------------------------------------------------------------------ processes
def part_lock_path(models_dir: Any, key: str) -> Path:
    """Path of the `*.lock` guard that marks a destination as being written."""
    dest = Path(str(models_dir), *str(key).split("/"))
    return dest.with_name(dest.name + ".lock")


def claim_part_lock(path: Path) -> bool:
    """Take the exclusive claim on a destination file.

    Returns False when another *live* process is already downloading into the
    same file (which would corrupt it).  Stale locks left by a crashed process
    are cleaned up automatically.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    for _ in range(3):
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, str(os.getpid()).encode())
            finally:
                os.close(fd)
            return True
        except FileExistsError:
            try:
                owner = int(path.read_text(encoding="utf-8").strip() or 0)
            except Exception:
                owner = 0
            if owner and owner != os.getpid() and pid_alive(owner):
                return False                       # a real, live writer owns it
            try:
                path.unlink()                      # stale claim → take it over
            except Exception:
                return False
        except Exception:
            return True                            # never block on a lock hiccup
    return False


def release_part_lock(path: Path) -> None:
    try:
        if path.exists() and path.read_text(encoding="utf-8").strip() == str(os.getpid()):
            path.unlink()
    except Exception:
        pass


def pid_alive(pid: Any) -> bool:
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    try:
        import psutil  # type: ignore
        try:
            p = psutil.Process(pid)
            return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
        except Exception:
            return False
    except Exception:
        pass
    if os.name == "nt":                                   # pragma: no cover
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not h:
                return False
            ctypes.windll.kernel32.CloseHandle(h)
            return True
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _spawn_kwargs() -> Dict[str, Any]:
    """Make the child survive the app being closed on every platform."""
    kw: Dict[str, Any] = {}
    if os.name == "nt":                                   # pragma: no cover
        flags = 0
        for name in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
            flags |= int(getattr(subprocess, name, 0) or 0)
        kw["creationflags"] = flags
    else:
        kw["start_new_session"] = True                    # own session / process group
    return kw


def spawn(job: Dict[str, Any]) -> Dict[str, Any]:
    """Start the detached worker process for one job."""
    job_id = job["job_id"]
    try:
        cancel_file(job_id).unlink()
    except Exception:
        pass
    log_path = LOGS_DIR / "downloads.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    env = os.environ.copy()
    env["JMAKHF_HOME"] = str(config.DATA_DIR)
    env["PYTHONUNBUFFERED"] = "1"
    cmd = [sys.executable, "-m", "app.download_worker", job_id]
    with open(log_path, "ab") as log:
        log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] spawn {' '.join(cmd)}\n".encode())
        log.flush()
        proc = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), env=env,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                close_fds=True, **_spawn_kwargs())
    # always "starting": the job was already claimed by promote_queued, and
    # writing the old state back would let the supervisor spawn a second worker
    update_job(job_id, pid=proc.pid, state="starting", started=time.time(), pid_ts=time.time())
    return read_job(job_id) or job


# ---------------------------------------------------------------------- API
def start_job(repo_id: str, filename: str, models_dir: Path | str,
              expected_size: int = 0) -> Dict[str, Any]:
    """Create a job record and start it (or queue it when too many are running)."""
    repo_id = str(repo_id or "").strip().strip("/")
    filename = str(filename or "").strip()
    if not repo_id or not filename:
        raise ValueError("repo_id and filename are required")

    # already queued / running for this exact file?  Then just return that job.
    from .hub import safe_dir_name                     # same folder hub uses
    key = f"{safe_dir_name(repo_id)}/{filename.split('/')[-1]}"
    for j in all_jobs():
        if j.get("key") == key and j.get("state") in ACTIVE_STATES and pid_alive(j.get("pid")):
            return j

    now = time.time()
    job = {
        "job_id": uuid.uuid4().hex[:12],
        "repo_id": repo_id,
        "filename": filename,
        "key": key,
        "name": filename.split("/")[-1],
        "models_dir": str(models_dir),
        "expected_size": int(expected_size or 0),
        "state": "queued",
        "downloaded": 0,
        "total": int(expected_size or 0),
        "percent": 0.0,
        "speed_mbps": 0.0,
        "eta": 0,
        "error": "",
        "path": "",
        "size_bytes": 0,
        "avg_mbps": 0.0,
        "created": now,
        "updated": now,
        "started": 0.0,
        "finished": 0.0,
        "pid": 0,
        "notified": False,
    }
    write_job(job)
    promote_queued()
    return read_job(job["job_id"]) or job


def running_jobs() -> List[Dict[str, Any]]:
    return [j for j in all_jobs()
            if j.get("state") in ("starting", "downloading") and pid_alive(j.get("pid"))]


def promote_queued() -> List[Dict[str, Any]]:
    """Start queued jobs while there is a free slot — exactly once per job."""
    started: List[Dict[str, Any]] = []
    try:
        with _SPAWN_LOCK, _cross_process_lock():
            busy = len(running_jobs())
            queued = [j for j in all_jobs() if j.get("state") == "queued"]
            queued.sort(key=lambda j: j.get("created") or 0)
            for job in queued:
                if busy >= MAX_CONCURRENT:
                    break
                fresh = read_job(job["job_id"])        # re-check under the lock
                if not fresh or fresh.get("state") != "queued":
                    continue
                # claim it *before* the process exists so nobody can spawn a twin
                update_job(fresh["job_id"], state="starting", started=time.time(), error="")
                started.append(spawn(fresh))
                busy += 1
    except Exception:
        pass
    return started


def cancel(job_id: str) -> Dict[str, Any]:
    job = read_job(job_id)
    if not job:
        return {"ok": False, "error": "download not found"}
    if job.get("state") == "queued":
        update_job(job_id, state="cancelled", finished=time.time(),
                   error="Cancelled — press Resume to continue")
        return {"ok": True, "state": "cancelled"}
    try:
        cancel_file(job_id).write_text(str(time.time()), encoding="utf-8")
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    update_job(job_id, cancelling=True)
    return {"ok": True, "state": job.get("state")}


def retry(job_id: str) -> Dict[str, Any]:
    """Resume an interrupted / cancelled / failed download (reuses the .part file)."""
    job = read_job(job_id)
    if not job:
        return {"ok": False, "error": "download not found"}
    if job.get("state") in ("starting", "downloading") and pid_alive(job.get("pid")):
        return {"ok": True, "job": job, "already": True}
    try:
        cancel_file(job_id).unlink()
    except Exception:
        pass
    job = update_job(job_id, state="queued", error="", cancelling=False,
                     pid=0, finished=0.0, notified=False) or job
    promote_queued()
    return {"ok": True, "job": read_job(job_id) or job}


def remove(job_id: str) -> Dict[str, Any]:
    """Forget a job (cancels it first if it is still running)."""
    job = read_job(job_id)
    if not job:
        return {"ok": False, "error": "download not found"}
    if job.get("state") in ("starting", "downloading") and pid_alive(job.get("pid")):
        cancel(job_id)
        for _ in range(40):
            time.sleep(0.1)
            fresh = read_job(job_id) or {}
            if fresh.get("state") not in ("starting", "downloading") or not pid_alive(fresh.get("pid")):
                break
    for p in (job_file(job_id), cancel_file(job_id)):
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass
    return {"ok": True}


def clear_finished() -> Dict[str, Any]:
    n = 0
    for j in all_jobs():
        if j.get("state") in ("installed", "error", "cancelled", "interrupted"):
            if remove(j["job_id"]).get("ok"):
                n += 1
    return {"ok": True, "removed": n}


def reconcile() -> None:
    """Mark jobs whose worker vanished (crash / kill) as interrupted."""
    now = time.time()
    for j in all_jobs():
        state = j.get("state")
        if state not in ("starting", "downloading"):
            continue
        if pid_alive(j.get("pid")):
            continue
        # give a freshly spawned worker a moment to register itself
        if now - float(j.get("updated") or now) < 2.5:
            continue
        if cancel_file(j["job_id"]).exists() or j.get("cancelling"):
            update_job(j["job_id"], state="cancelled", finished=now, cancelling=False,
                       error="Cancelled — press Resume to continue")
        else:
            update_job(j["job_id"], state="interrupted", finished=now,
                       error="Download stopped unexpectedly — press Resume to continue")


def list_jobs() -> List[Dict[str, Any]]:
    """Everything the Downloads section needs, newest first, active ones on top."""
    reconcile()
    out: List[Dict[str, Any]] = []
    for j in all_jobs():
        job = dict(j)
        job["alive"] = pid_alive(j.get("pid")) if j.get("state") in ACTIVE_STATES else False
        job["active"] = j.get("state") in ACTIVE_STATES
        out.append(job)
    out.sort(key=lambda j: (0 if j.get("active") else 1, -(j.get("created") or 0)))
    return out


# ------------------------------------------------------- progress → UI bridge
class DownloadSupervisor:
    """Watches the job files and forwards progress to the window.

    Nothing here blocks a download: the worker process is independent.  The
    supervisor only exists so the *UI* sees live progress while the app is
    open (and re-attaches to jobs that were started before a restart).
    """

    def __init__(self, push: Callable[[str, Dict[str, Any]], None], interval: float = 0.35):
        self.push = push
        self.interval = interval
        self._stop = threading.Event()
        self._seen: Dict[str, Dict[str, Any]] = {}
        self._last_push: Dict[str, float] = {}
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="jmak-downloads",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        first = True
        while not self._stop.wait(self.interval):
            try:
                self.tick(initial=first)
            except Exception:
                pass
            first = False

    # -- internals
    def _kill_stuck_cancels(self) -> None:
        """A worker that ignored its cancel flag for 10s is force-stopped so it
        can never keep writing into a file that was resumed by someone else."""
        try:
            for job in all_jobs():
                if not job.get("active"):
                    continue
                flag = cancel_file(job["job_id"])
                if not flag.exists():
                    continue
                try:
                    if time.time() - flag.stat().st_mtime < 10:
                        continue
                except Exception:
                    continue
                pid = job.get("pid")
                if pid_alive(pid):
                    try:
                        import psutil  # type: ignore
                        psutil.Process(int(pid)).kill()
                    except Exception:
                        pass
        except Exception:
            pass

    def tick(self, initial: bool = False) -> None:
        self._kill_stuck_cancels()
        reconcile()
        promote_queued()
        now = time.time()
        for job in all_jobs():
            jid = job["job_id"]
            state = job.get("state") or ""
            percent = round(float(job.get("percent") or 0), 1)
            downloaded = int(job.get("downloaded") or 0)
            snap = {"state": state, "percent": percent, "downloaded": downloaded}
            prev = self._seen.get(jid)
            # An unchanged snapshot is NEVER re-sent.  Before this check a
            # finished / failed / cancelled job (whose snapshot never changes
            # again) was pushed on every tick — one notification every 0.35 s,
            # i.e. an endless stream of duplicate pop-ups for a single download.
            if prev == snap:
                continue
            if state == "downloading" and not initial:
                last = self._last_push.get(jid, 0.0)
                if now - last < 0.2 and prev and prev.get("state") == state:
                    continue
            self._seen[jid] = snap
            self._last_push[jid] = now
            # A final state is announced (toast) at most once per job, and that
            # fact is stored in the job file so re-opening the app does not
            # repeat the notification.  retry() clears it again.
            notify = True
            if state in FINAL_STATES:
                if job.get("notified"):
                    notify = False
                else:
                    try:
                        update_job(jid, notified=True)
                    except Exception:
                        pass
            payload = {
                "job_id": jid,
                "repo_id": job.get("repo_id", ""),
                "filename": job.get("name") or job.get("filename", ""),
                "state": state,
                "downloaded": downloaded,
                "total": int(job.get("total") or job.get("expected_size") or 0),
                "percent": percent,
                "speed_mbps": float(job.get("speed_mbps") or 0.0),
                "eta": int(job.get("eta") or 0),
                "key": job.get("key", ""),
                "size_bytes": int(job.get("size_bytes") or 0),
                "avg_mbps": float(job.get("avg_mbps") or 0.0),
                "error": job.get("error", ""),
                "resumable": state in ("cancelled", "interrupted", "error"),
                "notify": notify,
            }
            try:
                self.push("onDownload", payload)
            except Exception:
                pass
