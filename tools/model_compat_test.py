#!/usr/bin/env python3
"""JMAK HF – "any GGUF model" compatibility test.

Proves that the installed inference engine can *actually run* every complete
model in the library, whatever its architecture, and that architectures it does
not know are reported as "unknown architecture" instead of a bare failure.

    python tools/model_compat_test.py              # every complete model
    python tools/model_compat_test.py --parts      # also probe *.gguf.part headers
    python tools/model_compat_test.py --only gemma  # filter by filename substring

Exit code 0 = all checks passed.
"""
from __future__ import annotations

import argparse
import glob
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import MODELS_DIR          # noqa: E402
from app.engine import Engine, engine_available, gguf_architecture  # noqa: E402
from app.registry import ModelRegistry      # noqa: E402

RESULTS: list = []
PROMPT = "Reply with exactly: OK"


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ->  {detail}" if detail else ""), flush=True)
    return bool(ok)


def run_model(engine: Engine, model: dict) -> None:
    arch = gguf_architecture(model["path"]) or "?"
    name = model["file"]
    print(f"\n[{arch}] {name}", flush=True)
    t0 = time.time()
    res = engine.load(model, {"n_ctx": 2048, "max_tokens": 16, "temperature": 0.0,
                              "n_threads": 4, "n_batch": 256, "n_ubatch": 256,
                              "seed": 42, "use_mmap": True, "n_gpu_layers": 0})
    if not check("loads with the installed engine", res.get("ok"),
                 f"arch={res.get('unsupported_arch') or arch} "
                 f"{('%.1fs' % (time.time() - t0)) if res.get('ok') else res.get('error', '')[:220]}"):
        return
    check("no 'unknown model architecture' error", not res.get("unsupported_arch"),
          str(res.get("metadata", {}).get("architecture", "")))

    deltas: list = []
    final: dict = {}
    for ev in engine.chat_stream([{"role": "user", "content": PROMPT}],
                                 {"max_tokens": 16, "temperature": 0.0, "seed": 42}):
        if ev["type"] == "delta":
            deltas.append(ev["text"])
        elif ev["type"] == "done":
            final = ev
        elif ev["type"] == "error":
            check("streams a reply", False, ev.get("message", "")[:220])
            return
    text = "".join(deltas).strip()
    check("streamed tokens", bool(text), repr(text)[:120])
    check("finished cleanly", bool(final) and final.get("finish_reason") in ("stop", "length"),
          f"finish={final.get('finish_reason')} tokens={final.get('completion_tokens')} "
          f"tps={final.get('tps')} ttft={final.get('ttft')}s")
    engine.unload()


def probe_part(path: str) -> None:
    """A *.gguf.part file must fail on *size*, never on *architecture*."""
    arch = gguf_architecture(path) or "?"
    print(f"\n[part {arch}] {os.path.basename(path)}", flush=True)
    eng = Engine()
    res = eng.load({"key": os.path.basename(path), "path": path, "name": os.path.basename(path)},
                   {"n_ctx": 512, "n_threads": 1, "n_batch": 128, "n_ubatch": 128})
    err = str(res.get("error", ""))
    known = "unknown model architecture" not in err.lower()
    check(f"architecture '{arch}' is known to this engine", known,
          "fails only because the file is incomplete" if known else err[:200])
    eng.unload()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parts", action="store_true", help="also probe incomplete *.gguf.part files")
    ap.add_argument("--only", default="", help="only models whose filename contains this")
    args = ap.parse_args()

    print("JMAK HF – any-model compatibility test")
    print("=" * 74)
    avail = engine_available()
    check("engine installed", avail.get("ok"), f"llama-cpp-python {avail.get('version')}")

    reg = ModelRegistry(MODELS_DIR)
    models = reg.scan()
    if args.only:
        models = [m for m in models if args.only.lower() in m["file"].lower()]
    print(f"complete models found: {len(models)}")
    check("at least one complete model installed", bool(models))

    engine = Engine()
    for m in models:
        run_model(engine, m)

    if args.parts:
        for p in sorted(glob.glob(str(MODELS_DIR / "**" / "*.gguf.part"), recursive=True)):
            if args.only and args.only.lower() not in p.lower():
                continue
            probe_part(p)

    passed = sum(1 for _n, ok, _d in RESULTS if ok)
    failed = [n for n, ok, _d in RESULTS if not ok]
    print("\n" + "=" * 74)
    print(f"{passed}/{len(RESULTS)} checks passed")
    if failed:
        print("FAILED: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
