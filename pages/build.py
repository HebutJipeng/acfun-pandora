#!/usr/bin/env python3
"""Build the AcFun Pandora GitHub Pages static site from repository sources.

Automatically discovers:
- All MCP tools declared in ``acfun-mcp/mcp_server.py`` (via Python AST; no MCP SDK required)
- All Agent Skills under ``skills/*/SKILL.md`` (frontmatter, dependencies, scripts, references)
- Curated metadata in ``pages/config.json`` plus standalone assets ``pages/styles.css`` and ``pages/app.js``

By default, writes the built static site to ``pages/dist/`` (gitignored and deployed by GitHub Actions).
"""

from __future__ import annotations

import argparse
import ast
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

PAGES_DIR = Path(__file__).resolve().parent
REPO_ROOT = PAGES_DIR.parent
DEFAULT_CONFIG_PATH = PAGES_DIR / "config.json"
DEFAULT_OUT_DIR = PAGES_DIR / "dist"


def _clean_docstring(doc: str | None) -> str:
    if not doc:
        return ""
    lines = [line.strip() for line in doc.strip().splitlines() if line.strip()]
    return " ".join(lines)


def _unparse_expr(node: ast.AST | None) -> str:
    if node is None:
        return ""
    return ast.unparse(node).replace("backend.", "")


def _infer_category(tool_name: str) -> str:
    name = tool_name.lower()
    if any(k in name for k in ("login", "credential", "auth")):
        return "auth"
    if any(k in name for k in ("danmaku",)):
        return "danmaku"
    if any(k in name for k in ("search", "rank", "hot", "latest")):
        return "discovery"
    if any(k in name for k in ("publish", "upload", "register", "channel", "contribution")):
        return "publishing"
    if any(k in name for k in ("user", "favorite", "follow", "feed", "history")):
        return "account"
    if any(k in name for k in ("video", "article", "moment", "comment", "crawl")):
        return "content"
    return "other"


def _infer_requires_login(docstring: str, write_gated: bool) -> bool:
    if "无需登录" in docstring:
        return False
    if "需要登录" in docstring:
        return True
    return write_gated


def _default_example_value(param: dict[str, Any]) -> Any:
    if not param["required"] and param["default"] is not None:
        try:
            return ast.literal_eval(param["default"])
        except (ValueError, SyntaxError):
            return param["default"]
    ptype = param["type"]
    if "int" in ptype:
        return 1
    if "bool" in ptype:
        return False
    if "list" in ptype:
        return []
    return f"<{param['name']}>"


def _parse_decorator(decorator: ast.AST) -> tuple[str | None, str]:
    """Return (kind, access_mode) for @mcp.tool(...) or @write_tool(...)."""
    if not isinstance(decorator, ast.Call):
        return None, "read"
    func = decorator.func
    kind: str | None = None
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        if func.value.id == "mcp" and func.attr == "tool":
            kind = "mcp_tool"
    elif isinstance(func, ast.Name) and func.id == "write_tool":
        kind = "write_tool"

    if kind is None:
        return None, "read"

    access_mode = "write" if kind == "write_tool" else "read"
    for kw in decorator.keywords:
        if kw.arg == "annotations":
            if isinstance(kw.value, ast.Name):
                if kw.value.id == "WRITE":
                    access_mode = "write"
                elif kw.value.id == "READ":
                    access_mode = "read"
            elif isinstance(kw.value, ast.Call):
                for inner_kw in kw.value.keywords:
                    if inner_kw.arg == "readOnlyHint" and isinstance(inner_kw.value, ast.Constant):
                        access_mode = "read" if inner_kw.value.value else "write"
    return kind, access_mode


def discover_mcp_tools(mcp_server_path: Path, config: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse acfun-mcp/mcp_server.py via AST to extract every MCP tool."""
    if not mcp_server_path.is_file():
        return []

    tree = ast.parse(mcp_server_path.read_text(encoding="utf-8"), filename=str(mcp_server_path))
    tool_overrides = config.get("mcp_tools", {})
    tools: list[dict[str, Any]] = []

    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        matched_kind: str | None = None
        access_mode = "read"
        for dec in node.decorator_list:
            kind, mode = _parse_decorator(dec)
            if kind is not None:
                matched_kind = kind
                access_mode = mode
                break
        if matched_kind is None:
            continue

        docstring = _clean_docstring(ast.get_docstring(node))
        write_gated = matched_kind == "write_tool"

        args = node.args.args
        defaults = node.args.defaults
        first_default_idx = len(args) - len(defaults)
        params: list[dict[str, Any]] = []
        for idx, arg in enumerate(args):
            if arg.arg == "self":
                continue
            has_default = idx >= first_default_idx
            default_node = defaults[idx - first_default_idx] if has_default else None
            params.append({
                "name": arg.arg,
                "type": _unparse_expr(arg.annotation) or "Any",
                "required": not has_default,
                "default": _unparse_expr(default_node) if has_default else None,
            })

        override = tool_overrides.get(node.name, {})
        category = override.get("category") or _infer_category(node.name)
        requires_login = override.get(
            "requires_login",
            _infer_requires_login(docstring, write_gated),
        )
        example = override.get("example")
        if example is None:
            example = {p["name"]: _default_example_value(p) for p in params}

        tools.append({
            "name": node.name,
            "description": override.get("description") or docstring,
            "category": category,
            "access_mode": access_mode,
            "write_gated": write_gated,
            "requires_login": bool(requires_login),
            "params": params,
            "example": example,
            "source_line": node.lineno,
        })

    return tools


def _parse_frontmatter(markdown: str) -> tuple[dict[str, str], str]:
    """Parse minimal YAML frontmatter (key: value lines) and return (meta, body)."""
    if not markdown.startswith("---\n"):
        return {}, markdown
    end = markdown.find("\n---\n", 4)
    if end == -1:
        return {}, markdown
    raw_meta = markdown[4:end]
    body = markdown[end + 5:]
    meta: dict[str, str] = {}
    for line in raw_meta.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, body


def _extract_heading(body: str) -> str:
    for line in body.splitlines():
        m = re.match(r"^#\s+(.+)$", line.strip())
        if m:
            return m.group(1).strip()
    return ""


def _read_requirements(req_path: Path) -> list[str]:
    if not req_path.is_file():
        return []
    pkgs: list[str] = []
    for line in req_path.read_text(encoding="utf-8").splitlines():
        item = line.strip()
        if not item or item.startswith("#"):
            continue
        pkgs.append(item)
    return pkgs


def discover_skills(skills_dir: Path, config: dict[str, Any]) -> list[dict[str, Any]]:
    """Scan skills/*/SKILL.md to discover all skills and their assets."""
    if not skills_dir.is_dir():
        return []

    skill_overrides = config.get("skills", {})
    skills: list[dict[str, Any]] = []

    for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
        skill_dir = skill_md.parent
        slug = skill_dir.name
        content = skill_md.read_text(encoding="utf-8")
        meta, body = _parse_frontmatter(content)
        override = skill_overrides.get(slug, {})

        name = meta.get("name") or slug
        description = meta.get("description") or ""
        heading = _extract_heading(body) or name

        req_path = skill_dir / "requirements.txt"
        dependencies = _read_requirements(req_path)
        has_readme = (skill_dir / "README.md").is_file()

        scripts_dir = skill_dir / "scripts"
        scripts = (
            sorted(p.name for p in scripts_dir.glob("*.py") if p.is_file())
            if scripts_dir.is_dir()
            else []
        )
        refs_dir = skill_dir / "references"
        references = (
            sorted(p.name for p in refs_dir.glob("*.md") if p.is_file())
            if refs_dir.is_dir()
            else []
        )

        default_runtime = (
            f"Python 3.10+ · 依赖: {', '.join(dependencies)}"
            if dependencies
            else "Python 3.10+ · 仅标准库"
        )

        skills.append({
            "slug": slug,
            "name": name,
            "display_name": override.get("display_name") or heading,
            "tagline": override.get("tagline") or heading,
            "description": description,
            "runtime": override.get("runtime") or default_runtime,
            "dependencies": dependencies,
            "std_lib_only": len(dependencies) == 0,
            "has_readme": has_readme,
            "scripts": scripts,
            "references": references,
            "capabilities": override.get("capabilities") or ([description] if description else []),
            "prompts": override.get("prompts") or [],
            "quickstart": override.get("quickstart") or "",
            "skill_md_path": f"skills/{slug}/SKILL.md",
            "readme_path": f"skills/{slug}/README.md" if has_readme else None,
        })

    return skills


def collect_catalog(repo_root: Path = REPO_ROOT, config_path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Assemble the complete, deterministic catalog dictionary."""
    config = json.loads(config_path.read_text(encoding="utf-8"))
    tools = discover_mcp_tools(repo_root / "acfun-mcp" / "mcp_server.py", config)
    skills = discover_skills(repo_root / "skills", config)

    default_tools = [t for t in tools if not t["write_gated"]]
    write_tools = [t for t in tools if t["write_gated"]]
    public_tools = [t for t in tools if not t["requires_login"]]
    login_tools = [t for t in tools if t["requires_login"]]

    used_categories = {t["category"] for t in tools}
    categories = [
        {
            **cat,
            "count": sum(1 for t in tools if t["category"] == cat["id"]),
        }
        for cat in config.get("mcp_categories", [])
        if cat["id"] in used_categories
    ]
    known_cat_ids = {cat["id"] for cat in categories}
    for cat_id in sorted(used_categories - known_cat_ids):
        categories.append({
            "id": cat_id,
            "name": cat_id,
            "icon": "puzzle",
            "summary": "自动发现的功能分类",
            "count": sum(1 for t in tools if t["category"] == cat_id),
        })

    return {
        "site": config["site"],
        "stats": {
            "total_mcp_tools": len(tools),
            "default_mcp_tools": len(default_tools),
            "write_mcp_tools": len(write_tools),
            "public_mcp_tools": len(public_tools),
            "login_mcp_tools": len(login_tools),
            "total_skills": len(skills),
            "mcp_categories": len(categories),
        },
        "highlights": config.get("highlights", []),
        "mcp_categories": categories,
        "mcp_tools": tools,
        "skills": skills,
        "rate_limits": config.get("rate_limits", []),
        "safety_boundaries": config.get("safety_boundaries", []),
        "changelog": config.get("changelog", []),
    }


def _safe_inline_json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2).replace("</", "<\\/")


def _render_highlights(catalog: dict[str, Any]) -> str:
    cards = []
    for item in catalog["highlights"]:
        cards.append(
            f"""<article class="highlight-card">
            <span class="highlight-badge">{html.escape(item["badge"])}</span>
            <h3>{html.escape(item["title"])}</h3>
            <p>{html.escape(item["description"])}</p>
          </article>"""
        )
    return "\n".join(cards)


def _render_skills(catalog: dict[str, Any]) -> str:
    repo = catalog["site"]["repo_url"].rstrip("/")
    branch = catalog["site"].get("default_branch", "main")
    cards = []
    for skill in catalog["skills"]:
        caps_html = "\n".join(
            f"<li>{html.escape(cap)}</li>" for cap in skill["capabilities"]
        )
        prompts_html = ""
        if skill["prompts"]:
            bubbles = []
            for prompt in skill["prompts"]:
                escaped = html.escape(prompt, quote=True)
                bubbles.append(
                    f"""<div class="prompt-bubble">
                      <span>“{html.escape(prompt)}”</span>
                      <button type="button" class="text-btn" data-copy-text="{escaped}">复制</button>
                    </div>"""
                )
            prompts_html = f'<div class="prompt-list">{"".join(bubbles)}</div>'

        files = [f"scripts/{s}" for s in skill["scripts"]] + [
            f"references/{r}" for r in skill["references"]
        ]
        files_html = "".join(
            f'<span class="file-chip">{html.escape(f)}</span>' for f in files
        )

        skill_md_url = f"{repo}/blob/{branch}/{skill['skill_md_path']}"
        links = [f'<a href="{html.escape(skill_md_url)}" target="_blank" rel="noopener">查看 SKILL.md ↗</a>']
        if skill["readme_path"]:
            readme_url = f"{repo}/blob/{branch}/{skill['readme_path']}"
            links.append(f'<a href="{html.escape(readme_url)}" target="_blank" rel="noopener">快速上手文档 ↗</a>')

        cards.append(
            f"""<article class="skill-card">
            <div class="skill-header">
              <div>
                <div class="skill-slug">{html.escape(skill["name"])}</div>
                <h3>{html.escape(skill["display_name"])}</h3>
                <p class="skill-tagline">{html.escape(skill["tagline"])}</p>
              </div>
              <span class="skill-runtime">{html.escape(skill["runtime"])}</span>
            </div>
            <ul class="skill-caps">
              {caps_html}
            </ul>
            {prompts_html}
            <div class="skill-files">{files_html}</div>
            <div class="skill-links">{"".join(links)}</div>
          </article>"""
        )
    return "\n".join(cards)


def _render_rate_limits(catalog: dict[str, Any]) -> str:
    return "\n".join(
        f"""<tr>
            <td class="rate-scenario">{html.escape(item["scenario"])}</td>
            <td>{html.escape(item["rule"])}</td>
          </tr>"""
        for item in catalog["rate_limits"]
    )


def _render_safety_boundaries(catalog: dict[str, Any]) -> str:
    return "\n".join(
        f"""<div class="boundary-item">
            <h4>{html.escape(item["title"])}</h4>
            <p>{html.escape(item["detail"])}</p>
          </div>"""
        for item in catalog["safety_boundaries"]
    )


def _render_changelog(catalog: dict[str, Any]) -> str:
    return "\n".join(
        f"""<article class="timeline-card">
            <span class="timeline-tag">{html.escape(entry["tag"])}</span>
            <h3>{html.escape(entry["title"])}</h3>
            <p>{html.escape(entry["summary"])}</p>
          </article>"""
        for entry in catalog["changelog"]
    )


def render_html(catalog: dict[str, Any]) -> str:
    site = catalog["site"]
    stats = catalog["stats"]
    repo = site["repo_url"].rstrip("/")
    branch = site.get("default_branch", "main")
    banner_name = Path(site["banner_source"]).name

    mcp_install_cmd = (
        "cd acfun-mcp\n"
        "python3 -m venv .venv\n"
        ".venv/bin/python -m pip install -r requirements.txt\n"
        ".venv/bin/python mcp_server.py"
    )
    mcp_config_json = json.dumps(
        {
            "mcpServers": {
                "acfun": {
                    "command": "/absolute/path/acfun-pandora/acfun-mcp/.venv/bin/python",
                    "args": ["/absolute/path/acfun-pandora/acfun-mcp/mcp_server.py"],
                    "env": {
                        "ACFUN_MCP_ENABLE_WRITES": "1",
                        "ACFUN_MCP_ASSET_ROOT": "/absolute/path/to/approved-assets",
                    },
                }
            }
        },
        ensure_ascii=False,
        indent=2,
    )
    lottery_cmd = (
        "# 1. 抓取评论快照（无需登录）\n"
        "python3 skills/acfun-comment-lottery/scripts/lottery.py fetch \\\n"
        "  --id 48083510 --type video --out draws/snapshot.json\n\n"
        "# 2. 按 policy.json 执行开奖并保留可复核结果\n"
        "python3 skills/acfun-comment-lottery/scripts/lottery.py draw \\\n"
        "  --snapshot draws/snapshot.json --policy draws/policy.json --out draws/result.json"
    )
    publisher_cmd = (
        "# 1. 生成纯源码安全分发包（不含登录态和草稿）\n"
        "python3 scripts/package_acfun_publisher.py --out acfun-publisher.zip\n\n"
        "# 2. 安装依赖并扫码登录\n"
        "python3 -m pip install -r skills/acfun-publisher/requirements.txt\n"
        "python3 skills/acfun-publisher/scripts/acfun_auth.py login\n"
        "python3 skills/acfun-publisher/scripts/acfun_auth.py status"
    )
    verify_cmd = (
        "# 运行主仓库单元测试\n"
        "python3 -m unittest discover -s tests -v\n\n"
        "# 运行 MCP 单元测试\n"
        "acfun-mcp/.venv/bin/python -m unittest discover -s acfun-mcp/tests -v\n\n"
        "# 运行 Pages 单元测试并构建本地预览（输出到 pages/dist/）\n"
        "python3 -m unittest discover -s pages/tests -v\n"
        "python3 pages/build.py"
    )

    inline_json = _safe_inline_json(catalog)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(site["title"])} — {html.escape(site["subtitle"])}</title>
  <meta name="description" content="{html.escape(site["description"])}">
  <meta property="og:title" content="{html.escape(site["title"])}">
  <meta property="og:description" content="{html.escape(site["subtitle"])}">
  <meta property="og:type" content="website">
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <header class="site-header">
    <div class="container header-inner">
      <a class="brand" href="#top">
        <span class="brand-mark">AC</span>
        <span>{html.escape(site["title"])}</span>
      </a>
      <nav class="nav-links" aria-label="主导航">
        <a href="#overview">核心特性</a>
        <a href="#mcp-tools">AcFun MCP ({stats["total_mcp_tools"]})</a>
        <a href="#skills">Agent Skills ({stats["total_skills"]})</a>
        <a href="#safety">频控与安全</a>
        <a href="#quickstart">快速开始</a>
        <a href="#updates">功能演进</a>
      </nav>
      <div class="header-actions">
        <button type="button" class="icon-btn" id="theme-toggle">深色模式</button>
        <a class="icon-btn" href="{html.escape(repo)}" target="_blank" rel="noopener">GitHub ↗</a>
      </div>
    </div>
  </header>

  <main id="top">
    <section class="hero">
      <div class="container">
        <div class="hero-grid">
          <div>
            <div class="eyebrow">
              <span class="eyebrow-dot"></span>
              <span>已自动同步 · {stats["total_mcp_tools"]} 个 MCP 工具 + {stats["total_skills"]} 个 Skills</span>
            </div>
            <h1>{html.escape(site["title"])}</h1>
            <p class="hero-subtitle">{html.escape(site["subtitle"])}</p>
            <p class="hero-desc">{html.escape(site["description"])}</p>
            <div class="hero-cta">
              <a class="btn btn-primary" href="#mcp-tools">浏览全部 MCP 工具</a>
              <a class="btn btn-secondary" href="#quickstart">快速接入指南</a>
              <a class="btn btn-secondary" href="{html.escape(repo)}" target="_blank" rel="noopener">查看仓库源码</a>
            </div>
          </div>

          <div class="hero-visual">
            <div class="banner-frame">
              <img src="assets/{html.escape(banner_name)}" alt="AcFun Pandora 视觉头图">
              <div class="banner-caption">
                <span>FastMCP + stdio · Python 3.10+ · 免浏览器进程</span>
                <a href="data.json" target="_blank" rel="noopener">JSON 清单 ↗</a>
              </div>
            </div>
          </div>
        </div>

        <div class="metrics-grid">
          <div class="metric-card">
            <div class="metric-value"><span>{stats["total_mcp_tools"]}</span> 个</div>
            <div class="metric-label">AcFun MCP 工具</div>
            <div class="metric-note">{stats["default_mcp_tools"]} 默认开放 · {stats["write_mcp_tools"]} 授权投稿写入</div>
          </div>
          <div class="metric-card">
            <div class="metric-value"><span>{stats["total_skills"]}</span> 套</div>
            <div class="metric-label">AI Agent Skills</div>
            <div class="metric-note">评论抽奖（零依赖）与合规投稿分发</div>
          </div>
          <div class="metric-card">
            <div class="metric-value"><span>≥ 2</span> 秒</div>
            <div class="metric-label">代码层强制频控</div>
            <div class="metric-note">无自动重试 · 失败 15s / 30s / 5m 冷却</div>
          </div>
          <div class="metric-card">
            <div class="metric-value"><span>{stats["public_mcp_tools"]}</span> 项</div>
            <div class="metric-label">免登录公开读取</div>
            <div class="metric-note">另含 {stats["login_mcp_tools"]} 项 App 扫码登录后可用能力</div>
          </div>
        </div>
      </div>
    </section>

    <section class="section" id="overview">
      <div class="container">
        <div class="section-head">
          <div>
            <div class="section-kicker">Architecture</div>
            <h2>为什么选择 AcFun Pandora</h2>
            <p>把 AcFun 公开读取、弹幕与评论采集、可复核抽奖及受控投稿整合进同一套工程护栏。</p>
          </div>
        </div>
        <div class="highlights-grid">
          {_render_highlights(catalog)}
        </div>
      </div>
    </section>

    <section class="section section-alt" id="mcp-tools">
      <div class="container">
        <div class="section-head">
          <div>
            <div class="section-kicker">AcFun MCP · Auto-Discovered</div>
            <h2>MCP 工具全景浏览器</h2>
            <p>
              工具列表与参数签名由 <code>pages/build.py</code> 直接解析 <code>acfun-mcp/mcp_server.py</code> 生成。
              默认注册 {stats["default_mcp_tools"]} 个读取与登录工具；本机操作者设置 <code>ACFUN_MCP_ENABLE_WRITES=1</code> 后开放全部 {stats["total_mcp_tools"]} 个工具。
            </p>
          </div>
          <a class="btn btn-secondary" href="{html.escape(repo)}/blob/{html.escape(branch)}/acfun-mcp/README.md" target="_blank" rel="noopener">完整 MCP 文档 ↗</a>
        </div>

        <div class="explorer-toolbar">
          <div class="toolbar-row">
            <div class="search-box">
              <span class="search-icon" aria-hidden="true">⌕</span>
              <input id="tool-search" type="search" placeholder="搜索工具名、功能描述或参数（如 danmaku、rank、cursor）..." aria-label="搜索 MCP 工具">
            </div>
            <div class="filter-pills" id="access-filters" role="group" aria-label="按权限筛选">
              <button type="button" class="pill active" data-access="all">全部权限</button>
              <button type="button" class="pill" data-access="public">免登录公开 ({stats["public_mcp_tools"]})</button>
              <button type="button" class="pill" data-access="login">需扫码登录 ({stats["login_mcp_tools"]})</button>
              <button type="button" class="pill" data-access="write">授权投稿写入 ({stats["write_mcp_tools"]})</button>
            </div>
          </div>
          <div class="toolbar-row">
            <div class="filter-pills" id="category-filters" role="group" aria-label="按分类筛选"></div>
            <div class="result-meta" id="tool-result-meta"></div>
          </div>
        </div>

        <div class="tools-grid" id="tools-grid" aria-live="polite"></div>
      </div>
    </section>

    <section class="section" id="skills">
      <div class="container">
        <div class="section-head">
          <div>
            <div class="section-kicker">Agent Skills · Auto-Discovered</div>
            <h2>可独立安装的 AI Agent Skills</h2>
            <p>自动扫描 <code>skills/*/SKILL.md</code> 生成。可直接复制到目标 AI Agent 的 skills 目录，或让 Agent 阅读 <code>SKILL.md</code> 执行脚本。</p>
          </div>
        </div>
        <div class="skills-grid">
          {_render_skills(catalog)}
        </div>
      </div>
    </section>

    <section class="section section-alt" id="safety">
      <div class="container">
        <div class="section-head">
          <div>
            <div class="section-kicker">Guardrails</div>
            <h2>请求频控与投稿安全边界</h2>
            <p>所有限制在代码层强制生效，不可通过工具参数或环境变量调低，避免滥用官方接口或产生重复投稿。</p>
          </div>
        </div>
        <div class="safety-grid">
          <div class="panel">
            <h3>强制请求频次与冷却规则</h3>
            <table class="rate-table">
              <thead>
                <tr>
                  <th>触发条件</th>
                  <th>代码层强制策略</th>
                </tr>
              </thead>
              <tbody>
                {_render_rate_limits(catalog)}
              </tbody>
            </table>
          </div>
          <div class="panel">
            <h3>投稿安全护栏与边界</h3>
            <div class="boundary-list">
              {_render_safety_boundaries(catalog)}
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="section" id="quickstart">
      <div class="container">
        <div class="section-head">
          <div>
            <div class="section-kicker">Quickstart</div>
            <h2>快速开始与本地校验</h2>
            <p>按你的使用场景选择 MCP 客户端接入、独立 Skill 使用，或运行本地单测与 Pages 预览构建。</p>
          </div>
        </div>

        <div class="tabs-header" role="tablist">
          <button type="button" class="tab-btn active" role="tab" aria-selected="true" data-tab="tab-mcp">接入 AcFun MCP</button>
          <button type="button" class="tab-btn" role="tab" aria-selected="false" data-tab="tab-lottery">评论抽奖 Skill</button>
          <button type="button" class="tab-btn" role="tab" aria-selected="false" data-tab="tab-publisher">合规投稿 Skill</button>
          <button type="button" class="tab-btn" role="tab" aria-selected="false" data-tab="tab-dev">测试与预览 Pages</button>
        </div>

        <div class="tab-panel active" id="tab-mcp" role="tabpanel">
          <h3>1. 创建虚拟环境并安装依赖</h3>
          <div class="code-block">
            <div class="code-block-head">
              <span>Shell</span>
              <button type="button" class="copy-btn" data-copy-target="code-mcp-install">复制</button>
            </div>
            <pre id="code-mcp-install">{html.escape(mcp_install_cmd)}</pre>
          </div>
          <h3>2. 添加到支持 stdio 的 MCP 客户端配置</h3>
          <p class="hero-desc">若只需读取与扫码登录能力，可移除下方 <code>env</code> 字段；启用投稿时务必指定受控素材目录。</p>
          <div class="code-block">
            <div class="code-block-head">
              <span>mcpServers JSON</span>
              <button type="button" class="copy-btn" data-copy-target="code-mcp-json">复制</button>
            </div>
            <pre id="code-mcp-json">{html.escape(mcp_config_json)}</pre>
          </div>
        </div>

        <div class="tab-panel" id="tab-lottery" role="tabpanel">
          <h3>零第三方依赖，复制目录即可用</h3>
          <p class="hero-desc">将 <code>skills/acfun-comment-lottery/</code> 复制到 Agent 的 skills 目录后直接用自然语言提问，或使用 CLI 手动抓取与复核：</p>
          <div class="code-block">
            <div class="code-block-head">
              <span>Shell</span>
              <button type="button" class="copy-btn" data-copy-target="code-lottery">复制</button>
            </div>
            <pre id="code-lottery">{html.escape(lottery_cmd)}</pre>
          </div>
        </div>

        <div class="tab-panel" id="tab-publisher" role="tabpanel">
          <h3>纯源码清单打包与扫码登录</h3>
          <p class="hero-desc">推荐使用打包脚本导出纯源码 ZIP，确保不混入本机 <code>data/</code> 会话和草稿文件：</p>
          <div class="code-block">
            <div class="code-block-head">
              <span>Shell</span>
              <button type="button" class="copy-btn" data-copy-target="code-publisher">复制</button>
            </div>
            <pre id="code-publisher">{html.escape(publisher_cmd)}</pre>
          </div>
        </div>

        <div class="tab-panel" id="tab-dev" role="tabpanel">
          <h3>测试验证与本地构建 GitHub Pages</h3>
          <p class="hero-desc">新增 MCP 工具或 Skill 后按需补充 <code>pages/config.json</code>，推送至 <code>main</code> 后 GitHub Actions 会自动测试、构建并部署最新版站点；本地可运行下方命令预览：</p>
          <div class="code-block">
            <div class="code-block-head">
              <span>Shell</span>
              <button type="button" class="copy-btn" data-copy-target="code-verify">复制</button>
            </div>
            <pre id="code-verify">{html.escape(verify_cmd)}</pre>
          </div>
        </div>
      </div>
    </section>

    <section class="section section-alt" id="updates">
      <div class="container">
        <div class="section-head">
          <div>
            <div class="section-kicker">Feature Evolution</div>
            <h2>功能演进与自动发布</h2>
            <p>所有站点源码与测试统一维护在 <code>pages/</code>；新增 MCP 工具、Skill 或功能更新后，CI 自动重新扫描构建并发布到 GitHub Pages。</p>
          </div>
        </div>
        <div class="timeline">
          {_render_changelog(catalog)}
        </div>
      </div>
    </section>
  </main>

  <footer class="site-footer">
    <div class="container footer-inner">
      <div>
        <strong>{html.escape(site["title"])}</strong> · 由 <code>pages/build.py</code> 自动构建，已收录 {stats["total_mcp_tools"]} 个 MCP 工具与 {stats["total_skills"]} 个 Skills。
      </div>
      <div class="footer-links">
        <a href="{html.escape(repo)}" target="_blank" rel="noopener">GitHub 仓库</a>
        <a href="{html.escape(repo)}/blob/{html.escape(branch)}/README.md" target="_blank" rel="noopener">README</a>
        <a href="{html.escape(repo)}/blob/{html.escape(branch)}/acfun-mcp/README.md" target="_blank" rel="noopener">MCP 文档</a>
        <a href="data.json" target="_blank" rel="noopener">data.json</a>
      </div>
    </div>
  </footer>

  <script id="pandora-data" type="application/json">{inline_json}</script>
  <script src="app.js"></script>
</body>
</html>
"""


def build_site_files(
    repo_root: Path = REPO_ROOT,
    config_path: Path = DEFAULT_CONFIG_PATH,
    assets_dir: Path = PAGES_DIR,
) -> dict[str, bytes]:
    """Return mapping of relative output paths to exact file bytes."""
    catalog = collect_catalog(repo_root=repo_root, config_path=config_path)
    banner_src = repo_root / catalog["site"]["banner_source"]
    styles_src = assets_dir / "styles.css"
    app_js_src = assets_dir / "app.js"

    for label, path in (("头图资源", banner_src), ("样式文件", styles_src), ("交互脚本", app_js_src)):
        if not path.is_file():
            raise FileNotFoundError(f"{label}不存在：{path}")

    return {
        ".nojekyll": b"",
        "data.json": (json.dumps(catalog, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "styles.css": styles_src.read_bytes(),
        "app.js": app_js_src.read_bytes(),
        "index.html": render_html(catalog).encode("utf-8"),
        f"assets/{banner_src.name}": banner_src.read_bytes(),
    }


def write_site(out_dir: Path, files: dict[str, bytes]) -> None:
    """Write generated files into out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for rel_path, content in files.items():
        target = out_dir / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for built GitHub Pages files (default: pages/dist/)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to pages metadata JSON (default: pages/config.json)",
    )
    args = parser.parse_args(argv)

    files = build_site_files(repo_root=REPO_ROOT, config_path=args.config)
    write_site(args.out, files)
    catalog = json.loads(files["data.json"].decode("utf-8"))
    stats = catalog["stats"]
    print(
        f"已构建 GitHub Pages 到 {args.out}（"
        f"{stats['total_mcp_tools']} 个 MCP 工具，"
        f"{stats['total_skills']} 个 Skills，"
        f"{len(files)} 个静态文件）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
