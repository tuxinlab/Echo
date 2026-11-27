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


_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
              "meta", "param", "source", "track", "wbr"}


def _direct_children(html: str, container_id: str) -> list[str]:
    """container 元素的直接子元素(id, 没有则用标签名). 只数标签深度, 不认属性里的尖括号."""
    start = re.search(rf'<\w+\s+id="{container_id}"', html).end()
    depth, out = 1, []
    for m in re.finditer(r"<!--.*?-->|<(/?)(\w+)([^>]*)>", html[start:], re.S):
        if m.group(0).startswith("<!--"):
            continue
        closing, tag, attrs = m.group(1), m.group(2).lower(), m.group(3)
        if closing:
            depth -= 1
            if depth == 0:
                break
        elif not (attrs.rstrip().endswith("/") or tag in _VOID_TAGS):
            if depth == 1:
                out.append(re.search(r'id="([^"]+)"', attrs).group(1) if 'id="' in attrs else tag)
            depth += 1
    return out


def test_fixed_height_grid_children_can_shrink():
    """定高 grid(#app / #view-settings)的每个分栏都是 grid 项: 默认 min-height:auto 等于
    内容高度, 内容一长整行被撑高、溢出视口 —— 分栏里的滚动区永远等于内容高度,
    自己不滚, 滚的成了整页。#chat-pane 就是这样从基线版本一直漏到 2026-11:
    聊天一长标题栏和输入框一起被卷走, 新消息只把页面往下拉长。
    子元素名单从 index.html 推导, 新加分栏忘了收缩会在这里直接变红。"""
    css = re.sub(r"/\*.*?\*/", "", (WEB / "style.css").read_text(encoding="utf-8"), flags=re.S)
    # 只取顶层规则: 选择器顶格、块内不再嵌套(媒体查询里的规则有缩进, 不会命中)
    rules = {sel.strip(): b for sel, b in
             re.findall(r"^([#\w][^{}\n]*)\{([^{}]*)\}", css, re.M)}
    html = (WEB / "index.html").read_text(encoding="utf-8")

    for grid in ("#app", "#view-settings"):
        assert "display: grid" in rules[grid] and re.search(r"height:\s*100d?vh", rules[grid]), \
            f"{grid} 不再是定高 grid —— 这条测试的前提变了, 请一并复核"
        children = _direct_children(html, grid[1:])
        assert len(children) >= 2, f"没解析出 {grid} 的分栏 —— 这条测试本身失效了"
        for child in children:
            rule = rules.get(f"#{child}")
            assert rule is not None, f"{grid} 的分栏 #{child} 没有顶层样式规则"
            can_shrink = (re.search(r"min-height:\s*0\b", rule)
                          or re.search(r"overflow(?:-[xy])?:\s*(?!visible)", rule))
            assert can_shrink, (
                f"{grid} 的分栏 #{child} 既没有 min-height: 0 也不是滚动容器: "
                f"内容一长会把这个定高 grid 撑出视口")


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
        # 只锁 opacity / visibility 这两类: 它们是"整组操作键平时收着"的专用手法, 收掉的必然是控件。
        # display 显形则既用于控件(.t-del)也用于状态指示("在听"), 光看 CSS 分不开,
        # 一起收进来会把指示器误报成点不到的按钮。
        if not re.search(r"opacity:\s*1(\s|;|$)|visibility:\s*visible(\s|;|$)", body):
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


def test_icon_symbols_are_well_formed_and_unique():
    """index.html 的内联图标表是手写的 <symbol> 序列: 起始标签被截掉、id 撞车、引用了没定义的图标,
    全都不报错 —— 只会让那个图标悄悄消失(往表里加新图标时真吞过一次齿轮的起始标签)。
    钉住四件事: 每个 <symbol> 都闭合; id 唯一; 没有丢了起始标签的残行; 页面与 js 里
    引用到的 #i-xxx 都有定义。"""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    ids = re.findall(r'<symbol id="([^"]+)"', html)
    assert ids, "没解析出任何图标 —— 这条测试本身失效了"
    assert len(ids) == len(set(ids)), (
        f"图标 id 重复: {sorted({i for i in ids if ids.count(i) > 1})}")
    assert html.count("<symbol ") == html.count("</symbol>"), "有 <symbol> 没闭合"
    assert not re.search(r'^\s+viewBox="0 0 24 24">', html, re.M), "有 symbol 丢了起始标签"

    used = set(re.findall(r'href="#(i-[\w-]+)"', html))
    for js in (WEB / "js").rglob("*.js"):
        used |= {f"i-{n}" for n in re.findall(r'\bic\("([\w-]+)"', js.read_text(encoding="utf-8"))}
    missing = sorted(u for u in used if u not in ids)
    assert not missing, f"引用了未定义的图标: {missing}"


def test_local_image_assets_referenced_by_client_exist():
    """设置页的供应商 logo 等本地图片是手写路径: 文件被挪走/改名不会报错, 只会显示破图。"""
    refs: set[str] = set()
    html = (WEB / "index.html").read_text(encoding="utf-8")
    refs |= set(re.findall(r'(?:src|href)="((?!https?:|#|data:)[\w./-]+\.(?:png|svg|webp|jpg))"', html))
    for js in (WEB / "js").rglob("*.js"):
        refs |= set(re.findall(r'src="((?!https?:|data:)[\w./-]+\.(?:png|svg|webp|jpg))"', js.read_text(encoding="utf-8")))
    assert refs, "没解析出任何本地图片引用 —— 这条测试本身失效了"
    missing = sorted(r for r in refs if not (WEB / r).exists())
    assert not missing, f"引用了不存在的本地图片: {missing}"


def test_session_row_hover_never_toggles_display():
    """T47: 会话行的悬停/聚焦规则只许换 visibility。用 display 让时间离场、删除钮进场会改布局 ——
    24px 的按钮把 20px 的行撑到 32px, 悬停哪一行, 下面的行就整体下跳 4px。"""
    css = re.sub(r"/\*.*?\*/", "", (WEB / "style.css").read_text(encoding="utf-8"), flags=re.S)
    offenders = []
    for sel, body in re.findall(r"([^{}]*)\{([^{}]*)\}", css):
        parts = [p.strip() for p in sel.split(",") if re.search(r":hover\b|:focus-within\b", p)]
        if any(".session-item" in p for p in parts) and re.search(r"(?<![-\w])display\s*:", body):
            offenders.append(sel.strip() + " {" + body + "}")
    assert not offenders, offenders
    row = re.search(r"\.session-item\s*\{([^{}]*)\}", css)
    assert row and re.search(r"(?<![-\w])height:\s*30px", row.group(1)), "会话行必须定死行高(30px = h-7 行线 + 透明边框)"


def test_stop_button_marks_reply_interrupted():
    """按「停止」后, 气泡要留在半截并标出「已中断」。

    停止和切会话都靠 streamSeq 让旧流失效, 但两者后果不同: 切走的流该彻底闭嘴,
    用户自己按停的流则必须回头把气泡补上中断标记 —— 否则半截话看着像 Echo 自己断了,
    而刷新后后端标了 meta.interrupted 又冒出「已中断」, 前后对不上。"""
    chat = (WEB / "js" / "ui" / "chat.js").read_text(encoding="utf-8")
    assert 'stopInflight("stop")' in chat, "停止键必须以 stop 原因中止(区别于切会话)"
    assert re.search(r"stoppedByUser\s*=\s*stopReason\s*===?\s*['\"]stop['\"]", chat), \
        "中止时没记下是用户按的停止"
    assert re.search(r"if\s*\(\s*seq\s*===?\s*streamSeq\s*\|\|\s*stoppedByUser\s*\)", chat), \
        "重绘条件漏了 stoppedByUser: 用户按停的气泡不会被补上中断标记"
    assert "interrupted: aborted" in chat, "重绘时要把中断标记传给气泡"
