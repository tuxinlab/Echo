"""工具注册表: 模型可见的工具 schema + 依赖注入式执行.

工具分两类:
- 记忆类(remember/recall/forget): 委托 MemoryBackend, 引擎自管会话
- 任务类(create/list/update_task): 委托 TaskService(与 HTTP 路由同源)

设计参考 PydanticAI 的依赖注入与 OpenAI Agents SDK 的工具注册:
工具实现不感知 HTTP/流式传输, 只接受纯数据入参、返回可 JSON 序列化的 dict。
"""
from __future__ import annotations

from ..services.tasks import SNOOZE_PRESETS, TaskService, parse_due, resolve_snooze_preset

TOOL_DEFS = [
    {"type": "function", "function": {
        "name": "create_task",
        "description": "为用户创建一条待办。当用户提到要做的事、计划、截止日期或提醒时调用。"
                       "示例: 用户说'周五之前把报告发给老板' → create_task(title='把报告发给老板', due_at='本周五的日期')",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "待办标题, 一句话, 以动作为主体"},
                "notes": {"type": "string", "description": "补充说明, 可空"},
                "due_at": {"type": "string",
                           "description": "截止时间, 格式 YYYY-MM-DD 或 YYYY-MM-DD HH:MM, 无明确时间则留空"},
            },
            "required": ["title"],
        },
    }},
    {"type": "function", "function": {
        "name": "list_tasks",
        "description": "查看用户的待办列表。当用户询问今天/本周要做什么、有哪些事没做完时调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["open", "done"],
                           "description": "open=未完成(默认) done=已完成"},
            },
        },
    }},
    {"type": "function", "function": {
        "name": "update_task",
        "description": "更新待办: 完成/放弃/延后/改时间。当用户说'这件事搞定了''那个往后推推'时调用。"
                       "延后优先用 snooze_preset(明天/3天/下周一等), 有明确日期才填 due_at。",
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "待办 id (list_tasks 返回的)"},
                "status": {"type": "string", "enum": ["done", "dropped", "open"]},
                "due_at": {"type": "string", "description": "新截止时间, 同 create_task 格式"},
                "snooze_days": {"type": "number", "description": "延后天数"},
                "snooze_preset": {"type": "string",
                                  "enum": ["tomorrow", "3d", "weekend", "next_monday"],
                                  "description": "延后预设: 用户说'推到明天/3天/周末/下周一'时用, "
                                                 "比手算日期可靠"},
            },
            "required": ["id"],
        },
    }},
    {"type": "function", "function": {
        "name": "remember",
        "description": "把关于用户的重要信息存入长期记忆。当用户明确说'记住这个'，或你判断某信息"
                       "长期有价值且值得立即确保记住时调用。日常对话无需每次调用——系统会自动抽取，"
                       "只在重要或用户要求时用。",
        "parameters": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "一句话, 以用户为主体, 如'用户的女儿小名叫糖糖'"},
                "kind": {"type": "string", "enum": ["fact", "profile", "episode", "intention"],
                         "description": "profile=稳定偏好特质, fact=事实/计划, episode=素材碎片, "
                                        "intention=以后想做的意向(未排期的愿望)"},
                "importance": {"type": "integer", "description": "1-10, 核心信息7-10, 一般4-6, 琐事1-3"},
            },
            "required": ["content"],
        },
    }},
    {"type": "function", "function": {
        "name": "recall",
        "description": "主动检索长期记忆。当你需要回忆与当前话题相关的用户往事/偏好/细节，而系统注入的"
                       "记忆不够用时调用。示例: 用户问'我上次说的那个民宿叫什么来着' → recall(query='民宿')",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索词, 用话题关键词"},
                "limit": {"type": "integer", "description": "返回条数, 默认5"},
            },
            "required": ["query"],
        },
    }},
    {"type": "function", "function": {
        "name": "forget",
        "description": "删除一条已失效或错误的记忆。当用户纠正'我早就不在那家公司了'时调用，"
                       "系统会按描述定位最匹配的一条删除。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "要忘记的内容描述"},
            },
            "required": ["query"],
        },
    }},
]

_KINDS = ("fact", "profile", "episode", "intention")


class ToolRegistry:
    def __init__(self, memory, sessionmaker):
        self.memory = memory
        self.tasks = TaskService(sessionmaker)
        self.defs = TOOL_DEFS

    async def execute(self, name: str, args: dict,
                      message_id: str | None = None) -> dict:
        """执行一个工具调用, 返回可 JSON 序列化的结果(回填给模型)."""
        if name == "remember":
            kind = args.get("kind") if args.get("kind") in _KINDS else "fact"
            try:
                importance = int(args.get("importance", 5))
            except (TypeError, ValueError):
                importance = 5
            return await self.memory.agent_remember(
                str(args.get("content", "")).strip(), kind, importance)
        if name == "recall":
            return await self.memory.agent_recall(
                str(args.get("query", "")), int(args.get("limit", 5) or 5))
        if name == "forget":
            return await self.memory.agent_forget(str(args.get("query", "")))

        if name == "create_task":
            t = await self.tasks.create(
                str(args.get("title", "")), notes=str(args.get("notes") or ""),
                due_at=parse_due(args.get("due_at")), message_id=message_id)
            return {"ok": True, "id": t.id, "title": t.title,
                    "due_at": f"{t.due_at:%Y-%m-%d %H:%M}" if t.due_at else None}
        if name == "list_tasks":
            rows = await self.tasks.list(status=args.get("status", "open"))
            return {"ok": True, "tasks": [
                {"id": t.id[:8], "title": t.title,
                 "due_at": f"{t.due_at:%Y-%m-%d %H:%M}" if t.due_at else None}
                for t in rows]}
        if name == "update_task":
            preset = args.get("snooze_preset")
            due_at = parse_due(args.get("due_at"))
            explicit_postpone = False
            if due_at is None and preset:
                if preset not in SNOOZE_PRESETS:
                    return {"ok": False, "error": f"未知延后预设: {preset}"}
                due_at = resolve_snooze_preset(preset)
                explicit_postpone = True  # 用户明确说"推到明天/下周一" → 必计一次延后
            t = await self.tasks.update(
                str(args.get("id", "")),
                status=args.get("status") or None,
                due_at=due_at,
                snooze_days=(float(args["snooze_days"])
                             if args.get("snooze_days") is not None else None),
                explicit_postpone=explicit_postpone)
            if t is None:
                return {"ok": False, "error": f"待办不存在: {args.get('id')}"}
            return {"ok": True, "id": t.id, "title": t.title, "status": t.status,
                    "due_at": f"{t.due_at:%Y-%m-%d %H:%M}" if t.due_at else None}
        return {"ok": False, "error": f"未知工具 {name}"}
