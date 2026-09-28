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



def test_modulepreload_matches_import_graph():
    """没有构建步骤: 新增一个模块却忘了加 modulepreload, 冷启动就默默多一跳瀑布, 不会报错。
    这里从 main.js 真实遍历 import 图, 与 index.html 的预加载表双向对齐。"""
    import posixpath

    html = (WEB / "index.html").read_text(encoding="utf-8")
    preloaded = {h.lstrip("/") for h in
                 re.findall(r'rel="modulepreload"\s+href="([^"]+)"', html)}

    seen: set[str] = set()
    queue = ["js/main.js"]
    while queue:
        rel = queue.pop()
        if rel in seen:
            continue
        seen.add(rel)
        src = (WEB / rel).read_text(encoding="utf-8")
        for static, dynamic in re.findall(
                r'from\s+"([^"]+)"|import\(\s*"([^"]+)"', src):
            spec = (static or dynamic).lstrip("/")
            if spec.startswith("."):
                spec = posixpath.normpath(posixpath.join(posixpath.dirname(rel), spec))
            queue.append(spec)

    reachable = seen - {"js/main.js"}   # 入口由 <script type="module"> 自己负责, 不必预加载
    assert reachable == preloaded, (
        f"预加载表与 import 图不一致 — 漏预加载: {sorted(reachable - preloaded)}; "
        f"多余/文件已删: {sorted(preloaded - reachable)}")


def _block_at(css: str, brace_idx: int) -> str:
    """从某个 '{' 起按括号配平取出整块内容(媒体查询里还套着规则, 非贪婪正则会截早)。"""
    depth = 0
    for i in range(brace_idx, len(css)):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return css[brace_idx + 1:i]
    return ""


def test_hover_reveals_have_touch_fallback():
    """靠 hover 显形的控件在触屏上永远点不到 —— 每条 reveal 都得有 @media (hover:none) 兜底。
    漏配既不报错也不掉样式, 只在手机上悄悄少一颗按钮, 所以写成契约。
    (待办卡的操作键就是补这条时发现的: 记忆卡早就有兜底, 待办卡没有。)
    比对的是「容器 + 被显形元素」这一对, 只比类名会漏 —— .memory-card .ops 的兜底
    曾经把 .task-card .ops 的缺失一起蒙混过去。"""
    css = re.sub(r"/\*.*?\*/", "", (WEB / "style.css").read_text(encoding="utf-8"), flags=re.S)
    touch = " ".join(_block_at(css, m.end() - 1)
                     for m in re.finditer(r"@media[^{]*\(hover:\s*none\)", css))
    touch_sels = [s for s in re.findall(r"([^{}]*)\{", touch)]

    revealed = []
    for sel, body in re.findall(r"([^{}]*)\{([^{}]*)\}", css):
        parts = [p.strip() for p in sel.split(",")
                 if re.search(r":hover\b|:focus-within\b", p)]
        if not parts:
            continue
        # 只锁 opacity 这一类: 它是"整组操作键平时收着"的专用手法, 收掉的必然是控件。
        # display 显形则既用于控件(.t-del)也用于状态指示("在听"), 光看 CSS 分不开,
        # 一起收进来会把指示器误报成点不到的按钮。
        if not re.search(r"opacity:\s*1(\s|;|$)", body):
            continue
        tokens = re.findall(r"[.#][\w-]+", parts[-1])
        if len(tokens) < 2:
            continue          # 没有容器类, 说明不是"悬停父级显形子级"这一类
        revealed.append((tokens[0], tokens[-1]))

    assert revealed, "解析没找到任何 hover 显形规则 —— 这条测试本身失效了"
    missing = sorted({(c, t) for c, t in revealed
                      if not any(c in s and t in s for s in touch_sels)})
    assert not missing, (f"触屏上永远点不到: {missing} 只在 hover/focus-within 时显形, "
                         f"缺 @media (hover: none) 兜底")


def test_every_agent_tool_has_a_ui_label():
    """气泡底下的工具 chip 没有译名时会直接印内部标识符(recall / add_event)。
    后端加一个工具不会让任何前端测试变红, 所以拿 tools.py 的真实名单来对账。"""
    tools_src = (WEB.parent / "src" / "echo" / "agent" / "tools.py").read_text(encoding="utf-8")
    names = set(re.findall(r'"name":\s*"([a-z_]+)"', tools_src))
    assert names, "没解析出任何工具名 —— 这条测试本身失效了"

    dom = (WEB / "js" / "dom.js").read_text(encoding="utf-8")
    block = re.search(r"TOOL_LABEL\s*=\s*\{(.*?)\}", dom, re.S)
    assert block, "dom.js 里找不到 TOOL_LABEL 表"
    labeled = set(re.findall(r"([A-Za-z_]\w*)\s*:", block.group(1)))
    missing = sorted(names - labeled)
    assert not missing, f"这些工具没有中文译名, 会被直接印给用户: {missing}"
