"""静态资产契约测试(T6): manifest 的 share_target/图标与真实文件一致.

前端无构建步骤, 用测试锁住 PWA 关键约定, 防手滑改坏安装/分享能力。
另锁两件事: 自包含页面(桌宠窗口、分享页)与主站「玄米」色板不得各说各话,
以及正文灰阶在真实背景上必须过 WCAG AA——这两处改错了不会白屏, 只会悄悄变丑。
"""
import json
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"

# 主站令牌里会被自包含页面复刻的那些(带进桌宠/分享页的只能是这批)
SHARED_TOKENS = ("--bg", "--bg2", "--bg3", "--bg4", "--fg", "--fg2", "--muted",
                 "--accent", "--accent-fg", "--ok", "--warn", "--danger")
# 自包含页面沿用旧命名时的对应关系
ALIASES = {"--card": "--bg2", "--field": "--bg3", "--text": "--fg",
           "--no": "--danger", "--on-accent": "--accent-fg"}
HEX_TOKEN = re.compile(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})")
ROOT = re.compile(r":root\s*\{(.*?)\}", re.S)
LIGHT = re.compile(r'html\[data-theme="light"\]\s*\{(.*?)\}', re.S)


def _tokens(body: str) -> dict:
    return {k.lower(): v.lower() for k, v in HEX_TOKEN.findall(body)}


def _palette(text: str, *, light_via_root: bool) -> tuple[dict, dict]:
    """取出一页里的深色/浅色令牌表;主站浅色写在 [data-theme] 上,自包含页面写在 :root 上。"""
    roots = [_tokens(b) for b in ROOT.findall(text)]
    dark = roots[0]
    if light_via_root:
        assert len(roots) == 2, "自包含页面应当有深、浅两套 :root"
        return dark, roots[1]
    lights = [_tokens(b) for b in LIGHT.findall(text) if "--bg" in b]
    assert lights, "style.css 缺少浅色令牌块"
    return dark, lights[0]


def _themes() -> dict:
    """{"dark": {...}, "light": {...}} —— 以主站 style.css 为唯一真值。"""
    css = (WEB / "style.css").read_text(encoding="utf-8")
    dark, light = _palette(css, light_via_root=False)
    return {"dark": dark, "light": light}


def _drift(name: str, mine: dict, canonical: dict) -> list[str]:
    bad = []
    for token, value in mine.items():
        key = ALIASES.get(token, token)
        if key in SHARED_TOKENS and key in canonical and canonical[key] != value:
            bad.append(f"{name}: {token} {value} != style.css {key} {canonical[key]}")
    return bad



def _manifest() -> dict:
    return json.loads((WEB / "manifest.webmanifest").read_text(encoding="utf-8"))


def test_share_target_accepts_files():
    """POST + files 参数是 Android 图片分享的前提——GET 方案收不了文件."""
    st = _manifest()["share_target"]
    assert st["method"] == "POST" and st["enctype"] == "multipart/form-data"
    assert st["action"].endswith("share.html")
    assert "files" in st["params"]
    # 接住 POST 载荷的 SW 与消费载荷的页面必须同时存在
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "formData" in sw and "share-payload" in sw
    assert (WEB / "share.html").exists()


def test_manifest_icons_exist():
    icons = _manifest()["icons"]
    assert any(i.get("purpose") == "maskable" for i in icons), "安装蒙版需要 maskable 图标"
    for i in icons:
        p = WEB / i["src"].lstrip("/")
        assert p.exists(), f"manifest 图标不存在: {p}"


# ---------- 配色漂移防线: 桌宠窗口 / 分享页各自内联了一套色板 ----------

def test_pet_window_shares_main_palette():
    """桌宠是独立窗口、不加载 style.css, 色值抄了一份——抄漏就会露出上一套配色."""
    body = ROOT.search((WEB / "pet.css").read_text(encoding="utf-8")).group(1)
    bad = _drift("pet.css", _tokens(body), _themes()["dark"])
    assert not bad, "桌宠配色与主站漂移:\n" + "\n".join(bad)


def test_share_page_shares_main_palette():
    html = (WEB / "share.html").read_text(encoding="utf-8")
    dark, light = _palette(html, light_via_root=True)
    themes = _themes()
    bad = (_drift("share.html 深色", dark, themes["dark"])
           + _drift("share.html 浅色", light, themes["light"]))
    assert not bad, "分享页配色与主站漂移:\n" + "\n".join(bad)


def test_pwa_icons_track_palette():
    """图标是脚本(tools/make_pwa_icons.py)生成的 PNG —— 改了令牌没重跑, 装到手机上的图标就还是旧配色."""
    from PIL import Image

    themes = _themes()["dark"]
    im = Image.open(WEB / "assets" / "icon-512.png").convert("RGB")
    colors = im.getcolors(maxcolors=1_000_000)   # 纯色块 + 抗锯齿边, 远不到上限
    assert colors is not None, "图标颜色多到异常, 检查生成脚本"
    top = [f"#{r:02x}{g:02x}{b:02x}" for _c, (r, g, b) in sorted(colors, reverse=True)[:8]]
    for token in ("--bg", "--accent"):
        want = themes[token]
        assert want in top, f"icon-512.png 里找不到 {token}({want}); 重跑 tools/make_pwa_icons.py"


def test_theme_color_literals_track_bg():
    """系统状态栏/开屏色的三个硬编码字面量必须跟着 --bg 走."""
    themes = _themes()
    mf = _manifest()
    assert mf["theme_color"].lower() == mf["background_color"].lower() == themes["dark"]["--bg"]
    idx = (WEB / "index.html").read_text(encoding="utf-8")
    meta = re.search(r'<meta name="theme-color" content="(#[0-9a-fA-F]{6})"', idx)
    assert meta and meta.group(1).lower() == themes["dark"]["--bg"], "index.html meta 未跟手"
    js = (WEB / "js" / "theme.js").read_text(encoding="utf-8")
    lits = [x.lower() for x in re.findall(r'"(#[0-9a-fA-F]{6})"', js)]
    assert themes["light"]["--bg"] in lits and themes["dark"]["--bg"] in lits, \
        "theme.js 切换主题时写回的 meta 色值不再是两套 --bg"


# ---------- 可读性防线: 小字灰阶在每一级背景上都要够亮/够暗 ----------

def _channel(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(hex_color: str) -> float:
    r, g, b = (int(hex_color[1 + i:3 + i], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _ratio(a: str, b: str) -> float:
    la, lb = _luminance(a), _luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def test_text_tokens_pass_wcag_aa():
    """正文/次级/弱化字 + 语义色, 落在页面/卡片/嵌底三层背景上都得 ≥4.5:1."""
    themes = _themes()
    for theme, tokens in (("深色", themes["dark"]), ("浅色", themes["light"])):
        for fg in ("--fg", "--fg2", "--muted", "--ok", "--warn", "--danger"):
            for bg in ("--bg", "--bg2", "--bg3"):
                got = _ratio(tokens[fg], tokens[bg])
                assert got >= 4.5, f"{theme} {fg} on {bg} 只有 {got:.2f}:1, 低于 AA 的 4.5:1"

