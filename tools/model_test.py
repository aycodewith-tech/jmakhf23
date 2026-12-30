#!/usr/bin/env python3
"""JMAK HF – real model test: download a GGUF from HuggingFace, install it,
load it in llama.cpp and generate a reply.  Also proves the app keeps working
with all network access blocked.

    python tools/model_test.py --download     download + install + generate
    python tools/model_test.py --offline      prove chat works with sockets blocked
    python tools/model_test.py --all          everything
"""
from __future__ import annotations

import json
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import hub                         # noqa: E402
from app.api import Api                     # noqa: E402
from app.config import MODELS_DIR, SETTINGS_FILE, ensure_dirs  # noqa: E402
from app.settings import settings           # noqa: E402

REPO = "Qwen/Qwen2.5-0.5B-Instruct-GGUF"
WANT = "qwen2.5-0.5b-instruct-q4_k_m.gguf"
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  →  {detail}" if detail else ""))
    return bool(ok)


def do_download(api: Api) -> str:
    print("\n[download from HuggingFace]")
    files = hub.list_files(REPO)
    check("list repo files", files.get("ok") is True, f"{len(files.get('files', []))} gguf files")
    target = next((f for f in files.get("files", []) if f["filename"] == WANT), None)
    if not target:
        check("target file found in repo", False, WANT)
        return ""
    check("target file found in repo", True, f"{target['filename']} · {target['size_gb']} GB")

    events = []

    def cb(info):
        events.append(dict(info))

    t0 = time.time()
    res = hub.download_model(REPO, target["path"], Path(MODELS_DIR), progress_cb=cb,
                             expected_size=target["size_bytes"])
    took = time.time() - t0
    if not res.get("ok"):
        check("download completed", False, res.get("error"))
        return ""
    check("download completed", True, f"{res['size_bytes'] / 1024**2:.0f} MB in {took:.1f}s "
                                      f"({res['size_bytes'] / 1024**2 / max(took, .01):.1f} MB/s avg)")
    dl = [e for e in events if e.get("state") == "downloading"]
    if res.get("already"):
        print("      (file already installed — download skipped, progress checks n/a)")
    else:
        check("progress events streamed", len(dl) >= 3, f"{len(dl)} progress events, "
              f"last={dl[-1]['percent'] if dl else 0}%")
        pcts = [e["percent"] for e in dl]
        check("progress is monotonic", pcts == sorted(pcts), f"{pcts[:4]} … {pcts[-2:] if pcts else ''}")

    p = Path(res["path"])
    check("file on disk with right size", p.exists() and p.stat().st_size > target["size_bytes"] * 0.98,
          f"{p} · {p.stat().st_size / 1024**2:.0f} MB")
    key = str(p.relative_to(MODELS_DIR)).replace("\\", "/")
    api.registry.remember(key, name=api.registry._pretty_name(p.name), repo_id=REPO,
                          source_url=f"https://huggingface.co/{REPO}", quant="Q4_K_M")
    listed = api.models_list()
    check("model appears in the app library",
          any(m["key"] == key for m in listed["models"]), f"{len(listed['models'])} installed")
    return key


def do_generate(api: Api, key: str, label: str = "online") -> None:
    print(f"\n[load + generate · {label}]")
    model = api.registry.find(key)
    if not model:
        check("model registered", False, key)
        return
    params = settings.model_params(key)
    params.update({"max_tokens": 160, "temperature": 0.6, "n_ctx": 2048})
    t0 = time.time()
    res = api.engine.load(model, params)
    check("model loads into llama.cpp", res.get("ok") is True,
          f"{res.get('load_seconds')}s" if res.get("ok") else str(res.get("error"))[:220])
    if not res.get("ok"):
        return
    md = res.get("metadata", {})
    check("gguf metadata read", bool(md.get("architecture")),
          f"arch={md.get('architecture')} ctx_train={md.get('n_ctx_train')} tmpl={md.get('has_chat_template')}")

    msgs = [{"role": "system", "content": "You are a concise assistant."},
            {"role": "user", "content": "Say hello in exactly five words."}]
    deltas, final, err = [], None, None
    for ev in api.engine.chat_stream(msgs, params):
        if ev["type"] == "delta":
            deltas.append(ev["text"])
        elif ev["type"] == "done":
            final = ev
        elif ev["type"] == "error":
            err = ev["message"]
    text = "".join(deltas).strip()
    check("streaming produced tokens", len(deltas) > 0 and len(text) > 0,
          f"{len(deltas)} chunks, {len(text)} chars")
    check("generation finished cleanly", final is not None and not err,
          err or (f"finish={final.get('finish_reason')}" if final else "no done event"))
    if final:
        check("tokens/sec reported", final.get("tps", 0) > 0,
              f"{final['tps']} tok/s · {final['completion_tokens']} tokens in {final['elapsed']}s · "
              f"ttft={final['ttft']}s · prompt={final['prompt_tokens']} tok")
    print(f"\n      reply → {text[:220]!r}")
    check("reply is coherent text", any(c.isalpha() for c in text), text[:90])


def do_offline(api: Api, key: str) -> None:
    print("\n[offline proof — all sockets blocked]")
    real_socket = socket.socket

    class Blocked(socket.socket):
        def __init__(self, *a, **kw):
            raise OSError("network access is blocked for this test")

    hub._SESSION.close()          # drop pooled keep-alive connections
    socket.socket = Blocked  # type: ignore[misc]
    try:
        # 1. the model store must fall back to its on-disk cache
        res = hub.search("qwen2.5", "downloads", 10)
        check("store still opens offline (cached results)",
              res.get("ok") is True and res.get("offline") is True and len(res["results"]) > 0,
              f"offline={res.get('offline')} results={len(res.get('results', []))}")

        # 2. a fresh search with no cache must fail gracefully (no crash)
        res2 = hub.search("zzz-unlikely-query-offline", "downloads", 5)
        check("uncached search fails gracefully offline", res2.get("ok") is False,
              str(res2.get("error"))[:80])

        # 3. the already-installed model must still load and chat
        api.engine.unload()
        do_generate(api, key, label="offline, sockets blocked")
    finally:
        socket.socket = real_socket  # type: ignore[misc]
        print("      (network restored)")


def main() -> int:
    ensure_dirs()
    api = Api()
    args = sys.argv[1:] or ["--all"]

    key = ""
    existing = [m for m in api.registry.scan() if m["file"] == WANT]
    if existing and "--download" not in args and "--all" not in args:
        key = existing[0]["key"]

    if "--all" in args or "--download" in args:
        key = key or do_download(api)
    if not key:
        existing = [m for m in api.registry.scan() if m["file"] == WANT]
        if existing:
            key = existing[0]["key"]
    if not key:
        check("a model is available to test", False, "download failed and none installed")
        return finish()

    if "--all" in args or "--download" in args:
        do_generate(api, key, "online")
    if "--all" in args or "--offline" in args:
        do_offline(api, key)

    api.engine.unload()
    return finish()


def finish() -> int:
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [(n, d) for n, ok, d in RESULTS if not ok]
    print("\n" + "=" * 66)
    print(f"JMAK HF model test: {passed}/{len(RESULTS)} checks passed")
    for n, d in failed:
        print(f"  · FAILED: {n} — {d}")
    print("=" * 66)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
