"""模型设置路由: 供应商档案 —— 每家供应商各存一份连接(密钥/地址/模型), 一键切换当前使用的模型.

运行时网关仍只读 cfg.llm 的平铺字段(见 config.LLMProviderCfg 的说明); 这组接口维护的是
"各家各存一份"的底账: 保存某一家 = upsert; 启用某一家 = 把它的连接写到平铺字段。
每次改动都落盘 + 重建网关客户端(下次调用即生效) + 广播 config 事件。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from ...config import Config, key_required
from ..deps import get_state
from ..state import AppState
from .system import probe_llm

log = logging.getLogger("echo.api.llm")

router = APIRouter()


async def _commit(st: AppState) -> dict:
    """改动落盘(写不回只记日志: 进程内已生效) + 网关重建 + 通知在线客户端.
    回执带磁盘版本号: 页面随后改全局项(通用设置/向量检索)走通用 PUT /api/config 要带它."""
    persisted = True
    try:
        st.cfg.save_to_file()
    except OSError as e:
        persisted = False
        log.warning("配置写回失败(改动仅在本次运行内生效): %s", e)
    st.gw.reload()
    await st.hub.broadcast({"type": "config"})
    return {"ok": True, "persisted": persisted, "version": st.cfg.disk_version()}


def _check_pid(pid: str) -> None:
    if not Config.provider_id_ok(pid):
        raise HTTPException(400, "供应商 id 只能是小写字母、数字、- 和 _")


def _active(cfg) -> dict:
    return {"provider": cfg.llm.provider, "model": cfg.llm.model,
            "base_url": cfg.llm.base_url, "key_required": key_required(cfg.llm.base_url)}


@router.get("/llm/settings")
async def llm_settings(st: AppState = Depends(get_state)):
    """模型设置页一次取齐: 各家档案(密钥脱敏) + 当前启用的那家 + 全局默认 + 向量检索."""
    cfg = st.cfg
    return {
        # 全局项(通用设置/向量检索)走通用 PUT /api/config, 要带这个版本号
        "version": cfg.disk_version(),
        "active": _active(cfg),
        "providers": [cfg.provider_dict(pid, p) for pid, p in cfg.llm.providers.items()],
        "llm": {"thinking": cfg.llm.thinking, "utility_thinking": cfg.llm.utility_thinking},
        "embedding": cfg.public_dict()["embedding"],
    }


@router.put("/llm/providers/{pid}")
async def put_provider(pid: str, body: dict, st: AppState = Depends(get_state)):
    """保存一家的连接(地址/密钥/名称). 密钥留空 = 保留原值; 改的是正在使用的那家则立即生效."""
    _check_pid(pid)
    try:
        prof = st.cfg.upsert_llm_provider(pid, body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {**await _commit(st),
            "provider": st.cfg.provider_dict(pid, prof), "active": _active(st.cfg)}


@router.post("/llm/providers/import")
async def import_provider(body: dict, st: AppState = Depends(get_state)):
    """把当前的平铺连接(base_url/api_key/model)归档到某一家名下 —— 旧配置升级后的第一步."""
    pid = str((body or {}).get("id") or "")
    _check_pid(pid)
    prof = st.cfg.import_llm_provider(pid)
    return {**await _commit(st),
            "provider": st.cfg.provider_dict(pid, prof), "active": _active(st.cfg)}


@router.delete("/llm/providers/{pid}")
async def delete_provider(pid: str, st: AppState = Depends(get_state)):
    """删掉一家的档案(密钥/模型一起清). 正在使用的那家不能删, 先启用别家."""
    _check_pid(pid)
    try:
        st.cfg.remove_llm_provider(pid)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return await _commit(st)


@router.post("/llm/providers/{pid}/activate")
async def activate_provider(pid: str, body: dict | None = None, st: AppState = Depends(get_state)):
    """启用某一家的某个模型(缺省用它上次选的/列表第一个): 之后对话都走这家."""
    _check_pid(pid)
    model = str(((body or {}).get("model") or "")).strip()
    try:
        prof = st.cfg.activate_llm_provider(pid, model or None)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {**await _commit(st),
            "provider": st.cfg.provider_dict(pid, prof), "active": _active(st.cfg)}


@router.post("/llm/providers/{pid}/test")
async def test_provider(pid: str, body: dict | None, st: AppState = Depends(get_state)):
    """测某一家的某个模型连通性, 可以还没保存: 地址/密钥留空用档案里已存的."""
    body = body or {}
    saved = st.cfg.llm.providers.get(pid)
    base_url = str(body.get("base_url") or (saved.base_url if saved else "")).strip()
    model = str(body.get("model") or (saved.model if saved else "")).strip()
    api_key = str(body.get("api_key") or (saved.api_key if saved else ""))
    return await probe_llm(base_url, model, api_key)


@router.post("/llm/discover")
async def discover_models(body: dict | None, st: AppState = Depends(get_state)):
    """向供应商拉取模型列表(GET {地址}/models —— OpenAI 兼容端点的标准接口).

    内置目录里的清单只是常见默认值, 会过时; 这里拉的是服务商此刻的真实清单。
    地址/密钥留空用档案里已存的; 本机端点不需要密钥。"""
    body = body or {}
    saved = st.cfg.llm.providers.get(str(body.get("provider_id") or ""))
    base_url = str(body.get("base_url") or (saved.base_url if saved else "")).strip().rstrip("/")
    api_key = str(body.get("api_key") or (saved.api_key if saved else ""))
    if not base_url:
        return {"ok": False, "error": "接口地址 未填"}
    if not api_key and key_required(base_url):
        return {"ok": False, "error": "API Key 未填: 先在输入框里填好(或点保存)"}
    try:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(base_url=base_url, api_key=api_key or "empty",
                             timeout=15.0, max_retries=0)
        page = await client.models.list()
        ids = sorted({m.id for m in page.data if getattr(m, "id", None)})
    except Exception as e:  # noqa: BLE001 错误原文就是用户最需要的诊断信息
        return {"ok": False, "error": str(e)[:300]}
    if not ids:
        return {"ok": False, "error": "服务商返回了空的模型列表"}
    return {"ok": True, "models": ids}
