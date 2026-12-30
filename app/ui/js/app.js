/* ══════════════════════════════════════════════════════════════════
   JMAK HF — front-end controller
   Talks to the Python backend through pywebview.api and receives
   streamed events through the window.JMAK.* callbacks.
   ══════════════════════════════════════════════════════════════════ */
(function () {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));
  const esc = (s) => window.JMarkdown.escapeHtml(s);

  const state = {
    boot: null,
    settings: {},
    system: {},
    models: [],
    chats: [],
    chat: null,
    view: "chat",
    params: {},
    defaults: {},
    activeModelKey: "",
    loadedKey: "",
    online: true,
    engineReady: false,
    generating: null,          // {job_id, chatId, el, raw, stats}
    downloadJobs: {},          // job_id -> {repo, file, rowEl, barEl, ...}
    attachments: [],           // files attached to the next message
    downloads: [],             // persistent download jobs (survive app close)
    store: { results: [], query: "", sort: "downloads", offline: false },
    busy: false,
    theme: "midnight",
  };

  const THEMES = [
    { id: "midnight", name: "Midnight", desc: "Deep blue night", colors: ["#080b12", "#17224a", "#6c8cff"] },
    { id: "aurora", name: "Aurora", desc: "Violet & teal", colors: ["#0d0716", "#3a1360", "#b06cff"] },
    { id: "graphite", name: "Graphite", desc: "Monochrome dark", colors: ["#101012", "#232327", "#e6e6ee"] },
    { id: "sunrise", name: "Sunrise", desc: "Warm light", colors: ["#fdf8f3", "#ffe7d2", "#ff7a45"] },
    { id: "ocean", name: "Ocean", desc: "Cool light", colors: ["#f1f6fb", "#d7ecff", "#0a84ff"] },
  ];

  const api = (name, ...args) => {
    const py = window.pywebview && window.pywebview.api;
    if (!py || typeof py[name] !== "function") {
      return Promise.reject(new Error("backend not ready: " + name));
    }
    return py[name](...args);
  };

  /* ──────────────────────────── toasts ──────────────────────────── */
  function toast(msg, kind) {
    const root = $("#toast-root");
    const el = document.createElement("div");
    el.className = "toast" + (kind ? " " + kind : "");
    el.textContent = msg;
    root.appendChild(el);
    setTimeout(() => {
      el.classList.add("out");
      setTimeout(() => el.remove(), 280);
    }, kind === "err" ? 5200 : 3000);
  }

  /* ──────────────────────────── formatting ──────────────────────────── */
  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n < 1024) return n + " B";
    const u = ["KB", "MB", "GB", "TB"];
    let i = -1;
    do { n /= 1024; i++; } while (n >= 1024 && i < u.length - 1);
    return n.toFixed(n < 10 ? 2 : 1) + " " + u[i];
  }
  function fmtNum(n) {
    n = Number(n) || 0;
    if (n >= 1e6) return (n / 1e6).toFixed(1) + "M";
    if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
    return String(n);
  }
  function fmtTime(ts) {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    const now = new Date();
    const sameDay = d.toDateString() === now.toDateString();
    return sameDay
      ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
      : d.toLocaleDateString([], { month: "short", day: "numeric" });
  }

  /* ──────────────────────────── theme ──────────────────────────── */
  function applyTheme(id, persist) {
    const theme = THEMES.find((t) => t.id === id) ? id : "midnight";
    state.theme = theme;
    document.body.dataset.theme = theme;
    $$(".theme-dot").forEach((d) => d.classList.toggle("active", d.dataset.theme === theme));
    $$(".theme-card").forEach((c) => c.classList.toggle("active", c.dataset.theme === theme));
    if (persist) {
      state.settings.theme = theme;
      api("theme_set", theme).catch(() => {});
    }
  }

  function buildThemeDots() {
    const box = $("#theme-dots");
    box.innerHTML = "";
    THEMES.forEach((t) => {
      const b = document.createElement("button");
      b.className = "theme-dot" + (t.id === state.theme ? " active" : "");
      b.dataset.theme = t.id;
      b.title = t.name + " — " + t.desc;
      b.style.background = `linear-gradient(135deg, ${t.colors[1]}, ${t.colors[2]})`;
      b.addEventListener("click", () => applyTheme(t.id, true));
      box.appendChild(b);
    });
  }

  /* ──────────────────────────── views ──────────────────────────── */
  const VIEW_TITLES = { chat: "Chat", store: "Model store", models: "My models",
                        downloads: "Downloads", settings: "Settings" };

  function setView(view) {
    state.view = view;
    $$(".view").forEach((v) => v.classList.add("hidden"));
    const el = $("#view-" + view);
    if (el) el.classList.remove("hidden");
    $$(".nav-item").forEach((n) => n.classList.toggle("active", n.dataset.view === view));
    $("#view-title").textContent = VIEW_TITLES[view] || view;
    if (view === "store" && !state.store.results.length) doStoreSearch(state.store.query || "", true);
    if (view === "models") refreshModels();
    if (view === "downloads") refreshDownloads();
    if (view === "settings") renderSettings();
    if (view === "chat") setTimeout(() => { const i = $("#input"); if (i) i.focus(); }, 60);
  }

  /* ──────────────────────────── sidebar / chats ──────────────────────────── */
  function renderChats() {
    const box = $("#chat-list");
    $("#chat-count").textContent = state.chats.length;
    if (!state.chats.length) {
      box.innerHTML = `<div style="padding:14px 10px;font-size:.78rem;color:var(--text-faint);line-height:1.5">
        No conversations yet. Start one below.</div>`;
      return;
    }
    box.innerHTML = "";
    state.chats.forEach((c) => {
      const el = document.createElement("div");
      el.className = "chat-item" + (state.chat && state.chat.id === c.id ? " active" : "");
      el.innerHTML = `
        ${c.pinned ? '<span class="pin">★</span>' : ""}
        <span class="ci-title"></span>
        <span class="ci-actions">
          <button data-act="pin" title="Pin / unpin">${c.pinned ? "★" : "☆"}</button>
          <button data-act="rename" title="Rename">✎</button>
          <button data-act="delete" title="Delete">🗑</button>
        </span>`;
      el.querySelector(".ci-title").textContent = c.title || "New chat";
      el.addEventListener("click", (e) => {
        const btn = e.target.closest("button[data-act]");
        if (btn) { e.stopPropagation(); chatAction(btn.dataset.act, c); return; }
        openChat(c.id);
      });
      box.appendChild(el);
    });
  }

  async function chatAction(act, c) {
    if (act === "pin") {
      const res = await api("chat_pin", c.id, !c.pinned);
      if (res.chats) { state.chats = res.chats; renderChats(); }
    } else if (act === "rename") {
      const name = window.prompt("Rename conversation", c.title);
      if (name != null) {
        const res = await api("chat_rename", c.id, name);
        if (res.chats) { state.chats = res.chats; renderChats(); }
        if (state.chat && state.chat.id === c.id) state.chat.title = name;
      }
    } else if (act === "delete") {
      if (!window.confirm(`Delete "${c.title}"?\nThis cannot be undone.`)) return;
      const res = await api("chat_delete", c.id);
      if (res.chats) { state.chats = res.chats; }
      if (state.chat && state.chat.id === c.id) { state.chat = null; renderMessages(); }
      renderChats();
      toast("Conversation deleted");
    }
  }

  async function newChat() {
    const res = await api("chat_new", "New chat");
    if (res && res.chat) {
      state.chat = res.chat;
      if (res.chats) state.chats = res.chats;
      renderChats();
      renderMessages();
      setView("chat");
    }
  }

  async function openChat(id) {
    const res = await api("chat_get", id);
    if (res && res.chat) {
      state.chat = res.chat;
      renderChats();
      renderMessages();
      setView("chat");
    }
  }

  /* ──────────────────────────── messages ──────────────────────────── */
  function messageEl(m) {
    const wrap = document.createElement("div");
    wrap.className = "message " + (m.role === "user" ? "user" : "assistant");
    const avatar = document.createElement("div");
    avatar.className = "avatar";
    avatar.textContent = m.role === "user" ? "YOU" : "HF";
    const bw = document.createElement("div");
    bw.className = "bubble-wrap";
    const bubble = document.createElement("div");
    bubble.className = "bubble";
    if (m.role === "user") {
      bubble.textContent = m.content || "";
      if (m.attachments && m.attachments.length) bw.appendChild(filesChipsEl(m.attachments));
    } else {
      bubble.innerHTML = window.JMarkdown.render(m.content || "");
    }
    bw.appendChild(bubble);
    const meta = document.createElement("div");
    meta.className = "msg-meta";
    const stats = m.stats || {};
    if (m.role === "assistant" && stats.completion_tokens) {
      meta.innerHTML =
        `<span>${stats.completion_tokens} tokens</span>` +
        (stats.tps ? `<span>· ${stats.tps} tok/s</span>` : "") +
        (stats.elapsed ? `<span>· ${stats.elapsed}s</span>` : "") +
        (stats.finish_reason ? `<span>· ${esc(stats.finish_reason)}</span>` : "");
    }
    const actions = document.createElement("div");
    actions.className = "msg-actions";
    actions.innerHTML = `<button data-copy-msg="1">Copy</button>` +
      (m.role === "assistant" ? `<button data-regen="1">Regenerate</button>` : "");
    actions.querySelector("[data-copy-msg]").addEventListener("click", () => {
      copyText(bubble.dataset.raw || bubble.innerText || "");
      toast("Copied to clipboard", "ok");
    });
    const regen = actions.querySelector("[data-regen]");
    if (regen) regen.addEventListener("click", () => regenerate());
    meta.appendChild(actions);
    bw.appendChild(meta);
    wrap.appendChild(avatar);
    wrap.appendChild(bw);
    return wrap;
  }

  function renderMessages() {
    const box = $("#messages");
    box.innerHTML = "";
    const msgs = (state.chat && state.chat.messages) || [];
    if (!msgs.length) {
      $("#welcome").classList.remove("hidden");
      $("#messages").classList.add("hidden");
    } else {
      $("#welcome").classList.add("hidden");
      $("#messages").classList.remove("hidden");
      msgs.forEach((m) => {
        const el = messageEl(m);
        const b = el.querySelector(".bubble");
        if (m.role === "assistant") b.dataset.raw = m.content || "";
        box.appendChild(el);
      });
      scrollToBottom(true);
    }
    updateContextHint();
  }

  function scrollToBottom(force) {
    const box = $("#messages");
    if (box.classList.contains("hidden")) return;
    const near = box.scrollHeight - box.scrollTop - box.clientHeight < 220;
    if (force || near) box.scrollTop = box.scrollHeight;
  }

  function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text);
        return;
      }
    } catch (e) { /* fall through */ }
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (e) {}
    ta.remove();
  }

  /* ──────────────────────────── model pill ──────────────────────────── */
  function updateModelPill() {
    const loaded = state.models.find((m) => m.loaded);
    const active = state.models.find((m) => m.key === state.activeModelKey) || loaded;
    const dot = $("#model-dot"), name = $("#model-pill-name"), sub = $("#model-pill-sub");
    if (loaded) {
      dot.classList.add("loaded");
      name.textContent = loaded.name;
      sub.textContent = `${loaded.quant || "GGUF"} · ${fmtBytes(loaded.size_bytes)} · loaded`;
    } else if (active) {
      dot.classList.remove("loaded");
      name.textContent = active.name;
      sub.textContent = "Click to load into memory";
    } else {
      dot.classList.remove("loaded");
      name.textContent = "No model loaded";
      sub.textContent = state.models.length ? "Pick a model to start" : "Open the store to download one";
    }
    const sel = $("#model-select");
    sel.innerHTML = "";
    if (!state.models.length) {
      const o = document.createElement("option");
      o.value = ""; o.textContent = "No models installed";
      sel.appendChild(o);
    } else {
      state.models.forEach((m) => {
        const o = document.createElement("option");
        o.value = m.key;
        o.textContent = (m.loaded ? "● " : "") + m.name + " · " + fmtBytes(m.size_bytes);
        sel.appendChild(o);
      });
      sel.value = loaded ? loaded.key : (state.activeModelKey || state.models[0].key);
    }
    sel.disabled = !state.models.length;
  }

  async function loadModel(key, silent) {
    if (!key) return;
    if (!state.engineReady) {
      toast("Inference engine is not installed yet — see Settings", "err");
      setView("settings");
      return;
    }
    if (state.generating) { toast("Stop the current generation first", "err"); return; }
    const sub = $("#model-pill-sub");
    if (!silent) { sub.textContent = "Loading into memory…"; }
    try {
      const res = await api("engine_load", key);
      if (!res.ok) {
        toast("Load failed: " + (res.error || "unknown error"), "err");
        if (res.error) showErrorCard(res.error);
        return;
      }
      state.activeModelKey = key;
      state.loadedKey = key;
      state.settings.active_model = key;
      await refreshModels();
      if (!silent) toast(`Loaded in ${res.load_seconds}s`, "ok");
      updateContextHint();
    } catch (e) {
      toast("Load failed: " + e.message, "err");
    }
  }

  function showErrorCard(message) {
    const box = $("#messages");
    box.classList.remove("hidden");
    $("#welcome").classList.add("hidden");
    const el = document.createElement("div");
    el.className = "message assistant";
    el.innerHTML = `<div class="avatar">HF</div>
      <div class="bubble-wrap"><div class="bubble"><p><strong>Could not load the model</strong></p>
      <p style="font-size:.82rem;color:var(--text-dim)"></p></div></div>`;
    el.querySelector(".bubble p:last-child").textContent = message;
    box.appendChild(el);
    scrollToBottom(true);
  }

  function updateContextHint() {
    const loaded = state.models.find((m) => m.loaded);
    const ctx = loaded ? (state.params.n_ctx || 0) : 0;
    $("#ctx-hint").textContent = loaded
      ? `Context ${fmtNum(ctx)} tokens · max reply ${fmtNum(state.params.max_tokens || 0)} tokens · ${state.params.n_threads > 0 ? state.params.n_threads + " threads" : "auto threads"}`
      : "No model loaded";
  }

  /* ──────────────────────────── downloads section ──────────────────────────── */
  const DL_STATES = {
    queued: { label: "Queued", cls: "" },
    starting: { label: "Starting", cls: "" },
    downloading: { label: "Downloading", cls: "" },
    installed: { label: "Installed", cls: "ok" },
    error: { label: "Failed", cls: "bad" },
    cancelled: { label: "Cancelled", cls: "warn" },
    interrupted: { label: "Interrupted", cls: "warn" },
  };
  let dlTimer = null;

  function startDownloadPoll() {
    if (dlTimer) clearInterval(dlTimer);
    dlTimer = setInterval(() => { refreshDownloads(); }, 1200);
  }

  function updateDownloadBadge() {
    const jobs = state.downloads || [];
    const active = jobs.filter((j) => j.active).length;
    const badge = $("#nav-download-badge");
    if (badge) {
      badge.textContent = String(active);
      badge.classList.toggle("hidden", active === 0);
    }
    const sum = $("#dl-summary");
    if (sum) {
      const total = jobs.length;
      sum.textContent = active
        ? `${active} downloading · ${total} total`
        : (total ? `${total} in history` : "idle");
      sum.className = "badge" + (active ? " warn" : "");
    }
  }

  async function refreshDownloads() {
    let res;
    try {
      res = await api("downloads_list");
    } catch (e) {
      return;
    }
    if (!res || !res.ok) return;
    state.downloads = res.jobs || [];
    updateDownloadBadge();
    if (state.view === "downloads") renderDownloads();
  }

  function buildDlRow(j) {
    const row = document.createElement("div");
    row.className = "dl-row";
    row.dataset.jobId = j.job_id;
    row.innerHTML = `
      <div class="dl-icon">GGUF</div>
      <div class="dl-main">
        <div class="dl-top">
          <div class="dl-name"></div>
          <span class="tag dl-state"></span>
        </div>
        <div class="dl-repo"></div>
        <div class="progress"><i></i></div>
        <div class="dl-meta"></div>
      </div>
      <div class="dl-actions">
        <button class="btn btn-sm" data-dl-action="cancel">Cancel</button>
        <button class="btn btn-sm btn-primary" data-dl-action="retry">Resume</button>
        <button class="btn btn-sm" data-dl-action="remove">Remove</button>
      </div>`;
    return row;
  }

  function updateDlRow(row, j) {
    const st = DL_STATES[j.state] || { label: j.state || "unknown", cls: "" };
    const pct = Number(j.percent) || 0;
    row.classList.toggle("active", !!j.active);
    const name = row.querySelector(".dl-name");
    const repo = row.querySelector(".dl-repo");
    const bar = row.querySelector(".progress > i");
    const meta = row.querySelector(".dl-meta");
    const tag = row.querySelector(".dl-state");
    const file = j.name || (j.filename || "").split("/").pop() || "model.gguf";
    if (name.textContent !== file) name.textContent = file;
    const repoLine = `${j.repo_id || ""} → ${j.models_dir || ""}`;
    if (repo.textContent !== repoLine) repo.textContent = repoLine;
    tag.textContent = st.label;
    tag.className = "tag dl-state" + (st.cls ? " " + st.cls : " accent");
    row.querySelector(".dl-icon").textContent =
      (file.split(".").pop() || "gguf").slice(0, 4).toUpperCase();

    let cls = "";
    let text = "";
    if (j.state === "downloading") {
      bar.style.width = Math.max(2, pct) + "%";
      bar.classList.remove("done");
      text = `${fmtBytes(j.downloaded)} / ${fmtBytes(j.total || j.expected_size)} · ${pct}%`;
      if (j.speed_mbps) text += ` · ${Number(j.speed_mbps).toFixed(1)} MB/s`;
      if (j.eta) text += ` · ${j.eta}s left`;
      if (j.resumed) text += " · resumed";
    } else if (j.state === "starting") {
      bar.style.width = "2%";
      bar.classList.remove("done");
      text = "starting background worker…";
    } else if (j.state === "queued") {
      bar.style.width = "2%";
      bar.classList.remove("done");
      text = "queued — waiting for a free slot";
    } else if (j.state === "installed") {
      bar.style.width = "100%";
      bar.classList.add("done");
      cls = "ok";
      text = `${fmtBytes(j.size_bytes || j.total)} · installed ✓`;
      if (j.avg_mbps) text += ` · avg ${Number(j.avg_mbps).toFixed(1)} MB/s`;
      text += " · chat offline with it now";
    } else if (j.state === "cancelled" || j.state === "interrupted") {
      bar.style.width = Math.max(2, pct) + "%";
      bar.classList.remove("done");
      cls = "warn";
      text = `${pct}% downloaded (${fmtBytes(j.downloaded)}) — Resume continues from here`;
    } else if (j.state === "error") {
      bar.classList.remove("done");
      cls = "bad";
      text = "⚠ " + (j.error || "download failed");
    }
    meta.className = "dl-meta" + (cls ? " " + cls : "");
    if (meta.textContent !== text) meta.textContent = text;

    const cancel = row.querySelector('[data-dl-action="cancel"]');
    const retry = row.querySelector('[data-dl-action="retry"]');
    const remove = row.querySelector('[data-dl-action="remove"]');
    cancel.classList.toggle("hidden", !j.active);
    retry.classList.toggle("hidden", !["error", "cancelled", "interrupted"].includes(j.state));
    retry.textContent = j.state === "error" ? "Retry" : "Resume";
    remove.classList.toggle("hidden", !!j.active);
    remove.textContent = j.state === "installed" ? "Clear" : "Remove";
  }

  function renderDownloads() {
    const box = $("#downloads-list");
    if (!box) return;
    const jobs = state.downloads || [];
    if (!jobs.length) {
      box.innerHTML = `<div class="empty-state">
        <h3>No downloads yet</h3>
        <p>Head to the <strong>Model store</strong> and download a GGUF model. Every download is
        shown here with live progress — and it keeps running in the background even if you close
        JMAK HF.</p></div>`;
      return;
    }
    const empty = box.querySelector(".empty-state");
    if (empty) empty.remove();
    // drop rows whose job disappeared
    Array.from(box.querySelectorAll(".dl-row")).forEach((row) => {
      if (!jobs.some((j) => j.job_id === row.dataset.jobId)) row.remove();
    });
    jobs.forEach((j) => {
      let row = box.querySelector(`.dl-row[data-job-id="${j.job_id}"]`);
      if (!row) {
        row = buildDlRow(j);
        box.appendChild(row);
      }
      updateDlRow(row, j);
    });
  }

  async function downloadAction(action, jobId, btn) {
    if (!jobId) return;
    if (btn) btn.disabled = true;
    try {
      if (action === "cancel") await api("downloads_cancel", jobId);
      else if (action === "retry") await api("downloads_retry", jobId);
      else if (action === "remove") await api("downloads_remove", jobId);
    } catch (e) {
      toast(e.message, "err");
    }
    if (btn) btn.disabled = false;
    setTimeout(refreshDownloads, 120);
  }

  /* ──────────────────────────── attachments ──────────────────────────── */
  const KIND_LABEL = { pdf: "PDF", docx: "DOC", table: "CSV", image: "IMG",
                       code: "CODE", text: "TXT", binary: "BIN" };

  function fileBadge(a) {
    const ext = (a.ext || "").toString().trim();
    if (ext) return ext.slice(0, 4).toUpperCase();
    return KIND_LABEL[a.kind] || "FILE";
  }

  /* chips shown on an already-sent user message */
  function filesChipsEl(list) {
    const box = document.createElement("div");
    box.className = "msg-files";
    (list || []).forEach((a) => {
      const chip = document.createElement("div");
      chip.className = "msg-file";
      chip.title = (a.name || "file") + (a.chars ? " · " + a.chars + " characters" : "")
                 + (a.note ? "\n" + a.note : "");
      chip.innerHTML = "<span></span><i></i>";
      chip.querySelector("span").textContent = "📎 " + (a.name || "file");
      chip.querySelector("i").textContent = a.chars ? fmtNum(a.chars) + " chars" : "no text";
      box.appendChild(chip);
    });
    return box;
  }

  /* tray above the composer with the files waiting to be sent */
  function renderAttachments() {
    const tray = $("#attach-tray");
    if (!tray) return;
    const list = state.attachments || [];
    tray.innerHTML = "";
    tray.classList.toggle("hidden", !list.length);
    list.forEach((a) => {
      const chip = document.createElement("div");
      chip.className = "attach-chip";
      chip.dataset.attId = a.id;
      chip.title = (a.path || "") + (a.note ? "\n" + a.note : "");
      chip.innerHTML = `
        <div class="ac-icon"></div>
        <div class="ac-text">
          <div class="ac-name"></div>
          <div class="ac-meta"></div>
        </div>
        <button class="ac-x" title="Remove this attachment" aria-label="Remove">✕</button>`;
      chip.querySelector(".ac-icon").textContent = fileBadge(a);
      chip.querySelector(".ac-name").textContent = a.name || "file";
      const meta = chip.querySelector(".ac-meta");
      const bits = [fmtBytes(a.size_bytes)];
      if (a.chars) bits.push(fmtNum(a.chars) + " chars ≈ " + fmtNum(a.tokens) + " tokens");
      else bits.push(a.note || "no readable text");
      meta.textContent = bits.join(" · ");
      if (!a.chars) meta.classList.add("warn");
      chip.querySelector(".ac-x").addEventListener("click", (e) => {
        e.stopPropagation();
        removeAttachment(a.id);
      });
      tray.appendChild(chip);
    });
  }

  function addAttachments(res) {
    if (!res) return 0;
    if (res.error) { toast("Could not attach: " + res.error, "err"); return 0; }
    if (res.cancelled) return 0;
    let added = 0;
    (res.attachments || []).forEach((a) => {
      if (!a || !a.id) return;
      if (!state.attachments.some((x) => x.id === a.id)) {
        state.attachments.push(a);
        added += 1;
      }
    });
    (res.errors || []).forEach((e) => toast("Could not attach " + (e.path || "") + ": " + (e.error || ""), "err"));
    renderAttachments();
    if (added) toast(added === 1 ? "File attached — it will be sent with your message"
                                : added + " files attached", "ok");
    return added;
  }

  function clearAttachments() {
    state.attachments = [];
    renderAttachments();
  }

  function removeAttachment(id) {
    state.attachments = state.attachments.filter((a) => a.id !== id);
    renderAttachments();
    api("attachments_remove", id).catch(() => {});
  }

  async function attachFiles() {
    const res = await api("attachments_pick").catch((e) => ({ ok: false, error: e.message }));
    addAttachments(res);
  }

  /* drag & drop files straight onto the composer */
  function bindAttachmentDrop() {
    const composer = $("#composer");
    if (!composer) return;
    const over = (e) => { e.preventDefault(); composer.classList.add("drag-over"); };
    const out = () => composer.classList.remove("drag-over");
    ["dragenter", "dragover"].forEach((ev) => composer.addEventListener(ev, over));
    ["dragleave", "dragend"].forEach((ev) => composer.addEventListener(ev, out));
    composer.addEventListener("drop", async (e) => {
      e.preventDefault();
      out();
      const files = Array.from((e.dataTransfer && e.dataTransfer.files) || []);
      const paths = files.map((f) => f.path).filter(Boolean);
      if (paths.length) {
        const res = await api("attachments_add_paths", paths).catch((err) => ({ error: err.message }));
        addAttachments(res);
        return;
      }
      // the web engine did not expose a real path → fall back to the native picker
      attachFiles();
    });
  }

  /* ──────────────────────────── send / stream ──────────────────────────── */
  async function sendMessage() {
    if (state.generating) return;
    const input = $("#input");
    const text = input.value.trim();
    const atts = state.attachments.slice();
    if (!text && !atts.length) return;
    const loaded = state.models.find((m) => m.loaded);
    if (!loaded) {
      const key = state.activeModelKey || state.settings.active_model;
      if (key) { await loadModel(key, true); }
      else { toast("Load a model first (My models)", "err"); setView("models"); return; }
      if (!state.engineReady) return;
    }
    if (!state.chat) {
      const res = await api("chat_new", "New chat");
      if (!res.ok) { toast("Could not create chat", "err"); return; }
      state.chat = res.chat;
      state.chats = res.chats || state.chats;
    }
    input.value = "";
    autoGrow(input);
    state.chat.messages = state.chat.messages || [];
    const localMsg = { role: "user", content: text, ts: Math.floor(Date.now() / 1000) };
    if (atts.length) localMsg.attachments = atts.map((a) => Object.assign({}, a));
    state.chat.messages.push(localMsg);
    const attIds = atts.map((a) => a.id);
    if (attIds.length) clearAttachments();
    renderMessages();
    renderChats();

    const res = await api("chat_send", state.chat.id, text, false, attIds);
    if (!res.ok) { toast(res.error || "Could not start generation", "err"); return; }
    if (res.chat) state.chat = res.chat;
    state.generating = {
      job_id: res.job_id, chatId: state.chat.id, raw: "", el: null, bubble: null,
      started: Date.now(), pending: false,
    };
    setGeneratingUI(true);
  }

  async function regenerate() {
    if (state.generating) return;
    if (!state.chat) return;
    const loaded = state.models.find((m) => m.loaded);
    if (!loaded) { toast("Load a model first", "err"); return; }
    const res = await api("chat_send", state.chat.id, "", true);
    if (!res.ok) { toast(res.error || "Could not regenerate", "err"); return; }
    if (res.chat) { state.chat = res.chat; renderMessages(); }
    state.generating = {
      job_id: res.job_id, chatId: state.chat.id, raw: "", el: null, bubble: null,
      started: Date.now(), pending: false,
    };
    setGeneratingUI(true);
  }

  function setGeneratingUI(on) {
    $("#btn-send").classList.toggle("hidden", on);
    $("#btn-stop").classList.toggle("hidden", !on);
    if (on) {
      $("#tps-hint").textContent = "generating…";
    }
  }

  function ensureStreamBubble() {
    const g = state.generating;
    if (!g || g.bubble) return;
    const box = $("#messages");
    $("#welcome").classList.add("hidden");
    box.classList.remove("hidden");
    const wrap = document.createElement("div");
    wrap.className = "message assistant";
    wrap.innerHTML = `<div class="avatar">HF</div>
      <div class="bubble-wrap">
        <div class="bubble"><span class="typing"><i></i><i></i><i></i></span></div>
        <div class="msg-meta"><span class="stream-meta">thinking…</span></div>
      </div>`;
    box.appendChild(wrap);
    g.el = wrap;
    g.bubble = wrap.querySelector(".bubble");
    g.meta = wrap.querySelector(".stream-meta");
    scrollToBottom(true);
  }

  let renderTimer = null;
  function scheduleStreamRender() {
    if (renderTimer) return;
    renderTimer = setTimeout(() => {
      renderTimer = null;
      const g = state.generating;
      if (!g || !g.bubble) return;
      g.bubble.innerHTML = window.JMarkdown.render(g.raw) + '<span class="cursor"></span>';
      g.bubble.dataset.raw = g.raw;
      const secs = ((Date.now() - g.started) / 1000).toFixed(1);
      if (g.meta) g.meta.textContent = `writing… ${secs}s · ${g.raw.length} chars`;
      scrollToBottom(false);
    }, 55);
  }

  /* ── callbacks invoked from Python ── */
  window.JMAK = {
    onChatStart(info) {
      const g = state.generating;
      if (!g || g.job_id !== info.job_id) return;
      ensureStreamBubble();
    },
    onChatToken(info) {
      const g = state.generating;
      if (!g || g.job_id !== info.job_id) return;
      ensureStreamBubble();
      g.raw += info.text || "";
      scheduleStreamRender();
    },
    onChatDone(info) {
      const g = state.generating;
      if (!g || g.job_id !== info.job_id) { return; }
      const stats = info.stats || {};
      if (g.bubble) {
        g.bubble.innerHTML = window.JMarkdown.render(info.text || g.raw || "");
        g.bubble.dataset.raw = info.text || g.raw || "";
      }
      if (g.meta) {
        g.meta.textContent =
          `${stats.completion_tokens || 0} tokens` +
          (stats.tps ? ` · ${stats.tps} tok/s` : "") +
          (stats.elapsed ? ` · ${stats.elapsed}s` : "") +
          (stats.ttft ? ` · first token ${stats.ttft}s` : "") +
          (stats.finish_reason ? ` · ${stats.finish_reason}` : "");
      }
      state.generating = null;
      setGeneratingUI(false);
      if (info.chat) state.chat = info.chat;
      if (info.chats) state.chats = info.chats;
      if (state.settings.ui && state.settings.ui.show_timings !== false) {
        $("#tps-hint").textContent = stats.tps ? `${stats.tps} tok/s` : "done";
      }
      renderChats();
      renderMessages();
      scrollToBottom(true);
    },
    onChatError(info) {
      const g = state.generating;
      if (g && g.job_id === info.job_id) {
        state.generating = null;
        setGeneratingUI(false);
        if (g.bubble) {
          g.bubble.innerHTML = `<p><strong>Generation error</strong></p><p style="font-size:.82rem;color:var(--text-dim)">${esc(info.error)}</p>`;
        }
      }
      toast("Generation error: " + info.error, "err");
    },
    onModelLoaded(info) {
      if (info && info.model) {
        state.loadedKey = info.model.key;
        state.activeModelKey = info.model.key;
      }
    },
    onDownload(info) {
      const job = state.downloadJobs[info.job_id] || {};
      const row = job.rowEl;
      // The backend pushes every state change once and flags whether this
      // final state still has to be announced (info.notify === false means
      // "already told the user about this download").  Without this guard a
      // single finished/failed download could pop up a notification per tick.
      const announce = (msg, kind) => {
        if (info.notify === false) return;
        toast(msg, kind);
      };
      if (row) {
        const bar = row.querySelector(".progress > i");
        const note = row.querySelector(".file-note");
        const btn = row.querySelector("button[data-install]");
        const pct = Number(info.percent) || 0;
        if (bar) bar.style.width = Math.max(2, pct) + "%";
        if (info.state === "downloading") {
          if (note) note.textContent =
            `${fmtBytes(info.downloaded)} / ${fmtBytes(info.total)} · ${(info.speed_mbps || 0).toFixed(1)} MB/s` +
            (info.eta ? ` · ${info.eta}s left` : "");
        } else if (info.state === "installed" || info.state === "done") {
          if (bar) bar.style.width = "100%";
          if (note) note.textContent = "Installed ✓";
          if (btn) { btn.disabled = true; delete btn.dataset.jobId; btn.title = ""; btn.textContent = "Installed"; btn.classList.remove("btn-primary"); }
          announce(`${info.filename || "Model"} installed — ready to chat offline`, "ok");
          refreshModels();
          if (state.view === "store") doStoreSearch(state.store.query, true);
        } else if (info.state === "cancelled") {
          if (note) note.textContent = "Cancelled";
          if (bar) bar.style.width = "0%";
          if (btn) { btn.disabled = false; delete btn.dataset.jobId; btn.title = ""; btn.textContent = "Download"; }
        } else if (info.state === "error") {
          if (note) note.textContent = "⚠ " + (info.error || "download failed");
          if (btn) { btn.disabled = false; delete btn.dataset.jobId; btn.title = ""; btn.textContent = "Retry"; }
          announce("Download failed: " + (info.error || ""), "err");
        }
      }
      if (info.state === "installed" || info.state === "error" || info.state === "cancelled") {
        delete state.downloadJobs[info.job_id];
        if (!row) {
          if (info.state === "installed") {
            announce(`${info.filename || "Model"} finished downloading — ready to chat offline`, "ok");
            refreshModels();
          } else if (info.state === "error") {
            announce("Download failed: " + (info.error || ""), "err");
          }
        }
      }
      refreshDownloads();
    },
    onImport(info) {
      if (info.state === "copying") {
        toast(`Importing ${info.filename} — ${info.percent}%`);
      } else if (info.state === "done") {
        toast(`${info.filename} imported into your library`, "ok");
        refreshModels();
      } else if (info.state === "error") {
        toast("Import failed: " + (info.error || ""), "err");
      }
    },
    onEngineInstall(info) {
      const box = $("#engine-install-log");
      if (box && info.line) {
        box.textContent += info.line + "\n";
        box.scrollTop = box.scrollHeight;
      }
      if (info.state === "done") {
        toast("Engine installed — restart the app to use it", "ok");
        refreshSystem();
      } else if (info.state === "error") {
        toast("Engine install failed — see Settings for the log", "err");
      }
    },
  };

  async function stopGeneration() {
    const g = state.generating;
    if (!g) return;
    await api("chat_cancel", g.job_id).catch(() => {});
    $("#tps-hint").textContent = "stopping…";
  }

  /* ──────────────────────────── models view ──────────────────────────── */
  async function refreshModels() {
    const res = await api("models_list").catch(() => null);
    if (!res) return;
    state.models = res.models || [];
    state.activeModelKey = res.active_model || state.activeModelKey;
    state.loadedKey = res.loaded || "";
    updateModelPill();
    renderModelsView();
  }

  function renderModelsView() {
    const list = $("#models-list");
    const sum = $("#models-summary");
    const total = state.models.reduce((a, m) => a + (m.size_bytes || 0), 0);
    const loaded = state.models.find((m) => m.loaded);
    sum.innerHTML = `
      <div class="stat-card"><div class="k">Models</div><div class="v">${state.models.length}</div></div>
      <div class="stat-card"><div class="k">Disk used</div><div class="v">${fmtBytes(total)}</div></div>
      <div class="stat-card"><div class="k">Loaded</div><div class="v">${loaded ? esc(loaded.quant || "yes") : "none"}</div></div>
      <div class="stat-card"><div class="k">Engine</div><div class="v">${state.engineReady ? "ready" : "missing"}</div></div>`;
    if (!state.models.length) {
      list.innerHTML = `<div class="empty-state">
        <h3>No models installed yet</h3>
        <p>Open the <strong>Model store</strong> to search HuggingFace for GGUF models and install one in a single click —
        or import a <code>.gguf</code> file you already have on disk. Everything runs offline afterwards.</p>
      </div>`;
      return;
    }
    list.innerHTML = "";
    state.models.forEach((m) => {
      const card = document.createElement("div");
      card.className = "model-card" + (m.loaded ? " loaded" : "");
      card.innerHTML = `
        <div class="model-icon">
          <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3zM12 12l8-4.5M12 12v9M12 12L4 7.5"/></svg>
        </div>
        <div class="model-main">
          <div class="model-title"></div>
          <div class="model-sub"></div>
        </div>
        <div class="model-actions">
          <button class="btn btn-sm ${m.loaded ? "" : "btn-primary"}" data-act="load">${m.loaded ? "Eject" : "Load & chat"}</button>
          <button class="btn btn-sm" data-act="fav">${m.favorite ? "★" : "☆"}</button>
          <button class="btn btn-sm" data-act="params">Settings</button>
          <button class="btn btn-sm btn-danger" data-act="delete">Delete</button>
        </div>`;
      card.querySelector(".model-title").textContent = m.name;
      card.querySelector(".model-sub").textContent =
        `${m.quant || "GGUF"} · ${fmtBytes(m.size_bytes)} · ${m.repo_id || "local file"} · ${m.rel_path}`;
      card.querySelector('[data-act="load"]').addEventListener("click", async () => {
        if (m.loaded) {
          if (state.generating) { toast("Stop the generation first", "err"); return; }
          await api("engine_unload");
          toast("Model unloaded");
          await refreshModels();
          updateModelPill();
        } else {
          await loadModel(m.key);
        }
      });
      card.querySelector('[data-act="fav"]').addEventListener("click", async () => {
        await api("models_favorite", m.key);
        refreshModels();
      });
      card.querySelector('[data-act="params"]').addEventListener("click", () => openParams(m.key));
      card.querySelector('[data-act="delete"]').addEventListener("click", async () => {
        if (!window.confirm(`Delete ${m.name} (${fmtBytes(m.size_bytes)}) from disk?\n\nThis permanently removes the file and cannot be undone.`)) return;
        const res = await api("models_remove", m.key);
        if (res.ok) { toast(`Deleted — freed ${res.freed_mb} MB`, "ok"); refreshModels(); }
        else toast("Delete failed: " + (res.error || ""), "err");
      });
      list.appendChild(card);
    });
  }

  /* ──────────────────────────── store ──────────────────────────── */
  let searchTimer = null;
  function bindStore() {
    const inp = $("#store-search");
    inp.addEventListener("input", () => {
      state.store.query = inp.value.trim();
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => doStoreSearch(state.store.query), 420);
    });
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { clearTimeout(searchTimer); doStoreSearch(state.store.query); }
    });
    $("#store-clear").addEventListener("click", () => {
      inp.value = ""; state.store.query = ""; doStoreSearch("");
    });
    $("#store-sort").addEventListener("change", (e) => {
      state.store.sort = e.target.value; doStoreSearch(state.store.query);
    });
    $$("#store-chips .chip").forEach((c) => {
      c.addEventListener("click", () => {
        $$("#store-chips .chip").forEach((x) => x.classList.remove("active"));
        c.classList.add("active");
        inp.value = c.dataset.q;
        state.store.query = c.dataset.q;
        doStoreSearch(c.dataset.q);
      });
    });
  }

  async function doStoreSearch(query, silent) {
    const grid = $("#store-grid");
    const banner = $("#store-banner");
    if (!silent) {
      grid.innerHTML = `<div class="empty-state"><div class="spinner"></div>
        <h3 style="margin-top:14px">Searching HuggingFace…</h3></div>`;
    }
    state.store.query = query || "";
    let res;
    try {
      res = await api("store_search", state.store.query, state.store.sort, 30, true);
    } catch (e) {
      grid.innerHTML = `<div class="empty-state"><h3>Store unavailable</h3><p>${esc(e.message)}</p></div>`;
      return;
    }
    if (!res.ok) {
      banner.className = "banner bad";
      banner.textContent = res.error || "Could not reach HuggingFace.";
      banner.classList.remove("hidden");
      grid.innerHTML = `<div class="empty-state">
        <h3>No connection to HuggingFace</h3>
        <p>${esc(res.error || "")}</p>
        <p style="margin-top:10px">You are offline — but that is fine: every model you already
        downloaded keeps working in <strong>My models</strong>.</p></div>`;
      return;
    }
    state.store.results = res.results || [];
    state.store.offline = !!res.offline;
    if (res.offline) {
      banner.className = "banner warn";
      banner.textContent = "You are offline — showing the last search results cached on this device.";
      banner.classList.remove("hidden");
    } else {
      banner.classList.add("hidden");
    }
    renderStore();
  }

  function renderStore() {
    const grid = $("#store-grid");
    const results = state.store.results;
    if (!results.length) {
      grid.innerHTML = `<div class="empty-state"><h3>Nothing found</h3>
        <p>Try a different search — for example <em>qwen2.5</em>, <em>llama 3</em>, <em>gemma</em> or <em>phi</em>.</p></div>`;
      return;
    }
    grid.innerHTML = "";
    results.forEach((r) => {
      const card = document.createElement("div");
      card.className = "repo-card";
      const tags = (r.tags || []).filter((t) => !["gguf", "transformers", "safetensors"].includes(t.toLowerCase())).slice(0, 4);
      card.innerHTML = `
        <div class="repo-head">
          <div style="flex:1;min-width:0">
            <div class="repo-name"></div>
            <div class="repo-author"></div>
          </div>
          ${r.in_library ? '<span class="tag ok">in library</span>' : ""}
        </div>
        <div class="repo-stats">
          <span>⬇ ${fmtNum(r.downloads)}</span>
          <span>♥ ${fmtNum(r.likes)}</span>
          <span>${r.gguf_file_count ? r.gguf_file_count + " GGUF files" : "GGUF"}</span>
        </div>
        <div class="repo-tags">
          ${r.gated ? '<span class="tag accent">gated</span>' : ""}
          ${tags.map((t) => `<span class="tag">${esc(String(t).slice(0, 18))}</span>`).join("")}
        </div>
        <div class="repo-desc"></div>`;
      card.querySelector(".repo-name").textContent = r.name;
      card.querySelector(".repo-author").textContent = r.author + (r.last_modified ? " · updated " + r.last_modified.slice(0, 10) : "");
      card.querySelector(".repo-desc").textContent = r.description || (r.pipeline_tag ? r.pipeline_tag.replace(/-/g, " ") : "Text generation model");
      card.addEventListener("click", () => openRepo(r));
      grid.appendChild(card);
    });
  }

  async function openRepo(r) {
    const modal = $("#modal-backdrop");
    $("#modal-title").textContent = r.repo_id;
    $("#modal-sub").textContent = `${fmtNum(r.downloads)} downloads · ${fmtNum(r.likes)} likes`;
    $("#modal-body").innerHTML = `<div class="empty-state"><div class="spinner"></div><p style="margin-top:12px">Loading file list…</p></div>`;
    modal.classList.remove("hidden");
    const res = await api("store_files", r.repo_id);
    const body = $("#modal-body");
    if (!res.ok || !(res.files || []).length) {
      body.innerHTML = `<div class="empty-state"><h3>No GGUF files found</h3>
        <p>${esc(res.error || "This repository does not contain .gguf files.")}</p></div>`;
      return;
    }
    body.innerHTML = "";
    if (res.offline) {
      const b = document.createElement("div");
      b.className = "banner warn";
      b.style.margin = "0";
      b.textContent = "Offline — showing the cached file list. Downloads need a connection.";
      body.appendChild(b);
    }
    res.files.forEach((f) => {
      const row = document.createElement("div");
      row.className = "file-row";
      row.innerHTML = `
        <div class="file-info">
          <div class="file-name"></div>
          <div class="file-meta"></div>
          <div class="progress"><i></i></div>
          <div class="file-note"></div>
        </div>
        <button class="btn btn-sm ${f.installed ? "" : "btn-primary"}" data-install ${f.installed ? "disabled" : ""}>
          ${f.installed ? "Installed" : "Download"}</button>`;
      row.querySelector(".file-name").textContent = f.filename;
      row.querySelector(".file-meta").textContent =
        `${f.size_gb} GB · ${f.quant || "GGUF"}` + (f.too_big ? ` · ⚠ needs ${f.size_gb} GB, only ${f.free_gb} GB free` : "");
      const btn = row.querySelector("button[data-install]");
      btn.addEventListener("click", async () => {
        if (btn.dataset.jobId) {                       // already downloading → cancel
          btn.textContent = "Cancelling…";
          await api("job_cancel", btn.dataset.jobId).catch(() => {});
          return;
        }
        btn.disabled = true;
        btn.textContent = "Starting…";
        const start = await api("store_install", r.repo_id, f.path, f.size_bytes || 0);
        if (!start.ok) { btn.disabled = false; btn.textContent = "Retry"; toast(start.error || "Download failed", "err"); return; }
        state.downloadJobs[start.job_id] = { rowEl: row, repo: r.repo_id, file: f.path };
        btn.disabled = false;
        btn.dataset.jobId = start.job_id;
        btn.textContent = "Cancel";
        btn.title = "Cancel this download";
        row.querySelector(".file-note").textContent = "connecting…";
        row.querySelector(".progress > i").style.width = "2%";
      });
      body.appendChild(row);
    });

    // if some of these files are already downloading in the background (for
    // instance started before the app was restarted) show that straight away
    try {
      const dl = await api("downloads_list");
      (dl.jobs || []).forEach((j) => {
        if (!j.active) return;
        const rows = Array.from(body.querySelectorAll(".file-row"));
        const hit = rows.find((rw) => rw.querySelector(".file-name").textContent.trim() === (j.name || ""));
        if (!hit) return;
        const b = hit.querySelector("button[data-install]");
        if (!b || b.dataset.jobId) return;
        state.downloadJobs[j.job_id] = { rowEl: hit, repo: j.repo_id, file: j.filename };
        b.disabled = false;
        b.dataset.jobId = j.job_id;
        b.textContent = "Cancel";
        b.title = "Cancel this download";
        hit.querySelector(".progress > i").style.width = Math.max(2, Number(j.percent) || 0) + "%";
        hit.querySelector(".file-note").textContent =
          `${fmtBytes(j.downloaded)} / ${fmtBytes(j.total || j.expected_size)} · ${(j.speed_mbps || 0).toFixed(1)} MB/s`;
      });
    } catch (e) { /* not fatal */ }
  }

  /* ──────────────────────────── params drawer ──────────────────────────── */
  const PARAM_SPEC = [
    {
      title: "Sampling",
      items: [
        { k: "temperature", label: "Temperature", desc: "Higher = more creative, lower = more focused.", type: "range", min: 0, max: 2, step: 0.01 },
        { k: "top_p", label: "Top-p (nucleus)", desc: "Keep only the most probable tokens summing to p.", type: "range", min: 0.05, max: 1, step: 0.01 },
        { k: "top_k", label: "Top-k", desc: "Limit sampling to the k most likely tokens.", type: "num", min: 0, max: 300, step: 1 },
        { k: "min_p", label: "Min-p", desc: "Relative probability floor — a modern alternative to top-p.", type: "range", min: 0, max: 0.5, step: 0.01 },
      ],
    },
    {
      title: "Repetition control",
      items: [
        { k: "repeat_penalty", label: "Repeat penalty", desc: "Penalise tokens that already appeared. 1.0 = off.", type: "range", min: 0.5, max: 2, step: 0.01 },
        { k: "presence_penalty", label: "Presence penalty", desc: "Discourage repeating any token that appeared.", type: "range", min: -2, max: 2, step: 0.05 },
        { k: "frequency_penalty", label: "Frequency penalty", desc: "Discourage repeating tokens proportionally to count.", type: "range", min: -2, max: 2, step: 0.05 },
      ],
    },
    {
      title: "Length",
      items: [
        { k: "max_tokens", label: "Max new tokens", desc: "Upper bound on the reply length.", type: "num", min: 16, max: 32768, step: 16 },
        { k: "seed", label: "Seed", desc: "-1 = random each time. Fixed value = reproducible answers.", type: "num", min: -1, max: 2147483647, step: 1 },
      ],
    },
    {
      title: "Context & performance",
      items: [
        { k: "n_ctx", label: "Context size", desc: "Total tokens the model can see (prompt + reply).", type: "num", min: 256, max: 131072, step: 256 },
        { k: "n_batch", label: "Batch size", desc: "Prompt processing batch. 256 is the sweet spot on most CPUs.", type: "num", min: 8, max: 4096, step: 8 },
        { k: "n_threads", label: "CPU threads", desc: "0 = auto (physical cores). More than the physical core count is slower, so it is capped there.", type: "num", min: 0, max: 256, step: 1 },
        { k: "n_gpu_layers", label: "GPU layers", desc: "0 = pure CPU (works everywhere). >0 offloads layers to a supported GPU.", type: "num", min: 0, max: 999, step: 1 },
        { k: "flash_attn", label: "Flash attention", desc: "Can speed up long contexts on supported builds; test it — on some CPUs it is slower.", type: "switch" },
        { k: "use_mmap", label: "Memory-map file", desc: "Keeps RAM low by paging the model file.", type: "switch" },
        { k: "use_mlock", label: "Lock in RAM", desc: "Prevents the model from being swapped to disk.", type: "switch" },
      ],
    },
    {
      title: "Advanced",
      items: [
        { k: "mirostat_mode", label: "Mirostat", desc: "0 = off, 1 or 2 = adaptive perplexity control.", type: "select", options: [[0, "Off"], [1, "Mirostat 1"], [2, "Mirostat 2"]] },
        { k: "mirostat_tau", label: "Mirostat target τ", desc: "Target entropy.", type: "range", min: 0, max: 10, step: 0.1 },
        { k: "mirostat_eta", label: "Mirostat rate η", desc: "Learning rate of the controller.", type: "range", min: 0, max: 1, step: 0.01 },
        { k: "typical_p", label: "Typical-p", desc: "Locally typical sampling (1.0 = off).", type: "range", min: 0.5, max: 1, step: 0.01 },
        { k: "tfs_z", label: "TFS-Z", desc: "Tail-free sampling (1.0 = off).", type: "range", min: 0, max: 2, step: 0.01 },
        { k: "chat_format", label: "Chat template", desc: "Auto uses the GGUF's own template.", type: "select", options: "formats" },
        { k: "stream", label: "Stream tokens", desc: "Show words as they are generated.", type: "switch" },
        { k: "stop", label: "Stop sequences", desc: "One per line — generation halts when one appears.", type: "lines" },
        { k: "system_prompt", label: "System prompt", desc: "Instructions applied to every conversation.", type: "textarea" },
      ],
    },
  ];

  async function openParams(modelKey) {
    const key = modelKey != null ? modelKey : (state.models.find((m) => m.loaded) || {}).key || state.activeModelKey || "";
    state.paramsKey = key;
    const res = await api("model_params_get", key);
    state.params = res.params || {};
    state.defaults = res.defaults || {};
    const m = state.models.find((x) => x.key === key);
    $("#drawer-sub").textContent = key
      ? `${m ? m.name : key} — saved for this model`
      : "Global defaults for every model";
    renderParams();
    $("#drawer").classList.add("open");
    $("#drawer").setAttribute("aria-hidden", "false");
    $("#drawer-backdrop").classList.remove("hidden");
  }

  function closeDrawer() {
    $("#drawer").classList.remove("open");
    $("#drawer").setAttribute("aria-hidden", "true");
    $("#drawer-backdrop").classList.add("hidden");
  }

  function fmtVal(v) {
    if (typeof v === "number") return Number.isInteger(v) ? String(v) : String(v);
    return String(v == null ? "" : v);
  }

  function renderParams() {
    const body = $("#drawer-body");
    body.innerHTML = "";
    PARAM_SPEC.forEach((group) => {
      const t = document.createElement("div");
      t.className = "param-group-title";
      t.textContent = group.title;
      body.appendChild(t);
      group.items.forEach((item) => {
        const row = document.createElement("div");
        row.className = "param-row";
        const lab = document.createElement("div");
        lab.className = "p-label";
        lab.innerHTML = `<div class="p-name">${esc(item.label)}</div><div class="p-desc">${esc(item.desc)}</div>`;
        const ctrl = document.createElement("div");
        ctrl.className = "setting-control";
        const val = state.params[item.k];

        if (item.type === "range") {
          const input = document.createElement("input");
          input.type = "range"; input.className = "range";
          input.min = item.min; input.max = item.max; input.step = item.step;
          input.value = Number(val != null ? val : item.min);
          const out = document.createElement("span");
          out.className = "range-val";
          out.textContent = fmtVal(Number(input.value).toFixed(item.step < 0.05 ? 2 : 2));
          input.addEventListener("input", () => {
            state.params[item.k] = Number(input.value);
            out.textContent = Number(input.value).toFixed(item.step < 0.05 ? 2 : 2);
          });
          ctrl.appendChild(input); ctrl.appendChild(out);
        } else if (item.type === "num") {
          const input = document.createElement("input");
          input.type = "number"; input.className = "num-input";
          input.min = item.min; input.max = item.max; input.step = item.step;
          input.value = val != null ? val : 0;
          input.addEventListener("input", () => { state.params[item.k] = Number(input.value); });
          ctrl.appendChild(input);
        } else if (item.type === "switch") {
          const sw = document.createElement("label");
          sw.className = "switch";
          const input = document.createElement("input");
          input.type = "checkbox";
          input.checked = !!val;
          input.addEventListener("change", () => { state.params[item.k] = input.checked; });
          sw.appendChild(input);
          sw.appendChild(document.createElement("span"));
          ctrl.appendChild(sw);
        } else if (item.type === "select") {
          const sel = document.createElement("select");
          sel.className = "text-input";
          let opts = item.options;
          if (opts === "formats") {
            opts = (state.boot && state.boot.chat_formats ? state.boot.chat_formats : ["auto"]).map((f) => [f, f]);
          }
          opts.forEach(([v, label]) => {
            const o = document.createElement("option");
            o.value = v; o.textContent = label;
            sel.appendChild(o);
          });
          sel.value = val != null && val !== "" ? val : opts[0][0];
          sel.addEventListener("change", () => { state.params[item.k] = sel.value; });
          ctrl.appendChild(sel);
        } else if (item.type === "lines") {
          const ta = document.createElement("textarea");
          ta.className = "text-input";
          ta.style.minHeight = "60px";
          ta.placeholder = "one stop string per line";
          ta.value = Array.isArray(val) ? val.join("\n") : (val || "");
          ta.addEventListener("input", () => {
            state.params[item.k] = ta.value.split("\n").filter((s) => s.length);
          });
          ctrl.appendChild(ta);
          ctrl.style.width = "190px";
        } else if (item.type === "textarea") {
          const ta = document.createElement("textarea");
          ta.className = "text-input";
          ta.value = val || "";
          ta.addEventListener("input", () => { state.params[item.k] = ta.value; });
          ctrl.appendChild(ta);
          ctrl.style.width = "200px";
        }
        row.appendChild(lab);
        row.appendChild(ctrl);
        body.appendChild(row);
      });
    });
  }

  async function saveParams() {
    const patch = Object.assign({}, state.params);
    if (Array.isArray(patch.stop)) patch.stop = patch.stop.filter((s) => s);
    const res = await api("model_params_set", patch, state.paramsKey || "");
    if (res.ok) {
      state.params = res.params;
      toast(res.reloaded ? "Saved — model reloaded with new settings" : "Model settings saved", "ok");
      if (res.reloaded) refreshModels();
      closeDrawer();
    } else {
      toast("Could not save settings", "err");
    }
  }

  async function resetParams() {
    const res = await api("model_params_reset", state.paramsKey || "");
    if (res.ok) {
      state.params = res.params;
      renderParams();
      toast("Reset to defaults", "ok");
    }
  }

  /* ──────────────────────────── settings view ──────────────────────────── */
  function themeCardHtml(t) {
    return `<div class="theme-card ${t.id === state.theme ? "active" : ""}" data-theme="${t.id}">
      <div class="theme-swatch">
        <i style="background:${t.colors[0]}"></i><i style="background:${t.colors[1]}"></i><i style="background:${t.colors[2]}"></i>
      </div>
      <div class="theme-name">${esc(t.name)}</div>
      <div class="theme-desc">${esc(t.desc)}</div>
    </div>`;
  }

  async function renderSettings() {
    const box = $("#settings-scroll");
    const s = state.settings || {};
    const ui = s.ui || {};
    const sys = state.system || {};
    const eng = state.boot ? state.boot.engine : {};
    box.innerHTML = `
      <div class="card">
        <div class="card-title">🎨 Appearance</div>
        <div class="card-sub">Five hand-tuned themes. The whole app re-skins instantly and the choice is remembered.</div>
        <div class="theme-grid" id="theme-grid">${THEMES.map(themeCardHtml).join("")}</div>
        <div class="setting-row" style="margin-top:14px">
          <div class="setting-label"><div class="t">Text size</div><div class="d">Scale the whole interface.</div></div>
          <div class="setting-control">
            <input type="range" class="range" id="set-font" min="0.8" max="1.4" step="0.05" value="${ui.font_scale || 1}">
            <span class="range-val" id="set-font-val">${(ui.font_scale || 1).toFixed(2)}×</span>
          </div>
        </div>
        <div class="setting-row">
          <div class="setting-label"><div class="t">Smooth animations</div><div class="d">Fades, slides and hover lifts.</div></div>
          <div class="setting-control"><label class="switch"><input type="checkbox" id="set-anim" ${ui.animate !== false ? "checked" : ""}><span></span></label></div>
        </div>
        <div class="setting-row">
          <div class="setting-label"><div class="t">Wrap long code lines</div><div class="d">Off = horizontal scroll inside code blocks.</div></div>
          <div class="setting-control"><label class="switch"><input type="checkbox" id="set-codewrap" ${ui.code_wrap !== false ? "checked" : ""}><span></span></label></div>
        </div>
      </div>

      <div class="card">
        <div class="card-title">💬 Chat behaviour</div>
        <div class="card-sub">How the composer and the transcript behave.</div>
        <div class="setting-row">
          <div class="setting-label"><div class="t">Enter sends the message</div><div class="d">Off = Enter adds a new line (use the send button).</div></div>
          <div class="setting-control"><label class="switch"><input type="checkbox" id="set-sendenter" ${ui.send_on_enter !== false ? "checked" : ""}><span></span></label></div>
        </div>
        <div class="setting-row">
          <div class="setting-label"><div class="t">Show speed & timing</div><div class="d">Tokens per second, duration and time-to-first-token.</div></div>
          <div class="setting-control"><label class="switch"><input type="checkbox" id="set-timings" ${ui.show_timings !== false ? "checked" : ""}><span></span></label></div>
        </div>
      </div>

      <div class="card">
        <div class="card-title">📦 Models & storage</div>
        <div class="card-sub">Where downloaded GGUF models live on this device.</div>
        <div class="setting-row">
          <div class="setting-label"><div class="t">Models folder</div><div class="d" id="models-dir-label"></div></div>
          <div class="setting-control">
            <button class="btn btn-sm" data-action="open-models-folder">Open folder</button>
            <button class="btn btn-sm" data-action="import-gguf">Import .gguf</button>
          </div>
        </div>
        <div class="setting-row">
          <div class="setting-label"><div class="t">Inference engine</div><div class="d" id="engine-label"></div></div>
          <div class="setting-control" id="engine-action"></div>
        </div>
      </div>

      <div class="card">
        <div class="card-title">🤗 HuggingFace</div>
        <div class="card-sub">Optional access token — only needed for gated repositories. Stored locally.</div>
        <div class="setting-row">
          <div class="setting-label"><div class="t">Access token</div><div class="d">Leave empty for public models.</div></div>
          <div class="setting-control"><input class="text-input" id="set-token" type="password" placeholder="hf_…" style="width:220px"></div>
        </div>
        <div class="setting-row">
          <div class="setting-label"><div class="t">Connection</div><div class="d" id="net-label"></div></div>
          <div class="setting-control"><button class="btn btn-sm" data-action="net-check">Test connection</button></div>
        </div>
      </div>

      <div class="card">
        <div class="card-title">🖥️ This device</div>
        <div class="kv" id="sys-kv"></div>
      </div>

      <div class="card">
        <div class="card-title">ℹ️ About JMAK HF</div>
        <div class="card-sub">
          Version ${esc(state.boot ? state.boot.app.version : "")} · built with Python + pywebview ·
          runs on macOS, Windows and Linux.<br>
          Data folder: <span id="data-dir-label"></span>
        </div>
        <div class="setting-row">
          <div class="setting-label"><div class="t">Reset all settings</div><div class="d">Restores themes, model parameters and UI options to their defaults. Conversations and models are kept.</div></div>
          <div class="setting-control"><button class="btn btn-sm btn-danger" data-action="reset-settings">Reset</button></div>
        </div>
      </div>`;

    // theme cards
    $$("#theme-grid .theme-card").forEach((c) => {
      c.addEventListener("click", () => applyTheme(c.dataset.theme, true));
    });
    // font scale
    const fontEl = $("#set-font"), fontVal = $("#set-font-val");
    fontEl.addEventListener("input", () => {
      const v = Number(fontEl.value);
      fontVal.textContent = v.toFixed(2) + "×";
      document.documentElement.style.setProperty("--font-scale", v);
      state.settings.ui.font_scale = v;
    });
    fontEl.addEventListener("change", () => saveUI({ font_scale: Number(fontEl.value) }));

    $("#set-anim").addEventListener("change", (e) => {
      document.body.classList.toggle("no-anim", !e.target.checked);
      saveUI({ animate: e.target.checked });
    });
    $("#set-codewrap").addEventListener("change", (e) => {
      document.body.classList.toggle("code-wrap", e.target.checked);
      saveUI({ code_wrap: e.target.checked });
    });
    $("#set-sendenter").addEventListener("change", (e) => saveUI({ send_on_enter: e.target.checked }));
    $("#set-timings").addEventListener("change", (e) => saveUI({ show_timings: e.target.checked }));

    $("#models-dir-label").textContent = state.boot ? state.boot.app.models_dir : "";
    $("#data-dir-label").textContent = state.boot ? state.boot.app.data_dir : "";
    fillEngineInfo();
    fillSystemKV();
    const tok = $("#set-token");
    tok.value = (s.hub && s.hub.token) || "";
    tok.addEventListener("change", () => api("settings_update", { hub: { token: tok.value.trim() } }));
    $("#net-label").textContent = state.online
      ? "Online — the model store can search and download."
      : "Offline — the store shows cached results; installed models keep working.";
  }

  function fillEngineInfo() {
    const el = $("#engine-label"), act = $("#engine-action");
    if (!el || !act) return;
    const eng = (state.boot && state.boot.engine) || {};
    const avail = eng.available || {};
    el.textContent = avail.ok
      ? `llama-cpp-python ${avail.version} — ready.`
      : `Not installed (${avail.error || "unknown"}). Chat needs it.`;
    act.innerHTML = "";
    if (!avail.ok) {
      const b = document.createElement("button");
      b.className = "btn btn-sm btn-primary";
      b.textContent = "Install engine";
      b.addEventListener("click", async () => {
        b.disabled = true;
        b.innerHTML = '<span class="spinner"></span> Installing…';
        await api("engine_install");
        const log = document.createElement("pre");
        log.id = "engine-install-log";
        log.style.cssText = "max-height:140px;overflow:auto;font-size:.68rem;color:var(--text-faint);white-space:pre-wrap;margin-top:10px";
        act.parentElement.appendChild(log);
      });
      act.appendChild(b);
    } else {
      const b = document.createElement("button");
      b.className = "btn btn-sm";
      b.textContent = "Refresh";
      b.addEventListener("click", async () => { await refreshSystem(); fillEngineInfo(); });
      act.appendChild(b);
    }
  }

  function fillSystemKV() {
    const kv = $("#sys-kv");
    if (!kv) return;
    const s = state.system || {};
    const rows = [
      ["Operating system", s.os_label + " · " + s.arch],
      ["CPU", `${s.cpu} (${s.cpu_cores} cores)`],
      ["Memory", `${s.ram_gb} GB total` + (s.ram_available_gb ? ` · ${s.ram_available_gb} GB free` : "")],
      ["GPU", (s.gpu && s.gpu.name ? s.gpu.name : "not detected") + (s.gpu && s.gpu.note ? ` — ${s.gpu.note}` : "")],
      ["Free disk", s.free_disk_gb + " GB"],
      ["Suggested quant", s.recommended_quant || ""],
      ["Engine", s.engine_ready ? "llama-cpp-python " + s.engine_version : "not installed"],
    ];
    kv.innerHTML = rows.map(([k, v]) =>
      `<div class="item"><div class="k">${esc(k)}</div><div class="v">${esc(String(v))}</div></div>`).join("");
  }

  async function saveUI(patch) {
    const res = await api("settings_update", { ui: patch }).catch(() => null);
    if (res && res.settings) state.settings = res.settings;
  }

  async function refreshSystem() {
    const res = await api("system_info").catch(() => null);
    if (res) {
      state.system = res;
      state.engineReady = !!res.engine_ready;
      fillSystemKV();
      updateBadges();
    }
  }

  /* ──────────────────────────── badges ──────────────────────────── */
  function updateBadges() {
    const net = $("#net-badge");
    net.textContent = state.online ? "online" : "offline";
    net.className = "badge " + (state.online ? "ok" : "warn");
    const eng = $("#engine-badge");
    eng.textContent = state.engineReady ? "engine ready" : "engine missing";
    eng.className = "badge " + (state.engineReady ? "ok" : "bad");
    const ram = $("#ram-badge");
    ram.textContent = (state.system.ram_gb || "?") + " GB RAM";
  }

  /* ──────────────────────────── composer ──────────────────────────── */
  function autoGrow(el) {
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 190) + "px";
  }

  function bindEvents() {
    // nav
    $$(".nav-item").forEach((n) => n.addEventListener("click", () => setView(n.dataset.view)));

    // delegated actions
    document.addEventListener("click", (e) => {
      const act = e.target.closest("[data-action]");
      if (act) {
        const a = act.dataset.action;
        if (a === "new-chat") { newChat(); }
        else if (a === "toggle-sidebar") {
          const app = $("#app");
          app.classList.toggle("collapsed");
          setTimeout(() => window.dispatchEvent(new Event("resize")), 320);
        }
        else if (a === "open-params") openParams();
        else if (a === "close-drawer") closeDrawer();
        else if (a === "params-save") saveParams();
        else if (a === "params-reset") resetParams();
        else if (a === "close-modal") $("#modal-backdrop").classList.add("hidden");
        else if (a === "go-store") setView("store");
        else if (a === "go-models") setView("models");
        else if (a === "import-gguf") importGguf();
        else if (a === "open-models-folder") api("models_open_folder").then((r) => {
          if (r && r.ok) toast("Opened " + r.path); else toast("Could not open folder", "err");
        });
        else if (a === "models-refresh") { refreshModels(); toast("Refreshed"); }
        else if (a === "store-refresh") doStoreSearch(state.store.query);
        else if (a === "downloads-open-folder") api("downloads_open_folder").then((r) => {
          if (r && r.ok) toast("Opened " + r.path); else toast("Could not open folder", "err");
        });
        else if (a === "downloads-clear") api("downloads_clear").then((r) => {
          toast(`Cleared ${r.removed || 0} finished download(s)`, "ok");
          refreshDownloads();
        });
        else if (a === "send") sendMessage();
        else if (a === "attach-files") attachFiles();
        else if (a === "stop") stopGeneration();
        else if (a === "net-check") testConnection();
        else if (a === "reset-settings") resetAllSettings();
        return;
      }
      // download row buttons
      const dlBtn = e.target.closest("[data-dl-action]");
      if (dlBtn) {
        const row = dlBtn.closest(".dl-row");
        downloadAction(dlBtn.dataset.dlAction, row && row.dataset.jobId, dlBtn);
        return;
      }
      // copy buttons inside code fences
      const copyBtn = e.target.closest("[data-copy]");
      if (copyBtn) {
        const code = document.getElementById(copyBtn.dataset.copy);
        if (code) { copyText(code.textContent); copyBtn.textContent = "Copied"; setTimeout(() => (copyBtn.textContent = "Copy"), 1200); }
        return;
      }
      // external links
      const link = e.target.closest('a[data-external]');
      if (link) {
        e.preventDefault();
        api("open_external", link.getAttribute("href")).catch(() => {});
      }
    });

    $("#drawer-backdrop").addEventListener("click", closeDrawer);
    $("#modal-backdrop").addEventListener("click", (e) => {
      if (e.target.id === "modal-backdrop") e.target.classList.add("hidden");
    });

    // composer
    const input = $("#input");
    bindAttachmentDrop();
    input.addEventListener("input", () => autoGrow(input));
    input.addEventListener("keydown", (e) => {
      const sendOnEnter = !state.settings.ui || state.settings.ui.send_on_enter !== false;
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        if (sendOnEnter) { e.preventDefault(); sendMessage(); }
      } else if (e.key === "Enter" && e.metaKey) {
        e.preventDefault(); sendMessage();
      }
    });

    // model select
    $("#model-select").addEventListener("change", (e) => {
      const key = e.target.value;
      if (key) loadModel(key);
    });

    // keyboard shortcuts
    document.addEventListener("keydown", (e) => {
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === "k") { e.preventDefault(); newChat(); }
      if (mod && e.key.toLowerCase() === "n") { e.preventDefault(); newChat(); }
      if (mod && e.key === ",") { e.preventDefault(); setView("settings"); }
      if (e.key === "Escape") {
        closeDrawer();
        $("#modal-backdrop").classList.add("hidden");
      }
    });
  }

  async function importGguf() {
    const res = await api("models_import").catch((e) => ({ ok: false, error: e.message }));
    if (!res || res.cancelled) return;
    if (!res.ok) { toast(res.error || "Import failed", "err"); return; }
    if (res.already) { toast("That file is already in your library", "ok"); refreshModels(); return; }
    toast("Importing " + res.filename + "…");
  }

  async function testConnection() {
    const res = await api("store_online").catch(() => ({ online: false }));
    state.online = !!res.online;
    updateBadges();
    toast(state.online ? "Connected to HuggingFace ✓" : "No internet connection", state.online ? "ok" : "err");
    const lbl = $("#net-label");
    if (lbl) lbl.textContent = state.online
      ? "Online — the model store can search and download."
      : "Offline — the store shows cached results; installed models keep working.";
  }

  async function resetAllSettings() {
    if (!window.confirm("Reset all JMAK HF settings to their defaults?\n\nConversations and models are NOT deleted.")) return;
    const res = await api("settings_reset");
    if (res.ok) {
      state.settings = res.settings;
      applyTheme(state.settings.theme, false);
      applyUISettings();
      renderSettings();
      toast("Settings reset", "ok");
    }
  }

  function applyUISettings() {
    const ui = (state.settings && state.settings.ui) || {};
    document.documentElement.style.setProperty("--font-scale", ui.font_scale || 1);
    document.body.classList.toggle("no-anim", ui.animate === false);
    document.body.classList.toggle("code-wrap", ui.code_wrap !== false);
    const sbw = ui.sidebar_width || 300;
    document.documentElement.style.setProperty("--sidebar-w", sbw + "px");
  }

  /* ──────────────────────────── init ──────────────────────────── */
  async function init() {
    let boot;
    try {
      boot = await api("bootstrap");
    } catch (e) {
      document.body.innerHTML = `<div style="padding:40px;font-family:sans-serif;color:#fff">
        <h2>JMAK HF could not reach its backend</h2><pre>${esc(e.message)}</pre></div>`;
      return;
    }
    state.boot = boot;
    state.settings = boot.settings || {};
    state.system = boot.system || {};
    state.models = boot.models || [];
    state.chats = boot.chats || [];
    state.online = !!boot.online;
    state.engineReady = !!(boot.system && boot.system.engine_ready);
    state.activeModelKey = state.settings.active_model || "";
    state.loadedKey = (boot.engine && boot.engine.loaded && boot.engine.model) ? boot.engine.model.key : "";
    state.params = (state.settings.model || {});

    applyUISettings();
    applyTheme(state.settings.theme || "midnight", false);
    buildThemeDots();
    bindEvents();
    bindStore();
    updateBadges();
    updateModelPill();
    renderChats();
    renderModelsView();
    updateContextHint();
    startDownloadPoll();
    refreshDownloads();

    // load default model context if a model is already loaded
    if (state.loadedKey) {
      try {
        const p = await api("model_params_get", state.loadedKey);
        if (p && p.params) { state.params = p.params; state.defaults = p.defaults || {}; }
      } catch (e) {}
    }

    // first run: open the store so the user immediately sees models.
    // Otherwise resume the most recent conversation.
    if (!state.models.length) {
      setView("store");
      doStoreSearch("");
    } else {
      setView("chat");
      if (state.chats.length) await openChat(state.chats[0].id);
    }

    // brand subtitle with version
    const bs = $("#brand-sub");
    if (bs) bs.textContent = `v${boot.app.version} · ${boot.app.platform}`;
  }

  window.addEventListener("pywebviewready", () => { init(); }, { once: true });
  // safety net: if pywebview injected the api before this script ran
  if (window.pywebview && window.pywebview.api) { init(); }
})();
