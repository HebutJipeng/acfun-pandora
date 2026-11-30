![AcFun Pandora 头图](assets/readme-banner.png)

# AcFun Pandora

面向 AcFun（A站）的 AI Agent Skills 与 MCP 工具集合。支持通过自然语言查询内容、采集评论与弹幕，以及在授权后投稿。

> 功能展示站（GitHub Pages）：[https://hebutjipeng.github.io/acfun-pandora/](https://hebutjipeng.github.io/acfun-pandora/)（源码统一维护在 `pages/`，推送至 `main` 时通过 GitHub Actions 自动扫描 MCP 工具与 Skills 并构建发布）。

## AcFun MCP

[AcFun MCP](acfun-mcp/README.md) 使用 FastMCP + stdio 接入支持 MCP 的 AI 客户端，无需浏览器进程。默认开放 **25 个读取与登录工具**；本机操作者显式启用素材登记和投稿后，共 **28 个工具**。

| 能力 | 支持内容 |
| --- | --- |
| 登录认证 | AcFun App 扫码登录、扫码状态查询、凭证验证 |
| 搜索与热点 | 视频搜索、热搜与趋势词、全站/分区日榜、三日榜、周榜、最新活跃视频 |
| 内容采集 | 视频详情与分 P、文章正文、动态文字与图片、一级评论与楼中楼分页、批量视频及评论采集 |
| 弹幕获取 | 指定视频分 P，分页获取弹幕文字、出现时间、颜色和模式，无需登录 |
| UP 主与账号数据 | UP 主资料、粉丝/关注数、投稿列表、收藏夹及收藏内容、关注动态、动态广场、观看历史 |
| 授权投稿 | 素材登记、文章投稿、单 P/多 P 转载视频投稿、投稿历史及审核状态查询 |

投稿默认关闭；启用后，素材和草稿必须位于允许目录，并校验文件格式与大小。取消调用会停止尚未发送的请求，已发送的投稿需核对返回状态。评论、弹幕和收藏工具目前提供读取能力，尚不支持发送评论、修改收藏、私信或发布动态。

MCP 强制所有 HTTP 请求共享至少 **2 秒**间隔，不自动重试；连续失败时分别冷却 **15 秒、30 秒、5 分钟**，HTTP 429 至少等待 **60 秒**并遵守更长的 `Retry-After`。请勿循环重试或并行启动多个实例绕过限制，详见 [请求频次与重试规则](acfun-mcp/README.md#请求频次与重试强制)。

MCP 的代码、依赖、测试和说明统一维护在 `acfun-mcp/`。完整使用方式请查看：

- [安装与启动](acfun-mcp/README.md#安装与启动)、[客户端接入配置](acfun-mcp/README.md#接入客户端)
- [工具与参数](acfun-mcp/README.md#工具)、[弹幕调用示例](acfun-mcp/README.md#弹幕获取示例)
- [投稿权限与文件边界](acfun-mcp/README.md#投稿权限与文件边界)、[执行与取消](acfun-mcp/README.md#执行与取消)

## Skills

| Skill | 用途 | 运行要求 |
| --- | --- | --- |
| [acfun-comment-lottery](skills/acfun-comment-lottery/SKILL.md) | 根据文章、视频或动态的 ID / 链接获取评论，按用户制定的规则抽奖，并保存可复核的结果 | Python 3.10+，仅标准库，可访问 `www.acfun.cn` |
| [acfun-publisher](skills/acfun-publisher/SKILL.md) | 扫码登录 A站，登记素材并发布文章或转载视频，查询审核与公开状态 | Python 3.10+ + `pip install -r requirements.txt`（`requests`、`urllib3`），可访问 `member.acfun.cn`、`www.acfun.cn` 及 A站 CDN |

两个 skill 的依赖策略不同：`acfun-comment-lottery` 只用标准库，复制即可用；`acfun-publisher` 需要先装依赖，并且必须先完成一次扫码登录。

## 安装与使用

1. 下载或克隆本仓库。
2. 将需要的 `skills/<skill-name>/` 源文件复制到目标 AI agent 支持的 skills 目录，保留其中的脚本和参考文档，排除 `data/`、`.env` 和缓存。投稿 skill 推荐使用下面的纯源码分发包。
3. 按目标 agent 的要求加载 skill，然后用自然语言描述任务。

各 agent 的 skills 目录和加载方式可能不同，以所用工具的说明为准。如果 agent 不支持自动发现 skill，也可以直接让它读取对应的 `SKILL.md`，再按说明运行脚本。执行类 skill 需要 agent 能运行本地命令并访问相应服务。

### 投稿 Skill 分发与验收

在仓库根目录执行：

```sh
python3 scripts/package_acfun_publisher.py --out acfun-publisher.zip
```

打包脚本使用固定源码清单，只收录 `SKILL.md`、`README.md`、`requirements.txt`、六个运行脚本及模块和素材约定文档；不读取或收录登录态、草稿、媒体、`.env`、缓存及其他未列出的文件。源文件缺失或指向符号链接时停止，输出 ZIP 已存在时拒绝覆盖。解压后将 `acfun-publisher/` 安装到目标 skills 目录。

当前自动化测试只验证本地模拟流程。稳定版发布前，还需在明确授权的账号与素材上完成文章、视频投稿至公开页和归档后图片修复的真实验收；如宣称支持 Windows，还需在 Windows 上验证跨进程锁。测试通过不代表这些真实验收已完成。

### 评论抽奖示例

安装 `acfun-comment-lottery` 后，可以直接发送内容链接或 ID，并附上规则：

```text
从 https://www.acfun.cn/v/ac48083510 的评论里抽 3 个人，每个人一次机会。
```

```text
从文章 ac12345678 的评论中抽 2 人，只统计包含“参加抽奖”的一级评论，
截止时间为 2026-12-01 20:00（北京时间），每个 UID 一次机会。
```

链接格式：文章 `/a/ac<ID>`、视频 `/v/ac<ID>`、动态 `/moment/am<ID>`。Agent 负责提取类型和 ID；命令行脚本的 `--id` 参数接收纯数字 ID。

默认统计此次获取到的可见一级评论，按 UID 去重，每人一次机会；未指定人数时抽取 1 人。可指定楼中楼参与、关键词、时间范围、排除 UID 或自定义资格名单。规则和接口细节见 [Skill 说明](skills/acfun-comment-lottery/SKILL.md)及[策略参考](skills/acfun-comment-lottery/references/rules-and-api.md)。

抽奖会保存评论快照、规则、随机种子和结果，相同快照、规则与种子可复核出相同中奖名单。分页获取不代表包含已删除或不可见评论；关注、投蕉、转发等条件需要额外数据验证。此 skill 不执行发布公告、私信或发奖。

### 投稿示例

安装 `acfun-publisher` 并完成扫码登录后，可以直接下达发布任务：

```text
把这篇整理好的稿子发到 A站文章区，分类新闻资讯，配图用这两张。
```

```text
用这个 MP4 和这张封面发一条转载视频，主分区科技、子分区人文科普，
来源链接写 https://example.com/post/1。
```

流程固定为：登记素材（`inbox.py register`，记录来源与本地文件）→ 写草稿（首行标题，图片用 `[[IMAGE_N]]` 占位）→ 投稿 → 查状态 → 确认公开后归档。脚本只接受已登记素材，`--image` / `--video` / `--cover` 不能超出记录里的文件白名单，已有投稿记录的素材永久拒绝重复投稿。

安装本 skill 不构成投稿授权；转载权利由使用者自行确认，skill 只保留来源记录。规则和字段约定见 [Skill 说明](skills/acfun-publisher/SKILL.md)及[素材记录约定](skills/acfun-publisher/references/assets-schema.md)。

## 仓库结构

```text
.
├── README.md
├── .gitignore
├── acfun-mcp/                # MCP 的代码、依赖、测试和文档
│   ├── README.md
│   ├── requirements.txt
│   ├── mcp_server.py
│   ├── acfun_mcp/
│   ├── scripts/
│   ├── tests/
│   └── assets/               # 本地投稿素材，不提交
├── pages/                        # GitHub Pages 展示站源码、配置、样式与测试
│   ├── build.py                  # 自动扫描 MCP 工具与 Skills，构建到 pages/dist/
│   ├── config.json               # 展示文案、分类示例、频控说明与功能演进
│   ├── styles.css
│   ├── app.js
│   └── tests/
├── scripts/
│   └── package_acfun_publisher.py
├── .github/
│   └── workflows/
│       └── pages.yml             # 推送至 main 时自动测试、构建并部署 GitHub Pages
├── skills/
│   ├── acfun-comment-lottery/
│   │   ├── SKILL.md
│   │   ├── scripts/
│   │   │   └── lottery.py
│   │   └── references/
│   │       └── rules-and-api.md
│   └── acfun-publisher/
│       ├── SKILL.md
│       ├── README.md
│       ├── requirements.txt
│       ├── scripts/
│       │   ├── acfun_client.py
│       │   ├── acfun_auth.py
│       │   ├── acfun_article.py
│       │   ├── acfun_video.py
│       │   └── inbox.py
│       └── references/
│           └── assets-schema.md
└── tests/
    ├── test_lottery.py
    ├── test_acfun_assets.py
    ├── test_acfun_http.py
    ├── test_acfun_package.py
    ├── test_acfun_publish.py
    └── test_acfun_safety.py
```

本地抽奖文件建议保存在 `draws/` 下；`acfun-publisher` 的登录态、素材记录和投稿产物保存在该 skill 自己的 `data/` 下。这两处、根目录 ZIP 分发包、Python 缓存和本地环境变量已由 `.gitignore` 排除，不随源码提交。

## 添加 Skill

在 `skills/` 下创建独立目录，名称使用小写字母、数字和连字符，例如 `acfun-example`：

- 必须提供 `SKILL.md`，在 YAML frontmatter 中填写 `name` 和 `description`，正文说明适用场景、输入、执行方式及输出。
- 根据实际需要添加 `scripts/`、`references/` 或 `assets/`，使用相对路径引用，避免依赖开发者机器上的绝对路径。
- 在本 README 的 Skills 表格中补充入口、用途和运行要求；有可执行逻辑时，在 `tests/` 中添加相应测试。
- 提交 skill 源文件和必要资源；账号凭据、环境变量文件及真实运行产物保留在本地。
- 新增或修改 Skill / MCP 功能后，按需更新 `pages/config.json` 并运行 `python3 -m unittest discover -s pages/tests -v` 验证 Pages 构建。

## GitHub Pages 功能展示站

本仓库在 `pages/` 中维护交互式 GitHub Pages 展示站（支持按分类/权限筛选与搜索全部 MCP 工具、浏览所有 Agent Skills、查看强制频控与安全护栏、一键复制接入配置），不向 Git 提交重复的构建产物。

- **本地预览**：运行 `python3 pages/build.py`，然后直接用浏览器打开 `pages/dist/index.html`（`pages/dist/` 已被 `.gitignore` 忽略）。
- **测试校验**：运行 `python3 -m unittest discover -s pages/tests -v`，校验全部 MCP 工具与 Skill 的自动发现及配置一致性。
- **自动部署**：仓库已配置 `.github/workflows/pages.yml`，在 GitHub 仓库 `Settings → Pages` 中将 Source 设为 **GitHub Actions**，每次推送至 `main` 会自动重新扫描、构建并发布最新版站点。

## 测试

在仓库根目录运行：

```sh
python3 -m unittest discover -s tests -v
```

当前测试使用本地模拟数据，不访问真实接口，也不会生成真实抽奖结果或真实投稿。
MCP 测试单独维护：安装 `acfun-mcp/requirements.txt` 后，在仓库根目录运行 `python3 -m unittest discover -s acfun-mcp/tests -v`。
真实只读接口测试需显式运行 `acfun-mcp/scripts/check_acfun_mcp.py`，详见 [MCP 文档](acfun-mcp/README.md)。
