"""系统路由: 健康检查 / 概览统计 / 连通性自测."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from ... import __version__
from ...config import key_required
from ...db import Memory, Message, Task
from ..deps import get_state
from ..state import AppState

router = APIRouter()


@router.get("/health")
async def health():
    return {"ok": True, "version": __version__}


@router.get("/settings")
async def settings(st: AppState = Depends(get_state)):
    cfg = st.cfg
    async with st.sm() as s:
        n_msg = (await s.execute(select(func.count(Message.id)))).scalar()
        n_mem = (await s.execute(
            select(func.count(Memory.id)).where(Memory.active))).scalar()
        n_task = (await s.execute(
            select(func.count(Task.id)).where(Task.status == "open"))).scalar()
        # 记忆按类型的分布: 「第二大脑现在记住了些什么」只有聚合才看得到,
        # 逐条翻要翻到天荒地老(设置页「运行状态」用它)
        kinds = dict((await s.execute(
            select(Memory.kind, func.count(Memory.id))
            .where(Memory.active).group_by(Memory.kind))).all())
    emb = cfg.embedding
    emb_base = emb.base_url or cfg.llm.base_url
    emb_configured = cfg.embedding_ready and bool(
        emb.api_key or cfg.llm.api_key or not key_required(emb_base))
    return {
        "version": __version__,
        "llm": {"configured": st.gw.configured, "model": cfg.llm.model,
                # 图片理解的实际生效模型: 专用视觉模型, 未配则主模型(原生多模态)
                "vision": cfg.llm.vision_model or cfg.llm.model},
        # embedding_ready 是 Config 上的属性(enabled 且配了模型), 不在 AppState 上
        # configured 才是「真的能用」: 端点要有 Key(本机端点免钥), 与网关 embed_client
        # 的解析规则一致(embedding.api_key or llm.api_key or 本机端点空钥)——
        # 只回 embedding_ready 的话, 空 Key 的面板也会打 ✓, 首次部署的用户会误以为已配好
        "embedding": {"enabled": cfg.embedding_ready, "model": cfg.embedding.model,
                      "configured": emb_configured},
        "auth_required": bool(cfg.auth.tokens),
        "counts": {"messages": n_msg, "memories": n_mem, "open_tasks": n_task},
        "memory_kinds": kinds,
        "usage": dict(st.gw.usage),  # 进程启动以来累计
        "triggers_enabled": [t.name for t in cfg.triggers if t.enabled],
    }


def friendly_llm_error(exc: Exception) -> str:
    """上游报错翻成人话.

    SDK 会把整个错误对象原样串过来("Error code: 401 - {'error': {...}}"),
    直接摆到界面上就是一屏 JSON —— 用户看不出该改密钥还是改地址.
    这里按状态码给一句话结论, 再把上游自己说的那句摘出来当细节."""
    raw = str(exc)
    code = None
    m = re.search(r"[Ee]rror code:\s*(\d{3})", raw) or re.search(r"\bHTTP[ /](\d{3})\b", raw)
    if m:
        code = m.group(1)
    # 上游自己给的一句话(有就带���, 没有就算了)
    detail = None
    mm = (re.search(r"'message':\s*'((?:[^'\\]|\\.)*)'", raw)
          or re.search(r'"message":\s*"([^"]*)"', raw))
    if mm:
        detail = mm.group(1).strip()
    hints = {
        "400": "请求被服务商拒了: 模型名或参数不对",
        "401": "API Key 无效或已过期",
        "403": "这把密钥没有权限用这个模型",
        "404": "接口地址不对(检查版本段: /v1、/v3、/api/coding/v3 之类是否齐全)",
        "422": "这个接口不接受这组参数(模型名可能不对)",
        "429": "请求太频繁或额度不足, 稍后再试",
        "500": "服务商内部错误",
        "502": "服务商网关错误, 换个接口地址试试",
        "503": "服务商暂时不可用",
        "504": "服务商超时",
    }
    if code in hints:
        head = hints[code]
    elif "timeout" in raw.lower() or "timed out" in raw.lower():
        head = "连接超时: 地址不通或服务商没响应"
    elif "connection" in raw.lower() or "refused" in raw.lower() or "resolve" in raw.lower():
        head = "连不上这个地址(检查接口地址和网络)"
    elif "ssl" in raw.lower() or "certificate" in raw.lower():
        head = "证书校验没过(自签名证书需要单独信任)"
    else:
        head = "没连上"
    tail = ""
    if detail and len(detail) <= 120 and detail not in head:
        tail = f" — {detail}"
    elif not detail:
        # 没有结构化 message 时留一小段原文, 便于用户贴给开发者
        snippet = re.sub(r"\s+", " ", raw).strip()
        if snippet and len(snippet) <= 120:
            tail = f" — {snippet}"
    return f"{head}{tail}"


async def probe_llm(base_url: str, model: str, api_key: str,
                    thinking: str | None = None) -> dict:
    """连通性自测的共用实现: 起一次性客户端问一句, 不动正在服务的网关.
    本机端点(Ollama / LM Studio)不需要密钥; 其余地址缺密钥直接判"未填".

    thinking 传当前档位: 真实对话会带它, 测试也得带 —— 否则就是"测通了、一用就 400"
    (各家对思考参数的字段名/取值完全不同, 这是最容易踩的坑)."""
    from ...config import key_required
    missing = "/".join(n for n, v in (("地址", base_url), ("模型", model),
                                      ("密钥", api_key or not key_required(base_url))) if not v)
    if missing:
        return {"ok": False, "error": f"{missing} 未填"}
    try:
        from openai import AsyncOpenAI

        from ...llm import thinking as th

        client = AsyncOpenAI(base_url=base_url, api_key=api_key or "empty",
                             timeout=15.0, max_retries=1)
        level = th.normalize(thinking)
        styles = th.styles_for(level)
        for i, style in enumerate(styles):
            try:
                r = await client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": "回复两个字: 在的"}],
                    max_tokens=2048,  # 思考模型先烧思考 token, 给足余量
                    **th.kwargs_for(style, level),
                )
            except Exception as e:  # noqa: BLE001 错误原文就是用户最需要的诊断信息
                # 端点不认这种思考参数形态: 换下一种(真实对话网关也按同样规则降级)
                if i < len(styles) - 1 and th.is_rejected(str(e), style, level):
                    continue
                return {"ok": False, "error": friendly_llm_error(e)}
            reply = (r.choices[0].message.content or "").strip()[:50] or "(空回复)"
            return {"ok": True, "reply": reply, "thinking_style": style}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": friendly_llm_error(e)}


@router.post("/settings/test")
async def settings_test(body: dict | None = None, st: AppState = Depends(get_state)):
    """连通性自测: 不带参数测当前已保存配置; 带 llm 字段可测表单里还没保存的值
    (api_key 留空时回退已保存密钥 —— 与"留空不修改"语义一致)."""
    llm = (body or {}).get("llm") or {}
    base_url = (llm.get("base_url") or st.cfg.llm.base_url or "").strip()
    model = (llm.get("model") or st.cfg.llm.model or "").strip()
    api_key = llm.get("api_key") or st.cfg.llm.api_key or ""
    thinking = llm.get("thinking")
    if thinking is None:
        thinking = st.cfg.llm.thinking
    return await probe_llm(base_url, model, api_key, thinking=thinking)
