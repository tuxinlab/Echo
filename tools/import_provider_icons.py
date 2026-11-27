"""从 ZCode 源码仓库导入模型供应商的品牌图标 → web/icons/providers/.

用法(仓库根): uv run python tools/import_provider_icons.py [ZCode 仓库路径, 默认 ../ZCode]

来源: ZCode/packages/ui/src/assets/provider-icons(Apache-2.0 仓库)。各商标归其所有者,
这里只用来在设置页标识"这一行是哪家"。

处理规则:
- copy    原样复制(本身就是透明底的彩色标, 或深/彩底的方形应用图标, 深浅主题都成立)
- unwhite 白底图标: 只把**与边缘连通**的白底转成透明, 图标内部的白色细节保留;
                  边缘一圈按"离白的距离"给半透明, 缩到 16px 也不至于毛边
- 深色单色标(OpenAI / Anthropic / 阶跃 / 腾讯)在深色主题下由前端垫白底(见 web/js/providers.js
  的 darkMark), 这里不改颜色 —— 直接反色会把带色的标(腾讯的深蓝)染成奇怪的互补色
"""
from __future__ import annotations

import sys
from collections import deque
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "icons" / "providers"

# 输出名 → (源文件, 处理方式)
ICONS = {
    "bigmodel.svg": ("logo-bigmodel.svg", "copy"),
    "zai.svg": ("logo-zai.svg", "copy"),
    "openrouter.svg": ("model-provider-openrouter-light.svg", "copy"),
    "deepseek.png": ("model-provider-deepseek.png", "unwhite"),
    "volcengine.png": ("model-provider-volcengine.png", "unwhite"),
    "stepfun.png": ("model-provider-stepfun.png", "unwhite"),
    "openai.png": ("model-provider-openai.png", "unwhite"),
    "anthropic.png": ("model-provider-anthropic.png", "unwhite"),
    "dashscope.png": ("model-provider-alibaba-cloud.png", "copy"),
    "kimi.png": ("model-provider-moonshot-kimi.png", "copy"),
    "minimax.png": ("model-provider-minimax.png", "copy"),
    "tencent.png": ("model-provider-tencent-cloud.png", "copy"),
    "siliconflow.png": ("model-provider-siliconflow.png", "copy"),
    "xiaomi-mimo.png": ("model-provider-xiaomi-mimo.png", "copy"),
    "xai.png": ("model-provider-xai.png", "copy"),
}

WHITE = 240      # 三通道都不低于它算"白"
EDGE = 200       # 白与它之间算过渡带


def unwhite(im: Image.Image) -> Image.Image:
    """把与边缘连通的白底转透明(4 邻接洪泛), 过渡带按离白距离给 alpha."""
    im = im.convert("RGBA")
    w, h = im.size
    px = im.load()

    def is_white(x: int, y: int) -> bool:
        r, g, b, _ = px[x, y]
        return min(r, g, b) >= WHITE

    outside = bytearray(w * h)
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            if is_white(x, y) and not outside[y * w + x]:
                outside[y * w + x] = 1
                q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            if is_white(x, y) and not outside[y * w + x]:
                outside[y * w + x] = 1
                q.append((x, y))
    while q:
        x, y = q.popleft()
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= nx < w and 0 <= ny < h and not outside[ny * w + nx] and is_white(nx, ny):
                outside[ny * w + nx] = 1
                q.append((nx, ny))

    out = im.copy()
    op = out.load()
    for y in range(h):
        for x in range(w):
            i = y * w + x
            r, g, b, a = px[x, y]
            if outside[i]:
                op[x, y] = (r, g, b, 0)
            elif min(r, g, b) >= EDGE:
                near_edge = any(
                    0 <= x + dx < w and 0 <= y + dy < h and outside[(y + dy) * w + x + dx]
                    for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                if near_edge:
                    alpha = int(255 * (255 - min(r, g, b)) / (255 - EDGE))
                    op[x, y] = (r, g, b, min(a, alpha))
    return out


def summarize(name: str, path: Path) -> str:
    """打印一行给人核对的信息; 顺带提示深色单色标(前端要给它垫白底)."""
    if path.suffix == ".svg":
        return f"{name:20s} svg"
    a = Image.open(path).convert("RGBA")
    w, h = a.size
    px = a.load()
    opaque = [px[x, y][:3] for y in range(h) for x in range(w) if px[x, y][3] > 200]
    if not opaque:
        return f"{name:20s} 全透明(!)"
    mean = [sum(c[i] for c in opaque) // len(opaque) for i in range(3)]
    luma = 0.299 * mean[0] + 0.587 * mean[1] + 0.114 * mean[2]
    corners = [px[0, 0][3], px[w - 1, 0][3], px[0, h - 1][3], px[w - 1, h - 1][3]]
    transparent_bg = max(corners) < 10
    dark = "深色标→深色主题垫白底" if transparent_bg and luma < 70 else ""
    return f"{name:20s} {w}x{h} 平均色={tuple(mean)} 亮度={luma:.0f} 透明底={transparent_bg} {dark}"


def main() -> None:
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "ZCode"
    icons = src / "packages" / "ui" / "src" / "assets" / "provider-icons"
    if not icons.is_dir():
        raise SystemExit(f"找不到图标目录: {icons} (传入 ZCode 仓库路径)")
    OUT.mkdir(parents=True, exist_ok=True)
    for out_name, (src_name, mode) in ICONS.items():
        s = icons / src_name
        if not s.exists():
            raise SystemExit(f"源文件不存在: {s}")
        dst = OUT / out_name
        if mode == "copy":
            dst.write_bytes(s.read_bytes())
        else:
            unwhite(Image.open(s)).save(dst)
        print(summarize(out_name, dst))
    print(f"\n完成 → {OUT}")


if __name__ == "__main__":
    main()
