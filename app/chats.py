"""Conversation storage – one JSON file per chat, works fully offline."""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import CHATS_DIR, ensure_dirs


class ChatStore:
    def __init__(self, folder: Optional[Path] = None):
        ensure_dirs()
        self._lock = threading.RLock()
        self.dir = Path(folder) if folder else CHATS_DIR
        self.dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ utils
    def _path(self, chat_id: str) -> Path:
        safe = "".join(c for c in str(chat_id) if c.isalnum() or c in "-_")
        return self.dir / f"{safe}.json"

    def new_id(self) -> str:
        return uuid.uuid4().hex[:12]

    # ------------------------------------------------------------------- read
    def list(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        with self._lock:
            for f in self.dir.glob("*.json"):
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    continue
                msgs = d.get("messages") or []
                out.append({
                    "id": d.get("id") or f.stem,
                    "title": d.get("title") or "New chat",
                    "created": d.get("created", 0),
                    "updated": d.get("updated", 0),
                    "message_count": len(msgs),
                    "model_key": d.get("model_key", ""),
                    "preview": (msgs[0].get("content", "")[:90] if msgs else ""),
                    "pinned": bool(d.get("pinned", False)),
                })
            out.sort(key=lambda c: (-int(c.get("pinned", False)), -c["updated"]))
        return out

    def get(self, chat_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            p = self._path(chat_id)
            if not p.exists():
                return None
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return None

    # ------------------------------------------------------------------ write
    def create(self, title: str = "New chat", model_key: str = "") -> Dict[str, Any]:
        with self._lock:
            now = time.time()
            chat = {
                "id": self.new_id(),
                "title": title or "New chat",
                "created": now,
                "updated": now,
                "model_key": model_key,
                "pinned": False,
                "messages": [],
            }
            self._write(chat)
            return chat

    def save(self, chat: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            chat["updated"] = time.time()
            if not chat.get("id"):
                chat["id"] = self.new_id()
            if chat.get("messages") and (not chat.get("title") or chat.get("title") == "New chat"):
                first_user = next((m for m in chat["messages"] if m.get("role") == "user"), None)
                if first_user:
                    chat["title"] = self._auto_title(first_user.get("content", ""))
            self._write(chat)
            return chat

    @staticmethod
    def _auto_title(text: str) -> str:
        t = " ".join((text or "").split())
        return (t[:42] + "…") if len(t) > 42 else (t or "New chat")

    def _write(self, chat: Dict[str, Any]) -> None:
        p = self._path(chat["id"])
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(chat, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)

    def rename(self, chat_id: str, title: str) -> Dict[str, Any]:
        with self._lock:
            chat = self.get(chat_id)
            if not chat:
                return {"ok": False, "error": "chat not found"}
            chat["title"] = (title or "New chat").strip()[:80] or "New chat"
            self._write(chat)
            return {"ok": True, "chat": chat}

    def pin(self, chat_id: str, pinned: bool) -> Dict[str, Any]:
        with self._lock:
            chat = self.get(chat_id)
            if not chat:
                return {"ok": False, "error": "chat not found"}
            chat["pinned"] = bool(pinned)
            self._write(chat)
            return {"ok": True}

    def delete(self, chat_id: str) -> Dict[str, Any]:
        with self._lock:
            p = self._path(chat_id)
            if p.exists():
                p.unlink()
                return {"ok": True}
            return {"ok": False, "error": "chat not found"}

    def delete_all(self) -> Dict[str, Any]:
        with self._lock:
            n = 0
            for f in self.dir.glob("*.json"):
                try:
                    f.unlink(); n += 1
                except Exception:
                    pass
            return {"ok": True, "deleted": n}

    def export_markdown(self, chat_id: str) -> str:
        chat = self.get(chat_id)
        if not chat:
            return ""
        lines = [f"# {chat.get('title', 'Chat')}", ""]
        for m in chat.get("messages", []):
            role = m.get("role", "user").capitalize()
            lines.append(f"**{role}**")
            lines.append("")
            lines.append(m.get("content", ""))
            lines.append("")
        return "\n".join(lines)
