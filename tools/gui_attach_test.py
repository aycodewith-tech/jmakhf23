#!/usr/bin/env python3
"""JMAK HF – GUI file-attachment test.

Opens the real window, loads the installed model through the UI, attaches a
text file (and a .docx and a .pdf) through the composer's paper-clip button,
checks the chips, sends a question and verifies that the *real* model answers
from the attached text — then checks the attachment metadata is saved with the
conversation.

The native file dialog itself cannot be clicked by a script, so
`Api.attachments_pick` (the only thing that opens the dialog) is replaced by a
stub that returns real attachment records.  Everything else — the button, the
tray, the chips, the send path, the prompt, the model, the saved chat — is the
real, unmodified application flow.

    python tools/gui_attach_test.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api import Api                              # noqa: E402
from app.config import CHATS_DIR, UI_INDEX, ensure_dirs  # noqa: E402

RESULTS = []
FIXTURES = ROOT / ".scratch" / "att"


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  →  {detail}" if detail else ""))
    return bool(ok)


def make_fixtures() -> dict:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    txt = FIXTURES / "notes.txt"
    txt.write_text("Project Phoenix\nBudget: 42,000 USD\nDeadline: 2026-03-15\n"
                   "Owner: Dana Whitfield\n", encoding="utf-8")
    body = txt.read_text(encoding="utf-8")
    return {"txt": txt, "bytes": txt.stat().st_size, "chars": len(body)}


def main() -> int:
    ensure_dirs()
    fx = make_fixtures()
    api = Api()

    # Pick whatever picker stub the test wants to use for the next click.
    pending = {"files": [str(fx["txt"])]}

    def fake_pick():
        return api.attachments_add_paths(list(pending["files"]))

    api.attachments_pick = fake_pick      # only the native dialog is stubbed

    import webview  # type: ignore
    window = webview.create_window(
        "JMAK HF — gui attachment test", url=str(UI_INDEX), js_api=api,
        width=1280, height=860, min_size=(980, 640), background_color="#080b12")
    api.bind_window(window)

    def js(expr):
        try:
            return window.evaluate_js(expr)
        except Exception as exc:
            return f"__ERR__ {exc}"

    def wait(pred, timeout=60, interval=0.4):
        end = time.time() + timeout
        while time.time() < end:
            v = pred()
            if v:
                return v
            time.sleep(interval)
        return None

    created_chat = {"id": ""}

    def worker() -> None:
        try:
            booted = wait(lambda: js("document.querySelectorAll('.theme-dot').length") == 5, 30)
            check("front-end booted", bool(booted))

            check("attach button exists in the composer",
                  js("!!document.querySelector('#btn-attach')") is True)
            check("attachments tray starts hidden",
                  js("document.querySelector('#attach-tray').classList.contains('hidden')") is True)

            # ── 1. fresh chat ──
            js("document.querySelector('.new-chat').click()")
            time.sleep(0.6)
            listed = api.chat_list().get("chats") or []
            created_chat["id"] = listed[0]["id"] if listed else ""

            # ── 2. click the paper-clip → chip appears ──
            js("document.querySelector('#btn-attach').click()")
            chips = wait(lambda: js("document.querySelectorAll('#attach-tray .attach-chip').length") or 0, 20)
            check("attach button adds a file chip to the tray", chips == 1, f"{chips} chip(s)")
            check("tray is visible once a file is attached",
                  js("document.querySelector('#attach-tray').classList.contains('hidden')") is False)
            name = str(js("document.querySelector('#attach-tray .ac-name').textContent"))
            meta = str(js("document.querySelector('#attach-tray .ac-meta').textContent"))
            badge = str(js("document.querySelector('#attach-tray .ac-icon').textContent"))
            check("chip shows the file name", name == "notes.txt", name)
            check("chip shows size + extracted characters + tokens",
                  f"{fx['bytes']} B" in meta and f"{fx['chars']} chars" in meta, meta)
            check("chip shows a file-type badge", badge.strip() == "TXT", badge)

            # ── 3. remove works ──
            js("document.querySelector('#attach-tray .ac-x').click()")
            gone = wait(lambda: js("document.querySelectorAll('#attach-tray .attach-chip').length") == 0, 10)
            check("✕ removes the attachment", bool(gone))
            check("tray hides again when empty",
                  js("document.querySelector('#attach-tray').classList.contains('hidden')") is True)

            # ── 4. attach again + docx + pdf in one go ──
            docx = FIXTURES / "notes.docx"
            pdf = FIXTURES / "notes.pdf"
            pending["files"] = [str(fx["txt"])]
            js("document.querySelector('#btn-attach').click()")
            wait(lambda: js("document.querySelectorAll('#attach-tray .attach-chip').length") == 1, 15)
            if docx.exists():
                pending["files"] = [str(docx), str(pdf)] if pdf.exists() else [str(docx)]
                js("document.querySelector('#btn-attach').click()")
                n_extra = 2 if pdf.exists() else 1
                wait(lambda: js("document.querySelectorAll('#attach-tray .attach-chip').length") == 1 + n_extra, 15)
                kinds = str(js("[...document.querySelectorAll('#attach-tray .attach-chip')].map(c => c.querySelector('.ac-icon').textContent.trim()).join(',')"))
                check("docx + pdf attachments are read too", "DOC" in kinds and "PDF" in kinds, kinds)
            # keep only the plain text file for the question so the answer stays deterministic
            js("""(() => {
                const chips = [...document.querySelectorAll('#attach-tray .attach-chip')];
                chips.forEach(c => { if (c.querySelector('.ac-name').textContent.trim() !== 'notes.txt') c.querySelector('.ac-x').click(); });
                return true; })()""")
            wait(lambda: js("document.querySelectorAll('#attach-tray .attach-chip').length") == 1, 10)
            check("tray back to just notes.txt",
                  str(js("document.querySelector('#attach-tray .ac-name').textContent")) == "notes.txt")

            # ── 5. load the model through the UI ──
            picked = js("""(() => {
                const s = document.querySelector('#model-select');
                if (!s.options.length || !s.value) return 'no-model';
                s.dispatchEvent(new Event('change', {bubbles: true}));
                return s.options[s.selectedIndex].textContent;
            })()""")
            check("model selected in the UI", picked not in ("no-model", None), str(picked))
            loaded = wait(lambda: js("!!document.querySelector('.model-pill .dot.loaded')"), 120)
            check("model loads through the UI", bool(loaded),
                  str(js("document.querySelector('#model-pill-name').textContent")))
            if not loaded:
                return

            # ── 6. ask a question about the attached file ──
            js("""(() => {
                const i = document.querySelector('#input');
                i.value = 'Using the attached file, what is the budget and the deadline? Answer in one short sentence.';
                i.dispatchEvent(new Event('input', {bubbles: true}));
                document.querySelector('#btn-send').click();
                return true;
            })()""")
            time.sleep(1.0)
            check("user message rendered", js("document.querySelectorAll('.message.user').length") >= 1,
                  str(js("document.querySelectorAll('.message.user').length")))
            check("composer tray is cleared after sending",
                  js("document.querySelectorAll('#attach-tray .attach-chip').length") == 0)
            check("sent message shows the attachment chip",
                  js("document.querySelectorAll('.message.user .msg-files .msg-file').length") >= 1,
                  str(js("document.querySelector('.message.user .msg-file')?.textContent || 'none'")))

            def reply_len():
                v = js("(document.querySelector('.message.assistant .bubble')?.dataset.raw || '').length")
                return v if isinstance(v, (int, float)) else 0

            grew = wait(lambda: reply_len() > 0, 90, 0.3)
            check("assistant starts replying", bool(grew), f"{reply_len()} chars")
            done = wait(lambda: js("document.querySelector('#btn-stop').classList.contains('hidden')") is True, 240)
            check("generation finishes", bool(done))

            reply = str(js("document.querySelector('.message.assistant .bubble')?.dataset.raw || ''"))
            print(f"      reply → {reply[:220]!r}")
            low = reply.lower().replace(",", "").replace(" ", "")
            check("the model read the budget out of the attachment", "42000" in low,
                  "42,000 found" if "42000" in low else reply[:140])
            check("the model read the deadline out of the attachment",
                  "2026-03-15" in low or "march152026" in low or "15march2026" in low,
                  "2026-03-15 found" if ("2026-03-15" in low or "march152026" in low) else reply[:140])

            # ── 7. the attachment metadata is persisted with the chat ──
            listed = api.chat_list().get("chats") or []
            newest = listed[0]["id"] if listed else created_chat["id"]
            created_chat["id"] = newest
            saved = api.chat_get(newest).get("chat") if newest else None
            on_disk = None
            try:
                on_disk = json.loads((Path(CHATS_DIR) / f"{newest}.json").read_text(encoding="utf-8"))
            except Exception:
                pass
            ok_saved = bool(on_disk and on_disk.get("messages") and
                            any(m.get("attachments") for m in on_disk["messages"]))
            check("chat file on disk stores the attachment metadata", ok_saved,
                  json.dumps(on_disk["messages"][0].get("attachments", [{}])[0].get("name")) if ok_saved else "none")
            if ok_saved:
                att = next(m for m in saved["messages"] if m.get("attachments"))["attachments"][0]
                check("stored attachment keeps name + char count + tokens",
                      att.get("name") == "notes.txt" and (att.get("chars") or 0) > 40 and (att.get("tokens") or 0) > 0,
                      f"{att.get('chars')} chars · {att.get('tokens')} tokens")
            # ── 8. a follow-up without attachments still sees the file (history) ──
            js("""(() => {
                const i = document.querySelector('#input');
                i.value = 'And who owns the project? One word.';
                i.dispatchEvent(new Event('input', {bubbles: true}));
                document.querySelector('#btn-send').click();
                return true;
            })()""")
            wait(lambda: js("document.querySelectorAll('.message.assistant').length") >= 2, 30)
            wait(lambda: js("document.querySelector('#btn-stop').classList.contains('hidden')") is True, 240)
            reply2 = str(js("(document.querySelectorAll('.message.assistant')[1]?.querySelector('.bubble')?.dataset.raw) || ''"))
            print(f"      follow-up reply → {reply2[:160]!r}")
            check("follow-up answer uses the attachment from history",
                  "dana" in reply2.lower() or "whitfield" in reply2.lower(), reply2[:120])
        except Exception as exc:
            import traceback
            check("attachment test crashed", False, f"{exc}\n{traceback.format_exc()[-600:]}")
        finally:
            try:
                cid = created_chat.get("id")
                if cid:
                    api.chats.delete(cid)
            except Exception:
                pass
            time.sleep(0.4)
            try:
                window.destroy()
            except Exception:
                pass

    webview.start(worker)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [(n, d) for n, ok, d in RESULTS if not ok]
    print("\n" + "=" * 66)
    print(f"JMAK HF attachment test: {passed}/{len(RESULTS)} checks passed")
    for n, d in failed:
        print(f"  · FAILED: {n} — {d}")
    print("=" * 66)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
