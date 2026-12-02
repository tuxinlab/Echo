# 贡献指南

感谢有意为 Echo 贡献！这是一个"个人第二大脑"项目，PR 前请读完本文件。

## 开发环境

```bash
# 需要 uv (https://docs.astral.sh/uv/), Python 3.10+
uv sync                 # 安装依赖(含 dev)
uv run pytest -q        # 全量测试(现 375+), 不触网不花钱 —— 提交前必须全绿
uv run ruff check src tests main.py scripts tools   # 必须零告警
```

## 架构速览

分层是本项目的核心资产，请先读 [docs/architecture.md](architecture.md) 与 [docs/adr.md](adr.md)：

- **依赖严格单向**：`api → services → agent → memory/llm → db`。新代码找不到归属层时，说明设计需要重新想。
- **agent/ 不感知持久化**：AgentLoop 产出纯事件流；持久化决策在 services/chat.py。
- **记忆后端可切换**：新记忆能力先确认 local 和 mem0 两个后端都成立，或明确只属于某一后端。
- **HTTP/SSE/WS 契约是公共接口**：改事件名/字段 = 破坏所有客户端，需在 issue 里先讨论。

## 提交规范

- 提交信息用英文 conventional commits（`feat: ...` / `fix: ...` / `refactor(scope): ...`）
- 一个 PR 一件事；重构与功能不混
- 新功能必须带测试（tests/ 里有 FakeGateway / FakeAsyncMemory 模式可复用）
- 中文注释欢迎（项目主要用户是中文社区），但代码标识符用英文

## 报告问题

提 issue 请附：操作系统、Python 版本、`uv run pytest` 结果、相关日志（`server.err.log`）。
**不要把 config.yaml 原样贴出来**——先抹掉 api_key。

## 翻译与文档

README.md（中）/ README.en.md（英）需同步修改；docs/ 新页面在两个 README 里都加链接。
