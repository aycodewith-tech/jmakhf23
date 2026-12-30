# JMAK HF

### Local GGUF chat for HuggingFace models

![Python](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-informational)
![GUI](https://img.shields.io/badge/GUI-pywebview-4B8BBE)
![Engine](https://img.shields.io/badge/engine-llama.cpp-black)
![Offline](https://img.shields.io/badge/offline-100%25%20local-2ea44f)
![Version](https://img.shields.io/badge/version-1.0.0-blue)
![License](https://img.shields.io/badge/license-MIT-2ea44f)

**JMAK HF is a private, offline-first AI chat desktop app for HuggingFace GGUF models.**
It runs in its own native window, downloads models straight from HuggingFace, installs
them into your own library, and then answers questions on your machine with the Wi-Fi
turned off — no cloud, no account, no telemetry.

> Everything is local. Your prompts, your chats and your model files never leave the
> computer unless you ask the app to fetch a model.

A complete local LLM workstation in one window: search a model repository, pick a
quantisation, download it with live speed and ETA, load it into `llama.cpp`, chat with
streamed answers, attach your documents, and tune 29 engine parameters per model.

<p align="center">
  <img src="screenshots/chat-answer.png" alt="JMAK HF answering a question with a local Qwen2.5 model" width="900">
</p>

---

## Contents

- [Screenshots](#screenshots)
- [Why JMAK HF](#why-jmak-hf)
- [Feature tour](#feature-tour)
- [Requirements](#requirements)
- [Install](#install)
- [Run it](#run-it)
- [First run](#first-run)
- [Choosing a model](#choosing-a-model)
- [Where your stuff is stored](#where-your-stuff-is-stored)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [Interface tour](#interface-tour)
- [Architecture](#architecture)
- [Performance notes](#performance-notes)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Known limitations](#known-limitations)
- [License](#license)
- [Credits](#credits)

---

## Screenshots

Every image below is a grab of the real running window — not a mock-up. They live in
[screenshots/](screenshots/) and can be regenerated with
`python tools/make_screenshots.py`, which drives the interface and captures the window
itself.

### Chat

![Chat: a streamed answer with tokens per second and timings](screenshots/chat-answer.png)

A real answer from `Qwen2.5-0.5B-Instruct-GGUF` running on the machine with the network
off. Under each reply: token count, tokens per second and the time it took. The sidebar
keeps every conversation, auto-titled from your first message.

![Chat: the welcome screen](screenshots/chat-welcome.png)

An empty conversation opens on the welcome screen, with one-click cards for the things you
are most likely to want next — browse the store, load a model, attach a document, pick a
theme.

### File attachments

![Chat: a file attached to a message and answered from its contents](screenshots/chat-attachments.png)

`project-phoenix.md` attached to the message and answered from its own contents. The chip
stays on the message, so follow-up questions and **Regenerate** still see the file.

![Chat: attachment chips above the composer](screenshots/chat-attachments-tray.png)

Picked files wait above the composer with their type, size, extracted characters and token
estimate. Remove one with the ✕ before sending, or just press send.

### Model store

![Model store: search results from HuggingFace](screenshots/model-store.png)

Search the HuggingFace GGUF catalogue, sort by downloads, likes, trending or recently
updated, or use one of the quick chips.

![Model store: the file list of one repository](screenshots/store-files.png)

Opening a repository lists every `.gguf` file with its size and quantisation. Files you
already have are marked **Installed**; the rest download in one click.

### Downloads

![Downloads: a transfer in progress with speed and ETA](screenshots/downloads.png)

Every transfer, live: state, progress, megabytes transferred, MB/s, ETA, and
**Cancel** / **Resume** / **Remove**. Close the app and the worker keeps going.

### My models

![My models: everything installed on this machine](screenshots/my-models.png)

Everything installed on the machine with its size, quantisation, source repository and
state. Load, eject, favourite, import a local `.gguf`, or delete.

### Model settings

![Model settings: the per-model parameter drawer](screenshots/model-settings.png)

Twenty-five live controls per model — sampling, repetition control, length, context and
performance — saved per model and applied on the next message.

### Settings

![Settings: themes, interface, chat behaviour, models and engine](screenshots/settings.png)

Themes, text size, animations, code wrapping, chat behaviour, the models folder, the
engine installer, the HuggingFace token and a full device report.

### Five themes

![The same conversation in all five themes](screenshots/themes.png)

Midnight, Aurora, Graphite, Sunrise and Ocean — the whole app re-skins instantly and the
choice is remembered. Individual full-size grabs:
[midnight](screenshots/chat-answer.png) ·
[aurora](screenshots/theme-aurora.png) ·
[graphite](screenshots/theme-graphite.png) ·
[sunrise](screenshots/theme-sunrise.png) ·
[ocean](screenshots/theme-ocean.png).

---

## Why JMAK HF

- **Your data stays yours** — models, chats, attachments and settings all live in a
  per-user folder on your disk. Chat works with the network blocked.
- **One window, no browser tab, no Electron** — the interface is HTML/CSS/JS rendered by
  pywebview through the operating system's own web engine (WebKit on macOS, WebView2 on
  Windows, GTK/WebKit2 or Qt WebEngine on Linux). The whole Python runtime is about
  120 MB instead of the several hundred MB a Chromium bundle costs.
- **A real model manager, not just a chat box** — search, browse files per repository,
  see quantisations and free-space warnings, download, resume, favourite, import a local
  `.gguf` from disk, and delete.
- **Downloads are not tied to the window** — close the app mid-transfer and the download
  keeps going. Reopen it and the Downloads section picks up exactly where the transfer is.

---

## Feature tour

### Native application window

The app opens as **JMAK HF** with its own title bar, remembers its window size between
launches, and can be closed to the desktop like any other application. No terminal has to
stay open and no browser is involved.

### HuggingFace model store

- Search GGUF repositories on HuggingFace with sort options for downloads, likes, trending
  and recently updated, plus quick chips for popular families (Qwen 2.5, Llama 3, Gemma,
  Phi-3, Mistral, SmolLM, TinyLlama, DeepSeek).
- Open a repository to see every `.gguf` file in it with its size and quantisation, and a
  warning when the file will not fit in your free disk space.
- Every card shows downloads, likes, how many GGUF files the repository holds, its
  tags, a `gated` tag when access is restricted, and an `in library` tag when you
  already own a model from it.
- **Offline tolerant** — search results and file lists are cached on disk, so the store
  still opens and shows what it knew the last time you were online.

### Downloads that survive closing the app

This is the part most desktop wrappers get wrong. In JMAK HF each download is a small job
record plus its own detached worker process:

- The transfer keeps running after you close the window, and even after the app process is
  killed. It is a separate operating-system process, not a thread inside the UI.
- The **Downloads** section lists every job live: file name, repository, state, progress
  bar, transferred/total, megabytes per second, ETA.
- States are explicit: `queued`, `starting`, `downloading`, `installed`, `cancelled`,
  `interrupted`, `error`.
- **Cancel**, **Resume** and **Remove** per job, plus **Clear finished** and **Open folder**.
- Interrupted or cancelled transfers resume from their `.part` file instead of starting
  over, and the finished file is verified against the size HuggingFace advertised.
- Up to **3 downloads run at once**; the rest queue and start automatically.
- A per-destination lock makes it impossible for two workers to append to the same file, so
  a double click can never corrupt a download.
- One toast per result — a finished, failed or cancelled download announces itself exactly
  once, and never repeats after you reopen the app.

### Fast local inference

- Powered by **`llama.cpp`** through `llama-cpp-python`, with token streaming so words
  appear as they are generated.
- Per-reply statistics: tokens per second, time to first token and context usage.
- **Stop** cancels generation mid-stream; **Regenerate** re-runs the last answer.
- CPU threads default to the **physical core count** with the batch thread count matched to
  it. This is deliberate: `llama-cpp-python` otherwise uses every logical thread for prompt
  evaluation, which on hyper-threaded CPUs made the first token ~30× slower in my own
  measurements (10.2 s vs 0.27 s).
- **Any architecture your engine knows.** The app reads the architecture straight out of
  the GGUF header, so models such as `qwen2`, `qwen35`, `gemma4` and friends load and
  stream normally. If a model uses an architecture newer than your installed engine, you
  get a plain-English message naming the architecture, with a one-click **Install engine**
  in Settings instead of a silent failure.

### Complete model settings

29 engine parameters, 25 of them exposed as live controls in the model settings drawer,
grouped into five sections:

- **Sampling** — temperature, top-p, top-k, min-p.
- **Repetition control** — repeat penalty, presence penalty, frequency penalty.
- **Length** — max new tokens, seed (fixed seed = reproducible answers).
- **Context and performance** — context size, batch size, CPU threads, GPU layers, flash
  attention, memory-map file, lock in RAM.
- **Advanced** — Mirostat 1/2 with target τ and rate η, typical-p, TFS-Z, chat template,
  stream tokens, stop sequences, system prompt.

The remaining four (repeat window, micro-batch, tokens to keep, context overflow strategy)
are tuned automatically. Every value is validated and clamped, saved **globally and per
model**, and a change to a load-time option reloads the model automatically. **Reset** puts
all parameters back to the defaults for that model.

### File attachments

- Attach documents with the paper-clip button or by **dragging files onto the composer**.
- Plain text, markdown, logs, config files and source code are read directly; `.csv` and
  `.tsv` tables, `.json`, `.xml` and `.yaml` too.
- `.docx`, `.odt` and `.epub` are unpacked and their text extracted; `.pdf` is read with
  PyPDF2 or pdfminer (both are already present in the bundled environment).
- Images and other binaries are accepted but labelled honestly: a text-only GGUF model
  cannot look at a picture.
- Each chosen file appears as a chip above the composer with its type, name, size,
  extracted characters and approximate token cost, and a ✕ to drop it.
- Limits: 64 MB per file, 24,000 characters per file and 48,000 characters per message.
- Attachments are stored on the message, so **Regenerate** and follow-up questions still
  see the document.

### Chat management

- Conversations are saved to disk as you go, titled automatically from your first message,
  and can be pinned, renamed, deleted, exported as Markdown, copied or regenerated.
- Markdown rendering with headings, lists, quotes, links, inline code and fenced code
  blocks with per-block copy buttons — rendered offline by the app's own renderer.
- Streaming replies with a caret, a stop button while generating, and timings under each
  answer (can be switched off).
- Welcome cards on an empty conversation to get you started.

### Five themes, smooth by design

- **Midnight** — deep blue night.
- **Aurora** — violet and teal.
- **Graphite** — monochrome dark.
- **Sunrise** — warm light.
- **Ocean** — cool light.

Rounded corners, soft transitions and animated state changes throughout. The theme is
switched instantly from Settings and remembered between launches; text size, code
wrapping, smooth scrolling, compact sidebar, sidebar width and animations are all
adjustable.

### Hardware aware

On first launch the app detects your CPU, physical cores, total and available RAM and your
GPU, then picks safe settings and tells you which quantisation fits your machine. `GPU
layers` stays at 0 (pure CPU) by default, because that works on every operating system;
raise it if you have a CUDA, Metal or Vulkan build.

### Offline first

- Once a model is installed, chat needs no network at all.
- The store falls back to its disk cache and clearly labels results as cached.
- Settings carries a connection test, a full device report and a one-click reset.

---

## Requirements

- **Python 3.9 or newer** (developed and tested on 3.11).
- About **120 MB** for the Python environment, plus whatever models you download.
- One of: macOS with WebKit, Windows with WebView2, or Linux with GTK + WebKit2 or Qt
  WebEngine.

---

## Install

### 1. Get the project folder

Put the folder anywhere convenient (your home directory, `Downloads`, a projects folder).
Every path in the app is resolved relative to that folder, so it can be moved.

### 2. Create a virtual environment and install the dependencies

macOS and Linux:

```bash
cd "path/to/jmakhf"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Windows:

```bat
cd "path\to\jmakhf"
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

The dependencies are small and boring on purpose: `pywebview`, `llama-cpp-python`,
`requests`, `psutil` and `huggingface_hub`.

> `llama-cpp-python` builds from source on machines with no prebuilt wheel, which takes a
> few minutes the first time. **Use version 0.3.38 or newer**: it is the first engine that
> understands the newest GGUF architectures (`qwen35`, `gemma4`, and others).
>
> For GPU acceleration, install a CUDA build instead:
> `CMAKE_ARGS="-DGGML_CUDA=on" .venv/bin/python -m pip install llama-cpp-python --force-reinstall --no-cache-dir`

Optional: `pip install PyPDF2` or `pip install pdfminer.six` for PDF attachments.

---

## Run it

Any one of these:

- **macOS** — double-click `JMAK HF.command`, or `open "JMAK HF.app"`.
- **Windows** — double-click `JMAK HF.bat`.
- **Linux** — run `./jmak-hf.sh`, or copy `jmak-hf.desktop` into
  `~/.local/share/applications/` for a menu entry.
- **Any operating system from a terminal** — `python run.py`.

`run.py` finds the project virtual environment by itself and re-launches inside it, so the
launchers work even on a machine with several Python installations.

Useful flags:

```bash
python run.py --check          # environment report: python, platform, packages
python run.py --install-deps   # install every dependency for the current interpreter
python run.py --version        # print "JMAK HF 1.0.0"
```

---

## First run

1. The app opens on the **Model store** and shows the most downloaded GGUF repositories.
2. Pick one — `Qwen/Qwen2.5-0.5B-Instruct-GGUF` is a good first download at around 470 MB.
3. Choose a quantisation (`Q4_K_M` is the usual sweet spot) and press **Download**. Watch
   it in the **Downloads** section, or just close the app — it will finish without you.
4. The model appears in **My models**. Press **Load & chat**.
5. Type a message. From now on, the chat works with Wi-Fi off.

---

## Choosing a model

Rough guide for `Q4_K_M`, the best quality-to-size balance for most people. The app shows
the same recommendation in Settings, based on your detected RAM.

- **8 GB RAM** — 0.5B to 1.5B models.
- **16 GB RAM** — 3B to 8B models.
- **32 GB RAM** — up to around 13B, or 8B at `Q5_K_M` / `Q6_K`.
- **48 GB or more** — larger models and `Q8_0`.

A few practical notes:

- A bigger quantisation is not always better. A 4B model at `Q8_0` will be slower than an
  8B at `Q4_K_M` and usually not smarter.
- Models that are still downloading appear with a `.part` file and are not usable until the
  download completes.
- If a model refuses to load, the error message now names the architecture it needs.

---

## Where your stuff is stored

Everything lives in a single per-user folder, which keeps the app portable and private.

- **macOS** — `~/Library/Application Support/JMAK HF/`
- **Windows** — `%LOCALAPPDATA%\JMAK HF\`
- **Linux** — `~/.local/share/jmak-hf/`

Inside it:

- `models/` — your GGUF files.
- `chats/` — one JSON file per conversation.
- `attachments/` — text extracted from the files you attached.
- `downloads/jobs/` — one JSON job record per download, written by the detached worker.
- `cache/` — installed-model index and the offline store cache.
- `settings.json` — theme, interface options, model parameters, per-model overrides,
  HuggingFace token.
- `logs/jmak-hf.log` — the application log, and `logs/downloads.log` — what the
  download workers did.

Set `JMAKHF_HOME=/some/path` before launching to relocate the whole set.

---

## Keyboard shortcuts

- `Enter` — send the message (can be turned off in Settings).
- `Shift+Enter` — new line.
- `Cmd/Ctrl+Enter` — send, even when Enter is set to insert a newline.
- `Cmd/Ctrl+K` or `Cmd/Ctrl+N` — new chat.
- `Cmd/Ctrl+,` — open Settings.
- `Esc` — close the model settings drawer or the file picker.

---

## Interface tour

### Sidebar

The brand, a new-chat button, five destinations — **Chat**, **Model store**, **My models**,
**Downloads** and **Settings** — the conversation list, and a live model pill with badges
for connection state, engine status and RAM. The Downloads entry carries a badge showing
how many transfers are running right now.

### Chat

Welcome cards on an empty conversation, streamed replies with a blinking caret, timings
under each answer, copy and regenerate, a stop button while generating, and a composer that
grows with your text. The paper-clip button attaches files; they show as chips above the
composer and on the sent message.

### Model store

Search field, sort selector, quick chips, and cards showing downloads, likes, tags and
whether a repository is already in your library. Opening a card lists every `.gguf` file
with its size, quantisation and a free-space warning; a download shows a progress bar with
MB/s and ETA and can be cancelled from there too.

### My models

Every installed model with its size, quantisation, source repository and path. Load or
eject, favourite, open the per-model settings, or delete with a confirmation. You can also
**import a `.gguf` file** you already have on disk, and open the models folder directly.

### Downloads

Every job, live: file, repository, state badge, progress bar, transferred/total, MB/s, ETA,
and **Resume** / **Cancel** / **Remove**, plus **Clear finished** and **Open folder**.

### Model settings drawer

The 25 live controls described above, saved per model, with a reset.

### Settings

Theme picker, text size, animations, code wrapping, chat behaviour, models folder, engine
install and status refresh, HuggingFace token, connection test, a full device report and a
one-click reset.

---

## Architecture

```
run.py                  launcher: venv bootstrap, environment check, CLI flags
app/
  main.py               creates the pywebview window, saves the window size on exit
  api.py                the API the interface calls; all long work runs on worker threads
  engine.py             llama.cpp wrapper: load, stream, cancel, context fitting
  hub.py                HuggingFace search, file listing, resumable downloads, cache
  downloads.py          download jobs, supervisor, detach and resume logic
  download_worker.py    the detached process that performs one download
  attachments.py        text extraction for attached files
  registry.py           installed-model index derived from the models folder
  chats.py              conversation persistence and Markdown export
  settings.py           settings model, validation and clamping
  hardware.py           CPU / RAM / GPU detection and recommended defaults
  config.py             cross-platform paths and constants
  ui/
    index.html
    css/themes.css      five themes as CSS custom properties
    css/app.css         layout, components, animations
    js/markdown.js      offline Markdown renderer
    js/app.js           state, rendering, IPC with the backend
tools/                  the test suite and build helpers (see Testing)
JMAK HF.app             macOS bundle
JMAK HF.command          macOS launcher
JMAK HF.bat              Windows launcher
jmak-hf.sh              Linux launcher
jmak-hf.desktop         Linux desktop entry
requirements.txt
```

**Data flow.** JavaScript calls `pywebview.api.<method>()`. Python does the work on a
worker thread and pushes results back to the page through `window.JMAK.on*()` callbacks.
Streamed tokens are coalesced and flushed roughly every 45 ms so the interface stays smooth
even at high token rates. Downloads never run in the UI process at all: the supervisor
starts a detached worker, and both sides communicate only through the job file.

**Cross-platform.** macOS, Windows and Linux are handled by the same code. The only
platform-specific parts are the data directory, the launcher script and how a process is
detached from its parent (`start_new_session` on POSIX, `DETACHED_PROCESS` plus
`CREATE_NEW_PROCESS_GROUP` on Windows).

---

## Performance notes

- CPU threads default to the physical core count, so hyper-threading does not slow down
  prompt evaluation.
- Batch size 256 is the default; 128 to 256 is usually optimal on CPUs.
- `GPU layers` is 0 by default. With a CUDA, Metal or Vulkan build, raise it (for example
  to 99) in the model settings drawer.
- Memory-mapping is on by default, which keeps RAM use low; "Lock in RAM" prevents swapping.
- Reference numbers measured on an Intel i5-8257U (4 cores, 16 GB) with
  Qwen2.5-0.5B-Instruct Q4_K_M: model load 0.65 s, first token 0.25 s, generation around
  34 tokens per second.
- A 4B model at `Q8_0` in 16 GB of RAM will run, but slowly. Quantisation and size matter
  more than anything else in the settings.

---

## Testing

Every test prints `PASS` or `FAIL` per check and exits non-zero on failure. The GUI tests
drive the real pywebview window, not a mock.

```bash
# back-end only, about 10 seconds
.venv/bin/python tools/selftest.py --headless

# back-end plus the real window (46 checks)
.venv/bin/python tools/selftest.py

# download a GGUF from HuggingFace, load it, generate, then prove chat works with sockets blocked
.venv/bin/python tools/model_test.py --all

# every complete model in the library loads and streams; unknown architectures are reported clearly
.venv/bin/python tools/model_compat_test.py

# real chat in the real window: streaming, timings, saved conversation, stop button
.venv/bin/python tools/gui_chat_test.py

# real download through the store UI, ending in "Installed"
.venv/bin/python tools/gui_store_test.py

# attachments in the real window: chips, question, correct answer from the file
.venv/bin/python tools/gui_attach_test.py

# a model with a brand-new architecture loads, answers, and raises no error toast
.venv/bin/python tools/gui_anymodel_test.py

# downloads outlive the app: kill it mid-transfer, resume from the .part
.venv/bin/python tools/download_survive_test.py

# the Downloads section in the real window, including close, reopen and re-attach
.venv/bin/python tools/gui_downloads_test.py

# exactly one notification per download result, never a repeating toast
.venv/bin/python tools/notify_test.py

# re-shoot every image in screenshots/ from the real window (macOS)
.venv/bin/python tools/make_screenshots.py
```

The test suite was written alongside the features and is the reason this README does not
contain guesses: the numbers above were measured, not estimated.

---

## Troubleshooting

**"Inference engine (llama-cpp-python) is not installed"**
Open Settings, find the engine section and press **Install engine**, or run
`.venv/bin/python -m pip install llama-cpp-python`.

**"This model needs the 'xyz' architecture…"**
The model is newer than your engine. Update the engine:
`.venv/bin/python -m pip install --upgrade llama-cpp-python`. Engine 0.3.38 or newer
covers the newest architectures.

**The window is blank on Linux**
Install a web engine: `sudo apt install python3-gi gir1.2-webkit2-4.1` for GTK and
WebKit2, or `python3-pyqt5.qtwebengine` for Qt WebEngine. The app detects what is available
and falls back to a local HTTP server.

**A repository says it is gated**
Create a HuggingFace read token and paste it into Settings, in the HuggingFace section.

**Downloads are slow**
Speed depends on HuggingFace's CDN. Cancelled or interrupted downloads resume from where
they stopped, so closing the app to come back later costs you nothing.

**A model fails to load with a GPU error**
Set `GPU layers` back to 0 in the model settings drawer. Pure CPU works everywhere.

**PDF attachments say the reader is missing**
Install one of the optional readers: `.venv/bin/python -m pip install PyPDF2` or
`pdfminer.six`.

**The app will not start after moving the folder**
Re-run the launcher (`JMAK HF.command`, `JMAK HF.bat`, `jmak-hf.sh`) or `python run.py`.
If you use the macOS bundle, rebuild it with `tools/make_mac_app.sh` so it points at the
new location.

---

## Known limitations

- **Text only.** A text GGUF model cannot see images, so attached images are stored and
  flagged but not interpreted.
- **Downloads were proven on macOS.** The Windows and Linux detach flags are implemented
  (`DETACHED_PROCESS`, `CREATE_NEW_PROCESS_GROUP`) and the logic is shared, but those paths
  could not be executed on a Mac.
- **Cloud models are not supported.** JMAK HF only runs local GGUF files; it will never
  fall back to an online API.

---

## License

JMAK HF is released under the [MIT License](LICENSE).

- **Use it for anything** — personal, commercial, private or public.
- **Modify it, fork it, ship it** — no permission needed.
- **The only condition** — keep the copyright notice and the permission notice in
  copies or substantial portions of the software.
- **No warranty** — the software is provided as is.

```
MIT License

Copyright (c) 2026 JMAK
```

The full text is in [LICENSE](LICENSE). Dependencies and the models you download keep
their own licences; see [Credits](#credits).

---

## Credits

Built with [llama.cpp](https://github.com/ggerganov/llama.cpp) via
[llama-cpp-python](https://github.com/abetlen/llama-cpp-python),
[pywebview](https://pywebview.flowrl.com/) for the native window, and the
[HuggingFace Hub](https://huggingface.co/) for model discovery and downloads.

Model files are downloaded from their original repositories and keep their original
licenses. Check the model card before you use a model for anything serious.
