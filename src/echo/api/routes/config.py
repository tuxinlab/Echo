"""配置路由: 页面在线查看/编辑 config.yaml(机密项只写不回显)."""
from __future__ import annotations

import logging
import re

from fastapi import APIRouter, Depends, HTTPException

from ...config import Config
from ..deps import get_state
from ..state import AppState

log = logging.getLogger("echo.api.config")

router = APIRouter()


@router.get("/config")
async def get_config(st: AppState = Depends(get_state)):
    data = st.cfg.public_dict()
    data["version"] = st.cfg.disk_version()   # 乐观并发: 保存时带回以检测别处修改
    return data


@router.get("/config/secret")
async def get_secret(field: str, st: AppState = Depends(get_state)):
    """读取一个已保存的密钥原文(设置页"眼睛"查看用). 仅限 SECRET_FIELDS 白名单
    与各家供应商档案里的密钥; /api 路由树已整体挂 require_auth; 密钥本就不出这台机器,
    但回显必须显式请求."""
    cfg: Config = st.cfg
    match = next(((sec, f) for sec, f in cfg.SECRET_FIELDS if f"{sec}.{f}" == field), None)
    if match is not None:
        value = getattr(cfg, match[0]).model_dump()[match[1]]
        return {"value": value or ""}
    nested = re.fullmatch(r"llm\.providers\.([a-z0-9][a-z0-9_-]{0,39})\.api_key", field)
    if nested is None:
        raise HTTPException(400, f"非密钥字段: {field}")
    prof = cfg.llm.providers.get(nested.group(1))
    return {"value": prof.api_key if prof else ""}


@router.put("/config")
async def put_config(body: dict, st: AppState = Depends(get_state)):
    cfg: Config = st.cfg
    # 乐观并发(强制): 配置文件已存在时, PUT 必须带回加载时的磁盘版本。
    # 不带版本 = 版本过旧的客户端(没刷新的页面/别的进程拿旧 Config 对象落盘),
    # 一律拒绝 —— 它的表单快照会把别人刚保存的配置整体覆盖回旧值(已三次真实事故)。
    # 文件还不存在(首次启动)时放行, 让首保存能落盘。
    version = body.pop("version", None)
    disk = cfg.disk_version()
    if disk and version != disk:
        raise HTTPException(
            409, "配置已被其他窗口修改, 或客户端版本过旧 —— 请刷新页面后重试")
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
    return {"ok": True, "persisted": persisted, "version": cfg.disk_version(),
            "config": cfg.public_dict()}
