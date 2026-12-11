# 贡献指南

感谢有意为 Echo 贡献！这是一个"个人第二大脑"项目，PR 前请读完本文件。

## 开发环境

```bash
# 需要 uv (https://docs.astral.sh/uv/), Python 3.10+
uv sync                 # 安装依赖(含 dev)
uv run pytest -q        # 全量测试(现 510+), 不触网不花钱 —— 提交前必须全绿
uv run ruff check src tests main.py scripts tools   # 必须零告警
```

## 架构速览

分层是本项目的核心资产，请先读 [docs/architecture.md](architecture.md) 与 [docs/adr.md](adr.md)：

- **依赖严格单向**：`api → services → agent → memory/llm → db`。新代码找不到归属层时，说明设计需要重新想。
- **agent/ 不感知持久化**：AgentLoop 产出纯事件流；持久化决策在 services/chat.py。
- **记忆后端可切换**：新记忆能力先确认 local 和 mem0 两个后端都成立，或明确只属于某一后端。
- **HTTP/SSE/WS 契约是公共接口**：改事件名/字段 = 破坏所有客户端，需在 issue 里先讨论。

## 提交规范

- 提交信息格式 `type(scope): 中文描述`：type 用英文（feat/fix/docs/refactor/chore），scope 可选，描述用中文；涉及任务卡时引用 [TASKS.md](../TASKS.md) 的 T 号（如 `feat(desktop): T54 ...`）
- 一个 PR 一件事；重构与功能不混
- 新功能必须带测试（tests/ 里有 FakeGateway / FakeAsyncMemory 模式可复用）
- 中文注释欢迎（项目主要用户是中文社区），但代码标识符用英文

## 报告问题

提 issue 请附：操作系统、Python 版本、`uv run pytest` 结果、相关日志（`server.err.log`）。
**不要把 config.yaml 原样贴出来**——先抹掉 api_key。

安全漏洞请勿公开提 issue，走 GitHub Security Advisories 私密入口：
https://github.com/tuxinlab/Echo/security/advisories/new
行为问题（骚扰/不当言行）同样通过该入口报告，约定见 [CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md)。

## 翻译与文档

README.md（中）/ README.en.md（英）需同步修改；docs/ 新页面在两个 README 里都加链接。

## 发版流程（维护者）

1. 版本号相关文件改成一致：`pyproject.toml`、`src/echo/__init__.py`、`uv.lock`、
   `desktop/package.json`（`package-lock.json` 同步）、
   `desktop/src-tauri/Cargo.toml`（`Cargo.lock` 同步）与 `desktop/src-tauri/tauri.conf.json`
2. 更新 [CHANGELOG.md](../CHANGELOG.md)：把当次变更整理为正式版本号 + 日期的小节
3. 提交版本统一改动
4. `git tag -a vX.Y.Z` 并推送
5. GitHub Actions（`desktop.yml`）在 `v*` tag 自动构建 NSIS 安装包并发布 Release
6. 确认 Release 资产含 `Echo_<版本>_x64-setup.exe`（桌面壳更新器按 GitHub Releases API
   取最新 release 选包并校验 sha256 digest）
7. 仓库公开后在 Settings → Code security 开启 Private vulnerability reporting，
   并用一个**非协作者**账号登录确认 `/security/advisories/new` 出现报告表单
   （匿名访问只会 302 到登录页，测不出开关状态；漏洞与行为投诉的统一入口）
