"""File attachments for chat — turn documents into text a local GGUF model can read.

Everything here is additive: it extracts text from a file the user picked,
stores it under the app data folder and hands a clean, bounded excerpt to the
chat prompt.  It never changes how messages are generated — when a message has
no attachments `augment_content()` returns the original text untouched.

Works fully offline.  Text, code, CSV/JSON/XML, .docx (zip+XML) and .pdf
(via pypdf / PyPDF2 / pdfminer if one of them is installed) are supported.
"""
from __future__ import annotations

import json
import re
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import DATA_DIR, ensure_dirs

ATTACH_DIR = DATA_DIR / "attachments"

MAX_FILE_BYTES = 64 * 1024 * 1024      # refuse anything bigger than 64 MB
MAX_TEXT_CHARS = 24000                 # excerpt taken from one file
MAX_TOTAL_CHARS = 48000                # excerpt taken from one message

TEXT_EXTS = {
    ".txt", ".text", ".md", ".markdown", ".rst", ".log", ".nfo", ".ini", ".cfg",
    ".conf", ".toml", ".yaml", ".yml", ".env", ".properties", ".srt", ".vtt",
}
CODE_EXTS = {
    ".py", ".pyi", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".json", ".jsonl",
    ".html", ".htm", ".css", ".scss", ".sass", ".less", ".xml", ".svg", ".sql",
    ".sh", ".bash", ".zsh", ".fish", ".bat", ".cmd", ".ps1", ".c", ".h", ".cc",
    ".cpp", ".hpp", ".cs", ".java", ".kt", ".swift", ".m", ".mm", ".go", ".rs",
    ".rb", ".php", ".pl", ".lua", ".r", ".dart", ".vue", ".svelte", ".gradle",
    ".dockerfile", ".make", ".mk", ".cmake", ".asm", ".vb", ".scala", ".ex",
    ".exs", ".erl", ".hs", ".clj", ".jl", ".tf", ".proto", ".graphql",
}
TABLE_EXTS = {".csv", ".tsv"}
PDF_EXTS = {".pdf"}
DOCX_EXTS = {".docx", ".odt", ".epub"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff", ".tif", ".heic"}


def _dir() -> Path:
    ensure_dirs()
    try:
        ATTACH_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return ATTACH_DIR


def _meta_path(aid: str) -> Path:
    return _dir() / f"{_safe_id(aid)}.json"


def _text_path(aid: str) -> Path:
    return _dir() / f"{_safe_id(aid)}.txt"


def _safe_id(aid: str) -> str:
    return "".join(c for c in str(aid) if c.isalnum() or c in "-_")[:64]


def kind_of(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in PDF_EXTS:
        return "pdf"
    if ext in DOCX_EXTS:
        return "docx"
    if ext in TABLE_EXTS:
        return "table"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in CODE_EXTS:
        return "code"
    if ext in TEXT_EXTS:
        return "text"
    return "binary"


# --------------------------------------------------------------- extraction
def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "utf-16", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")


def _extract_text_file(p: Path) -> str:
    with open(p, "rb") as fh:
        head = fh.read(4096)
    if b"\x00" in head:                        # looks binary -> don't pretend
        return ""
    with open(p, "rb") as fh:
        return _decode(fh.read())


def _extract_docx(p: Path) -> str:
    """Read the visible text out of an OOXML container (.docx/.odt/.epub)."""
    out: List[str] = []
    try:
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            targets = [n for n in names if n in ("word/document.xml", "content.xml")
                       or n.endswith(".xhtml") or n.endswith(".html")]
            if not targets:
                targets = [n for n in names if n.endswith(".xml")][:3]
            for name in targets[:12]:
                try:
                    xml = z.read(name).decode("utf-8", errors="replace")
                except Exception:
                    continue
                xml = re.sub(r"</w:p>|</text:p>|<br\s*/?>", "\n", xml)
                xml = re.sub(r"<[^>]+>", "", xml)
                xml = (xml.replace("&amp;", "&").replace("&lt;", "<")
                          .replace("&gt;", ">").replace("&quot;", '"')
                          .replace("&#39;", "'"))
                out.append(xml)
    except Exception:
        return ""
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _extract_pdf(p: Path) -> str:
    """Optional PDF text extraction using whatever library is available."""
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(str(p))
        return "\n\n".join((pg.extract_text() or "") for pg in reader.pages)
    except Exception:
        pass
    try:
        import PyPDF2  # type: ignore
        reader = PyPDF2.PdfReader(str(p))
        return "\n\n".join((pg.extract_text() or "") for pg in reader.pages)
    except Exception:
        pass
    try:
        from pdfminer.high_level import extract_text  # type: ignore
        return extract_text(str(p)) or ""
    except Exception:
        return ""


def _extract(p: Path) -> Tuple[str, str, str]:
    """Return (text, kind, note) for a file on disk."""
    kind = kind_of(p.name)
    note = ""
    text = ""
    if kind == "pdf":
        text = _extract_pdf(p)
        if not text.strip():
            note = "no text layer found in this PDF (it may be a scan)"
    elif kind == "docx":
        text = _extract_docx(p)
        if not text.strip():
            note = "could not read any text out of this document"
    elif kind == "image":
        note = "image file — a text-only GGUF model cannot see pictures, only the file name"
        text = ""
    elif kind == "binary":
        note = "binary file — its contents cannot be read as text"
        text = ""
    else:
        text = _extract_text_file(p)
        if not text.strip():
            note = "file is empty or contains no readable text"
    return text, kind, note


# ------------------------------------------------------------------ public
def add(path: str) -> Dict[str, Any]:
    """Attach one file.  Returns the stored metadata (raises on hard errors)."""
    p = Path(str(path)).expanduser()
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"{p.name} was not found")
    size = p.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ValueError(f"{p.name} is {round(size / 1048576, 1)} MB — "
                         f"the limit is {MAX_FILE_BYTES // 1048576} MB per file")
    text, kind, note = _extract(p)
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    truncated = False
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
        truncated = True
        note = (note + " · " if note else "") + "excerpt of the first " \
               f"{MAX_TEXT_CHARS:,} characters"
    aid = uuid.uuid4().hex[:12]
    _dir()
    try:
        _text_path(aid).write_text(text, encoding="utf-8")
    except Exception:
        pass
    meta = {
        "id": aid,
        "name": p.name,
        "path": str(p),
        "ext": p.suffix.lower().lstrip("."),
        "kind": kind,
        "size_bytes": size,
        "chars": len(text),
        "tokens": max(1, len(text) // 4) if text else 0,
        "truncated": truncated,
        "note": note,
        "preview": re.sub(r"\s+", " ", text[:160]).strip(),
        "added": int(time.time()),
    }
    try:
        tmp = _meta_path(aid).with_suffix(".tmp")
        tmp.write_text(json.dumps(meta), encoding="utf-8")
        tmp.replace(_meta_path(aid))
    except Exception:
        pass
    return _public(meta)


def _public(meta: Dict[str, Any]) -> Dict[str, Any]:
    keep = ("id", "name", "ext", "kind", "size_bytes", "chars", "tokens",
            "truncated", "note", "preview", "path", "added")
    return {k: meta.get(k) for k in keep}


def get(aid: str) -> Optional[Dict[str, Any]]:
    try:
        p = _meta_path(aid)
        if p.exists():
            meta = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(meta, dict):
                return meta
    except Exception:
        pass
    return None


def text_of(aid: str) -> str:
    try:
        p = _text_path(aid)
        if p.exists():
            return p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        pass
    return ""


def list_all(limit: int = 40) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        for f in sorted(_dir().glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            if len(out) >= limit:
                break
            try:
                out.append(_public(json.loads(f.read_text(encoding="utf-8"))))
            except Exception:
                continue
    except Exception:
        pass
    return out


def remove(aid: str) -> bool:
    ok = False
    for p in (_meta_path(aid), _text_path(aid)):
        try:
            if p.exists():
                p.unlink()
                ok = True
        except Exception:
            pass
    return ok


def summaries(ids: List[str]) -> List[Dict[str, Any]]:
    """Resolve a list of attachment ids into the metadata stored in a message."""
    out: List[Dict[str, Any]] = []
    for aid in ids or []:
        meta = get(str(aid))
        if meta:
            out.append(_public(meta))
    return out


def fmt_size(n: Any) -> str:
    try:
        n = float(n or 0)
    except Exception:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def build_blocks(atts: List[Dict[str, Any]], budget: int = MAX_TOTAL_CHARS) -> str:
    """Render the attachment text blocks that get prepended to a user message."""
    blocks: List[str] = []
    left = max(2000, int(budget))
    for a in atts or []:
        name = a.get("name", "file")
        kind = a.get("kind", "text")
        size = fmt_size(a.get("size_bytes", 0))
        body = text_of(a.get("id", ""))
        info = f'name="{name}" type="{kind}" size="{size}"'
        if a.get("truncated"):
            info += ' truncated="true"'
        if not body.strip():
            note = a.get("note") or "no readable text"
            blocks.append(f"<file {info}>\n[no text content: {note}]\n</file>")
            continue
        if len(body) > left:
            body = body[:left] + "\n[... truncated to fit the context window ...]"
        left -= min(len(body), left)
        note = f"\n[note: {a['note']}]" if a.get("note") else ""
        blocks.append(f"<file {info}>{note}\n{body}\n</file>")
        if left <= 0:
            break
    return "\n\n".join(blocks)


def augment_content(message: Dict[str, Any]) -> str:
    """Message text + its attachments, ready to hand to the model.

    With no attachments the original content is returned byte-for-byte, so the
    existing chat pipeline is completely unaffected.
    """
    content = message.get("content", "") or ""
    atts = message.get("attachments") or []
    if not atts:
        return content
    blocks = build_blocks(atts)
    parts = ["The user attached these files for you to read. Use them to answer.", blocks]
    if content.strip():
        parts.append("User message:\n" + content)
    else:
        parts.append("User message: (no extra text — respond about the attached file(s))")
    return "\n\n".join(parts)
