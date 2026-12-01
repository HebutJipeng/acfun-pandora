# 开发与贡献

用户安装与使用入口见 [README](README.md)。

## 仓库结构

| 目录 | 内容 |
| --- | --- |
| `mcp/` | MCP 入口、实现、依赖、测试、验收脚本和使用文档 |
| `skills/` | 可独立安装的 Skills，各自包含说明、脚本及参考资料 |
| `tests/` | Skills 与分发包测试 |
| `scripts/` | 源码打包等仓库维护脚本 |
| `pages/` | GitHub Pages 构建脚本、配置、样式、交互脚本与测试 |
| `.github/workflows/` | GitHub Actions 工作流 |

MCP 当前通过相对仓库位置复用两个 Skill 的脚本，不能只复制 `mcp/` 运行。修改共享脚本时，需要同时验证 Skills 与 MCP。

## 添加 Skill

在 `skills/` 下创建独立目录，名称使用小写字母、数字和连字符，例如 `acfun-example`：

- 提供 `SKILL.md`，在 YAML frontmatter 中填写 `name` 和 `description`，正文说明适用场景、输入、执行方式及输出。
- 按需添加 `scripts/`、`references/` 或 `assets/`，使用相对路径，避免依赖开发者机器上的绝对路径。
- 在根 README 的使用入口表格中补充入口和运行要求；有可执行逻辑时，在 `tests/` 中添加相应测试。
- 仅提交源码和必要资源；账号凭据、环境变量文件及真实运行产物保留在本地。

新增或修改 MCP 工具、Skill 或对外功能后，按需更新 `pages/config.json`，并完成下述 Pages 测试与构建。

## 测试

安装对应依赖后，在仓库根目录执行：

```sh
# Skills 与分发包
python3 -m unittest discover -s tests -v

# MCP：使用已安装 mcp/requirements.txt 的解释器
mcp/.venv/bin/python -m unittest discover -s mcp/tests -v

# Pages 自动发现与配置一致性
python3 -m unittest discover -s pages/tests -v
python3 pages/build.py
```

自动化测试不访问真实接口、不扫码、不投稿。MCP 完整测试需要安装 MCP SDK；真实只读接口验收需显式运行 `mcp/scripts/check_acfun_mcp.py`，命令与边界见 [MCP 验证说明](mcp/README.md#验证与边界)。

稳定版发布前，还需在明确授权的账号与素材上完成文章、视频投稿至公开页和归档后图片修复的真实验收；如宣称支持 Windows，还需在 Windows 上验证跨进程锁。模拟测试通过不代表这些验收已经完成。

## GitHub Pages

站点自动扫描 MCP 工具与 `skills/*/SKILL.md`，构建产物位于被 Git 忽略的 `pages/dist/`。运行上述构建命令后，可用浏览器打开 `pages/dist/index.html` 本地预览。

在 GitHub 仓库的 `Settings → Pages` 中将 Source 设为 **GitHub Actions**；推送至 `main` 时，`.github/workflows/pages.yml` 会自动测试、构建并部署。请勿提交 `pages/dist/`。

## 本地文件与分发

抽奖文件建议保存在 `draws/`；投稿 Skill 的登录态、素材记录和投稿产物位于该 Skill 的 `data/`。这些目录、根目录 ZIP 分发包、Python 缓存和本地环境变量均由 `.gitignore` 排除。

投稿 Skill 应使用固定源码清单打包，避免带入登录态或素材，见 [分发安装说明](skills/acfun-publisher/README.md#安装)。打包脚本拒绝缺失文件、符号链接和覆盖已有 ZIP。

设计方案、实施计划、Review 和验收报告等过程文档仅保存在本地：一般过程文档放在 `docs/process/`，MCP 过程文档放在 `mcp/docs/process/`，不要使用 `git add -f` 绕过忽略规则。交付文档不链接本地过程文件，提供生成命令即可。
