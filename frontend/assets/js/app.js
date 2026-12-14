const $ = (id) => document.getElementById(id);
const statusText = {
  pending: "等待中", queued: "排队中", running: "运行中", waiting_approval: "待审批",
  cancelling: "取消中", cancelled: "已取消", completed: "已完成", failed: "失败", timed_out: "超时"
};
const LANE_COLORS = ["#2f81f7", "#3fb950", "#d29922", "#a371f7", "#f85149", "#79b8ff", "#56d364"];

let tasks = [];
let agents = [];
let models = [];
let tools = [];
let runtimeSettings = null;
let activeTaskId = null;
let eventSource = null;
let timelineEvents = [];
let renderedSeq = new Set();
let selectedSeq = null;
let laneColorMap = {};
let activeArtifactId = null;

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

function shortId(id) {
  const s = String(id || "");
  return s.length > 8 ? s.slice(0, 8) : s;
}

function formatBytes(n) {
  const v = Number(n) || 0;
  if (v < 1024) return `${v} B`;
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;
  return `${(v / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTime(value) {
  if (!value) return "—";
  return new Date(value).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function summarizeArgs(args) {
  if (!args || typeof args !== "object") return "";
  const keys = Object.keys(args);
  if (!keys.length) return "";
  const parts = keys.slice(0, 3).map((k) => {
    let v = args[k];
    if (typeof v === "object") v = JSON.stringify(v);
    v = String(v ?? "");
    if (v.length > 48) v = v.slice(0, 45) + "…";
    return `${k}=${v}`;
  });
  if (keys.length > 3) parts.push(`+${keys.length - 3}`);
  return parts.join(" · ");
}

function formatEventContent(event) {
  const type = event.event_type || "status";
  const payload = event.payload || {};
  let subtitle = "";
  let summaryHtml = "";
  let body = "";

  if (type === "handoff") {
    subtitle = `${payload.from_agent || "?"} → ${payload.to_agent || "?"}`;
  } else if (type === "tool_call") {
    const tool = payload.tool || "tool";
    const argLine = summarizeArgs(payload.arguments);
    summaryHtml = `<div class="tool-summary"><code>${escapeHtml(tool)}</code>${argLine ? " " + escapeHtml(argLine) : ""}</div>`;
  } else if (type === "tool_result") {
    const tool = payload.tool || "tool";
    const ok = payload.ok !== false;
    summaryHtml = `<div class="tool-summary"><code>${escapeHtml(tool)}</code> · ${ok ? "成功" : "失败"}</div>`;
  } else if (type === "approval") {
    subtitle = payload.tool || payload.tool_name || "";
  }

  if (event.content && !["tool_call"].includes(type)) {
    body = event.content.slice(0, 800);
  } else if (type === "tool_call" && !summaryHtml && event.content) {
    body = event.content.slice(0, 400);
  }

  return { subtitle, summaryHtml, body };
}

function getApiToken() {
  return localStorage.getItem("aw_api_token") || "";
}

function setApiToken(token) {
  localStorage.setItem("aw_api_token", token || "");
}

async function api(path, options = {}) {
  const token = getApiToken();
  const headers = {
    "Content-Type": "application/json",
    ...(options.headers || {})
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(path, {
    ...options,
    headers
  });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = data.detail;
    throw new Error(typeof detail === "string" ? detail : (detail?.[0]?.msg || data.message || "请求失败"));
  }
  return data;
}

function switchView(view) {
  document.querySelectorAll(".rail-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === view);
  });
  ["run", "agents", "tools", "settings"].forEach((name) => {
    $("view-" + name).classList.toggle("hidden", name !== view);
  });
  if (view === "settings") loadSettingsInfo().catch(console.error);
}

function fillAgentSelect() {
  const enabled = agents.filter((a) => a.enabled);
  const preferred = enabled.find((a) => a.name === "Orchestrator") || enabled[0];
  $("goal-agent").innerHTML = enabled.map((a) =>
    `<option value="${escapeHtml(a.name)}" ${preferred && a.name === preferred.name ? "selected" : ""}>${escapeHtml(a.name)}</option>`
  ).join("");
}

function fillModelSelect(selected) {
  $("agent-model").innerHTML = '<option value="">默认模型</option>' + models.map((m) =>
    `<option value="${escapeHtml(m.id)}" ${selected === m.id ? "selected" : ""}>${escapeHtml(m.name)}</option>`
  ).join("");
}

function eventAgent(event) {
  const p = event.payload || {};
  return p.agent || p.lane || p.from_agent || p.to_agent || "Runtime";
}

function ensureLaneColor(agent) {
  if (!laneColorMap[agent]) {
    const idx = Object.keys(laneColorMap).length % LANE_COLORS.length;
    laneColorMap[agent] = LANE_COLORS[idx];
  }
  return laneColorMap[agent];
}

function renderLaneLegend() {
  const agentsInPlay = [...new Set(timelineEvents.map(eventAgent))];
  const legend = $("lane-legend");
  if (!agentsInPlay.length) {
    legend.hidden = true;
    legend.innerHTML = "";
    return;
  }
  legend.hidden = false;
  legend.innerHTML = agentsInPlay.map((name) => {
    const color = ensureLaneColor(name);
    return `<span class="lane-chip"><i style="background:${color}"></i>${escapeHtml(name)}</span>`;
  }).join("");
}

function renderTaskRail() {
  if (!tasks.length) {
    $("task-rail").innerHTML = '<div class="empty">还没有任务</div>';
    return;
  }
  $("task-rail").innerHTML = tasks.map((task) => `
    <button class="task-chip ${task.id === activeTaskId ? "active" : ""}" data-id="${escapeHtml(task.id)}" type="button">
      <div class="row-top">
        <b>${escapeHtml(task.name)}</b>
        <span class="id">${escapeHtml(shortId(task.id))}</span>
      </div>
      <small>${escapeHtml(task.agent)} · ${formatTime(task.updated_at)}</small>
      <div class="row-bottom">
        <span class="pill ${task.status}">${statusText[task.status] || task.status}</span>
      </div>
    </button>
  `).join("");
  $("task-rail").querySelectorAll("[data-id]").forEach((btn) => {
    btn.addEventListener("click", () => openTask(btn.dataset.id));
  });
}

function renderStats(stats) {
  $("run-stats").innerHTML = `
    <div><span>全部</span><b>${stats.total || 0}</b></div>
    <div><span>运行中</span><b>${(stats.running || 0) + (stats.waiting_approval || 0)}</b></div>
    <div><span>完成</span><b>${stats.completed || 0}</b></div>
    <div><span>失败</span><b>${stats.failed || 0}</b></div>`;
}

function renderTimeline() {
  const box = $("timeline");
  renderLaneLegend();
  if (!timelineEvents.length) {
    box.innerHTML = '<div class="empty">等待事件…</div>';
    return;
  }
  const nodes = timelineEvents.map((event) => {
    const type = event.event_type || "status";
    const agent = eventAgent(event);
    const color = ensureLaneColor(agent);
    const selected = selectedSeq === event.seq ? "selected" : "";
    const { subtitle, summaryHtml, body } = formatEventContent(event);
    return `
      <div class="t-node" style="--node-color:${color}" data-seq="${event.seq}">
        <article class="t-card ${escapeHtml(type)} ${selected}" style="--node-color:${color}">
          <div class="meta"><span class="tag">${escapeHtml(type)}</span><span>${formatTime(event.created_at)}</span></div>
          <span class="agent-tag">${escapeHtml(agent)}</span>
          <b>${escapeHtml(event.title || type)}</b>
          ${subtitle ? `<div class="sub">${escapeHtml(subtitle)}</div>` : ""}
          ${summaryHtml || ""}
          ${body ? `<pre class="body">${escapeHtml(body)}</pre>` : ""}
        </article>
      </div>`;
  }).join("");

  box.innerHTML = `
    <div class="timeline-track">
      <div class="timeline-axis"></div>
      <div class="timeline-nodes">${nodes}</div>
    </div>`;

  box.querySelectorAll("[data-seq]").forEach((node) => {
    node.addEventListener("click", () => {
      selectedSeq = Number(node.dataset.seq);
      const ev = timelineEvents.find((e) => e.seq === selectedSeq);
      if (ev?.content) {
        $("final-result").textContent = ev.content;
        switchDeliveryTab("result");
      }
      renderTimeline();
      const el = box.querySelector(`[data-seq="${selectedSeq}"]`);
      el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  });

  const last = box.querySelector(".t-node:last-child");
  last?.scrollIntoView({ behavior: "smooth", block: "end" });
}

function appendEvents(events) {
  let changed = false;
  for (const event of events) {
    if (renderedSeq.has(event.seq)) continue;
    renderedSeq.add(event.seq);
    timelineEvents.push(event);
    changed = true;
  }
  if (changed) {
    timelineEvents.sort((a, b) => a.seq - b.seq);
    renderTimeline();
  }
}

function isHtmlArtifact(name) {
  return /\.html?$/i.test(name || "");
}

function preferArtifact(list) {
  if (activeArtifactId) {
    const cur = list.find((a) => a.id === activeArtifactId);
    if (cur) return cur;
  }
  return (
    list.find((a) => isHtmlArtifact(a.name)) ||
    list.find((a) => !/\.md$/i.test(a.name)) ||
    list[list.length - 1]
  );
}

function setDeliveryEmpty(empty) {
  const emptyEl = $("delivery-empty");
  const shell = $("preview-shell");
  if (emptyEl) emptyEl.classList.toggle("hidden", !empty);
  if (shell) shell.classList.toggle("hidden", empty);
}

async function previewArtifact(id, name) {
  activeArtifactId = id;
  setDeliveryEmpty(false);
  $("preview-name").textContent = name || "预览";
  const token = getApiToken();
  const url = `/api/tasks/artifacts/${encodeURIComponent(id)}/download?access_token=${encodeURIComponent(token)}`;
  const dl = $("preview-download");
  const openBtn = $("preview-open");
  dl.hidden = false;
  dl.href = url;
  document.querySelectorAll(".artifact-chip").forEach((chip) => {
    chip.classList.toggle("active", chip.dataset.artifact === id);
  });

  const frameWrap = $("preview-frame-wrap");
  const frame = $("preview-frame");
  const pre = $("artifact-preview");

  try {
    const resp = await fetch(url, {
      headers: token ? { Authorization: `Bearer ${token}` } : {}
    });
    const text = await resp.text();
    if (isHtmlArtifact(name)) {
      frameWrap.classList.remove("hidden");
      pre.classList.add("hidden");
      openBtn.hidden = false;
      openBtn.href = url;
      frame.srcdoc = text;
    } else {
      frameWrap.classList.add("hidden");
      pre.classList.remove("hidden");
      openBtn.hidden = true;
      frame.removeAttribute("srcdoc");
      pre.textContent = text.slice(0, 20000) || "(空文件)";
    }
  } catch (err) {
    frameWrap.classList.add("hidden");
    pre.classList.remove("hidden");
    openBtn.hidden = true;
    pre.textContent = "预览失败：" + err.message;
  }
}

function renderArtifacts(artifacts) {
  const list = $("artifact-list");
  if (!artifacts?.length) {
    list.innerHTML = "";
    setDeliveryEmpty(true);
    $("preview-name").textContent = "预览";
    $("preview-download").hidden = true;
    $("preview-open").hidden = true;
    $("preview-frame-wrap").classList.add("hidden");
    $("artifact-preview").classList.add("hidden");
    $("artifact-preview").textContent = "";
    return;
  }
  setDeliveryEmpty(false);
  // Deduplicate by name (keep latest)
  const byName = new Map();
  for (const a of artifacts) byName.set(a.name, a);
  const unique = [...byName.values()];
  const tokenQ = encodeURIComponent(getApiToken());
  list.innerHTML = unique.map((a) => `
    <button class="artifact-chip ${a.id === activeArtifactId ? "active" : ""}" type="button"
      data-artifact="${escapeHtml(a.id)}" data-name="${escapeHtml(a.name)}">
      <span>${escapeHtml(a.name)} · ${formatBytes(a.size_bytes)}</span>
      <a class="dl" href="/api/tasks/artifacts/${encodeURIComponent(a.id)}/download?access_token=${tokenQ}" target="_blank" onclick="event.stopPropagation()">下载</a>
    </button>`).join("");
  list.querySelectorAll("[data-artifact]").forEach((btn) => {
    btn.addEventListener("click", () => previewArtifact(btn.dataset.artifact, btn.dataset.name));
  });
  const prefer = preferArtifact(unique);
  if (prefer) previewArtifact(prefer.id, prefer.name);
}

function switchDeliveryTab(tab) {
  document.querySelectorAll(".delivery-tabs .tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tab);
  });
  $("tab-artifacts").classList.toggle("hidden", tab !== "artifacts");
  $("tab-result").classList.toggle("hidden", tab !== "result");
}

function renderRuntimeBanner() {
  const banner = $("runtime-banner");
  if (!runtimeSettings) {
    banner.hidden = true;
    return;
  }
  const mode = runtimeSettings.executor_mode;
  if (mode === "demo") {
    banner.hidden = false;
    banner.className = "runtime-banner warn";
    banner.textContent = "当前为演示模式（EXECUTOR_MODE=demo）：编排写死，不调用 LLM。企业运行请改为 auto/llm 并配置模型。";
    return;
  }
  if (!runtimeSettings.has_model) {
    banner.hidden = false;
    banner.className = "runtime-banner error";
    banner.textContent = "尚未配置模型：请到「设置」添加 OpenAI 兼容模型后再启动；否则任务会失败。临时演示可设 EXECUTOR_MODE=demo。";
    return;
  }
  banner.hidden = false;
  banner.className = "runtime-banner info";
  banner.textContent = `运行模式 ${mode.toUpperCase()} · 已启用 ${runtimeSettings.model_count} 个模型 · 将真实调用 LLM`;
}

function renderApproval(approvals) {
  const banner = $("approval-banner");
  const pending = (approvals || []).filter((a) => a.status === "pending");
  if (!pending.length) {
    banner.hidden = true;
    banner.innerHTML = "";
    return;
  }
  const item = pending[0];
  banner.hidden = false;
  banner.innerHTML = `
    <div><b>需要审批：${escapeHtml(item.tool_name)}</b><div class="hint">${escapeHtml(item.reason || "")}</div></div>
    <div class="actions">
      <button class="ghost danger" data-decide="0" data-id="${escapeHtml(item.id)}">拒绝</button>
      <button class="primary" data-decide="1" data-id="${escapeHtml(item.id)}">批准</button>
    </div>`;
  banner.querySelectorAll("[data-decide]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/tasks/approvals/${btn.dataset.id}/decide?approve=${btn.dataset.decide === "1"}`, { method: "POST" });
    });
  });
}

function updateActionButtons(status) {
  $("stop-btn").hidden = !["pending", "queued", "running", "waiting_approval"].includes(status);
  $("retry-btn").hidden = !["failed", "timed_out"].includes(status);
}

function closeStream() {
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
}

async function openTask(taskId) {
  activeTaskId = taskId;
  renderedSeq = new Set();
  timelineEvents = [];
  laneColorMap = {};
  selectedSeq = null;
  $("timeline").innerHTML = '<div class="empty">加载时间线…</div>';
  activeArtifactId = null;
  setDeliveryEmpty(true);
  $("preview-download").hidden = true;
  $("preview-open").hidden = true;
  $("hitl-box").hidden = true;
  $("hitl-input").value = "";
  switchDeliveryTab("artifacts");
  renderTaskRail();
  closeStream();

  const detail = await api(`/api/tasks/${encodeURIComponent(taskId)}`);
  $("active-title").textContent = detail.name;
  $("active-meta").textContent = `${detail.agent} · ${statusText[detail.status] || detail.status} · ${shortId(detail.id)}`;
  if (detail.error_message) {
    $("final-result").textContent = detail.error_message;
    switchDeliveryTab("result");
  } else {
    $("final-result").textContent = detail.result || "执行中…";
  }
  appendEvents(detail.events || []);
  renderArtifacts(detail.artifacts || []);
  renderApproval(detail.approvals || []);
  updateActionButtons(detail.status);

  if (["completed", "failed", "cancelled", "timed_out"].includes(detail.status)) return;

  const token = encodeURIComponent(getApiToken());
  eventSource = new EventSource(
    `/api/tasks/${encodeURIComponent(taskId)}/stream?access_token=${token}`
  );
  eventSource.addEventListener("timeline", (msg) => {
    const event = JSON.parse(msg.data);
    if (event.event_type === "thought_delta") {
      const cur = $("final-result").textContent || "";
      if (cur === "执行中…" || cur.startsWith("流式：")) {
        const base = cur.startsWith("流式：") ? cur.slice(3) : "";
        $("final-result").textContent = "流式：" + (base + (event.content || "")).slice(-4000);
      }
      return;
    }
    appendEvents([event]);
    if (event.payload?.hitl && event.event_type === "approval") {
      $("hitl-box").hidden = false;
      $("hitl-question").textContent = event.content || "Agent 需要你的回复";
    }
  });
  eventSource.addEventListener("status", (msg) => {
    const data = JSON.parse(msg.data);
    $("active-meta").textContent = `${detail.agent} · ${statusText[data.status] || data.status}`;
    if (data.error_message && !data.result) {
      $("final-result").textContent = data.error_message;
      if (["failed", "timed_out"].includes(data.status)) switchDeliveryTab("result");
    } else if (data.result) {
      $("final-result").textContent = data.result;
    }
    renderArtifacts(data.artifacts || []);
    renderApproval(data.approvals || []);
    updateActionButtons(data.status);
    const local = tasks.find((t) => t.id === taskId);
    if (local) local.status = data.status;
    renderTaskRail();
  });
  eventSource.addEventListener("done", () => {
    closeStream();
    loadTasks().catch(console.error);
  });
  eventSource.onerror = () => {
    /* browser will retry; ignore transient */
  };
}

async function loadTasks() {
  const data = await api("/api/tasks");
  tasks = data.items;
  renderTaskRail();
  renderStats(data.stats);
  $("connection-state").textContent = "Runtime 在线";
  if (activeTaskId && !eventSource) {
    const current = tasks.find((t) => t.id === activeTaskId);
    if (current && !["completed", "failed", "cancelled", "timed_out"].includes(current.status)) {
      openTask(activeTaskId).catch(console.error);
    }
  }
}

async function loadCatalog() {
  agents = await api("/api/agents");
  models = await api("/api/models");
  tools = await api("/api/tools");
  fillAgentSelect();
  renderAgents();
  renderTools();
  renderModels();
}

function renderAgents() {
  $("agent-manage-list").innerHTML = agents.map((agent) => `
    <div class="manage-item">
      <div>
        <b>${escapeHtml(agent.name)}</b>
        <small>${escapeHtml(agent.description || "")}</small>
        <small>工具：${(agent.tool_allowlist || []).join(", ") || "全部启用工具"}</small>
      </div>
      <div class="manage-actions">
        <button class="ghost" data-edit-agent="${escapeHtml(agent.id)}">编辑</button>
        <button class="ghost danger" data-del-agent="${escapeHtml(agent.id)}">删除</button>
      </div>
    </div>`).join("") || '<div class="empty">暂无 Agent</div>';
  $("agent-manage-list").querySelectorAll("[data-edit-agent]").forEach((btn) => {
    btn.addEventListener("click", () => openAgentDialog(agents.find((a) => a.id === btn.dataset.editAgent)));
  });
  $("agent-manage-list").querySelectorAll("[data-del-agent]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("删除该 Agent？")) return;
      await api(`/api/agents/${btn.dataset.delAgent}`, { method: "DELETE" });
      await loadCatalog();
    });
  });
}

function renderTools() {
  $("tool-manage-list").innerHTML = tools.map((tool) => `
    <div class="manage-item">
      <div>
        <b>${escapeHtml(tool.name)}</b>
        <small>${escapeHtml(tool.description || "")}</small>
        <small>${escapeHtml(tool.kind)} · ${escapeHtml(tool.risk_level)} · ${tool.enabled ? "启用" : "停用"}</small>
      </div>
      <div class="manage-actions">
        <button class="ghost" data-edit-tool="${escapeHtml(tool.id)}">编辑</button>
        <button class="ghost danger" data-del-tool="${escapeHtml(tool.id)}">删除</button>
      </div>
    </div>`).join("") || '<div class="empty">暂无工具</div>';
  $("tool-manage-list").querySelectorAll("[data-edit-tool]").forEach((btn) => {
    btn.addEventListener("click", () => openToolDialog(tools.find((t) => t.id === btn.dataset.editTool)));
  });
  $("tool-manage-list").querySelectorAll("[data-del-tool]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("删除该工具？")) return;
      await api(`/api/tools/${btn.dataset.delTool}`, { method: "DELETE" });
      await loadCatalog();
    });
  });
}

function renderModels() {
  $("model-list").innerHTML = models.map((model) => `
    <div class="manage-item">
      <div>
        <b>${escapeHtml(model.name)} ${model.is_default ? "· 默认" : ""}</b>
        <small>${escapeHtml(model.base_url)} · ${escapeHtml(model.model_name)}</small>
        <small>${model.has_api_key ? escapeHtml(model.api_key_masked) : "未设置 Key"}</small>
      </div>
      <div class="manage-actions">
        <button class="ghost" data-edit-model="${escapeHtml(model.id)}">编辑</button>
        <button class="ghost danger" data-del-model="${escapeHtml(model.id)}">删除</button>
      </div>
    </div>`).join("") || '<div class="empty">添加 OpenAI 兼容模型后即可进入真实 Agent Loop</div>';
  $("model-list").querySelectorAll("[data-edit-model]").forEach((btn) => {
    btn.addEventListener("click", () => openModelDialog(models.find((m) => m.id === btn.dataset.editModel)));
  });
  $("model-list").querySelectorAll("[data-del-model]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("删除该模型？")) return;
      await api(`/api/models/${btn.dataset.delModel}`, { method: "DELETE" });
      await loadCatalog();
    });
  });
}

async function loadSettingsInfo() {
  const settings = await api("/api/settings");
  runtimeSettings = settings;
  renderRuntimeBanner();
  $("settings-info").innerHTML = `
    <div><span>版本</span><b>${escapeHtml(settings.app_version)}</b></div>
    <div><span>环境</span><b>${escapeHtml(settings.app_env)}</b></div>
    <div><span>数据库</span><b>${escapeHtml(settings.db_dialect)}</b></div>
    <div><span>执行模式</span><b>${escapeHtml(settings.executor_mode)}</b></div>
    <div><span>模型</span><b>${settings.has_model ? settings.model_count + " 个已启用" : "未配置"}</b></div>
    <div><span>超时</span><b>${settings.task_timeout_sec}s</b></div>
    <div><span>最大步数</span><b>${settings.agent_max_steps}</b></div>`;
}

function openModelDialog(model) {
  $("model-dialog-title").textContent = model ? "编辑模型" : "添加模型";
  $("model-id").value = model?.id || "";
  $("model-name").value = model?.name || "";
  $("model-base-url").value = model?.base_url || "https://api.openai.com/v1";
  $("model-model-name").value = model?.model_name || "gpt-4o-mini";
  $("model-api-key").value = "";
  $("model-temperature").value = model?.temperature ?? 0.2;
  $("model-max-tokens").value = model?.max_tokens ?? 2048;
  $("model-default").checked = !!model?.is_default;
  $("model-dialog").showModal();
}

function openAgentDialog(agent) {
  $("agent-dialog-title").textContent = agent ? "编辑 Agent" : "新建 Agent";
  $("agent-id").value = agent?.id || "";
  $("agent-name").value = agent?.name || "";
  $("agent-desc").value = agent?.description || "";
  $("agent-prompt").value = agent?.system_prompt || "";
  $("agent-enabled").checked = agent ? !!agent.enabled : true;
  $("agent-tools").value = (agent?.tool_allowlist || []).join(", ");
  fillModelSelect(agent?.model_config_id || "");
  $("agent-dialog").showModal();
}

function openToolDialog(tool) {
  $("tool-dialog-title").textContent = tool ? "编辑工具" : "新建工具";
  $("tool-id").value = tool?.id || "";
  $("tool-name").value = tool?.name || "";
  $("tool-desc").value = tool?.description || "";
  $("tool-kind").value = tool?.kind || "builtin";
  $("tool-risk").value = tool?.risk_level || "read";
  $("tool-config").value = tool?.config_json || "{}";
  $("tool-enabled").checked = tool ? !!tool.enabled : true;
  $("tool-dialog").showModal();
}

document.querySelectorAll(".delivery-tabs .tab").forEach((btn) => {
  btn.addEventListener("click", () => switchDeliveryTab(btn.dataset.tab));
});

$("launch-btn").addEventListener("click", async () => {
  const name = $("goal-name").value.trim();
  if (!name) return alert("请填写目标标题");
  if (runtimeSettings && runtimeSettings.executor_mode !== "demo" && !runtimeSettings.has_model) {
    if (!confirm("尚未配置模型，任务很可能失败。仍要启动？\n可先到「设置」添加模型，或把 EXECUTOR_MODE 设为 demo。")) {
      return;
    }
  }
  try {
    const task = await api("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        name,
        description: $("goal-desc").value.trim(),
        agent: $("goal-agent").value
      })
    });
    $("goal-name").value = "";
    $("goal-desc").value = "";
    await loadTasks();
    await openTask(task.id);
    switchDeliveryTab("artifacts");
  } catch (error) {
    alert(error.message);
  }
});

$("refresh-tasks").addEventListener("click", () => loadTasks().catch(console.error));
$("stop-btn").addEventListener("click", async () => {
  if (!activeTaskId) return;
  await api(`/api/tasks/${activeTaskId}/cancel`, { method: "POST" });
});
$("retry-btn").addEventListener("click", async () => {
  if (!activeTaskId) return;
  await api(`/api/tasks/${activeTaskId}/retry`, { method: "POST" });
  await openTask(activeTaskId);
});

document.querySelectorAll(".rail-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchView(btn.dataset.view));
});

$("new-model-btn").addEventListener("click", () => openModelDialog(null));
$("model-form").addEventListener("submit", async (event) => {
  if (event.submitter?.value === "cancel") return;
  event.preventDefault();
  const id = $("model-id").value;
  const payload = {
    name: $("model-name").value.trim(),
    base_url: $("model-base-url").value.trim(),
    model_name: $("model-model-name").value.trim(),
    temperature: Number($("model-temperature").value || 0.2),
    max_tokens: Number($("model-max-tokens").value || 2048),
    is_default: $("model-default").checked,
    enabled: true
  };
  const key = $("model-api-key").value.trim();
  try {
    if (id) {
      if (key) payload.api_key = key;
      await api(`/api/models/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
    } else {
      payload.api_key = key;
      await api("/api/models", { method: "POST", body: JSON.stringify(payload) });
    }
    $("model-dialog").close();
    await loadCatalog();
  } catch (error) {
    alert(error.message);
  }
});

$("new-agent-btn").addEventListener("click", () => openAgentDialog(null));
$("agent-form").addEventListener("submit", async (event) => {
  if (event.submitter?.value === "cancel") return;
  event.preventDefault();
  const id = $("agent-id").value;
  const allowlist = $("agent-tools").value.split(",").map((x) => x.trim()).filter(Boolean);
  const payload = {
    name: $("agent-name").value.trim(),
    description: $("agent-desc").value.trim(),
    system_prompt: $("agent-prompt").value.trim(),
    model_config_id: $("agent-model").value || null,
    enabled: $("agent-enabled").checked,
    tool_allowlist: allowlist
  };
  try {
    if (id) await api(`/api/agents/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
    else await api("/api/agents", { method: "POST", body: JSON.stringify(payload) });
    $("agent-dialog").close();
    await loadCatalog();
  } catch (error) {
    alert(error.message);
  }
});

$("new-tool-btn").addEventListener("click", () => openToolDialog(null));
$("tool-form").addEventListener("submit", async (event) => {
  if (event.submitter?.value === "cancel") return;
  event.preventDefault();
  const id = $("tool-id").value;
  const payload = {
    name: $("tool-name").value.trim(),
    description: $("tool-desc").value.trim(),
    kind: $("tool-kind").value,
    risk_level: $("tool-risk").value,
    config_json: $("tool-config").value.trim() || "{}",
    enabled: $("tool-enabled").checked
  };
  try {
    if (id) await api(`/api/tools/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
    else await api("/api/tools", { method: "POST", body: JSON.stringify(payload) });
    $("tool-dialog").close();
    await loadCatalog();
  } catch (error) {
    alert(error.message);
  }
});

$("hitl-send").addEventListener("click", async () => {
  if (!activeTaskId) return;
  const content = $("hitl-input").value.trim();
  if (!content) return;
  try {
    await api(`/api/tasks/${activeTaskId}/messages`, {
      method: "POST",
      body: JSON.stringify({ content })
    });
    $("hitl-input").value = "";
    $("hitl-box").hidden = true;
  } catch (err) {
    alert(err.message);
  }
});

$("api-token-input").value = getApiToken();
$("save-api-token").addEventListener("click", async () => {
  setApiToken($("api-token-input").value.trim());
  try {
    await loadSettingsInfo();
    await loadCatalog();
    await loadTasks();
    alert("Token 已保存");
  } catch (error) {
    alert("Token 已保存，但请求失败：" + error.message);
  }
});

(async function boot() {
  try {
    if (!getApiToken()) {
      $("connection-state").textContent = "请先在设置填写 API Token";
      switchView("settings");
      return;
    }
    await loadSettingsInfo();
    await loadCatalog();
    await loadTasks();
    setInterval(() => loadTasks().catch(() => {}), 4000);
  } catch (error) {
    $("connection-state").textContent = "后端离线或未授权";
    console.error(error);
  }
})();
