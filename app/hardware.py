"""Hardware detection and smart defaults (cross platform).

Used to pick safe defaults for n_threads / n_ctx / n_gpu_layers and to show the
user what the app is running on, plus a hint of which quantisation fits their RAM.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
from typing import Any, Dict

from .config import IS_MAC, IS_WIN, IS_LINUX

try:
    import psutil  # type: ignore
except Exception:  # pragma: no cover
    psutil = None  # type: ignore


def _total_ram_bytes() -> int:
    if psutil is not None:
        try:
            return int(psutil.virtual_memory().total)
        except Exception:
            pass
    try:
        if IS_MAC:
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], timeout=5)
            return int(out.strip())
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return int(pages) * int(page_size)
    except Exception:
        return 0


def _available_ram_bytes() -> int:
    if psutil is not None:
        try:
            return int(psutil.virtual_memory().available)
        except Exception:
            pass
    return 0


def _cpu_name() -> str:
    try:
        if IS_MAC:
            return subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"], timeout=5
            ).decode().strip()
        if IS_WIN:
            return os.environ.get("PROCESSOR_IDENTIFIER", platform.processor() or "CPU")
        with open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or platform.machine() or "CPU"


def _gpu_info() -> Dict[str, Any]:
    """Best-effort GPU description + whether llama.cpp can offload to it."""
    info = {"name": "", "vendor": "", "vram_gb": 0.0, "accelerated": False,
            "backend": "cpu", "note": ""}
    try:
        if IS_MAC:
            info["name"] = "Apple GPU" if platform.machine() == "arm64" else "Apple / Intel GPU"
            info["vendor"] = "Apple"
            info["backend"] = "metal"
            # Metal is only usable on Apple Silicon + recent macOS with the metal build
            metal_lib = False
            try:
                import llama_cpp, os as _os  # type: ignore
                libdir = _os.path.join(_os.path.dirname(llama_cpp.__file__), "lib")
                metal_lib = any("metal" in f for f in _os.listdir(libdir))
            except Exception:
                pass
            info["accelerated"] = bool(platform.machine() == "arm64" and metal_lib)
            info["note"] = ("Metal GPU offload available" if info["accelerated"]
                            else "CPU inference (BLAS accelerated)")
        elif IS_WIN:
            out = ""
            try:
                out = subprocess.check_output(
                    ["wmic", "path", "win32_VideoController", "get", "name"],
                    timeout=6, stderr=subprocess.DEVNULL,
                ).decode(errors="ignore")
            except Exception:
                try:
                    out = subprocess.check_output(
                        ["powershell", "-NoProfile", "-Command",
                         "(Get-CimInstance Win32_VideoController).Name"],
                        timeout=8, stderr=subprocess.DEVNULL,
                    ).decode(errors="ignore")
                except Exception:
                    out = ""
            names = [l.strip() for l in out.splitlines() if l.strip() and "Name" not in l]
            if names:
                info["name"] = names[0]
            low = " ".join(names).lower()
            if "nvidia" in low:
                info["vendor"] = "NVIDIA"
                info["backend"] = "cuda"
                info["accelerated"] = _has_nvidia_smi()
            elif "amd" in low or "radeon" in low:
                info["vendor"] = "AMD"
                info["backend"] = "vulkan"
            else:
                info["vendor"] = "Intel"
            info["note"] = ("GPU offload available" if info["accelerated"]
                            else "CPU inference")
        else:  # Linux
            name = ""
            if shutil.which("lspci"):
                try:
                    out = subprocess.check_output(["lspci"], timeout=6).decode(errors="ignore")
                    for line in out.splitlines():
                        if "VGA" in line or "3D controller" in line:
                            name = line.split(":", 2)[-1].strip()
                            break
                except Exception:
                    pass
            info["name"] = name
            low = name.lower()
            if "nvidia" in low:
                info["vendor"] = "NVIDIA"
                info["backend"] = "cuda"
                info["accelerated"] = _has_nvidia_smi()
            elif "amd" in low:
                info["vendor"] = "AMD"
                info["backend"] = "vulkan"
            info["note"] = ("GPU offload available" if info["accelerated"]
                            else "CPU inference")
    except Exception as exc:  # never break the app because of detection
        info["note"] = f"detection issue: {exc}"
    return info


def _has_nvidia_smi() -> bool:
    if not shutil.which("nvidia-smi"):
        return False
    try:
        subprocess.check_output(["nvidia-smi", "-L"], timeout=5, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def recommended_quant(ram_gb: float) -> str:
    if ram_gb >= 48:
        return "Q8_0 / f16 (up to 30B+)"
    if ram_gb >= 32:
        return "Q6_K / Q5_K_M (up to 13B)"
    if ram_gb >= 16:
        return "Q4_K_M (7B–8B sweet spot)"
    if ram_gb >= 8:
        return "Q4_K_M (3B–4B)"
    return "Q4_K_M (0.5B–1.5B)"


def defaults_for_hardware() -> Dict[str, Any]:
    """Safe, fast defaults for this machine."""
    logical = os.cpu_count() or 4
    phys = None
    if psutil is not None:
        try:
            phys = psutil.cpu_count(logical=False)
        except Exception:
            phys = None
    cores = int(phys or max(1, logical // 2))
    ram_gb = _total_ram_bytes() / (1024 ** 3)
    gpu = _gpu_info()
    n_ctx = 4096 if ram_gb >= 8 else 2048
    return {
        "n_threads": int(max(1, cores)),
        "n_batch": 256,
        "n_ubatch": 256,
        "n_ctx": n_ctx,
        "n_gpu_layers": 0,
        "use_mmap": True,
        "use_mlock": False,
        "flash_attn": False,
    }


def summary() -> Dict[str, Any]:
    """Everything the UI needs for the system panel."""
    cpus = os.cpu_count() or 1
    total = _total_ram_bytes()
    avail = _available_ram_bytes()
    ram_gb = round(total / (1024 ** 3), 1)
    gpu = _gpu_info()
    try:
        free_disk = round(shutil.disk_usage(os.path.expanduser("~")).free / (1024 ** 3), 1)
    except Exception:
        free_disk = 0.0
    engine_version = ""
    engine_ok = False
    try:
        import llama_cpp  # type: ignore
        engine_version = getattr(llama_cpp, "__version__", "") or "installed"
        engine_ok = True
    except Exception as exc:
        engine_version = f"not installed ({exc.__class__.__name__})"
    try:
        import webview  # type: ignore  # noqa: F401
        webview_ok = True
    except Exception:
        webview_ok = False
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "os_label": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "hostname": platform.node(),
        "cpu": _cpu_name(),
        "cpu_cores": cpus,
        "cpu_physical_cores": (lambda: (psutil.cpu_count(logical=False) if psutil else None) or 0)(),
        "ram_gb": ram_gb,
        "ram_available_gb": round(avail / (1024 ** 3), 1) if avail else 0.0,
        "gpu": gpu,
        "free_disk_gb": free_disk,
        "engine_ready": engine_ok,
        "engine_version": engine_version,
        "webview_ready": webview_ok,
        "recommended_quant": recommended_quant(ram_gb),
        "defaults": defaults_for_hardware(),
    }
