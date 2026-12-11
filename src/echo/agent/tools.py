"""工具注册表: 模型可见的工具 schema + 依赖注入式执行.

工具分两类:
- 记忆类(remember/recall/forget): 委托 MemoryBackend, 引擎自管会话
- 任务类(create/list/update_task): 委托 TaskService(与 HTTP 路由同源)

设计参考 PydanticAI 的依赖注入与 OpenAI Agents SDK 的工具注册:
工具实现不感知 HTTP/流式传输, 只接受纯数据入参、返回可 JSON 序列化的 dict。
"""
from __future__ import annotations

import json

from ..pet.design import merge_design, sanitize_design
from ..pet.prompts import ACTION_LABELS, build_prompt
from ..services.events import EventService, roll_recurring
from ..services.tasks import SNOOZE_PRESETS, TaskService, parse_due, resolve_snooze_preset

# design_pet 的参数 schema(T51): 与 src/echo/pet/design.py 的字段规范一致,
# 合并式语义——LLM 只给要改的字段, 其余沿用当前设计(KuroCat patch_cat 思想)
_PET_DESIGN_PROPS = {
    "name": {"type": "string", "description": "宠物名字, ≤12 字, 如'小黑''大橘'"},
    "body": {"type": "string", "description": "主体毛色, #RRGGBB, 如橘猫 #e8933c"},
    "belly": {"type": "string", "description": "腹部/口鼻浅色, #RRGGBB"},
    "pattern": {"type": "string",
                "enum": ["solid", "tuxedo", "tabby", "calico", "siamese"],
                "description": "花纹: solid 纯色 / tuxedo 白胸白爪(奶牛) / tabby 虎斑条纹 / "
                               "calico 三花斑块 / siamese 暹罗(脸耳尾爪深色)"},
    "pattern_color": {"type": "string", "description": "花纹颜色, #RRGGBB(tabby 条纹/calico 斑块/siamese 重点色)"},
    "ear_inner": {"type": "string", "description": "耳朵内色, 通常粉 #d8a2a0"},
    "eye_left": {"type": "string", "description": "左眼虹膜色, #RRGGBB; 与右眼不同即异瞳"},
    "eye_right": {"type": "string", "description": "右眼虹膜色, #RRGGBB"},
    "pupil": {"type": "string", "enum": ["round", "slit"], "description": "瞳孔: round 圆 / slit 竖缝"},
    "tail": {"type": "string", "enum": ["up", "curled", "fluffy"], "description": "尾巴: up 竖起 / curled 卷起 / fluffy 粗蓬"},
    "chubbiness": {"type": "number", "description": "圆胖度 0.7(瘦)-1.4(圆), 默认 1.0"},
    "spots": {"type": "array", "description": "自定义斑点, 最多 8 个, 元素 {x,y,r,color} 归一化坐标",
              "items": {"type": "object", "properties": {
                  "x": {"type": "number"}, "y": {"type": "number"},
                  "r": {"type": "number"}, "color": {"type": "string"}}}},
}

TOOL_DEFS = [
    {"type": "function", "function": {
        "name": "create_task",
        "description": "为用户创建一条待办。当用户提到要做的事、计划、截止日期或提醒时调用。"
                       "调用前先对照上下文【用户当前待办】: 同一件事已有旧任务(尤其已过期)时改用 update_task 改期, "
                       "不要重复创建; 拿不准新旧是否同一件事时先问用户, 不要擅自改旧任务的时间。"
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
                       "记忆不够用时调用。示例: 用户问'我上次说的那个民宿叫什么来着' → recall(query='民宿')。"
                       "涉及历史变迁的问题(如'我以前是不是喜欢晚上工作''这想法我是什么时候有的')必须 "
                       "include_history=true，返回会带生效时间段和被取代的旧版本。"
                       "在回复里复述本工具召回的记忆时, 同样在该句末尾标注其 id 标记(形如 [m:ab12cd34]), "
                       "界面会渲染成用户可确认的记忆卡片。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索词, 用话题关键词"},
                "limit": {"type": "integer", "description": "返回条数, 默认5"},
                "include_history": {"type": "boolean",
                                    "description": "true=连同已失效的旧记忆及其生效时间段一起返回"
                                                   "(默认只返回现行有效的记忆)"},
            },
            "required": ["query"],
        },
    }},
    {"type": "function", "function": {
        "name": "trends",
        "description": "回顾用户近期的关注点与兴趣趋势。当用户问'我最近都在想/关注什么'"
                       "'我最近对什么感兴趣'或想要阶段性回顾时调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "回看天数, 默认30"},
            },
        },
    }},
    {"type": "function", "function": {
        "name": "profiles",
        "description": "查看已沉淀的用户长期画像(稳定偏好与特质, kind=profile)。当注入的画像不够用,"
                       "或用户问'你知道我有哪些习惯/偏好'时调用——列出的是全部画像, 不按话题检索。",
        "parameters": {"type": "object", "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "list_memories",
        "description": "浏览记忆库: 按类型/状态/关键词过滤列出记忆, 不经相关性检索。"
                       "用户问'我记了哪些东西''有哪些放下的想法'时用; 按话题找用 recall。",
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["fact", "profile", "episode", "intention"],
                         "description": "只看某类: fact=事实/profile=画像/episode=素材/intention=意向"},
                "status": {"type": "string",
                           "enum": ["unconfirmed", "confirmed", "corrected", "rejected",
                                    "unsure", "shelved"],
                           "description": "只看某状态, 如 shelved=已放下的意图"},
                "q": {"type": "string", "description": "内容子串过滤"},
                "limit": {"type": "integer", "description": "返回条数, 默认 20, 上限 100"},
                "include_expired": {"type": "boolean",
                                    "description": "true=连同已失效的旧记忆一起列出"},
            },
        },
    }},
    {"type": "function", "function": {
        "name": "memory_action",
        "description": "对一条记忆执行生命周期动作(与记忆审计页同权)。用户说'那条记对了'"
                       "'先放下那个想法''我还是想做的'时调用。id 用 list_memories/recall "
                       "返回的 8 位短 id; 拿不准就别动手。",
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "记忆 id(8 位短 id 或完整 id)"},
                "action": {"type": "string",
                           "enum": ["confirm", "unsure", "shelve", "revive", "edit"],
                           "description": "confirm=确认属实(可信度加权) / unsure=存疑(降权保留) / "
                                          "shelve=放下(两次自动搁置并退出回访) / revive=复活"
                                          "(恢复重要度、重新进入简报与Today) / edit=修改内容"},
                "content": {"type": "string",
                            "description": "action=edit 时必填: 修改后的一句话(以用户为主体)"},
            },
            "required": ["id", "action"],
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
    {"type": "function", "function": {
        "name": "add_event",
        "description": "记录一件**会在某天发生的事**(时间事实), 与待办不同: 生日/例会/纪念日/"
                       "项目汇报这类'世界的时间', 不是用户要执行的动作。支持周期: 每年生日、每周例会。"
                       "示例: 用户说'9月10日是项目汇报' → add_event(title='项目汇报', at='2026-09-10'); "
                       "'每周一例会' → add_event(title='例会', at='下周一的日期', recur='weekly')",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "事件名称, 一句话"},
                "at": {"type": "string",
                       "description": "发生时间, 格式 YYYY-MM-DD 或 YYYY-MM-DD HH:MM"},
                "recur": {"type": "string",
                          "enum": ["", "weekly", "monthly", "yearly"],
                          "description": "重复周期: 每周/每月/每年(生日、纪念日用 yearly), 留空=单次"},
                "notes": {"type": "string", "description": "补充说明, 可空"},
            },
            "required": ["title", "at"],
        },
    }},
    {"type": "function", "function": {
        "name": "list_events",
        "description": "查看未来的日程/事件(生日、例会等时间事实)。用户问'最近有什么日子''什么时候汇报'时调用。",
        "parameters": {"type": "object", "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "delete_event",
        "description": "删除一条日程/事件。用户说'那个提醒删了吧'时调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "事件 id (list_events 返回的)"},
            },
            "required": ["id"],
        },
    }},
    {"type": "function", "function": {
        "name": "design_pet",
        "description": "捏桌宠(T51): 按用户对外形/花色的描述修改参数猫的设计, 立即生效并热切换。"
                       "合并式——只传要改的字段, 未提到的保持不变。"
                       "示例: 用户说'把猫换成大橘色' → design_pet(body='#e8933c', name='大橘'); "
                       "'想要一只异瞳的三花猫' → design_pet(pattern='calico', eye_left='#7ab3d4', eye_right='#c98d5e')。"
                       "用户描述颜色时自行翻译成 #RRGGBB。",
        "parameters": {
            "type": "object",
            "properties": _PET_DESIGN_PROPS,
        },
    }},
    {"type": "function", "function": {
        "name": "draft_pet_prompt",
        "description": "为'自制动态桌宠'(图生视频路线)撰写五段式生成提示词。当用户想用自己的形象/照片"
                       "做动态桌宠、问你提示词怎么写时调用。产出拿去图生视频平台(豆包/即梦/可灵), "
                       "生成的视频在设置→桌宠→我的素材上传。",
        "parameters": {
            "type": "object",
            "properties": {
                "description": {"type": "string",
                                "description": "宠物的形象描述(品种/毛色/花纹/五官/体型), 一段话; "
                                               "留空则模板按'参考图'措辞(用户已有照片)"},
                "actions": {"type": "array",
                            "items": {"type": "string",
                                      "enum": ["idle", "wander", "run", "click"]},
                            "description": "要生成哪些动作的提示词, 缺省全部四个"},
            },
        },
    }},
]

_KINDS = ("fact", "profile", "episode", "intention")
_MEM_STATUSES = ("unconfirmed", "confirmed", "corrected", "rejected", "unsure", "shelved")
_MEM_ACTIONS = ("confirm", "unsure", "shelve", "revive", "edit")


class ToolRegistry:
    def __init__(self, memory, sessionmaker, cfg=None, hub=None):
        self.memory = memory
        self.tasks = TaskService(sessionmaker)
        # T51 捏宠工具需要写 persona 并广播热切换; 默认 None 保持
        # "纯数据入参"的构造兼容(测试手搓 registry 不带配置时工具明确报错)
        self.cfg = cfg
        self.hub = hub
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
                str(args.get("query", "")), int(args.get("limit", 5) or 5),
                include_history=bool(args.get("include_history")))
        if name == "trends":
            try:
                days = int(args.get("days", 30))
            except (TypeError, ValueError):
                days = 30
            return await self.memory.agent_trends(days=days)
        if name == "profiles":
            rows = await self.memory.profiles()
            return {"ok": True, "profiles": [
                {"id": m.id[:8], "kind": m.kind, "content": m.content,
                 "importance": m.importance,
                 "status": getattr(m, "status", "unconfirmed") or "unconfirmed"}
                for m in rows]}
        if name == "list_memories":
            kind = args.get("kind") if args.get("kind") in _KINDS else None
            status = args.get("status") if args.get("status") in _MEM_STATUSES else None
            try:
                limit = min(max(int(args.get("limit") or 20), 1), 100)
            except (TypeError, ValueError):
                limit = 20
            rows = await self.memory.recent(
                limit=limit, q=(str(args.get("q") or "").strip() or None),
                kind=kind, status=status,
                include_expired=bool(args.get("include_expired")))
            return {"ok": True, "memories": [
                {"id": m.id[:8], "kind": m.kind, "content": m.content,
                 "importance": m.importance,
                 "status": getattr(m, "status", "unconfirmed") or "unconfirmed"}
                for m in rows]}
        if name == "memory_action":
            action = args.get("action")
            if action not in _MEM_ACTIONS:
                return {"ok": False,
                        "error": f"未知动作: {action}(confirm/unsure/shelve/revive/edit)"}
            if action == "edit" and not str(args.get("content") or "").strip():
                return {"ok": False, "error": "edit 需要提供修改后的 content"}
            m = await self.memory.by_ref(str(args.get("id", "")))
            if m is None:
                return {"ok": False, "error": f"记忆不存在: {args.get('id')}"}
            if action == "confirm":
                await self.memory.confirm(m.id)
                return {"ok": True, "id": m.id[:8], "action": action,
                        "note": "已确认属实: 刷新确认时间, 可信度加权"}
            if action == "unsure":
                await self.memory.unsure(m.id)
                return {"ok": True, "id": m.id[:8], "action": action,
                        "note": "已标记存疑: 重要性降档保留, 不删除"}
            if action == "shelve":
                r = await self.memory.shelve(m.id)
                note = ("已搁置: 退出回访与 Today, 记忆库保留, 审计页可复活" if r.get("shelved")
                        else f"已记下一次放下(第 {r.get('shelve_count')} 次): 再放下一次会自动搁置")
                return {"ok": bool(r.get("ok")), "id": m.id[:8], "action": action, "note": note}
            if action == "revive":
                r = await self.memory.revive(m.id)
                return {"ok": bool(r.get("ok")), "id": m.id[:8], "action": action,
                        "mention_count": r.get("mention_count"),
                        "note": "已复活: 恢复重要度、清零放下计数, 重新进入简报与 Today"}
            content = str(args.get("content")).strip()
            emb_fn = getattr(self.memory, "_emb", None)  # local 引擎重嵌; mem0 后端无 _emb,
            emb = await emb_fn(content) if emb_fn else None  # 语义侧由 mem0.update 自行处理
            await self.memory.update_content(m.id, content, embedding=emb)
            return {"ok": True, "id": m.id[:8], "action": action, "note": "内容已更新"}
        if name == "forget":
            return await self.memory.agent_forget(str(args.get("query", "")))

        if name == "add_event":
            at = parse_due(args.get("at"))
            if at is None:
                return {"ok": False, "error": "时间格式: YYYY-MM-DD 或 YYYY-MM-DD HH:MM"}
            svc = EventService(self.tasks.sm)
            e = await svc.create(str(args.get("title", "")), at,
                                 recur=str(args.get("recur") or ""),
                                 notes=str(args.get("notes") or ""),
                                 message_id=message_id)
            return {"ok": True, "id": e.id, "title": e.title,
                    "at": f"{e.at:%Y-%m-%d %H:%M}",
                    "recur": e.recur or None,
                    "note": "已记住这个日子, 到时候我会提醒你" if e.recur == "yearly" else None}
        if name == "list_events":
            # 与 GET /api/events 同规: 先滚动周期事件, 否则存档时刻已过的
            # 循环日程(每周例会等)在两次调度扫描之间会被 at>=t0 过滤成"没有日程"
            await roll_recurring(self.tasks.sm)
            rows = await EventService(self.tasks.sm).list(limit=20)
            return {"ok": True, "events": [
                {"id": e.id[:8], "title": e.title,
                 "at": f"{e.at:%Y-%m-%d %H:%M}" if e.at.time() else f"{e.at:%Y-%m-%d}",
                 "recur": e.recur or None} for e in rows]}
        if name == "delete_event":
            ok = await EventService(self.tasks.sm).delete(str(args.get("id", "")))
            return {"ok": ok, "error": None if ok else "事件不存在"}

        if name == "design_pet":
            # T51 合并式捏猫: 当前设计(空则默认猫) + LLM 给的 patch → 归一 → 落 persona → 热切换
            if self.cfg is None or self.hub is None:
                return {"ok": False, "error": "捏宠不可用: 缺少配置或推送上下文"}
            current: dict = {}
            try:
                current = json.loads(self.cfg.persona.pet_design) if self.cfg.persona.pet_design else {}
            except json.JSONDecodeError:
                current = {}
            design, warns = merge_design(current, args)
            ok, out = sanitize_design(design)
            if not ok:
                return {"ok": False, "error": out}
            self.cfg.apply_edit({"persona": {"pet_mode": "parametric", "pet_design": out}})
            self.cfg.save_to_file()
            await self.hub.broadcast({"type": "config"})  # 桌宠窗口热切换
            applied = json.loads(out)
            return {"ok": True,
                    "name": applied["name"],
                    "applied": {k: applied[k] for k in ("body", "pattern", "eye_left", "eye_right")},
                    "warnings": warns or None,
                    "note": "桌宠已切换为参数猫并热更新"}

        if name == "draft_pet_prompt":
            req_acts = args.get("actions")
            acts = [str(a) for a in req_acts] if isinstance(req_acts, list) else None
            unknown = [a for a in (acts or []) if a not in ACTION_LABELS] if acts else []
            text = build_prompt(str(args.get("description", "")), acts)
            return {"ok": True, "prompt": text,
                    "actions": [a for a in (acts or []) if a in ACTION_LABELS] or list(ACTION_LABELS),
                    "unknown_actions": unknown or None,
                    "note": "提示词与同一张宠物照片一起交给图生视频平台(豆包/即梦/可灵), "
                            "生成的视频在 设置→桌宠→我的素材 按动作上传即生效"}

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
