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


def alpha_bbox(img: Image.Image, alpha_th: int = 1) -> tuple | None:
    """按 α 通道算内容框: RGBA 的 getbbox() 会把"透明但 RGB≠0"的像素也算进来
    (rembg 输出的透明区保留原 RGB), 导致内容框永远=整帧、缩放形同虚设。"""
    a = img.getchannel("A").point(lambda v: 255 if v >= alpha_th else 0)
    return a.getbbox()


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


_rembg_session = None  # u2net 会话缓存(进程内复用; 固定模型避免新版默认触发 1GB bria 下载)


def _rembg_session_cached():
    global _rembg_session
    if _rembg_session is None:
        from rembg import new_session
        _rembg_session = new_session("u2net")
    return _rembg_session


def warm_rembg() -> bool:
    """启动时后台预热 u2net(首次会下载 ~170MB 模型).

    不预热的代价会落在用户第一次上传视频上: 那一刻整条管线(含推理会话构建)
    都在等待, 而它已经在自己的线程里了——至少不该再叠加网络下载。
    仅在装了 rembg 时有效; 失败不抛(上传路径本就会降级为色键)。
    """
    if resolve_bg("auto") != "rembg":
        return False
    try:
        _rembg_session_cached()
        log.info("rembg u2net 会话已就绪")
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("rembg 预热失败(生成时再试, 会降级为色键): %s", str(e)[:160])
        return False


def remove_bg(img: Image.Image, mode: str, tol: int = 42) -> Image.Image:
    """抠透明: rembg/u2net(AI 毛发抠图, 宠物白毛也能保住) 或 角点取样的纯色色键.
    rembg 运行失败(如模型缺失/损坏)自动降级为色键, 不阻塞管线."""
    global _rembg_ok
    img = img.convert("RGBA")
    if mode == "rembg":
        try:
            from rembg import remove
            return remove(img, session=_rembg_session_cached())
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


def normalize(frames: list[Image.Image], size: int, fit: str = "max") -> list[Image.Image]:
    """联合 bbox 裁剪(防镜头漂移抖动), 等比缩放, 底部居中放 size 方形画布.

    fit="max": 长边贴合(默认, 单动作素材);
    fit="height": 高度贴合——多动作合并时体高跨动作恒定(站/坐/跑的宽窄差
    是姿势使然, 高度才对应体型; 跑步这类宽扁姿势按长边缩会显矮)。"""
    boxes = [alpha_bbox(f) for f in frames]
    boxes = [b for b in boxes if b]
    if not boxes:
        raise PipelineError("所有帧抠图后为空, 检查背景方式(--bg)是否与素材匹配")
    left = min(b[0] for b in boxes)
    t = min(b[1] for b in boxes)
    r = max(b[2] for b in boxes)
    btm = max(b[3] for b in boxes)
    out = []
    for f in frames:
        c = f.crop((left, t, r, btm)) if alpha_bbox(f) else Image.new("RGBA", (r - left, btm - t), (0, 0, 0, 0))
        if fit == "height" and c.height > 0:
            s = size / c.height
            if round(c.width * s) > size:
                s = size / max(1, c.width)  # 极宽姿势兜底: 宽度也不得出格
        else:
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


# 四动作 ↔ 桌宠行为状态机: idle 待机(必选) / wander 悠闲漫步(自动触发) /
# run 跑步(🐾跟随鼠标) / click 互动(单击宠物)。固定行序, idle 缺失不生效。
ACTION_ORDER: tuple[str, ...] = ("idle", "wander", "run", "click")


def _content_area(img: Image.Image, alpha_th: int = 40) -> int:
    """不透明内容面积(α>阈值的像素数); PIL 直方图实现, 免 numpy."""
    hist = img.getchannel("A").histogram()
    return sum(hist[alpha_th + 1:])


def _body_height(img: Image.Image, cols: int = 64, alpha_th: int = 40) -> float:
    """体高估计: α 通道等比缩略图的逐列纵向跨度取 85 分位(≈躯干柱高度).

    缩略图保持纵横比, 高度按纵向比例换算回源分辨率(横向压缩会算错体高);
    比内容 bbox 鲁棒: 步态前后的细腿柱、远处残渣柱都落在分位以下。"""
    rows = max(1, round(img.height * cols / img.width))
    a = img.getchannel("A").resize((cols, rows), Image.BILINEAR)
    px = a.load()
    heights = []
    for x in range(cols):
        top = bottom = None
        for y in range(rows):
            if px[x, y] > alpha_th:
                if top is None:
                    top = y
                bottom = y
        if top is not None and bottom > top:
            heights.append(bottom - top + 1)
    if not heights:
        return 0.0
    heights.sort()
    return heights[int(len(heights) * 0.85)] * (img.height / rows)


def _body_centroid_x(img: Image.Image, cols: int = 128, alpha_th: int = 40) -> float:
    """内容质心的 x 坐标(α 加权, 源分辨率); 用于宽素材的居中裁剪基准."""
    h = max(1, round(img.height * cols / img.width))
    a = img.getchannel("A").resize((cols, h), Image.BILINEAR)
    px = a.get_flattened_data()   # getdata 已弃用(Pillow 14 移除); 新 API 单带返回扁平 int 序列
    total = sx = 0
    for y in range(a.height):
        base = y * a.width
        for x in range(a.width):
            v = px[base + x]
            if v > alpha_th:
                total += v
                sx += x * v
    if not total:
        return img.width / 2
    return (sx / total + 0.5) * img.width / cols


def process_multi(videos: dict[str, Path], workdir: Path, size: int = 192,
                  fps: int = 8, max_frames: int = 32,
                  bg: str = "auto") -> tuple[bytes, dict]:
    """多动作视频(idle/wander/run/click 各一段) → 按体高归一 → 多行图集 + pet.json.

    每次上传全量重建。归一基准 = 各动作中位"躯干体高"(逐列跨度 85 分位),
    缩放到 0.88×画格; 长身形姿势(侧面漫步/跑步)以"宽度入格"封顶——
    头尾完整、绝不裁切, 代价是宽姿势略矮于站姿(属姿势差异而非大小不一)。
    逐帧跟踪质心居中贴地, 源视频里狗横穿屏幕也输出"原地"动作。"""
    if not videos:
        raise PipelineError("没有可处理的动作视频")
    mode = resolve_bg(bg)
    prepared: list[tuple[str, list[Image.Image]]] = []
    for action in ACTION_ORDER:
        if action not in videos:
            continue
        paths = extract_frames(videos[action], fps, workdir / f"act_{action}")
        # 限帧必须在抠图之前: 均匀抽样只看索引, 选出的帧不变; 但放到 remove_bg 之后,
        # 30s 视频就是 240 帧全量过 rembg/逐像素色键 + 2GB RGBA 物化, 请求必超时
        frames = cap_frames([Image.open(p) for p in paths], max_frames)
        frames = [remove_bg(f, mode) for f in frames]
        prepared.append((action, frames))

    target_h = 0.88 * size
    rows: list[tuple[str, list[Image.Image]]] = []
    for action, frames in prepared:
        valid = [(f, b) for f, b in ((f, alpha_bbox(f)) for f in frames) if b]
        if not valid:
            continue
        body_heights = sorted(_body_height(f) for f, _ in valid)
        body_h = body_heights[len(body_heights) // 2] if body_heights else 0.0
        max_w = max(b[2] - b[0] for _, b in valid)  # 动作内最大宽度(步态伸缩包络)
        # 体高目标 与 宽度入格 取较小者: 姿势再宽也完整显示, 且动作内缩放统一不抖动
        s = min(target_h / max(body_h, 1.0), size / max(max_w, 1.0))
        # 逐帧跟踪: 每帧裁自己的内容框, 用动作统一缩放, 按每帧质心居中、贴地。
        # 源视频里狗横穿屏幕也不怕——输出天然是"原地"动作(帧间相对位移保留在质心差里)。
        fixed: list[Image.Image] = []
        for f, b in valid:
            c = f.crop(b)
            h = max(1, round(c.height * s))
            w = max(1, round(c.width * s))
            cx = _body_centroid_x(f)  # 逐帧质心(自身框内相对位置), 跨屏移动不受影响
            c = c.resize((w, h), Image.LANCZOS)
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            canvas.paste(c, (size // 2 - round((cx - b[0]) * s), size - h), c)
            fixed.append(canvas)
        rows.append((action, dedupe(fixed) or fixed))
    if not rows:
        raise PipelineError("所有帧抠图后为空, 检查背景方式与素材是否匹配(白底视频最佳)")
    sheet, meta = pack(rows, size)
    buf = BytesIO()
    sheet.save(buf, "WEBP", lossless=True)
    return buf.getvalue(), meta


def process(source: Path, workdir: Path, action: str = "idle", size: int = 192,
            fps: int = 8, max_frames: int = 32, bg: str = "auto") -> tuple[bytes, dict]:
    """单个动作素材 → (webp 图集字节, pet.json 元数据). 后端上传视频即用入口."""
    mode = resolve_bg(bg)
    paths = extract_frames(source, fps, workdir / f"act_{action}")
    # 限帧在抠图前(同 process_multi: 均匀抽样按索引, 先抽再抠省掉全部多余帧的开销)
    frames = cap_frames([Image.open(p) for p in paths], max_frames)
    frames = [remove_bg(f, mode) for f in frames]
    frames = normalize(frames, size)
    frames = dedupe(frames) or frames
    sheet, meta = pack([(action, frames)], size)
    buf = BytesIO()
    sheet.save(buf, "WEBP", lossless=True)
    return buf.getvalue(), meta
