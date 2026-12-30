"""Persistent settings for JMAK HF.

Two layers:
  * app settings  – theme, window, UI behaviour, active model
  * model settings – sampling / inference parameters (global defaults + per-model)

Everything is stored in a single JSON file so the app restores its exact state
on the next launch, with no network required.
"""
from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any, Dict

from .config import SETTINGS_FILE, MODELS_DIR, ensure_dirs

THEMES = ["midnight", "aurora", "graphite", "sunrise", "ocean"]

DEFAULT_MODEL_SETTINGS: Dict[str, Any] = {
    # generation
    "temperature": 0.7,
    "top_p": 0.95,
    "top_k": 40,
    "min_p": 0.05,
    "typical_p": 1.0,
    "tfs_z": 1.0,
    "repeat_penalty": 1.1,
    "repeat_last_n": 64,
    "presence_penalty": 0.0,
    "frequency_penalty": 0.0,
    "max_tokens": 1024,
    "seed": -1,
    "stop": [],
    "mirostat_mode": 0,
    "mirostat_tau": 5.0,
    "mirostat_eta": 0.1,
    # context / performance
    "n_ctx": 4096,
    "n_batch": 256,
    "n_ubatch": 256,
    "n_threads": 0,        # 0 = auto (physical core count)
    "n_gpu_layers": 0,     # 0 = pure CPU (safest on every OS)
    "flash_attn": False,
    "use_mmap": True,
    "use_mlock": False,
    "n_keep": 0,
    # behaviour
    "system_prompt": (
        "You are a helpful, precise and friendly AI assistant running locally on the "
        "user's device. Answer clearly and concisely. Use markdown and code fences when useful."
    ),
    "stream": True,
    "chat_format": "",     # "" = auto-detect from the GGUF metadata
    "context_overflow": "rolling",  # rolling | truncate
}

DEFAULT_SETTINGS: Dict[str, Any] = {
    "version": 1,
    "theme": "midnight",
    "active_model": "",
    "models_dir": str(MODELS_DIR),
    "ui": {
        "font_scale": 1.0,
        "code_wrap": True,
        "send_on_enter": True,
        "show_timings": True,
        "smooth_scroll": True,
        "compact_sidebar": False,
        "animate": True,
        "sidebar_width": 300,
        "window": {"width": 1320, "height": 860},
    },
    "model": copy.deepcopy(DEFAULT_MODEL_SETTINGS),
    "per_model": {},       # repo_id -> partial overrides
    "hub": {
        "sort": "downloads",
        "filters": ["gguf"],
        "last_query": "",
        "token": "",
        "cache_results": True,
    },
    "first_run": True,
}


class Settings:
    """Thread-safe JSON settings store with deep-merge defaults."""

    def __init__(self, path: Path | None = None):
        ensure_dirs()
        self.path = Path(path) if path else SETTINGS_FILE
        self._lock = threading.RLock()
        self.data: Dict[str, Any] = copy.deepcopy(DEFAULT_SETTINGS)
        self.load()

    # ---------------------------------------------------------------- io
    def load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        self.data = _deep_merge(copy.deepcopy(DEFAULT_SETTINGS), raw)
                except Exception:
                    # corrupt file – keep defaults but back the bad file up
                    try:
                        self.path.rename(self.path.with_suffix(".json.bak"))
                    except Exception:
                        pass
            self._sanitise()

    def save(self) -> None:
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self.path)
            except Exception:
                pass

    # ------------------------------------------------------------ access
    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return copy.deepcopy(self.data.get(key, default))

    def set(self, key: str, value: Any) -> Any:
        with self._lock:
            self.data[key] = value
            self._sanitise()
            self.save()
            return self.data.get(key)

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self.data = _deep_merge(self.data, patch or {})
            self._sanitise()
            self.save()
            return copy.deepcopy(self.data)

    def reset(self) -> Dict[str, Any]:
        with self._lock:
            keep_dir = self.data.get("models_dir")
            self.data = copy.deepcopy(DEFAULT_SETTINGS)
            if keep_dir:
                self.data["models_dir"] = keep_dir
            self.save()
            return copy.deepcopy(self.data)

    # ------------------------------------------------------- model params
    def model_params(self, model_key: str | None = None) -> Dict[str, Any]:
        """Effective inference params: defaults <- global overrides <- per-model."""
        with self._lock:
            params = copy.deepcopy(DEFAULT_MODEL_SETTINGS)
            params.update(self.data.get("model") or {})
            if model_key:
                overrides = (self.data.get("per_model") or {}).get(model_key) or {}
                params.update(overrides)
            return params

    def set_model_params(self, patch: Dict[str, Any], model_key: str | None = None) -> Dict[str, Any]:
        """Persist inference params (per-model when model_key is given)."""
        with self._lock:
            patch = _coerce_params(patch)
            if model_key:
                pm = self.data.setdefault("per_model", {})
                cur = pm.setdefault(model_key, {})
                cur.update(patch)
            else:
                self.data.setdefault("model", {}).update(patch)
            self._sanitise()
            self.save()
            return self.model_params(model_key)

    def reset_model_params(self, model_key: str | None = None) -> Dict[str, Any]:
        with self._lock:
            if model_key:
                (self.data.get("per_model") or {}).pop(model_key, None)
            else:
                self.data["model"] = copy.deepcopy(DEFAULT_MODEL_SETTINGS)
                self.data["per_model"] = {}
            self.save()
            return self.model_params(model_key)

    # -------------------------------------------------------- validation
    def _sanitise(self) -> None:
        d = self.data
        if d.get("theme") not in THEMES:
            d["theme"] = "midnight"
        ui = d.setdefault("ui", {})
        try:
            fs = float(ui.get("font_scale", 1.0))
        except Exception:
            fs = 1.0
        ui["font_scale"] = max(0.8, min(1.6, fs))
        try:
            sw = int(ui.get("sidebar_width", 300))
        except Exception:
            sw = 300
        ui["sidebar_width"] = max(220, min(460, sw))
        win = ui.setdefault("window", {})
        try:
            win["width"] = max(900, int(win.get("width", 1320)))
            win["height"] = max(620, int(win.get("height", 860)))
        except Exception:
            win["width"], win["height"] = 1320, 860
        d["model"] = _coerce_params(d.get("model") or {})
        pm = d.get("per_model") or {}
        if isinstance(pm, dict):
            d["per_model"] = {k: _coerce_params(v or {}) for k, v in pm.items()}
        else:
            d["per_model"] = {}


NUMERIC_BOUNDS = {
    "temperature": (0.0, 2.5), "top_p": (0.0, 1.0), "top_k": (0, 300),
    "min_p": (0.0, 1.0), "typical_p": (0.0, 1.0), "tfs_z": (0.0, 5.0),
    "repeat_penalty": (0.5, 3.0), "repeat_last_n": (-1, 8192),
    "presence_penalty": (-2.0, 2.0), "frequency_penalty": (-2.0, 2.0),
    "max_tokens": (16, 32768), "seed": (-1, 2_147_483_647),
    "mirostat_mode": (0, 2), "mirostat_tau": (0.0, 20.0), "mirostat_eta": (0.0, 1.0),
    "n_ctx": (256, 262144), "n_batch": (8, 4096), "n_ubatch": (8, 4096),
    "n_threads": (0, 256), "n_gpu_layers": (0, 999), "n_keep": (0, 32768),
}
BOOL_KEYS = ("flash_attn", "use_mmap", "use_mlock", "stream")


def _coerce_params(patch: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in (patch or {}).items():
        if k in NUMERIC_BOUNDS:
            lo, hi = NUMERIC_BOUNDS[k]
            try:
                if k == "seed":
                    v = int(v)
                elif k in ("mirostat_mode", "n_ctx", "n_batch", "n_ubatch", "n_threads",
                           "n_gpu_layers", "n_keep", "max_tokens", "top_k", "repeat_last_n"):
                    v = int(float(v))
                else:
                    v = float(v)
            except Exception:
                continue
            v = max(lo, min(hi, v))
        elif k in BOOL_KEYS:
            v = bool(v)
        elif k == "stop":
            if isinstance(v, str):
                v = [s for s in v.split("\n") if s]
            elif isinstance(v, (list, tuple)):
                v = [str(s) for s in v if str(s)]
            else:
                v = []
        elif k in ("system_prompt", "chat_format", "context_overflow"):
            v = "" if v is None else str(v)
        out[k] = v
    return out


def _deep_merge(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


# Module-level singleton used by the rest of the app
settings = Settings()
