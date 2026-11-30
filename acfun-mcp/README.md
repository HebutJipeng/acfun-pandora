# AcFun MCP

参考 bilibili-mcp 的 FastMCP + stdio 结构，将本仓库已有的 AcFun HTTP 能力接入 MCP 客户端。
需要 Python 3.10+；使用 AcFun 网页接口、扫码接口及创作者中心接口，无需浏览器进程。
默认开放 25 个读取和登录工具；本机操作者显式启用投稿后共 28 个工具。
公开查询无需登录，收藏、关注动态、观看历史和投稿等账号功能需要登录。

本目录集中维护 MCP 的入口、代码、依赖、测试、验收脚本和使用说明。
底层复用同一仓库中的 `../skills/acfun-publisher/scripts/` 与 `../skills/acfun-comment-lottery/scripts/`，需要保留这两个兄弟目录。

```text
acfun-mcp/
├── README.md
├── requirements.txt
├── mcp_server.py
├── acfun_mcp/
│   ├── backend.py
│   ├── transport.py
│   └── security.py
├── assets/                   # 默认允许的本地素材目录，内容不提交
├── scripts/check_acfun_mcp.py
├── tests/
└── docs/process/             # 本地过程文档，不提交
```

## 请求频次与重试（强制）

为减少对 AcFun 官方服务的负担，MCP 在代码层固定以下限制，工具参数和环境变量不能调低阈值。
这些是本项目主动采用的保守规则，不是 AcFun 官方公布的配额。

| 情况 | 强制限制 |
| --- | --- |
| 正常请求 | 共用一个发送通道，前一次发送返回后至少间隔 **2 秒**；最快不超过 **0.5 次/秒**，不允许突发连发 |
| 并发工具调用 | 排队通过同一个限制器，不按工具或域名分别计算额度 |
| 第一次连续失败 | 暂停请求 **15 秒** |
| 第二次连续失败 | 暂停请求 **30 秒** |
| 第三次连续失败 | 暂停请求 **5 分钟**，冷却后才允许新一轮；成功请求会重置连续失败计数 |
| HTTP 429 / 503 | 至少暂停 **60 秒**；服务端 `Retry-After` 更长时按更长时间等待，兼容秒数和 HTTP 日期 |
| HTTP 403 / 验证码错误 `400002` | 至少暂停 **5 分钟**；验证码需人工处理，不得循环尝试 |
| 平台限频错误 `result=12` | 至少暂停 **60 秒** |

正常的 2 秒间隔由程序等待；失败冷却期间直接返回工具错误和剩余等待秒数，不向服务器发送请求，也不会自动睡眠后重试。
HTTP 层没有自动重试：连续失败只允许在冷却后进行下一次尝试，第三次失败后必须暂停 5 分钟。
连续失败计数针对网络异常、失败的 HTTP 状态及平台业务错误；参数错误和本地结果校验不计入网络失败次数。
不应让 AI 或外部脚本自动循环重试；请求内容不变且没有新依据时应停止，并告知用户原因。
HTTP 429 / 503 或验证码限制如与连续失败限制同时生效，以更长的冷却为准。

限制按底层 HTTP 请求计数，覆盖公开查询、登录轮询、私有读取、创作者中心和 CDN 上传分片。
一次工具调用可能产生多个请求，例如弹幕需要先取详情再查询分 P，所有内部请求同样受限。
MCP 禁止 HTTP 自动重定向和图片上传自动换节点重试，避免产生隐藏请求；投稿结果不明确时仍必须先核对历史，禁止盲目重发。
扫码登录使用长轮询，会占用共享发送通道，不要在等待扫码期间并行催发其他查询。

限制由同一 MCP 进程内所有工具共享，真实接口验收脚本也使用该限制器；不同进程和独立 skill CLI 不共享状态。
同一账号不要同时启动多个实例，不得通过另开进程、切换工具、修改参数或重启服务规避限制。
调用方即使收到冷却错误，也应等完整冷却时间后再决定是否重试。

## 安装与启动

在仓库根目录进入本目录后执行：

```sh
cd acfun-mcp
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python mcp_server.py
```

Windows 的虚拟环境解释器为 `.venv\Scripts\python.exe`。本次验证环境为 macOS，尚未完成 Windows 实机验证。

服务使用 stdin/stdout 传输 MCP 消息，由客户端启动并保持进程运行；直接运行后等待输入是正常行为。
不需要同时手动启动另一份服务，也没有 HTTP 端口。首次启动不登录、不投稿、不读取浏览器配置。

## 接入客户端

适用于支持 stdio MCP 的客户端。在其 MCP 配置中添加下列条目，将两个路径替换成此仓库的绝对路径：

```json
{
  "mcpServers": {
    "acfun": {
      "command": "/absolute/path/acfun-pandora/acfun-mcp/.venv/bin/python",
      "args": ["/absolute/path/acfun-pandora/acfun-mcp/mcp_server.py"]
    }
  }
}
```

客户端必须使用安装了本目录 `requirements.txt` 依赖的 Python；也可以复用已安装这些依赖的旧虚拟环境。
服务不依赖客户端工作目录。旧配置的脚本路径必须改为 `acfun-mcp/mcp_server.py`，不能只复制该脚本而省略实现目录或共享 skill。

使用 Inspector 调试：

```sh
npx @modelcontextprotocol/inspector /absolute/path/acfun-pandora/acfun-mcp/.venv/bin/python /absolute/path/acfun-pandora/acfun-mcp/mcp_server.py
```

## 工具

下表列出全部能力，其中 `acfun_register_assets`、`acfun_publish_article`、`acfun_upload_video` 默认不注册，启用方式见“投稿权限与文件边界”。

| 工具 | 用途 | 登录 |
| --- | --- | --- |
| `acfun_login` | 生成 AcFun App 扫码二维码，返回 MCP 原生图片 | 否 |
| `acfun_login_check` | 长轮询扫码/确认，成功后保存本地凭证 | 否 |
| `acfun_check_credential` | 通过当前用户接口验证凭证 | 是 |
| `acfun_search` | 关键词搜索视频、分页、平台排序 | 否 |
| `acfun_video_info` | 视频简介、UP 主、统计、分 P | 否 |
| `acfun_article_info` | 文章详情和正文 | 否 |
| `acfun_moment_info` | 动态详情 | 否 |
| `acfun_comments` | 一页一级评论 | 否 |
| `acfun_comment_replies` | 指定根评论的楼中楼分页 | 否 |
| `acfun_crawl` | 最多 10 个搜索结果及各一页评论 | 否 |
| `acfun_channels` | 投稿分区和文章分类 | 是 |
| `acfun_my_contributions` | 自己的文章/视频投稿历史 | 是 |
| `acfun_contribution_status` | 审核状态及通过后的公开链接 | 是 |
| `acfun_register_assets` | 在本地登记来源、图片和 MP4 素材 | 否 |
| `acfun_publish_article` | 真实投稿文章 | 是 |
| `acfun_upload_video` | 真实投稿 1–10 个 MP4 分 P 的转载视频 | 是 |
| `acfun_rank` | 全站/分区榜；日榜、三日榜、周榜 | 否 |
| `acfun_hot_search` | 热搜、趋势词和默认搜索词 | 否 |
| `acfun_latest_videos` | 最新活跃视频和游标分页 | 否 |
| `acfun_user_info` | UP 主资料、粉丝数、关注数 | 否 |
| `acfun_user_feed` | UP 主全部动态、视频或文章投稿 | 否 |
| `acfun_danmaku` | 指定分 P 的弹幕列表和游标分页 | 否 |
| `acfun_favorite_lists` | 当前账号的视频收藏夹列表 | 是 |
| `acfun_favorite_folder_info` | 收藏夹详情 | 是 |
| `acfun_favorite_content` | 收藏的视频、文章、番剧或合辑 | 是 |
| `acfun_follow_feed` | 关注动态流 | 是 |
| `acfun_feed_square` | 动态广场 | 是 |
| `acfun_browse_history` | 观看历史 | 是 |

内容工具接受纯数字 ID、`ac123` / `am123` 或对应的完整 `https://www.acfun.cn/...` 内容链接；链接需去掉查询参数和锚点。
ID 参数使用字符串；`user_id` 填 UID，`folder_id` 填收藏夹 ID，`root_id` 填根评论 ID，不要与 AC 号混用。
视频评论可省略 `content_type`，默认 `video`；文章和动态评论必须分别指定 `article`、`moment`。
搜索每页 30 条，`limit` 只截取当前页；需要逐条完整遍历时使用 `limit=30`。
评论接口可能忽略请求数量。`page_count` 表示平台本页实际条数，`truncated=true` 时用更大的 `limit`（最多 100）
重读同一页，再按 `has_more` 和 `total_pages` 翻页；`has_more=false` 不代表当前页未截断。
文章正文按原顺序返回在 `parts[].content` 中，可能包含 HTML。采集结果来自实时可见内容，不包含已删内容，也不是原子快照。
视频和文章详情直接调用 JSON 接口，不依赖 HTML 中的变量。动态正文使用 `text`，图片保留在 `imgs` / `imgInfos`。

新工具的分页约定：

- `acfun_user_feed` 的 `content_type` 为 `all`、`video`、`article`；使用 `/feed/profile`，不使用实测 404 的 `/user/resource/profile`。
- 游标工具返回 `next_cursor` 和 `has_more`。下一页须原样传回游标，不能自行递增；`no_more` 是结束标记。
- `acfun_danmaku` 的 `source_id` 是 AC 号，`part` 从 1 开始，工具解析分 P 视频 ID 后再查询弹幕；`position` 保留平台原始毫秒单位。
- `acfun_favorite_content(content_type="video")` 必须提供 `folder_id`，先用 `acfun_favorite_lists` 获取；其他收藏类型不需要该参数。
- `acfun_rank.period` 为 `DAY`、`THREE_DAYS`、`WEEK`，周榜不等同于 B站“每周必看”。

## 调用参数

下表为 MCP 工具接收的参数。必填参数没有默认值，可选参数使用表中默认值；标签、图片和视频列表均为数组。

| 工具 | 必填参数 | 可选参数（默认值） |
| --- | --- | --- |
| `acfun_login` | 无 | 无 |
| `acfun_login_check` | 无 | 无 |
| `acfun_check_credential` | 无 | 无 |
| `acfun_search` | `keyword` | `page=1`、`limit=10`、`sort=1` |
| `acfun_video_info` | `source_id` | 无 |
| `acfun_article_info` | `source_id` | 无 |
| `acfun_moment_info` | `source_id` | 无 |
| `acfun_comments` | `source_id` | `content_type="video"`、`page=1`、`limit=30` |
| `acfun_comment_replies` | `source_id`、`root_id` | `content_type="video"`、`page=1`、`limit=30` |
| `acfun_crawl` | `keyword` | `max_videos=3`、`comments_per_video=20` |
| `acfun_channels` | 无 | 无 |
| `acfun_my_contributions` | 无 | `content_type="video"`、`page=0`、`keyword=""` |
| `acfun_contribution_status` | `source_id` | `content_type="video"` |
| `acfun_register_assets` | `post_id`、`source_url` | `images=null`、`videos=null` |
| `acfun_publish_article` | `post_id`、`draft_path`、`description`、`tags`、`images`、`source_url` | `category="新闻资讯"`、`creation_type=3` |
| `acfun_upload_video` | `post_id`、`draft_path`、`tags`、`video_paths`、`cover_path`、`source_url`、`category` | `reuse_uploaded=false` |
| `acfun_rank` | 无 | `channel_id=0`、`period="DAY"`、`limit=10` |
| `acfun_hot_search` | 无 | 无 |
| `acfun_latest_videos` | 无 | `channel_id=0`、`cursor=""`、`limit=10` |
| `acfun_user_info` | `user_id` | 无 |
| `acfun_user_feed` | `user_id` | `content_type="all"`、`cursor="0"`、`limit=20` |
| `acfun_danmaku` | `source_id` | `part=1`、`cursor="1"`、`limit=100` |
| `acfun_favorite_lists` | 无 | 无 |
| `acfun_favorite_folder_info` | `folder_id` | 无 |
| `acfun_favorite_content` | 无；默认查询视频时需提供 `folder_id` | `content_type="video"`、`folder_id=null`、`page=1`、`limit=20` |
| `acfun_follow_feed` | 无 | `cursor="0"`、`limit=20` |
| `acfun_feed_square` | 无 | `cursor=""`、`limit=20` |
| `acfun_browse_history` | 无 | `page=1`、`limit=20` |

参数范围与取值：

- `page` 为 1–1000；只有 `acfun_my_contributions.page` 从 0 开始，范围为 0–1000。
- 搜索、榜单、最新活跃视频和收藏内容的 `limit` 为 1–30；评论为 1–100；弹幕为 1–200；UP 主动态、关注动态、动态广场和历史为 1–50。
- `acfun_search.sort` 为平台排序值 1–5；`acfun_crawl.max_videos` 为 1–10，`comments_per_video` 为 1–100。
- `channel_id=0` 表示全站，范围为 0–100000；`part` 为 1–1000，且不能超过视频实际分 P 数量。
- `cursor` 为字符串，最多 256 字符。不同工具的初始游标不同，以参数表为准。
- `acfun_user_feed.content_type` 为 `all`、`video`、`article`；收藏内容为 `video`、`article`、`bangumi`、`album`；投稿历史和审核状态为 `video`、`article`。

## 弹幕获取示例

向 AI 发送视频链接并要求“获取这个视频第 1 个分 P 的弹幕”，或调用 `acfun_danmaku`，参数如下：

```json
{
  "source_id": "https://www.acfun.cn/v/ac49026383",
  "part": 1,
  "cursor": "1",
  "limit": 100
}
```

返回结构如下，示例内容仅用于说明字段：

```json
{
  "items": [
    {
      "danmakuId": 123,
      "body": "示例弹幕",
      "position": 5392,
      "mode": 1,
      "color": 16777215,
      "size": 25,
      "createTime": 1795768753018
    }
  ],
  "next_cursor": "no_more",
  "has_more": false,
  "total": 1,
  "video_id": "39391595"
}
```

`position=5392` 表示视频播放至 5.392 秒时出现；`createTime` 是弹幕发送时刻的 Unix 毫秒时间戳，两者含义不同。
`total` 来自平台的 `totalCount`，不一定等于本页 `items` 条数。返回顺序由平台决定，需要按视频出现时间展示时可按 `position` 排序。
`has_more=true` 时，把 `next_cursor` 原样放入下一次调用的 `cursor`，保留相同 `source_id` 和 `part`；为 `false` 时停止翻页。
`video_id` 是工具自动解析的分 P ID，不需要调用者事先提供。

## 扫码登录

向 AI 说“登录 AcFun”，由其调用 `acfun_login` 并展示图片，用 AcFun App 扫码确认，然后调用 `acfun_login_check`。
`no_session` 表示尚未生成二维码；`confirming` 表示需要继续调用；`done` 表示已验证并保存；`timeout` 时重新生成。
扫码接口采用长轮询，客户端工具超时建议至少 150 秒。重新调用 `acfun_login` 会替换当前二维码，旧凭证不会阻止重新登录。
客户端无法展示 MCP 图片时，可使用原有备用入口：

```sh
.venv/bin/python ../skills/acfun-publisher/scripts/acfun_auth.py login
```

与投稿 skill 共用 `skills/acfun-publisher/data/acfun-session.json`，MCP 写入时原子替换并使用权限 `600`。
凭证不作为工具参数或返回值。进程首次启动时沿用原有 `ACFUN_COOKIE` → 投稿 skill 的 `.env` → 会话文件的优先级。
通过 MCP 扫码成功后，该进程的读取和投稿统一使用刚验证的新 Cookie，旧环境变量不会使它继续操作旧账号。
重启服务或使用独立 CLI 时仍遵循原有优先级；如需持久切换账号，应在本机清除旧覆盖值，不要在聊天中发送 Cookie。
扫码和手机确认分别计时，临近过期扫码成功后仍可请求确认结果。

## 投稿流程

### 投稿权限与文件边界

投稿和素材登记默认关闭，调用方不能通过工具参数打开。需要由本机操作者在 MCP 启动配置的 `env` 中显式设置：

```json
{
  "ACFUN_MCP_ENABLE_WRITES": "1",
  "ACFUN_MCP_ASSET_ROOT": "/absolute/path/to/approved-assets"
}
```

以上对象放在 `mcpServers.acfun.env` 下，然后重启 MCP。启用后客户端仍应对每次投稿保留人工审批。
未设置 `ACFUN_MCP_ASSET_ROOT` 时只允许本目录 `assets/` 下的文件；不要把用户主目录或仓库根目录作为素材目录。
将用户明确选择的素材和草稿先放入该目录，再登记和投稿。共享 skill 的登录态和记录目录不属于默认素材目录。

- 图片、视频、封面和草稿必须位于允许目录内；符号链接解析后也必须仍在目录内。
- 不允许使用隐藏文件或隐藏目录中的素材。
- 图片限 JPG/JPEG、PNG、GIF，最大 12 MB、4000 万像素，并检查实际格式与扩展名一致。
- 草稿限 UTF-8 的 `.txt` / `.md`，最大 1 MiB。
- 视频限 `.mp4`，检查 MP4 文件头；这不代替完整的视频解码或转码验证。

文件校验在登记和实际投稿时都会执行，不能仅靠同一个调用方自行登记文件来取得访问权限。
这些是 MCP 的应用层边界，不替代操作系统权限；素材目录应由可信操作者维护。

### 执行与取消

取消工具调用会通知后台任务，在后续上传、最终提交及等待限速结束后检查，阻止尚未发送的请求。
已发送给官方的请求不能撤回：如果返回成功，仍保存 AC 号；如果结果无法确认，保留待核对状态，不自动重发。
需要停止时使用客户端的工具取消功能，不要仅关闭展示窗口后假设已经撤稿。

实现保留素材白名单、来源核对、跨进程锁、同名稿件检查和投稿结果不明确时禁止重复提交的现有机制。
同一账号的文章、视频投稿共用跨进程锁，覆盖历史检查、上传和最终提交；并发调用直接拒绝，不排队重发。
MCP 与共享同一 skill 数据目录的 CLI 共用 `skills/acfun-publisher/data/publications/` 下的投稿账本，以 UID 摘要区分账号，不保存 Cookie。
账本在最终提交前记录状态，阻止同类同名稿件或相同内容换 `post_id` 再发；仅修改标题或文件路径也不能绕过内容指纹。
文章指纹包含正文与图片内容，视频指纹包含视频文件内容。提交中、结果不明、验证码和已提交的记录都会阻止重复提交；确认请求未发出的取消允许重试。
账本仅覆盖启用此保护后的本地提交，旧稿仍由远端历史检查辅助识别。不要删除账本或更换数据目录来重试结果不明的投稿；多台机器之间不共享该保护。
安装或接入服务不构成投稿授权；AI 只有在用户明确要求发布时才应调用发布工具，客户端可对写工具单独设置审批。

1. 调用 `acfun_register_assets` 登记唯一 `post_id`、HTTPS 来源 URL、图片和视频的本地路径。
2. 准备 UTF-8 草稿文件，第一行标题，其余为正文或视频简介。文章图片使用 `[[IMAGE_1]]`、`[[IMAGE_2]]` 占位。
3. 使用同一 `post_id` 调用发布工具，提供已登记的文件和匹配的来源 URL。
4. 返回 `submitted` 仅代表提交成功，再调用 `acfun_contribution_status` 查看审核状态。

文章至少一张图片、非空摘要和标签；`creation_type=1` 为原创、`3` 为转载，默认转载。
视频支持 MP4，必须提供已登记图片封面；`category` 为 `主分区/子分区`，通过 `acfun_channels` 查询实际名称。
现有视频工作流用于转载，必须提供来源 URL。MCP 不提供绕过验证码或自动重试结果不明投稿的入口。
视频已上传、但封面等后续步骤失败时，可显式传入 `reuse_uploaded=true`；复用前校验视频文件摘要和账号会话。
该参数不会绕过重复投稿、验证码或结果不明确时的停止机制。
来源记录不等于转载授权，使用者需确认素材权利。

## 错误与结果处理

参数不合法、凭证失效、HTTP 错误或接口结构异常会作为 MCP 工具错误返回，不能解释为“没有数据”。
扫码、会员及上传请求的网络异常仅返回错误类型，隐藏原始请求 URL、Cookie、扫码签名和上传令牌；仍执行原有冷却限制，不自动重试。
收到“请求已暂停”时应停止后续批量调用，等待提示的剩余时间，不要改用其他工具继续请求。
`acfun_crawl` 会逐视频返回 `error`；应检查顶层 `complete` 和各项结果，不能把部分失败当作采集成功。
采集工具不保存结果文件。需要导出时由调用方保存返回数据；素材登记、扫码成功和投稿流程会写入本地状态。

## 验证与边界

以下命令在 `acfun-mcp/` 内执行；在仓库根目录运行时将测试路径改为 `acfun-mcp/tests`。

```sh
.venv/bin/python -m unittest discover -s tests -v
```

测试使用模拟数据和真实 MCP SDK 验证工具注册、原生图片、stdio 初始化及错误调用，不访问真实接口、不扫码、不投稿。
未安装 MCP SDK 时，旧 Python 环境运行全套测试会跳过协议测试；完整验收须用上述虚拟环境运行。

真实接口验收脚本为显式运行，不属于单元测试：

```sh
# 仅公开读取
.venv/bin/python scripts/check_acfun_mcp.py
# 使用已有登录态测试私有读取；生成二维码后丢弃，不扫码、不保存新凭证
.venv/bin/python scripts/check_acfun_mcp.py --authenticated --qr --output docs/process/acfun-mcp-validation.json
```

验收报告由上述命令生成，仅保存在本地，不提交到 Git。报告记录检查时间、通过/失败/不可用状态，不包含 Cookie、账号内容或私有列表。
脚本按接口和参数组合执行检查，检查项数不等于工具数量；空楼中楼也可以通过结构检查，不能据此推断该样本包含回复。
`--qr` 只验证二维码图片生成，不执行扫码确认；没有 `--authenticated` 时不会测试账号私有读取。
`/clock/r` 在已登录状态下返回 `result=0`，但缺少 `unReadCount`，标记为不可用，不注册未读计数工具，也不把缺失字段解释为零条未读。

没有实现字幕转写、评论发送、私信、通知明细、收藏修改或动态发布；这些写入或协议能力未做真实验收，不作为已验证功能注册。
视频投稿目前仅支持转载，封面必须显式提供，没有原创视频投稿或自动截取封面的工具参数。
AcFun 接口不是稳定的第三方开放平台契约，返回结构或风控变化时工具会报告错误。
真实扫码与发布至公开页需要使用者在自己的账号上验收；单元测试通过不代表真实投稿验收完成。
