"""生成 PWA 图标(T6): 泡泡记号的线稿版, 与 favicon / 桌面图标同一只记号, 不依赖字体.

uv run python tools/make_pwa_icons.py
→ web/assets/icon-192.png / icon-512.png / icon-512-maskable.png

配色必须跟 web/style.css 的「玄米」令牌一致 —— tests/test_web_assets.py 会拿
icon-512.png 的主色去比对 --bg / --accent, 改了令牌没重跑这个脚本会直接红。
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "web" / "assets"
BG = (20, 20, 19)         # #141413 = --bg, 与 theme-color 一致
ACCENT = (239, 235, 227)  # #efebe3 = --accent(深色主题下的近白强调)
SS = 4                    # 超采样倍率: Pillow 的椭圆没有抗锯齿, 先画大再缩

# favicon #i-bubbles 的三只泡泡: 24 格视图框上的 (cx, cy, r), 线宽 1.7。
# 直接按视图框映射(不按包围盒放大), 线条粗细与 favicon 完全同比。
BUBBLES = [(9.5, 14.0, 5.2), (16.6, 7.6, 3.1), (18.4, 15.2, 1.5)]
STROKE = 1.7


def draw_mark(d: ImageDraw.ImageDraw, size: float, center: tuple[float, float]) -> None:
    """把 24 格泡泡记号缩进 size 见方的区域, 记号内容约占 65%(包围盒 15.6/24)."""
    scale = size / 24
    ox = center[0] - 12 * scale
    oy = center[1] - 12 * scale
    for cx, cy, r in BUBBLES:
        box = [ox + (cx - r) * scale, oy + (cy - r) * scale,
               ox + (cx + r) * scale, oy + (cy + r) * scale]
        d.ellipse(box, outline=ACCENT, width=max(1, round(STROKE * scale)))


def draw(size: int, mark_ratio: float = 0.92) -> Image.Image:
    big = size * SS
    im = Image.new("RGB", (big, big), BG)
    draw_mark(ImageDraw.Draw(im), big * mark_ratio, (big / 2, big / 2))
    return im.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for size in (192, 512):
        draw(size).save(OUT / f"icon-{size}.png")
    # maskable: 记号收缩进中央 80% 安全区, 任意图标蒙版裁切都不缺角
    draw(512, mark_ratio=0.65).save(OUT / "icon-512-maskable.png")
    print(f"icons written to {OUT}")


if __name__ == "__main__":
    main()
