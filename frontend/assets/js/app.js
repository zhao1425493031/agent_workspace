const $ = (id) => document.getElementById(id);

const statusText = {
  pending: "等待中",
  queued: "排队中",
  running: "进行中",
  waiting_approval: "待确认",
  cancelling: "取消中",
  cancelled: "已取消",
  completed: "已完成",
  failed: "未成功",
  timed_out: "已超时"
};

const AGENT_LABELS = {
  Orchestrator: "智能编排",
  Researcher: "调研助手",
  Writer: "写作助手",
  Coder: "开发助手"
};

const TEMPLATES = [
  {
    title: "改本地仓库",
    desc: "先选下方「本地仓库」，再描述要改的功能或 bug。",
    name: "在已绑定仓库中修改代码",
    detail: "请先 repo_status 与 list_dir，再小步修改相关文件；改完 repo_diff。不要 push。",
    preferRepo: true,
    mode: "task",
  },
  {
    title: "仓库 Code Review",
    desc: "审阅当前仓库变更或指定模块。",
    name: "对本仓库做一次代码审阅",
    detail: "使用 Code Review Agent：repo_status → 读关键文件 → 按阻断/重要/建议输出；可选给补丁。",
    preferRepo: true,
    mode: "task",
    agentHint: "Code Review Agent",
  },
  {
    title: "行业官网首页",
    desc: "为 IT / 科技公司设计一版主页，含价值主张与 CTA。",
    name: "WEB开发，做一个IT相关行业的主页",
    detail: "请产出可预览的 HTML 首页，风格专业克制，突出产品能力与联系入口。"
  },
  {
    title: "竞品调研报告",
    desc: "收集公开资料，整理结论、证据与来源。",
    name: "竞品调研：整理公开资料与结论",
    detail: "请做调研并写入 reports/final.md，包含结论 / 证据 / 来源三节。"
  },
  {
    title: "写仓库 README",
    desc: "绑定仓库后直接更新 README.md。",
    name: "更新本仓库 README",
    detail: "用 Doc Writer Agent：确认读者后写/改 README.md，保留现有正确信息。",
    preferRepo: true,
    mode: "task",
    agentHint: "Doc Writer Agent",
  },
];

let localRepos = [];

const TOOL_LABELS = {
  web_search: "检索资料",
  fetch_url: "读取网页",
  write_file: "生成文件",
  read_file: "读取文件",
  list_files: "查看文件",
  shell: "执行命令",
  browser_navigate: "浏览页面",
  browser_snapshot: "抓取页面",
  handoff_to_agent: "交接助手",
  spawn_agents: "并行协作",
  memory_search: "检索记忆",
  memory_write: "写入记忆",
  db_schema: "查看数据源结构",
  sql_query: "查询数据源",
  host_status: "主机巡检",
  repo_status: "仓库状态",
  repo_diff: "仓库 Diff",
};

const LANE_COLORS = ["#2f81f7", "#3fb950", "#d29922", "#a371f7", "#f85149", "#79b8ff", "#56d364"];

let tasks = [];
let agents = [];
let models = [];
let tools = [];
let skills = [];
let runtimeSettings = null;
let activeTaskId = null;
let eventSource = null;
let timelineEvents = [];
let renderedSeq = new Set();
let selectedSeq = null;
let laneColorMap = {};
let activeArtifactId = null;
let taskOpenVersion = 0;
let restoredConversation = false;
let currentArtifacts = [];
let artifactRenderKey = "";
let previewVersion = 0;
let taskRailKey = "";
let streamReconnectTimer = null;
let streamOpenVersion = 0;
let repoChangesDebounce = null;
let activeRepoPanelId = null;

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

function parseDate(value) {
  if (!value) return null;
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
  let s = String(value).trim();
  if (!s) return null;
  // Backend stores UTC; SQLite often returns naive ISO without Z/offset.
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(s) && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(s)) {
    s = s.replace(/(\.\d{3})\d+/, "$1") + "Z";
  }
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
}

function formatTime(value) {
  const d = parseDate(value);
  if (!d) return "—";
  return d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}

function formatDateTime(value) {
  const d = parseDate(value);
  if (!d) return "—";
  return d.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false
  });
}

function agentLabel(name) {
  return AGENT_LABELS[name] || name || "助手";
}

function toolLabel(name) {
  return TOOL_LABELS[name] || name || "工具";
}

function getApiToken() {
  return localStorage.getItem("aw_session_token") || localStorage.getItem("aw_api_token") || "";
}

function getSessionToken() {
  return localStorage.getItem("aw_session_token") || "";
}

function setSessionToken(token) {
  localStorage.setItem("aw_session_token", token || "");
}

function setApiToken(token) {
  localStorage.setItem("aw_api_token", token || "");
}

function clearAuth() {
  localStorage.removeItem("aw_session_token");
}

let currentUser = null;

async function api(path, options = {}) {
  const token = getApiToken();
  const headers = {
    "Content-Type": "application/json",
    ...(options.headers || {})
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(path, { ...options, headers });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = data.detail;
    const msg = typeof detail === "string"
      ? detail
      : (detail?.[0]?.msg || data.message || response.statusText || "请求失败");
    throw new Error(msg);
  }
  return data;
}

function getThresholds() {
  try {
    return {
      fail_rate_warn: Number(localStorage.getItem("aw_thresh_fail") || 20),
      pending_queue_warn: Number(localStorage.getItem("aw_thresh_pending") || 10),
      approval_warn: Number(localStorage.getItem("aw_thresh_approval") || 3)
    };
  } catch {
    return { fail_rate_warn: 20, pending_queue_warn: 10, approval_warn: 3 };
  }
}

function setThresholds(t) {
  localStorage.setItem("aw_thresh_fail", String(t.fail_rate_warn));
  localStorage.setItem("aw_thresh_pending", String(t.pending_queue_warn));
  localStorage.setItem("aw_thresh_approval", String(t.approval_warn));
}

function cronLabel(cron) {
  const map = {
    "0 * * * *": "每小时",
    "0 9 * * *": "每天 09:00",
    "0 9 * * 1": "每周一 09:00",
    "0 0 1 * *": "每月 1 日"
  };
  return map[cron] || cron;
}

function closeTopMore() {
  const more = $("top-more");
  if (!more) return;
  more.classList.remove("open");
  $("top-more-toggle")?.setAttribute("aria-expanded", "false");
}

function switchView(view) {
  if (view === "dashboard") view = "ops";
  document.body.dataset.view = view;
  document.body.classList.toggle("chat-mode", view === "run");
  document.body.classList.remove("sidebar-open");
  updateSidebarAccessibility();
  document.querySelectorAll(".top-nav-btn, .rail-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === view);
  });
  closeTopMore();
  ["dashboard", "run", "approvals", "memory", "evals", "ops", "capabilities", "settings"].forEach((name) => {
    const el = $("view-" + name);
    if (el) el.classList.toggle("hidden", name !== view);
  });
  if (view === "settings") {
    loadSettingsInfo().catch(console.error);
    loadUsers().catch(() => {});
  }
  if (view === "ops") loadOps().catch(console.error);
  if (view === "capabilities") {
    loadSkills().catch(console.error);
    loadPacks().catch(console.error);
    loadCatalog().catch(console.error);
  }
  if (view === "approvals") loadApprovals().catch(console.error);
  if (view === "memory") {
    loadMemory().catch(console.error);
    loadDataSources().catch(console.error);
  }
  if (view === "evals") loadEvals().catch(console.error);
  refreshApprovalBadge().catch(() => {});
}

async function refreshApprovalBadge() {
  const badge = $("approval-badge");
  if (!badge) return;
  try {
    const items = await api("/api/tasks/approvals/pending");
    const n = Array.isArray(items) ? items.length : 0;
    badge.hidden = n <= 0;
    badge.textContent = n > 99 ? "99+" : String(n);
  } catch {
    badge.hidden = true;
  }
}

function showLogin(show) {
  const layer = $("login-layer");
  if (!layer) return;
  layer.classList.toggle("hidden", !show);
  // Keep Chrome from treating workspace inputs as login (password save prompt).
  if (show) {
    layer.removeAttribute("inert");
  } else {
    layer.setAttribute("inert", "");
  }
  const user = $("login-username");
  const pass = $("login-password");
  if (!show) {
    if (pass) {
      pass.value = "";
      pass.type = "text";
      pass.disabled = true;
      pass.setAttribute("autocomplete", "off");
      pass.removeAttribute("name");
    }
    if (user) {
      user.disabled = true;
      user.setAttribute("autocomplete", "off");
      user.removeAttribute("name");
    }
  } else {
    if (user) {
      user.disabled = false;
      user.setAttribute("autocomplete", "username");
      user.setAttribute("name", "username");
    }
    if (pass) {
      pass.disabled = false;
      pass.type = "password";
      pass.setAttribute("autocomplete", "current-password");
      pass.setAttribute("name", "password");
    }
  }
}

function renderResources(targetId, resources) {
  const el = $(targetId);
  if (!el) return;
  const r = resources || {};
  if (!r.available) {
    el.innerHTML = '<div class="empty">资源监控不可用（需安装 psutil）</div>';
    return;
  }
  const cards = [
    { label: "进程 CPU", value: r.process_cpu_percent, unit: "%", pct: r.process_cpu_percent },
    { label: "进程内存", value: r.process_rss_mb, unit: " MB", pct: null },
    { label: "系统内存", value: r.system_mem_percent, unit: "%", pct: r.system_mem_percent },
    { label: "磁盘", value: r.disk_percent, unit: "%", pct: r.disk_percent }
  ];
  el.innerHTML = cards.map((c) => `
    <div class="resource-card">
      <span>${c.label}</span>
      <b>${c.value == null ? "—" : c.value}${c.value == null ? "" : c.unit}</b>
      ${c.pct != null ? `<div class="resource-bar"><i style="width:${Math.min(100, Number(c.pct) || 0)}%"></i></div>` : ""}
    </div>`).join("");
}

function showWelcome() {
  saveConversationDraft();
  ++taskOpenVersion;
  activeTaskId = null;
  localStorage.removeItem("aw_active_conversation");
  WorkspaceChat.clear();
  closeStream();
  $("welcome-panel").classList.remove("hidden");
  $("session-panel").classList.add("hidden");
  document.querySelector(".workspace-col")?.classList.add("welcome-mode");
  $("welcome-panel").scrollTop = 0;
  $("active-title").textContent = "新的对话";
  $("active-meta").textContent = "在下方输入框开始，或点一个模板";
  $("view-run").classList.remove("files-open");
  updateActionButtons("idle");
  WorkspaceChat.state("");
  $("chat-input").value = sessionStorage.getItem("aw_draft_new") || "";
  if ($("chat-repo")) {
    $("chat-repo").disabled = false;
    fillRepoSelect();
  }
  const panel = $("repo-changes-panel");
  if (panel) {
    panel.classList.add("hidden");
    panel.innerHTML = "";
  }
  setResultEmpty(true);
  setDeliveryEmpty(true);
  $("final-result").textContent = "";
  renderTaskRail();
}

function showSession() {
  $("welcome-panel").classList.add("hidden");
  $("session-panel").classList.remove("hidden");
  document.querySelector(".workspace-col")?.classList.remove("welcome-mode");
}

function fillAgentSelect() {
  const enabled = agents.filter((a) => a.enabled);
  const preferred = enabled.find((a) => a.name === "Orchestrator") || enabled[0];
  const sel = $("goal-agent");
  if (!sel) return;
  sel.innerHTML = enabled.map((a) =>
    `<option value="${escapeHtml(a.name)}" ${preferred && a.name === preferred.name ? "selected" : ""}>${escapeHtml(agentLabel(a.name))}</option>`
  ).join("");
  if (!sel.dataset.bindHintBound) {
    sel.dataset.bindHintBound = "1";
    sel.addEventListener("change", updateAgentBindingHint);
  }
  updateAgentBindingHint();
}

function formatSkillLine(skillIds) {
  const ids = Array.isArray(skillIds) ? skillIds.filter(Boolean) : [];
  if (!ids.length) return { text: "技能：全部（未收窄）", warn: true };
  return { text: `技能：${ids.join("、")}`, warn: false };
}

function formatToolLine(toolAllowlist) {
  const toolsList = Array.isArray(toolAllowlist) ? toolAllowlist.filter(Boolean) : [];
  if (!toolsList.length) return { text: "工具：全部启用工具", warn: true };
  const shown = toolsList.slice(0, 6).join(", ");
  const more = toolsList.length > 6 ? ` 等 ${toolsList.length} 个` : "";
  return { text: `工具：${shown}${more}`, warn: false };
}

const PACK_VISUALS = {
  "data-query": { mark: "数", tone: "#0f766e", bg: "#e6f4f2" },
  "infra-watch": { mark: "巡", tone: "#1d4ed8", bg: "#e8effc" },
  "video-edit": { mark: "剪", tone: "#9a3412", bg: "#fceee6" },
  "video-gen": { mark: "影", tone: "#7c3aed", bg: "#f3eefc" },
  "web-ship": { mark: "站", tone: "#0369a1", bg: "#e7f3fa" },
};

function packVisual(packId) {
  return PACK_VISUALS[packId] || { mark: "包", tone: "#0f766e", bg: "#e6f4f2" };
}

function statusPill(kind, label) {
  return `<span class="status-pill ${kind}">${escapeHtml(label)}</span>`;
}

function metaChip(label, value) {
  return `<span class="meta-chip">${escapeHtml(label)} <em>${escapeHtml(value)}</em></span>`;
}

function richAvatar(mark, tone, bg) {
  return `<div class="rich-avatar" style="--avatar-fg:${tone};--avatar-bg:${bg}">${escapeHtml(mark)}</div>`;
}

function richDetail(label, value, { mono = false } = {}) {
  const text = value == null || value === "" ? "—" : String(value);
  return `<div class="rich-detail${mono ? " mono" : ""}"><span>${escapeHtml(label)}</span><b title="${escapeHtml(text)}">${escapeHtml(text)}</b></div>`;
}

function richEmpty(title, hint) {
  return `<div class="rich-empty"><b>${escapeHtml(title)}</b><small>${escapeHtml(hint || "")}</small></div>`;
}

function shortText(value, max = 48) {
  const text = String(value || "");
  if (text.length <= max) return text;
  return `${text.slice(0, Math.max(8, max - 1))}…`;
}

function riskTone(level) {
  const v = String(level || "").toLowerCase();
  if (v === "write" || v === "exec" || v === "high") return "warn";
  if (v === "danger" || v === "critical") return "bad";
  return "muted";
}

function auditActionTone(action) {
  const a = String(action || "").toLowerCase();
  if (a.includes("delete") || a.includes("disable") || a.includes("fail")) return "bad";
  if (a.includes("create") || a.includes("install") || a.includes("enable")) return "ok";
  if (a.includes("update") || a.includes("patch") || a.includes("decide")) return "info";
  return "muted";
}

function updateAgentBindingHint() {
  const hint = $("agent-binding-hint");
  const sel = $("goal-agent");
  if (!hint || !sel) return;
  const agent = agents.find((a) => a.name === sel.value);
  if (!agent) {
    hint.hidden = true;
    hint.textContent = "";
    return;
  }
  const skill = formatSkillLine(agent.skill_ids);
  const tool = formatToolLine(agent.tool_allowlist);
  const pack = agent.pack_id ? ` · 来自 ${agent.pack_id}` : "";
  hint.textContent = `${skill.text} · ${tool.text}${pack}`;
  hint.classList.toggle("warn", skill.warn || tool.warn);
  hint.hidden = false;
}

function switchCapabilityTab(name) {
  const tabs = document.querySelectorAll("#capability-tabs .tab");
  if (!tabs.length) return;
  tabs.forEach((t) => t.classList.toggle("active", t.dataset.cap === name));
  ["packs", "agents", "skills", "tools"].forEach((id) => {
    const pane = $("cap-" + id);
    if (pane) pane.classList.toggle("hidden", id !== name);
  });
}

function agentsUsingSkill(skillId) {
  const id = String(skillId || "").toLowerCase();
  const explicit = (agents || []).filter((a) =>
    (a.skill_ids || []).some((s) => String(s).toLowerCase() === id)
  );
  const unbound = (agents || []).filter((a) => !(a.skill_ids || []).length);
  return { explicit, unbound };
}

function fillModelSelect(selected) {
  $("agent-model").innerHTML = '<option value="">默认模型</option>' + models.map((m) =>
    `<option value="${escapeHtml(m.id)}" ${selected === m.id ? "selected" : ""}>${escapeHtml(m.name)}</option>`
  ).join("");
}

function renderTemplates() {
  $("template-grid").innerHTML = TEMPLATES.map((t, i) => `
    <button class="template-card" type="button" data-template="${i}">
      <b>${escapeHtml(t.title)}</b>
      <span>${escapeHtml(t.desc)}</span>
    </button>
  `).join("");
  $("template-grid").querySelectorAll("[data-template]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const t = TEMPLATES[Number(btn.dataset.template)];
      if ($("goal-name")) $("goal-name").value = t.name;
      if ($("goal-desc")) $("goal-desc").value = t.detail;
      if (t.mode && $("chat-mode")) $("chat-mode").value = t.mode;
      if (t.preferRepo && $("chat-repo") && !$("chat-repo").value && localRepos.length) {
        const enabled = localRepos.find((r) => r.enabled);
        if (enabled) $("chat-repo").value = enabled.id;
      }
      if (t.agentHint && $("goal-agent")) {
        const opt = Array.from($("goal-agent").options).find((o) => o.textContent.includes(t.agentHint) || o.value === t.agentHint);
        if (opt) $("goal-agent").value = opt.value;
      }
      if (t.preferRepo && $("goal-repo") && !$("goal-repo").value && localRepos.length) {
        const enabled = localRepos.find((r) => r.enabled);
        if (enabled) $("goal-repo").value = enabled.id;
      }
      const input = $("chat-input");
      if (!input) return;
      input.value = t.name + (t.detail ? "\n" + t.detail : "");
      input.style.height = "auto";
      input.style.height = Math.min(120, input.scrollHeight) + "px";
      saveConversationDraft();
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
      document.querySelector(".composer-zone")?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    });
  });
}

function fillRepoSelect() {
  const opts = '<option value="">沙箱（不改本地仓库）</option>' +
    localRepos.filter((r) => r.enabled).map((r) =>
      `<option value="${escapeHtml(r.id)}">${escapeHtml(r.name)}</option>`
    ).join("");
  for (const id of ["chat-repo", "goal-repo"]) {
    const sel = $(id);
    if (!sel) continue;
    const cur = sel.value;
    sel.innerHTML = opts;
    if (cur && Array.from(sel.options).some((o) => o.value === cur)) sel.value = cur;
  }
}

async function loadLocalRepos() {
  try {
    localRepos = await api("/api/repos");
  } catch {
    localRepos = [];
  }
  fillRepoSelect();
  renderReposList();
}

function renderReposList() {
  const el = $("repos-list");
  if (!el || !window.AWPagedList) return;
  window.AWPagedList.set("repos-list", localRepos, {
    searchable: false,
    empty: "尚未登记本地仓库。添加后，创建任务时可选择并直接改真实代码。",
    renderItems: (rows, box) => {
      box.innerHTML = rows.map((r) => `
        <div class="manage-item">
          <div>
            <b>${escapeHtml(r.name)}</b>
            <small>${escapeHtml(r.root_path)}</small>
            <small>${r.exists ? (r.is_git ? "git 仓库" : "目录") : "路径不存在"}${r.enabled ? "" : " · 已禁用"}</small>
          </div>
          <div class="manage-actions">
            <button class="ghost" data-repo-status="${escapeHtml(r.id)}">状态</button>
            <button class="ghost danger" data-del-repo="${escapeHtml(r.id)}">删除</button>
          </div>
        </div>`).join("");
    },
    bind: (box) => {
      box.querySelectorAll("[data-del-repo]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!(await AWNotify.confirm({ danger: true, message: "删除该仓库登记？（不会删除磁盘文件）" }))) return;
          await api(`/api/repos/${btn.dataset.delRepo}`, { method: "DELETE" });
          await loadLocalRepos();
        });
      });
      box.querySelectorAll("[data-repo-status]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            const st = await api(`/api/repos/${btn.dataset.repoStatus}/status`);
            const files = (st.changed_files || []).slice(0, 20).map((f) => `${f.status} ${f.path}`).join("\n");
            await AWNotify.alert({
              title: "仓库状态",
              message: `${st.status_text || ""}\n${files || "(干净)"}`.slice(0, 1800),
            });
          } catch (e) {
            await AWNotify.alert({ type: "error", message: e.message || String(e) });
          }
        });
      });
    },
  });
}

function scheduleRepoChangesRefresh(taskId) {
  if (!taskId) return;
  clearTimeout(repoChangesDebounce);
  repoChangesDebounce = setTimeout(() => {
    refreshTaskRepoChanges(taskId).catch(() => {});
  }, 500);
}

async function refreshTaskRepoChanges(taskId) {
  const box = $("repo-changes-panel");
  if (!box || !taskId) return;
  try {
    const data = await api(`/api/tasks/${taskId}/repo-changes`);
    if (!data.repo_id) {
      box.classList.add("hidden");
      box.innerHTML = "";
      activeRepoPanelId = null;
      return;
    }
    activeRepoPanelId = data.repo_id;
    box.classList.remove("hidden");
    const files = data.changed_files || [];
    box.innerHTML = `
      <div class="panel-head-row"><h3>仓库变更</h3><small>${escapeHtml(data.repo_name || "")}</small></div>
      <p class="hint">${escapeHtml((data.root_path || "").slice(0, 120))}</p>
      <ul class="repo-change-list" style="margin:8px 0;padding-left:0;list-style:none">
        ${files.length ? files.slice(0, 40).map((f) =>
          `<li class="repo-change-row">
            <button type="button" class="ghost tiny repo-diff-btn" data-repo-path="${escapeHtml(f.path)}" data-repo-id="${escapeHtml(data.repo_id)}">
              <code>${escapeHtml(f.status)}</code> ${escapeHtml(f.path)}
            </button>
            <button type="button" class="ghost tiny danger repo-restore-btn" data-repo-path="${escapeHtml(f.path)}" data-repo-id="${escapeHtml(data.repo_id)}">回退</button>
          </li>`
        ).join("") : "<li class=\"hint\">（工作区干净或非 git）</li>"}
      </ul>
      <pre id="repo-diff-view" class="repo-diff-view hint" hidden></pre>
      <button class="ghost tiny" type="button" id="repo-changes-refresh">刷新</button>`;
    $("repo-changes-refresh")?.addEventListener("click", () => refreshTaskRepoChanges(taskId));
    box.querySelectorAll(".repo-diff-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const view = $("repo-diff-view");
        if (!view) return;
        view.hidden = false;
        view.textContent = "加载 diff…";
        try {
          const q = encodeURIComponent(btn.dataset.repoPath || "");
          const diff = await api(`/api/repos/${btn.dataset.repoId}/diff?path=${q}`);
          view.textContent = diff.diff || diff.text || "(无 diff)";
        } catch (err) {
          view.textContent = err.message || String(err);
        }
      });
    });
    box.querySelectorAll(".repo-restore-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const path = btn.dataset.repoPath || "";
        if (!(await AWNotify.confirm({
          danger: true,
          title: "回退文件",
          message: `将用 HEAD 版本覆盖：\n${path}\n未提交改动会丢失。`,
          confirmLabel: "回退",
        }))) return;
        try {
          await api(`/api/repos/${btn.dataset.repoId}/restore`, {
            method: "POST",
            body: JSON.stringify({ path }),
          });
          await refreshTaskRepoChanges(taskId);
          WorkspaceChat.state(`已回退 ${path}`);
        } catch (err) {
          WorkspaceChat.state(err.message || String(err));
        }
      });
    });
  } catch {
    box.classList.add("hidden");
  }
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
    subtitle = `${agentLabel(payload.from_agent)} → ${agentLabel(payload.to_agent)}`;
  } else if (type === "tool_call") {
    const tool = payload.tool || "tool";
    const argLine = summarizeArgs(payload.arguments);
    summaryHtml = `<div class="tool-summary"><code>${escapeHtml(toolLabel(tool))}</code>${argLine ? " " + escapeHtml(argLine) : ""}</div>`;
  } else if (type === "tool_result") {
    const tool = payload.tool || "tool";
    const ok = payload.ok !== false;
    summaryHtml = `<div class="tool-summary"><code>${escapeHtml(toolLabel(tool))}</code> · ${ok ? "完成" : "未成功"}</div>`;
  } else if (type === "approval") {
    subtitle = toolLabel(payload.tool || payload.tool_name || "");
  }

  if (event.content && type !== "tool_call") body = event.content.slice(0, 800);
  else if (type === "tool_call" && !summaryHtml && event.content) body = event.content.slice(0, 400);

  return { subtitle, summaryHtml, body };
}

function humanProgressItem(event) {
  const type = event.event_type || "status";
  const payload = event.payload || {};
  const time = formatTime(event.created_at);
  if (type === "thought" || type === "status") {
    return {
      tone: "muted",
      title: "正在分析",
      detail: (event.content || event.title || "梳理目标与下一步").slice(0, 180),
      time
    };
  }
  if (type === "tool_call") {
    return {
      tone: "",
      title: toolLabel(payload.tool),
      detail: summarizeArgs(payload.arguments) || (event.title || "执行中"),
      time
    };
  }
  if (type === "tool_result") {
    return {
      tone: payload.ok === false ? "warn" : "ok",
      title: `${toolLabel(payload.tool)} · ${payload.ok === false ? "未成功" : "完成"}`,
      detail: (event.content || "").slice(0, 160),
      time
    };
  }
  if (type === "handoff") {
    return {
      tone: "",
      title: "交接协作",
      detail: `${agentLabel(payload.from_agent)} → ${agentLabel(payload.to_agent)}`,
      time
    };
  }
  if (type === "approval") {
    return {
      tone: "warn",
      title: "等待你的确认",
      detail: event.content || toolLabel(payload.tool || ""),
      time
    };
  }
  if (type === "artifact" || type === "final") {
    return {
      tone: "ok",
      title: type === "artifact" ? "已生成文件" : "已产出结果",
      detail: (event.content || event.title || "").slice(0, 180),
      time
    };
  }
  return {
    tone: "muted",
    title: event.title || type,
    detail: (event.content || "").slice(0, 160),
    time
  };
}

function buildProgressSteps(events) {
  const steps = [
    { key: "plan", label: "理解目标" },
    { key: "act", label: "执行处理" },
    { key: "deliver", label: "交付结果" }
  ];
  const types = new Set(events.map((e) => e.event_type));
  const hasPlan = events.some((e) => ["thought", "status", "tool_call", "handoff"].includes(e.event_type));
  const hasAct = events.some((e) => ["tool_call", "tool_result", "handoff", "approval"].includes(e.event_type));
  const hasDeliver = events.some((e) => ["artifact", "final"].includes(e.event_type)) ||
    (activeTaskId && tasks.find((t) => t.id === activeTaskId)?.status === "completed");

  return steps.map((step) => {
    let state = "";
    if (step.key === "plan") state = hasDeliver || hasAct ? "done" : (hasPlan ? "active" : "");
    if (step.key === "act") state = hasDeliver ? "done" : (hasAct ? "active" : "");
    if (step.key === "deliver") state = hasDeliver ? "done" : (hasAct ? "active" : "");
    return { ...step, state, _types: types };
  });
}

function renderProgress() {
  const strip = $("progress-strip");
  const feed = $("progress-feed");
  const steps = buildProgressSteps(timelineEvents);
  strip.innerHTML = steps.map((s) =>
    `<span class="step-chip ${s.state}"><i></i>${escapeHtml(s.label)}</span>`
  ).join("");

  const items = timelineEvents
    .filter((e) => e.event_type !== "thought_delta")
    .map(humanProgressItem);

  if (!items.length) {
    feed.innerHTML = '<div class="empty">助手开始处理后，这里会显示可读进度。</div>';
    return;
  }

  feed.innerHTML = items.slice(-40).map((item) => `
    <article class="progress-item ${item.tone}">
      <div class="meta"><span>进度</span><span>${escapeHtml(item.time)}</span></div>
      <b>${escapeHtml(item.title)}</b>
      ${item.detail ? `<p>${escapeHtml(item.detail)}</p>` : ""}
    </article>
  `).join("");
  feed.lastElementChild?.scrollIntoView({ behavior: "smooth", block: "end" });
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
    return `<span class="lane-chip"><i style="background:${color}"></i>${escapeHtml(agentLabel(name))}</span>`;
  }).join("");
}

function renderTimeline() {
  const box = $("timeline");
  renderLaneLegend();
  renderProgress();
  if (!timelineEvents.length) {
    box.innerHTML = '<div class="empty">暂无事件</div>';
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
          <span class="agent-tag">${escapeHtml(agentLabel(agent))}</span>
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
        setResultText(ev.content);
        switchDeliveryTab("result");
      }
      renderTimeline();
    });
  });
}

function appendEvents(events) {
  let changed = false;
  for (const event of events) {
    if (renderedSeq.has(event.seq)) continue;
    renderedSeq.add(event.seq);
    if (event.event_type.startsWith("response_")) continue;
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

function setResultEmpty(empty) {
  $("result-empty").classList.toggle("hidden", !empty);
  $("final-result").classList.toggle("hidden", empty);
}

function setResultText(text) {
  const value = (text || "").trim();
  if (!value || value === "执行中…" || value === "等待处理…") {
    if (!activeTaskId) {
      setResultEmpty(true);
      return;
    }
  }
  setResultEmpty(false);
  $("final-result").innerHTML = WorkspaceChat.markdown(text || "处理中…");
}

async function previewArtifact(id, name) {
  if (/\.zip$/i.test(name || "")) return downloadDeliverables(id, name);
  const version = ++previewVersion;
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
    if (!resp.ok) throw new Error("文件读取失败（" + resp.status + "）");
    let text = await resp.text();
    if (version !== previewVersion) return;
    if (isHtmlArtifact(name)) {
      const doc = new DOMParser().parseFromString(text, "text/html");
      for (const link of doc.querySelectorAll('link[rel="stylesheet"][href]')) {
        const href = link.getAttribute("href");
        if (/^(https?:|data:|\/\/)/i.test(href)) continue;
        const resource = new URL(href, "https://workspace.invalid/" + name).pathname.slice(1);
        const asset = currentArtifacts.find(a => a.name === resource || a.name === href.replace(/^\.\//, ""));
        if (!asset) continue;
        const stylesheet = await fetch(`/api/tasks/artifacts/${encodeURIComponent(asset.id)}/download`, {
          headers: token ? {Authorization:`Bearer ${token}`} : {}
        });
        if (!stylesheet.ok) continue;
        const style = doc.createElement("style");
        style.textContent = await stylesheet.text();
        link.replaceWith(style);
      }
      text = "<!doctype html>\n" + doc.documentElement.outerHTML;
      if (version !== previewVersion) return;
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
    if (version !== previewVersion) return;
    frameWrap.classList.add("hidden");
    pre.classList.remove("hidden");
    openBtn.hidden = true;
    pre.textContent = "预览失败：" + err.message;
  }
}

function renderArtifacts(artifacts) {
  const packableCount = (artifacts || []).filter((a) => {
    const n = String(a.name || "").toLowerCase();
    return n && !n.endsWith(".zip");
  }).length;
  // Match timeline: ZIP control only when 2+ downloadable files
  if ($("download-zip")) $("download-zip").hidden = packableCount < 2;
  currentArtifacts = artifacts || [];
  const key = JSON.stringify(currentArtifacts.map(a => [a.id,a.name,a.size_bytes]));
  if (key === artifactRenderKey) return;
  artifactRenderKey = key;
  const list = $("artifact-list");
  if (!artifacts?.length) {
    list.innerHTML = "";
    setDeliveryEmpty(true);
    $("preview-name").textContent = "预览";
    $("preview-download").hidden = true;
    $("preview-open").hidden = true;
    $("preview-frame-wrap").classList.add("hidden");
    $("artifact-preview").classList.add("hidden");
    return;
  }
  setDeliveryEmpty(false);
  const byName = new Map();
  for (const a of artifacts) byName.set(a.name, a);
  const unique = [...byName.values()];
  const tokenQ = encodeURIComponent(getApiToken());
  list.innerHTML = unique.map((a) => `
    <div class="artifact-chip ${a.id === activeArtifactId ? "active" : ""}" data-artifact="${escapeHtml(a.id)}">
      <button class="artifact-open" type="button" data-open-artifact="${escapeHtml(a.id)}" data-name="${escapeHtml(a.name)}"><span>${escapeHtml(a.name)} · ${formatBytes(a.size_bytes)}</span></button>
      <a class="dl" href="/api/tasks/artifacts/${encodeURIComponent(a.id)}/download?access_token=${tokenQ}" target="_blank" rel="noopener">下载</a>
    </div>`).join("");
  list.querySelectorAll("[data-open-artifact]").forEach((btn) => {
    btn.addEventListener("click", () => previewArtifact(btn.dataset.openArtifact, btn.dataset.name));
  });
  const prefer = preferArtifact(unique);
  const selected = unique.find(a => a.id === activeArtifactId);
  if (selected) previewArtifact(selected.id, selected.name);
  else if (prefer) previewArtifact(prefer.id, prefer.name);
}

function switchDeliveryTab(tab) {
  document.querySelectorAll(".delivery-tabs .tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tab);
  });
  $("tab-artifacts").classList.toggle("hidden", tab !== "artifacts");
  $("tab-result").classList.toggle("hidden", tab !== "result");
}

function renderReadyBanner() {
  const banner = $("ready-banner");
  if (!runtimeSettings) {
    banner.hidden = true;
    return;
  }
  if (runtimeSettings.executor_mode === "demo") {
    banner.hidden = false;
    banner.className = "ready-banner warn";
    banner.textContent = "当前为演示编排：流程固定，不会真实调用模型。";
    return;
  }
  if (!runtimeSettings.has_model) {
    banner.hidden = false;
    banner.className = "ready-banner error";
    banner.textContent = "尚未配置模型服务，请到「设置」添加后再开始。";
    return;
  }
  banner.hidden = false;
  banner.className = "ready-banner ok";
  banner.textContent = `已就绪 · ${runtimeSettings.model_count} 个模型可用`;
}

function approvalArgSummary(item) {
  let args = {};
  try {
    args = typeof item.arguments_json === "string"
      ? JSON.parse(item.arguments_json || "{}")
      : (item.arguments || item.arguments_json || {});
  } catch {
    args = {};
  }
  if (!args || typeof args !== "object") return "";
  const tool = item.tool_name || "";
  if (tool === "run_shell" || tool === "shell") {
    const cmd = String(args.command || args.cmd || "").trim();
    return cmd ? `命令：${cmd.slice(0, 160)}` : "";
  }
  if (tool === "write_file") {
    const path = String(args.path || args.name || "").trim();
    const bytes = args.content != null ? String(args.content).length : null;
    return path ? `路径：${path}${bytes != null ? ` · ${bytes} 字符` : ""}` : "";
  }
  const keys = Object.keys(args).slice(0, 3);
  if (!keys.length) return "";
  return keys.map((k) => `${k}=${String(args[k]).slice(0, 40)}`).join(" · ");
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
  const detail = approvalArgSummary(item);
  banner.hidden = false;
  banner.innerHTML = `
    <div><b>需要确认：${escapeHtml(toolLabel(item.tool_name))}</b>
      <div class="hint">${escapeHtml(item.reason || "")}</div>
      ${detail ? `<div class="hint approval-args">${escapeHtml(detail)}</div>` : ""}
    </div>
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
  $("composer-stop").hidden = !["pending", "queued", "running", "waiting_approval"].includes(status);
  $("stop-btn").hidden = !["pending", "queued", "running", "waiting_approval"].includes(status);
  $("retry-btn").hidden = !["failed", "timed_out", "completed", "cancelled"].includes(status);
  $("retry-btn").textContent = ["failed", "timed_out"].includes(status) ? "重试" : "再执行";
}

function closeStream() {
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
}

function renderTaskRail() {
  const query = $("history-search").value.trim().toLowerCase();
  const key = JSON.stringify([activeTaskId,query,tasks.map(t => [t.id,t.name,t.status])]);
  if (taskRailKey === key) return;
  taskRailKey = key;
  if (!tasks.length) {
    $("task-rail").innerHTML = '<div class="empty">还没有对话<br>点上方「新的对话」开始</div>';
    return;
  }
  $("task-rail").innerHTML = tasks.filter(t => !query || t.name.toLowerCase().includes(query)).map((task) => `
    <div class="task-chip ${task.id === activeTaskId ? "active" : ""}" data-open="${escapeHtml(task.id)}" tabindex="0" role="button" aria-label="打开会话：${escapeHtml(task.name)}" ${task.id === activeTaskId ? 'aria-current="true"' : ''}>
      <span class="thread-status-dot ${escapeHtml(task.status)}" title="${escapeHtml(statusText[task.status] || task.status)}"></span>
      <span class="task-title" title="${escapeHtml(task.name)}">${escapeHtml(task.name)}</span>
      <details class="thread-menu"><summary aria-label="会话操作">⋯</summary><div>
        <button type="button" data-rerun="${escapeHtml(task.id)}">↻ 再执行一次</button>
        <button type="button" data-schedule="${escapeHtml(task.id)}">◷ 设为定时</button>
        <button type="button" class="danger" data-delete-task="${escapeHtml(task.id)}">🗑 删除对话</button>
      </div></details>
    </div>
  `).join("") || '<div class="empty">没有匹配的会话</div>';
  $("task-rail").querySelectorAll("[data-open]").forEach((chip) => {
    chip.addEventListener("click", (e) => {
      if (e.target.closest(".thread-menu")) return;
      switchView("run");
      document.body.classList.remove("sidebar-open");
      updateSidebarAccessibility();
      openTask(chip.dataset.open);
    });
    chip.addEventListener("keydown", e => {
      if (e.target === chip && ["Enter", " "].includes(e.key)) { e.preventDefault(); chip.click(); }
    });
  });
  $("task-rail").querySelectorAll("[data-rerun]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      rerunTask(btn.dataset.rerun).catch((err) => alert(err.message));
    });
  });
  $("task-rail").querySelectorAll("[data-schedule]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openScheduleFromTask(btn.dataset.schedule);
    });
  });
  $("task-rail").querySelectorAll("[data-delete-task]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      deleteConversation(btn.dataset.deleteTask).catch((err) => alert(err.message));
    });
  });
}

async function deleteConversation(taskId) {
  const task = tasks.find((t) => t.id === taskId);
  const label = task?.name || taskId;
  if (!(await AWNotify.confirm({
    danger: true,
    title: "删除对话",
    message: `确定删除对话「${label}」？\n相关消息、产物与记录将一并删除，且不可恢复。`,
  }))) return;
  const menu = $("task-rail")?.querySelector(`details.thread-menu[open]`);
  if (menu) menu.removeAttribute("open");
  closeStream();
  await api(`/api/tasks/${encodeURIComponent(taskId)}`, { method: "DELETE" });
  sessionStorage.removeItem("aw_draft_" + taskId);
  tasks = tasks.filter((t) => t.id !== taskId);
  taskRailKey = "";
  if (activeTaskId === taskId) {
    showWelcome();
  } else {
    renderTaskRail();
  }
  await loadTasks();
}

async function clearAllConversations() {
  const count = tasks.length;
  if (!count) {
    alert("当前没有可清除的对话。");
    return;
  }
  if (!(await AWNotify.confirm({
    danger: true,
    title: "清除全部对话",
    message: `确定清除全部 ${count} 条对话？\n相关消息、产物与记录将一并删除，且不可恢复。`,
    confirmLabel: "全部清除",
  }))) return;
  closeStream();
  await api("/api/tasks/all", { method: "DELETE" });
  for (const task of tasks) {
    sessionStorage.removeItem("aw_draft_" + task.id);
  }
  tasks = [];
  taskRailKey = "";
  showWelcome();
  await loadTasks();
}

async function rerunTask(taskId) {
  const task = await api(`/api/tasks/${encodeURIComponent(taskId)}/rerun`, { method: "POST" });
  await loadTasks();
  switchView("run");
  await openTask(task.id);
}

function openScheduleFromTask(taskId) {
  const task = tasks.find((t) => t.id === taskId);
  if (!task) return;
  $("sft-task-id").value = task.id;
  $("sft-name").value = `定时 · ${task.name}`.slice(0, 120);
  $("sft-task-name").value = task.name;
  $("sft-desc").value = task.description || "";
  $("sft-agent").value = task.agent;
  $("sft-cron").value = "0 9 * * *";
  $("schedule-from-task-dialog").showModal();
}

function renderStats(stats) {
  $("run-stats").innerHTML = `
    <div class="stat"><span>进行中</span><b>${(stats.running || 0) + (stats.waiting_approval || 0)}</b></div>
    <div class="stat"><span>已完成</span><b>${stats.completed || 0}</b></div>
    <div class="stat"><span>未成功</span><b>${stats.failed || 0}</b></div>
    <div class="stat"><span>全部</span><b>${stats.total || 0}</b></div>`;
}

function saveScrollPosition(taskId) {
  const box = $("chat-messages");
  if (!box || !taskId) return;
  try { sessionStorage.setItem("aw_scroll_" + taskId, String(box.scrollTop)); } catch { /* ignore */ }
}

function restoreScrollPosition(taskId) {
  const box = $("chat-messages");
  if (!box || !taskId) return;
  try {
    const raw = sessionStorage.getItem("aw_scroll_" + taskId);
    if (raw == null) return;
    const top = Number(raw);
    if (Number.isFinite(top)) box.scrollTop = top;
  } catch { /* ignore */ }
}

function connectTaskStream(taskId, afterSeq, meta) {
  if (["completed", "failed", "cancelled", "timed_out"].includes(meta?.status)) return;
  const openVersion = streamOpenVersion;
  const token = encodeURIComponent(getApiToken());
  const seq = Math.max(0, Number(afterSeq) || 0, ...renderedSeq, WorkspaceChat.lastEventSeq?.() || 0);
  closeStream();
  eventSource = new EventSource(
    `/api/tasks/${encodeURIComponent(taskId)}/stream?access_token=${token}&after_seq=${seq}`
  );
  eventSource.addEventListener("timeline", (msg) => {
    if (activeTaskId !== taskId || openVersion !== streamOpenVersion) return;
    const event = JSON.parse(msg.data);
    if (renderedSeq.has(event.seq)) return;
    WorkspaceChat.event(event);
    if (event.event_type === "artifact" && event.payload?.updated) artifactRenderKey = "";
    if (event.event_type === "repo_write") {
      scheduleRepoChangesRefresh(taskId);
    }
    if (event.event_type.startsWith("response_")) {
      renderedSeq.add(event.seq);
      return;
    }
    if (event.event_type === "thought_delta") {
      // Timeline-only; do not dual-write the result pane.
      return;
    }
    appendEvents([event]);
  });
  eventSource.addEventListener("status", (msg) => {
    if (activeTaskId !== taskId || openVersion !== streamOpenVersion) return;
    const data = JSON.parse(msg.data);
    WorkspaceChat.update(data);
    WorkspaceChat.state(data.status === "waiting_approval" ? "等待你的回复或批准，请在下方输入框操作" : (statusText[data.status] || data.status));
    $("active-meta").textContent = `${agentLabel(meta?.agent || data.agent)} · ${statusText[data.status] || data.status}`;
    if (data.error_message && !data.result) {
      setResultText(data.error_message);
      if (["failed", "timed_out"].includes(data.status)) switchDeliveryTab("result");
    } else if (data.result) {
      setResultText(data.result);
    }
    renderArtifacts(data.artifacts || []);
    renderApproval(data.approvals || []);
    updateActionButtons(data.status);
    const local = tasks.find((t) => t.id === taskId);
    if (local) local.status = data.status;
    renderTaskRail();
    renderProgress();
  });
  eventSource.addEventListener("done", () => {
    if (activeTaskId !== taskId || openVersion !== streamOpenVersion) return;
    closeStream();
    loadTasks().catch(console.error);
    refreshTaskRepoChanges(taskId).catch(() => {});
    api(`/api/tasks/${encodeURIComponent(taskId)}`).then((data) => {
      if (activeTaskId === taskId) WorkspaceChat.update(data);
    }).catch(console.error);
  });
  eventSource.onopen = () => { $("connection-state").textContent = "服务在线"; };
  eventSource.onerror = () => {
    $("connection-state").textContent = "连接中断，正在重连";
    WorkspaceChat.state("连接中断，正在恢复。已发送的消息会保留，请勿重复发送。");
    clearTimeout(streamReconnectTimer);
    streamReconnectTimer = setTimeout(() => {
      if (activeTaskId !== taskId || openVersion !== streamOpenVersion) return;
      if (eventSource && eventSource.readyState !== EventSource.CLOSED) return;
      connectTaskStream(taskId, Math.max(0, ...renderedSeq, WorkspaceChat.lastEventSeq?.() || 0), meta);
    }, 1500);
  };
  eventSource.addEventListener("stalled", () => {
    if (activeTaskId !== taskId || openVersion !== streamOpenVersion) return;
    closeStream();
    WorkspaceChat.state("长时间未收到进展，正在尝试续流…");
    clearTimeout(streamReconnectTimer);
    streamReconnectTimer = setTimeout(() => {
      if (activeTaskId !== taskId) return;
      connectTaskStream(taskId, Math.max(0, ...renderedSeq, WorkspaceChat.lastEventSeq?.() || 0), meta);
    }, 800);
  });
}

async function openTask(taskId) {
  if (activeTaskId && activeTaskId !== taskId) {
    saveScrollPosition(activeTaskId);
    saveConversationDraft();
  }
  if (activeTaskId !== taskId) {
    $("chat-input").value = sessionStorage.getItem("aw_draft_" + taskId) || "";
  }
  const openVersion = ++taskOpenVersion;
  streamOpenVersion = openVersion;
  activeTaskId = taskId;
  localStorage.setItem("aw_active_conversation", taskId);
  renderedSeq = new Set();
  timelineEvents = [];
  laneColorMap = {};
  selectedSeq = null;
  showSession();
  $("progress-feed").innerHTML = '<div class="empty">加载进度…</div>';
  $("timeline").innerHTML = "";
  activeArtifactId = null;
  artifactRenderKey = "";
  currentArtifacts = [];
  ++previewVersion;
  setDeliveryEmpty(true);
  $("preview-download").hidden = true;
  $("preview-open").hidden = true;
  if ($("hitl-box")) $("hitl-box").hidden = true;
  switchDeliveryTab("result");
  renderTaskRail();
  closeStream();

  const detail = await api(`/api/tasks/${encodeURIComponent(taskId)}`);
  if (activeTaskId !== taskId || openVersion !== taskOpenVersion) return;
  WorkspaceChat.reset(detail);
  restoreScrollPosition(taskId);
  $("chat-mode").value = detail.execution_mode || "auto";
  if ($("chat-repo")) {
    fillRepoSelect();
    $("chat-repo").value = detail.repo_id || "";
    $("chat-repo").disabled = true;
  }
  refreshTaskRepoChanges(taskId).catch(() => {});
  WorkspaceChat.state(statusText[detail.status] || detail.status);
  $("active-title").textContent = detail.name;
  $("active-meta").textContent = `${agentLabel(detail.agent)} · ${statusText[detail.status] || detail.status}`;
  if (detail.error_message) {
    setResultText(detail.error_message);
    switchDeliveryTab("result");
  } else {
    setResultText(detail.result || (["completed"].includes(detail.status) ? "已完成" : "处理中…"));
  }
  appendEvents(detail.events || []);
  (detail.events || []).forEach((e) => { if (typeof e.seq === "number") renderedSeq.add(e.seq); });
  renderArtifacts(detail.artifacts || []);
  renderApproval(detail.approvals || []);
  updateActionButtons(detail.status);
  loadComments(taskId).catch(console.error);
  if ($("share-link-box")) {
    $("share-link-box").hidden = true;
    $("share-link-box").textContent = "";
  }

  if (["completed", "failed", "cancelled", "timed_out"].includes(detail.status)) return;
  connectTaskStream(taskId, Math.max(0, ...renderedSeq), detail);
}

async function loadTasks() {
  const data = await api("/api/tasks");
  tasks = data.items;
  if (!restoredConversation) {
    restoredConversation = true;
    const saved = localStorage.getItem("aw_active_conversation");
    if (saved && tasks.some(t => t.id === saved)) await openTask(saved);
  }
  renderTaskRail();
  renderStats(data.stats);
  $("connection-state").textContent = "服务在线";
  if (activeTaskId && eventSource) {
    const current = tasks.find(t => t.id === activeTaskId);
    if (current && ["completed", "failed", "cancelled", "timed_out"].includes(current.status)) {
      const taskId = activeTaskId;
      closeStream();
      const detail = await api(`/api/tasks/${encodeURIComponent(taskId)}`);
      if (activeTaskId === taskId) {
        WorkspaceChat.update(detail);
        WorkspaceChat.state(statusText[detail.status] || detail.status);
        $("active-meta").textContent = `${agentLabel(detail.agent)} · ${statusText[detail.status] || detail.status}`;
        updateActionButtons(detail.status);
      }
    }
  }
  if (activeTaskId && !eventSource) {
    const current = tasks.find((t) => t.id === activeTaskId);
    if (current && !["completed", "failed", "cancelled", "timed_out"].includes(current.status)) {
      connectTaskStream(
        activeTaskId,
        Math.max(0, ...renderedSeq, WorkspaceChat.lastEventSeq?.() || 0),
        current
      );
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
  // Skill「被谁使用」依赖 agents，目录刷新后同步重绘
  if (skills?.length && $("skills-list")) {
    loadSkills().catch(console.error);
  }
}

function renderSkillUsageLine(skillId) {
  const { explicit, unbound } = agentsUsingSkill(skillId);
  if (explicit.length) {
    const links = explicit.map((a) =>
      `<span class="bind-tag"><button type="button" data-goto-agent="${escapeHtml(a.id)}">${escapeHtml(agentLabel(a.name))}</button></span>`
    ).join("");
    return `<div class="bind-tags"><span class="bind-line">被助手使用：</span>${links}</div>`;
  }
  if (unbound.length) {
    return `<small class="bind-line warn">暂无显式绑定 · ${unbound.length} 个未收窄助手会注入全部技能</small>`;
  }
  return `<small class="bind-line">暂无助手绑定</small>`;
}

async function loadSkills() {
  try {
    skills = await api("/api/skills");
  } catch {
    skills = [];
  }
  const emptyMsg = "暂无技能。先安装能力包，或在 skills/ 目录添加 SKILL.md。";
  const renderSkillCard = (s) => {
    const { explicit } = agentsUsingSkill(s.id);
    const mark = (s.name || s.id || "技").slice(0, 1).toUpperCase();
    return `
      <div class="rich-item" style="--item-accent:#b45309">
        <div class="rich-item-top">
          <div class="rich-item-main">
            ${richAvatar(mark, "#b45309", "#f8efe3")}
            <div class="rich-body">
              <div class="rich-title-row">
                <b>${escapeHtml(s.name)}</b>
                ${statusPill(explicit.length ? "ok" : "warn", explicit.length ? `${explicit.length} 助手绑定` : "未显式绑定")}
              </div>
              <span class="rich-desc">${escapeHtml(s.summary || "流程说明（SKILL.md）")}</span>
              ${renderSkillUsageLine(s.id)}
            </div>
          </div>
        </div>
        <div class="rich-details">
          ${richDetail("目录 ID", s.id || "—", { mono: true })}
          ${richDetail("显式绑定", explicit.length ? explicit.map((a) => agentLabel(a.name)).join("、") : "无")}
        </div>
      </div>`;
  };
  if (!window.AWPagedList) {
    $("skills-list").innerHTML = skills.map(renderSkillCard).join("") || `<div class="empty">${emptyMsg}</div>`;
    bindSkillUsageActions($("skills-list"));
    return;
  }
  window.AWPagedList.set("skills-list", skills, {
    placeholder: "检索技能…",
    empty: emptyMsg,
    filter: (s, q) => `${s.name} ${s.summary || ""} ${s.id || ""}`.toLowerCase().includes(q),
    renderItems: (rows, el) => {
      el.innerHTML = rows.map(renderSkillCard).join("");
    },
    bind: (el) => bindSkillUsageActions(el),
  });
}

function bindSkillUsageActions(root) {
  if (!root) return;
  root.querySelectorAll("[data-goto-agent]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const agent = agents.find((a) => a.id === btn.dataset.gotoAgent);
      if (!agent) return;
      switchCapabilityTab("agents");
      openAgentDialog(agent);
    });
  });
}

async function loadPacks() {
  const el = $("packs-list");
  if (!el) return;
  let data = { installed: [], available: [] };
  try {
    data = await api("/api/packs");
  } catch (err) {
    el.innerHTML = `<div class="empty">无法加载能力包：${escapeHtml(err.message || err)}</div>`;
    return;
  }
  const installedMap = Object.fromEntries((data.installed || []).map((p) => [p.pack_id, p]));
  const rows = [];
  for (const p of data.available || []) {
    rows.push({ ...p, ...(installedMap[p.pack_id] || {}), available: true });
  }
  for (const p of data.installed || []) {
    if (!(data.available || []).some((a) => a.pack_id === p.pack_id)) {
      rows.push({ ...p, available: false });
    }
  }
  const summary = $("packs-summary");
  if (summary) {
    const installedCount = rows.filter((p) => installedMap[p.pack_id]).length;
    const enabledCount = rows.filter((p) => installedMap[p.pack_id]?.enabled !== false && installedMap[p.pack_id]).length;
    summary.hidden = !rows.length;
    summary.innerHTML = `
      <span class="summary-chip">全部 <strong>${rows.length}</strong></span>
      <span class="summary-chip">已安装 <strong>${installedCount}</strong></span>
      <span class="summary-chip">已启用 <strong>${enabledCount}</strong></span>`;
  }
  if (!rows.length) {
    el.innerHTML = `
      <div class="empty">
        暂无能力包。把内置包放到 packs/ 后刷新，或点击右上角「安装全部内置包」。
      </div>`;
    return;
  }
  el.innerHTML = rows.map((p) => {
    const installed = !!installedMap[p.pack_id];
    const enabled = installed ? installedMap[p.pack_id].enabled !== false : false;
    const agentNames = (p.agents || []).map((n) => agentLabel(n));
    const skillNames = p.skills || [];
    const toolNames = p.tools || [];
    const visual = packVisual(p.pack_id);
    const pill = !installed
      ? statusPill("muted", "未安装")
      : enabled
        ? statusPill("ok", "已启用")
        : statusPill("warn", "已禁用");
    return `
      <div class="rich-item" style="--item-accent:${visual.tone}">
        <div class="rich-item-top">
          <div class="rich-item-main">
            ${richAvatar(visual.mark, visual.tone, visual.bg)}
            <div class="rich-body">
              <div class="rich-title-row">
                <b>${escapeHtml(p.name || p.pack_id)}</b>
                ${pill}
                <span class="status-pill muted">v${escapeHtml(p.version || "?")}</span>
              </div>
              <span class="rich-desc">${escapeHtml(p.description || "")}</span>
            </div>
          </div>
          <div class="rich-actions">
            ${installed
              ? `<button class="ghost tiny" data-pack-toggle="${escapeHtml(p.pack_id)}" data-enabled="${enabled ? "0" : "1"}" type="button">${enabled ? "禁用" : "启用"}</button>
                 <button class="ghost tiny" data-pack-goto-agents="${escapeHtml(p.pack_id)}" type="button">查看助手</button>
                 <button class="ghost tiny" data-pack-install="${escapeHtml(p.pack_id)}" type="button">重装</button>`
              : `<button class="primary tiny" data-pack-install="${escapeHtml(p.pack_id)}" type="button">安装</button>`}
          </div>
        </div>
        <div class="rich-details">
          ${richDetail("包 ID", p.pack_id, { mono: true })}
          ${richDetail("助手", agentNames.length ? agentNames.join("、") : "—")}
          ${richDetail("技能", skillNames.length ? skillNames.join("、") : "—")}
          ${richDetail("工具", toolNames.length ? `${toolNames.length} 个` : "—")}
        </div>
      </div>`;
  }).join("");
  el.querySelectorAll("[data-pack-install]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const result = await api("/api/packs/install", {
        method: "POST",
        body: JSON.stringify({ pack_id: btn.dataset.packInstall, force: true }),
      });
      await loadPacks();
      await loadCatalog();
      await loadSkills();
      const names = (result?.agents || []).map((n) => agentLabel(n)).filter(Boolean);
      const msg = names.length
        ? `已安装 ${result.pack_id || ""}，可用助手：${names.join("、")}`
        : `已安装 ${result?.pack_id || btn.dataset.packInstall}`;
      if (window.AWNotify?.toast) AWNotify.toast({ message: msg, type: "success" });
    });
  });
  el.querySelectorAll("[data-pack-toggle]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/packs/${encodeURIComponent(btn.dataset.packToggle)}/enable`, {
        method: "POST",
        body: JSON.stringify({ enabled: btn.dataset.enabled === "1" }),
      });
      await loadPacks();
      await loadCatalog();
    });
  });
  el.querySelectorAll("[data-pack-goto-agents]").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchCapabilityTab("agents");
      const packId = btn.dataset.packGotoAgents;
      const first = agents.find((a) => a.pack_id === packId);
      if (first) openAgentDialog(first);
    });
  });
}

function renderAgents() {
  if (!window.AWPagedList) return;
  window.AWPagedList.set("agent-manage-list", agents, {
    placeholder: "检索助手…",
    empty: "暂无助手。先到「能力包」安装内置包，或点右上角新建。",
    filter: (agent, q) => {
      const hay = [
        agentLabel(agent.name),
        agent.description || "",
        agent.pack_id || "",
        ...(agent.tool_allowlist || []),
        ...(agent.skill_ids || []),
      ].join(" ").toLowerCase();
      return hay.includes(q);
    },
    renderItems: (rows, el) => {
      el.innerHTML = rows.map((agent) => {
        const skill = formatSkillLine(agent.skill_ids);
        const tool = formatToolLine(agent.tool_allowlist);
        const label = agentLabel(agent.name);
        const mark = String(label || "助").slice(0, 1);
        const visual = agent.pack_id ? packVisual(agent.pack_id) : { mark, tone: "#2563eb", bg: "#e8effc" };
        const skills = Array.isArray(agent.skill_ids) ? agent.skill_ids.filter(Boolean) : [];
        const toolsList = Array.isArray(agent.tool_allowlist) ? agent.tool_allowlist.filter(Boolean) : [];
        return `
        <div class="rich-item" style="--item-accent:${visual.tone}">
          <div class="rich-item-top">
            <div class="rich-item-main">
              ${richAvatar(visual.mark || mark, visual.tone, visual.bg)}
              <div class="rich-body">
                <div class="rich-title-row">
                  <b>${escapeHtml(label)}</b>
                  ${agent.enabled ? statusPill("ok", "启用") : statusPill("muted", "停用")}
                  ${agent.pack_id ? statusPill("info", agent.pack_id) : statusPill("muted", "自定义")}
                </div>
                <span class="rich-desc">${escapeHtml(agent.description || "无简介")}</span>
                ${skill.warn || tool.warn ? `<small class="bind-line warn">建议收窄技能/工具白名单，避免权限过大</small>` : ""}
              </div>
            </div>
            <div class="rich-actions manage-actions">
              <button class="ghost tiny" data-edit-agent="${escapeHtml(agent.id)}">编辑</button>
              <button class="ghost tiny danger" data-del-agent="${escapeHtml(agent.id)}">删除</button>
            </div>
          </div>
          <div class="rich-details">
            ${richDetail("技能", skills.length ? skills.join("、") : "全部（未收窄）")}
            ${richDetail("工具", toolsList.length ? `${toolsList.slice(0, 4).join(", ")}${toolsList.length > 4 ? ` 等${toolsList.length}个` : ""}` : "全部启用工具")}
            ${richDetail("来源", agent.pack_id ? `${agent.pack_id} 能力包` : "自定义")}
          </div>
        </div>`;
      }).join("");
    },
    bind: (el) => {
      el.querySelectorAll("[data-edit-agent]").forEach((btn) => {
        btn.addEventListener("click", () => openAgentDialog(agents.find((a) => a.id === btn.dataset.editAgent)));
      });
      el.querySelectorAll("[data-del-agent]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!(await AWNotify.confirm({ danger: true, message: "删除该助手？" }))) return;
          await api(`/api/agents/${btn.dataset.delAgent}`, { method: "DELETE" });
          await loadCatalog();
        });
      });
    },
  });
}

function renderTools() {
  if (!window.AWPagedList) return;
  window.AWPagedList.set("tool-manage-list", tools, {
    placeholder: "检索工具…",
    empty: "暂无工具",
    filter: (tool, q) => `${toolLabel(tool.name)} ${tool.description || ""} ${tool.kind || ""} ${tool.risk_level || ""}`.toLowerCase().includes(q),
    renderItems: (rows, el) => {
      el.innerHTML = rows.map((tool) => {
        const label = toolLabel(tool.name);
        const mark = String(label || "工").slice(0, 1);
        const risk = riskTone(tool.risk_level);
        return `
        <div class="rich-item" style="--item-accent:${risk === "warn" ? "#b45309" : risk === "bad" ? "#b91c1c" : "#64748b"}">
          <div class="rich-item-top">
            <div class="rich-item-main">
              ${richAvatar(mark, risk === "warn" ? "#b45309" : "#475569", risk === "warn" ? "#f8efe3" : "#eef1f4")}
              <div class="rich-body">
                <div class="rich-title-row">
                  <b>${escapeHtml(label)}</b>
                  ${tool.enabled ? statusPill("ok", "启用") : statusPill("muted", "停用")}
                  ${statusPill(risk, tool.risk_level || "read")}
                </div>
                <span class="rich-desc">${escapeHtml(tool.description || "")}</span>
              </div>
            </div>
            <div class="rich-actions manage-actions">
              <button class="ghost tiny" data-edit-tool="${escapeHtml(tool.id)}">编辑</button>
              <button class="ghost tiny danger" data-del-tool="${escapeHtml(tool.id)}">删除</button>
            </div>
          </div>
          <div class="rich-details">
            ${richDetail("工具名", tool.name, { mono: true })}
            ${richDetail("类型", tool.kind || "builtin")}
            ${richDetail("风险", tool.risk_level || "read")}
          </div>
        </div>`;
      }).join("");
    },
    bind: (el) => {
      el.querySelectorAll("[data-edit-tool]").forEach((btn) => {
        btn.addEventListener("click", () => openToolDialog(tools.find((t) => t.id === btn.dataset.editTool)));
      });
      el.querySelectorAll("[data-del-tool]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!(await AWNotify.confirm({ danger: true, message: "删除该工具？" }))) return;
          await api(`/api/tools/${btn.dataset.delTool}`, { method: "DELETE" });
          await loadCatalog();
        });
      });
    },
  });
}

function renderModels() {
  if (!window.AWPagedList) return;
  window.AWPagedList.set("model-list", models, {
    placeholder: "检索模型…",
    empty: "添加模型服务后即可开始真实处理",
    filter: (model, q) => `${model.name} ${model.base_url || ""} ${model.model_name || ""}`.toLowerCase().includes(q),
    renderItems: (rows, el) => {
      el.innerHTML = rows.map((model) => {
        const mark = String(model.name || "M").slice(0, 1).toUpperCase();
        return `
        <div class="rich-item" style="--item-accent:#0f766e">
          <div class="rich-item-top">
            <div class="rich-item-main">
              ${richAvatar(mark, "#0f766e", "#e6f4f2")}
              <div class="rich-body">
                <div class="rich-title-row">
                  <b>${escapeHtml(model.name)}</b>
                  ${model.is_default ? statusPill("ok", "默认") : ""}
                  ${model.enabled === false ? statusPill("muted", "停用") : statusPill("info", "可用")}
                  ${model.has_api_key ? statusPill("ok", "已配置 Key") : statusPill("warn", "未设置 Key")}
                </div>
                <span class="rich-desc">OpenAI 兼容端点</span>
              </div>
            </div>
            <div class="rich-actions manage-actions">
              <button class="ghost tiny" data-edit-model="${escapeHtml(model.id)}">编辑</button>
              <button class="ghost tiny danger" data-del-model="${escapeHtml(model.id)}">删除</button>
            </div>
          </div>
          <div class="rich-details">
            ${richDetail("模型名", model.model_name || "—", { mono: true })}
            ${richDetail("接口地址", model.base_url || "—", { mono: true })}
            ${richDetail("API Key", model.has_api_key ? (model.api_key_masked || "****") : "未设置", { mono: true })}
            ${richDetail("温度 / Tokens", `${model.temperature ?? "—"} / ${model.max_tokens ?? "—"}`)}
          </div>
        </div>`;
      }).join("");
    },
    bind: (el) => {
      el.querySelectorAll("[data-edit-model]").forEach((btn) => {
        btn.addEventListener("click", () => openModelDialog(models.find((m) => m.id === btn.dataset.editModel)));
      });
      el.querySelectorAll("[data-del-model]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!(await AWNotify.confirm({ danger: true, message: "删除该模型？" }))) return;
          await api(`/api/models/${btn.dataset.delModel}`, { method: "DELETE" });
          await loadCatalog();
        });
      });
    },
  });
}

async function loadSettingsInfo() {
  const settings = await api("/api/settings");
  runtimeSettings = settings;
  renderReadyBanner();
  const demo = settings.executor_mode === "demo";
  const health = $("settings-health-pill");
  if (health) {
    if (!settings.has_model || demo) {
      health.className = "status-pill warn";
      health.textContent = demo ? "演示模式" : "待配置模型";
    } else {
      health.className = "status-pill ok";
      health.textContent = "运行就绪";
    }
  }
  const tokenPill = $("token-presence-pill");
  if (tokenPill) {
    const hasToken = !!(localStorage.getItem("aw_api_token") || "").trim();
    tokenPill.className = `status-pill ${hasToken ? "ok" : "muted"}`;
    tokenPill.textContent = hasToken ? "本机已保存" : "未保存";
  }
  const summary = $("settings-status-summary");
  if (summary) {
    const modelText = settings.has_model
      ? `${settings.model_count} 个模型可用`
      : "尚未配置模型";
    summary.textContent = `${settings.app_version} · ${settings.app_env} · ${settings.db_dialect} · ${modelText}`;
  }
  // Keep only decision-critical tiles; memory/embedding live on 知识与记忆.
  if ($("settings-info")) {
    $("settings-info").innerHTML = `
      <div class="stat-tile accent"><span>模型服务</span><b>${settings.has_model ? settings.model_count + " 个可用" : "未配置"}</b></div>
      <div class="stat-tile"><span>处理模式</span><b>${escapeHtml(demo ? "演示" : "自动")}</b></div>
      <div class="stat-tile"><span>任务超时</span><b>${settings.task_timeout_sec}s</b></div>
      <div class="stat-tile"><span>数据存储</span><b>${escapeHtml(settings.db_dialect)}</b></div>`;
  }
}

async function loadDashboard() {
  const [data, hostsData] = await Promise.all([
    api("/api/dashboard"),
    api("/api/hosts").catch(() => ({ stats: null })),
  ]);
  const thr = getThresholds();
  const q = data.queue || {};
  const h = data.health || {};
  const u = data.usage || {};
  const hs = hostsData.stats || {};

  const alerts = [];
  if (!h.db_ok) alerts.push({ tone: "error", text: "数据库异常，服务处于降级状态。" });
  if (!h.has_model) alerts.push({ tone: "warn", text: "尚未配置模型，真实任务可能失败。" });
  if (h.executor_mode === "demo") alerts.push({ tone: "warn", text: "当前为演示模式，不会真实调用模型。" });
  if (!h.scheduler_enabled) alerts.push({ tone: "warn", text: "定时调度已关闭。" });
  if ((hs.error || 0) > 0) {
    alerts.push({ tone: "error", text: `有 ${hs.error} 台主机巡检异常。`, action: "hosts" });
  } else if ((hs.warn || 0) > 0) {
    alerts.push({ tone: "warn", text: `有 ${hs.warn} 台主机处于告警。`, action: "hosts" });
  }
  if (q.success_rate != null && q.success_rate < (100 - thr.fail_rate_warn) && q.total >= 5) {
    alerts.push({ tone: "warn", text: `成功率偏低（${q.success_rate}%），请检查失败任务。` });
  }
  if ((q.pending || 0) >= thr.pending_queue_warn) {
    alerts.push({ tone: "warn", text: `排队积压 ${q.pending}，超过阈值 ${thr.pending_queue_warn}。` });
  }
  if ((q.pending_approvals || 0) >= thr.approval_warn) {
    alerts.push({
      tone: "warn",
      text: `有 ${q.pending_approvals} 项待确认审批。`,
      action: "approvals"
    });
  }
  if (!alerts.length) alerts.push({ tone: "ok", text: "系统运行正常。" });

  $("dash-alerts").innerHTML = alerts.map((a) =>
    `<div class="dash-alert ${a.tone}" ${(a.action === "approvals" || a.action === "hosts") ? `data-goto-${a.action} style="cursor:pointer"` : ""}>${escapeHtml(a.text)}${a.action === "approvals" ? " → 去处理" : (a.action === "hosts" ? " → 看主机" : "")}</div>`
  ).join("");

  $("dash-kpis").innerHTML = `
    <div class="kpi-card"><span>进行中</span><b>${q.running || 0}</b><small>排队 ${q.pending || 0}</small></div>
    <div class="kpi-card"><span>成功率</span><b>${q.success_rate == null ? "—" : q.success_rate + "%"}</b><small>完成 ${q.completed || 0} / 失败 ${q.failed || 0}</small></div>
    <div class="kpi-card"><span>主机健康</span><b>${hs.ok || 0}</b><small>告警 ${hs.warn || 0} · 异常 ${hs.error || 0}</small></div>
    <div class="kpi-card"><span>定时启用</span><b>${(data.schedules || {}).enabled || 0}</b><small>共 ${(data.schedules || {}).total || 0} 条 · 待审批 ${q.pending_approvals || 0}</small></div>`;
  renderResources("dash-resources", data.resources);

  $("dash-alerts").querySelectorAll("[data-goto-approvals]").forEach((el) => {
    el.addEventListener("click", () => switchView("approvals"));
  });
  $("dash-alerts").querySelectorAll("[data-goto-hosts]").forEach((el) => {
    el.addEventListener("click", () => {
      switchView("ops");
      document.querySelector('.ops-tabs [data-ops="hosts"]')?.click();
    });
  });

  const healthItems = [
    { name: "API 服务", ok: true, detail: `v${h.version || ""} · ${h.env || ""}` },
    { name: "数据库", ok: !!h.db_ok, detail: h.db_ok ? "连接正常" : (h.db_error || "异常") },
    { name: "模型服务", ok: !!h.has_model, detail: h.has_model ? `${h.model_count} 个可用` : "未配置" },
    { name: "定时调度", ok: !!h.scheduler_enabled, detail: h.scheduler_enabled ? "已启用" : "已关闭" },
    { name: "执行模式", ok: h.executor_mode !== "demo", detail: h.executor_mode || "—" }
  ];
  $("dash-health").innerHTML = healthItems.map((item) => `
    <div class="health-item">
      <span class="dot ${item.ok ? "ok" : "bad"}"></span>
      <div class="meta"><b>${escapeHtml(item.name)}</b><small>${escapeHtml(item.detail)}</small></div>
    </div>`).join("");

  const schedItems = (data.schedules || {}).items || [];
  $("dash-schedules").innerHTML = schedItems.map((s) => `
    <div class="manage-item">
      <div>
        <b>${escapeHtml(s.name)}</b>
        <small>${escapeHtml(cronLabel(s.cron))} · ${escapeHtml(agentLabel(s.agent))}</small>
        <small>上次：${s.last_run_at ? escapeHtml(formatDateTime(s.last_run_at)) : "尚未执行"}</small>
      </div>
    </div>
  `).join("") || '<div class="empty">暂无启用中的定时</div>';

  $("dash-recent").innerHTML = (data.recent_tasks || []).map((t) => `
    <div class="manage-item">
      <div>
        <b>${escapeHtml(t.name)}</b>
        <small>${escapeHtml(agentLabel(t.agent))} · ${escapeHtml(statusText[t.status] || t.status)}</small>
      </div>
      <div class="manage-actions">
        <button class="ghost tiny" data-dash-open="${escapeHtml(t.id)}">打开</button>
        <button class="ghost tiny" data-dash-rerun="${escapeHtml(t.id)}">再执行</button>
      </div>
    </div>
  `).join("") || '<div class="empty">暂无任务</div>';

  $("dash-recent").querySelectorAll("[data-dash-open]").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchView("run");
      openTask(btn.dataset.dashOpen).catch(console.error);
    });
  });
  $("dash-recent").querySelectorAll("[data-dash-rerun]").forEach((btn) => {
    btn.addEventListener("click", () => rerunTask(btn.dataset.dashRerun).catch((e) => alert(e.message)));
  });
}

async function loadOps() {
  const thr = getThresholds();
  if ($("thresh-fail-rate")) $("thresh-fail-rate").value = thr.fail_rate_warn;
  if ($("thresh-pending")) $("thresh-pending").value = thr.pending_queue_warn;
  if ($("thresh-approval")) $("thresh-approval").value = thr.approval_warn;

  const [metrics, schedules, audit, monitor] = await Promise.all([
    api("/api/metrics/json"),
    api("/api/schedules"),
    api("/api/audit?limit=200"),
    api("/api/monitor")
  ]);
  await Promise.all([
    loadDashboard().catch(console.error),
    loadHosts().catch(console.error),
    loadAiMonitor().catch(console.error),
  ]);
  const c = metrics.counters || {};
  if ($("metrics-panel")) {
    $("metrics-panel").innerHTML = `
      <div><span>运行时长</span><b>${Math.round(metrics.uptime_sec || 0)}s</b></div>
      <div><span>模型调用</span><b>${c.llm_calls || 0}</b></div>
      <div><span>输入 Token</span><b>${c.llm_prompt_tokens || 0}</b></div>
      <div><span>输出 Token</span><b>${c.llm_completion_tokens || 0}</b></div>`;
  }

  if ($("monitor-components")) {
    $("monitor-components").innerHTML = (monitor.components || []).map((item) => `
      <div class="health-item">
        <span class="dot ${item.ok ? "ok" : "bad"}"></span>
        <div class="meta"><b>${escapeHtml(item.name)}</b><small>${escapeHtml(item.detail || "")}</small></div>
      </div>`).join("");
  }
  renderResources("monitor-resources", monitor.resources);
  if ($("monitor-hints")) {
    $("monitor-hints").innerHTML = (monitor.hints || []).map((h) => `<li>${escapeHtml(h)}</li>`).join("");
  }

  if (window.AWPagedList) {
    window.AWPagedList.set("schedule-list", schedules, {
      placeholder: "检索定时任务…",
      empty: richEmpty("还没有定时任务", "可从历史任务点「定时」，或在上方新建。"),
      emptyHtml: true,
      filter: (s, q) => `${s.name} ${s.cron || ""} ${s.agent || ""} ${s.task_name || ""} ${cronLabel(s.cron)}`.toLowerCase().includes(q),
      renderItems: (rows, el) => {
        el.innerHTML = rows.map((s) => `
          <div class="rich-item" style="--item-accent:${s.enabled ? "#0f766e" : "#64748b"}">
            <div class="rich-item-top">
              <div class="rich-item-main">
                ${richAvatar("定", s.enabled ? "#0f766e" : "#64748b", s.enabled ? "#e6f4f2" : "#eef1f4")}
                <div class="rich-body">
                  <div class="rich-title-row">
                    <b>${escapeHtml(s.name)}</b>
                    ${s.enabled ? statusPill("ok", "启用中") : statusPill("muted", "已停用")}
                    ${statusPill("info", cronLabel(s.cron))}
                  </div>
                  <span class="rich-desc">${escapeHtml(s.task_name || s.name || "触发任务")}</span>
                </div>
              </div>
              <div class="rich-actions manage-actions">
                <button class="ghost tiny" data-toggle-sched="${escapeHtml(s.id)}" data-enabled="${s.enabled ? "1" : "0"}">${s.enabled ? "停用" : "启用"}</button>
                <button class="ghost tiny danger" data-del-sched="${escapeHtml(s.id)}">删除</button>
              </div>
            </div>
            <div class="rich-details">
              ${richDetail("Cron", s.cron || "—", { mono: true })}
              ${richDetail("助手", agentLabel(s.agent))}
              ${richDetail("上次执行", s.last_run_at ? formatDateTime(s.last_run_at) : "尚未执行")}
            </div>
          </div>`).join("");
      },
      bind: (el) => {
        el.querySelectorAll("[data-toggle-sched]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const enabled = btn.dataset.enabled !== "1";
            await api(`/api/schedules/${btn.dataset.toggleSched}`, {
              method: "PATCH",
              body: JSON.stringify({ enabled })
            });
            await loadOps();
          });
        });
        el.querySelectorAll("[data-del-sched]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            if (!(await AWNotify.confirm({ danger: true, message: "删除该定时任务？" }))) return;
            await api(`/api/schedules/${btn.dataset.delSched}`, { method: "DELETE" });
            await loadOps();
          });
        });
      },
    });

    window.AWPagedList.set("audit-list", audit, {
      placeholder: "检索审计日志…",
      empty: richEmpty("暂无审计记录", "操作发生后会显示在这里。"),
      emptyHtml: true,
      pageSize: 20,
      filter: (row, q) => `${row.action || ""} ${row.actor || ""} ${row.role || ""} ${row.resource || ""} ${row.detail || ""}`.toLowerCase().includes(q),
      renderItems: (rows, el) => {
        el.innerHTML = rows.map((row) => {
          const tone = auditActionTone(row.action);
          const accent = tone === "ok" ? "#0f766e" : tone === "bad" ? "#b91c1c" : tone === "info" ? "#2563eb" : "#64748b";
          const mark = String(row.action || "A").split(/[._]/)[0].slice(0, 2).toUpperCase() || "A";
          return `
          <div class="rich-item" style="--item-accent:${accent}">
            <div class="rich-item-top">
              <div class="rich-item-main">
                ${richAvatar(mark, accent, tone === "bad" ? "#fbebeb" : tone === "ok" ? "#e6f4f2" : "#eef1f4")}
                <div class="rich-body">
                  <div class="rich-title-row">
                    <b>${escapeHtml(row.action)}</b>
                    ${statusPill(tone, row.role || "system")}
                  </div>
                  <span class="rich-desc">${escapeHtml(row.detail || "无详情")}</span>
                </div>
              </div>
            </div>
            <div class="rich-details">
              ${richDetail("操作者", row.actor || "—")}
              ${richDetail("资源", shortText(row.resource, 40), { mono: true })}
              ${richDetail("时间", formatDateTime(row.created_at))}
            </div>
          </div>`;
        }).join("");
      },
    });
  }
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

function renderChipPicks(containerId, hiddenId, options, selected) {
  const box = $(containerId);
  const hidden = $(hiddenId);
  if (!box || !hidden) return;
  const selectedSet = new Set(selected || []);
  box.innerHTML = (options || []).map((opt) => {
    const id = typeof opt === "string" ? opt : opt.id;
    const label = typeof opt === "string" ? opt : (opt.label || opt.id);
    const on = selectedSet.has(id);
    return `<button type="button" class="chip ${on ? "on" : ""}" data-chip="${escapeHtml(id)}">${escapeHtml(label)}</button>`;
  }).join("") || `<span class="hint">${escapeHtml(box.dataset.empty || "暂无选项")}</span>`;
  const sync = () => {
    const vals = [...box.querySelectorAll(".chip.on")].map((el) => el.dataset.chip);
    hidden.value = vals.join(", ");
  };
  box.querySelectorAll(".chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      btn.classList.toggle("on");
      sync();
    });
  });
  sync();
}

async function openAgentDialog(agent) {
  $("agent-dialog-title").textContent = agent ? "编辑助手" : "新建助手";
  $("agent-id").value = agent?.id || "";
  $("agent-name").value = agent?.name || "";
  $("agent-desc").value = agent?.description || "";
  $("agent-prompt").value = agent?.system_prompt || "";
  $("agent-enabled").checked = agent ? !!agent.enabled : true;
  fillModelSelect(agent?.model_config_id || "");
  try {
    if (!skills.length) await loadSkills();
  } catch { /* ignore */ }
  const toolNames = (tools || []).map((t) => t.name).filter(Boolean);
  const skillNames = (skills || []).map((s) => s.id || s.name).filter(Boolean);
  renderChipPicks("agent-tools-picks", "agent-tools", toolNames, agent?.tool_allowlist || []);
  renderChipPicks("agent-skills-picks", "agent-skills", skillNames, agent?.skill_ids || []);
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

document.querySelectorAll("#capability-tabs .tab").forEach((btn) => {
  btn.addEventListener("click", () => switchCapabilityTab(btn.dataset.cap));
});

const bootstrapPacksBtn = $("bootstrap-packs-btn");
if (bootstrapPacksBtn) {
  bootstrapPacksBtn.addEventListener("click", async () => {
    const result = await api("/api/packs/bootstrap", { method: "POST", body: "{}" });
    await loadPacks();
    await loadCatalog();
    await loadSkills();
    const installed = Array.isArray(result?.installed) ? result.installed : [];
    const agentNames = installed.flatMap((r) => r?.agents || []).map((n) => agentLabel(n));
    const uniq = [...new Set(agentNames.filter(Boolean))];
    const msg = uniq.length
      ? `内置包已就绪，可在工作台选用：${uniq.slice(0, 6).join("、")}${uniq.length > 6 ? "…" : ""}`
      : "内置能力包已安装/更新";
    if (window.AWNotify?.toast) AWNotify.toast({ message: msg, type: "success" });
    switchCapabilityTab("agents");
  });
}

$("launch-btn").addEventListener("click", async () => {
  const name = $("goal-name").value.trim();
  if (!name) return alert("请先填写要完成的目标");
  if (runtimeSettings && runtimeSettings.executor_mode !== "demo" && !runtimeSettings.has_model) {
    switchView("settings");
    $("connection-state").textContent = "请先添加一个可用模型";
    return;
  }
  $("launch-btn").disabled = true;
  try {
    const task = await api("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        name,
        description: $("goal-desc").value.trim(),
        execution_mode: $("execution-mode").value,
        agent: $("goal-agent").value,
        repo_id: ($("goal-repo")?.value || "") || null,
      })
    });
    $("goal-name").value = "";
    $("goal-desc").value = "";
    await loadTasks();
    await openTask(task.id);
    switchDeliveryTab("result");
  } catch (error) {
    alert(error.message);
  } finally {
    $("launch-btn").disabled = false;
  }
});

$("refresh-tasks").addEventListener("click", () => loadTasks().catch(console.error));
$("back-welcome").addEventListener("click", () => showWelcome());
$("delete-conversation-btn")?.addEventListener("click", () => {
  if (!activeTaskId) return;
  deleteConversation(activeTaskId).catch((err) => alert(err.message));
});
$("sidebar-clear-all")?.addEventListener("click", () => {
  clearAllConversations().catch((err) => alert(err.message));
});
$("stop-btn").addEventListener("click", async () => {
  if (!activeTaskId) return;
  try {
    WorkspaceChat.state("正在停止当前回答与工具执行…");
    await api(`/api/tasks/${activeTaskId}/cancel`, { method: "POST" });
  } catch (error) { WorkspaceChat.state(error.message); }
});
$("retry-btn").addEventListener("click", async () => {
  if (!activeTaskId) return;
  const local = tasks.find((t) => t.id === activeTaskId);
  try {
    if (local && ["failed", "timed_out"].includes(local.status)) {
      await api(`/api/tasks/${activeTaskId}/retry`, { method: "POST" });
      await openTask(activeTaskId);
    } else {
      await rerunTask(activeTaskId);
    }
  } catch (err) {
    alert(err.message);
  }
});

document.querySelectorAll(".top-nav-btn, .rail-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    if (!btn.dataset.view) return;
    switchView(btn.dataset.view);
  });
});

$("top-more-toggle")?.addEventListener("click", (event) => {
  event.stopPropagation();
  const more = $("top-more");
  if (!more) return;
  const open = !more.classList.contains("open");
  more.classList.toggle("open", open);
  $("top-more-toggle")?.setAttribute("aria-expanded", String(open));
});
document.addEventListener("click", (event) => {
  if (!event.target.closest("#top-more")) closeTopMore();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeTopMore();
});

$("refresh-ops")?.addEventListener("click", () => loadOps().catch(console.error));
$("goto-run-from-dash")?.addEventListener("click", () => switchView("run"));
$("goto-schedules")?.addEventListener("click", () => {
  switchView("ops");
  document.querySelector('.ops-tabs [data-ops="schedules"]')?.click();
});
$("approval-badge")?.addEventListener("click", (event) => {
  event.stopPropagation();
  switchView("approvals");
});

document.querySelectorAll(".ops-tabs .tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".ops-tabs .tab").forEach((t) => t.classList.toggle("active", t === btn));
    ["overview", "hosts", "ai", "schedules", "monitor", "audit"].forEach((name) => {
      $("ops-" + name)?.classList.toggle("hidden", name !== btn.dataset.ops);
    });
  });
});

document.querySelectorAll(".memory-tabs .tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".memory-tabs .tab").forEach((t) => t.classList.toggle("active", t === btn));
    ["notes", "repos", "sources"].forEach((name) => {
      $("memory-" + name)?.classList.toggle("hidden", name !== btn.dataset.memory);
    });
    if (btn.dataset.memory === "sources") loadDataSources().catch(console.error);
    if (btn.dataset.memory === "repos") loadLocalRepos().catch(console.error);
  });
});

function syncRepoSelects(fromId, toId) {
  const from = $(fromId);
  const to = $(toId);
  if (!from || !to || to.disabled) return;
  if (Array.from(to.options).some((o) => o.value === from.value)) to.value = from.value;
}
$("goal-repo")?.addEventListener("change", () => syncRepoSelects("goal-repo", "chat-repo"));
$("chat-repo")?.addEventListener("change", () => syncRepoSelects("chat-repo", "goal-repo"));

$("repo-add-btn")?.addEventListener("click", async () => {
  const name = ($("repo-name")?.value || "").trim();
  const root_path = ($("repo-path")?.value || "").trim();
  if (!name || !root_path) {
    alert("请填写名称与绝对路径");
    return;
  }
  const ignoreRaw = ($("repo-ignore")?.value || "").trim();
  const ignore = ignoreRaw ? ignoreRaw.split(/[,，]/).map((s) => s.trim()).filter(Boolean) : [];
  try {
    await api("/api/repos", {
      method: "POST",
      body: JSON.stringify({ name, root_path, ignore }),
    });
    if ($("repo-name")) $("repo-name").value = "";
    if ($("repo-path")) $("repo-path").value = "";
    if ($("repo-ignore")) $("repo-ignore").value = "";
    await loadLocalRepos();
    if (window.AWNotify?.toast) AWNotify.toast({ message: "仓库已登记", type: "success" });
  } catch (e) {
    alert(e.message || String(e));
  }
});

document.querySelectorAll("#cron-presets [data-cron], #sft-presets [data-cron]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const target = btn.closest("#sft-presets") ? $("sft-cron") : $("schedule-cron");
    if (target) target.value = btn.dataset.cron;
  });
});

$("save-thresholds")?.addEventListener("click", () => {
  setThresholds({
    fail_rate_warn: Number($("thresh-fail-rate").value || 20),
    pending_queue_warn: Number($("thresh-pending").value || 10),
    approval_warn: Number($("thresh-approval").value || 3)
  });
  alert("告警阈值已保存");
});

$("schedule-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const name = $("schedule-name").value.trim();
    await api("/api/schedules", {
      method: "POST",
      body: JSON.stringify({
        name,
        cron: $("schedule-cron").value.trim() || "0 9 * * *",
        agent: "Orchestrator",
        task_name: ($("schedule-task-name").value.trim() || name),
        task_description: $("schedule-desc").value.trim(),
        enabled: true
      })
    });
    $("schedule-name").value = "";
    $("schedule-task-name").value = "";
    $("schedule-desc").value = "";
    await loadOps();
  } catch (err) {
    alert(err.message);
  }
});

$("schedule-from-task-form")?.addEventListener("submit", async (event) => {
  if (event.submitter?.value === "cancel") return;
  event.preventDefault();
  try {
    await api("/api/schedules", {
      method: "POST",
      body: JSON.stringify({
        name: $("sft-name").value.trim(),
        cron: $("sft-cron").value.trim() || "0 9 * * *",
        agent: $("sft-agent").value.trim() || "Orchestrator",
        task_name: $("sft-task-name").value.trim(),
        task_description: $("sft-desc").value.trim(),
        enabled: true
      })
    });
    $("schedule-from-task-dialog").close();
    switchView("ops");
    document.querySelector('.ops-tabs [data-ops="schedules"]')?.click();
    await loadOps();
  } catch (err) {
    alert(err.message);
  }
});

document.querySelectorAll("[data-dialog-cancel]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const dialog = btn.closest("dialog");
    if (dialog) dialog.close("cancel");
  });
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
    await loadSettingsInfo();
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
  const skillIds = ($("agent-skills")?.value || "").split(",").map((x) => x.trim()).filter(Boolean);
  const payload = {
    name: $("agent-name").value.trim(),
    description: $("agent-desc").value.trim(),
    system_prompt: $("agent-prompt").value.trim(),
    model_config_id: $("agent-model").value || null,
    enabled: $("agent-enabled").checked,
    tool_allowlist: allowlist,
    skill_ids: skillIds,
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

$("new-datasource-btn")?.addEventListener("click", () => openDatasourceDialog(null));
$("ds-kind")?.addEventListener("change", () => syncDatasourceKindFields({ resetPort: true }));
$("ds-test-btn")?.addEventListener("click", async () => {
  const btn = $("ds-test-btn");
  setConnTestStatus("ds-test-status", "pending", "正在测试连接…");
  if (btn) btn.disabled = true;
  try {
    const tables = ($("ds-tables").value || "").split(",").map((x) => x.trim()).filter(Boolean);
    const base = datasourcePayloadFromForm({ forTest: true });
    const hasSavedPassword = $("ds-db-password")?.dataset?.hasPassword === "1";
    // 新建必须填密码；编辑留空则走后端沿用已保存密码
    if (base.kind !== "sqlite" && !base.dsn) {
      const pwd = ($("ds-db-password")?.value || "");
      if (pwd) {
        base.dsn = buildDatasourceDsn(base.kind, base.connection, { requirePassword: true });
      } else if (!base.id || !hasSavedPassword) {
        throw new Error("请填写密码后再测试");
      }
      // else: id + 已保存密码 → 只传 connection，后端 keep_password_if_blank 合并
    }
    const payload = {
      id: base.id,
      kind: base.kind,
      connection: base.connection,
      table_allowlist: tables,
      ssh_host_id: $("ds-ssh-host").value || null,
      remote_host: $("ds-remote-host").value.trim() || "127.0.0.1",
      remote_port: Number($("ds-remote-port").value || 5432),
    };
    if (base.dsn) payload.dsn = base.dsn;
    const res = await api("/api/connector-tests/datasource", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    setConnTestStatus("ds-test-status", res.ok ? "ok" : "bad", res.detail || (res.ok ? "连接成功" : "连接失败"));
  } catch (error) {
    setConnTestStatus("ds-test-status", "bad", error.message || "连接失败");
  } finally {
    if (btn) btn.disabled = false;
  }
});
$("datasource-form")?.addEventListener("submit", async (event) => {
  if (event.submitter?.value === "cancel") return;
  event.preventDefault();
  try {
    const tables = ($("ds-tables").value || "").split(",").map((x) => x.trim()).filter(Boolean);
    const base = datasourcePayloadFromForm({ forTest: false });
    const payload = {
      name: $("ds-name").value.trim(),
      kind: base.kind,
      connection: base.connection,
      table_allowlist: tables,
      ssh_host_id: $("ds-ssh-host").value || null,
      remote_host: $("ds-remote-host").value.trim() || "127.0.0.1",
      remote_port: Number($("ds-remote-port").value || 5432),
      description: $("ds-desc").value.trim(),
      enabled: $("ds-enabled").checked,
    };
    if (base.id) {
      if (base.dsn) payload.dsn = base.dsn;
      await api(`/api/data-sources/${base.id}`, { method: "PATCH", body: JSON.stringify(payload) });
    } else {
      payload.dsn = base.dsn || buildDatasourceDsn(base.kind, base.connection, {
        requirePassword: base.kind !== "sqlite",
      });
      await api("/api/data-sources", { method: "POST", body: JSON.stringify(payload) });
    }
    $("datasource-dialog").close();
    await loadDataSources();
  } catch (error) {
    alert(error.message);
  }
});

$("new-host-btn")?.addEventListener("click", () => openHostDialog(null));
$("probe-all-hosts-btn")?.addEventListener("click", () => probeAllHosts());
$("export-hosts-btn")?.addEventListener("click", () => exportHostsJson());
$("import-hosts-btn")?.addEventListener("click", () => $("import-hosts-file")?.click());
$("import-hosts-file")?.addEventListener("change", (event) => {
  const file = event.target.files?.[0];
  event.target.value = "";
  if (file) importHostsJson(file).catch((e) => alert(e.message || "导入失败"));
});
$("host-drawer-close")?.addEventListener("click", () => closeHostProbeDrawer());
$("host-probe-drawer")?.addEventListener("click", (event) => {
  if (event.target === $("host-probe-drawer")) closeHostProbeDrawer();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeHostProbeDrawer();
});

let hostsAutoProbeTimer = null;
function syncHostsAutoProbe() {
  const on = !!$("hosts-auto-probe")?.checked;
  try { localStorage.setItem("aw_hosts_auto_probe", on ? "1" : "0"); } catch { /* ignore */ }
  if (hostsAutoProbeTimer) {
    clearInterval(hostsAutoProbeTimer);
    hostsAutoProbeTimer = null;
  }
  if (on) {
    hostsAutoProbeTimer = setInterval(() => {
      const ops = $("view-ops");
      const hostsPane = $("ops-hosts");
      if (ops && !ops.classList.contains("hidden") && hostsPane && !hostsPane.classList.contains("hidden")) {
        probeAllHosts().catch(() => {});
      }
    }, 10 * 60 * 1000);
  }
}
$("hosts-auto-probe")?.addEventListener("change", () => syncHostsAutoProbe());
try {
  if ($("hosts-auto-probe")) $("hosts-auto-probe").checked = localStorage.getItem("aw_hosts_auto_probe") === "1";
} catch { /* ignore */ }
syncHostsAutoProbe();
$("host-test-btn")?.addEventListener("click", async () => {
  const btn = $("host-test-btn");
  const host = ($("host-addr").value || "").trim();
  if (!host) {
    setConnTestStatus("host-test-status", "bad", "请先填写 Host");
    return;
  }
  setConnTestStatus("host-test-status", "pending", "正在测试 SSH 连接…");
  if (btn) btn.disabled = true;
  try {
    const payload = {
      id: $("host-id").value || null,
      host,
      port: Number($("host-port").value || 22),
      username: ($("host-user").value || "root").trim(),
      auth_type: $("host-auth-type").value,
      secret: ($("host-secret").value || "").trim(),
    };
    const res = await api("/api/connector-tests/host", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    setConnTestStatus("host-test-status", res.ok ? "ok" : "bad", res.detail || (res.ok ? "连接成功" : "连接失败"));
  } catch (error) {
    setConnTestStatus("host-test-status", "bad", error.message || "连接失败");
  } finally {
    if (btn) btn.disabled = false;
  }
});
$("host-form")?.addEventListener("submit", async (event) => {
  if (event.submitter?.value === "cancel") return;
  event.preventDefault();
  const id = $("host-id").value;
  const payload = {
    name: $("host-name").value.trim(),
    host: $("host-addr").value.trim(),
    port: Number($("host-port").value || 22),
    username: $("host-user").value.trim() || "root",
    auth_type: $("host-auth-type").value,
    check_allowlist: ($("host-checks").value || "").split(",").map((x) => x.trim()).filter(Boolean),
    tags: ($("host-tags").value || "").split(",").map((x) => x.trim()).filter(Boolean),
    description: $("host-desc").value.trim(),
    enabled: $("host-enabled").checked,
  };
  const secret = $("host-secret").value.trim();
  try {
    if (id) {
      if (secret) payload.secret = secret;
      await api(`/api/hosts/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
    } else {
      payload.secret = secret;
      await api("/api/hosts", { method: "POST", body: JSON.stringify(payload) });
    }
    $("host-dialog").close();
    await loadHosts();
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

// hitl-box retired: HITL replies go through the main composer only.
if ($("hitl-box")) $("hitl-box").hidden = true;
if ($("hitl-send")) {
  $("hitl-send").addEventListener("click", () => {
    const text = ($("hitl-input")?.value || "").trim();
    if (text && $("chat-input")) {
      $("chat-input").value = text;
      $("chat-input").dispatchEvent(new Event("input", { bubbles: true }));
    }
    if ($("hitl-box")) $("hitl-box").hidden = true;
    $("chat-composer")?.requestSubmit();
  });
}

async function loadComments(taskId) {
  const list = $("comments-list");
  if (!list || !taskId) return;
  const items = await api(`/api/tasks/${encodeURIComponent(taskId)}/comments`);
  list.innerHTML = items.map((c) => `
    <div class="comment-item">
      <small>${escapeHtml(c.author)} · ${escapeHtml(formatDateTime(c.created_at))}</small>
      ${escapeHtml(c.body)}
    </div>`).join("") || '<div class="empty">暂无备注</div>';
}

async function loadApprovals() {
  const items = await api("/api/tasks/approvals/pending");
  if (!window.AWPagedList) return;
  window.AWPagedList.set("approvals-list", items, {
    placeholder: "检索审批…",
    empty: richEmpty("没有待审批事项", "高风险工具调用需要确认时会出现在这里。"),
    emptyHtml: true,
    filter: (a, q) => `${toolLabel(a.tool_name)} ${a.task_id || ""} ${a.reason || ""}`.toLowerCase().includes(q),
    renderItems: (rows, el) => {
      el.innerHTML = rows.map((a) => `
        <div class="rich-item" style="--item-accent:#b45309">
          <div class="rich-item-top">
            <div class="rich-item-main">
              ${richAvatar("审", "#b45309", "#f8efe3")}
              <div class="rich-body">
                <div class="rich-title-row">
                  <b>${escapeHtml(toolLabel(a.tool_name))}</b>
                  ${statusPill("warn", "待确认")}
                </div>
                <span class="rich-desc">${escapeHtml(a.reason || "需要人工批准后才能继续")}</span>
              </div>
            </div>
            <div class="rich-actions manage-actions">
              <button class="ghost tiny" data-open-task="${escapeHtml(a.task_id)}">打开</button>
              <button class="ghost tiny danger" data-decide="0" data-id="${escapeHtml(a.id)}">拒绝</button>
              <button class="primary tiny" data-decide="1" data-id="${escapeHtml(a.id)}">批准</button>
            </div>
          </div>
          <div class="rich-details">
            ${richDetail("任务", shortId(a.task_id), { mono: true })}
            ${richDetail("工具", a.tool_name || "—", { mono: true })}
            ${richDetail("时间", formatDateTime(a.created_at))}
          </div>
        </div>`).join("");
    },
    bind: (el) => {
      el.querySelectorAll("[data-open-task]").forEach((btn) => {
        btn.addEventListener("click", () => {
          switchView("run");
          openTask(btn.dataset.openTask).catch(console.error);
        });
      });
      el.querySelectorAll("[data-decide]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await api(`/api/tasks/approvals/${btn.dataset.id}/decide?approve=${btn.dataset.decide === "1"}`, { method: "POST" });
          await loadApprovals();
          await refreshApprovalBadge();
        });
      });
    },
  });
  await refreshApprovalBadge();
}

async function loadMemoryStatus() {
  const box = $("memory-status");
  const hint = $("memory-status-hint");
  if (!box) return;
  try {
    const st = await api("/api/memory/status");
    const emb = st.embedding || {};
    const ok = !!emb.ok;
    box.innerHTML = `
      <div class="stat-tile"><span>条目</span><b>${st.total ?? 0}</b></div>
      <div class="stat-tile"><span>注入条数</span><b>${st.memory_inject_limit ?? "—"}</b></div>
      <div class="stat-tile"><span>扫描上限</span><b>${st.memory_search_scan_limit ?? "—"}</b></div>
      <div class="stat-tile"><span>摘要上限</span><b>${st.memory_summary_max_chars ?? "—"}</b></div>
      <div class="stat-tile ${ok ? "accent" : ""}"><span>Embedding</span><b>${escapeHtml(emb.configured_provider || "—")}${ok ? " · OK" : " · 降级"}</b></div>
      <div class="stat-tile"><span>向量维</span><b>${emb.dim || "—"}</b></div>`;
    if (hint) {
      const parts = [emb.hint || ""];
      if (emb.last_fallback && emb.last_error) parts.push(`最近回退：${emb.last_error}`);
      if (emb.error) parts.push(`探测错误：${emb.error}`);
      hint.textContent = parts.filter(Boolean).join(" ");
    }
  } catch (e) {
    box.innerHTML = `<div class="stat-tile"><span>状态</span><b>加载失败</b></div>`;
    if (hint) hint.textContent = e.message || String(e);
  }
}

async function loadMemory(q = "") {
  await loadMemoryStatus();
  const query = q || ($("memory-query")?.value || "").trim();
  const path = query ? `/api/memory?q=${encodeURIComponent(query)}&limit=200` : "/api/memory?limit=200";
  const items = await api(path);
  if (!window.AWPagedList) return;
  window.AWPagedList.set("memory-list", items, {
    searchable: false,
    empty: "暂无记忆条目",
    renderItems: (rows, el) => {
      el.innerHTML = rows.map((m) => {
        const tags = Array.isArray(m.tags) && m.tags.length
          ? `<small>标签：${escapeHtml(m.tags.slice(0, 8).join(", "))}</small>`
          : "";
        return `
        <div class="manage-item">
          <div>
            <b>${escapeHtml(m.title || "(无标题)")}</b>
            <small>${escapeHtml((m.summary || "").slice(0, 240))}</small>
            ${tags}
            <small>${escapeHtml(formatDateTime(m.created_at))}${m.score != null ? ` · sim=${Number(m.score).toFixed(3)}` : ""}</small>
          </div>
          <div class="manage-actions">
            <button class="ghost" data-edit-mem="${escapeHtml(m.id)}">编辑</button>
            <button class="ghost danger" data-del-mem="${escapeHtml(m.id)}">删除</button>
          </div>
        </div>`;
      }).join("");
    },
    bind: (el) => {
      el.querySelectorAll("[data-del-mem]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!(await AWNotify.confirm({ danger: true, message: "删除该记忆？" }))) return;
          await api(`/api/memory/${btn.dataset.delMem}`, { method: "DELETE" });
          await loadMemory();
        });
      });
      el.querySelectorAll("[data-edit-mem]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const row = items.find((x) => x.id === btn.dataset.editMem);
          if (!row) return;
          const title = window.prompt("标题", row.title || "");
          if (title == null) return;
          const summary = window.prompt("摘要", row.summary || "");
          if (summary == null) return;
          const tagsRaw = window.prompt(
            "标签（逗号分隔）",
            Array.isArray(row.tags) ? row.tags.join(", ") : ""
          );
          if (tagsRaw == null) return;
          const tags = tagsRaw.split(/[,，]/).map((t) => t.trim()).filter(Boolean);
          try {
            await api(`/api/memory/${row.id}`, {
              method: "PATCH",
              body: JSON.stringify({ title: title.trim(), summary: summary.trim(), tags }),
            });
            await loadMemory();
          } catch (e) {
            alert(e.message);
          }
        });
      });
    },
  });
}

async function loadEvals() {
  const cases = await api("/api/evals/cases");
  if (!window.AWPagedList) return;
  window.AWPagedList.set("evals-list", cases, {
    placeholder: "检索评测用例…",
    empty: richEmpty("没有评测用例", "添加用例后可运行能力回归。"),
    emptyHtml: true,
    filter: (c, q) => `${c.id || ""} ${c.name || ""} ${c.agent || ""} ${c.mode || ""}`.toLowerCase().includes(q),
    renderItems: (rows, el) => {
      el.innerHTML = rows.map((c) => {
        const expect = (c.expect_artifacts_suffix || []).join(", ") || "任意产物";
        const mark = String(c.id || c.name || "测").slice(0, 1).toUpperCase();
        const live = String(c.mode || "").toLowerCase() === "live";
        return `
        <div class="rich-item" style="--item-accent:${live ? "#0f766e" : "#2563eb"}">
          <div class="rich-item-top">
            <div class="rich-item-main">
              ${richAvatar(mark, live ? "#0f766e" : "#2563eb", live ? "#e6f4f2" : "#e8effc")}
              <div class="rich-body">
                <div class="rich-title-row">
                  <b>${escapeHtml(c.id || c.name)}</b>
                  ${statusPill(live ? "ok" : "info", c.mode || "case")}
                  ${statusPill("muted", agentLabel(c.agent))}
                </div>
                <span class="rich-desc">${escapeHtml(c.name || "")}</span>
              </div>
            </div>
          </div>
          <div class="rich-details">
            ${richDetail("提示词", shortText(c.name, 80))}
            ${richDetail("助手", agentLabel(c.agent))}
            ${richDetail("期望产物", expect, { mono: true })}
          </div>
        </div>`;
      }).join("");
    },
  });
}

let hostOptionsCache = [];

async function fillDatasourceHostSelect(selected) {
  const sel = $("ds-ssh-host");
  if (!sel) return;
  try {
    const data = await api("/api/hosts");
    hostOptionsCache = data.items || [];
  } catch {
    hostOptionsCache = [];
  }
  sel.innerHTML = `<option value="">不使用</option>` + hostOptionsCache.map((h) =>
    `<option value="${escapeHtml(h.id)}" ${selected === h.id ? "selected" : ""}>${escapeHtml(h.name)} (${escapeHtml(h.host)})</option>`
  ).join("");
}

function setConnTestStatus(elId, state, text) {
  const el = $(elId);
  if (!el) return;
  if (!state) {
    el.hidden = true;
    el.className = "conn-test-status";
    el.textContent = "";
    return;
  }
  el.hidden = false;
  el.className = `conn-test-status ${state}`;
  el.textContent = text || "";
}

function defaultDbPort(kind) {
  return kind === "mysql" ? 3306 : 5432;
}

function syncDatasourceKindFields({ resetPort = false } = {}) {
  const kind = $("ds-kind")?.value || "sqlite";
  const isSqlite = kind === "sqlite";
  const sqliteFields = $("ds-sqlite-fields");
  const serverFields = $("ds-server-fields");
  if (sqliteFields) sqliteFields.hidden = !isSqlite;
  if (serverFields) serverFields.hidden = isSqlite;
  if (!isSqlite && resetPort && $("ds-db-port")) {
    $("ds-db-port").value = defaultDbPort(kind);
  }
  if (!isSqlite && resetPort && $("ds-remote-port") && !$("ds-id")?.value) {
    $("ds-remote-port").value = defaultDbPort(kind);
  }
}

function readDatasourceConnection() {
  const kind = $("ds-kind")?.value || "sqlite";
  if (kind === "sqlite") {
    return {
      path: ($("ds-sqlite-path")?.value || "").trim(),
      host: "",
      port: null,
      username: "",
      password: "",
      database: "",
    };
  }
  const password = $("ds-db-password")?.value ?? "";
  return {
    path: "",
    host: ($("ds-db-host")?.value || "").trim(),
    port: Number($("ds-db-port")?.value || defaultDbPort(kind)),
    username: ($("ds-db-user")?.value || "").trim(),
    password,
    database: ($("ds-db-name")?.value || "").trim(),
  };
}

/** Build URI for API compatibility; returns "" when password left blank on edit (server keeps old). */
function buildDatasourceDsn(kind, conn, { requirePassword = false } = {}) {
  const c = conn || {};
  if (kind === "sqlite") {
    const path = String(c.path || "").trim();
    if (!path) throw new Error("请填写 SQLite 路径");
    return path;
  }
  const host = String(c.host || "").trim();
  const database = String(c.database || "").trim();
  const username = String(c.username || "").trim();
  const password = c.password == null ? "" : String(c.password);
  if (!host) throw new Error("请填写主机");
  if (!database) throw new Error("请填写数据库名");
  if (!username) throw new Error("请填写用户名");
  if (requirePassword && !password) throw new Error("请填写密码后再测试");
  if (!password && !requirePassword) return "";
  const scheme = kind === "mysql" ? "mysql" : "postgresql";
  const port = Number(c.port || defaultDbPort(kind));
  const auth = `${encodeURIComponent(username)}:${encodeURIComponent(password)}`;
  return `${scheme}://${auth}@${host}:${port}/${encodeURIComponent(database).replace(/%2F/gi, "/")}`;
}

function datasourcePayloadFromForm({ forTest = false } = {}) {
  const kind = $("ds-kind")?.value || "sqlite";
  const connection = readDatasourceConnection();
  const id = ($("ds-id")?.value || "").trim() || null;
  let dsn = "";
  try {
    dsn = buildDatasourceDsn(kind, connection, {
      requirePassword: forTest && kind !== "sqlite" && !id,
    });
  } catch (e) {
    if (forTest || !id) throw e;
  }
  // Edit + blank password: still send connection so server can merge; also try force dsn when password typed
  if (forTest && kind !== "sqlite" && !dsn) {
    if (!connection.password) {
      // Have saved id — server should merge password; still send connection fields
      dsn = "";
    } else {
      dsn = buildDatasourceDsn(kind, connection, { requirePassword: true });
    }
  }
  if (forTest && kind !== "sqlite" && !dsn && !id) {
    throw new Error("请填写主机、数据库和密码");
  }
  if (forTest && kind === "sqlite" && !dsn) {
    throw new Error("请填写 SQLite 路径");
  }
  return { id, kind, connection, dsn };
}

function fillDatasourceConnectionFields(row) {
  const conn = row?.connection || {};
  const kind = row?.kind || $("ds-kind")?.value || "sqlite";
  if ($("ds-sqlite-path")) $("ds-sqlite-path").value = conn.path || "";
  if ($("ds-db-host")) $("ds-db-host").value = conn.host || "";
  if ($("ds-db-port")) $("ds-db-port").value = conn.port || defaultDbPort(kind);
  if ($("ds-db-user")) $("ds-db-user").value = conn.username || "";
  if ($("ds-db-name")) $("ds-db-name").value = conn.database || "";
  const pwd = $("ds-db-password");
  if (pwd) {
    pwd.value = "";
    const saved = !!(row?.id && (conn.has_password || row?.has_dsn));
    pwd.dataset.hasPassword = saved ? "1" : "0";
    pwd.placeholder = saved ? "已保存，留空不改" : "密码";
  }
}

function openDatasourceDialog(row) {
  $("datasource-dialog-title").textContent = row ? "编辑数据源" : "添加数据源";
  $("ds-id").value = row?.id || "";
  $("ds-name").value = row?.name || "";
  $("ds-kind").value = row?.kind || "mysql";
  fillDatasourceConnectionFields(row);
  syncDatasourceKindFields({ resetPort: !row });
  $("ds-tables").value = (row?.table_allowlist || []).join(", ");
  $("ds-remote-host").value = row?.remote_host || "127.0.0.1";
  $("ds-remote-port").value = row?.remote_port || defaultDbPort(row?.kind || "mysql");
  $("ds-desc").value = row?.description || "";
  $("ds-enabled").checked = row ? !!row.enabled : true;
  setConnTestStatus("ds-test-status", null);
  fillDatasourceHostSelect(row?.ssh_host_id || "").then(() => {
    $("datasource-dialog").showModal();
  });
}

function datasourceEndpointLabel(r) {
  const c = r?.connection || {};
  if (r?.kind === "sqlite") return c.path || "—";
  if (c.host) {
    const port = c.port ? `:${c.port}` : "";
    const db = c.database ? `/${c.database}` : "";
    return `${c.host}${port}${db}`;
  }
  return "—";
}

function datasourceTablesLabel(r) {
  const tables = r?.table_allowlist || [];
  if (!tables.length) return { text: "未配置", empty: true };
  if (tables.length <= 2) return { text: tables.join(", "), empty: false };
  return { text: `${tables.slice(0, 2).join(", ")} +${tables.length - 2}`, empty: false };
}

async function loadDataSources() {
  const items = await api("/api/data-sources");
  if (!window.AWPagedList || !$("datasources-list")) return;
  window.AWPagedList.set("datasources-list", items, {
    placeholder: "检索名称 / 类型 / 主机…",
    empty: "暂无数据源。添加后可用 Data Analyst 助手只读查询。",
    filter: (r, q) => {
      const endpoint = datasourceEndpointLabel(r);
      const tables = (r.table_allowlist || []).join(" ");
      return `${r.name} ${r.kind} ${endpoint} ${tables} ${r.description || ""}`.toLowerCase().includes(q);
    },
    renderItems: (rows, el) => {
      el.innerHTML = rows.map((r) => {
        const endpoint = datasourceEndpointLabel(r);
        const tables = datasourceTablesLabel(r);
        const on = !!r.enabled;
        const tunnel = r.ssh_host_id ? '<span class="ds-chip tunnel">SSH</span>' : "";
        return `
        <div class="ds-row ${on ? "is-on" : "is-off"}">
          <div class="col-ds-name">
            <div class="ds-name-line">
              <b title="${escapeHtml(r.name)}">${escapeHtml(r.name)}</b>
              ${tunnel}
            </div>
            <small>${escapeHtml(r.description || "无说明")}</small>
          </div>
          <div class="col-ds-kind"><span class="ds-kind">${escapeHtml(r.kind)}</span></div>
          <div class="col-ds-endpoint"><code title="${escapeHtml(endpoint)}">${escapeHtml(endpoint)}</code></div>
          <div class="col-ds-tables">
            <span class="ds-tables ${tables.empty ? "empty" : ""}" title="${escapeHtml((r.table_allowlist || []).join(", ") || "未配置")}">${escapeHtml(tables.text)}</span>
          </div>
          <div class="col-ds-status">
            <span class="level-pill ${on ? "ok" : "off"}">${on ? "启用" : "停用"}</span>
          </div>
          <div class="col-actions">
            <div class="host-actions">
              <button class="tiny" data-test-ds="${escapeHtml(r.id)}" type="button">测连通</button>
              <button class="tiny" data-edit-ds="${escapeHtml(r.id)}" type="button">编辑</button>
              <button class="tiny danger" data-del-ds="${escapeHtml(r.id)}" type="button">删除</button>
            </div>
          </div>
        </div>`;
      }).join("");
    },
    bind: (el) => {
      el.querySelectorAll("[data-edit-ds]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const row = items.find((x) => x.id === btn.dataset.editDs);
          openDatasourceDialog(row);
        });
      });
      el.querySelectorAll("[data-test-ds]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const prev = btn.textContent;
          btn.disabled = true;
          btn.textContent = "…";
          try {
            const res = await api(`/api/data-sources/${btn.dataset.testDs}/test`, { method: "POST", body: "{}" });
            await AWNotify.alert({
              type: res.ok ? "ok" : "error",
              title: res.ok ? "连接成功" : "连接失败",
              message: res.detail || (res.ok ? "数据源可用" : "请检查连接配置"),
              forceModal: true,
            });
          } catch (e) {
            await AWNotify.alert({ type: "error", message: e.message, forceModal: true });
          } finally {
            btn.disabled = false;
            btn.textContent = prev;
          }
        });
      });
      el.querySelectorAll("[data-del-ds]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!(await AWNotify.confirm({ danger: true, message: "删除该数据源？" }))) return;
          await api(`/api/data-sources/${btn.dataset.delDs}`, { method: "DELETE" });
          await loadDataSources();
        });
      });
    },
  });

  const list = $("datasources-list");
  const shell = list?.closest(".list-shell");
  if (shell) {
    shell.classList.add("ds-table-shell");
    if (!shell.querySelector(".ds-table-head")) {
      const head = document.createElement("div");
      head.className = "ds-table-head";
      head.setAttribute("aria-hidden", "true");
      head.innerHTML = `
        <span class="col-ds-name">名称</span>
        <span class="col-ds-kind">类型</span>
        <span class="col-ds-endpoint">连接</span>
        <span class="col-ds-tables">白名单</span>
        <span class="col-ds-status">状态</span>
        <span class="col-actions">操作</span>`;
      shell.insertBefore(head, list);
    }
  }
}

function openHostDialog(row) {
  $("host-dialog-title").textContent = row ? "编辑主机" : "添加主机";
  $("host-id").value = row?.id || "";
  $("host-name").value = row?.name || "";
  $("host-addr").value = row?.host || "";
  $("host-port").value = row?.port || 22;
  $("host-user").value = row?.username || "root";
  $("host-auth-type").value = row?.auth_type || "key";
  $("host-secret").value = "";
  $("host-checks").value = (row?.check_allowlist || ["uptime", "disk", "memory", "load"]).join(",");
  $("host-tags").value = (row?.tags || []).join(",");
  $("host-desc").value = row?.description || "";
  $("host-enabled").checked = row ? !!row.enabled : true;
  setConnTestStatus("host-test-status", null);
  $("host-dialog").showModal();
}

const HOSTS_EXPORT_KIND = "agent-workspace.hosts";
const HOSTS_EXPORT_VERSION = 1;
const HOSTS_EXPORT_SAMPLE = {
  name: "示例主机",
  host: "192.168.1.10",
  port: 22,
  username: "root",
  auth_type: "password",
  secret: "",
  check_allowlist: ["uptime", "disk", "memory", "load"],
  tags: ["demo"],
  description: "示例条目：导入前请填写 secret（密码或私钥 PEM）；导出默认不含密钥",
  enabled: true,
};

function hostToExportItem(row) {
  return {
    name: String(row?.name || "").trim(),
    host: String(row?.host || "").trim(),
    port: Number(row?.port || 22) || 22,
    username: String(row?.username || "root").trim() || "root",
    auth_type: row?.auth_type === "password" ? "password" : "key",
    secret: typeof row?.secret === "string" ? row.secret : "",
    check_allowlist: Array.isArray(row?.check_allowlist) && row.check_allowlist.length
      ? row.check_allowlist.map((x) => String(x).trim()).filter(Boolean)
      : ["uptime", "disk", "memory", "load"],
    tags: Array.isArray(row?.tags) ? row.tags.map((x) => String(x).trim()).filter(Boolean) : [],
    description: String(row?.description || ""),
    enabled: row?.enabled !== false,
  };
}

function buildHostsExportPayload(rows) {
  const list = Array.isArray(rows) ? rows : [];
  const items = list.length
    ? list.map((r) => hostToExportItem(r))
    : [structuredClone(HOSTS_EXPORT_SAMPLE)];
  return {
    kind: HOSTS_EXPORT_KIND,
    version: HOSTS_EXPORT_VERSION,
    exported_at: new Date().toISOString(),
    items,
  };
}

function downloadJsonFile(filename, data) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function exportHostsJson() {
  const rows = Array.isArray(hostOptionsCache) ? hostOptionsCache : [];
  const payload = buildHostsExportPayload(rows);
  const stamp = new Date().toISOString().slice(0, 10);
  const name = rows.length ? `hosts-export-${stamp}.json` : `hosts-export-sample-${stamp}.json`;
  downloadJsonFile(name, payload);
}

function normalizeHostsImportPayload(raw) {
  let data = raw;
  if (typeof raw === "string") {
    data = JSON.parse(raw);
  }
  if (Array.isArray(data)) {
    return { kind: HOSTS_EXPORT_KIND, version: HOSTS_EXPORT_VERSION, items: data };
  }
  if (!data || typeof data !== "object") {
    throw new Error("JSON 格式无效");
  }
  if (data.kind && data.kind !== HOSTS_EXPORT_KIND) {
    throw new Error(`不支持的 kind：${data.kind}（期望 ${HOSTS_EXPORT_KIND}）`);
  }
  const items = data.items;
  if (!Array.isArray(items) || !items.length) {
    throw new Error("items 为空或不是数组");
  }
  return data;
}

async function importHostsJson(file) {
  const text = await file.text();
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new Error("无法解析 JSON 文件");
  }
  const envelope = normalizeHostsImportPayload(parsed);
  const existing = new Set(
    (hostOptionsCache || []).map((h) => String(h.name || "").trim().toLowerCase()).filter(Boolean)
  );
  let created = 0;
  let skipped = 0;
  const failed = [];

  for (const raw of envelope.items) {
    const item = hostToExportItem(raw);
    if (!item.name || !item.host) {
      failed.push(`${item.name || "(无名)"}：缺少 name/host`);
      continue;
    }
    const key = item.name.toLowerCase();
    if (existing.has(key)) {
      skipped += 1;
      continue;
    }
    try {
      await api("/api/hosts", { method: "POST", body: JSON.stringify(item) });
      existing.add(key);
      created += 1;
    } catch (e) {
      failed.push(`${item.name}：${e.message || "创建失败"}`);
    }
  }

  await loadHosts();
  const lines = [`导入完成：成功 ${created} · 跳过重名 ${skipped} · 失败 ${failed.length}`];
  if (failed.length) {
    lines.push("", ...failed.slice(0, 8));
    if (failed.length > 8) lines.push(`…另有 ${failed.length - 8} 条失败`);
  }
  if (!created && skipped && !failed.length) {
    lines.push("", "全部与现有主机同名，未写入新记录。");
  }
  await AWNotify.alert({
    type: failed.length ? "warn" : "ok",
    title: "主机导入",
    message: lines.join("\n"),
    forceModal: true,
  });
}

function hostLevel(row) {
  const st = row?.last_status || {};
  if (!row?.last_checked_at && !st.checked_at) return "unchecked";
  return st.level || (st.ok ? "ok" : "error");
}

function hostSummaryOf(row) {
  const st = row?.last_status || {};
  return st.summary || {};
}

function metricBar(pct, level) {
  if (pct == null || Number.isNaN(Number(pct))) return "";
  const n = Math.max(0, Math.min(100, Number(pct)));
  const cls = level === "error" || n >= 95 ? "error" : (level === "warn" || n >= 85 ? "warn" : "");
  return `<div class="meter ${cls}"><i style="width:${n}%"></i></div>`;
}

function renderHostFleetStats(stats) {
  const el = $("hosts-fleet-stats");
  if (!el) return;
  const s = stats || { ok: 0, warn: 0, error: 0, unchecked: 0 };
  el.innerHTML = `
    <div class="stat ok"><b>${s.ok || 0}</b><span>健康</span></div>
    <div class="stat warn"><b>${s.warn || 0}</b><span>告警</span></div>
    <div class="stat error"><b>${s.error || 0}</b><span>异常</span></div>
    <div class="stat"><b>${s.unchecked || 0}</b><span>未巡检</span></div>`;
}

function levelLabel(level) {
  return ({ ok: "正常", warn: "告警", error: "异常", unchecked: "待检" })[level] || level;
}

function openHostProbeDrawer(payload, fallbackHost) {
  const drawer = $("host-probe-drawer");
  if (!drawer) return;
  const host = payload.host || fallbackHost || {};
  const summary = payload.summary || {};
  const level = payload.level || summary.level || (payload.ok ? "ok" : "error");
  $("host-drawer-title").textContent = host.name || fallbackHost?.name || "主机";
  $("host-drawer-meta").textContent = `${host.username || fallbackHost?.username || ""}@${host.host || fallbackHost?.host || ""}:${host.port || fallbackHost?.port || 22} · ${level}`;
  $("host-drawer-summary").innerHTML = `
    <div class="chip"><em>状态</em><strong>${escapeHtml(summary.headline || (payload.ok ? "正常" : "异常"))}</strong></div>
    <div class="chip"><em>时间</em><strong>${escapeHtml(formatDateTime(payload.checked_at || fallbackHost?.last_checked_at))}</strong></div>
    <div class="chip"><em>负载</em><strong>${summary.load1 != null ? escapeHtml(String(summary.load1)) : "—"}</strong></div>
    <div class="chip"><em>磁盘最高</em><strong>${summary.disk_max_pct != null ? escapeHtml(String(summary.disk_max_pct)) + "%" : "—"}</strong></div>
    <div class="chip"><em>内存</em><strong>${summary.memory_pct != null ? escapeHtml(String(summary.memory_pct)) + "%" : "—"}</strong></div>
    <div class="chip"><em>运行</em><strong>${escapeHtml(summary.uptime_human || "—")}</strong></div>`;
  const checks = payload.checks || {};
  $("host-drawer-checks").innerHTML = Object.keys(checks).length
    ? Object.entries(checks).map(([name, item]) => {
        const lv = item.level || (item.ok ? "ok" : "error");
        return `<details ${lv !== "ok" ? "open" : ""}>
          <summary><span class="status-dot ${escapeHtml(lv)}"></span>${escapeHtml(name)} · ${escapeHtml(lv)}</summary>
          <pre>${escapeHtml(item.output || "")}</pre>
        </details>`;
      }).join("")
    : '<div class="empty">暂无检查明细</div>';
  drawer.hidden = false;
}

function closeHostProbeDrawer() {
  const drawer = $("host-probe-drawer");
  if (drawer) drawer.hidden = true;
}

async function probeOneHost(hostId, btn) {
  if (btn) btn.disabled = true;
  try {
    const res = await api(`/api/hosts/${hostId}/probe`, { method: "POST", body: "{}" });
    await loadHosts();
    openHostProbeDrawer(res);
  } catch (e) {
    setConnTestStatus("host-test-status", "bad", e.message);
    alert(e.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function probeAllHosts() {
  const btn = $("probe-all-hosts-btn");
  const progress = $("hosts-probe-progress");
  const bar = $("hosts-probe-bar");
  const label = $("hosts-probe-label");
  if (btn) btn.disabled = true;
  if (progress) progress.classList.remove("hidden");
  if (bar) bar.style.width = "15%";
  if (label) label.textContent = "正在并行巡检全部启用主机…";
  try {
    const res = await api("/api/connector-tests/hosts-probe-all", {
      method: "POST",
      body: JSON.stringify({ concurrency: 4 }),
    });
    if (bar) bar.style.width = "100%";
    if (label) {
      label.textContent = `完成 ${res.total || 0} 台 · 健康 ${res.ok || 0} · 告警 ${res.warn || 0} · 异常 ${res.error || 0}`;
    }
    await loadHosts();
    const firstBad = (res.items || []).find((x) => x.level === "error" || x.level === "warn");
    if (firstBad) {
      const full = hostOptionsCache.find((h) => h.id === firstBad.id);
      if (full?.last_status) openHostProbeDrawer(full.last_status, full);
    }
  } catch (e) {
    const msg = e.message || "批量巡检失败";
    if (label) label.textContent = msg.includes("Method Not Allowed")
      ? "接口未加载：请重启后端后再点「全部巡检」"
      : msg;
  } finally {
    if (btn) btn.disabled = false;
    setTimeout(() => {
      if (progress && label && !String(label.textContent || "").includes("正在")) {
        /* keep result visible briefly */
      }
    }, 0);
  }
}

async function loadHosts() {
  const data = await api("/api/hosts");
  const items = data.items || [];
  hostOptionsCache = items;
  renderHostFleetStats(data.stats);
  if (!window.AWPagedList || !$("hosts-list")) return;
  window.AWPagedList.set("hosts-list", items, {
    placeholder: "检索主机名称 / IP…",
    empty: "暂无主机。添加后可全部巡检，或给数据源做 SSH 跳板。",
    filter: (r, q) => `${r.name} ${r.host} ${r.username} ${(r.tags || []).join(" ")}`.toLowerCase().includes(q),
    renderItems: (rows, el) => {
      el.innerHTML = rows.map((r) => {
        const level = hostLevel(r);
        const sum = hostSummaryOf(r);
        const checked = r.last_checked_at ? formatDateTime(r.last_checked_at) : "—";
        const load = sum.load1 != null ? String(sum.load1) : "—";
        const disk = sum.disk_max_pct != null ? `${sum.disk_max_pct}%` : "—";
        const mem = sum.memory_pct != null ? `${sum.memory_pct}%` : "—";
        const up = sum.uptime_human || "—";
        return `
        <div class="host-row level-${escapeHtml(level)}">
          <div class="col-host">
            <span class="status-dot ${escapeHtml(level)}" title="${escapeHtml(levelLabel(level))}"></span>
            <div class="host-id">
              <div class="host-name-line">
                <b title="${escapeHtml(r.name)}">${escapeHtml(r.name)}</b>
                ${r.enabled ? "" : '<span class="level-pill off">停用</span>'}
              </div>
              <code>${escapeHtml(r.username)}@${escapeHtml(r.host)}:${r.port}</code>
            </div>
          </div>
          <div class="col-load"><strong>${escapeHtml(load)}</strong></div>
          <div class="col-disk">
            <strong>${escapeHtml(disk)}</strong>
            ${metricBar(sum.disk_max_pct, level)}
          </div>
          <div class="col-mem">
            <strong>${escapeHtml(mem)}</strong>
            ${metricBar(sum.memory_pct, level)}
          </div>
          <div class="col-up"><span title="${escapeHtml(up)}">${escapeHtml(up)}</span></div>
          <div class="col-time"><span title="${escapeHtml(checked)}">${escapeHtml(checked)}</span></div>
          <div class="col-actions">
            <div class="host-actions">
              <button class="tiny" data-view-host="${escapeHtml(r.id)}" type="button">详情</button>
              <button class="tiny primary" data-probe-host="${escapeHtml(r.id)}" type="button">巡检</button>
              <button class="tiny" data-edit-host="${escapeHtml(r.id)}" type="button">编辑</button>
              <button class="tiny danger" data-del-host="${escapeHtml(r.id)}" type="button">删除</button>
            </div>
          </div>
        </div>`;
      }).join("");
    },
    bind: (el) => {
      el.querySelectorAll("[data-probe-host]").forEach((btn) => {
        btn.addEventListener("click", () => probeOneHost(btn.dataset.probeHost, btn));
      });
      el.querySelectorAll("[data-view-host]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const row = items.find((x) => x.id === btn.dataset.viewHost);
          if (!row) return;
          if (row.last_status && Object.keys(row.last_status).length) {
            openHostProbeDrawer(row.last_status, row);
          } else {
            probeOneHost(row.id, btn);
          }
        });
      });
      el.querySelectorAll("[data-edit-host]").forEach((btn) => {
        btn.addEventListener("click", () => {
          openHostDialog(items.find((x) => x.id === btn.dataset.editHost));
        });
      });
      el.querySelectorAll("[data-del-host]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!(await AWNotify.confirm({ danger: true, message: "删除该主机？" }))) return;
          await api(`/api/hosts/${btn.dataset.delHost}`, { method: "DELETE" });
          await loadHosts();
        });
      });
    },
  });

  const list = $("hosts-list");
  const shell = list?.closest(".list-shell");
  if (shell) {
    shell.classList.add("host-table-shell");
    if (!shell.querySelector(".host-table-head")) {
      const head = document.createElement("div");
      head.className = "host-table-head";
      head.setAttribute("aria-hidden", "true");
      head.innerHTML = `
        <span class="col-host">主机</span>
        <span class="col-load">负载</span>
        <span class="col-disk">磁盘</span>
        <span class="col-mem">内存</span>
        <span class="col-up">运行</span>
        <span class="col-time">上次巡检</span>
        <span class="col-actions">操作</span>`;
      shell.insertBefore(head, list);
    }
  }
}

function formatCount(n) {
  const v = Number(n) || 0;
  if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e7 ? 0 : 1)}M`;
  if (v >= 1e4) return v.toLocaleString("en-US");
  return String(v);
}

function aiBarPct(value, max) {
  if (!max) return 0;
  return Math.max(4, Math.round((Number(value) || 0) / max * 100));
}

function renderAiRow({ name, chips, barPct, tone }) {
  return `
    <div class="ai-row ${tone || ""}">
      <div class="ai-row-top">
        <b>${escapeHtml(name)}</b>
        <div class="ai-chips">${chips}</div>
      </div>
      <div class="ai-bar" aria-hidden="true"><i style="width:${barPct}%"></i></div>
    </div>`;
}

function aiChip(label, value, tone) {
  return `<span class="ai-chip ${tone || ""}">${escapeHtml(label)} <em>${formatCount(value)}</em></span>`;
}

async function loadAiMonitor() {
  if (!$("ai-totals")) return;
  const data = await api("/api/ai-monitor");
  const t = data.totals || {};
  const prompt = t.prompt_tokens || 0;
  const completion = t.completion_tokens || 0;
  const tokens = prompt + completion;
  const fails = t.tool_fail || 0;
  const toolCalls = t.tool_calls || 0;
  const failRate = toolCalls ? Math.round((fails / toolCalls) * 100) : 0;

  $("ai-totals").innerHTML = `
    <div class="ai-kpi">
      <span class="ai-kpi-label">模型调用</span>
      <b>${formatCount(t.llm_calls || 0)}</b>
      <small>LLM 请求次数</small>
    </div>
    <div class="ai-kpi">
      <span class="ai-kpi-label">Token</span>
      <b>${formatCount(tokens)}</b>
      <small>输入 ${formatCount(prompt)} · 输出 ${formatCount(completion)}</small>
    </div>
    <div class="ai-kpi">
      <span class="ai-kpi-label">工具调用</span>
      <b>${formatCount(toolCalls)}</b>
      <small>进程内累计</small>
    </div>
    <div class="ai-kpi ${fails ? "tone-danger" : "tone-ok"}">
      <span class="ai-kpi-label">工具失败</span>
      <b>${formatCount(fails)}</b>
      <small>${fails ? `失败率 ${failRate}%` : "全部成功"}</small>
    </div>
    <div class="ai-kpi">
      <span class="ai-kpi-label">助手回合</span>
      <b>${formatCount(t.agent_turns || 0)}</b>
      <small>Agent 轮次</small>
    </div>`;

  const agents = data.agents || [];
  const tools = data.tools || [];
  const recent = data.recent_by_agent || [];
  const maxTurns = Math.max(0, ...agents.map((a) => a.turns || 0));
  const maxCalls = Math.max(0, ...tools.map((a) => a.calls || 0));
  const maxRecent = Math.max(0, ...recent.map((a) => (a.completed || 0) + (a.failed || 0) + (a.running || 0)));

  if ($("ai-agents-count")) $("ai-agents-count").textContent = agents.length ? `${agents.length}` : "";
  if ($("ai-tools-count")) $("ai-tools-count").textContent = tools.length ? `${tools.length}` : "";
  if ($("ai-recent-count")) $("ai-recent-count").textContent = recent.length ? `${recent.length}` : "";

  $("ai-agents").innerHTML = agents.map((a) => renderAiRow({
    name: a.name,
    tone: (a.tool_fail || 0) > 0 ? "has-fail" : "",
    barPct: aiBarPct(a.turns || 0, maxTurns),
    chips: [
      aiChip("回合", a.turns || 0),
      aiChip("工具", a.tool_calls || 0),
      aiChip("失败", a.tool_fail || 0, (a.tool_fail || 0) > 0 ? "bad" : "ok"),
    ].join(""),
  })).join("") || '<div class="empty">暂无助手用量</div>';

  $("ai-tools").innerHTML = tools.map((a) => renderAiRow({
    name: a.name,
    tone: (a.fail || 0) > 0 ? "has-fail" : "",
    barPct: aiBarPct(a.calls || 0, maxCalls),
    chips: [
      aiChip("调用", a.calls || 0),
      aiChip("失败", a.fail || 0, (a.fail || 0) > 0 ? "bad" : "ok"),
    ].join(""),
  })).join("") || '<div class="empty">暂无工具用量</div>';

  $("ai-recent").innerHTML = recent.map((a) => {
    const total = (a.completed || 0) + (a.failed || 0) + (a.running || 0);
    return renderAiRow({
      name: a.name,
      tone: (a.failed || 0) > 0 ? "has-fail" : ((a.running || 0) > 0 ? "is-running" : ""),
      barPct: aiBarPct(total, maxRecent),
      chips: [
        aiChip("完成", a.completed || 0, "ok"),
        aiChip("失败", a.failed || 0, (a.failed || 0) > 0 ? "bad" : ""),
        aiChip("进行中", a.running || 0, (a.running || 0) > 0 ? "run" : ""),
      ].join(""),
    });
  }).join("") || '<div class="empty">暂无近期任务</div>';
}

function openUserDialog(user) {
  if (!user) return;
  $("user-dialog-title").textContent = "编辑用户";
  $("edit-user-id").value = user.id || "";
  $("edit-username").value = user.username || "";
  $("edit-user-role").value = user.role || "operator";
  $("edit-user-password").value = "";
  $("edit-user-enabled").checked = !!user.enabled;
  $("user-dialog").showModal();
}

async function loadUsers() {
  const list = $("users-list");
  if (!list || !window.AWPagedList) return;
  try {
    const users = await api("/api/users");
    $("users-panel")?.classList.remove("hidden");
    window.AWPagedList.set("users-list", users, {
      placeholder: "检索用户…",
      empty: "暂无用户",
      filter: (u, q) => `${u.username || ""} ${u.role || ""} ${u.enabled ? "启用" : "停用"}`.toLowerCase().includes(q),
      renderItems: (rows, el) => {
        el.innerHTML = rows.map((u) => {
          const self = currentUser && (currentUser.id === u.id || currentUser.username === u.username);
          const mark = String(u.username || "U").slice(0, 1).toUpperCase();
          const role = String(u.role || "operator");
          const roleHint = role === "admin" ? "全部管理权限" : role === "viewer" ? "只读查看" : "可执行任务与运维";
          return `
          <div class="rich-item" style="--item-accent:${role === "admin" ? "#9d174d" : "#0f766e"}">
            <div class="rich-item-top">
              <div class="rich-item-main">
                ${richAvatar(mark, role === "admin" ? "#9d174d" : "#0f766e", role === "admin" ? "#fce7f3" : "#e6f4f2")}
                <div class="rich-body">
                  <div class="rich-title-row">
                    <b>${escapeHtml(u.username)}</b>
                    ${self ? statusPill("info", "当前") : ""}
                    <span class="role-pill ${escapeHtml(role)}">${escapeHtml(role)}</span>
                    ${u.enabled ? statusPill("ok", "启用") : statusPill("muted", "停用")}
                  </div>
                  <span class="rich-desc">${escapeHtml(roleHint)}</span>
                </div>
              </div>
              <div class="rich-actions manage-actions">
                <button class="ghost tiny" data-edit-user="${escapeHtml(u.id)}">编辑</button>
                <button class="ghost tiny danger" data-del-user="${escapeHtml(u.id)}" ${self ? "disabled title=\"不能删除当前登录用户\"" : ""}>删除</button>
              </div>
            </div>
            <div class="rich-details">
              ${richDetail("角色", role)}
              ${richDetail("状态", u.enabled ? "启用" : "停用")}
              ${richDetail("身份", self ? "当前登录用户" : "其他账号")}
              ${richDetail("用户 ID", shortText(u.id, 36), { mono: true })}
            </div>
          </div>`;
        }).join("");
      },
      bind: (el) => {
        el.querySelectorAll("[data-edit-user]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const user = users.find((u) => u.id === btn.dataset.editUser);
            openUserDialog(user);
          });
        });
        el.querySelectorAll("[data-del-user]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            if (btn.disabled) return;
            if (!(await AWNotify.confirm({
              danger: true,
              title: "删除用户",
              message: "删除该用户？此操作不可恢复。",
            }))) return;
            try {
              await api(`/api/users/${btn.dataset.delUser}`, { method: "DELETE" });
              await loadUsers();
            } catch (e) {
              alert(e.message);
            }
          });
        });
      },
    });
  } catch {
    list.innerHTML = '<div class="empty">仅管理员可查看用户列表</div>';
  }
}

async function refreshMe() {
  try {
    currentUser = await api("/api/auth/me");
    const label = `${currentUser.username} · ${currentUser.role}`;
    $("current-user").textContent = label;
    $("logout-btn").hidden = currentUser.auth_type !== "session";
    $("connection-state").textContent = "服务在线";
  } catch {
    currentUser = null;
    $("current-user").textContent = "未登录";
    $("logout-btn").hidden = true;
  }
}

$("api-token-input").value = localStorage.getItem("aw_api_token") || "";

const ONBOARDING_STEPS = [
  {
    title: "访问凭证",
    html: "确认设置页已保存 <b>API Token</b>（与 .env 中 API_TOKEN 一致）。本机开发也可用账号密码登录。",
  },
  {
    title: "配置模型",
    html: "在「模型与账号」添加兼容 OpenAI 的模型端点。未配置时只能演示模式。",
    action: () => switchView("settings"),
  },
  {
    title: "安装能力包",
    html: "可一键安装内置 Packs（web-ship / data-query / infra-watch / doc-write / code-review 等）。",
    action: async () => {
      await api("/api/packs/bootstrap", { method: "POST" });
      alert("已触发能力包 bootstrap");
    },
  },
  {
    title: "登记本地仓库（可选）",
    html: "到「知识与记忆 → 本地仓库」登记本机项目路径。创建任务时选择该仓库，助手即可直接改真实代码（默认禁止 push）。",
    action: () => {
      switchView("memory");
      document.querySelector('.memory-tabs .tab[data-memory="repos"]')?.click();
    },
  },
  {
    title: "数据源或主机（可选）",
    html: "到「知识与记忆 → 数据源」添加只读库，或「运维监控 → 主机」登记 SSH 巡检。也可稍后配置。",
    action: () => switchView("memory"),
  },
];
let onboardingIdx = 0;

function renderOnboarding() {
  const step = ONBOARDING_STEPS[onboardingIdx];
  if ($("onboarding-step-label")) {
    $("onboarding-step-label").textContent = `步骤 ${onboardingIdx + 1} / ${ONBOARDING_STEPS.length} · ${step.title}`;
  }
  if ($("onboarding-body")) $("onboarding-body").innerHTML = step.html;
  if ($("onboarding-prev")) $("onboarding-prev").disabled = onboardingIdx === 0;
  if ($("onboarding-next")) {
    $("onboarding-next").textContent =
      onboardingIdx >= ONBOARDING_STEPS.length - 1 ? "完成" : "下一步";
  }
}

async function openOnboarding(force = false) {
  if (!force && localStorage.getItem("aw_onboarding_done") === "1") return;
  onboardingIdx = 0;
  renderOnboarding();
  $("onboarding-dialog")?.showModal?.();
}

$("onboarding-btn")?.addEventListener("click", () => openOnboarding(true));
$("onboarding-skip")?.addEventListener("click", () => {
  localStorage.setItem("aw_onboarding_done", "1");
  $("onboarding-dialog")?.close?.();
});
$("onboarding-prev")?.addEventListener("click", () => {
  onboardingIdx = Math.max(0, onboardingIdx - 1);
  renderOnboarding();
});
$("onboarding-next")?.addEventListener("click", async () => {
  const step = ONBOARDING_STEPS[onboardingIdx];
  try {
    if (step.action) await step.action();
  } catch (e) {
    alert(e.message || String(e));
    return;
  }
  if (onboardingIdx >= ONBOARDING_STEPS.length - 1) {
    localStorage.setItem("aw_onboarding_done", "1");
    $("onboarding-dialog")?.close?.();
    return;
  }
  onboardingIdx += 1;
  renderOnboarding();
});

$("export-me-btn")?.addEventListener("click", async () => {
  try {
    const data = await api("/api/users/me/export");
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `agent-workspace-export-${Date.now()}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  } catch (e) {
    alert(e.message || String(e));
  }
});
$("reencrypt-secrets-btn")?.addEventListener("click", async () => {
  if (!(await AWNotify.confirm({ message: "使用当前 SECRET_KEY 重加密模型与连接器密钥？" }))) return;
  try {
    const r = await api("/api/admin/reencrypt-secrets", { method: "POST" });
    if ($("ops-compliance-out")) {
      $("ops-compliance-out").textContent = JSON.stringify(r, null, 2);
    }
  } catch (e) {
    alert(e.message || String(e));
  }
});
$("approval-matrix-btn")?.addEventListener("click", async () => {
  try {
    const r = await api("/api/approval-matrix");
    if ($("ops-compliance-out")) {
      $("ops-compliance-out").textContent = JSON.stringify(r, null, 2);
    }
  } catch (e) {
    alert(e.message || String(e));
  }
});

$("save-api-token").addEventListener("click", async () => {
  setApiToken($("api-token-input").value.trim());
  const tokenPill = $("token-presence-pill");
  if (tokenPill) {
    const hasToken = !!(localStorage.getItem("aw_api_token") || "").trim();
    tokenPill.className = `status-pill ${hasToken ? "ok" : "muted"}`;
    tokenPill.textContent = hasToken ? "本机已保存" : "未保存";
  }
  try {
    await refreshMe();
    await loadSettingsInfo();
    await loadCatalog();
    await loadTasks();
    showLogin(false);
    switchView("run");
    alert("服务 Token 已保存");
  } catch (error) {
    alert("已保存，但请求失败：" + error.message);
  }
});

$("login-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const err = $("login-error");
  if (err) { err.hidden = true; err.textContent = ""; }
  try {
    const data = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: $("login-username").value.trim(),
        password: $("login-password").value
      })
    }).then(async (r) => {
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(body.detail || "登录失败");
      return body;
    });
    setSessionToken(data.token);
    $("login-password").value = "";
    showLogin(false);
    await refreshMe();
    await loadSettingsInfo();
    await loadCatalog();
    await loadTasks();
    switchView("run");
  } catch (e) {
    if (err) {
      err.hidden = false;
      err.textContent = e.message;
    } else {
      alert(e.message);
    }
  }
});

$("logout-btn")?.addEventListener("click", async () => {
  try { await api("/api/auth/logout", { method: "POST" }); } catch {}
  clearAuth();
  currentUser = null;
  showLogin(true);
  $("current-user").textContent = "未登录";
  $("logout-btn").hidden = true;
});

$("refresh-approvals")?.addEventListener("click", () => loadApprovals().catch(console.error));
$("refresh-memory")?.addEventListener("click", () => loadMemory().catch(console.error));
$("memory-search-btn")?.addEventListener("click", () => loadMemory().catch(console.error));
$("memory-probe-btn")?.addEventListener("click", () => loadMemoryStatus().catch(console.error));
$("memory-reindex-btn")?.addEventListener("click", async () => {
  if (!(await AWNotify.confirm({
    message: "按当前 EMBEDDING_* 配置重算全部记忆向量？切换真实 embedding 后建议执行一次。",
  }))) return;
  const btn = $("memory-reindex-btn");
  if (btn) btn.disabled = true;
  try {
    const result = await api("/api/memory/reindex", {
      method: "POST",
      body: JSON.stringify({ strict: true }),
    });
    alert(`重算完成：更新 ${result.updated}/${result.total}` +
      (result.failed ? `，失败 ${result.failed}` : "") +
      (result.provider_used ? `（${result.provider_used}）` : ""));
    await loadMemory();
  } catch (e) {
    alert(e.message || String(e));
  } finally {
    if (btn) btn.disabled = false;
  }
});
$("memory-add-btn")?.addEventListener("click", async () => {
  const title = $("memory-title").value.trim();
  const summary = $("memory-summary").value.trim();
  const tags = ($("memory-tags")?.value || "")
    .split(/[,，]/)
    .map((t) => t.trim())
    .filter(Boolean);
  if (!title || !summary) return alert("请填写标题和摘要");
  try {
    await api("/api/memory", { method: "POST", body: JSON.stringify({ title, summary, tags }) });
    $("memory-title").value = "";
    $("memory-summary").value = "";
    if ($("memory-tags")) $("memory-tags").value = "";
    await loadMemory();
  } catch (e) {
    alert(e.message);
  }
});
$("refresh-evals")?.addEventListener("click", () => loadEvals().catch(console.error));
$("run-evals-btn")?.addEventListener("click", async () => {
  $("run-evals-btn").disabled = true;
  $("eval-summary").innerHTML = '<div class="dash-alert warn">评测运行中…</div>';
  try {
    const result = await api("/api/evals/run", { method: "POST" });
    $("eval-summary").innerHTML = `<div class="dash-alert ${result.ok ? "ok" : "warn"}">结果：${result.passed}/${result.total} 通过</div>`;
    $("evals-list").innerHTML = (result.results || []).map((r) => `
      <div class="rich-item" style="--item-accent:${r.ok ? "#0f766e" : "#b91c1c"}">
        <div class="rich-item-top">
          <div class="rich-item-main">
            ${richAvatar(r.ok ? "通" : "败", r.ok ? "#0f766e" : "#b91c1c", r.ok ? "#e6f4f2" : "#fbebeb")}
            <div class="rich-body">
              <div class="rich-title-row">
                <b>${escapeHtml(r.id || r.name || "")}</b>
                ${statusPill(r.ok ? "ok" : "bad", r.ok ? "PASS" : "FAIL")}
              </div>
              <span class="rich-desc">${escapeHtml(r.error || ((r.artifacts || []).join(", ") || "无产物"))}</span>
            </div>
          </div>
        </div>
        <div class="rich-details">
          ${richDetail("产物", (r.artifacts || []).join(", ") || "无")}
          ${richDetail("耗时", r.duration_ms != null ? `${r.duration_ms} ms` : "—")}
        </div>
      </div>`).join("") || richEmpty("无结果", "本次评测没有返回用例结果。");
  } catch (e) {
    $("eval-summary").innerHTML = `<div class="dash-alert error">${escapeHtml(e.message)}</div>`;
  } finally {
    $("run-evals-btn").disabled = false;
  }
});

$("comment-send")?.addEventListener("click", async () => {
  if (!activeTaskId) return;
  const body = $("comment-input").value.trim();
  if (!body) return;
  try {
    await api(`/api/tasks/${activeTaskId}/comments`, {
      method: "POST",
      body: JSON.stringify({ body })
    });
    $("comment-input").value = "";
    await loadComments(activeTaskId);
  } catch (e) {
    alert(e.message);
  }
});

$("share-task-btn")?.addEventListener("click", async () => {
  if (!activeTaskId) return;
  try {
    const data = await api(`/api/tasks/${activeTaskId}/share`, {
      method: "POST",
      body: JSON.stringify({ days: 7 })
    });
    const url = location.origin + (data.url || `/share.html?token=${data.token}`);
    $("share-link-box").hidden = false;
    $("share-link-box").innerHTML = `分享链接（7 天有效）：<a href="${escapeHtml(url)}" target="_blank" rel="noopener">${escapeHtml(url)}</a>`;
  } catch (e) {
    alert(e.message);
  }
});

$("user-create-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/users", {
      method: "POST",
      body: JSON.stringify({
        username: $("new-username").value.trim(),
        password: $("new-user-password").value,
        role: $("new-user-role").value
      })
    });
    $("new-username").value = "";
    $("new-user-password").value = "";
    await loadUsers();
  } catch (e) {
    alert(e.message);
  }
});

$("user-form")?.addEventListener("submit", async (event) => {
  if (event.submitter?.value === "cancel") return;
  event.preventDefault();
  const id = $("edit-user-id").value;
  if (!id) return;
  const payload = {
    role: $("edit-user-role").value,
    enabled: $("edit-user-enabled").checked
  };
  const password = $("edit-user-password").value;
  if (password) payload.password = password;
  try {
    await api(`/api/users/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
    $("user-dialog").close();
    await loadUsers();
    await refreshMe();
  } catch (e) {
    alert(e.message);
  }
});

function saveConversationDraft() {
  sessionStorage.setItem("aw_draft_" + (activeTaskId || "new"), $("chat-input").value);
}

// The composer and header belong to the workspace, never to an individual run.
const workspace = document.querySelector(".workspace-col");
const workspaceHeader = $("session-panel").querySelector(":scope > .col-head");
workspaceHeader.classList.add("workspace-header");
const headerTitle = workspaceHeader.firstElementChild;
const titleWrap = document.createElement("div");
titleWrap.className = "header-title";
const sidebarToggle = document.createElement("button");
sidebarToggle.id = "sidebar-toggle";
sidebarToggle.type = "button";
sidebarToggle.setAttribute("aria-label", "展开或收起会话侧栏");
sidebarToggle.textContent = "☰";
headerTitle.before(titleWrap);
titleWrap.append(sidebarToggle, headerTitle);
workspace.prepend(workspaceHeader);
$("active-meta").textContent = "WORKSPACE / 与想法一起前进";
const composerZone = document.createElement("div");
composerZone.className = "composer-zone";
const composerInner = document.createElement("div");
composerInner.className = "composer-zone-inner";
composerInner.append($("session-panel").querySelector(".action-dock"), $("chat-state"), $("chat-composer"));
composerZone.append(composerInner);
workspace.append(composerZone);
$("sidebar-history").append($("task-rail"));
$("tab-artifacts").after($("session-panel").querySelector(".collab-box"));
const jumpLatest = document.createElement("button");
jumpLatest.id = "jump-latest";
jumpLatest.className = "jump-latest hidden";
jumpLatest.type = "button";
jumpLatest.setAttribute("aria-label", "回到最新消息");
jumpLatest.textContent = "↓";
jumpLatest.addEventListener("click", () => WorkspaceChat.latest());
$("session-panel").append(jumpLatest);
$("chat-messages").addEventListener("scroll", () => {
  const box = $("chat-messages");
  jumpLatest.classList.toggle("hidden", box.scrollHeight-box.scrollTop-box.clientHeight < 100);
  if (activeTaskId) saveScrollPosition(activeTaskId);
});
const sidebarMedia = matchMedia("(max-width:760px)");
const sidebarBackdrop = document.createElement("button");
sidebarBackdrop.type = "button";
sidebarBackdrop.className = "sidebar-backdrop";
sidebarBackdrop.setAttribute("aria-label", "关闭会话侧栏");
document.body.append(sidebarBackdrop);
function updateSidebarAccessibility() {
  const closed = sidebarMedia.matches && !document.body.classList.contains("sidebar-open");
  document.querySelector(".rail").toggleAttribute("inert", closed);
  sidebarToggle.setAttribute("aria-expanded", String(!closed && !document.body.classList.contains("sidebar-collapsed")));
}
sidebarMedia.addEventListener("change", updateSidebarAccessibility);
sidebarBackdrop.addEventListener("click", () => {
  document.body.classList.remove("sidebar-open"); updateSidebarAccessibility(); sidebarToggle.focus();
});
sidebarToggle.addEventListener("click", () => {
  document.body.classList.toggle(matchMedia("(max-width:760px)").matches ? "sidebar-open" : "sidebar-collapsed");
  updateSidebarAccessibility();
});
document.querySelectorAll(".manage-stage .manage-wrap > .col-head").forEach(head => {
  const trigger = document.createElement("button");
  trigger.className = "management-toggle";
  trigger.type = "button";
  trigger.setAttribute("aria-label", "展开会话导航");
  trigger.textContent = "☰";
  trigger.addEventListener("click", () => sidebarToggle.click());
  head.prepend(trigger);
});
$("sidebar-new").addEventListener("click", () => {
  switchView("run"); showWelcome(); document.body.classList.remove("sidebar-open"); $("chat-input").focus();
  updateSidebarAccessibility();
});
$("sidebar-refresh").addEventListener("click", () => loadTasks().catch(error => WorkspaceChat.state(error.message)));
$("history-search").addEventListener("input", renderTaskRail);
$("chat-input").addEventListener("input", () => {
  saveConversationDraft();
  $("chat-input").style.height = "auto";
  $("chat-input").style.height = Math.min(150, $("chat-input").scrollHeight) + "px";
});
$("composer-stop").addEventListener("click", () => $("stop-btn").click());
document.addEventListener("workspace-preview", async event => {
  $("view-run").classList.add("files-open");
  $("toggle-files").setAttribute("aria-expanded", "true");
  switchDeliveryTab("artifacts");
  await previewArtifact(event.detail.id, event.detail.name);
});
async function downloadDeliverables(id = null, name = "deliverables.zip") {
  if (!activeTaskId) return;
  const button = $("download-zip");
  button.disabled = true;
  try {
    WorkspaceChat.state("正在准备下载…");
    const url = id ? `/api/tasks/artifacts/${encodeURIComponent(id)}/download` : `/api/tasks/${encodeURIComponent(activeTaskId)}/artifacts/download`;
    const response = await fetch(url, {headers:{Authorization:`Bearer ${getApiToken()}`}});
    if (!response.ok) { const error=await response.json().catch(()=>({})); throw new Error(error.detail || "下载失败，请重试"); }
    const blob = await response.blob(), objectUrl=URL.createObjectURL(blob);
    const link=document.createElement("a");link.href=objectUrl;link.download=name.split("/").pop();
    document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(objectUrl),60000);
    WorkspaceChat.state("已开始下载 ZIP，原目录结构已保留。");
  } catch(error) {WorkspaceChat.state(error.message);}
  finally {button.disabled=false;}
}
$("download-zip").addEventListener("click",()=>downloadDeliverables());
document.addEventListener("workspace-download",event=>downloadDeliverables(event.detail?.id,event.detail?.name));
document.addEventListener("workspace-approve", async event => {
  try { await api(`/api/tasks/approvals/${encodeURIComponent(event.detail.id)}/decide?approve=${event.detail.approve}`, {method:"POST"}); }
  catch (error) { WorkspaceChat.state(error.message); }
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    document.body.classList.remove("sidebar-open");
    updateSidebarAccessibility();
    $("view-run").classList.remove("files-open");
  }
});
$("chat-input").value = sessionStorage.getItem("aw_draft_new") || "";
updateSidebarAccessibility();
renderTemplates();

function formatAttachSize(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function fileExtLabel(name) {
  const ext = String(name || "").split(".").pop() || "file";
  if (ext.length <= 4) return ext;
  return ext.slice(0, 3) + "…";
}

function revokePreviewUrl(item) {
  if (item?.previewUrl && String(item.previewUrl).startsWith("blob:")) {
    try { URL.revokeObjectURL(item.previewUrl); } catch {}
  }
}

function clearPendingAttachments() {
  pendingAttachments.forEach(revokePreviewUrl);
  pendingAttachments = [];
  if ($("chat-images")) $("chat-images").value = "";
  renderComposerAttachments();
}

function renderComposerAttachments() {
  const box = $("composer-attachments");
  if (!box) return;
  if (!pendingAttachments.length) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  box.hidden = false;
  box.innerHTML = pendingAttachments.map((item, index) => {
    const name = escapeHtml(item.name || (item.kind === "image" ? "图片" : "文件"));
    const uploading = item.uploading ? " is-uploading" : "";
    const remove = `<button type="button" class="composer-attach-remove" data-attach-index="${index}" aria-label="移除 ${name}">×</button>`;
    if (item.kind === "image") {
      const src = escapeHtml(item.previewUrl || item.url || "");
      return `<div class="composer-attach-card is-image${uploading}" title="${name}">${src ? `<img src="${src}" alt="${name}">` : `<div class="composer-attach-ext">IMG</div>`}${remove}</div>`;
    }
    const ext = escapeHtml(fileExtLabel(item.name));
    const size = escapeHtml(item.uploading ? "上传中…" : formatAttachSize(item.size));
    return `<div class="composer-attach-card is-file${uploading}" title="${name}"><span class="composer-attach-ext">${ext}</span><div class="composer-attach-meta"><strong>${name}</strong><small>${size}</small></div>${remove}</div>`;
  }).join("");
}

function pendingAttachmentPayload() {
  const ready = pendingAttachments.filter((a) => !a.uploading);
  const image_urls = ready.filter((a) => a.kind === "image" && a.url).map((a) => a.url).slice(0, 5);
  const files = ready
    .filter((a) => a.kind !== "image")
    .slice(0, 5)
    .map((a) => ({ name: a.name || "file", text: a.text || "", kind: a.kind || "text", url: a.url || "" }));
  return { image_urls, files };
}

function attachmentSummary(attachments) {
  const list = attachments || pendingAttachments;
  const images = list.filter((a) => a.kind === "image").length;
  const files = list.length - images;
  const bits = [];
  if (images) bits.push(`${images} 张图`);
  if (files) bits.push(`${files} 个文件`);
  return bits.join(" · ");
}

function displayContentForSend(content, attachments) {
  if (content) return content;
  const note = attachmentSummary(attachments);
  return note ? `请分析这些附件（${note}）。` : "请分析这些附件。";
}

$("chat-composer").addEventListener("submit", async event => {
  event.preventDefault();
  const content = $("chat-input").value.trim(), taskId = activeTaskId;
  const attachments = pendingAttachments.slice();
  if (!content && !attachments.length) return;
  if (attachmentsUploading) {
    WorkspaceChat.state("附件还在上传，请稍候再发送");
    return;
  }
  const { image_urls, files } = pendingAttachmentPayload();
  const sendText = content || (image_urls.length ? "请分析这些图片。" : "请分析这些附件。");
  const shown = displayContentForSend(content, attachments);
  $("chat-send").disabled = true;
  try {
    let openedId = taskId;
    if (!taskId) {
      if (runtimeSettings && runtimeSettings.executor_mode !== "demo" && !runtimeSettings.has_model) {
        switchView("settings"); throw new Error("请先配置可用模型，再开始对话。");
      }
      const lines = sendText.split("\n");
      const title = lines[0].slice(0, 70);
      const description = lines.slice(1).join("\n").trim();
      const repoId = ($("chat-repo")?.value || "") || null;
      let agent = $("goal-agent").value;
      const mode = $("chat-mode").value;
      if (mode === "auto") {
        try {
          const suggested = await api(`/api/agents/suggest?text=${encodeURIComponent(sendText)}&repo_id=${encodeURIComponent(repoId || "")}`);
          if (suggested?.agent) agent = suggested.agent;
        } catch { /* keep manual agent */ }
      }
      const task = await api("/api/tasks", {method:"POST", body:JSON.stringify({name:title,
        description, execution_mode: mode,
        repo_id: repoId,
        agent,
        image_urls, files})});
      openedId = task.id;
      clearPendingAttachments();
      $("chat-input").value = "";
      sessionStorage.removeItem("aw_draft_new");
      if ($("hitl-box")) $("hitl-box").hidden = true;
      await loadTasks();
      await openTask(openedId);
    } else {
      // Follow-up: keep the live stream; do not full-reset (that reordered bubbles).
      const sentAt = new Date().toISOString();
      const localId = "local-user-" + Date.now();
      WorkspaceChat.appendUser({ id: localId, content: shown, created_at: sentAt, attachments });
      clearPendingAttachments();
      $("chat-input").value = "";
      sessionStorage.removeItem("aw_draft_" + taskId);
      if ($("hitl-box")) $("hitl-box").hidden = true;
      const posted = await api(`/api/tasks/${encodeURIComponent(taskId)}/messages`, {
        method: "POST",
        body: JSON.stringify({ content: sendText, execution_mode: $("chat-mode").value, image_urls, files })
      });
      if (posted?.id) WorkspaceChat.markServerUser?.(localId, posted.id);
      await loadTasks();
      if (activeTaskId === taskId) {
        const detail = await api(`/api/tasks/${encodeURIComponent(taskId)}`);
        if (activeTaskId === taskId) {
          WorkspaceChat.update(detail);
          WorkspaceChat.state(statusText[detail.status] || detail.status);
          $("active-meta").textContent = `${agentLabel(detail.agent)} · ${statusText[detail.status] || detail.status}`;
          updateActionButtons(detail.status);
          if (!eventSource && !["completed", "failed", "cancelled", "timed_out"].includes(detail.status)) {
            connectTaskStream(taskId, Math.max(0, ...renderedSeq, WorkspaceChat.lastEventSeq?.() || 0), detail);
          }
        }
      }
    }
  } catch (error) { WorkspaceChat.state(error.message); }
  finally { $("chat-send").disabled = false; $("chat-input").focus(); }
});
$("chat-input").addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!$("chat-send").disabled) $("chat-composer").requestSubmit();
  }
});
$("toggle-files").addEventListener("click", () => {
  const open = $("view-run").classList.toggle("files-open");
  $("toggle-files").setAttribute("aria-expanded", String(open));
});
$("close-files").addEventListener("click", () => {
  $("view-run").classList.remove("files-open");
  $("toggle-files").setAttribute("aria-expanded", "false");
});

let pendingAttachments = [];
let attachmentsUploading = false;

$("composer-attachments")?.addEventListener("click", (event) => {
  const btn = event.target.closest("[data-attach-index]");
  if (!btn) return;
  const index = Number(btn.dataset.attachIndex);
  if (!Number.isInteger(index) || index < 0 || index >= pendingAttachments.length) return;
  revokePreviewUrl(pendingAttachments[index]);
  pendingAttachments.splice(index, 1);
  renderComposerAttachments();
});

$("chat-images")?.addEventListener("change", async () => {
  const picked = Array.from($("chat-images").files || []);
  if (!picked.length) return;
  const room = Math.max(0, 8 - pendingAttachments.length);
  const files = picked.slice(0, room);
  if (!files.length) {
    $("chat-images").value = "";
    WorkspaceChat.state("最多附带 8 个文件");
    return;
  }
  const batchId = `up-${Date.now()}`;
  const placeholders = files.map((file, i) => {
    const isImage = (file.type || "").startsWith("image/") || /\.(png|jpe?g|gif|webp|bmp)$/i.test(file.name);
    return {
      localId: `${batchId}-${i}`,
      kind: isImage ? "image" : "file",
      name: file.name,
      size: file.size,
      uploading: true,
      previewUrl: isImage ? URL.createObjectURL(file) : "",
    };
  });
  pendingAttachments = pendingAttachments.concat(placeholders);
  renderComposerAttachments();
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  attachmentsUploading = true;
  try {
    const token = getApiToken();
    const resp = await fetch("/api/uploads/attachments", {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: fd
    });
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const detail = body.detail;
      throw new Error(typeof detail === "string" ? detail : (detail?.[0]?.msg || "附件上传失败"));
    }
    const uploaded = body.attachments || [];
    pendingAttachments = pendingAttachments.flatMap((item) => {
      if (!String(item.localId || "").startsWith(batchId)) return [item];
      const next = uploaded.shift();
      if (!next) {
        revokePreviewUrl(item);
        return [];
      }
      return [{
        ...next,
        previewUrl: item.previewUrl || "",
        uploading: false,
      }];
    });
    renderComposerAttachments();
  } catch (e) {
    pendingAttachments = pendingAttachments.filter((item) => {
      if (!String(item.localId || "").startsWith(batchId)) return true;
      revokePreviewUrl(item);
      return false;
    });
    renderComposerAttachments();
    alert(e.message);
  } finally {
    attachmentsUploading = false;
    if ($("chat-images")) $("chat-images").value = "";
  }
});

(async function boot() {
  try {
    if (window.AWAuth) {
      window.AWAuth.consumeOidcHash();
      window.AWAuth.refreshOidcButton().catch(() => {});
    }
    if (!getApiToken()) {
      showLogin(true);
      $("connection-state").textContent = "请先登录";
      return;
    }
    try {
      await refreshMe();
      showLogin(false);
    } catch {
      clearAuth();
      if (!localStorage.getItem("aw_api_token")) {
        showLogin(true);
        $("connection-state").textContent = "请先登录";
        return;
      }
    }
    await loadSettingsInfo();
    await loadCatalog();
    await loadLocalRepos().catch(() => {});
    await loadTasks();
    switchView("run");
    if (!$("welcome-panel").classList.contains("hidden")) {
      document.querySelector(".workspace-col")?.classList.add("welcome-mode");
    }
    renderTemplates();
    refreshApprovalBadge().catch(() => {});
    if (runtimeSettings && (!runtimeSettings.has_model || !localStorage.getItem("aw_onboarding_done"))) {
      openOnboarding(false).catch(() => {});
    }
    setInterval(() => {
      if (document.visibilityState !== "visible") return;
      refreshApprovalBadge().catch(() => {});
      const ops = $("view-ops");
      if (ops && !ops.classList.contains("hidden")) {
        loadDashboard().catch(() => {});
        loadAiMonitor().catch(() => {});
        loadTasks().catch(() => {});
      }
    }, 30000);
  } catch (error) {
    $("connection-state").textContent = "服务离线或未授权";
    showLogin(true);
    console.error(error);
  }
})();
