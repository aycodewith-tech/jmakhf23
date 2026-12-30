"""JMAK HF inference engine – a thin, safe wrapper around llama-cpp-python.

Responsibilities
  * load / unload a GGUF model exactly once (with safe fallbacks for GPU flags)
  * stream tokens to the UI
  * report real tokens/sec, time-to-first-token and context usage
  * cancel generation cleanly
  * keep the context window inside n_ctx by trimming old turns

Runs identically on macOS / Windows / Linux with the CPU backend, and uses
GPU offload automatically when the installed build supports it.
"""
from __future__ import annotations

import inspect
import os
import threading
import time
from typing import Any, Dict, Generator, List, Optional

from .settings import DEFAULT_MODEL_SETTINGS

_INIT_KEYS = None
_CALL_KEYS = None


def physical_cores() -> int:
    """Real (non-hyper-threaded) core count — the safe upper bound for threads."""
    try:
        import psutil  # type: ignore
        n = psutil.cpu_count(logical=False)
        if n:
            return int(n)
    except Exception:
        pass
    logical = os.cpu_count() or 2
    return max(1, logical // 2)


def auto_threads() -> int:
    return max(1, physical_cores())


def _accepted_keys() -> tuple:
    """Cache the kwargs accepted by this llama-cpp-python version."""
    global _INIT_KEYS, _CALL_KEYS
    if _INIT_KEYS is None:
        try:
            from llama_cpp import Llama  # type: ignore
            _INIT_KEYS = set(inspect.signature(Llama.__init__).parameters.keys())
            _CALL_KEYS = set(inspect.signature(Llama.__call__).parameters.keys())
            try:
                sig = inspect.signature(Llama.create_chat_completion).parameters
                _CALL_KEYS |= set(sig.keys())
            except Exception:
                pass
        except Exception:
            _INIT_KEYS, _CALL_KEYS = set(), set()
    return _INIT_KEYS, _CALL_KEYS


def engine_available() -> Dict[str, Any]:
    try:
        import llama_cpp  # type: ignore
        return {"ok": True, "version": getattr(llama_cpp, "__version__", "unknown")}
    except Exception as exc:
        return {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"}


def build_init_kwargs(params: Dict[str, Any], model_path: str) -> Dict[str, Any]:
    init_keys, _ = _accepted_keys()
    p = dict(DEFAULT_MODEL_SETTINGS)
    p.update(params or {})
    cand: Dict[str, Any] = {
        "model_path": model_path,
        "n_ctx": int(p.get("n_ctx", 4096)),
        "n_batch": int(p.get("n_batch", 512)),
        "n_ubatch": int(p.get("n_ubatch", 512)),
        "n_gpu_layers": int(p.get("n_gpu_layers", 0)),
        "use_mmap": bool(p.get("use_mmap", True)),
        "use_mlock": bool(p.get("use_mlock", False)),
        "flash_attn": bool(p.get("flash_attn", False)),
        "seed": int(p.get("seed", -1)) if int(p.get("seed", -1)) >= 0 else 0xFFFFFFFF,
        "verbose": False,
    }
    # Threads: 0 = auto.  IMPORTANT: llama-cpp-python defaults n_threads_batch to
    # *all logical* cores, which on SMT/HT CPUs (and under Apple Accelerate BLAS)
    # oversubscribes the CPU and can slow prompt evaluation down by ~30x.
    # We therefore always pass both values, matched and capped at physical cores.
    cores = physical_cores()
    threads = int(p.get("n_threads", 0) or 0)
    if threads <= 0:
        threads = auto_threads()
    threads = max(1, min(threads, cores))
    cand["n_threads"] = threads
    cand["n_threads_batch"] = threads
    fmt = (p.get("chat_format") or "").strip()
    if fmt:
        cand["chat_format"] = fmt
    return {k: v for k, v in cand.items() if k in init_keys or k == "model_path"}


def build_gen_kwargs(params: Dict[str, Any]) -> Dict[str, Any]:
    _, call_keys = _accepted_keys()
    p = dict(DEFAULT_MODEL_SETTINGS)
    p.update(params or {})
    cand: Dict[str, Any] = {
        "temperature": float(p.get("temperature", 0.7)),
        "top_p": float(p.get("top_p", 0.95)),
        "top_k": int(p.get("top_k", 40)),
        "min_p": float(p.get("min_p", 0.05)),
        "typical_p": float(p.get("typical_p", 1.0)),
        "tfs_z": float(p.get("tfs_z", 1.0)),
        "repeat_penalty": float(p.get("repeat_penalty", 1.1)),
        "repeat_last_n": int(p.get("repeat_last_n", 64)),
        "presence_penalty": float(p.get("presence_penalty", 0.0)),
        "frequency_penalty": float(p.get("frequency_penalty", 0.0)),
        "mirostat_mode": int(p.get("mirostat_mode", 0)),
        "mirostat_tau": float(p.get("mirostat_tau", 5.0)),
        "mirostat_eta": float(p.get("mirostat_eta", 0.1)),
        "max_tokens": int(p.get("max_tokens", 1024)),
    }
    seed = int(p.get("seed", -1))
    if seed >= 0:
        cand["seed"] = seed
    stop = p.get("stop") or []
    if isinstance(stop, str):
        stop = [stop]
    stop = [s for s in stop if s]
    if stop:
        cand["stop"] = stop
    return {k: v for k, v in cand.items() if k in call_keys}


class GenerationCancelled(Exception):
    pass


# --------------------------------------------------------------- diagnostics
def gguf_architecture(path: str) -> str:
    """Return ``general.architecture`` from a GGUF header (reads a few KB only).

    Used purely for diagnostics: it lets a failed load say *which* architecture
    the file needs instead of the bare "failed to load model".
    """
    try:
        import struct
        with open(path, "rb") as fh:
            if fh.read(4) != b"GGUF":
                return ""
            version = struct.unpack("<I", fh.read(4))[0]
            if version == 1:
                fh.read(8)                                  # tensors (u32) + kvs (u32)
            else:
                struct.unpack("<Q", fh.read(8))             # tensor count
                kv_count = struct.unpack("<Q", fh.read(8))[0]
            if version == 1:
                fh.seek(4 + 4 + 4 + 4)
                kv_count = struct.unpack("<I", fh.read(4))[0]

            def read_str() -> str:
                n = struct.unpack("<Q" if version != 1 else "<I", fh.read(8 if version != 1 else 4))[0]
                return fh.read(n).decode("utf-8", "replace")

            def skip_value(vtype: int) -> None:
                sizes = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1,
                         10: 8, 11: 8, 12: 8}
                if vtype == 8:                              # string
                    n = struct.unpack("<Q" if version != 1 else "<I",
                                      fh.read(8 if version != 1 else 4))[0]
                    fh.seek(n, 1)
                elif vtype == 9:                            # array
                    atype = struct.unpack("<I", fh.read(4))[0]
                    n = struct.unpack("<Q" if version != 1 else "<I",
                                      fh.read(8 if version != 1 else 4))[0]
                    if atype == 8:
                        for _ in range(n):
                            skip_value(8)
                    else:
                        fh.seek(sizes.get(atype, 1) * n, 1)
                else:
                    fh.seek(sizes.get(vtype, 1), 1)

            for _ in range(min(int(kv_count), 4096)):
                key = read_str()
                vtype = struct.unpack("<I", fh.read(4))[0]
                if key == "general.architecture":
                    if vtype == 8:
                        return read_str()
                    skip_value(vtype)
                    return ""
                skip_value(vtype)
    except Exception:
        return ""
    return ""


def _version_string() -> str:
    try:
        import llama_cpp  # type: ignore
        return str(getattr(llama_cpp, "__version__", "unknown"))
    except Exception:
        return "unknown"


class _LlamaLogCapture:
    """Context manager that records llama.cpp's own C-level log output.

    With ``verbose=False`` llama-cpp-python throws that output away, so a failed
    load used to surface only as "Failed to load model from file".  Capturing it
    lets us tell the user the real reason (for example an architecture the
    installed engine does not know yet).
    """

    def __init__(self) -> None:
        self.lines: List[str] = []
        self._restore = None
        self._cb = None

    def __enter__(self) -> "_LlamaLogCapture":
        try:
            import ctypes
            import llama_cpp.llama_cpp as C  # type: ignore
            bucket = self.lines

            @C.llama_log_callback
            def _cb(level, text, user_data):          # noqa: ANN001
                try:
                    bucket.append(text.decode("utf-8", "replace").strip())
                except Exception:
                    pass

            self._cb = _cb
            C.llama_log_set(_cb, ctypes.c_void_p(0))
            try:
                from llama_cpp import _logger as _L  # type: ignore
                self._restore = (_L.llama_log_callback, ctypes.c_void_p(0))
            except Exception:
                self._restore = None
        except Exception:
            self._cb = None
        return self

    def __exit__(self, *exc) -> None:
        if self._restore is not None:
            try:
                import llama_cpp.llama_cpp as C  # type: ignore
                C.llama_log_set(self._restore[0], self._restore[1])
            except Exception:
                pass
        self._restore = None
        self._cb = None

    def unknown_architecture(self) -> str:
        import re
        for line in self.lines:
            m = re.search(r"unknown model architecture:\s*'([^']+)'", line)
            if m:
                return m.group(1)
        return ""

    def reason(self) -> str:
        for line in self.lines:
            low = line.lower()
            if "error" in low and ("architecture" in low or "loading model" in low
                                   or "failed" in low):
                return line
        return self.lines[-1] if self.lines else ""


class Engine:
    """Single active model, streaming chat."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.llm = None
        self.model: Optional[Dict[str, Any]] = None
        self.params: Dict[str, Any] = {}
        self.load_seconds: float = 0.0
        self.metadata: Dict[str, Any] = {}
        self.chat_format_used: str = ""
        self._busy = threading.Event()
        self.last_error: str = ""

    # ------------------------------------------------------------------ state
    def status(self) -> Dict[str, Any]:
        with self._lock:
            loaded = self.llm is not None
            ctx = 0
            try:
                ctx = int(self.llm.n_ctx()) if loaded else 0
            except Exception:
                pass
            return {
                "loaded": loaded,
                "model": self.model,
                "params": self.params,
                "n_ctx": ctx,
                "load_seconds": round(self.load_seconds, 2),
                "busy": self._busy.is_set(),
                "chat_format": self.chat_format_used,
                "metadata": self.metadata,
                "last_error": self.last_error,
                "available": engine_available(),
            }

    def unload(self) -> Dict[str, Any]:
        with self._lock:
            if self.llm is not None:
                try:
                    self.llm.close()
                except Exception:
                    pass
            self.llm = None
            self.model = None
            self.metadata = {}
            self.chat_format_used = ""
            return {"ok": True}

    # ------------------------------------------------------------------- load
    def load(self, model: Dict[str, Any], params: Dict[str, Any]) -> Dict[str, Any]:
        """Load a GGUF model.  Reloads only when something actually changed."""
        with self._lock:
            avail = engine_available()
            if not avail.get("ok"):
                self.last_error = (
                    "The inference engine (llama-cpp-python) is not installed. "
                    "Run: pip install llama-cpp-python"
                )
                return {"ok": False, "error": self.last_error}

            path = model.get("path") or ""
            if not path or not os.path.isfile(path):
                self.last_error = f"Model file not found: {path}"
                return {"ok": False, "error": self.last_error}

            init_kwargs = build_init_kwargs(params, path)
            current = getattr(self, "_loaded_signature", None)
            if self.llm is not None and current == (path, tuple(sorted(init_kwargs.items()))):
                return {"ok": True, "cached": True, "model": self.model,
                        "load_seconds": self.load_seconds, "metadata": self.metadata,
                        "chat_format": self.chat_format_used, "n_ctx": self.n_ctx()}

            self.unload()
            from llama_cpp import Llama  # type: ignore

            attempts: List[Dict[str, Any]] = [init_kwargs]
            if init_kwargs.get("n_gpu_layers", 0) > 0:
                a = dict(init_kwargs); a["n_gpu_layers"] = 0; attempts.append(a)
            if init_kwargs.get("flash_attn"):
                a = dict(init_kwargs); a["flash_attn"] = False; attempts.append(a)
                if init_kwargs.get("n_gpu_layers", 0) > 0:
                    a = dict(init_kwargs); a["flash_attn"] = False; a["n_gpu_layers"] = 0
                    attempts.append(a)
            if not init_kwargs.get("use_mmap", True):
                a = dict(init_kwargs); a["use_mmap"] = True; attempts.append(a)

            errors: List[str] = []
            t0 = time.time()
            with _LlamaLogCapture() as cap:
                for i, kw in enumerate(attempts):
                    try:
                        self.llm = Llama(**kw)
                        self._loaded_signature = (path, tuple(sorted(init_kwargs.items())))
                        break
                    except Exception as exc:
                        errors.append(f"attempt {i + 1}: {exc.__class__.__name__}: {exc}")
                        self.llm = None
            if self.llm is None:
                arch = cap.unknown_architecture()
                if arch:
                    # the file is fine – the installed engine simply cannot read it
                    self.last_error = (
                        f"This model needs the '{arch}' architecture, which the installed "
                        f"inference engine (llama-cpp-python {_version_string()}) does not "
                        f"support yet. Open Settings → Install engine to update the engine, "
                        f"or choose a model with a supported architecture."
                    )
                    return {"ok": False, "error": self.last_error, "unsupported_arch": arch,
                            "tried": attempts, "errors": errors}
                self.last_error = "Could not load the model. " + " | ".join(errors)
                detail = cap.reason()
                if detail:
                    self.last_error += f" ({detail})"
                return {"ok": False, "error": self.last_error,
                        "tried": attempts, "errors": errors}

            self.load_seconds = time.time() - t0
            self.model = model
            self.params = dict(params or {})
            self.metadata = self._read_metadata()
            self.chat_format_used = (params or {}).get("chat_format", "") or "auto"
            self.last_error = ""
            return {"ok": True, "cached": False, "model": self.model,
                    "load_seconds": round(self.load_seconds, 2),
                    "metadata": self.metadata, "chat_format": self.chat_format_used,
                    "n_ctx": self.n_ctx()}

    def _read_metadata(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        try:
            md = getattr(self.llm, "metadata", None) or {}
            tmpl = md.get("tokenizer.chat_template") or ""
            out = {
                "name": md.get("general.name", ""),
                "architecture": md.get("general.architecture", ""),
                "file_type": md.get("general.file_type", ""),
                "params": md.get("general.size_label", "") or md.get("general.parameter_count", ""),
                "n_ctx_train": int(md.get("general.context_length")
                                   or md.get(f"{md.get('general.architecture','')}.context_length")
                                   or 0) or 0,
                "has_chat_template": bool(tmpl),
                "bos_token": md.get("tokenizer.ggml.bos_token_id", ""),
                "eos_token": md.get("tokenizer.ggml.eos_token_id", ""),
                "vocab_size": md.get("tokenizer.ggml.vocab_size", ""),
                "quantization": md.get("general.quantization_version", ""),
            }
        except Exception:
            pass
        return out

    def n_ctx(self) -> int:
        try:
            return int(self.llm.n_ctx()) if self.llm is not None else 0
        except Exception:
            return 0

    # -------------------------------------------------------------- tokenizing
    def count_tokens(self, text: str) -> int:
        if self.llm is None or not text:
            return 0
        try:
            return len(self.llm.tokenize(text.encode("utf-8"), add_bos=False, special=True))
        except Exception:
            try:
                return len(self.llm.tokenize(text.encode("utf-8"), add_bos=False))
            except Exception:
                return max(1, len(text) // 4)

    def fit_messages(self, messages: List[Dict[str, str]], reserve: int = 0) -> List[Dict[str, str]]:
        """Drop the oldest non-system turns until the prompt fits in n_ctx."""
        n_ctx = self.n_ctx()
        if not n_ctx or not messages:
            return messages
        budget = max(256, n_ctx - max(64, int(reserve)))
        sys_msgs = [m for m in messages if m.get("role") == "system"]
        convo = [m for m in messages if m.get("role") != "system"]
        sys_tokens = sum(self.count_tokens(m.get("content", "")) + 6 for m in sys_msgs)
        budget -= sys_tokens
        kept: List[Dict[str, str]] = []
        used = 0
        for m in reversed(convo):
            t = self.count_tokens(m.get("content", "")) + 6
            if used + t > budget and kept:
                break
            if t > budget and not kept:
                # single gigantic message – hard truncate it
                text = m.get("content", "")
                keep_chars = max(200, int(len(text) * (budget / max(t, 1)) * 0.9))
                m = dict(m)
                m["content"] = text[:keep_chars] + "\n\n[...truncated to fit context...]"
                kept.append(m)
                break
            kept.append(m)
            used += t
        kept.reverse()
        return sys_msgs + kept

    # ---------------------------------------------------------------- generate
    def chat_stream(self, messages: List[Dict[str, str]], params: Dict[str, Any],
                    cancel: Optional[threading.Event] = None,
                    ) -> Generator[Dict[str, Any], None, None]:
        """Yield {'type': 'delta'|'done'|'error', ...} events."""
        with self._lock:
            if self.llm is None:
                yield {"type": "error", "message": "No model loaded. Pick a model and load it first."}
                return
            llm = self.llm
            n_ctx = self.n_ctx()

        if cancel is None:
            cancel = threading.Event()
        gen_kwargs = build_gen_kwargs(params)
        reserve = int(gen_kwargs.get("max_tokens", 512)) + 32
        if n_ctx and reserve > n_ctx * 0.8:
            gen_kwargs["max_tokens"] = max(64, int(n_ctx * 0.8) - 32)
            reserve = gen_kwargs["max_tokens"] + 32
        fitted = self.fit_messages(messages, reserve=reserve)

        self._busy.set()
        t0 = time.time()
        first_token_at = 0.0
        pieces: List[str] = []
        finish_reason = "stop"
        usage: Dict[str, Any] = {}
        try:
            try:
                stream = llm.create_chat_completion(messages=fitted, stream=True, **gen_kwargs)
                for chunk in stream:
                    if cancel.is_set():
                        finish_reason = "cancelled"
                        break
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("usage"):
                        usage = chunk["usage"] or {}
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    ch = choices[0]
                    if ch.get("finish_reason"):
                        finish_reason = str(ch["finish_reason"])
                    delta = ch.get("delta") or {}
                    text = delta.get("content")
                    if text:
                        if not first_token_at:
                            first_token_at = time.time()
                        pieces.append(text)
                        yield {"type": "delta", "text": text}
            except Exception as exc:
                msg = str(exc)
                if "chat" in msg.lower() and ("template" in msg.lower() or "format" in msg.lower()):
                    # model has no chat template -> manual ChatML fallback
                    holder = {"t0": t0, "first": 0.0}
                    yield from self._manual_stream(fitted, gen_kwargs, cancel, pieces, holder)
                    finish_reason = "stop (manual template)"
                    first_token_at = holder["first"] or first_token_at
                else:
                    self.last_error = f"{exc.__class__.__name__}: {exc}"
                    yield {"type": "error", "message": self.last_error}
                    return

            full = "".join(pieces)
            elapsed = max(time.time() - t0, 0.001)
            prompt_tokens = int(usage.get("prompt_tokens") or 0)
            completion_tokens = int(usage.get("completion_tokens") or 0)
            if not completion_tokens:
                completion_tokens = self.count_tokens(full)
            if not prompt_tokens:
                prompt_tokens = sum(self.count_tokens(m.get("content", "")) for m in fitted)
            gen_seconds = max((time.time() - (first_token_at or t0)), 0.001)
            tps = completion_tokens / gen_seconds if completion_tokens else 0.0
            yield {
                "type": "done",
                "text": full,
                "finish_reason": finish_reason,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "tps": round(tps, 1),
                "elapsed": round(elapsed, 2),
                "ttft": round((first_token_at - t0), 3) if first_token_at else 0.0,
                "context_used": prompt_tokens + completion_tokens,
                "n_ctx": n_ctx,
                "truncated_turns": len(messages) - len(fitted),
            }
        finally:
            self._busy.clear()

    # ------------------------------------------------------- manual template
    def _manual_stream(self, messages: List[Dict[str, str]], gen_kwargs: Dict[str, Any],
                       cancel: threading.Event, pieces: List[str],
                       holder: Dict[str, float]) -> Generator[Dict[str, Any], None, None]:
        llm = self.llm
        parts: List[str] = []
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")
            parts.append(f"<|im_start|>{role}\n{content}<|im_end|>\n")
        parts.append("<|im_start|>assistant\n")
        prompt = "".join(parts)
        kwargs = dict(gen_kwargs)
        stop = kwargs.get("stop") or []
        kwargs["stop"] = stop + ["<|im_end|>", "<|endoftext|>"]
        kwargs.pop("logit_bias", None)
        for chunk in llm.create_completion(prompt=prompt, stream=True, **kwargs):
            if cancel.is_set():
                break
            choices = chunk.get("choices") or []
            if not choices:
                continue
            text = choices[0].get("text") or ""
            if text:
                if not holder.get("first"):
                    holder["first"] = time.time()
                pieces.append(text)
                yield {"type": "delta", "text": text}
