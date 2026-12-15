/** Client-side search + pagination for manage lists. */
(function (global) {
  const controllers = new Map();

  function $(id) {
    return document.getElementById(id);
  }

  function ensureChrome(listId, opts) {
    const list = $(listId);
    if (!list) return null;
    let ctrl = controllers.get(listId);
    if (ctrl) return ctrl;

    const shell = document.createElement("div");
    shell.className = "list-shell";
    list.parentNode.insertBefore(shell, list);
    shell.appendChild(list);

    const toolbar = document.createElement("div");
    toolbar.className = "list-toolbar";
    toolbar.innerHTML = opts.searchable === false
      ? `<span class="list-meta"></span>`
      : `<label class="list-search"><span aria-hidden="true">⌕</span><input type="search" placeholder="${opts.placeholder || "检索…"}" aria-label="${opts.placeholder || "检索"}"></label><span class="list-meta"></span>`;

    const pager = document.createElement("div");
    pager.className = "list-pager";
    pager.innerHTML = `
      <div class="list-pager-left">
        <label class="list-page-size-wrap">每页
          <select class="list-page-size" aria-label="每页条数">
            <option value="10">10</option>
            <option value="20" selected>20</option>
            <option value="50">50</option>
          </select>
          条
        </label>
      </div>
      <div class="list-pager-right">
        <button type="button" class="ghost" data-page-prev aria-label="上一页">上一页</button>
        <span class="list-page-label">第 1 / 1 页</span>
        <button type="button" class="ghost" data-page-next aria-label="下一页">下一页</button>
      </div>`;

    shell.insertBefore(toolbar, list);
    shell.appendChild(pager);

    ctrl = {
      listId,
      list,
      shell,
      toolbar,
      pager,
      page: 1,
      pageSize: opts.pageSize || 20,
      q: "",
      items: [],
      filter: null,
      renderItems: null,
      bind: null,
      empty: "暂无数据",
      searchable: opts.searchable !== false,
    };
    controllers.set(listId, ctrl);

    const input = toolbar.querySelector("input");
    if (input) {
      let timer = 0;
      input.addEventListener("input", () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          ctrl.q = input.value || "";
          ctrl.page = 1;
          paint(listId);
        }, 120);
      });
    }
    pager.querySelector("[data-page-prev]").addEventListener("click", () => {
      if (ctrl.page > 1) {
        ctrl.page -= 1;
        paint(listId);
      }
    });
    pager.querySelector("[data-page-next]").addEventListener("click", () => {
      const pages = Number(pager.dataset.pages || 1);
      if (ctrl.page < pages) {
        ctrl.page += 1;
        paint(listId);
      }
    });
    const sizeSel = pager.querySelector(".list-page-size");
    sizeSel.value = String(ctrl.pageSize);
    sizeSel.addEventListener("change", () => {
      ctrl.pageSize = Number(sizeSel.value) || 20;
      ctrl.page = 1;
      paint(listId);
    });
    return ctrl;
  }

  function paint(listId) {
    const ctrl = controllers.get(listId);
    if (!ctrl || typeof ctrl.renderItems !== "function") return;

    const q = (ctrl.q || "").trim().toLowerCase();
    let filtered = Array.isArray(ctrl.items) ? ctrl.items.slice() : [];
    if (q && typeof ctrl.filter === "function") {
      filtered = filtered.filter((item) => ctrl.filter(item, q));
    }

    const pages = Math.max(1, Math.ceil(filtered.length / ctrl.pageSize) || 1);
    if (ctrl.page > pages) ctrl.page = pages;
    if (ctrl.page < 1) ctrl.page = 1;
    const start = (ctrl.page - 1) * ctrl.pageSize;
    const pageItems = filtered.slice(start, start + ctrl.pageSize);
    const end = Math.min(filtered.length, start + pageItems.length);

    const meta = ctrl.toolbar.querySelector(".list-meta");
    if (meta) {
      if (!filtered.length) {
        meta.textContent = "共 0 条";
      } else {
        meta.textContent = q
          ? `筛选后 ${filtered.length} 条 · 显示 ${start + 1}-${end}`
          : `共 ${filtered.length} 条 · 显示 ${start + 1}-${end}`;
      }
    }

    ctrl.pager.dataset.pages = String(pages);
    const label = ctrl.pager.querySelector(".list-page-label");
    if (label) label.textContent = `第 ${ctrl.page} / ${pages} 页`;
    ctrl.pager.querySelector("[data-page-prev]").disabled = ctrl.page <= 1;
    ctrl.pager.querySelector("[data-page-next]").disabled = ctrl.page >= pages;
    ctrl.pager.hidden = filtered.length === 0;

    if (!pageItems.length) {
      ctrl.list.innerHTML = ctrl.emptyHtml
        ? (ctrl.empty || "")
        : `<div class="empty">${ctrl.empty}</div>`;
    } else {
      ctrl.renderItems(pageItems, ctrl.list);
    }
    if (typeof ctrl.bind === "function") ctrl.bind(ctrl.list);
  }

  function setPagedList(listId, items, options = {}) {
    const ctrl = ensureChrome(listId, options);
    if (!ctrl) return;
    ctrl.items = Array.isArray(items) ? items : [];
    ctrl.filter = options.filter || null;
    ctrl.renderItems = options.renderItems;
    ctrl.bind = options.bind || null;
    ctrl.empty = options.empty || "暂无数据";
    ctrl.emptyHtml = !!options.emptyHtml;
    if (options.pageSize) {
      ctrl.pageSize = options.pageSize;
      const sizeSel = ctrl.pager.querySelector(".list-page-size");
      if (sizeSel) sizeSel.value = String(ctrl.pageSize);
    }
    if (options.resetPage !== false) ctrl.page = 1;
    if (options.query != null && ctrl.searchable) {
      ctrl.q = String(options.query);
      const input = ctrl.toolbar.querySelector("input");
      if (input) input.value = ctrl.q;
    }
    paint(listId);
  }

  global.AWPagedList = { set: setPagedList, paint };
})(window);
