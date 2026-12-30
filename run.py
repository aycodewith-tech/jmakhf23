#!/usr/bin/env python3
"""JMAK HF launcher.

Usage:
    python run.py            start the app (re-uses ./.venv when present)
    python run.py --check    print an environment report and exit
    python run.py --version  print the version and exit

Cross platform: run the same command on macOS, Windows and Linux.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
VENV_PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

REQUIRED = {
    "webview": "pywebview",
    "requests": "requests",
    "llama_cpp": "llama-cpp-python (inference engine)",
}


def _reexec_in_venv() -> None:
    """If a project venv exists and we are not already inside it, use it."""
    try:
        if not VENV_PY.exists():
            return
        if Path(sys.prefix).resolve() == VENV.resolve():
            return
        if os.environ.get("JMAKHF_NO_VENV") == "1":
            return
        if "--check" in sys.argv or "--version" in sys.argv:
            return
        os.execv(str(VENV_PY), [str(VENV_PY), str(Path(__file__).resolve()), *sys.argv[1:]])
    except Exception:
        pass


def check_env(verbose: bool = True) -> dict:
    report = {"python": sys.version.split()[0], "executable": sys.executable,
              "platform": f"{os.name} / {sys.platform}", "root": str(ROOT),
              "packages": {}, "ok": True}
    for mod, label in REQUIRED.items():
        try:
            m = __import__(mod)
            ver = getattr(m, "__version__", "")
            report["packages"][label] = f"OK {ver}".strip()
        except Exception as exc:
            optional = mod == "llama_cpp"
            report["packages"][label] = f"MISSING ({exc.__class__.__name__})"
            if not optional:
                report["ok"] = False
    if verbose:
        print("JMAK HF – environment check")
        print(f"  python    : {report['python']}  ({report['executable']})")
        print(f"  platform  : {report['platform']}")
        for k, v in report["packages"].items():
            print(f"  {k:<28}: {v}")
        if "MISSING" in report["packages"].get("llama-cpp-python (inference engine)", ""):
            print("\n  The chat engine is not installed yet. Either click 'Install engine' "
                  "inside the app, or run:\n      pip install llama-cpp-python")
    return report


def _ensure_paths() -> None:
    if not (ROOT / "app" / "ui" / "index.html").exists():
        print("JMAK HF: UI assets are missing – re-download the project folder.")
        sys.exit(3)
    sys.path.insert(0, str(ROOT))


def main() -> None:
    _reexec_in_venv()
    _ensure_paths()

    if "--version" in sys.argv:
        from app import APP_NAME, APP_VERSION
        print(f"{APP_NAME} {APP_VERSION}")
        return
    if "--check" in sys.argv:
        check_env(verbose=True)
        return
    if "--install-deps" in sys.argv:
        pkgs = ["pywebview>=5", "requests", "psutil", "huggingface_hub", "llama-cpp-python"]
        cmd = [sys.executable, "-m", "pip", "install", "--upgrade", *pkgs]
        print("Running:", " ".join(cmd))
        subprocess.check_call(cmd)
        return

    report = check_env(verbose=False)
    if not report["ok"]:
        check_env(verbose=True)
        print("\nInstall the missing packages:  python run.py --install-deps")
        sys.exit(2)

    from app.main import main as app_main
    app_main()


if __name__ == "__main__":
    main()
