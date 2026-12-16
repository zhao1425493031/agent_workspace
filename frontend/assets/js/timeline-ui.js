/* A single chronological thread: messages, activities and deliverables. */
(() => {
  const markdown = window.WorkspaceChat.markdown;
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const terminal = s => ["completed", "failed", "cancelled", "timed_out"].includes(s);
  const names = {web_search:"检索资料", fetch_url:"阅读来源", write_file:"写入文件", read_file:"读取文件", list_dir:"查看工作目录", run_shell:"执行验证", spawn_agents:"并行协作", handoff_to_agent:"交接助手", ask_user:"等待你的回复", memory_search:"查找参考", memory_write:"保存记忆", db_schema:"查看库结构", sql_query:"查询数据库", host_status:"主机巡检", repo_status:"仓库状态", repo_diff:"仓库 Diff", create_archive:"打包 ZIP"};
  const normalized = t => { const s=String(t || ""); return /^\d{4}-\d\d-\d\dT/.test(s) && !/(Z|[+-]\d\d:\d\d)$/i.test(s) ? s+"Z" : s; };
  const stamp = t => { const n = Date.parse(normalized(t)); return Number.isFinite(n) ? n : 0; };
  const time = t => t ? new Date(normalized(t)).toLocaleTimeString("zh-CN", {hour:"2-digit", minute:"2-digit",timeZone:"Asia/Tokyo"}) : "";
  let data = {}, messages = [], events = new Map(), partial = "", partialAt = "", cache = "", lastState = "", draftFrame = null;
  let streamOpen = false, streamBlocked = false, pumping = false, eventQueue = [], heldUpdate = null;
  let received = new Set();
  const smooth = window.createSmoothStream({
    instant: () => document.visibilityState === "hidden" || (typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches),
    onText(text) {
      partial = text;
      const box = document.getElementById("chat-messages");
      if (!box) return;
      const surface = box.querySelector(".live-response .message-surface");
      if (!surface) { render(); return; }
      const bottom = box.scrollHeight - box.scrollTop - box.clientHeight < 100;
      surface.innerHTML = markdown(text);
      if (bottom) box.scrollTop = box.scrollHeight;
    }
  });

  function project(msgs, evs, files, status) {
    // Message array order is the conversation turn order. Timestamps alone are
    // unreliable when a follow-up arrives before the previous answer is saved.
    const nodes = msgs.map((m, i) => ({...m, type:"message", key:"m-" + m.id, order:i, at:stamp(m.created_at), turn:i}));
    const pending = new Map();
    for (const e of evs) {
      const p = e.payload || {}, tool = p.tool || e.title;
      const correlation = p.tool_call_id || tool + "|" + (p.agent || "");
      if (e.event_type === "tool_call") {
        const item = {type:"activity", key:"e-"+e.seq, at:stamp(e.created_at), order:e.seq,
          tool, title:names[tool] || tool, agent:p.agent || "Workspace", state:terminal(status) ? "interrupted" : "running", content:e.content || "", started:e.created_at};
        nodes.push(item);
        if (!pending.has(correlation)) pending.set(correlation, []);
        pending.get(correlation).push(item);
      } else if (e.event_type === "tool_result") {
        const queue = pending.get(correlation), item = queue?.shift();
        if (item) { item.state = p.ok === false ? "failed" : "done"; item.result = e.content; item.duration = Math.max(0, (stamp(e.created_at)-item.at)/1000); }
      } else if (e.event_type === "handoff") {
        nodes.push({type:"activity", key:"e-"+e.seq, at:stamp(e.created_at), order:e.seq, title:e.title || "交接助手", agent:p.agent, state:"done", content:e.content});
      } else if (e.event_type === "status" && (p.phase === "length_continue" || p.phase === "length_partial_tools")) {
        nodes.push({type:"activity", key:"e-"+e.seq, at:stamp(e.created_at), order:e.seq, title:e.title || "分段继续", agent:p.agent || "Workspace", state:"done", content:e.content || ""});
      } else if (e.event_type === "approval" && (p.status === "pending" || p.hitl)) {
        nodes.push({type:"question", key:"q-"+e.seq, at:stamp(e.created_at), order:e.seq, content:e.content, approvalId:p.approval_id});
      } else if (e.event_type === "memory_inject") {
        const items = Array.isArray(p.items) ? p.items : [];
        nodes.push({type:"memory", key:"mem-"+e.seq, at:stamp(e.created_at), order:e.seq, items, title:e.title || "参考记忆"});
      } else if (e.event_type === "response_end" && p.has_tools && !p.child && e.content) {
        // Skip tool-turn narration when the final assistant message already covers it.
        const covered = msgs.some(m => m.role === "assistant" && m.content && (
          m.content === e.content || m.content.startsWith(String(e.content).slice(0, 80))
        ));
        if (!covered) nodes.push({type:"narration", key:"n-"+e.seq, at:stamp(e.created_at), order:e.seq, content:e.content});
      }
    }
    const fileNodes = (files || []).map(a => {
      const last = [...evs].reverse().find(e => e.event_type === "artifact" && e.payload?.artifact_id === a.id);
      return {type:"file", key:"f-"+a.id, at:stamp(last?.created_at || a.created_at), order:999, file:a};
    });
    // Place non-message nodes by time among message turns; never reorder messages.
    // Keep file cards after the turn's assistant reply so they don't sit inside the answer.
    const msgNodes = nodes.filter(n => n.type === "message");
    const others = nodes.filter(n => n.type !== "message" && n.type !== "file").sort((a, b) => a.at - b.at || a.order - b.order);
    const placed = [];
    let oi = 0;
    for (let i = 0; i < msgNodes.length; i++) {
      const cur = msgNodes[i];
      const nextAt = msgNodes[i + 1] ? msgNodes[i + 1].at : Number.POSITIVE_INFINITY;
      while (oi < others.length && others[oi].at < cur.at) {
        placed.push(others[oi++]);
      }
      placed.push(cur);
      while (oi < others.length && others[oi].at >= cur.at && others[oi].at < nextAt) {
        placed.push(others[oi++]);
      }
      if (cur.role === "assistant") {
        const due = [];
        for (let fi = fileNodes.length - 1; fi >= 0; fi--) {
          if (fileNodes[fi].at <= nextAt) due.unshift(fileNodes.splice(fi, 1)[0]);
        }
        placed.push(...due);
      }
    }
    while (oi < others.length) placed.push(others[oi++]);
    placed.push(...fileNodes);
    return placed;
  }

  function liveResponseHtml() {
    return `<article data-node-key="stream-live" class="thread-node message-node from-assistant live-response"><span class="thread-dot assistant-dot working">✳</span><div class="message-head"><strong>Workspace</strong><span>正在回答</span></div><div class="message-surface markdown">${markdown(partial)}</div></article>`;
  }

  function activity(items) {
    const running = items.some(i => i.state === "running"), failed = items.some(i => i.state === "failed");
    const title = running ? "正在推进这一步" : failed ? "执行记录 · 有操作未完成" : `已完成 ${items.length} 项操作`;
    return `<section class="thread-node activity-node"><span class="thread-dot activity-dot ${running ? "working" : ""}">${running ? "◌" : "✓"}</span><details class="activity-stack" data-activity="${esc(items[0].key)}" ${running ? "open" : ""}><summary><span class="activity-title">${title}</span><span class="activity-preview">${esc(items.map(i=>i.title).slice(0,3).join(" · "))}</span><span class="disclosure">⌄</span></summary><div class="activity-items">${items.map(i => `<details class="activity-item ${i.state}"><summary><span class="activity-icon">${i.state === "running" ? "◌" : i.state === "failed" ? "!" : i.state === "interrupted" ? "−" : "✓"}</span><span>${esc(i.title)}</span><span class="activity-duration">${i.duration != null ? i.duration.toFixed(1)+"s" : i.state === "running" ? "进行中" : "已停止"}</span></summary><pre>${esc(i.result || i.content || "暂无详细信息")}</pre></details>`).join("")}</div></details></section>`;
  }

  function render() {
    const box = document.getElementById("chat-messages"); if (!box) return;
    const key = JSON.stringify([messages, [...events.values()], data.artifacts, data.status, data.error_message, partial]);
    if (cache === key) return; cache = key;
    const bottom = box.scrollHeight - box.scrollTop - box.clientHeight < 100;
    const previous = new Set([...box.querySelectorAll(".thread-node[data-node-key]")].map(e => e.dataset.nodeKey));
    const opened = new Set([...box.querySelectorAll("details[open][data-activity]")].map(e => e.dataset.activity));
    const nodes = project(messages, [...events.values()], data.artifacts, data.status);
    let html = '<div class="thread-date"><span></span>这段对话<span></span></div>', group = [];
    const flush = () => { if (group.length) html += activity(group); group = []; };
    let partialInserted = false;
    // Index-based: insert live bubble before the first user message that follows
    // the last assistant message (do not rely on timestamps).
    let lastAssistantIdx = -1;
    for (let i = 0; i < messages.length; i++) {
      if (messages[i].role === "assistant") lastAssistantIdx = i;
    }
    const followUpUserIds = new Set(
      messages
        .filter((m, i) => m.role === "user" && i > lastAssistantIdx)
        .map((m) => m.id)
    );
    const insertLiveBeforeFollowUp = (n) => {
      if ((!partial && !streamOpen) || partialInserted) return;
      if (n.type !== "message" || n.role !== "user") return;
      if (!followUpUserIds.has(n.id) && !String(n.id || "").startsWith("local-user-")) return;
      flush();
      html += liveResponseHtml();
      partialInserted = true;
    };
    for (const n of nodes) {
      insertLiveBeforeFollowUp(n);
      if (n.type === "activity") { group.push(n); continue; } flush();
      if (n.type === "memory") {
        const rows = (n.items || []).map((it) => `<li><code>${esc(it.title || it.id || "")}</code>${it.score != null ? ` <small>${Number(it.score).toFixed(2)}</small>` : ""}</li>`).join("");
        html += `<section class="thread-node memory-node"><span class="thread-dot memory-dot">※</span><details class="memory-inject"><summary>${esc(n.title || "参考记忆")}</summary><ul>${rows || "<li>（无条目）</li>"}</ul></details></section>`;
        continue;
      }
      if (n.type === "message" || n.type === "narration") {
        const user = n.role === "user";
        const atts = Array.isArray(n.attachments) ? n.attachments : [];
        const token = (() => { try { return localStorage.getItem("aw_session_token") || localStorage.getItem("aw_api_token") || ""; } catch { return ""; } })();
        const withToken = (url) => {
          if (!url || !token || !String(url).startsWith("/api/uploads/")) return url;
          return url + (url.includes("?") ? "&" : "?") + "access_token=" + encodeURIComponent(token);
        };
        const attHtml = atts.length ? `<div class="message-attachments">${atts.map(a => {
          const label = esc(a.name || (a.kind === "image" ? "图片" : "附件"));
          if (a.kind === "image" && a.url) {
            const href = esc(withToken(a.url));
            return `<a class="attachment-chip image" href="${href}" target="_blank" rel="noopener" title="${label}"><img src="${href}" alt="${label}"></a>`;
          }
          const ext = esc(String(a.name || "file").split(".").pop() || "file").slice(0, 5);
          return `<span class="attachment-chip file"><span class="composer-attach-ext">${ext}</span><span class="attachment-name">${label}</span></span>`;
        }).join("")}</div>` : "";
        const body = `<div class="message-stack">${attHtml}<div class="message-surface markdown">${markdown(n.content)}</div></div>`;
        html += `<article data-node-key="${esc(n.key)}" class="thread-node message-node ${user ? "from-user" : "from-assistant"}"><span class="thread-dot ${user ? "user-dot" : "assistant-dot"}">${user ? "你" : "✳"}</span><div class="message-head"><strong>${user ? "你" : "Workspace"}</strong><time>${time(n.created_at || (n.at ? new Date(n.at).toISOString() : ""))}</time></div>${body}${n.type === "message" && !user ? `<div class="message-actions"><button class="timeline-copy" type="button" data-copy-id="${esc(n.id)}">⧉ 复制</button><button class="timeline-quote" type="button" data-copy-id="${esc(n.id)}">↳ 继续讨论</button></div>` : ""}</article>`;
      } else if (n.type === "file") {
        const a = n.file, ext = a.name.split(".").pop().toUpperCase();
        html += `<section class="thread-node file-node"><span class="thread-dot file-dot">◇</span><button type="button" class="thread-artifact" data-preview-id="${esc(a.id)}" data-preview-name="${esc(a.name)}"><span class="file-type">${esc(ext)}</span><span class="file-description"><strong>${esc(a.name)}</strong><small>${Math.max(1, Math.round((a.size_bytes || 0)/1024))} KB · 点击预览与下载</small></span><span class="file-open">↗</span></button></section>`;
      } else if (n.type === "question") {
        const approval = (data.approvals || []).find(a => a.id === n.approvalId && a.status === "pending");
        html += `<section class="thread-node question-node"><span class="thread-dot question-dot">?</span><div class="thread-question"><strong>${approval ? "需要你的批准" : n.approvalId ? "确认记录" : "助手的提问"}</strong><p>${esc(n.content)}</p>${approval ? `<div class="question-actions"><button type="button" data-thread-approval="${esc(approval.id)}" data-approve="false">拒绝</button><button type="button" class="primary" data-thread-approval="${esc(approval.id)}" data-approve="true">批准并继续</button></div>` : n.approvalId ? '<small>该确认已处理或已过期</small>' : '<small>在下方输入框回复即可继续</small>'}</div></section>`;
      }
    }
    flush();
    // ChatGPT-aligned: ZIP only when there are multiple real files (not a lone answer md).
    const packable = (data.artifacts || []).filter((a) => {
      const n = String(a.name || "").toLowerCase();
      return n && !n.endsWith(".zip");
    });
    if (packable.length >= 2) {
      html += `<section class="thread-node zip-delivery"><span class="thread-dot file-dot">↓</span><button type="button" class="thread-artifact" data-download-bundle><span class="file-type">ZIP</span><span class="file-description"><strong>全部文件打包下载</strong><small>${packable.length} 个文件 · 保留目录结构</small></span><span class="file-open">↓</span></button></section>`;
    }
    if (partial && !partialInserted) html += liveResponseHtml();
    const hasRunningActivity = nodes.some((n) => n.type === "activity" && n.state === "running");
    if (!terminal(data.status) && !partial) {
      let workingLabel = "正在处理你的消息";
      if (data.status === "waiting_approval") workingLabel = "等待你确认后继续";
      else if (streamOpen) workingLabel = "正在生成回复…";
      else if (hasRunningActivity) workingLabel = "工具执行中…";
      else {
        const lastStatus = [...events.values()].reverse().find((e) => e.event_type === "status");
        if (lastStatus?.title) workingLabel = lastStatus.title;
      }
      html += `<div class="thread-node thread-working"><span class="thread-dot assistant-dot working">✳</span><div class="thinking-dots"><i></i><i></i><i></i></div><span>${esc(workingLabel)}</span></div>`;
    }
    if (data.error_message) html += `<div class="thread-node"><span class="thread-dot error-dot">!</span><div class="thread-error"><strong>这一步暂时没有完成</strong><p>${esc(data.error_message)}</p><small>对话已保留。你可以补充要求，或点击上方重试。</small></div></div>`;
    if (terminal(data.status)) html += `<div class="thread-end"><span>${data.status === "completed" ? "✓ 本轮已完成，可以继续追问" : "本轮已结束，可以继续对话"}</span></div>`;
    box.innerHTML = `<div class="conversation-track">${html}</div>`;
    let nodeIndex = 0;
    for (const node of box.querySelectorAll(".thread-node")) {
      node.dataset.nodeKey ||= node.querySelector("[data-activity]")?.dataset.activity || node.querySelector("[data-preview-id]")?.dataset.previewId || "static-" + nodeIndex;
      if (previous.has(node.dataset.nodeKey)) node.classList.add("seen");
      nodeIndex++;
    }
    for (const element of box.querySelectorAll("details[data-activity]")) if (opened.has(element.dataset.activity)) element.open = true;
    if (bottom) box.scrollTop = box.scrollHeight;
    document.getElementById("jump-latest")?.classList.toggle("hidden", bottom);
  }
  function schedule() { if (draftFrame) return; draftFrame = requestAnimationFrame(() => { draftFrame = null; render(); }); }
  function resetStream() { smooth.reset(); streamOpen=false;streamBlocked=false;eventQueue=[];heldUpdate=null; }
  function mergeMessages(incoming) {
    if (!incoming?.length) return messages;
    const known = new Set(incoming.map(m => m.id));
    const byServerId = new Map(incoming.map(m => [m.id, m]));
    const serverContents = new Set(incoming.filter(m => m.role === "user").map(m => m.content));
    // Drop optimistic local bubbles once the server echo arrives (prefer message_id).
    const extras = messages.filter(m => {
      if (known.has(m.id)) return false;
      const local = String(m.id || "");
      if (local.startsWith("local-user-")) {
        if (m.server_id && byServerId.has(m.server_id)) return false;
        if (serverContents.has(m.content)) return false;
      }
      return true;
    });
    return extras.length ? [...incoming, ...extras] : incoming;
  }
  function applyUpdate(next) {
    data = {...data, ...next};
    if (next.messages?.length) messages = mergeMessages(next.messages);
    else if (next.result && !messages.some(m => m.role === "assistant" && m.content === next.result)) messages.push({id:"result-"+Date.now(),role:"assistant",content:next.result,created_at:next.finished_at || new Date().toISOString()});
    if (messages.some(m=>m.role === "assistant" && m.content === partial) || next.status === "completed") partial="";
    render();
  }
  function pumpEvents() {
    if (pumping || streamBlocked) return;
    pumping=true;
    try {
      while (eventQueue.length && !streamBlocked) {
        const e=eventQueue.shift();
        if (e.payload?.child) { events.set(e.seq,e); continue; }
        if (e.event_type === "response_start") {
          smooth.reset();partial="";partialAt=e.created_at;streamOpen=true;events.set(e.seq,e);schedule();
        } else if (e.event_type === "response_delta") {
          events.set(e.seq,e);streamOpen=true;smooth.append(e.content || "");
        } else if (e.event_type === "response_end") {
          streamBlocked=true;
          smooth.replace(e.content || smooth.value() || partial);
          smooth.finish(() => {
            events.set(e.seq,e);streamOpen=false;streamBlocked=false;
            if (e.payload?.has_tools) partial="";
            render();pumpEvents();
          });
        } else { events.set(e.seq,e);schedule(); }
      }
    } finally { pumping=false; }
    if (!streamOpen && !streamBlocked && !eventQueue.length && heldUpdate) {
      const next=heldUpdate;heldUpdate=null;applyUpdate(next);
    }
  }
  function restorePartial() {
    partial = "";
    const evs = [...events.values()].filter(e => !e.payload?.child);
    for (const e of evs) {
      if (e.event_type === "response_start") { partial = ""; partialAt = e.created_at; }
      if (e.event_type === "response_delta") partial += e.content || "";
      if (e.event_type === "response_end") partial = e.payload?.has_tools ? "" : e.content || partial;
    }
    if (data.status === "completed" || messages.some(m => m.role === "assistant" && m.content === partial)) partial = "";
  }
  function composeInitialUserText(name, description) {
    const title = String(name || "").trim();
    const body = String(description || "").trim();
    if (!body) return title;
    if (body === title || body.startsWith(title + "\n")) return body;
    return title + "\n\n" + body;
  }
  window.WorkspaceChat = {
    markdown, project,
    reset(next) { resetStream();data = {...next}; events = new Map((next.events || []).map(e => [e.seq, e]));received=new Set(events.keys()); messages = next.messages?.length ? next.messages : [{id:"legacy-user",role:"user",content:composeInitialUserText(next.name, next.description),created_at:next.created_at}, ...(next.result ? [{id:"legacy-answer",role:"assistant",content:next.result,created_at:next.finished_at || next.updated_at}] : [])]; restorePartial();if(partial){smooth.replace(partial);smooth.flush();streamOpen=!terminal(next.status);}cache=""; render(); },
    update(next) {
      if (["cancelled","failed","timed_out"].includes(next.status)) {resetStream();applyUpdate(next);return;}
      if (streamOpen || streamBlocked || eventQueue.length) {
        heldUpdate={...heldUpdate,...next};
        if(next.status === "completed" && streamOpen && !streamBlocked) {
          const answer=next.result || [...(next.messages || [])].reverse().find(m=>m.role === "assistant")?.content;
          eventQueue.push({seq:"ui-completion",event_type:"response_end",content:answer || smooth.value(),payload:{has_tools:false}});pumpEvents();
        }
        return;
      }
      applyUpdate(next);
    },
    appendUser(message) {
      if (!message?.content && !(message?.attachments || []).length) return;
      const id = message.id || ("local-user-" + Date.now());
      if (messages.some(m => m.id === id || (m.role === "user" && m.content === message.content && Math.abs(stamp(m.created_at) - stamp(message.created_at || Date.now())) < 2000))) return;
      messages = [...messages, {id, role:"user", content:message.content || "", attachments: message.attachments || [], created_at:message.created_at || new Date().toISOString(), server_id: message.server_id || null}];
      cache = "";
      render();
    },
    event(e) { if (received.has(e.seq)) return;received.add(e.seq);eventQueue.push(e);pumpEvents(); },
    state(text) { if (lastState === text) return; lastState=text; const el=document.getElementById("chat-state"); if(el) el.textContent=text; },
    clear() { resetStream();received.clear();data={}; messages=[];events.clear();partial="";cache="";document.getElementById("chat-messages").innerHTML=""; },
    latest() { const box=document.getElementById("chat-messages"); box.scrollTo({top:box.scrollHeight, behavior:"smooth"}); },
    lastEventSeq() { return Math.max(0, ...[...events.keys()].filter((k) => typeof k === "number"), ...[...received].filter((k) => typeof k === "number")); },
    markServerUser(localId, serverId) {
      messages = messages.map((m) => (m.id === localId ? {...m, server_id: serverId} : m));
    }
  };
  document.addEventListener("click", async e => {
    const copy=e.target.closest(".timeline-copy"), quote=e.target.closest(".timeline-quote"), file=e.target.closest("[data-preview-id]"), approval=e.target.closest("[data-thread-approval]");
    if(copy || quote) { const m=messages.find(m=>m.id === (copy || quote).dataset.copyId); if(!m) return; if(quote) { const input=document.getElementById("chat-input"); input.value+=(input.value ? "\n" : "")+"关于这段回答：「"+m.content.slice(0,160)+"」\n我的问题是：";input.dispatchEvent(new Event("input",{bubbles:true}));input.focus(); } else { try { await navigator.clipboard.writeText(m.content); copy.textContent="✓ 已复制"; } catch {copy.textContent="复制失败";} } }
    if(file) document.dispatchEvent(new CustomEvent("workspace-preview", {detail:{id:file.dataset.previewId,name:file.dataset.previewName}}));
    if(e.target.closest("[data-download-bundle]")) document.dispatchEvent(new CustomEvent("workspace-download",{detail:{}}));
    if(approval) document.dispatchEvent(new CustomEvent("workspace-approve", {detail:{id:approval.dataset.threadApproval,approve:approval.dataset.approve}}));
  });
})();
