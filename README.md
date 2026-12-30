# JMAK HF

A professional, offline-first AI chat app for HuggingFace **GGUF** models, built with
**Python + pywebview**. It runs in its own native window on **macOS, Windows and Linux**,
downloads models straight from HuggingFace, and keeps working with no internet at all.

---

## Highlights

* **Own native window** — pywebview uses the OS web engine (WebKit / WebView2 / GTK-Qt).
  No Chromium bundle, no Electron, no browser tab.
* **HuggingFace model store** — search millions of GGUF repositories, browse the files of a
  repo with their sizes and quantisations, and download + install in one click.
* **Fast local inference** — llama.cpp (`llama-cpp-python`) with streaming tokens, real
  tokens/second, time-to-first-token and context usage.
* **Works offline** — once a model is installed, chatting needs no network. The store caches
  its last results so it still opens when you are disconnected.
* **5 themes** — Midnight, Aurora, Graphite, Sunrise, Ocean. Instant switch, remembered.
* **26 model settings** — temperature, top-p, top-k, min-p, typical-p, TFS-Z, repeat
  penalty, presence/frequency penalty, Mirostat 1/2, max tokens, seed, stop sequences,
  context size, batch size, CPU threads, GPU layers, flash attention, mmap, mlock,
  chat template, system prompt, streaming. Saved globally **and per model**.
* **Chat management** — auto-titled conversations, pin, rename, delete, regenerate,
  copy, markdown rendering with code blocks and copy buttons.
* **File attachments** — attach documents to a message with the paper-clip button or by
  dragging them onto the composer. Text, code, CSV/TSV, JSON, XML, `.docx`, `.pdf` are read
  and handed to the model as context (PDF via PyPDF2/pdfminer if installed). Attachments are
  stored on the message, so follow-ups and Regenerate still see them.
* **Downloads that never stop** — every model download is described by a job file and run by
  its own detached worker process, so it keeps going after you close the window or quit the
  app. The new **Downloads** section shows live progress, MB/s, ETA, Cancel / Resume /
  Remove, and re-attaches to anything still running when you reopen the app; interrupted
  downloads resume from their `.part` file.
* **Smart hardware defaults** — detects physical cores, RAM and GPU and picks safe settings,
  then tells you which quantisation fits your machine.

---

## Install

### 1. Get the folder
Put the project folder anywhere (for example `~/Downloads/Hugginface Harness`).

### 2. Install the dependencies

macOS / Linux:

```bash
cd "Hugginface Harness"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Windows:

```bat
cd "Hugginface Harness"
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

> `llama-cpp-python` compiles from source on machines without a prebuilt wheel
> (takes a few minutes). On macOS with Apple Silicon, Metal is enabled automatically.
> On Windows/Linux with an NVIDIA card you can speed it up with a CUDA build:
> `CMAKE_ARGS="-DGGML_CUDA=on" pip install llama-cpp-python --force-reinstall --no-cache-dir`

### 3. Start it

Any of these:

* macOS: double-click **`JMAK HF.command`**, or `open "JMAK HF.app"`
* Windows: double-click **`JMAK HF.bat`**
* Linux: run **`./jmak-hf.sh`** (or copy `jmak-hf.desktop` to `~/.local/share/applications/`)
* Any OS from a terminal: `python run.py`

Useful flags:

```bash
python run.py --check          # print an environment report
python run.py --install-deps   # install every dependency automatically
python run.py --version
```

---

## First run

1. The app opens on the **Model store** and shows the most downloaded GGUF models.
2. Click a repository (for example `Qwen/Qwen2.5-0.5B-Instruct-GGUF`), pick a quantisation
   (`Q4_K_M` is the usual sweet spot) and press **Download**.
3. The file lands in your models folder and shows up in **My models**.
4. Press **Load & chat**, then type. That's it — from now on it works with Wi-Fi off.

Sizes to aim for, based on your RAM (the app shows the same recommendation in Settings):

* 8 GB RAM → 0.5B–1.5B models, `Q4_K_M`
* 16 GB RAM → 3B–8B models, `Q4_K_M`
* 32 GB RAM → up to 13B, `Q5_K_M` / `Q6_K`
* 48 GB+ → larger models and `Q8_0`

---

## Where your stuff is stored

Everything lives in a per-user folder so the app is portable and private:

* macOS: `~/Library/Application Support/JMAK HF/`
* Windows: `%LOCALAPPDATA%\JMAK HF\`
* Linux: `~/.local/share/jmak-hf/`

Inside it:

* `models/` — your GGUF files
* `chats/` — one JSON file per conversation
* `cache/` — installed-model index and the offline store cache
* `settings.json` — theme, UI options, model parameters, HuggingFace token
* `logs/` — `jmak-hf.log`

Set `JMAKHF_HOME=/some/path` before launching to relocate everything.

---

## Keyboard shortcuts

* `Enter` — send (turn this off in Settings → Chat behaviour)
* `Shift+Enter` — new line
* `Cmd/Ctrl+K` or `Cmd/Ctrl+N` — new chat
* `Cmd/Ctrl+,` — settings
* `Esc` — close the model-settings drawer / file dialog

---

## The interface

**Sidebar** — brand, new chat, five destinations (Chat, Model store, My models,
Downloads, Settings), the conversation list and a live model pill plus badges for
online/offline, engine status and RAM. The Downloads entry carries a badge with the
number of transfers running right now.

**Chat** — welcome cards on an empty conversation, streaming replies with a caret,
timings under each answer, copy/regenerate, stop button while generating, and a
composer that grows with your text. The paper-clip button attaches files: they appear as
chips above the composer (name, size, extracted characters, ≈ tokens) with a ✕ to remove
them, and as chips on the sent message.

**Model store** — search box, sort selector (downloads, likes, trending, recently
updated), quick chips, and cards showing downloads, likes, tags and whether a repo
is already in your library. Clicking a card lists every `.gguf` in that repository with
its size, quantisation and free-space warning; downloads show a progress bar with MB/s
and ETA and can be cancelled.

**My models** — every installed model with size, quantisation, source repo and path;
load/eject, favourite, per-model settings and delete (with confirmation).

**Downloads** — every download, live: file name, repository, state badge
(Queued / Starting / Downloading / Installed / Cancelled / Interrupted / Failed),
progress bar, transferred/total, MB/s, ETA, Resume / Cancel / Remove. Downloads are run by
a detached worker process (`app/download_worker.py`) and tracked in
`<data>/downloads/jobs/*.json`, so closing JMAK HF does **not** stop them; reopen the app
and the section re-attaches to whatever is still running. "Clear finished" tidies the list.

**Model settings drawer** — 26 controls grouped into Sampling, Repetition control,
Length, Context & performance and Advanced. Changes save to the selected model and
reload it automatically when a load-time option changed.

**Settings** — theme picker, text size, animations, code wrapping, chat behaviour,
models folder, engine install/refresh, HuggingFace token, connection test, full device
report and a one-click reset.

---

## Architecture

```
run.py                  launcher (venv bootstrap, environment check, CLI flags)
app/
  main.py               creates the pywebview window, saves window size on exit
  api.py                the JS-facing API (all long work happens on worker threads)
  engine.py             llama.cpp wrapper: load, stream, cancel, context fitting
  hub.py                HuggingFace search, file listing, resumable downloads
  registry.py           installed-model index derived from the models folder
  chats.py              conversation persistence
  settings.py           settings model, validation and clamping
  hardware.py           CPU / RAM / GPU detection and recommended defaults
  config.py             cross-platform paths and constants
  ui/
    index.html
    css/themes.css      5 themes (CSS custom properties)
    css/app.css         layout, components, animations
    js/markdown.js      offline markdown renderer
    js/app.js           state, rendering, IPC with the backend
tools/
  selftest.py           back-end + GUI self test (46 checks)
  model_test.py         download + generate + offline proof (19 checks)
  gui_chat_test.py      real chat through the UI (18 checks)
  gui_store_test.py     real download through the store UI (11 checks)
  make_mac_app.sh       builds JMAK HF.app (macOS bundle)
  make_icon.py          generates the app icon
```

Data flow: JavaScript calls `pywebview.api.<method>()`; Python does the work on a
thread and pushes results back with `window.JMAK.on*()` callbacks. Streamed tokens are
coalesced and flushed every ~45 ms so the UI stays smooth even at high token rates.

---

## Performance notes

* CPU threads default to the **physical core count** and the batch thread count is
  matched to it. This matters: `llama-cpp-python` otherwise uses every logical thread
  for prompt evaluation, which on hyper-threaded CPUs can make the first token ~30×
  slower (measured on this machine: 10.2 s vs 0.27 s).
* Batch size 256 is the default; 128–256 is usually optimal on CPUs.
* `GPU layers` is 0 (pure CPU) by default, which works on every OS. If you installed a
  CUDA/Metal/Vulkan build, raise it (e.g. 99) in the model settings drawer.
* Reference numbers on an Intel i5-8257U (4 cores), Qwen2.5-0.5B-Instruct Q4_K_M:
  model load 0.65 s, first token 0.25 s, generation ~34 tokens/s.

---

## Testing

```bash
.venv/bin/python tools/selftest.py --headless   # back-end only, ~10 s
.venv/bin/python tools/selftest.py              # back-end + GUI, ~40 s
.venv/bin/python tools/model_test.py --all      # download, generate, offline proof
.venv/bin/python tools/gui_chat_test.py         # real chat in the real window
.venv/bin/python tools/gui_store_test.py        # real download in the real store UI
.venv/bin/python tools/gui_attach_test.py       # file attachments in the real window
.venv/bin/python tools/download_survive_test.py # download survives the app being killed
.venv/bin/python tools/gui_downloads_test.py    # Downloads section, close + reopen
```

Every test prints PASS/FAIL per check and exits non-zero on failure.

---

## Troubleshooting

**"Inference engine (llama-cpp-python) is not installed"**
Open Settings → Models & storage and press **Install engine**, or run
`.venv/bin/python -m pip install llama-cpp-python`.

**The window is blank on Linux**
Install a web engine: `sudo apt install python3-gi gir1.2-webkit2-4.1` (GTK + WebKit2)
or `python3-pyqt5.qtwebengine`. The app falls back to a local HTTP server automatically.

**A repository says it is gated**
Create a HuggingFace read token and paste it in Settings → HuggingFace.

**Download is slow**
The speed depends on HuggingFace's CDN. Cancelled or interrupted downloads resume
from where they stopped when you press Download again.

**Model fails to load with a GPU error**
Set `GPU layers` back to 0 in the model settings drawer — pure CPU always works.
