"""MCP 出口(T31): 把 Echo 的记忆与待办暴露为 MCP 工具, 第二大脑对外开放.

协议: MCP Streamable HTTP 传输(POST + JSON-RPC 2.0, 响应用 application/json;
无会话状态, 不发 SSE 流——工具调用是纯请求/响应, 符合规范的最小实现)。
鉴权: 挂在 /api 路由树内, 复用 require_auth(Bearer 头或 ?token= 查询参数)。
默认关闭(config.mcp.enabled); 开关在 设置 → 连接与安全, handler 运行时读配置, 改完即时生效
(T55: 不再是启动时决定挂不挂)。Echo 自身体验不依赖本模块。

工具直接委托 agent.tools.ToolRegistry——与聊天内智能体同一套实现,
外部 AI 前端(如 Claude Desktop 经 mcp-remote/连接器)与 Echo 的对话共享同一记忆。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from ... import __version__
from ..deps import get_state
from ..state import AppState

router = APIRouter()

_PROTOCOL_VERSION = "2024-11-05"
_SUPPORTED_PROTOCOLS = {_PROTOCOL_VERSION}  # 客户端声明在其中则沿用, 否则回落本实现支持的版本

_TOOLS = [
    {
        "name": "echo_remember",
        "description": "把关于用户的重要信息存入 Echo 长期记忆(个人第二大脑)。"
                       "适合: 用户让你'记住…', 或值得长期记住的事实/偏好/意向。"
                       "注意: 周期性日程(例会/生日/纪念日/到点要做的事)不用本工具——"
                       "记忆不会被提醒, 那类用 echo_add_event(支持 weekly/monthly/yearly 到点提醒)。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "一句话, 以用户为主体, 如'用户的女儿小名叫糖糖'"},
                "kind": {"type": "string",
                         "enum": ["fact", "profile", "episode", "intention"],
                         "description": "profile=稳定偏好特质, fact=事实/计划, episode=素材碎片, "
                                        "intention=以后想做的意向"},
                "importance": {"type": "integer", "description": "1-10, 核心 7-10, 一般 4-6, 琐事 1-3"},
            },
            "required": ["content"],
        },
    },
    {
        "name": "echo_recall",
        "description": "检索 Echo 的用户长期记忆(第二大脑召回)。回答关于用户的问题前先用它查相关往事/偏好"
                       "(Echo 跨设备跨会话沉淀, 往往记着本地笔记里没有的个人细节)。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索词, 用话题关键词"},
                "limit": {"type": "integer", "description": "返回条数, 默认 5"},
                "include_history": {"type": "boolean",
                                    "description": "连同已失效的旧记忆及生效时间段一起返回"
                                                   "(回答'我以前是不是…'类问题时用)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "echo_trends",
        "description": "回顾用户近期的关注点与兴趣趋势(最近在推进什么/在想什么)。"
                       "开场想了解用户近况、或用户问'我最近都在忙什么'时用。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "回看天数, 默认 30"},
            },
        },
    },
    {
        "name": "echo_profiles",
        "description": "查看 Echo 已沉淀的用户长期画像(稳定偏好与特质: 作息/习惯/喜好等"
                       "个人侧写)。**回答关于用户本人的问题(他是谁/有什么习惯/偏好什么)时先查这里** ——"
                       "画像跨设备跨会话长期沉淀, 通常比本地对话笔记更完整; 这是系统自动沉淀的全部画像, "
                       "不经检索; echo_recall 只给按话题命中的条目。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        # T59: 与 echo_design_pet 配对——先要提示词, 再拿生成的视频上传
        "name": "echo_draft_pet_prompt",
        "description": "为'自制动态桌宠'(图生视频路线)撰写五段式生成提示词。用户想用自己的照片"
                       "做动态桌宠、问提示词怎么写时用; 产出拿去图生视频平台(豆包/即梦/可灵), "
                       "生成的视频回 Echo 设置→桌宠→我的素材 上传。",
        "inputSchema": {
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
    },
    {
        "name": "echo_memories",
        "description": "浏览 Echo 记忆库: 按类型/状态/关键词过滤列出, 不经相关性检索。"
                       "回答'我记了哪些东西''有哪些放下的想法'时用; 按话题找用 echo_recall。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["fact", "profile", "episode", "intention"],
                         "description": "只看某类: fact=事实/profile=稳定偏好/episode=素材碎片/intention=意向"},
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
    },
    {
        "name": "echo_memory_action",
        "description": "对一条记忆执行生命周期动作(与 Echo 记忆审计页同权)。用户说'那条记对了'"
                       "'先放下那个想法''我还是想做的'时用。id 用 echo_memories/echo_recall "
                       "返回的 8 位短 id。",
        "inputSchema": {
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
    },
    {
        "name": "echo_update_task",
        "description": "更新 Echo 里的待办: 完成/放弃/延后/改截止。用户说'这件事搞定了''那个往后推推'"
                       "时用。延后优先用 snooze_preset(明天/3天/周末/下周一), 有明确日期才填 due_at。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "待办 id (echo_tasks 或 echo_create_task 返回的)"},
                "status": {"type": "string", "enum": ["done", "dropped", "open"],
                           "description": "done=完成, dropped=放弃, open=重开"},
                "due_at": {"type": "string",
                           "description": "新截止时间, YYYY-MM-DD 或 YYYY-MM-DD HH:MM"},
                "snooze_days": {"type": "number", "description": "延后天数"},
                "snooze_preset": {"type": "string",
                                  "enum": ["tomorrow", "3d", "weekend", "next_monday"],
                                  "description": "延后预设: 明天/3天/周末/下周一, 比手算日期可靠"},
            },
            "required": ["id"],
        },
    },
    {
        # 删除/作废一条记忆: 用户在外部 AI 里纠正"我早就不在那家公司了"时用
        "name": "echo_forget",
        "description": "删除 Echo 里一条已失效或错误的记忆。用户纠正'我早就不在那家公司了'"
                       "'那个计划取消了'时用, 系统会按描述定位最匹配的一条删除。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "要忘记的内容描述, 关键词越准越容易命中"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "echo_add_event",
        "description": "在 Echo 里记录一件**会在某天发生的事**(时间事实), 与待办不同: 生日/例会/"
                       "纪念日/项目汇报这类'世界的时间', 不是用户要执行的动作。支持周期: "
                       "每年生日、每周例会。用户说'记一下: 例会每周三十点'这类周期日程就是本工具(recur=weekly)"
                       "—— 记进记忆(echo_remember)是不会到点提醒的。某天某时要被提醒的单次事项则用 echo_create_task。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "事件名称, 一句话"},
                "at": {"type": "string",
                       "description": "发生时间, YYYY-MM-DD 或 YYYY-MM-DD HH:MM"},
                "recur": {"type": "string",
                          "enum": ["", "weekly", "monthly", "yearly"],
                          "description": "重复周期: 每周/每月/每年(生日、纪念日用 yearly), 留空=单次"},
                "notes": {"type": "string", "description": "补充说明, 可空"},
            },
            "required": ["title", "at"],
        },
    },
    {
        "name": "echo_list_events",
        "description": "查看用户在 Echo 里的未来日程/事件(生日、例会等时间事实)。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "echo_delete_event",
        "description": "删除 Echo 里一条日程/事件。用户说'那个提醒删了吧'时用。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "事件 id (echo_list_events 返回的)"},
            },
            "required": ["id"],
        },
    },
    {
        "name": "echo_tasks",
        "description": "查看用户在 Echo 里的待办列表(未完成/已完成)。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["open", "done"],
                           "description": "open=未完成(默认), done=已完成"},
            },
        },
    },
    {
        "name": "echo_create_task",
        "description": "在 Echo 里创建一条待办。用户提到要做的事/截止日期时用。"
                       "「X 点/几分钟后提醒我做…」这类提醒也用它(due_at 填具体时刻): "
                       "Echo 的到期提醒走系统横幅与手机推送、跨设备必达, 关掉对话也能收到 ——"
                       "需要提醒在对话关闭后仍然生效时, 优先用本工具而不是会话内的定时任务。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "待办标题, 一句话"},
                "notes": {"type": "string", "description": "补充说明, 可空"},
                "due_at": {"type": "string",
                           "description": "截止时间, YYYY-MM-DD 或 YYYY-MM-DD HH:MM, 无明确时间则留空"},
            },
            "required": ["title"],
        },
    },
    {
        # T51: 外部 AI(Claude Desktop 等)也能给 Echo 捏桌宠——合并式, 只传要改的字段
        "name": "echo_design_pet",
        "description": "捏 Echo 的参数桌宠: 按对外形/花色的描述修改桌宠设计, 立即热切换生效。"
                       "用户说'把猫换成大橘色''想要异瞳三花猫'时用; 颜色自行翻成 #RRGGBB。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "宠物名字, ≤12 字"},
                "body": {"type": "string", "description": "主体毛色, #RRGGBB"},
                "belly": {"type": "string", "description": "腹部/口鼻浅色, #RRGGBB"},
                "pattern": {"type": "string",
                            "enum": ["solid", "tuxedo", "tabby", "calico", "siamese"],
                            "description": "花纹: 纯色/奶牛白胸/虎斑/三花/暹罗"},
                "pattern_color": {"type": "string", "description": "花纹颜色, #RRGGBB"},
                "eye_left": {"type": "string", "description": "左眼虹膜色, #RRGGBB(与右眼不同=异瞳)"},
                "eye_right": {"type": "string", "description": "右眼虹膜色, #RRGGBB"},
                "tail": {"type": "string", "enum": ["up", "curled", "fluffy"]},
                "chubbiness": {"type": "number", "description": "圆胖度 0.7-1.4"},
            },
        },
    },
]


class JsonRpcRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: int | str | None = None
    method: str
    params: dict | None = None


def _result(req_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id,
            "error": {"code": code, "message": message}}


def _text_content(data: dict) -> dict:
    return {"content": [{"type": "text",
                         "text": json.dumps(data, ensure_ascii=False)}],
            "isError": False}


_MCP_TO_REGISTRY = {  # MCP 对外名 → agent.tools 内部名(带前缀避免与宿主客户端其它工具撞名)
    "echo_remember": "remember",
    "echo_recall": "recall",
    "echo_trends": "trends",
    "echo_profiles": "profiles",
    "echo_memories": "list_memories",
    "echo_memory_action": "memory_action",
    "echo_draft_pet_prompt": "draft_pet_prompt",
    "echo_tasks": "list_tasks",
    "echo_create_task": "create_task",
    "echo_design_pet": "design_pet",
    "echo_update_task": "update_task",
    "echo_forget": "forget",
    "echo_add_event": "add_event",
    "echo_list_events": "list_events",
    "echo_delete_event": "delete_event",
}


async def _call_tool(st: AppState, name: str, args: dict) -> dict:
    """工具执行委托给聊天智能体的 ToolRegistry(与对话内同一套实现)."""
    registry = st.chat.tools
    try:
        result = await registry.execute(_MCP_TO_REGISTRY[name], args)
    except Exception as e:  # noqa: BLE001  工具故障按 MCP 约定以 isError 返回
        return {"content": [{"type": "text", "text": f"工具执行失败: {e}"}],
                "isError": True}
    return _text_content(result)


def _require_enabled(st: AppState) -> None:
    """运行时读配置(不在启动时决定挂不挂): 设置页开关即时生效, 不必重启后端。
    关着时与"没挂这个路由"一样回 404。"""
    if not st.cfg.mcp.enabled:
        raise HTTPException(
            404, "MCP 出口未开启: 设置 → 连接与安全 → 对外开放 (MCP), 或 config.yaml 的 mcp.enabled")


@router.post("/mcp")
async def mcp_post(req: JsonRpcRequest, st: AppState = Depends(get_state)):
    _require_enabled(st)
    # 通知(无 id): 客户端的 initialized 握手等, 无需响应体
    if req.id is None:
        return Response(status_code=202)
    req_id = req.id
    if req.method == "initialize":
        requested = (req.params or {}).get("protocolVersion")
        return _result(req_id, {
            # 协商而非回显: 不支持客户端随口声明的版本(MCP 规范: 回应自己支持的版本)
            "protocolVersion": requested if requested in _SUPPORTED_PROTOCOLS else _PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "echo", "version": __version__},
        })
    if req.method == "tools/list":
        return _result(req_id, {"tools": _TOOLS})
    if req.method == "tools/call":
        name = str((req.params or {}).get("name", ""))
        args = (req.params or {}).get("arguments") or {}
        if name not in {t["name"] for t in _TOOLS}:
            return _error(req_id, -32602, f"未知工具: {name}")
        return _result(req_id, await _call_tool(st, name, args))
    if req.method == "ping":
        return _result(req_id, {})
    return _error(req_id, -32601, f"未知方法: {req.method}")


@router.get("/mcp")
async def mcp_get(st: AppState = Depends(get_state)):
    _require_enabled(st)
    # 不提供服务器主动推送流(SSE); 纯请求/响应模式
    return Response(status_code=405,
                    headers={"Allow": "POST"},
                    content=json.dumps(_error(None, -32601,
                                              "本服务器不支持 GET 流, 请用 POST JSON-RPC")),
                    media_type="application/json")
