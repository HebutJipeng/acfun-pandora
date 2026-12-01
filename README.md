![AcFun Pandora 头图](assets/readme-banner.png)

# AcFun Pandora

面向 AcFun（A站）的 MCP 工具与 AI Agent Skills 集合，支持内容查询、评论与弹幕采集、评论抽奖，以及授权后的文章和转载视频投稿。

[功能展示站](https://hebutjipeng.github.io/acfun-pandora/) · [MCP 使用文档](mcp/README.md) · [开发与贡献](CONTRIBUTING.md)

## 选择使用方式

| 你的需求 | 使用入口 | 运行要求 |
| --- | --- | --- |
| 在支持 MCP 的 AI 客户端中搜索内容、读取评论与弹幕、查看账号数据或投稿 | [AcFun MCP](mcp/README.md) | Python 3.10+，安装 MCP 依赖 |
| 根据自然语言规则从评论中抽奖，保存可复核的结果 | [评论抽奖 Skill](skills/acfun-comment-lottery/SKILL.md) | Python 3.10+，仅标准库 |
| 让 Agent 完成扫码登录、素材登记、文章或转载视频投稿及状态查询 | [投稿 Skill](skills/acfun-publisher/README.md) | Python 3.10+，安装 Skill 依赖 |

MCP 提供客户端可调用的工具；Skills 提供 Agent 执行任务的说明与本地脚本，可独立安装，不要求先配置 MCP。两种方式均无需浏览器进程。

## 开始使用

先下载或克隆本仓库，再按所选入口安装。

### 接入 MCP

保留完整仓库，在仓库根目录执行：

```sh
cd mcp
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

在客户端的 MCP 配置中添加以下条目，并替换为本机绝对路径：

```json
{
  "mcpServers": {
    "acfun": {
      "command": "/absolute/path/acfun-pandora/mcp/.venv/bin/python",
      "args": ["/absolute/path/acfun-pandora/mcp/mcp_server.py"]
    }
  }
}
```

Windows 解释器路径使用 `.venv\Scripts\python.exe`。服务由客户端启动，无需另外手动运行。

接入后可以向 AI 提问，例如：“获取这个视频第一个分 P 的弹幕”。默认开放 25 个读取与登录工具，显式启用投稿后共 28 个。完整列表、登录与投稿配置见 [MCP 文档](mcp/README.md)。

### 安装 Skills

1. 将所需的 `skills/<skill-name>/` 源码目录复制到目标 Agent 的 skills 目录，保留脚本和参考文档，排除 `data/`、`.env` 和缓存。
2. 按对应说明安装依赖，并由 Agent 加载 `SKILL.md`。投稿前需扫码登录。
3. 用自然语言描述任务，例如：“从这个视频的评论里抽 3 个人，每个 UID 一次机会”。

Agent 需要具备运行本地命令和访问 AcFun 的能力；不支持自动发现 Skill 时，可让它直接读取 `SKILL.md`。

投稿 Skill 推荐使用纯源码分发包，打包和上手步骤见 [安装说明](skills/acfun-publisher/README.md#安装)；抽奖规则与复核方式见 [评论抽奖说明](skills/acfun-comment-lottery/SKILL.md)。

## 使用边界

- **投稿需要明确授权。** MCP 投稿默认关闭；安装工具或 Skill 不构成发布授权，转载权利由使用者确认。
- **妥善保管本地数据。** 登录态、素材和投稿记录不要提交或分享；MCP 与 Skill 仅在使用同一数据目录时共享相关状态。
- **遵守请求限制。** MCP 强制请求间隔与失败冷却，不自动重试；独立 Skill CLI 不共享其限流状态。不要循环重试或通过多个实例规避限制，详见 [频控规则](mcp/README.md#请求频次与重试强制)。
- **注意能力与验证范围。** 当前不支持发送评论、私信、修改收藏或发布动态；抽奖无法恢复已删除或不可见评论。自动化测试使用模拟数据，不代表真实扫码、投稿或 Windows 实机验收已经完成。

仓库目录、测试命令、添加 Skill 和 GitHub Pages 维护方式见 [开发与贡献](CONTRIBUTING.md)。
