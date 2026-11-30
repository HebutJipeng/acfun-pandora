/* AcFun Pandora — Interactive Explorer & Theme Controls */
(function () {
  "use strict";

  const dataNode = document.getElementById("pandora-data");
  if (!dataNode) return;
  const catalog = JSON.parse(dataNode.textContent);

  const categoryMap = new Map(
    (catalog.mcp_categories || []).map((cat) => [cat.id, cat])
  );

  // Theme management
  const root = document.documentElement;
  const themeBtn = document.getElementById("theme-toggle");
  const savedTheme = localStorage.getItem("acfun-pandora-theme");
  const prefersDark =
    window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  const initialTheme = savedTheme || (prefersDark ? "dark" : "light");

  function applyTheme(theme) {
    root.setAttribute("data-theme", theme);
    if (themeBtn) {
      themeBtn.textContent = theme === "dark" ? "浅色模式" : "深色模式";
      themeBtn.setAttribute("aria-label", theme === "dark" ? "切换到浅色模式" : "切换到深色模式");
    }
  }
  applyTheme(initialTheme);

  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      localStorage.setItem("acfun-pandora-theme", next);
      applyTheme(next);
    });
  }

  // Copy helper
  function copyText(text, triggerBtn) {
    const done = () => {
      if (!triggerBtn) return;
      const old = triggerBtn.textContent;
      triggerBtn.textContent = "已复制";
      setTimeout(() => {
        triggerBtn.textContent = old;
      }, 1500);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
    } else {
      fallbackCopy(text, done);
    }
  }

  function fallbackCopy(text, onDone) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      onDone();
    } finally {
      document.body.removeChild(ta);
    }
  }

  document.addEventListener("click", (event) => {
    const copyBtn = event.target.closest("[data-copy-target], [data-copy-text]");
    if (copyBtn) {
      const literal = copyBtn.getAttribute("data-copy-text");
      if (literal !== null) {
        copyText(literal, copyBtn);
        return;
      }
      const targetId = copyBtn.getAttribute("data-copy-target");
      const targetEl = targetId && document.getElementById(targetId);
      if (targetEl) {
        copyText(targetEl.textContent, copyBtn);
      }
    }
  });

  // Quickstart Tabs
  const tabButtons = document.querySelectorAll(".tab-btn");
  const tabPanels = document.querySelectorAll(".tab-panel");
  tabButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-tab");
      tabButtons.forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      tabPanels.forEach((panel) => {
        panel.classList.toggle("active", panel.id === target);
      });
    });
  });

  // MCP Tool Explorer
  const state = {
    category: "all",
    access: "all",
    query: "",
  };

  const categoryContainer = document.getElementById("category-filters");
  const accessContainer = document.getElementById("access-filters");
  const searchInput = document.getElementById("tool-search");
  const toolsGrid = document.getElementById("tools-grid");
  const resultMeta = document.getElementById("tool-result-meta");

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderCategoryFilters() {
    if (!categoryContainer) return;
    const allCount = catalog.mcp_tools.length;
    const items = [
      { id: "all", name: "全部分类", count: allCount },
      ...catalog.mcp_categories,
    ];
    categoryContainer.innerHTML = items
      .map(
        (cat) =>
          `<button type="button" class="pill ${state.category === cat.id ? "active" : ""}" data-cat="${escapeHtml(cat.id)}">${escapeHtml(cat.name)} <span class="pill-count">${cat.count}</span></button>`
      )
      .join("");
  }

  function matchesFilters(tool) {
    if (state.category !== "all" && tool.category !== state.category) {
      return false;
    }
    if (state.access === "public" && tool.requires_login) {
      return false;
    }
    if (state.access === "login" && !tool.requires_login) {
      return false;
    }
    if (state.access === "write" && !tool.write_gated) {
      return false;
    }
    if (state.query) {
      const q = state.query.toLowerCase();
      const paramText = (tool.params || []).map((p) => p.name).join(" ");
      const catName = (categoryMap.get(tool.category) || {}).name || "";
      const haystack = `${tool.name} ${tool.description} ${paramText} ${catName}`.toLowerCase();
      if (!haystack.includes(q)) return false;
    }
    return true;
  }

  function renderTools() {
    if (!toolsGrid) return;
    const filtered = catalog.mcp_tools.filter(matchesFilters);
    if (resultMeta) {
      resultMeta.textContent = `显示 ${filtered.length} / ${catalog.mcp_tools.length} 个 MCP 工具`;
    }
    if (filtered.length === 0) {
      toolsGrid.innerHTML =
        '<div class="empty-state">没有匹配的工具，试试清空关键词或切换筛选条件。</div>';
      return;
    }

    toolsGrid.innerHTML = filtered
      .map((tool, index) => {
        const cat = categoryMap.get(tool.category);
        const catLabel = cat ? cat.name : tool.category;
        const loginBadge = tool.requires_login
          ? '<span class="badge badge-login">需登录</span>'
          : '<span class="badge badge-public">免登录</span>';
        const writeBadge = tool.write_gated
          ? '<span class="badge badge-write">需显式开启写入</span>'
          : "";

        const paramsHtml =
          tool.params && tool.params.length > 0
            ? tool.params
                .map((p) => {
                  const def = p.required ? "" : `=${p.default}`;
                  const star = p.required ? '<span class="param-req-star">*</span>' : "";
                  return `<span class="param-chip ${p.required ? "required" : ""}" title="${escapeHtml(p.type)}">${escapeHtml(p.name)}${star}${escapeHtml(def)}</span>`;
                })
                .join("")
            : '<span class="param-chip">无参数</span>';

        const exampleId = `tool-ex-${index}`;
        const exampleJson = JSON.stringify(tool.example || {}, null, 2);

        return `
          <article class="tool-card">
            <div class="tool-card-top">
              <div class="tool-name-wrap">
                <code class="tool-name">${escapeHtml(tool.name)}</code>
              </div>
              <div class="tool-badges">
                <span class="badge badge-cat">${escapeHtml(catLabel)}</span>
                ${loginBadge}
                ${writeBadge}
              </div>
            </div>
            <p class="tool-desc">${escapeHtml(tool.description)}</p>
            <div class="params-list">${paramsHtml}</div>
            <div class="tool-footer">
              <button type="button" class="text-btn" data-toggle-example="${exampleId}" aria-expanded="false">查看调用示例 JSON</button>
              <button type="button" class="text-btn" data-copy-text="${escapeHtml(tool.name)}">复制工具名</button>
            </div>
            <pre class="tool-example" id="${exampleId}" hidden>${escapeHtml(exampleJson)}</pre>
          </article>
        `;
      })
      .join("");
  }

  if (categoryContainer) {
    categoryContainer.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-cat]");
      if (!btn) return;
      state.category = btn.getAttribute("data-cat");
      renderCategoryFilters();
      renderTools();
    });
  }

  if (accessContainer) {
    accessContainer.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-access]");
      if (!btn) return;
      state.access = btn.getAttribute("data-access");
      accessContainer.querySelectorAll("[data-access]").forEach((el) => {
        el.classList.toggle("active", el === btn);
      });
      renderTools();
    });
  }

  if (searchInput) {
    searchInput.addEventListener("input", (event) => {
      state.query = event.target.value.trim();
      renderTools();
    });
  }

  if (toolsGrid) {
    toolsGrid.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-toggle-example]");
      if (!btn) return;
      const targetId = btn.getAttribute("data-toggle-example");
      const pre = targetId && document.getElementById(targetId);
      if (!pre) return;
      const expanded = !pre.hidden;
      pre.hidden = expanded;
      btn.setAttribute("aria-expanded", String(!expanded));
      btn.textContent = expanded ? "查看调用示例 JSON" : "收起调用示例";
    });
  }

  renderCategoryFilters();
  renderTools();
})();
