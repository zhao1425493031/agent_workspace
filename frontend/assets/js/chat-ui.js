/* Safe Markdown subset: raw HTML is escaped; no remote runtime. */
(() => {
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  function inline(s) {
    return esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  }
  function markdown(text) {
    const parts = String(text || "").split(/```([^\n]*)\n([\s\S]*?)(?:```|$)/g);
    return parts.map((part, i) => {
      if (i % 3 === 1) return "";
      if (i % 3 === 2) return `<div class="code-block"><div class="code-bar"><span class="code-lang">${esc(parts[i-1]) || "code"}</span><button type="button" class="copy-code" aria-label="复制代码">复制</button></div><pre><code>${esc(part)}</code></pre></div>`;
      const lines = part.split("\n"); let html = "", list = false;
      for (let j = 0; j < lines.length; j++) {
        const line = lines[j];
        if (line.includes("|") && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[j+1] || "")) {
          if (list) { html += "</ul>"; list = false; }
          const cells = s => s.trim().replace(/^\||\|$/g, "").split("|");
          html += '<div class="table-scroll"><table><thead><tr>' + cells(line).map(c => `<th>${inline(c)}</th>`).join("") + "</tr></thead><tbody>";
          j += 2;
          for (; j < lines.length && lines[j].includes("|"); j++) html += "<tr>" + cells(lines[j]).map(c => `<td>${inline(c)}</td>`).join("") + "</tr>";
          j--; html += "</tbody></table></div>"; continue;
        }
        const item = line.match(/^\s*(?:[-*]|\d+\.)\s+(.+)/);
        if (item) { if (!list) html += "<ul>"; list = true; html += `<li>${inline(item[1])}</li>`; continue; }
        if (list) { html += "</ul>"; list = false; }
        const heading = line.match(/^(#{1,4})\s+(.+)/);
        if (heading) html += `<h${heading[1].length+1}>${inline(heading[2])}</h${heading[1].length+1}>`;
        else if (line.startsWith("> ")) html += `<blockquote>${inline(line.slice(2))}</blockquote>`;
        else if (line.trim()) html += `<p>${inline(line)}</p>`;
      }
      return html + (list ? "</ul>" : "");
    }).join("");
  }
  let persisted = [], partial = "", cache = "", error = "";
  function render() {
    const box = document.getElementById("chat-messages"); if (!box) return;
    const key = JSON.stringify([persisted, partial, error]); if (key === cache) return; cache = key;
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 100;
    box.innerHTML = persisted.map(m => `<article class="chat-message ${m.role === "user" ? "user" : "assistant"}"><div class="message-label">${m.role === "user" ? "你" : "WORKSPACE"}</div><div class="markdown">${markdown(m.content)}</div><button class="copy-message ghost tiny" type="button" data-message-id="${esc(m.id)}">复制</button></article>`).join("")
      + (partial ? `<article class="chat-message assistant streaming"><div class="message-label">WORKSPACE · 正在回答</div><div class="markdown">${markdown(partial)}</div></article>` : "")
      + (error ? `<div class="chat-error" role="alert">${esc(error)}</div>` : "");
    if (atBottom) box.scrollTop = box.scrollHeight;
  }
  function composeInitialUserText(name, description) {
    const title = String(name || "").trim();
    const body = String(description || "").trim();
    if (!body) return title;
    if (body === title || body.startsWith(title + "\n")) return body;
    return title + "\n" + body;
  }
  window.WorkspaceChat = {
    markdown,
    reset(data) { persisted = data.messages?.length ? data.messages : [{id:"legacy-user", role:"user", content:composeInitialUserText(data.name, data.description)}, ...(data.result ? [{id:"legacy-answer",role:"assistant",content:data.result}] : [])]; partial = ""; error = data.error_message || ""; cache = ""; render(); },
    update(data) { if (data.messages?.length) persisted = data.messages; error = data.error_message || ""; if (["completed","cancelled","failed","timed_out"].includes(data.status) || data.result) partial = ""; render(); },
    event(e) { if (e.payload?.child) return; if (e.event_type === "response_start") partial = ""; if (e.event_type === "response_delta") partial += e.content || ""; if (e.event_type === "response_end") partial = e.payload?.has_tools ? "" : (e.content || partial); render(); },
    state(text) { document.getElementById("chat-state").textContent = text; }
  };
  document.addEventListener("click", async e => {
    const code = e.target.closest(".copy-code"), msg = e.target.closest(".copy-message");
    if (!code && !msg) return;
    const btn = code || msg;
    const value = code ? code.closest(".code-block").querySelector("code").textContent : persisted.find(m => m.id === msg.dataset.messageId)?.content;
    const original = btn.dataset.label || btn.textContent;
    btn.dataset.label = original;
    try {
      await navigator.clipboard.writeText(value || "");
      btn.textContent = "已复制";
    } catch {
      btn.textContent = "复制失败";
    }
    setTimeout(() => { btn.textContent = btn.dataset.label || "复制"; }, 1600);
  });
})();
