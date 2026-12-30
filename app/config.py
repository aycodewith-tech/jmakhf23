"""JMAK HF — central configuration and cross-platform paths.

Works on macOS, Windows and Linux.  Everything the app stores lives under a
per-user application data directory so the app works fully offline.
"""
from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

APP_NAME = "JMAK HF"
APP_ID = "jmakhf"
APP_VERSION = "1.0.0"
APP_TAGLINE = "Local GGUF chat for HuggingFace models"
IS_MAC = sys.platform == "darwin"
IS_WIN = os.name == "nt"
IS_LINUX = (not IS_MAC) and (not IS_WIN)


def _appdata_dir() -> Path:
    """Return the per-user data directory for the current platform."""
    env_override = os.environ.get("JMAKHF_HOME")
    if env_override:
        return Path(env_override).expanduser()
    home = Path.home()
    if IS_MAC:
        return home / "Library" / "Application Support" / APP_NAME
    if IS_WIN:
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        return (Path(base) if base else home / "AppData" / "Local") / APP_NAME
    # Linux / BSD: follow the XDG spec
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else home / ".local" / "share") / "jmak-hf"


DATA_DIR = _appdata_dir()
MODELS_DIR = DATA_DIR / "models"
CACHE_DIR = DATA_DIR / "cache"
LOGS_DIR = DATA_DIR / "logs"
CHATS_DIR = DATA_DIR / "chats"
SETTINGS_FILE = DATA_DIR / "settings.json"

UI_DIR = Path(__file__).resolve().parent / "ui"
UI_INDEX = UI_DIR / "index.html"

# HuggingFace endpoints
HF_API = "https://huggingface.co/api"
HF_HOST = "https://huggingface.co"

USER_AGENT = f"{APP_NAME}/{APP_VERSION} ({platform.system()} {platform.machine()})"

# GGUF file extensions we accept
GGUF_SUFFIX = ".gguf"

# Quantisation keywords, ordered from "best quality per size" for sorting
QUANT_TAGS = (
    "Q8_0", "Q6_K", "Q5_K_M", "Q5_K_S", "Q5_0", "Q4_K_M", "Q4_K_S", "Q4_1", "Q4_0",
    "IQ4_XS", "IQ4_NL", "IQ3_M", "IQ3_XS", "IQ3_XXS", "IQ2_M", "IQ2_XS", "Q3_K_M",
    "Q3_K_S", "Q2_K", "F16", "F32", "BF16",
)


def ensure_dirs() -> None:
    """Create every directory the app needs."""
    for d in (DATA_DIR, MODELS_DIR, CACHE_DIR, LOGS_DIR, CHATS_DIR):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass


def platform_label() -> str:
    return f"{platform.system()} {platform.release()} ({platform.machine()})"
