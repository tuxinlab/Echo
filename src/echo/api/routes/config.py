"""配置路由: 页面在线查看/编辑 config.yaml(机密项只写不回显)."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from ...config import Config
from ..deps import get_state
from ..state import AppState

log = logging.getLogger("echo.api.config")

router = APIRouter()


@router.get("/config")
async def get_config(st: AppState = Depends(get_state)):
    return st.cfg.public_dict()


@router.put("/config")
async def put_config(body: dict, st: AppState = Depends(get_state)):
    cfg: Config = st.cfg
    try:
        cfg.apply_edit(body)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"配置校验失败: {e}") from e
    # 记忆后端在 AppState 构建时选定: 页面把 backend 改了要重启才生效, 不能静默无响应
    if ("mem0" == cfg.memory.backend) != (type(st.memory).__name__ == "Mem0Backend"):
        log.warning("memory.backend=%s 需重启进程生效(当前运行: %s)",
                    cfg.memory.backend, type(st.memory).__name__)
    persisted = True
    try:
        cfg.save_to_file()
    except OSError as e:  # compose 把 config.yaml 挂成 :ro 时写不回, 但进程内已生效——必须告诉调用方
        persisted = False
        log.warning("配置写回失败(改动仅在本次运行内生效): %s", e)
    st.gw.reload()  # base_url/model/api_key 变更后重建底层客户端
    log.info("配置已更新%s: %s", "并持久化" if persisted else "(未持久化)",
             [k for k, v in body.items() if isinstance(v, (dict, list))])
    # 通知所有在线客户端(桌宠窗口热更新形象/免打扰等)
    await st.hub.broadcast({"type": "config"})
    return {"ok": True, "persisted": persisted, "config": cfg.public_dict()}
