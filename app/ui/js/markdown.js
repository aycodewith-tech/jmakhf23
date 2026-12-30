/* ══════════════════════════════════════════════════════════════════
   JMAK HF — dependency-free markdown renderer (offline safe)
   No CDN, no external libraries: everything runs from the local disk.
   ══════════════════════════════════════════════════════════════════ */
(function (global) {
  "use strict";

  const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  function escapeHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ESC[c]);
  }

  function inline(text) {
    let t = escapeHtml(text);

    // inline code first (protect from other rules)
    const codes = [];
    t = t.replace(/`([^`\n]+)`/g, (_, c) => {
      codes.push(c);
      return "\u0000CODE" + (codes.length - 1) + "\u0000";
    });

    // links
    t = t.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => {
      const safe = /^(https?:|mailto:|file:)/i.test(url) ? url : "#";
      return `<a href="${safe}" data-external="1" title="${safe}">${label}</a>`;
    });
    // bare urls
    t = t.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, (_, pre, url) =>
      `${pre}<a href="${url}" data-external="1">${url}</a>`);

    // bold / italic / strike
    t = t.replace(/\*\*\*([^*]+)\*\*\*/g, "<strong><em>$1</em></strong>");
    t = t.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    t = t.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    t = t.replace(/(^|[^_])_([^_\n]+)_/g, "$1<em>$2</em>");
    t = t.replace(/~~([^~]+)~~/g, "<del>$1</del>");

    // restore inline code
    t = t.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => `<code class="inline">${codes[Number(i)]}</code>`);
    return t;
  }

  function renderTable(lines) {
    const rows = lines.map((l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim()));
    if (rows.length < 2) return "";
    const head = rows[0];
    const body = rows.slice(2);
    let html = '<table><thead><tr>' + head.map((h) => `<th>${inline(h)}</th>`).join("") + "</tr></thead><tbody>";
    for (const r of body) {
      html += "<tr>" + r.map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>";
    }
    return html + "</tbody></table>";
  }

  function renderList(lines) {
    let html = "";
    let i = 0;
    while (i < lines.length) {
      const ordered = /^\s*\d+[.)]\s+/.test(lines[i]);
      const tag = ordered ? "ol" : "ul";
      html += `<${tag}>`;
      while (i < lines.length && (ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*+]\s+/).test(lines[i])) {
        const item = lines[i].replace(ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*+]\s+/, "");
        html += `<li>${inline(item)}</li>`;
        i++;
      }
      html += `</${tag}>`;
      if (i < lines.length && !(ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*+]\s+/).test(lines[i])) break;
    }
    return html;
  }

  function renderBlocks(text) {
    const lines = text.split("\n");
    let html = "";
    let i = 0;
    let para = [];

    const flushPara = () => {
      if (para.length) {
        html += `<p>${inline(para.join("<br>"))}</p>`;
        para = [];
      }
    };

    while (i < lines.length) {
      const line = lines[i];

      if (/^\s*$/.test(line)) { flushPara(); i++; continue; }

      // horizontal rule
      if (/^\s*([-*_])\s*(\1\s*){2,}$/.test(line)) { flushPara(); html += "<hr>"; i++; continue; }

      // heading
      const h = line.match(/^(#{1,6})\s+(.*)$/);
      if (h) {
        flushPara();
        const lvl = Math.min(h[1].length, 4);
        html += `<h${lvl}>${inline(h[2])}</h${lvl}>`;
        i++; continue;
      }

      // blockquote
      if (/^\s*>\s?/.test(line)) {
        flushPara();
        const buf = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          buf.push(lines[i].replace(/^\s*>\s?/, ""));
          i++;
        }
        html += `<blockquote>${renderBlocks(buf.join("\n"))}</blockquote>`;
        continue;
      }

      // table
      if (/\|/.test(line) && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s:|-]*$/.test(lines[i + 1])) {
        flushPara();
        const buf = [];
        while (i < lines.length && /\|/.test(lines[i]) && lines[i].trim() !== "") { buf.push(lines[i]); i++; }
        html += renderTable(buf);
        continue;
      }

      // list
      if (/^\s*([-*+]|\d+[.)])\s+/.test(line)) {
        flushPara();
        const buf = [];
        while (i < lines.length && (/^\s*([-*+]|\d+[.)])\s+/.test(lines[i]) || /^\s+\S/.test(lines[i]) && buf.length)) {
          buf.push(lines[i]); i++;
        }
        html += renderList(buf);
        continue;
      }

      para.push(line);
      i++;
    }
    flushPara();
    return html;
  }

  function render(source) {
    const text = String(source == null ? "" : source).replace(/\r\n?/g, "\n");
    const parts = [];
    const fence = /```([a-zA-Z0-9_+\-.#]*)\n?([\s\S]*?)(?:```|$)/g;
    let last = 0;
    let m;
    let idx = 0;
    while ((m = fence.exec(text)) !== null) {
      const before = text.slice(last, m.index);
      if (before.trim()) parts.push(renderBlocks(before));
      const lang = (m[1] || "text").toLowerCase();
      const code = escapeHtml(m[2].replace(/\n$/, ""));
      const id = "cb" + (++idx) + "_" + Math.random().toString(36).slice(2, 7);
      parts.push(
        `<div class="code-block"><div class="code-head"><span>${escapeHtml(lang)}</span>` +
        `<button data-copy="${id}">Copy</button></div>` +
        `<pre><code id="${id}">${code}</code></pre></div>`
      );
      last = m.index + m[0].length;
      if (m[0].length === 0) fence.lastIndex++;
    }
    const tail = text.slice(last);
    if (tail.trim()) parts.push(renderBlocks(tail));
    return parts.join("") || '<p class="empty-msg"></p>';
  }

  global.JMarkdown = { render, escapeHtml, inline };
})(window);
