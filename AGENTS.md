# 仓库约定

- 设计方案、实施计划、Review 记录、验收报告等过程文档仅保存在本地，不提交到 Git。新增过程文档统一放在 `docs/process/`，不要使用 `git add -f` 绕过忽略规则。
- `README.md`、`acfun-mcp/README.md`、skill 使用说明和接口参考属于交付文档，可以正常提交。
- MCP 专用代码、依赖、测试和验收脚本统一放在 `acfun-mcp/`；MCP 过程文档放在 `acfun-mcp/docs/process/`，仅保留在本地。
- 自动验收生成的 `docs/*-validation.*`、`docs/*-report.*` 不提交。交付文档不要链接仅存在于本地的过程文档；提供生成命令即可。
