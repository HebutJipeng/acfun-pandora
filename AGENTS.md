# 仓库约定

- 设计方案、实施计划、Review 记录、验收报告等过程文档仅保存在本地，不提交到 Git。新增过程文档统一放在 `docs/process/`，不要使用 `git add -f` 绕过忽略规则。
- `README.md`、`acfun-mcp/README.md`、skill 使用说明和接口参考属于交付文档，可以正常提交。
- GitHub Pages 展示站源码、配置、样式、交互脚本与测试统一维护在 `pages/`（`build.py`、`config.json`、`styles.css`、`app.js`、`tests/`），构建产物 `pages/dist/` 仅用于本地预览并由 `.gitignore` 忽略；`.github/workflows/pages.yml` 会在推送至 `main` 时自动测试、构建并部署。
- **每次新增或修改 MCP 工具、Skill 或对外功能后，必须同步维护 GitHub Pages**：按需更新 `pages/config.json` 中的工具分类/示例、Skill 说明或功能演进，并运行 `python3 -m unittest discover -s pages/tests -v` 与 `python3 pages/build.py` 验证自动发现与构建通过。
- MCP 专用代码、依赖、测试和验收脚本统一放在 `acfun-mcp/`；MCP 过程文档放在 `acfun-mcp/docs/process/`，仅保留在本地。
- 自动验收生成的 `docs/*-validation.*`、`docs/*-report.*` 不提交。交付文档不要链接仅存在于本地的过程文档；提供生成命令即可。
