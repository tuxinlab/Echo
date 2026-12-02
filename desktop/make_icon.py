"""生成 Echo 应用图标源图 (1024x1024): 「玄米」线稿泡泡.

深色圆角底 + 三只米白描边圆 —— 与 web/index.html 的 favicon(#i-bubbles)是同一个记号,
配色取自 style.css 的设计令牌。旧版(蓝紫径向渐变气泡)是最典型的 AI 味图标, 已废。

uv run python desktop/make_icon.py
→ desktop/icon-source.png, 然后跑 `npx tauri icon icon-source.png`
  重生成 src-tauri/icons/ 全套(ico/icns/png/android/ios)。
"""
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024
SS = 4                    # 超采样倍率: Pillow 的椭圆没有抗锯齿, 先画大 4 倍再缩回来
RADIUS = 220              # 圆角底, 与旧版一致
BG = (20, 20, 19, 255)    # #141413 = --bg
ACCENT = (239, 235, 227, 255)  # #efebe3 = --accent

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


def make(size: int, mark_ratio: float = 0.92) -> Image.Image:
    big = size * SS
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, big - 1, big - 1], radius=round(big * RADIUS / S), fill=BG)
    draw_mark(d, big * mark_ratio, (big / 2, big / 2))
    return im.resize((size, size), Image.LANCZOS)


def main() -> None:
    out = Path(__file__).resolve().parent / "icon-source.png"
    make(S).save(out)
    print(f"{out} 生成完成 ({S}x{S})")


if __name__ == "__main__":
    main()
