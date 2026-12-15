"""生成 NSIS 安装器的品牌图(T65): 向导页头图 / 欢迎页竖幅, 记号与 PWA 图标同一只.

uv run python tools/make_nsis_images.py
→ desktop/src-tauri/icons/installer-header.bmp  (150x57, 24 位 BMP)
→ desktop/src-tauri/icons/installer-sidebar.bmp (164x314, 24 位 BMP)

尺寸是 NSIS 的硬性要求(见 @tauri-apps/cli 的 config.schema.json, 写错构建期才炸);
记号几何与玄米配色直接从 tools/make_pwa_icons.py 导入, 不另抄一份 —— 改了令牌
记得重跑, tests/test_nsis_assets.py 会红。
"""
from pathlib import Path

from make_pwa_icons import BG, SS, draw_mark
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "icons"

HEADER_SIZE = (150, 57)     # NSIS 向导内页头图
SIDEBAR_SIZE = (164, 314)   # NSIS 欢迎页/完成页左侧竖幅

# 降采用 BOX 而非 PWA 图标脚本的 LANCZOS: 头图只有 57px 高, 记号笔画降采后仅
# ~4px 宽, LANCZOS 的 3px 卷积核会吃到相邻底色(纯 accent 像素消失, 还会出
# #fffffb 过冲), 而整数倍(4x)BOX 是块平均——笔画内部保住纯色、无光晕。
_DOWNSCALE = Image.Resampling.BOX


def draw_header() -> Image.Image:
    """横幅: 记号靠左、垂直居中, 右侧留呼吸空间(记号内容约占包围盒 65%)."""
    w, h = HEADER_SIZE
    big = Image.new("RGB", (w * SS, h * SS), BG)
    box = h * 1.08 * SS                  # 内容高 ≈ 0.65×box ≈ 0.7×57px
    draw_mark(ImageDraw.Draw(big), box, (8 * SS + box / 2, h * SS / 2))
    return big.resize(HEADER_SIZE, _DOWNSCALE)


def draw_sidebar() -> Image.Image:
    """竖幅: 记号水平居中、垂直居中偏上(下方留给文字区)."""
    w, h = SIDEBAR_SIZE
    big = Image.new("RGB", (w * SS, h * SS), BG)
    box = w * 0.9 * SS                   # 内容宽 ≈ 0.65×0.9×164 ≈ 96px
    draw_mark(ImageDraw.Draw(big), box, (w * SS / 2, h * SS * 0.42))
    return big.resize(SIDEBAR_SIZE, _DOWNSCALE)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, im, size in (("installer-header.bmp", draw_header(), HEADER_SIZE),
                           ("installer-sidebar.bmp", draw_sidebar(), SIDEBAR_SIZE)):
        path = OUT / name
        im.save(path)                    # RGB → 24 位 BMP(NSIS 只吃这种)
        with Image.open(path) as got:
            assert got.format == "BMP" and got.size == size and got.mode == "RGB", \
                f"{name} 生成异常: {got.format} {got.size} {got.mode}"
        print(f"{name}: {size[0]}x{size[1]} 24-bit BMP")


if __name__ == "__main__":
    main()
