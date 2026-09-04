"""桌宠精灵表管线核心: 视频/GIF/帧目录 → 抽帧 → 抠透明 → 对齐归一 → 图集 + pet.json.

被两处复用: 后端 /api/pet/video(上传视频即用) 与 tools/make_pet_sheet.py(CLI 多动作).
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from io import BytesIO
from pathlib import Path

from PIL import Image

log = logging.getLogger("echo.pet_sheet")

_rembg_ok: bool | None = None  # None=未探测; 一旦运行失败本进程内降级, 避免反复卡下载


class PipelineError(Exception):
    """管线不可用(如缺 ffmpeg)或素材无效."""


def ffmpeg_bin() -> str | None:
    """ffmpeg 可执行文件查找: PATH → ECHO_FFMPEG 环境变量 → 项目 tools/ffmpeg/ 便携版.

    便携版让用户免装环境(下载解压即用), 见 tools/ffmpeg/README.md."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    env = os.environ.get("ECHO_FFMPEG")
    if env and Path(env).exists():
        return env
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    local = Path(__file__).resolve().parents[3] / "tools" / "ffmpeg" / exe
    if local.exists():
        return str(local)
    return None


def has_ffmpeg() -> bool:
    return ffmpeg_bin() is not None


def resolve_bg(bg: str) -> str:
    """auto: 装了 rembg 用 rembg(宠物毛发最佳), 否则退白底色键."""
    global _rembg_ok
    if bg != "auto":
        return bg
    if _rembg_ok is None:
        try:
            import rembg  # noqa: F401
            _rembg_ok = True
        except Exception:  # noqa: BLE001  # 缺 onnxruntime 时 rembg 抛 SystemExit
            _rembg_ok = False
    return "rembg" if _rembg_ok else "white"


def extract_frames(src: Path, fps: int, outdir: Path) -> list[Path]:
    """视频(ffmpeg)/gif(PIL)/帧目录 → 按序帧 png 列表."""
    outdir.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        frames = sorted(p for p in src.iterdir()
                        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
        for i, p in enumerate(frames):
            shutil.copy(p, outdir / f"f_{i:04d}.png")
        return sorted(outdir.glob("f_*.png"))
    if src.suffix.lower() == ".gif":
        gif = Image.open(src)
        for i in range(gif.n_frames):
            gif.seek(i)
            gif.convert("RGBA").save(outdir / f"f_{i:04d}.png")
        return sorted(outdir.glob("f_*.png"))
    ffmpeg = ffmpeg_bin()
    if not ffmpeg:
        raise PipelineError(
            "处理视频需要 ffmpeg: 项目未找到 tools/ffmpeg/ 便携版, 也未在 PATH/ECHO_FFMPEG 中; "
            "可运行 winget install Gyan.FFmpeg, 或改用 GIF 素材(无需 ffmpeg)")
    subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", "-i", str(src), "-vf", f"fps={fps}",
         str(outdir / "f_%04d.png")], check=True)
    frames = sorted(outdir.glob("f_*.png"))
    if not frames:
        raise PipelineError("抽帧结果为空, 检查视频文件是否有效")
    return frames


def remove_bg(img: Image.Image, mode: str, tol: int = 42) -> Image.Image:
    """抠透明: rembg(毛发最佳) 或 角点取样的纯色色键(白/品红).
    rembg 运行失败(如模型下载中断)自动降级为色键, 不阻塞管线."""
    global _rembg_ok
    img = img.convert("RGBA")
    if mode == "rembg":
        try:
            from rembg import remove
            return remove(img)
        except Exception as e:  # noqa: BLE001
            _rembg_ok = False
            log.warning("rembg 失败(%s), 本次降级为白底色键", str(e)[:120])
            mode = "white"
    if mode in ("white", "magenta"):
        px = img.load()
        w, h = img.size
        corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
        base = tuple(sum(c[i] for c in corners) // 4 for i in range(3))
        data = []
        for y in range(h):
            for x in range(w):
                r, g, b, a = px[x, y]
                if abs(r - base[0]) + abs(g - base[1]) + abs(b - base[2]) < tol * 3:
                    data.append((r, g, b, 0))
                else:
                    data.append((r, g, b, a))
        img.putdata(data)
    return img


def cap_frames(frames: list[Image.Image], n: int) -> list[Image.Image]:
    """超过 n 帧时均匀抽样(长视频控制处理时长)."""
    if len(frames) <= n or n <= 0:
        return frames
    step = len(frames) / n
    return [frames[min(len(frames) - 1, round(i * step))] for i in range(n)]


def normalize(frames: list[Image.Image], size: int) -> list[Image.Image]:
    """全序列联合 bbox 裁剪(防镜头漂移抖动), 等比缩放, 底部居中放 size 方形画布."""
    boxes = [f.getbbox() for f in frames]
    boxes = [b for b in boxes if b]
    if not boxes:
        raise PipelineError("所有帧抠图后为空, 检查背景方式(--bg)是否与素材匹配")
    left = min(b[0] for b in boxes)
    t = min(b[1] for b in boxes)
    r = max(b[2] for b in boxes)
    btm = max(b[3] for b in boxes)
    out = []
    for f in frames:
        c = f.crop((left, t, r, btm)) if f.getbbox() else Image.new("RGBA", (r - left, btm - t), (0, 0, 0, 0))
        s = size / max(c.width, c.height)
        c = c.resize((max(1, round(c.width * s)), max(1, round(c.height * s))), Image.LANCZOS)
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.paste(c, ((size - c.width) // 2, size - c.height), c)
        out.append(canvas)
    return out


def dedupe(frames: list[Image.Image]) -> list[Image.Image]:
    """去掉与前一帧完全相同的帧."""
    out, last = [], None
    for f in frames:
        key = f.tobytes()
        if key != last:
            out.append(f)
        last = key
    return out


def pack(rows: list[tuple[str, list[Image.Image]]], size: int) -> tuple[Image.Image, dict]:
    """多动作按行打包(每行动作, 列为帧, 横向排列) → (图集, pet.json 元数据).
    click 单次播放, 其余循环."""
    max_cols = max(len(f) for _, f in rows)
    sheet = Image.new("RGBA", (size * max_cols, size * len(rows)), (0, 0, 0, 0))
    actions = []
    for name, frames in rows:
        row = len(actions)
        for col, f in enumerate(frames):
            sheet.paste(f, (col * size, row * size))
        actions.append({"name": name, "row": row, "frames": len(frames),
                        "loop": name != "click", "fps": 8})
    meta = {"frame": {"w": size, "h": size}, "fps": 8, "actions": actions}
    return sheet, meta


# 页面三动作预设 ↔ 桌宠状态机: 固定行序(idle 必选, 其余可选)
ACTION_ORDER: tuple[str, ...] = ("idle", "walk", "click")


def process_multi(videos: dict[str, Path], workdir: Path, size: int = 192,
                  fps: int = 8, max_frames: int = 32,
                  bg: str = "auto") -> tuple[bytes, dict]:
    """多动作视频(idle/walk/click 各一段) → 跨动作联合对齐 → 多行图集 + pet.json.

    每次上传全量重建: 所有动作在统一联合 bbox 坐标系内归一(同一地平线、同一比例),
    保证不同视频生成的动作行拼在同一张表上不抖不跳。"""
    if not videos:
        raise PipelineError("没有可处理的动作视频")
    mode = resolve_bg(bg)
    rows: list[tuple[str, list[Image.Image]]] = []
    for action in ACTION_ORDER:
        if action not in videos:
            continue
        paths = extract_frames(videos[action], fps, workdir / f"act_{action}")
        frames = [Image.open(p) for p in paths]
        frames = [remove_bg(f, mode) for f in frames]
        frames = cap_frames(frames, max_frames)
        rows.append((action, frames))
    # 跨动作联合 bbox → 底部居中入格(与单动作 normalize 同变换, LANCZOS 适合实拍/生成视频)
    all_frames = [f for _, fs in rows for f in fs]
    boxes = [b for b in (f.getbbox() for f in all_frames) if b]
    if not boxes:
        raise PipelineError("所有帧抠图后为空, 检查背景方式与素材是否匹配(白底视频最佳)")
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
    aligned: list[tuple[str, list[Image.Image]]] = []
    for name, frames in rows:
        fixed = []
        for f in frames:
            c = (f.crop((left, top, right, bottom)) if f.getbbox()
                 else Image.new("RGBA", (right - left, bottom - top), (0, 0, 0, 0)))
            s = size / max(c.width, c.height)
            c = c.resize((max(1, round(c.width * s)), max(1, round(c.height * s))),
                         Image.LANCZOS)
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            canvas.paste(c, ((size - c.width) // 2, size - c.height), c)
            fixed.append(canvas)
        aligned.append((name, dedupe(fixed) or fixed))
    sheet, meta = pack(aligned, size)
    buf = BytesIO()
    sheet.save(buf, "WEBP", lossless=True)
    return buf.getvalue(), meta


def process(source: Path, workdir: Path, action: str = "idle", size: int = 192,
            fps: int = 8, max_frames: int = 32, bg: str = "auto") -> tuple[bytes, dict]:
    """单个动作素材 → (webp 图集字节, pet.json 元数据). 后端上传视频即用入口."""
    mode = resolve_bg(bg)
    paths = extract_frames(source, fps, workdir / f"act_{action}")
    frames = [Image.open(p) for p in paths]
    frames = [remove_bg(f, mode) for f in frames]
    frames = cap_frames(frames, max_frames)
    frames = normalize(frames, size)
    frames = dedupe(frames) or frames
    sheet, meta = pack([(action, frames)], size)
    buf = BytesIO()
    sheet.save(buf, "WEBP", lossless=True)
    return buf.getvalue(), meta
