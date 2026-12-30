"""The API surface exposed to the pywebview front-end.

Every public method here is callable from JavaScript as `pywebview.api.<name>()`.
Long running work (downloads, generation, model loading) always happens on a
worker thread so the window never freezes; progress is pushed back to the UI
through `window.JMAK.on*(...)` callbacks.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import attachments, config, downloads, hardware, hub
from .chats import ChatStore
from .config import APP_NAME, APP_VERSION, DATA_DIR, MODELS_DIR, ensure_dirs
from .engine import Engine, engine_available
from .registry import ModelRegistry, quant_of
from .settings import THEMES, settings

CHAT_FORMATS = [
    "auto", "chatml", "llama-2", "llama-3", "gemma", "mistral-instruct", "qwen",
    "zephyr", "openchat", "open-orca", "vicuna", "alpaca", "phi-3", "phi-4",
    "chatglm3", "baichuan-2", "solar", "deepseek", "internlm2", "minicpm",
]


class _TokenPusher:
    """Coalesces streamed tokens and flushes them to JS on a short interval."""

    def __init__(self, api: "Api", job_id: str, interval: float = 0.045):
        self.api = api
        self.job_id = job_id
        self.interval = interval
        self._buf: List[str] = []
        self._lock = threading.Lock()
        self._closed = False
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def add(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self._buf.append(text)

    def _run(self) -> None:
        while True:
            time.sleep(self.interval)
            with self._lock:
                if not self._buf:
                    if self._closed:
                        return
                    continue
                chunk = "".join(self._buf)
                self._buf = []
            self.api._push("onChatToken", {"job_id": self.job_id, "text": chunk})

    def close(self) -> None:
        with self._lock:
            self._closed = True

    def flush_and_close(self, timeout: float = 1.0) -> None:
        self.close()
        self._t.join(timeout=timeout)


class Api:
    def __init__(self) -> None:
        ensure_dirs()
        self.window = None
        self.registry = ModelRegistry(Path(settings.get("models_dir") or MODELS_DIR))
        self.engine = Engine()
        self.chats = ChatStore()
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self._jobs_lock = threading.Lock()
        self._started_at = time.time()
        self._log_lines: List[str] = []
        # Watches the persistent download job files and forwards progress to the
        # window.  Downloads themselves run in their own detached worker process,
        # so closing the app never stops them.
        self.downloads = downloads.DownloadSupervisor(self._push_download)
        self.downloads.start()

    # ------------------------------------------------------------------ infra
    def bind_window(self, window: Any) -> None:
        self.window = window

    def _push(self, fn: str, payload: Dict[str, Any]) -> None:
        if self.window is None:
            return
        try:
            js = f"window.JMAK && window.JMAK.{fn}({json.dumps(payload, ensure_ascii=False)})"
            self.window.evaluate_js(js)
        except Exception:
            pass

    def _push_download(self, fn: str, payload: Dict[str, Any]) -> None:
        # a detached worker updated the on-disk library while we were running:
        # re-read the index so My models shows provenance straight away
        try:
            if payload.get("state") == "installed":
                self.registry._load_index()
        except Exception:
            pass
        self._push(fn, payload)

    def _job(self, kind: str) -> Dict[str, Any]:
        jid = uuid.uuid4().hex[:10]
        job = {"id": jid, "kind": kind, "cancel": threading.Event(), "created": time.time()}
        with self._jobs_lock:
            self.jobs[jid] = job
        return job

    def _drop_job(self, jid: str) -> None:
        with self._jobs_lock:
            self.jobs.pop(jid, None)

    def _get_job(self, jid: str) -> Optional[Dict[str, Any]]:
        with self._jobs_lock:
            return self.jobs.get(jid)

    # -------------------------------------------------------------- bootstrap
    def bootstrap(self) -> Dict[str, Any]:
        """Single call on startup – everything the UI needs to paint itself."""
        s = settings.data
        models = self._all_models()
        engine_stat = self.engine.status()
        return {
            "ok": True,
            "app": {"name": APP_NAME, "version": APP_VERSION,
                    "tagline": config.APP_TAGLINE, "data_dir": str(DATA_DIR),
                    "models_dir": str(self.registry.models_dir),
                    "platform": platform.system(), "python": sys.version.split()[0]},
            "settings": s,
            "themes": THEMES,
            "chat_formats": CHAT_FORMATS,
            "system": hardware.summary(),
            "models": models,
            "chats": self.chats.list(),
            "engine": engine_stat,
            "online": hub.online(),
        }

    # ---------------------------------------------------------------- settings
    def settings_get(self) -> Dict[str, Any]:
        return settings.data

    def settings_update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(patch, dict):
            return {"ok": False, "error": "invalid patch"}
        new = settings.update(patch)
        if "models_dir" in patch:
            p = Path(new.get("models_dir") or MODELS_DIR).expanduser()
            try:
                p.mkdir(parents=True, exist_ok=True)
                self.registry.set_models_dir(p)
            except Exception as exc:
                return {"ok": False, "error": f"Cannot use that folder: {exc}", "settings": new}
        return {"ok": True, "settings": new}

    def settings_reset(self) -> Dict[str, Any]:
        return {"ok": True, "settings": settings.reset()}

    def theme_set(self, name: str) -> Dict[str, Any]:
        if name not in THEMES:
            return {"ok": False, "error": f"unknown theme '{name}'"}
        settings.set("theme", name)
        return {"ok": True, "theme": name}

    def apply_hardware_defaults(self) -> Dict[str, Any]:
        d = hardware.defaults_for_hardware()
        params = settings.set_model_params(d, None)
        return {"ok": True, "applied": d, "params": params}

    # ----------------------------------------------------------- model params
    def model_params_get(self, model_key: str = "") -> Dict[str, Any]:
        return {"ok": True, "params": settings.model_params(model_key or None),
                "defaults": settings.model_params(None)}

    def model_params_set(self, patch: Dict[str, Any], model_key: str = "") -> Dict[str, Any]:
        params = settings.set_model_params(patch or {}, model_key or None)
        # live-apply sampling params to the running model if it matches
        info = {"ok": True, "params": params, "reloaded": False}
        st = self.engine.status()
        if st["loaded"] and st["model"]:
            same = (st["model"].get("key") == model_key) if model_key else True
            if same:
                self.engine.params = params
                need_reload = any(k in (patch or {}) for k in
                                  ("n_ctx", "n_batch", "n_ubatch", "n_threads",
                                   "n_gpu_layers", "flash_attn", "chat_format",
                                   "use_mmap", "use_mlock"))
                if need_reload:
                    res = self.engine.load(st["model"], params)
                    info["reloaded"] = bool(res.get("ok"))
                    info["load"] = res
        return info

    def model_params_reset(self, model_key: str = "") -> Dict[str, Any]:
        return {"ok": True, "params": settings.reset_model_params(model_key or None)}

    # ----------------------------------------------------------------- models
    def _all_models(self) -> List[Dict[str, Any]]:
        models = self.registry.scan()
        active = settings.get("active_model") or ""
        for m in models:
            m["active"] = (m["key"] == active)
        return models

    def models_list(self) -> Dict[str, Any]:
        st = self.engine.status()
        loaded_key = (st.get("model") or {}).get("key", "")
        models = self._all_models()
        for m in models:
            m["loaded"] = bool(loaded_key and m["key"] == loaded_key and st["loaded"])
        return {"ok": True, "models": models, "active_model": settings.get("active_model") or "",
                "loaded": loaded_key, "models_dir": str(self.registry.models_dir)}

    def models_remove(self, key: str) -> Dict[str, Any]:
        st = self.engine.status()
        if st["loaded"] and (st["model"] or {}).get("key") == key:
            self.engine.unload()
        res = self.registry.remove(key)
        if res.get("ok") and settings.get("active_model") == key:
            settings.set("active_model", "")
        return res

    def models_favorite(self, key: str) -> Dict[str, Any]:
        return {"ok": True, "favorite": self.registry.toggle_favorite(key)}

    def models_import(self) -> Dict[str, Any]:
        """Let the user pick a .gguf file from anywhere on the disk (works offline)."""
        if self.window is None:
            return {"ok": False, "error": "no window"}
        try:
            import webview  # type: ignore
            picked = self.window.create_file_dialog(
                webview.FileDialog.OPEN if hasattr(webview, "FileDialog") else webview.OPEN,
                allow_multiple=False,
                file_types=("GGUF models (*.gguf)", "All files (*.*)"),
            )
        except Exception as exc:
            return {"ok": False, "error": f"file dialog failed: {exc}"}
        if not picked:
            return {"ok": False, "cancelled": True}
        src = Path(picked[0] if isinstance(picked, (list, tuple)) else picked)
        if not src.exists() or src.suffix.lower() != ".gguf":
            return {"ok": False, "error": "Please choose a .gguf file"}
        dest_dir = Path(self.registry.models_dir) / "_imported"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        try:
            job = self._job("import")
            if src.resolve() != dest.resolve():
                # copy with progress on a worker thread
                def work() -> None:
                    jid = job["id"]
                    total = src.stat().st_size
                    done = 0
                    t0 = time.time()
                    try:
                        with open(src, "rb") as rfh, open(dest, "wb") as wfh:
                            while True:
                                if job["cancel"].is_set():
                                    self._push("onImport", {"job_id": jid, "state": "cancelled"})
                                    self._drop_job(jid)
                                    return
                                buf = rfh.read(1024 * 1024 * 8)
                                if not buf:
                                    break
                                wfh.write(buf)
                                done += len(buf)
                                pct = (done / total * 100) if total else 0
                                spd = done / max(time.time() - t0, 0.001) / (1024 * 1024)
                                self._push("onImport", {
                                    "job_id": jid, "state": "copying", "percent": round(pct, 1),
                                    "copied": done, "total": total,
                                    "speed_mbps": round(spd, 1), "filename": src.name})
                        self.registry.remember(
                            f"_imported/{src.name}", name=self.registry._pretty_name(src.name),
                            repo_id="(imported)", source_url=str(src), imported=True)
                        self._push("onImport", {"job_id": jid, "state": "done", "percent": 100,
                                                "filename": src.name})
                    except Exception as exc:
                        self._push("onImport", {"job_id": jid, "state": "error",
                                                "error": str(exc)})
                    finally:
                        self._drop_job(jid)

                threading.Thread(target=work, daemon=True).start()
                return {"ok": True, "job_id": job["id"], "filename": src.name}
            return {"ok": True, "already": True, "filename": src.name}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def models_open_folder(self) -> Dict[str, Any]:
        path = str(self.registry.models_dir)
        try:
            if config.IS_MAC:
                subprocess.Popen(["open", path])
            elif config.IS_WIN:
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", path])
            return {"ok": True, "path": path}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "path": path}

    # ----------------------------------------------------------------- engine
    def engine_status(self) -> Dict[str, Any]:
        return self.engine.status()

    def engine_load(self, model_key: str) -> Dict[str, Any]:
        model = self.registry.find(model_key)
        if not model:
            return {"ok": False, "error": f"Model '{model_key}' is not installed"}
        params = settings.model_params(model_key)
        res = self.engine.load(model, params)
        if res.get("ok"):
            settings.set("active_model", model_key)
            self._push("onModelLoaded", {"model": model, "load_seconds": res.get("load_seconds"),
                                         "metadata": res.get("metadata", {}),
                                         "n_ctx": res.get("n_ctx", 0)})
        return res

    def engine_unload(self) -> Dict[str, Any]:
        return self.engine.unload()

    def engine_install(self) -> Dict[str, Any]:
        """Best-effort `pip install llama-cpp-python` for users who don't have it."""
        job = self._job("engine-install")

        def work() -> None:
            jid = job["id"]
            cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "llama-cpp-python"]
            self._push("onEngineInstall", {"job_id": jid, "state": "running",
                                           "command": " ".join(cmd)})
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, bufsize=1)
                tail: List[str] = []
                for line in proc.stdout:  # type: ignore[union-attr]
                    tail.append(line.rstrip())
                    tail = tail[-12:]
                    if job["cancel"].is_set():
                        proc.kill()
                        break
                    self._push("onEngineInstall", {"job_id": jid, "state": "running",
                                                   "line": line.rstrip()})
                proc.wait()
                ok = proc.returncode == 0
                self._push("onEngineInstall", {
                    "job_id": jid, "state": "done" if ok else "error",
                    "returncode": proc.returncode, "tail": "\n".join(tail),
                    "available": engine_available()})
            except Exception as exc:
                self._push("onEngineInstall", {"job_id": jid, "state": "error",
                                               "error": str(exc)})
            finally:
                self._drop_job(jid)

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "job_id": job["id"]}

    # ------------------------------------------------------------------ store
    def store_search(self, query: str = "", sort: str = "downloads", limit: int = 30,
                     gguf_only: bool = True) -> Dict[str, Any]:
        res = hub.search(query, sort=sort, limit=limit, gguf_only=gguf_only)
        installed = {m["key"] for m in self.registry.scan()}
        for r in res.get("results", []):
            r["in_library"] = any(k.startswith(r["repo_id"].replace("/", "__"))
                                  for k in installed)
        return res

    def store_files(self, repo_id: str) -> Dict[str, Any]:
        res = hub.list_files(repo_id)
        installed = self.registry.scan()
        for f in res.get("files", []):
            key = f"{hub.safe_dir_name(repo_id)}/{f['filename']}"
            hit = next((m for m in installed if m["key"] == key), None)
            f["installed"] = bool(hit)
            f["key"] = key
            f["too_big"] = False
            try:
                free_gb = shutil.disk_usage(os.path.expanduser("~")).free / (1024 ** 3)
                f["too_big"] = f["size_gb"] > free_gb
                f["free_gb"] = round(free_gb, 1)
            except Exception:
                pass
        return res

    def store_install(self, repo_id: str, filename: str, expected_size: int = 0) -> Dict[str, Any]:
        """Start a model download.

        The transfer runs in its own detached process (app/download_worker.py) so
        it keeps running after the app is closed.  Live progress still reaches the
        UI through the DownloadSupervisor, which pushes exactly the same
        `onDownload` events the old in-process download pushed.
        """
        try:
            job = downloads.start_job(repo_id, filename, Path(self.registry.models_dir),
                                      int(expected_size or 0))
        except Exception as exc:
            return {"ok": False, "error": str(exc),
                    "repo_id": repo_id, "filename": filename}
        return {"ok": True, "job_id": job["job_id"], "repo_id": repo_id,
                "filename": filename, "state": job.get("state", "queued")}

    # ---------------------------------------------------------------- downloads
    def downloads_list(self) -> Dict[str, Any]:
        """Every download (running, queued, finished) with live progress."""
        jobs = downloads.list_jobs()
        return {"ok": True, "jobs": jobs,
                "active": sum(1 for j in jobs if j.get("active")),
                "folder": str(self.registry.models_dir)}

    def downloads_cancel(self, job_id: str) -> Dict[str, Any]:
        return downloads.cancel(str(job_id or ""))

    def downloads_retry(self, job_id: str) -> Dict[str, Any]:
        return downloads.retry(str(job_id or ""))

    def downloads_remove(self, job_id: str) -> Dict[str, Any]:
        return downloads.remove(str(job_id or ""))

    def downloads_clear(self) -> Dict[str, Any]:
        return downloads.clear_finished()

    def downloads_open_folder(self) -> Dict[str, Any]:
        return self.models_open_folder()

    def job_cancel(self, job_id: str) -> Dict[str, Any]:
        job = self._get_job(job_id)
        if job:
            job["cancel"].set()
            return {"ok": True}
        # model downloads live in their own process – signal the worker instead
        if downloads.read_job(job_id):
            return downloads.cancel(job_id)
        return {"ok": False, "error": "job not found"}

    def store_online(self) -> Dict[str, Any]:
        return {"ok": True, "online": hub.online()}

    # ------------------------------------------------------------------ chats
    def chat_new(self, title: str = "New chat") -> Dict[str, Any]:
        chat = self.chats.create(title=title, model_key=settings.get("active_model") or "")
        return {"ok": True, "chat": chat, "chats": self.chats.list()}

    def chat_list(self) -> Dict[str, Any]:
        return {"ok": True, "chats": self.chats.list()}

    def chat_get(self, chat_id: str) -> Dict[str, Any]:
        chat = self.chats.get(chat_id)
        if not chat:
            return {"ok": False, "error": "chat not found"}
        return {"ok": True, "chat": chat}

    def chat_save(self, chat: Dict[str, Any]) -> Dict[str, Any]:
        return {"ok": True, "chat": self.chats.save(chat), "chats": self.chats.list()}

    def chat_delete(self, chat_id: str) -> Dict[str, Any]:
        res = self.chats.delete(chat_id)
        res["chats"] = self.chats.list()
        return res

    def chat_rename(self, chat_id: str, title: str) -> Dict[str, Any]:
        res = self.chats.rename(chat_id, title)
        res["chats"] = self.chats.list()
        return res

    def chat_pin(self, chat_id: str, pinned: bool = True) -> Dict[str, Any]:
        res = self.chats.pin(chat_id, pinned)
        res["chats"] = self.chats.list()
        return res

    def chat_export(self, chat_id: str) -> Dict[str, Any]:
        md = self.chats.export_markdown(chat_id)
        if not md:
            return {"ok": False, "error": "chat not found"}
        chat = self.chats.get(chat_id) or {}
        safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in chat.get("title", "chat"))[:40]
        try:
            if self.window is not None:
                import webview  # type: ignore
                dlg = webview.FileDialog.SAVE if hasattr(webview, "FileDialog") else webview.SAVE_DIALOG
                target = self.window.create_file_dialog(dlg, save_filename=f"{safe}.md")
                if not target:
                    return {"ok": False, "cancelled": True}
                p = Path(target if isinstance(target, str) else target[0])
                p.write_text(md, encoding="utf-8")
                return {"ok": True, "path": str(p)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": False, "error": "no window"}

    # ------------------------------------------------------------ attachments
    def attachments_pick(self) -> Dict[str, Any]:
        """Open the native file picker and attach the chosen files to the composer."""
        try:
            import webview  # type: ignore
        except Exception as exc:
            return {"ok": False, "error": f"file picker unavailable: {exc}", "attachments": []}
        if self.window is None:
            return {"ok": False, "error": "no window", "attachments": []}
        try:
            fd = getattr(webview, "FileDialog", None)
            dlg = fd.OPEN if fd is not None else webview.OPEN_DIALOG
        except Exception:
            dlg = webview.OPEN_DIALOG
        try:
            file_types = ("Documents (*.txt;*.md;*.pdf;*.docx;*.csv;*.json;*.log)",
                          "Code (*.py;*.js;*.ts;*.html;*.css;*.java;*.c;*.cpp;*.rs;*.go;*.sh)",
                          "All files (*.*)")
            try:
                picked = self.window.create_file_dialog(dlg, allow_multiple=True,
                                                        file_types=file_types)
            except TypeError:
                picked = self.window.create_file_dialog(dlg, allow_multiple=True)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "attachments": []}
        if not picked:
            return {"ok": True, "cancelled": True, "attachments": []}
        if isinstance(picked, str):
            picked = [picked]
        return self.attachments_add_paths(list(picked))

    def attachments_add_paths(self, paths: List[str]) -> Dict[str, Any]:
        """Attach files by path (used by the picker, drag & drop and tests)."""
        out: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = []
        for path in (paths or []):
            try:
                out.append(attachments.add(str(path)))
            except Exception as exc:
                errors.append({"path": str(path), "error": str(exc)})
        return {"ok": True, "attachments": out, "errors": errors}

    def attachments_remove(self, attachment_id: str) -> Dict[str, Any]:
        return {"ok": attachments.remove(str(attachment_id or ""))}

    def attachments_list(self) -> Dict[str, Any]:
        return {"ok": True, "attachments": attachments.list_all()}

    # ------------------------------------------------------------ generation
    def chat_send(self, chat_id: str, text: str, regenerate: bool = False,
                  attachment_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        """Start a streaming completion.  Returns immediately with a job id."""
        if self.engine.llm is None:
            return {"ok": False, "error": "No model loaded. Open Models and load one first."}
        chat = self.chats.get(chat_id)
        if not chat:
            chat = self.chats.create()
            chat_id = chat["id"]

        atts = attachments.summaries(list(attachment_ids or []))
        if regenerate:
            while chat["messages"] and chat["messages"][-1].get("role") == "assistant":
                chat["messages"].pop()
        elif text or atts:
            message: Dict[str, Any] = {"role": "user", "content": text,
                                       "ts": int(time.time())}
            if atts:
                message["attachments"] = atts
            chat["messages"].append(message)
        if not chat["messages"]:
            return {"ok": False, "error": "Nothing to send"}
        chat["model_key"] = settings.get("active_model") or chat.get("model_key", "")
        self.chats.save(chat)

        params = settings.model_params(chat.get("model_key") or None)
        sys_prompt = (params.get("system_prompt") or "").strip()
        messages: List[Dict[str, str]] = []
        if sys_prompt:
            messages.append({"role": "system", "content": sys_prompt})
        for m in chat["messages"]:
            if m.get("role") in ("user", "assistant"):
                messages.append({"role": m["role"],
                                 "content": attachments.augment_content(m)})

        job = self._job("chat")
        jid = job["id"]
        cancel = job["cancel"]
        stream_on = bool(params.get("stream", True))

        def work() -> None:
            pusher = _TokenPusher(self, jid)
            self._push("onChatStart", {"job_id": jid, "chat_id": chat_id, "stream": stream_on})
            final: Optional[Dict[str, Any]] = None
            try:
                for ev in self.engine.chat_stream(messages, params, cancel=cancel):
                    t = ev.get("type")
                    if t == "delta":
                        if stream_on:
                            pusher.add(ev["text"])
                    elif t == "done":
                        final = ev
                    elif t == "error":
                        pusher.flush_and_close()
                        self._push("onChatError", {"job_id": jid, "chat_id": chat_id,
                                                   "error": ev.get("message", "unknown error")})
                        return
                pusher.flush_and_close()
                if final is None:
                    final = {"text": "", "finish_reason": "cancelled" if cancel.is_set() else "stop"}
                content = final.get("text", "")
                chat2 = self.chats.get(chat_id) or chat
                chat2["messages"].append({
                    "role": "assistant", "content": content, "ts": int(time.time()),
                    "stats": {k: final.get(k) for k in
                              ("tps", "elapsed", "ttft", "prompt_tokens",
                               "completion_tokens", "total_tokens", "finish_reason",
                               "context_used", "n_ctx")},
                    "model_key": settings.get("active_model") or "",
                })
                self.chats.save(chat2)
                self._push("onChatDone", {
                    "job_id": jid, "chat_id": chat_id, "text": content,
                    "stats": final, "chat": chat2, "chats": self.chats.list()})
            except Exception as exc:
                pusher.flush_and_close()
                self._push("onChatError", {
                    "job_id": jid, "chat_id": chat_id,
                    "error": f"{exc.__class__.__name__}: {exc}",
                    "trace": traceback.format_exc()[-1200:]})
            finally:
                self._drop_job(jid)

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "job_id": jid, "chat_id": chat_id,
                "chat": self.chats.get(chat_id)}

    def chat_cancel(self, job_id: str) -> Dict[str, Any]:
        job = self._get_job(job_id)
        if not job:
            return {"ok": False, "error": "job not found"}
        job["cancel"].set()
        return {"ok": True}

    def chat_cancel_all(self) -> Dict[str, Any]:
        with self._jobs_lock:
            for j in self.jobs.values():
                if j["kind"] == "chat":
                    j["cancel"].set()
        return {"ok": True}

    # ------------------------------------------------------------------ system
    def system_info(self) -> Dict[str, Any]:
        info = hardware.summary()
        info["data_dir"] = str(DATA_DIR)
        info["models_dir"] = str(self.registry.models_dir)
        info["uptime_s"] = round(time.time() - self._started_at, 1)
        try:
            total, used, free = shutil.disk_usage(str(self.registry.models_dir))
            info["models_disk_gb"] = {"total": round(total / 1024**3, 1),
                                      "used": round(used / 1024**3, 1),
                                      "free": round(free / 1024**3, 1)}
        except Exception:
            pass
        models = self.registry.scan()
        info["models_count"] = len(models)
        info["models_size_gb"] = round(sum(m["size_bytes"] for m in models) / 1024**3, 2)
        return info

    def open_external(self, url: str) -> Dict[str, Any]:
        if not isinstance(url, str) or not url.startswith(("http://", "https://", "file://")):
            return {"ok": False, "error": "unsupported url"}
        try:
            if config.IS_MAC:
                subprocess.Popen(["open", url])
            elif config.IS_WIN:
                os.startfile(url)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", url])
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def window_control(self, action: str) -> Dict[str, Any]:
        if self.window is None:
            return {"ok": False, "error": "no window"}
        try:
            if action == "minimize":
                self.window.minimize()
            elif action == "fullscreen":
                self.window.toggle_fullscreen()
            elif action == "close":
                self.window.destroy()
            elif action == "hide":
                self.window.hide()
            else:
                return {"ok": False, "error": f"unknown action {action}"}
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def app_quit(self) -> Dict[str, Any]:
        try:
            if self.window is not None:
                self.window.destroy()
        except Exception:
            pass
        return {"ok": True}
