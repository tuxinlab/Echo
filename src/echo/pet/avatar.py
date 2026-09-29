"""桌宠静态形象自动处理: EXIF 转正 → 抠背景 → 裁剪 → 方形归一 → 压缩.

抠背景策略:
- rembg(可选安装): AI 抠图, 宠物毛发效果最佳
- 自动色键: 四角颜色一致(纯白/纯色棚拍)时, 从边缘泛洪只移除"与背景连通"的像素,
  宠物身上的白色区域不受影响; 背景杂乱时保持原图不抠
"""
from __future__ import annotations

import io

from PIL import Image, ImageOps

SIZE = 512
_KEY = (255, 0, 255)


def _has_rembg() -> bool:
    try:
        import rembg  # noqa: F401
        return True
    except Exception:  # noqa: BLE001  # 缺 onnxruntime 时 rembg 抛 SystemExit
        return False


def _corner_uniform(im: Image.Image, patch: int = 12, tol: float = 12.0) -> tuple[int, int, int] | None:
    """四角小方块颜色一致 → 返回背景均色, 否则 None(杂乱背景不抠)."""
    im = im.convert("RGB")
    w, h = im.size
    p = min(patch, w // 4, h // 4)
    stats = []
    for (x, y) in ((0, 0), (w - p, 0), (0, h - p), (w - p, h - p)):
        region = im.crop((x, y, x + p, y + p))
        px = region.get_flattened_data()   # getdata 已弃用(Pillow 14 移除); RGB 返回扁平像素元组
        mean = tuple(sum(c[i] for c in px) / len(px) for i in range(3))
        var = sum(sum((c[i] - mean[i]) ** 2 for i in range(3)) / (len(px) * 3) for c in px)
        stats.append((mean, var ** 0.5))
    if max(s[1] for s in stats) > tol:
        return None
    return tuple(int(sum(s[0][i] for s in stats) / 4) for i in range(3))


def _flood_key(im: Image.Image, key: tuple[int, int, int], tol: int = 48) -> Image.Image:
    """从四角泛洪填充与背景连通的像素(保护主体内部的同色区域), 再转透明."""
    rgb = im.convert("RGB")
    w, h = rgb.size
    from PIL import ImageDraw
    for seed in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        ImageDraw.floodfill(rgb, seed, _KEY, thresh=tol)
    rgba = rgb.convert("RGBA")
    px = rgba.load()
    for y in range(h):
        for x in range(w):
            if px[x, y][:3] == _KEY:
                px[x, y] = (0, 0, 0, 0)
    return rgba


def _crop_content(im: Image.Image) -> Image.Image:
    from .sheet import alpha_bbox  # RGBA 的 getbbox 会把"透明但 RGB≠0"像素算进来
    bbox = alpha_bbox(im)
    return im.crop(bbox) if bbox else im


def _square(im: Image.Image, size: int) -> Image.Image:
    scale = min(size / im.width, size / im.height, 1.0) if im.width > size or im.height > size \
        else min(size / im.width, size / im.height)
    im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(im, ((size - im.width) // 2, size - im.height), im)
    return canvas


def process_avatar(data: bytes, bg: str = "auto") -> tuple[bytes, str]:
    """静态形象处理入口 → (webp 字节, mime). 任何一步失败都优雅降级为不抠图."""
    im = Image.open(io.BytesIO(data))
    im = ImageOps.exif_transpose(im).convert("RGBA")

    mode = bg
    if mode == "auto":
        mode = "rembg" if _has_rembg() else "auto-key"
    try:
        if mode == "rembg":
            from rembg import remove

            from echo.pet.sheet import _rembg_session_cached  # 复用 u2net 会话缓存
            im = remove(im, session=_rembg_session_cached())
        elif mode in ("auto-key", "white"):
            long_side = max(im.size)
            if long_side > 1024:
                s = 1024 / long_side
                im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
            key = _corner_uniform(im) if mode == "auto-key" else (255, 255, 255)
            if key is not None:
                im = _flood_key(im, key)
        # "none": 保持原图
    except (Exception, SystemExit):  # noqa: BLE001  # rembg 模型下载中断等
        # 降级: 尝试泛洪色键, 再不行保持原图, 不阻塞上传
        try:
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGBA")
            long_side = max(im.size)
            if long_side > 1024:
                s = 1024 / long_side
                im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
            key = _corner_uniform(im)
            if key is not None:
                im = _flood_key(im, key)
        except Exception:  # noqa: BLE001
            pass

    im = _crop_content(im)
    im = _square(im, SIZE)
    buf = io.BytesIO()
    im.save(buf, "WEBP", quality=90)
    return buf.getvalue(), "image/webp"
