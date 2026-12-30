"""Read the header metadata of every GGUF file in the models folder.

Only used for diagnostics: prints file size, GGUF version, general.architecture
and a few shape keys. Stops parsing as soon as the interesting keys are seen.
"""
from __future__ import annotations

import glob
import os
import struct
import sys

ROOT = os.path.expanduser("~/Library/Application Support/JMAK HF/models")

WANT_KEYS = ("general.architecture", "general.name", "general.basename", "general.size_label",
             "general.file_type", "general.quantization_version")

_SIZES = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?"}


def probe(path: str) -> dict:
    out: dict = {}
    with open(path, "rb") as f:
        magic = f.read(4)
        if magic != b"GGUF":
            return {"error": "not a GGUF file (magic=%r)" % magic}
        (ver,) = struct.unpack("<I", f.read(4))
        out["gguf_version"] = ver
        out["n_tensors"] = struct.unpack("<Q", f.read(8))[0]
        n_kv = struct.unpack("<Q", f.read(8))[0]

        def rstr() -> str:
            (n,) = struct.unpack("<Q", f.read(8))
            return f.read(n).decode("utf-8", "replace")

        def skip_val(t: int) -> None:
            if t in _SIZES:
                f.read(struct.calcsize(_SIZES[t]))
            elif t == 8:
                (n,) = struct.unpack("<Q", f.read(8))
                f.seek(n, 1)
            elif t == 9:
                (et,) = struct.unpack("<I", f.read(4))
                (n,) = struct.unpack("<Q", f.read(8))
                if et in _SIZES:
                    f.seek(struct.calcsize(_SIZES[et]) * n, 1)
                elif et == 8:
                    for _ in range(n):
                        (ln,) = struct.unpack("<Q", f.read(8))
                        f.seek(ln, 1)
                else:
                    raise ValueError("unsupported array type %d" % et)
            elif t in (10, 11, 12):
                f.read(8)
            else:
                raise ValueError("unsupported value type %d" % t)

        for _ in range(n_kv):
            key = rstr()
            (t,) = struct.unpack("<I", f.read(4))
            if key in WANT_KEYS or key.endswith((".context_length", ".block_count", ".embedding_length",
                                                   ".attention.head_count", ".expert_count")):
                if t == 8:
                    out[key] = rstr()
                elif t in _SIZES:
                    out[key] = struct.unpack(_SIZES[t], f.read(struct.calcsize(_SIZES[t])))[0]
                else:
                    skip_val(t)
            else:
                skip_val(t)
            if key == "general.architecture" and len(out) > 8:
                break
    return out


def main() -> int:
    pats = sys.argv[1:] or [ROOT + "/**/*.gguf", ROOT + "/**/*.gguf.part"]
    for pat in pats:
        for p in sorted(glob.glob(pat, recursive=True)):
            print("=" * 70)
            print(p.replace(os.path.expanduser("~"), "~"))
            print("  size: %.1f MB" % (os.path.getsize(p) / 1e6))
            try:
                for k, v in probe(p).items():
                    print("  %-40s %s" % (k, v))
            except Exception as exc:  # noqa: BLE001
                print("  ERR %s: %s" % (exc.__class__.__name__, exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
