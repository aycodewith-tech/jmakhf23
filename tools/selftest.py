#!/usr/bin/env python3
"""JMAK HF – end-to-end self test.

Opens the real application window, then drives the UI through pywebview's
evaluate_js and asserts on the resulting DOM state.  Prints a report and
exits with a non-zero status if any check fails.

    python tools/selftest.py            # full GUI test
    python tools/selftest.py --headless # backend-only checks (no window)
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import config, hub          # noqa: E402
from app.api import Api              # noqa: E402
from app.config import UI_INDEX, ensure_dirs  # noqa: E402
from app.settings import settings    # noqa: E402

RESULTS = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  →  {detail}" if detail else ""))
    return bool(ok)


# ───────────────────────────── backend only ─────────────────────────────
def headless(api: Api) -> None:
    print("\n[back-end]")
    boot = api.bootstrap()
    check("bootstrap returns ok", boot.get("ok") is True)
    check("app name is JMAK HF", boot["app"]["name"] == "JMAK HF", boot["app"]["name"])
    check("5 themes exposed", len(boot["themes"]) == 5, str(boot["themes"]))
    check("engine importable", bool(boot["engine"]["available"].get("ok")),
          str(boot["engine"]["available"]))
    check("system summary has cpu+ram", bool(boot["system"]["cpu"]) and boot["system"]["ram_gb"] > 0,
          f"{boot['system']['cpu']} / {boot['system']['ram_gb']} GB")
    check("models dir exists", Path(boot["app"]["models_dir"]).is_dir(), boot["app"]["models_dir"])

    t = api.theme_set("aurora")
    check("theme_set works", t.get("ok") and settings.get("theme") == "aurora", str(t))
    check("theme persisted to disk",
          json.loads(config.SETTINGS_FILE.read_text())["theme"] == "aurora")
    api.theme_set("midnight")

    p = api.model_params_set({"temperature": 0.42, "top_k": 17})
    check("model params save", abs(p["params"]["temperature"] - 0.42) < 1e-6 and p["params"]["top_k"] == 17)
    out_of_range = api.model_params_set({"temperature": 99, "top_k": -5})
    check("params are clamped", out_of_range["params"]["temperature"] <= 2.5 and out_of_range["params"]["top_k"] >= 0,
          f"temp={out_of_range['params']['temperature']} top_k={out_of_range['params']['top_k']}")
    api.model_params_reset()
    check("params reset", abs(api.model_params_get()["params"]["temperature"] - 0.7) < 1e-6)

    c = api.chat_new("New chat")
    cid = c["chat"]["id"]
    check("chat created", bool(cid), cid)
    saved = api.chat_save({"id": cid, "title": "New chat", "messages": [
        {"role": "user", "content": "hello there general"}]})
    check("chat saved", saved["ok"] and saved["chat"]["messages"][0]["content"] == "hello there general")
    check("chat auto-titled from first message", saved["chat"]["title"].startswith("hello there"),
          saved["chat"]["title"])
    api.chat_rename(cid, "renamed by selftest")
    check("chat rename", api.chat_get(cid)["chat"]["title"] == "renamed by selftest")
    api.chat_delete(cid)
    check("chat delete", not api.chat_get(cid)["ok"])

    s = api.store_search("qwen2.5", "downloads", 10)
    check("store search reachable", s.get("ok") is True, str(s.get("error", ""))[:120])
    if s.get("results"):
        r0 = s["results"][0]
        check("search returns gguf repos", bool(r0.get("gguf")), r0["repo_id"])
        files = api.store_files(r0["repo_id"])
        check("file listing works", files.get("ok") is True and len(files.get("files", [])) >= 0,
              f"{len(files.get('files', []))} gguf files in {r0['repo_id']}")
    else:
        check("search returns gguf repos", False, "no results (offline?)")

    models = api.models_list()
    check("models list works", models.get("ok") is True, f"{len(models['models'])} installed")


# ───────────────────────────── GUI test ─────────────────────────────
def gui_checks(api: Api, window) -> None:
    def js(expr: str):
        try:
            return window.evaluate_js(expr)
        except Exception as exc:
            return f"__ERR__ {exc}"

    # wait for the front-end to finish booting (store search needs a moment)
    ready = False
    for _ in range(40):
        time.sleep(0.5)
        v = js("!!window.JMAK && document.querySelectorAll('.theme-dot').length")
        if isinstance(v, (int, float)) and v >= 5:
            ready = True
            break
    dots = js("document.querySelectorAll('.theme-dot').length")
    check("front-end booted (JMAK bridge + theme dots)", ready, f"dots={dots}")
    if not ready:
        return

    check("window title", "JMAK HF" in (window.title or ""), window.title)
    check("page title", "JMAK HF" in str(js("document.title")), str(js("document.title")))
    check("app grid rendered", bool(js("!!document.querySelector('#app') && getComputedStyle(document.querySelector('#app')).display")),
          str(js("getComputedStyle(document.querySelector('#app')).display")))
    # 5 nav views since the Downloads section was added
    check("5 nav views", js("document.querySelectorAll('.nav-item').length") == 5,
          str(js("document.querySelectorAll('.nav-item').length")))
    check("theme default applied", js("document.body.dataset.theme") == "midnight",
          str(js("document.body.dataset.theme")))
    check("rounded corners in CSS", "26px" in str(js(
        "getComputedStyle(document.documentElement).getPropertyValue('--radius-xl')")),
        str(js("getComputedStyle(document.querySelector('.composer')).borderRadius")))
    check("composer visible", js("!!document.querySelector('#input')") is True)
    check("model select populated", js("document.querySelector('#model-select').options.length") >= 1,
          str(js("document.querySelector('#model-select').options[0]?.textContent")))
    check("status badges filled", str(js("document.querySelector('#engine-badge').textContent")) != "engine …",
          str(js("document.querySelector('#engine-badge').textContent")))

    # ── theme switching through a real click ──
    before = js("document.body.dataset.theme")
    js("document.querySelector('.theme-dot[data-theme=\"sunrise\"]').click()")
    time.sleep(0.4)
    after = js("document.body.dataset.theme")
    check("theme switches on click", before == "midnight" and after == "sunrise", f"{before} → {after}")
    time.sleep(0.4)
    persisted = json.loads(config.SETTINGS_FILE.read_text(encoding="utf-8")).get("theme")
    check("theme persisted after click", persisted == "sunrise", str(persisted))
    bg = js("getComputedStyle(document.body).backgroundColor")
    check("light theme changes colours", bg not in ("", None), str(bg))
    js("document.querySelector('.theme-dot[data-theme=\"midnight\"]').click()")
    time.sleep(0.4)
    check("theme switches back", js("document.body.dataset.theme") == "midnight")

    # ── view navigation ──
    js("document.querySelector('.nav-item[data-view=\"store\"]').click()")
    time.sleep(0.3)
    check("store view opens", js("!document.querySelector('#view-store').classList.contains('hidden')") is True)
    # the store searches lazily when the view is first opened — wait for it
    cards = 0
    for _ in range(30):
        cards = js("document.querySelectorAll('.repo-card').length") or 0
        if cards:
            break
        time.sleep(0.4)
    banner_txt = str(js("document.querySelector('#store-banner').textContent"))[:60]
    check("store shows model cards", cards > 0, f"{cards} cards · banner='{banner_txt}'")

    js("document.querySelector('.nav-item[data-view=\"models\"]').click()")
    time.sleep(0.5)
    summary_txt = " ".join(str(js("document.querySelector('#models-summary').textContent")).split())[:80]
    check("models view opens", js("!document.querySelector('#view-models').classList.contains('hidden')") is True,
          f"summary: {summary_txt}")

    js("document.querySelector('.nav-item[data-view=\"settings\"]').click()")
    time.sleep(0.5)
    check("settings view opens", js("!document.querySelector('#view-settings').classList.contains('hidden')") is True)
    check("5 theme cards in settings", js("document.querySelectorAll('#theme-grid .theme-card').length") == 5,
          str(js("document.querySelectorAll('#theme-grid .theme-card').length")))
    check("system info table filled", js("document.querySelectorAll('#sys-kv .item').length") >= 6,
          str(js("document.querySelectorAll('#sys-kv .item').length")))

    js("document.querySelector('.nav-item[data-view=\"chat\"]').click()")
    time.sleep(0.3)

    # ── model settings drawer ──
    js("document.querySelector('#btn-params').click()")
    time.sleep(0.8)
    check("model settings drawer opens", js("document.querySelector('#drawer').classList.contains('open')") is True)
    n_params = js("document.querySelectorAll('#drawer-body .param-row').length")
    check("drawer exposes many model settings", isinstance(n_params, (int, float)) and n_params >= 20, f"{n_params} settings")
    # change a slider and save
    js("""(() => { const r = document.querySelector('#drawer-body input[type=range]');
        r.value = 0.35; r.dispatchEvent(new Event('input', {bubbles:true})); })()""")
    js("document.querySelector('[data-action=\"params-save\"]').click()")
    time.sleep(0.9)
    saved_params = json.loads(config.SETTINGS_FILE.read_text(encoding="utf-8"))
    temp_now = saved_params.get("model", {}).get("temperature")
    where = "global"
    for _mk, _mv in (saved_params.get("per_model") or {}).items():
        if _mv.get("temperature") is not None:
            temp_now, where = _mv["temperature"], f"per-model ({_mk})"
    check("slider edit saved to disk", abs(float(temp_now) - 0.35) < 1e-6,
          f"temperature={temp_now} · {where}")

    # ── composer behaviour ──
    js("""(() => { const i = document.querySelector('#input');
        i.value = 'Hello from the self test'; i.dispatchEvent(new Event('input', {bubbles:true})); })()""")
    h = js("document.querySelector('#input').style.height")
    check("composer auto-grows", bool(h), str(h))

    # ── responsive layout check ──
    w = js("window.innerWidth")
    check("viewport has an usable width", isinstance(w, (int, float)) and w > 600, f"{w}px")
    cols = js("getComputedStyle(document.querySelector('#app')).gridTemplateColumns")
    check("two-pane layout active", isinstance(cols, str) and "px" in cols, str(cols))


def main() -> int:
    ensure_dirs()
    api = Api()
    headless(api)

    if "--headless" in sys.argv:
        return report()

    import webview  # type: ignore
    ui = settings.get("ui", {}) or {}
    window = webview.create_window(
        "JMAK HF — self test", url=str(UI_INDEX), js_api=api,
        width=1280, height=840, min_size=(980, 640), background_color="#080b12",
    )
    api.bind_window(window)

    def worker() -> None:
        try:
            gui_checks(api, window)
        except Exception as exc:
            import traceback
            check("gui test crashed", False, f"{exc}\n{traceback.format_exc()[-500:]}")
        finally:
            time.sleep(0.6)
            try:
                api.engine.unload()
            except Exception:
                pass
            try:
                window.destroy()
            except Exception:
                pass

    webview.start(worker)
    return report()


def report() -> int:
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [(n, d) for n, ok, d in RESULTS if not ok]
    print("\n" + "=" * 66)
    print(f"JMAK HF self test: {passed}/{len(RESULTS)} checks passed")
    if failed:
        print("Failures:")
        for n, d in failed:
            print(f"  · {n} — {d}")
    print("=" * 66)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
