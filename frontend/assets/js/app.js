const $ = (id) => document.getElementById(id);
const statusText = {
  pending: "等待中", queued: "排队中", running: "运行中", waiting_approval: "待审批",
  cancelling: "取消中", cancelled: "已取消", completed: "已完成", failed: "失败", timed_out: "超时"
};

let tasks = [];
let agents = [];
let models = [];
let tools = [];
let activeTaskId = null;
let eventSource = null;
let renderedSeq = new Set();

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

function formatTime(value) {
  if (!value) return "—";
  return new Date(value).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options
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
  $("goal-agent").innerHTML = enabled.map((a) =>
    `<option value="${escapeHtml(a.name)}">${escapeHtml(a.name)}</option>`
  ).join("");
}

function fillModelSelect(selected) {
  $("agent-model").innerHTML = '<option value="">默认模型</option>' + models.map((m) =>
    `<option value="${escapeHtml(m.id)}" ${selected === m.id ? "selected" : ""}>${escapeHtml(m.name)}</option>`
  ).join("");
}

function renderTaskRail() {
  if (!tasks.length) {
    $("task-rail").innerHTML = '<div class="empty">还没有任务</div>';
    return;
  }
  $("task-rail").innerHTML = tasks.map((task) => `
    <button class="task-chip ${task.id === activeTaskId ? "active" : ""}" data-id="${escapeHtml(task.id)}" type="button">
      <b>${escapeHtml(task.name)}</b>
      <small>${escapeHtml(task.agent)} · ${formatTime(task.updated_at)}</small>
      <span class="pill ${task.status}">${statusText[task.status] || task.status}</span>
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

function eventCard(event) {
  const type = event.event_type || "status";
  return `
    <article class="event-card ${escapeHtml(type)}" data-seq="${event.seq}">
      <div class="meta"><span class="tag">${escapeHtml(type.toUpperCase())}</span><span>${formatTime(event.created_at)}</span></div>
      <b>${escapeHtml(event.title || type)}</b>
      ${event.content ? `<pre>${escapeHtml(event.content)}</pre>` : ""}
    </article>`;
}

function appendEvents(events) {
  const box = $("timeline");
  if (box.querySelector(".empty")) box.innerHTML = "";
  for (const event of events) {
    if (renderedSeq.has(event.seq)) continue;
    renderedSeq.add(event.seq);
    box.insertAdjacentHTML("beforeend", eventCard(event));
  }
  box.scrollTop = box.scrollHeight;
}

function renderArtifacts(artifacts) {
  if (!artifacts?.length) {
    $("artifact-list").innerHTML = '<div class="empty">暂无产物</div>';
    return;
  }
  $("artifact-list").innerHTML = artifacts.map((a) =>
    `<a href="/api/tasks/artifacts/${encodeURIComponent(a.id)}/download" target="_blank">${escapeHtml(a.name)} · ${a.size_bytes}B</a>`
  ).join("");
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
  $("timeline").innerHTML = '<div class="empty">加载时间线…</div>';
  renderTaskRail();
  closeStream();

  const detail = await api(`/api/tasks/${encodeURIComponent(taskId)}`);
  $("active-title").textContent = detail.name;
  $("active-meta").textContent = `${detail.agent} · ${statusText[detail.status] || detail.status}`;
  $("final-result").textContent = detail.result || detail.error_message || "执行中…";
  appendEvents(detail.events || []);
  renderArtifacts(detail.artifacts || []);
  renderApproval(detail.approvals || []);
  updateActionButtons(detail.status);

  if (["completed", "failed", "cancelled", "timed_out"].includes(detail.status)) return;

  eventSource = new EventSource(`/api/tasks/${encodeURIComponent(taskId)}/stream`);
  eventSource.addEventListener("timeline", (msg) => {
    const event = JSON.parse(msg.data);
    appendEvents([event]);
  });
  eventSource.addEventListener("status", (msg) => {
    const data = JSON.parse(msg.data);
    $("active-meta").textContent = `${detail.agent} · ${statusText[data.status] || data.status}`;
    if (data.result) $("final-result").textContent = data.result;
    if (data.error_message && !data.result) $("final-result").textContent = data.error_message;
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
  $("settings-info").innerHTML = `
    <div><span>版本</span><b>${escapeHtml(settings.app_version)}</b></div>
    <div><span>数据库</span><b>${escapeHtml(settings.db_dialect)}</b></div>
    <div><span>执行模式</span><b>${escapeHtml(settings.executor_mode)}</b></div>
    <div><span>超时</span><b>${settings.task_timeout_sec}s</b></div>`;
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

$("launch-btn").addEventListener("click", async () => {
  const name = $("goal-name").value.trim();
  if (!name) return alert("请填写目标标题");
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

(async function boot() {
  try {
    await loadCatalog();
    await loadTasks();
    setInterval(() => loadTasks().catch(() => {}), 4000);
  } catch (error) {
    $("connection-state").textContent = "后端离线";
    console.error(error);
  }
})();
