const $ = (id) => document.getElementById(id);
const statusText = {
  pending: "等待中",
  queued: "排队中",
  running: "运行中",
  cancelling: "取消中",
  cancelled: "已取消",
  completed: "已完成",
  failed: "失败",
  timed_out: "已超时"
};
let tasks = [];
let refreshTimer = null;
let currentDetailId = null;

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

function formatTime(value) {
  if (!value) return "—";
  return new Date(value).toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function renderTasks() {
  const list = $("task-list");
  if (!tasks.length) {
    list.innerHTML = '<div class="empty-state">还没有任务，点击右上角「创建任务」开始。</div>';
  } else {
    list.innerHTML = tasks.map((task) => `
      <button class="task-row task-open" data-task-id="${escapeHtml(task.id)}" type="button">
        <div><span class="task-name">${escapeHtml(task.name)}</span><span class="task-sub">${escapeHtml(task.description || "暂无说明")}</span></div>
        <div>${escapeHtml(task.agent)}</div>
        <div><span class="pill ${task.status}">${statusText[task.status] || task.status}</span></div>
        <div class="updated">${formatTime(task.updated_at)}</div>
      </button>`).join("");
    list.querySelectorAll("[data-task-id]").forEach((button) => {
      button.addEventListener("click", () => showTaskDetail(button.dataset.taskId));
    });
  }
}

function renderStats(stats) {
  $("stat-total").textContent = stats.total;
  $("stat-running").textContent = (stats.running || 0) + (stats.cancelling || 0);
  $("stat-done").textContent = stats.completed;
  $("stat-pending").textContent = (stats.pending || 0) + (stats.queued || 0);
}

async function loadTasks() {
  try {
    const response = await fetch("/api/tasks");
    if (!response.ok) throw new Error("任务列表读取失败");
    const data = await response.json();
    tasks = data.items;
    renderTasks();
    renderStats(data.stats);
    $("connection-state").textContent = "后端已连接";
    $("connection-state").classList.add("connected");
    if (currentDetailId && $("detail-dialog").open) {
      await showTaskDetail(currentDetailId, { silent: true });
    }
  } catch (error) {
    $("connection-state").textContent = "后端连接失败";
    $("connection-state").classList.remove("connected");
    console.error(error);
  }
}

function updateDetailActions(task) {
  const cancelBtn = $("cancel-task-btn");
  const retryBtn = $("retry-task-btn");
  const canCancel = ["pending", "queued", "running", "cancelling"].includes(task.status) && task.status !== "cancelling";
  const canRetry = ["failed", "timed_out"].includes(task.status);
  cancelBtn.hidden = !canCancel;
  retryBtn.hidden = !canRetry;
  cancelBtn.dataset.taskId = task.id;
  retryBtn.dataset.taskId = task.id;
}

async function showTaskDetail(taskId, options = {}) {
  const dialog = $("detail-dialog");
  currentDetailId = taskId;
  if (!options.silent) {
    $("detail-title").textContent = "正在加载…";
    $("detail-meta").textContent = "";
    $("detail-result").textContent = "";
    $("detail-logs").innerHTML = "";
    $("cancel-task-btn").hidden = true;
    $("retry-task-btn").hidden = true;
    dialog.showModal();
  }
  try {
    const response = await fetch(`/api/tasks/${encodeURIComponent(taskId)}`);
    if (!response.ok) throw new Error("任务详情读取失败");
    const task = await response.json();
    $("detail-title").textContent = task.name;
    $("detail-meta").textContent = `${task.agent} · ${statusText[task.status] || task.status} · ${formatTime(task.updated_at)}`;
    $("detail-result").textContent = task.result || task.error_message || "任务正在处理中，执行结果将在这里显示。";
    $("detail-logs").innerHTML = (task.logs || []).map((log) => `
      <div class="log-line"><time>${formatTime(log.created_at)}</time><span class="log-level ${escapeHtml(log.level)}">${escapeHtml(log.level.toUpperCase())}</span><span>${escapeHtml(log.message)}</span></div>`).join("") || '<div class="empty-state">暂无执行日志</div>';
    updateDetailActions(task);
  } catch (error) {
    if (!options.silent) {
      $("detail-title").textContent = "读取失败";
      $("detail-result").textContent = error.message;
    }
  }
}

$("new-task-btn").addEventListener("click", () => $("task-dialog").showModal());
$("task-form").addEventListener("submit", async (event) => {
  if (event.submitter?.value === "cancel") return;
  event.preventDefault();
  const submitButton = $("create-task");
  const name = $("task-name").value.trim();
  if (!name) return;
  submitButton.disabled = true;
  submitButton.textContent = "提交中…";
  try {
    const response = await fetch("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        description: $("task-desc").value.trim(),
        agent: $("task-agent").value
      })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "任务创建失败");
    $("task-dialog").close();
    $("task-form").reset();
    await loadTasks();
    showTaskDetail(data.id);
  } catch (error) {
    alert(error.message);
  } finally {
    submitButton.disabled = false;
    submitButton.textContent = "创建任务";
  }
});

$("cancel-task-btn").addEventListener("click", async () => {
  const taskId = $("cancel-task-btn").dataset.taskId;
  if (!taskId || !confirm("确认取消该任务？")) return;
  const response = await fetch(`/api/tasks/${encodeURIComponent(taskId)}/cancel`, { method: "POST" });
  const data = await response.json();
  if (!response.ok) {
    alert(data.detail || "取消失败");
    return;
  }
  await loadTasks();
  showTaskDetail(taskId, { silent: true });
});

$("retry-task-btn").addEventListener("click", async () => {
  const taskId = $("retry-task-btn").dataset.taskId;
  if (!taskId) return;
  const response = await fetch(`/api/tasks/${encodeURIComponent(taskId)}/retry`, { method: "POST" });
  const data = await response.json();
  if (!response.ok) {
    alert(data.detail || "重试失败");
    return;
  }
  await loadTasks();
  showTaskDetail(taskId, { silent: true });
});

$("view-all").addEventListener("click", () => document.querySelector('[data-view="tasks"]').click());
document.querySelectorAll(".nav-item").forEach((button) => button.addEventListener("click", () => {
  document.querySelectorAll(".nav-item").forEach((item) => item.classList.remove("active"));
  button.classList.add("active");
  const labels = { dashboard: "工作台总览", tasks: "任务中心", agents: "Agent 管理", tools: "工具管理", settings: "系统设置" };
  $("page-title").textContent = labels[button.dataset.view] || "工作台总览";
  if (button.dataset.view !== "dashboard") alert(`${labels[button.dataset.view]} 页面将在后续开发阶段实现。`);
}));

loadTasks();
refreshTimer = window.setInterval(loadTasks, 2500);
window.addEventListener("beforeunload", () => window.clearInterval(refreshTimer));
