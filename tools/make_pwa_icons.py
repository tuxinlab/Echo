"""生成 PWA 图标(T6): 泡泡意象的纯几何图形, 不依赖字体.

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
SOFT = (179, 176, 169)    # #b3b0a9 = --fg2, 伴泡比主泡暗一档


def draw(size: int, safe: float = 1.0) -> Image.Image:
    im = Image.new("RGB", (size, size), BG)
    d = ImageDraw.Draw(im)
    s = size / 512 * safe
    cx = cy = size / 2
    # 大泡(主形象) + 伴泡 + 大泡上的镂空高光 + 伴泡上的实心高光
    d.ellipse([cx - 150 * s, cy - 150 * s, cx + 150 * s, cy + 150 * s], fill=ACCENT)
    d.ellipse([cx + 60 * s, cy + 80 * s, cx + 210 * s, cy + 230 * s], fill=SOFT)
    d.ellipse([cx - 100 * s, cy - 122 * s, cx - 40 * s, cy - 62 * s], fill=BG)
    d.ellipse([cx + 120 * s, cy + 118 * s, cx + 152 * s, cy + 150 * s], fill=ACCENT)
    return im


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for size in (192, 512):
        draw(size).save(OUT / f"icon-{size}.png")
    # maskable: 内容收缩到中央安全区, 任意图标蒙版裁切都不缺角
    draw(512, safe=0.7).save(OUT / "icon-512-maskable.png")
    print(f"icons written to {OUT}")


if __name__ == "__main__":
    main()
