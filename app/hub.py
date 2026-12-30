"""HuggingFace Hub access: GGUF search, file listing and resumable downloads.

Everything degrades gracefully when there is no internet connection: search
results are cached to disk so the store still opens offline, and models that
were already downloaded never need the network again.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

import requests

from .config import CACHE_DIR, HF_API, HF_HOST, USER_AGENT, ensure_dirs
from .registry import quant_of

SEARCH_CACHE = CACHE_DIR / "store_search.json"
TREE_CACHE = CACHE_DIR / "store_trees.json"
CACHE_TTL = 60 * 60 * 6  # 6 hours

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})


def _token() -> str:
    try:
        from .settings import settings
        return (settings.get("hub", {}) or {}).get("token", "") or ""
    except Exception:
        return ""


def _headers(token: str = "") -> Dict[str, str]:
    h = {"User-Agent": USER_AGENT}
    tok = token or _token()
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return h


# --------------------------------------------------------------------------- cache
def _load_cache(path: Path) -> Dict[str, Any]:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_cache(path: Path, data: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass


def _cache_key(*parts: str) -> str:
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


# --------------------------------------------------------------------------- search
SORT_MAP = {
    "downloads": "downloads",
    "likes": "likes",
    "trending": "trendingScore",
    "recent": "lastModified",
    "modified": "lastModified",
}


def search(query: str = "", sort: str = "downloads", limit: int = 30,
           gguf_only: bool = True, use_cache: bool = True) -> Dict[str, Any]:
    """Search HuggingFace for GGUF models.  Falls back to the local cache offline."""
    query = (query or "").strip()
    sort_key = SORT_MAP.get((sort or "downloads").lower(), "downloads")
    limit = max(5, min(60, int(limit or 30)))
    # cache key deliberately excludes `limit` so an offline search hits the cache
    # even if the user previously searched with a different result count
    ck = _cache_key("search", query.lower(), sort_key, gguf_only)

    cache = _load_cache(SEARCH_CACHE)
    entry = cache.get(ck)
    if not entry:
        for _k, v in cache.items():
            try:
                if (v.get("query", "").strip().lower() == query.lower()
                        and v.get("results")):
                    entry = v
                    break
            except Exception:
                continue

    params: Dict[str, Any] = {
        "search": query,
        "sort": sort_key,
        "direction": -1,
        "limit": limit,
        "full": "true",
    }
    if gguf_only:
        params["filter"] = "gguf"

    try:
        r = _SESSION.get(f"{HF_API}/models", params=params, headers=_headers(), timeout=15)
        r.raise_for_status()
        raw = r.json()
        results = [_shape_repo(m) for m in raw if isinstance(m, dict)]
        # keep obviously non-GGUF repos out when gguf_only is on
        if gguf_only:
            results = [m for m in results if m["gguf"]] or results
        cache[ck] = {"ts": int(time.time()), "query": query, "sort": sort_key,
                     "results": results}
        _save_cache(SEARCH_CACHE, cache)
        return {"ok": True, "offline": False, "results": results[:limit],
                "cached_at": cache[ck]["ts"], "query": query}
    except Exception as exc:
        if entry and entry.get("results"):
            return {"ok": True, "offline": True, "results": entry["results"][:limit],
                    "cached_at": entry.get("ts", 0), "query": query,
                    "error": f"offline – showing cached results ({exc.__class__.__name__})"}
        return {"ok": False, "offline": True, "results": [], "query": query,
                "error": f"No internet connection and no cached results for this search. ({exc})"}


def _shape_repo(m: Dict[str, Any]) -> Dict[str, Any]:
    rid = m.get("id") or m.get("modelId") or ""
    tags = m.get("tags") or []
    low_tags = [str(t).lower() for t in tags]
    siblings = m.get("siblings") or []
    files = [s.get("rfilename", "") for s in siblings if isinstance(s, dict)]
    gguf_files = [f for f in files if f.lower().endswith(".gguf")]
    gguf = bool(gguf_files) or "gguf" in low_tags or "gguf" in rid.lower()
    card = m.get("cardData") or {}
    params = ""
    try:
        st = card.get("model_type") or ""
        params = str(card.get("params", "") or "")
    except Exception:
        pass
    return {
        "repo_id": rid,
        "author": rid.split("/")[0] if "/" in rid else "",
        "name": rid.split("/")[-1] if rid else "",
        "downloads": int(m.get("downloads") or 0),
        "likes": int(m.get("likes") or 0),
        "pipeline_tag": m.get("pipeline_tag") or "",
        "tags": [str(t) for t in tags][:14],
        "gguf": gguf,
        "gated": bool(m.get("gated")),
        "private": bool(m.get("private")),
        "last_modified": m.get("lastModified") or "",
        "created": m.get("createdAt") or "",
        "gguf_file_count": len(gguf_files),
        "params": params,
        "description": (card.get("short_description") or card.get("title") or "")[:400],
    }


# ----------------------------------------------------------------------- file list
def list_files(repo_id: str, use_cache: bool = True) -> Dict[str, Any]:
    """List the .gguf files inside a repo, with sizes."""
    repo_id = (repo_id or "").strip()
    if not repo_id:
        return {"ok": False, "error": "missing repo id", "files": []}
    ck = _cache_key("tree", repo_id)
    cache = _load_cache(TREE_CACHE)
    entry = cache.get(ck)
    try:
        r = _SESSION.get(f"{HF_API}/models/{repo_id}/tree/main",
                         params={"recursive": "true"}, headers=_headers(), timeout=20)
        if r.status_code == 404:
            return {"ok": False, "files": [], "repo_id": repo_id,
                    "error": "Repository not found on HuggingFace."}
        if r.status_code in (401, 403):
            return {"ok": False, "files": [], "repo_id": repo_id,
                    "error": "This repository is gated or private. Add a HuggingFace "
                             "access token in Settings → HuggingFace to open it."}
        r.raise_for_status()
        listing = r.json()
        files: List[Dict[str, Any]] = []
        for item in listing:
            if not isinstance(item, dict):
                continue
            path = item.get("path", "")
            if not path.lower().endswith(".gguf"):
                continue
            size = int(item.get("size") or (item.get("lfs") or {}).get("size") or 0)
            files.append({
                "path": path,
                "filename": path.split("/")[-1],
                "size_bytes": size,
                "size_gb": round(size / (1024 ** 3), 2),
                "quant": quant_of(path),
                "sha256": (item.get("lfs") or {}).get("oid", ""),
                "url": f"{HF_HOST}/{repo_id}/resolve/main/{path}",
            })
        files.sort(key=lambda f: f["size_bytes"])
        cache[ck] = {"ts": int(time.time()), "files": files}
        _save_cache(TREE_CACHE, cache)
        return {"ok": True, "offline": False, "files": files, "repo_id": repo_id}
    except Exception as exc:
        if entry:
            return {"ok": True, "offline": True, "files": entry.get("files", []),
                    "repo_id": repo_id,
                    "error": f"offline – showing cached file list ({exc.__class__.__name__})"}
        return {"ok": False, "files": [], "repo_id": repo_id,
                "error": f"Could not reach HuggingFace: {exc}"}


# ------------------------------------------------------------------------ download
def safe_dir_name(repo_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", repo_id.replace("/", "__"))


def download_model(repo_id: str, filename: str, dest_root: Path,
                   progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
                   cancel: Optional[threading.Event] = None,
                   expected_size: int = 0,
                   token: str = "") -> Dict[str, Any]:
    """Download one .gguf file with resume support and progress reporting.

    Returns {"ok": bool, "path": str, "size_bytes": int, ...}
    """
    if cancel is None:
        cancel = threading.Event()
    repo_id = repo_id.strip().strip("/")
    dest_dir = Path(dest_root) / safe_dir_name(repo_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = filename.split("/")[-1]
    dest = dest_dir / safe_name
    part = dest.with_suffix(dest.suffix + ".part")
    url = f"{HF_HOST}/{repo_id}/resolve/main/{filename}"

    def emit(**kw: Any) -> None:
        if progress_cb:
            try:
                progress_cb(kw)
            except Exception:
                pass

    if dest.exists() and dest.stat().st_size > 1024 * 1024:
        emit(state="done", downloaded=dest.stat().st_size, total=dest.stat().st_size,
             percent=100, speed_mbps=0.0, eta=0, path=str(dest), resumed=False)
        return {"ok": True, "path": str(dest), "size_bytes": dest.stat().st_size,
                "already": True}

    existing = part.stat().st_size if part.exists() else 0
    headers = _headers(token)
    if existing:
        headers["Range"] = f"bytes={existing}-"

    try:
        r = _SESSION.get(url, headers=headers, stream=True, timeout=(15, 120),
                         allow_redirects=True)
        if r.status_code == 416:  # range not satisfiable -> restart cleanly
            part.unlink(missing_ok=True)
            existing = 0
            headers.pop("Range", None)
            r = _SESSION.get(url, headers=headers, stream=True, timeout=(15, 120))
        if r.status_code in (401, 403):
            return {"ok": False, "error": "Access denied – this repo is gated. "
                                          "Add your HuggingFace token in Settings → Store."}
        if r.status_code == 404:
            return {"ok": False, "error": f"File not found on HuggingFace: {filename}"}
        r.raise_for_status()

        total = int(r.headers.get("Content-Length") or 0) + existing
        if not total and expected_size:
            total = expected_size
        mode = "ab" if existing and r.status_code == 206 else "wb"
        if mode == "wb":
            existing = 0

        done = existing
        t0 = time.time()
        last_emit = 0.0
        window_start = t0
        window_bytes = 0
        speed = 0.0
        with open(part, mode) as fh:
            for chunk in r.iter_content(chunk_size=1024 * 512):
                if cancel.is_set():
                    fh.flush()
                    return {"ok": False, "cancelled": True,
                            "error": "Download cancelled", "partial": str(part)}
                if not chunk:
                    continue
                fh.write(chunk)
                done += len(chunk)
                window_bytes += len(chunk)
                now = time.time()
                if now - window_start >= 0.5:
                    speed = window_bytes / (now - window_start) / (1024 * 1024)
                    window_bytes = 0
                    window_start = now
                if now - last_emit >= 0.25 or done >= total:
                    last_emit = now
                    pct = (done / total * 100.0) if total else 0.0
                    eta = int((total - done) / (speed * 1024 * 1024)) if speed > 0 and total else 0
                    emit(state="downloading", downloaded=done, total=total,
                         percent=round(min(pct, 99.9 if total else 0), 1),
                         speed_mbps=round(speed, 2), eta=eta, filename=safe_name,
                         repo_id=repo_id)
        elapsed = max(time.time() - t0, 0.001)
        if total and done + 1024 < total:
            return {"ok": False, "error": f"Incomplete download ({done}/{total} bytes)",
                    "partial": str(part)}
        part.replace(dest)
        emit(state="done", downloaded=done, total=done or total, percent=100,
             speed_mbps=round(done / elapsed / (1024 * 1024), 2), eta=0,
             path=str(dest), filename=safe_name, repo_id=repo_id)
        return {"ok": True, "path": str(dest), "size_bytes": done,
                "avg_mbps": round(done / elapsed / (1024 * 1024), 2)}
    except requests.exceptions.RequestException as exc:
        return {"ok": False, "error": f"Network error: {exc}"}
    except Exception as exc:
        return {"ok": False, "error": f"Download failed: {exc}"}


def online() -> bool:
    """Quick connectivity probe used to show the offline badge."""
    try:
        r = _SESSION.get(f"{HF_API}/models", params={"limit": 1}, timeout=5)
        return r.status_code < 500
    except Exception:
        return False
