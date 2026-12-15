"""NSIS 安装器视觉素材契约(T65): setup.exe 的安装/卸载图标与向导页头图必须是 Echo 品牌.

背景(2026-12): 资源管理器里 setup.exe 显示 NSIS 默认图标 —— 主程序 Echo.exe 的
icon.ico 早就是品牌记号, 但 tauri.conf.json 的 nsis 段没配 installerIcon, 安装器
落到 NSIS 自带图标。BMP 由 tools/make_nsis_images.py 生成; 改了玄米令牌没重跑
脚本时, 配色断言会在这里变红。
"""
import json
import re
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "desktop" / "src-tauri" / "icons"

# NSIS 硬性尺寸(见 @tauri-apps/cli 的 config.schema.json): 头图 150x57 / 竖幅 164x314
NSIS_BITMAPS = {"installer-header.bmp": (150, 57), "installer-sidebar.bmp": (164, 314)}


def _dark_tokens() -> dict[str, str]:
    """深色令牌, 以主站 style.css 为唯一真值(与 tools/make_pwa_icons.py 同源)."""
    css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
    root = re.search(r":root\s*\{(.*?)\}", css, re.S).group(1)
    return {k.lower(): v.lower() for k, v in re.findall(r"(--[\w-]+)\s*:\s*(#[0-9a-fA-F]{6})", root)}


def test_installer_bitmaps_exist_as_24bit_bmp():
    """文件缺失 = 没跑生成脚本; 32 位 BMP NSIS 不吃, 构建期才会炸."""
    for name, size in NSIS_BITMAPS.items():
        path = ICONS / name
        assert path.exists(), f"{name} 不存在 —— 跑 uv run python tools/make_nsis_images.py"
        with Image.open(path) as im:
            assert im.format == "BMP" and im.size == size, f"{name}: {im.format} {im.size}"
            assert im.mode == "RGB", f"{name} 不是 24 位: {im.mode}(NSIS 只吃 24 位 BMP)"


def test_installer_bitmaps_track_palette():
    """改了令牌没重跑脚本的旧图, 换色后在这里变红(与 PWA 图标同款防线)."""
    tokens = _dark_tokens()
    for name in NSIS_BITMAPS:
        im = Image.open(ICONS / name).convert("RGB")
        colors = im.getcolors(maxcolors=1_000_000)   # 纯色块 + 抗锯齿边, 远不到上限
        assert colors is not None, f"{name} 颜色多到异常, 检查生成脚本"
        top = [f"#{r:02x}{g:02x}{b:02x}" for _c, (r, g, b) in sorted(colors, reverse=True)[:8]]
        for token in ("--bg", "--accent"):
            assert tokens[token] in top, (
                f"{name} 里找不到 {token}({tokens[token]}); 重跑 tools/make_nsis_images.py")


def test_tauri_nsis_branding_is_wired():
    """配置没接线 = setup.exe 退回默认图标; 路径写错 = 构建期才炸. 两边都锁住."""
    cfg = json.loads((ROOT / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    nsis = cfg["bundle"]["windows"]["nsis"]
    base = ROOT / "desktop" / "src-tauri"
    for key in ("installerIcon", "uninstallerIcon", "headerImage", "sidebarImage"):
        assert key in nsis, f"bundle.windows.nsis 缺 {key}: 安装包会退回默认外观"
        assert (base / nsis[key]).exists(), f"{key} 指向的文件不存在: {nsis[key]}"
