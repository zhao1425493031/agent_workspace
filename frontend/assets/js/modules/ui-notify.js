/** In-app toast + confirm/alert overlays. Replaces window.alert / confirm. */
(function (global) {
  const ROOT_ID = "aw-notify-root";
  const TOAST_ID = "aw-toast-stack";

  function ensureDom() {
    let root = document.getElementById(ROOT_ID);
    if (!root) {
      root = document.createElement("div");
      root.id = ROOT_ID;
      root.className = "aw-notify-root";
      root.innerHTML = `
        <div id="${TOAST_ID}" class="aw-toast-stack" aria-live="polite"></div>
        <div class="aw-modal" id="aw-modal" hidden>
          <div class="aw-modal-backdrop" data-aw-modal-dismiss></div>
          <div class="aw-modal-card" role="dialog" aria-modal="true" aria-labelledby="aw-modal-title">
            <div class="aw-modal-icon" id="aw-modal-icon" aria-hidden="true"></div>
            <div class="aw-modal-body">
              <h3 id="aw-modal-title" class="aw-modal-title"></h3>
              <p id="aw-modal-message" class="aw-modal-message"></p>
            </div>
            <div class="aw-modal-actions" id="aw-modal-actions"></div>
          </div>
        </div>`;
      document.body.appendChild(root);
    }
    return root;
  }

  function inferType(text, explicit) {
    if (explicit) return explicit;
    const t = String(text || "");
    if (/失败|错误|无法|拒绝|异常|禁止/.test(t)) return "error";
    if (/成功|已保存|完成|连接成功/.test(t)) return "ok";
    if (/请先|请填写|提示|尚未|注意|警告/.test(t)) return "warn";
    return "info";
  }

  function iconFor(type) {
    if (type === "ok") return "✓";
    if (type === "error") return "!";
    if (type === "warn") return "!";
    if (type === "danger") return "!";
    return "i";
  }

  function titleFor(type, custom) {
    if (custom) return custom;
    if (type === "ok") return "成功";
    if (type === "error") return "出错了";
    if (type === "warn") return "提示";
    if (type === "danger") return "请确认";
    return "提示";
  }

  function toast(opts) {
    ensureDom();
    const o = typeof opts === "string" ? { message: opts } : (opts || {});
    const message = String(o.message ?? o.text ?? "");
    if (!message) return;
    const type = inferType(message, o.type);
    const stack = document.getElementById(TOAST_ID);
    const el = document.createElement("div");
    el.className = `aw-toast aw-toast-${type}`;
    el.innerHTML = `
      <span class="aw-toast-icon">${iconFor(type)}</span>
      <div class="aw-toast-copy">
        ${o.title ? `<strong>${escapeHtml(o.title)}</strong>` : ""}
        <span>${escapeHtml(message)}</span>
      </div>
      <button type="button" class="aw-toast-close" aria-label="关闭">×</button>`;
    const remove = () => {
      el.classList.add("out");
      setTimeout(() => el.remove(), 220);
    };
    el.querySelector(".aw-toast-close").addEventListener("click", remove);
    stack.appendChild(el);
    requestAnimationFrame(() => el.classList.add("in"));
    const ms = o.duration != null ? o.duration : (type === "error" ? 5200 : 3400);
    if (ms > 0) setTimeout(remove, ms);
  }

  let modalBusy = null;

  function closeModal(result) {
    const modal = document.getElementById("aw-modal");
    if (!modal) return;
    modal.classList.remove("open");
    modal.hidden = true;
    const resolve = modalBusy;
    modalBusy = null;
    if (resolve) resolve(result);
  }

  function showModal({ title, message, type, confirmLabel, cancelLabel, danger, mode }) {
    ensureDom();
    const modal = document.getElementById("aw-modal");
    const t = danger ? "danger" : inferType(message, type);
    document.getElementById("aw-modal-icon").dataset.type = t;
    document.getElementById("aw-modal-icon").textContent = iconFor(t);
    document.getElementById("aw-modal-title").textContent = titleFor(t, title);
    const msgEl = document.getElementById("aw-modal-message");
    msgEl.textContent = String(message || "");
    msgEl.hidden = !message;

    const actions = document.getElementById("aw-modal-actions");
    actions.innerHTML = "";
    const isConfirm = mode === "confirm";

    return new Promise((resolve) => {
      if (modalBusy) {
        const prev = modalBusy;
        modalBusy = null;
        prev(false);
      }
      modalBusy = resolve;

      if (isConfirm) {
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "ghost aw-modal-btn";
        cancel.textContent = cancelLabel || "取消";
        cancel.addEventListener("click", () => closeModal(false));
        actions.appendChild(cancel);

        const ok = document.createElement("button");
        ok.type = "button";
        ok.className = danger || t === "danger" ? "danger-fill aw-modal-btn" : "primary aw-modal-btn";
        ok.textContent = confirmLabel || "确定";
        ok.addEventListener("click", () => closeModal(true));
        actions.appendChild(ok);
      } else {
        const ok = document.createElement("button");
        ok.type = "button";
        ok.className = t === "error" ? "danger-fill aw-modal-btn" : "primary aw-modal-btn";
        ok.textContent = confirmLabel || "知道了";
        ok.addEventListener("click", () => closeModal(true));
        actions.appendChild(ok);
      }

      modal.hidden = false;
      requestAnimationFrame(() => modal.classList.add("open"));
      const focusBtn = actions.querySelector(".primary, .danger-fill") || actions.querySelector("button");
      focusBtn?.focus();
    });
  }

  function alertBox(opts) {
    const o = typeof opts === "string" ? { message: opts } : (opts || {});
    const message = String(o.message ?? "");
    const type = inferType(message, o.type);
    // Short info/success → toast; long or error → modal
    if (!o.forceModal && message.length < 90 && !message.includes("\n") && type !== "error") {
      toast({ message, type, title: o.title });
      return Promise.resolve(true);
    }
    return showModal({
      title: o.title,
      message,
      type,
      confirmLabel: o.okLabel || "知道了",
      cancelLabel: false,
    });
  }

  function confirmBox(opts) {
    const o = typeof opts === "string" ? { message: opts } : (opts || {});
    return showModal({
      title: o.title || (o.danger ? "确认删除" : "请确认"),
      message: String(o.message ?? ""),
      type: o.danger ? "danger" : (o.type || "warn"),
      confirmLabel: o.confirmLabel || (o.danger ? "删除" : "确定"),
      cancelLabel: o.cancelLabel || "取消",
      danger: !!o.danger,
      mode: "confirm",
    });
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function installGlobals() {
    ensureDom();
    const root = document.getElementById(ROOT_ID);
    root.querySelector("[data-aw-modal-dismiss]")?.addEventListener("click", () => {
      if (modalBusy) closeModal(false);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && modalBusy) {
        e.preventDefault();
        closeModal(false);
      }
    });

    global.AWNotify = {
      toast,
      alert: alertBox,
      confirm: confirmBox,
    };

    // Non-blocking replacement for legacy alert()
    global.alert = function awAlert(message) {
      void alertBox(String(message ?? ""));
    };

    // Legacy sync confirm cannot drive custom UI — redirect to async API if misused
    global.confirm = function awConfirmLegacy(message) {
      console.warn("window.confirm is async via AWNotify; use await AWNotify.confirm()");
      void confirmBox({ message: String(message ?? ""), danger: /删除|清除|不可恢复/.test(String(message || "")) });
      return false;
    };
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", installGlobals);
  } else {
    installGlobals();
  }
})(window);
