"""Registry of installed GGUF models.

The registry is derived from the model folder on disk (so models you copy in by
hand from a USB stick while offline are found too), enriched with a small JSON
index that remembers where a file came from, its metadata and favourite flag.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import CACHE_DIR, GGUF_SUFFIX, MODELS_DIR, ensure_dirs

INDEX_FILE = CACHE_DIR / "installed.json"

_QUANT_RE = re.compile(
    r"(IQ\d+_[A-Z0-9]+|Q\d+_K_[MSL]|Q\d+_K|Q\d+_\d|Q\d+_0|F16|F32|BF16|MXFP4)",
    re.IGNORECASE,
)


def quant_of(filename: str) -> str:
    m = _QUANT_RE.search(filename)
    return m.group(1).upper() if m else ""


class ModelRegistry:
    def __init__(self, models_dir: Optional[Path] = None):
        ensure_dirs()
        self._lock = threading.RLock()
        self.models_dir = Path(models_dir) if models_dir else MODELS_DIR
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.meta: Dict[str, Any] = {}
        self._load_index()

    # ------------------------------------------------------------- index
    def _load_index(self) -> None:
        try:
            if INDEX_FILE.exists():
                self.meta = json.loads(INDEX_FILE.read_text(encoding="utf-8")) or {}
        except Exception:
            self.meta = {}

    def _save_index(self) -> None:
        try:
            INDEX_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = INDEX_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.meta, indent=2), encoding="utf-8")
            tmp.replace(INDEX_FILE)
        except Exception:
            pass

    def set_models_dir(self, path: Path | str) -> None:
        with self._lock:
            self.models_dir = Path(path).expanduser()
            self.models_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------- scan
    def scan(self) -> List[Dict[str, Any]]:
        """Return every installed model (found on disk, never cached stale)."""
        with self._lock:
            found: List[Dict[str, Any]] = []
            if not self.models_dir.exists():
                return found
            for root, _dirs, files in os.walk(self.models_dir):
                for fn in files:
                    low = fn.lower()
                    if not low.endswith(GGUF_SUFFIX):
                        continue
                    full = Path(root) / fn
                    try:
                        st = full.stat()
                    except Exception:
                        continue
                    rel = str(full.relative_to(self.models_dir))
                    key = rel.replace(os.sep, "/")
                    meta = self.meta.get(key, {})
                    found.append({
                        "key": key,
                        "name": meta.get("name") or self._pretty_name(fn),
                        "file": fn,
                        "path": str(full),
                        "rel_path": key,
                        "size_bytes": st.st_size,
                        "size_gb": round(st.st_size / (1024 ** 3), 2),
                        "quant": meta.get("quant") or quant_of(fn),
                        "repo_id": meta.get("repo_id", ""),
                        "source_url": meta.get("source_url", ""),
                        "added": meta.get("added") or int(st.st_mtime),
                        "favorite": bool(meta.get("favorite", False)),
                        "params": meta.get("params", ""),
                        "installed": True,
                        "present": True,
                    })
            found.sort(key=lambda m: (-int(m.get("favorite", False)), -m["size_bytes"]))
            return found

    @staticmethod
    def _pretty_name(filename: str) -> str:
        n = filename
        if n.lower().endswith(".gguf"):
            n = n[:-5]
        n = n.replace("_", " ").replace("-", " ").strip()
        n = re.sub(r"\s{2,}", " ", n)
        return n or filename

    # ---------------------------------------------------------- mutation
    def remember(self, key: str, **fields: Any) -> None:
        """Store provenance for a downloaded model."""
        with self._lock:
            entry = self.meta.setdefault(key, {})
            entry.update(fields)
            entry.setdefault("added", int(time.time()))
            self._save_index()

    def toggle_favorite(self, key: str) -> bool:
        with self._lock:
            entry = self.meta.setdefault(key, {})
            entry["favorite"] = not bool(entry.get("favorite", False))
            self._save_index()
            return entry["favorite"]

    def remove(self, key: str) -> Dict[str, Any]:
        """Delete a model file from disk (irreversible – caller must confirm)."""
        with self._lock:
            target = (self.models_dir / key).resolve()
            try:
                target.relative_to(self.models_dir.resolve())
            except Exception:
                return {"ok": False, "error": "refusing to delete outside models dir"}
            if not target.exists():
                return {"ok": False, "error": "file not found"}
            try:
                size = target.stat().st_size
                target.unlink()
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
            # clean empty parent folders
            parent = target.parent
            while parent != self.models_dir and parent.is_dir():
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent
            self.meta.pop(key, None)
            self._save_index()
            return {"ok": True, "freed_mb": round(size / (1024 ** 2), 1)}

    def find(self, key: str) -> Optional[Dict[str, Any]]:
        for m in self.scan():
            if m["key"] == key:
                return m
        return None
