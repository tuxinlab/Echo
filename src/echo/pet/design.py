"""参数猫设计(T51): 宠物外观的参数化描述 + 宽松校验.

借鉴 KuroCat(MIT) 的 CatSkinConfig/sanitize_and_validate_cat 思想, 2D 子集:
猫是一份 JSON 参数而非图片素材, 前端(web/param-pet.js)程序化渲染。
persona.pet_design 存的就是 sanitize 后的 JSON 文本(与 pet_meta 同风格)。

校验哲学(两层防御):
- 后端这里: 合法字段采纳、非法字段回退默认并记 warning(宽松), 只有整体不是
  JSON 对象这种结构性非法才拒绝——AI 捏猫的参数来自模型, 逐字段报错没意义,
  能画出来最重要;
- 前端渲染器: 同样防御式解析(非法颜色/数值回退默认), 旧后端/手改配置也画不炸。
"""
from __future__ import annotations

import json
import re

# ── 字段规范(与 web/param-pet.js 的 normalizeDesign 保持一致) ──────────────
_PATTERNS = ("solid", "tuxedo", "tabby", "calico", "siamese")
_PUPILS = ("round", "slit")
_TAILS = ("up", "curled", "fluffy")
_MAX_SPOTS = 8
_NAME_MAX = 12
_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
# 颜色字段: 非法回退各自默认
_COLOR_FIELDS = ("body", "belly", "pattern_color", "ear_inner", "eye_left", "eye_right")
_ENUM_FIELDS = {"pattern": _PATTERNS, "pupil": _PUPILS, "tail": _TAILS, "species": ("cat",)}

DEFAULT_DESIGN: dict = {
    "species": "cat",
    "name": "小黑",
    "body": "#2f2e2c",        # 玄米画布上的炭黑猫
    "belly": "#8f8d85",       # 腹部/口鼻浅色
    "pattern": "solid",
    "pattern_color": "#4a4845",
    "ear_inner": "#d8a2a0",
    "eye_left": "#e8c56a",
    "eye_right": "#e8c56a",   # 异瞳 = 两眼颜色不同
    "pupil": "round",
    "tail": "up",
    "chubbiness": 1.0,        # 0.7 瘦 – 1.4 圆
    "spots": [],              # [{"x","y","r","color"} 归一化坐标, r 0.04-0.5]
}


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def normalize_design(raw: dict) -> tuple[dict, list[str]]:
    """按字段规范归一一份设计: 采纳合法项, 非法项回退默认并记警告."""
    d = dict(DEFAULT_DESIGN)
    warns: list[str] = []
    if not isinstance(raw, dict):
        return d, ["设计不是 JSON 对象, 已整体回退默认"]
    for f in _COLOR_FIELDS:
        v = raw.get(f)
        if isinstance(v, str) and _HEX.match(v):
            d[f] = v
        elif v is not None:
            warns.append(f"{f}: 颜色格式应为 #RGB/#RRGGBB, 已回退默认")
    for f, allowed in _ENUM_FIELDS.items():
        v = raw.get(f)
        if v in allowed:
            d[f] = v
        elif v is not None:
            warns.append(f"{f}: 只支持 {'/'.join(allowed)}, 已回退默认")
    v = raw.get("chubbiness")
    if isinstance(v, (int, float)):
        c = _clamp(float(v), 0.7, 1.4)
        d["chubbiness"] = round(c, 2)
        if c != float(v):
            warns.append("chubbiness: 超出 0.7-1.4, 已钳制")
    v = raw.get("name")
    if isinstance(v, str) and v.strip():
        d["name"] = v.strip()[:_NAME_MAX]
    v = raw.get("spots")
    if isinstance(v, list):
        spots = []
        for s in v[:_MAX_SPOTS]:
            if not isinstance(s, dict):
                continue
            try:
                spots.append({
                    "x": _clamp(float(s.get("x", 0.5)), 0.0, 1.0),
                    "y": _clamp(float(s.get("y", 0.5)), 0.0, 1.0),
                    "r": _clamp(float(s.get("r", 0.12)), 0.03, 0.5),
                    "color": s.get("color") if isinstance(s.get("color"), str) and _HEX.match(s["color"]) else d["pattern_color"],
                })
            except (TypeError, ValueError):
                continue
        d["spots"] = spots
        if len(v) > _MAX_SPOTS:
            warns.append(f"spots: 最多 {_MAX_SPOTS} 个, 已截断")
    elif v is not None:
        warns.append("spots: 应为数组, 已回退默认")
    return d, warns


def merge_design(current: dict, patch: dict) -> tuple[dict, list[str]]:
    """合并式捏猫(KuroCat patch_cat 思想): patch 只带要改的字段, 与当前设计合并后归一."""
    base = normalize_design(current if current else DEFAULT_DESIGN)[0]
    return normalize_design({**base, **{k: v for k, v in (patch or {}).items() if k in DEFAULT_DESIGN}})


def sanitize_design(raw: dict | str) -> tuple[bool, str]:
    """persona.pet_design 的落地校验入口. 返回 (ok, json文本 或 错误说明)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else dict(DEFAULT_DESIGN)
        except json.JSONDecodeError as e:
            return False, f"pet_design 不是合法 JSON: {e}"
    if not isinstance(raw, dict):
        return False, "pet_design 应为 JSON 对象"
    d, _ = normalize_design(raw)
    return True, json.dumps(d, ensure_ascii=False)


def load_design(text: str) -> tuple[dict, list[str]]:
    """从 persona.pet_design 文本载入设计(空/坏文本都回退默认猫, 桌宠永远有猫看)."""
    if not text or not text.strip():
        return dict(DEFAULT_DESIGN), []
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        return dict(DEFAULT_DESIGN), ["pet_design 文本损坏, 已回退默认猫"]
    return normalize_design(raw)
