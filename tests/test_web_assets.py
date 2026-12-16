"""静态资产契约测试(T6): manifest 的 share_target/图标与真实文件一致.

前端无构建步骤, 用测试锁住 PWA 关键约定, 防手滑改坏安装/分享能力。
另锁两件事: 自包含页面(桌宠窗口、分享页)与主站「玄米」色板不得各说各话,
以及正文灰阶在真实背景上必须过 WCAG AA——这两处改错了不会白屏, 只会悄悄变丑。
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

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
        # 三种 import 形态都要算进依赖图: from "x" / import("x") / 裸副作用 import "x"(T53 语言表注册用)
        for static, dynamic, bare in re.findall(
                r'from\s+"([^"]+)"|import\(\s*"([^"]+)"|^import\s+"([^"]+)"', src, re.M):
            spec = (static or dynamic or bare).lstrip("/")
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


def test_narrow_panel_rows_keep_title_readable():
    """右栏只有 320px: 行里挤着按钮/次要信息时, 标题不能只剩几十像素。

    实测过的坑: 「你最近一直在想」的条目同时挂标题、「提过 N 次」和两个按钮,
    三者抢同一条基线 → 标题只剩 47px(每行三个字), 一条要点被撑成 230px 高的窄条。
    另一处: 待办卡的操作键虽然透明, 却一直占着 88px 的位置, 长标题白被挤掉三成。

    两条规则锁住: 带操作的条目让标题独占一行(换行而不是挤窄);
    平时透明的浮层控件一律绝对定位, 不占版面。"""
    css = re.sub(r"/\*.*?\*/", "", (WEB / "style.css").read_text(encoding="utf-8"), flags=re.S)
    rules = re.findall(r"([^{}]*)\{([^{}]*)\}", css)

    def rule_with(*needles: str) -> str:
        """找出选择器里同时含这些记号的规则, 返回它的声明体(没有则空串)."""
        for sel, body in rules:
            if all(n in sel for n in needles):
                return body
        return ""

    # 带操作的条目: 标题独占一行
    assert "flex-wrap: wrap" in rule_with(".today-item.has-ops"), \
        "带按钮的今日条目要能换行, 否则标题与按钮抢同一条基线"
    assert "flex: 1 1 100%" in rule_with(".today-item.has-ops", ".title"), \
        "带按钮的今日条目, 标题必须独占一行"
    # 平时透明的浮层控件: 绝对定位, 不占版面
    ops = rule_with(".task-card", ".ops")
    assert "position: absolute" in ops, \
        "待办卡的操作键仍在文档流里占位: 长标题被白挤掉三成"
    # 记忆卡早就是绝对定位, 别被改回去
    mops = rule_with(".memory-card", ".ops")
    assert "position: absolute" in mops, "记忆卡的操作键不该回到文档流里"
    # 次要信息必须能收缩: flex:none 是不许缩, 一句长说明能把右栏顶出横向滚动条
    meta = rule_with(".today-item", ".meta")
    assert "flex: none" not in meta, \
        "右栏次要信息不许收缩: 一句长说明(AI 计划那种)会撑到几百像素, 整个右栏错位"
    assert "min-width: 0" in meta, "右栏次要信息要能收缩换行"
    # 兜底: 右栏内容永远不该横向滚动
    body = rule_with(".tab-body")
    assert "overflow-x: hidden" in body, "右栏面板必须禁止横向滚动(超宽内容会顶乱整栏)"


def test_settings_pages_fill_the_width():
    """设置页各分类要铺满可用宽度, 不能窄半截空一条边。

    模型页是铺满型(#settings-main.fill), 别的分类以前一律 max-width:780px,
    窗口一宽右侧就空一大条 —— 同一个页面里两种宽度, 看着像没做完。
    约定: 内容区是两列栅格, 需要整行的卡片加 .wide 横跨两列, 窄屏回落单列。"""
    css = re.sub(r"/\*.*?\*/", "", (WEB / "style.css").read_text(encoding="utf-8"), flags=re.S)
    rules = re.findall(r"([^{}]*)\{([^{}]*)\}", css)

    def rule_with(*needles: str) -> str:
        for sel, body in rules:
            if all(n in sel for n in needles):
                return body
        return ""

    block = rule_with(".cfg-block")
    assert not re.search(r"max-width:\s*780px\s*;?\s*$", block.strip()), \
        "设置卡片仍被 780px 卡住: 窗口宽时右侧空一大条"
    assert any("max-width: none" in body for sel, body in rules if ".cfg-block" in sel), \
        "设置卡片要放开宽度上限(由两列栅格接管)"
    grid = next((body for sel, body in rules
                 if "#settings-body" in sel and "grid-template-columns" in body), "")
    assert "grid-template-columns: repeat(2" in grid, \
        "设置页内容区该是两列栅格, 而不是一列窄条"
    assert "grid-column: 1 / -1" in rule_with(".cfg-block", ".wide"), \
        "需要整行的卡片(.wide)必须能横跨两列"
    # 窄屏回落单列: 手机上两列会把输入框挤扁
    narrow = css[css.find("@media (max-width: 900px)"):][:400] if "@media (max-width: 900px)" in css else ""
    assert "grid-template-columns: 1fr" in narrow, "窄屏下设置页要回落单列"


def test_all_client_js_parses():
    """前端每个 .js 都要能被解析: 语法错误不报错, 只是整个页面白屏。

    真踩过: 在一个不是 async 的函数里写了一个 await, settings.js 整个模块解析失败,
    main.js 的 import 跟着失败, 于是 app 完全起不来 —— 没有任何报错, 只有空白页。
    这里逐个文件 node --check 一遍, 把这类事故挡在提交之前。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("环境里没有 node, 跳过前端语法检查")
    bad = []
    for f in sorted(WEB.rglob("*.js")):
        r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
        if r.returncode != 0:
            lines = [ln for ln in r.stderr.strip().splitlines() if ln.strip()]
            bad.append(f"{f.relative_to(WEB)}: {lines[-1] if lines else '解析失败'}")
    assert not bad, "前端脚本有语法错误(页面会白屏, 而且不报错):\n" + "\n".join(bad)


def test_settings_config_saves_carry_the_disk_version():
    """配置保存必须带上磁盘版本(后端乐观并发): 漏了就是 409。

    踩过两次: (1) 桌宠页那几个「即点即存」直接 PUT, 没带版本 → 全部 409, 点了没反应;
    (2) 存完不更新版本号 → 同一页第二次保存拿旧版本号, 被判成"被别人改过"。
    现在所有 PUT 只应出现在 putConfig 一处, 由它统一带版本并回写。"""
    js = (WEB / "js" / "ui" / "settings.js").read_text(encoding="utf-8")
    assert js.count('method: "PUT"') == 1, \
        "配置 PUT 只应出现在 putConfig 里: 别处直接 PUT 必然漏掉版本号"
    assert "body.version = CFG.version" in js, "保存时没带磁盘版本"
    assert "CFG.version = r.version" in js, "保存后没更新版本号: 同一页第二次保存会自撞 409"


def test_pet_and_memory_settings_sit_in_the_right_page():
    """设置项要待在对的地方: 免打扰时段是桌宠的事, 记忆的旋钮该在人设与记忆页。

    (人设与记忆页里放过一张「桌宠免打扰时段」卡 —— 跟人设、记忆都没关系;
     而记忆的检索条数/候选/命中线这些参数压根没有界面, 用户调不了。)"""
    js = (WEB / "js" / "ui" / "settings.js").read_text(encoding="utf-8")
    persona = js.split("const personaSection")[1].split("const alertsSection")[0]
    pet = js.split("const petSection")[1].split("/* 桌宠页交互")[0]
    assert "dnd_start" not in persona, "免打扰时段属于桌宠页, 不该出现在人设与记忆页"
    assert "dnd_start" in pet, "桌宠页要有免打扰时段"
    for field in ("cfg-memory-retrieval_k", "cfg-memory-max_candidates",
                  "cfg-memory-vector_threshold", "cfg-memory-summarize_after"):
        assert field in persona, f"记忆参数 {field} 该在人设与记忆页"


# ---------- 桌宠「常显不退场」防线: 待办卡悬停显隐 / 快速记待办可关 / 断线复位 chip ----------
# 三类问题同一根性: 元素一旦显形就没人负责收场。每个显形路径都必须有退场路径。


def test_pet_todo_card_is_hover_revealed_not_always_visible():
    """桌宠待办卡不常显也不整卡铺开: 悬停形象/操作条才露「待办 N 件 ▾」折叠头
    (与 #pet-ops 完全同一套悬停节奏), 点头部才展开明细, 全部离开 600ms 后收起,
    成功记待办只瞬显 5s。

    旧实现「有待办就常显」, 卡片整月挂在桌面正中; 上一版改成 document mousemove
    扫 HIT_ZONES[1] 矩形、显现即整卡明细 —— 用户要的是与唤起主窗按钮同款节奏:
    悬停只给个数条, 想看明细再点一下。易漏点: 悬停触发必须搭在 showOps/lateHide 上
    (两套节奏不同步就是两种常显); 卡要接得住鼠标(展开后光标挪到列表上不许收);
    显现转换必须折叠(否则上一次展开的明细被轮询直接带回来); 整个头部可点
    (▾ 只有几像素, 点不中)。
    """
    js = (WEB / "pet.js").read_text(encoding="utf-8")
    assert "待办常显" not in js, "pet.js 仍写着「待办常显」—— 待办卡应改为悬停显隐"
    assert not re.search(r'classList\.toggle\("hidden",\s*!tasks\.length\)', js), \
        "refreshTodos 仍按有无待办直接切显隐 —— 这正是常显的根源"
    # refreshTodos 只许收不许开: 显示权全在悬停/瞬显汇合点, 这里只保留「没待办强制收起」
    rt = re.search(r"async function refreshTodos\(\)\s*\{(.*?)\n\}", js, re.S)
    assert rt, "找不到 refreshTodos —— 这条测试的前提变了"
    assert 'remove("hidden")' not in rt.group(1) and 'toggle("hidden"' not in rt.group(1), \
        "refreshTodos 里自己开卡会绕过悬停/瞬显汇合点, 显示必须由 applyTodoVisibility 裁决"
    assert 'add("hidden")' in rt.group(1), "refreshTodos 没待办时要强制收卡"
    # 旧卡区机制已废弃: document mousemove 矩形扫描与气泡排除逻辑不该再出现
    # (HIT_ZONES 静态镜像也已废弃 —— 分区改为按可见元素实测下发, 菜单钳位用同一份缓存)
    assert "setupTodoCardHover" not in js, "旧 document mousemove 悬停检测(setupTodoCardHover)应整体删除"
    assert 'document.addEventListener("mousemove"' not in js, \
        "待办卡不许再靠 document mousemove 扫矩形显形 —— 触发源应与 #pet-ops 一致"
    assert "HIT_ZONES" not in js, \
        "静态分区镜像 HIT_ZONES 应删除 —— 空透明区照旧拦截正是它的问题, 分区已改为实测下发"
    assert 'invoke("set_pet_zones"' in js, \
        "pet.js 没有下发实测分区 —— Rust 穿透判定会永远停在保底静态三分区"
    assert "lastZones" in js, "右键菜单弹出钳位应使用实测分区缓存 lastZones"
    wire = re.search(r"function setupAvatarInteraction\(\)\s*\{(.*?)\n\}", js, re.S)
    assert wire, "找不到 setupAvatarInteraction —— 这条测试的前提变了"
    wb = wire.group(1)
    # ① 待办悬停与操作条同触发: 进 = 一起显, 退 = 共用同一段 600ms 宽限
    show = re.search(r"const showOps = \(\) => \{(.*?)\};", wb, re.S)
    late = re.search(r"const lateHide = \(\) => \{(.*?)\};", wb, re.S)
    assert show and "todoHover = true" in show.group(1) \
        and "applyTodoVisibility" in show.group(1), \
        "悬停形象/操作条时没有同步进入待办悬停态 —— 待办必须与操作条同一套触发"
    assert late and "todoHover = false" in late.group(1) \
        and "applyTodoVisibility" in late.group(1), \
        "离开形象/操作条后没有同步退出待办悬停态 —— 收起节奏必须与操作条一致"
    # ② 卡要接得住鼠标: 展开明细后光标从形象挪到卡上不许收, 离开卡重新排程
    for ev in ("mouseenter", "mouseleave"):
        assert re.search(rf'todoCard\.addEventListener\("{ev}"', wb), \
            f"待办卡缺 {ev} 接线: 展开后光标挪到卡上会被当成离开而收起"
    # ③ 显现转换先折叠: 每次重新悬停/瞬显都从头只给个数条
    vis = re.search(r"function applyTodoVisibility\(\)\s*\{(.*?)\n\}", js, re.S)
    assert vis, "缺少悬停/瞬显共用的可见性汇合点 applyTodoVisibility"
    vb = vis.group(1)
    assert 'contains("hidden")' in vb and 'add("collapsed")' in vb, \
        "显现时没有先折叠 —— 上一次展开的明细会被轮询/瞬显直接带回来"
    assert "600" in vb, "离开后没有 600ms 延迟收起(应与 #pet-ops 的 lateHide 同参数)"
    assert "todoHasItems" in vb, "汇合点没把「确有待办」当显示前提: 没待办也会被瞬显亮出来"
    # ④ 整个头部可点切换展开(旧实现只有 ▾ 按钮能切换, 与头部点击会双触发)
    assert '$("#todo-toggle").onclick' not in wb, "▾ 按钮仍单独绑 onclick —— 与头部点击会双触发"
    assert '$("#todo-card .todo-head").onclick' in wb, "头部整体没有接点击切换展开/收起"
    # ⑤ 失焦复位待办悬停态
    blur = re.search(r'window\.addEventListener\("blur", \(\) => \{(.*?)\}\);', wb, re.S)
    assert blur and "todoHover = false" in blur.group(1), \
        "window blur 处没把待办悬停态复位: 切走窗口后卡会挂着"
    flash = re.search(r"function flashTodoCard\(\)\s*\{(.*?)\n\}", js, re.S)
    assert flash, "缺少 quickAdd 成功后的待办卡瞬显 flashTodoCard"
    assert "5000" in flash.group(1), "瞬显没有 5s 截止 —— 会变成另一种常显"
    html = (WEB / "pet.html").read_text(encoding="utf-8")
    assert "待办小卡(常显, 可折叠)" not in html, "pet.html 注释还写着常显"
    assert "悬停形象" in html and "折叠头" in html, \
        "pet.html 缺少「悬停露折叠头、点头部展开」语义的新注释"


def test_pet_quick_add_can_be_closed():
    """双击弹出的快速记待办必须关得掉: ✕ / Esc / 点气泡外三条路, 且打字期间不被超时收走。

    旧实现只有 60s 兜底: 没有任何主动关闭手段, 而且聚焦打字时兜底照走 ——
    打到一半整张表单连字一起消失。
    """
    js = (WEB / "pet.js").read_text(encoding="utf-8")
    qa = re.search(r"function quickAdd\(\)\s*\{(.*?)\n\}", js, re.S)
    assert qa, "找不到 quickAdd —— 这条测试的前提变了"
    body = qa.group(1)
    assert 'id="qa-close"' in body, "快速记待办表单没有 ✕ 关闭按钮"
    assert '$("#qa-close").onclick = closeQaAdd' in body, "✕ 按钮没接到 closeQaAdd"
    assert "closeQaAdd" in body, "连一个统一的关闭出口都没有"
    assert "isComposing" in body, "Esc/回车前没有 isComposing 防御: 中文输入法组字中会误触"
    assert '=== "Escape"' in body, "输入框不支持 Esc 关闭"
    assert "flashTodoCard()" in body, "记待办成功后没调 flashTodoCard 瞬显待办卡"
    assert '"focus"' in body and '"blur"' in body, "聚焦/失焦没有挂起与重挂自动隐藏计时"
    assert "10000" in body, "失焦后没有 10s 自动收起"
    wire = re.search(r"function setupAvatarInteraction\(\)\s*\{(.*?)\n\}", js, re.S)
    assert wire, "找不到 setupAvatarInteraction —— 这条测试的前提变了"
    assert "state.qaOpen" in wire.group(1) and '"mousedown"' in wire.group(1), \
        "setupAvatarInteraction 里没有快速记待办的点外关闭(document mousedown)"


def test_pet_ws_close_resets_agent_chip():
    """WS 断线后端再也推不了 idle: 停在 thinking/tool 的「思考中…」chip 必须在 onclose 里就地复位。

    旧实现只认 WS 推的 idle —— 断线时 chip 永远挂着, 像 Echo 卡死在干活中。
    """
    js = (WEB / "pet.js").read_text(encoding="utf-8")
    m = re.search(r"ws\.onclose = \(\) => \{(.*?)\n  \};", js, re.S)
    assert m, "找不到 ws.onclose —— 这条测试的前提变了"
    body = m.group(1)
    assert "agentPhase" in body, "onclose 没有按 agent 相位判空: 空跳也会白收一遍"
    assert "setAgentStatus(null)" in body, "onclose 没有调 setAgentStatus(null) 复位状态 chip"


# ---------- 断线恢复自愈防线: 后端回来后, 停在「连不上后端」的视图必须自己对账 ----------
# 两处同一根性: "恢复"只修了状态点, 没人负责把停在错误态/过期的视图拉回来。
# 桌面壳先启动、后端晚几十秒才起来时实测(无头 Chrome 复现): 状态点绿了、WS 也连上了,
# 会话栏还停在「连不上后端」, 45 秒后依旧 —— 会话栏没有定时重试, 切页面也不会重拉
# (setView 不调 loadSessions; showLoadError 只替换骨架), 只有重新「确认连接」重跑 boot 才能救回来。


def test_backend_recovery_reconciles_views():
    """探活由「不通」转「通」的那一刻必须对账: 它是唯一知道「后端刚刚恢复」的地方。"""
    health = (WEB / "js" / "ui" / "health.js").read_text(encoding="utf-8")
    ping = re.search(r"export async function pingHealth\(\)\s*\{(.*?)\n\}", health, re.S)
    assert ping, "找不到 pingHealth —— 这条测试的前提变了"
    body = ping.group(1)
    assert re.search(r"const wasDown = st\.http === false;", body), \
        "恢复判定必须看上一次的探活结果(明确探到过不通), 否则每次探活成功都会触发对账"
    assert re.search(r'if \(ok && wasDown\) window\.dispatchEvent\(\s*'
                     r'new CustomEvent\("echo:backend-recovered"\)\)', body), \
        "探活恢复时没有广播 backend-recovered: 状态点绿了, 停在「连不上后端」的列表还是死的"
    # 用事件而不是直接 import live.js: live.js → sessions.js → chat.js → health.js, 直接 import 会成环
    assert not re.search(r'^import\s+[^;]*\blive\.js\b', health, re.M), \
        "health.js 不得直接 import live.js(会成环), 用 backend-recovered 事件解耦"

    live = (WEB / "js" / "live.js").read_text(encoding="utf-8")
    assert re.search(r'window\.addEventListener\("echo:backend-recovered",\s*reconcile\)', live), \
        "没有人在听 backend-recovered: 恢复广播发了也没人刷新视图"
    kinds = re.search(r"RECONCILE_KINDS\s*=\s*\[(.*?)\]", live, re.S)
    assert kinds, "live.js 找不到 RECONCILE_KINDS —— 这条测试的前提变了"
    assert set(re.findall(r'"(\w+)"', kinds.group(1))) == {
        "sessions", "tasks", "events", "memories", "reminders",
        "push_status"}, "对账范围变了: 六类视图都要覆盖(push_status=T61 送达红点)"


def test_ws_reconnect_reconciles_views():
    """WS 重连后必须对账, 且「连上过没有」的标记必须在模块级。

    踩过: 标记写成 connectWS() 里的局部变量 —— 每次重连都新建 socket、重新算「首次」,
    而 onopen 一个 socket 只触发一次, 对账分支成了永远走不到的死代码
    (实测: 掉线期间别处新增的会话, 重连后列表里没有)。"""
    push = (WEB / "js" / "push.js").read_text(encoding="utf-8")
    fn = re.search(r"export function connectWS\(\)\s*\{(.*?)\n\}", push, re.S)
    assert fn, "找不到 connectWS —— 这条测试的前提变了"
    body = fn.group(1)
    assert re.search(r"if \(everOpened\) reconcile\(\);", body), \
        "WS 重连后没有对账: 掉线期间的数据变更会一直缺到下次手动刷新"
    assert "everOpened = true;" in body, "连上后没有落标记: 下一次重连仍会被当成首次"
    assert not re.search(r"\b(?:let|const|var)\s+everOpened\b", body), (
        "everOpened 声明在 connectWS() 里: 每次重连都重新算「首次」, 对账分支永远走不到 —— 必须放模块级")
    assert re.search(r"^let everOpened = false;", push, re.M), "模块级缺少 everOpened 标记"
    assert re.search(r'import \{[^}]*\breconcile\b[^}]*\} from "\./live\.js";', push), \
        "push.js 没有从 live.js 引入统一的对账入口 reconcile"


def _locale_entry(name: str, key: str) -> str:
    src = (WEB / "js" / "locales" / f"{name}.js").read_text(encoding="utf-8")
    m = re.search(rf'^\s*"{re.escape(key)}"\s*:\s*"((?:[^"\\]|\\.)*)"', src, re.M)
    assert m, f"语言表 {name} 缺 key: {key}"
    return m.group(1)


def test_load_error_hint_matches_real_recovery_behavior():
    """错误态的提示不能指一条不存在的退路。

    原文案「切到别的页面再回来可以重试」不属实: setView 不重拉会话栏, showLoadError 只替换
    骨架(列表非空时失败是静默保留旧内容) —— 照着切了页面也不会恢复。现在恢复靠探活/重连
    自动对账, 文案要照实说。"""
    zh, en = _locale_entry("zh-CN", "dom.retryHint"), _locale_entry("en-US", "dom.retryHint")
    assert "切" not in zh and "自动" in zh, f"中文提示仍在指「切页面重试」或没说明会自动恢复: {zh}"
    assert "switch" not in en.lower() and "automat" in en.lower(), f"英文提示同上: {en}"


# ---------- 设置页整理(T56): 分类归属 · 控件统一 · 文案双语 ----------
# 诊断(截图 + 量化): 导航 6 项平铺无分组, 「运行状态」里混着写操作的设置(MCP 开关/更换后端);
# 布尔项是裸 checkbox、下拉里是内部标识(morning_brief); 双列卡片不等高留洞;
# 手机 390px 下「提醒与推送」横向溢出 78px; 英文界面下人设/提醒/桌宠三页 81 条硬编码中文。

_SETTINGS = WEB / "js" / "ui" / "settings.js"
_CSS = WEB / "style.css"


def _between(src: str, start: str, end: str) -> str:
    assert start in src and end in src, f"锚点变了(start={start!r}, end={end!r}) —— 这条测试的前提变了"
    return src.split(start)[1].split(end)[0]


def test_settings_nav_is_grouped_and_status_is_read_only():
    """导航分「设置 / 关于」两组; 「运行状态」只陈述事实, 不含任何会改配置的操作。

    以前状态页里挂着 MCP 开关和「更换后端地址」: 点进去想看一眼状态, 却混着要动配置的控件。
    这些归到新的「连接与安全」; 状态页只剩只读事实 + 一个去那里的入口。"""
    js = _SETTINGS.read_text(encoding="utf-8")
    order = re.search(r"const SECTIONS\s*=\s*\[(.*?)\];", js, re.S)
    assert order, "找不到 SECTIONS —— 这条测试的前提变了"
    ids = re.findall(r"\b(\w+Section)\b", order.group(1))
    assert ids == ["uiSection", "modelSection", "personaSection", "alertsSection", "notifySection",
                   "petSection", "connSection", "statusSection"], f"分类顺序变了: {ids}"
    assert re.search(r'group:\s*"about"', _between(js, "const statusSection", "const uiSection")), \
        "运行状态必须标在「关于」组"
    assert re.search(r"const GROUP_KEYS\s*=\s*\{[^}]*settings[^}]*about[^}]*\}", js), "缺少分组标题表 GROUP_KEYS"
    assert "scat-group" in js, "导航没有渲染分组标题(.scat-group)"

    status = _between(js, "const statusSection", "const uiSection")
    assert "putConfig(" not in status, "运行状态页不许再有写操作: 设置项归「连接与安全」"
    assert "triggers_enabled.join" not in status, "状态页不该把触发器的内部名(morning_brief)直接印给用户"
    assert "data-update-panel" in status and "inTauri()" in status, \
        "状态页的版本行缺更新卡片(桌面端): 版本看旧了想查一下还得去别的分类找"

    conn = _between(js, "const connSection", "/* 当前参数猫的名字")
    for needle, why in (('id: "conn"', "缺少「连接与安全」分类"),
                        ('id="btn-change-backend"', "「更换后端地址」应从状态页迁到连接页"),
                        ('id="cfg-mcp-enabled"', "MCP 开关应从状态页迁到连接页"),
                        ('id="cfg-ingest-allow_private"', "连接页缺「链接抓取内网」开关(ingest.allow_private 界面里没有)"),
                        ("needsCfg: true", "连接页要存配置: PUT 得带 /api/config 的磁盘版本, 漏了就是 409")):
        assert needle in conn, why


def test_instant_save_switches_verify_the_receipt():
    """即点即存的开关(对外开放 / 链接抓取)必须认回执里的实际值, 不能只看 HTTP 200。

    旧后端不认识的分区会被 apply_edit 静默忽略并回 200(T52 教训里的「假成功」)——
    只看状态码就当存上了, 用户看到已开其实没开。回执回调也要钉住: 一个"永远返回 on"的
    错回调能骗过调用形态检查, 假成功照样漏过去。"""
    js = _SETTINGS.read_text(encoding="utf-8")
    helper = re.search(r"async function saveSwitch\((.*?)\)\s*\{(.*?)\n\}", js, re.S)
    assert helper, "缺少即点即存开关的统一入口 saveSwitch —— 这条测试的前提变了"
    body = helper.group(2)
    assert "applied(r) !== on" in body, "saveSwitch 没有核对回执: 旧后端假成功时开关不会弹回"
    assert "sw.checked = !on" in body, "没存上时没有把开关弹回原位"
    assert "putConfig(patch)" in body, "开关必须走 putConfig 保存(统一带磁盘版本)"
    conn = _between(js, "const connSection", "/* 当前参数猫的名字")
    for section, field, applied in (("mcp", "enabled", "r.config?.mcp?.enabled"),
                                    ("ingest", "allow_private", "r.config?.ingest?.allow_private")):
        assert re.search(rf'saveSwitch\(\s*e\.target,\s*\{{\s*{section}:\s*\{{\s*{field}:\s*e\.target\.checked\s*\}}\s*\}}', conn), \
            f"{section}.{field} 开关没有走 saveSwitch"
        assert applied in conn, f"{section}.{field} 的回执回调缺失: 假成功检测靠它认出后端实际认下的值"


def test_boolean_settings_use_the_switch_control():
    """设置页(settings.js)里的布尔项一律用开关样式: 裸 checkbox 缩在 130px 标签列后面
    像一颗落单的小方块。范围只限本文件 —— 模型页(models.js)属并行会话的作业面,
    那边还有一个裸 checkbox 待它的作者处理。"""
    js = _SETTINGS.read_text(encoding="utf-8")
    boxes = re.findall(r'<input type="checkbox"[^>]*>', js)
    assert len(boxes) >= 5, f"只找到 {len(boxes)} 个 checkbox —— 这条测试的前提变了"
    naked = [b for b in boxes if not re.search(r'class="[^"]*\bsw\b[^"]*"', b)]
    assert not naked, f"这些 checkbox 没用开关样式(class 含 sw): {naked}"
    css = _CSS.read_text(encoding="utf-8")
    rule = re.search(r"#settings-body input\[type=\"?checkbox\"?\]\.sw\s*\{([^}]*)\}", css)
    assert rule and "appearance: none" in rule.group(1), "样式表缺开关规则(纯 CSS 胶囊开关)"


def test_settings_layout_rules():
    """排版的硬约定, 改错了不报错、只是变丑或被截断:
    (1) 双列卡片同行等高(以前 align-items: start, 左 251px/右 287px 中间留洞);
    (2) 宽卡里的输入/下拉限宽, 不再横向拉满 ~740px;
    (3) 手机上不出横向滚动。真因(浏览器里逐项隐藏实验): 栅格项默认 min-width:auto, 同列一张卡里的
        下拉(固有宽度 = 最长选项的文字宽)就能把整列顶到 452px, 同列其余卡跟着被截断 —— 所以栅格项
        必须 min-width:0; 其次是行内的 <input>(min-width:auto = 固有宽度)要能缩, 放不下要换行。"""
    css = re.sub(r"/\*.*?\*/", "", _CSS.read_text(encoding="utf-8"), flags=re.S)
    rules = dict(re.findall(r"([^{}]*)\{([^{}]*)\}", css))
    grid = next((b for s, b in rules.items() if "#settings-body" in s and "grid-template-columns" in b
                 and "repeat(2" in b), "")
    assert "align-items: stretch" in grid and "align-items: start" not in grid, \
        "设置页双列栅格要同行等高(align-items: stretch)"
    assert any("#settings-body" in s and "max-width" in b for s, b in rules.items() if ".frow" in s), \
        "设置页的输入/下拉没有限宽"
    assert re.search(r"#settings-main:not\(\.fill\) #settings-body > \* \{ min-width: 0; \}", css), \
        "设置页的栅格项没有 min-width:0: 一个长选项的下拉就能把整列顶出手机屏幕"
    assert re.search(r"#settings-body \.trig-row > input \{ min-width: 0; \}", css), \
        "触发器行的 <input> 没法收缩(min-width:auto = 固有宽度)"
    narrow = " ".join(_block_at(css, m.end() - 1) for m in re.finditer(r"@media[^{]*\(max-width:\s*560px\)", css))
    assert re.search(r"\.trig-row[^{]*\{[^}]*flex-wrap:\s*wrap", narrow), \
        "手机上 .trig-row 没有换行: 放不下的控件会被截断"
    assert re.search(r"\.frow:not\(\.sw-row\):not\(\.col\) > span \{[^}]*flex: 1 1 100%", narrow), \
        "手机上普通字段行的标签没有落到控件上一行(130px 标签列 + 控件挤不进卡内宽度)"
    assert any(sel.strip() == ".scat-group" for sel in rules), "样式表缺导航分组标题(.scat-group)"
    assert re.search(r"\.choice-card:has\(input:checked\)", css), "桌宠模式的单选卡缺选中态(.choice-card)"


def test_settings_strings_are_all_localized():
    """settings.js 的界面文案必须全部走语言表: 两份表都有的 key, 且代码里(注释除外)不留中文字面量。

    实测英文界面下人设/提醒/桌宠三页有 81 条仍是中文; 另有 settings.saveConfig 等 key 早就建好却没接上。
    留一个白名单: 语言徽标「中」是刻意不翻译的字。"""
    js = _SETTINGS.read_text(encoding="utf-8")
    zh = (WEB / "js" / "locales" / "zh-CN.js").read_text(encoding="utf-8")
    en = (WEB / "js" / "locales" / "en-US.js").read_text(encoding="utf-8")
    # 两种引用都算: 完整的字面量 t("key"), 以及写在线性表里的 key(TRIG_STYLE_KEYS / PET_MODES 等,
    # 运行时经变量传给 t())。t("ui.theme." + v) 这类动态拼接的前缀以点结尾, 不是完整 key。
    used = set(re.findall(r'\bt\("([a-z][\w.-]+)"\)', js))
    used |= set(re.findall(r'"((?:settings|ui|pet|reminders|models|push)\.[\w.-]+)"', js))
    used = {k for k in used if not k.endswith(".")}
    assert len(used) >= 40, f"只解析到 {len(used)} 个 key —— 这条测试的前提变了"
    missing = sorted(k for k in used if f'"{k}"' not in zh or f'"{k}"' not in en)
    assert not missing, f"语言表缺 key: {missing}"

    code = re.sub(r"/\*.*?\*/", "", js, flags=re.S)          # 块注释
    code = re.sub(r"(?<![:\w])//.*", "", code)                # 行注释(: 前缀排除 URL 里的 //)
    # 逐行找 CJK: 只匹配双引号字符串会漏掉模板串里的中文(它们同样会被直接印给用户)
    bad = []
    for line in code.splitlines():
        ctx = [h for h in re.findall(r"[一-鿿]+", line) if h != "中"]   # 「中」= 语言徽标, 刻意不翻译
        if ctx:
            bad.append(line.strip()[:80])
    assert not bad, f"settings.js 代码里还有硬编码中文(应改走 t()): {bad}"


def test_missing_settings_are_exposed():
    """配置里有、后端一直在用、界面却没处改的值(T56 对账, T63 归位):
    对话参数(温度/历史条数)与看图模型是**模型调用行为**, 归「模型 → 通用设置」——
    用户拍板"对话参数在人设里不合理"; ingest.allow_private 在连接页即点即存。
    persona.name 不在列: 后端没有任何读取点, 加了界面也是假的。"""
    js = _SETTINGS.read_text(encoding="utf-8")
    persona = _between(js, "const personaSection", "const alertsSection")
    for needle in ("cfg-llm-temperature", "cfg-llm-max_history", "cfg-llm-vision_model"):
        assert needle not in persona, f"{needle} 该在模型页, 不该留在人设页"
    assert 'saveConfig(["persona", "memory"])' in persona, "人设页保存只收 persona + memory"

    models_js = (WEB / "js" / "ui" / "models.js").read_text(encoding="utf-8")
    general = models_js.split("function renderGeneral")[1].split("function renderEmbedding")[0]
    for needle in ('id="mp-temperature"', 'id="mp-history"', "vision_model", 'step="0.01"'):
        assert needle in general, f"模型页通用设置缺 {needle}"
    assert re.search(r"putGlobal\(\{\s*llm:\s*\{[^}]*temperature", general), \
        "模型页通用设置没有提交温度: 保存按钮只存了思考档位"
    assert re.search(r"putGlobal\(\{\s*llm:\s*\{[^}]*max_history", general), \
        "模型页通用设置没有提交历史条数"
    assert re.search(r"putGlobal\(\{\s*llm:\s*\{[^}]*vision_model", general), \
        "模型页通用设置没有提交看图模型"
    # 量程钳制: 允许两种等价写法 —— 直接 Math.min/max, 或抽成 clamp(v, lo, hi, d) 辅助函数
    # (后者内部也是 Math.min(hi, Math.max(lo, ...))). 断言"有钳制"这个契约, 不绑字面量.
    clamped = (("Math.min(1, Math.max(0" in general and "Math.min(200, Math.max(1" in general)
               or (re.search(r"clamp\([^,]+,\s*0,\s*1,", general)
                   and re.search(r"clamp\([^,]+,\s*1,\s*200,", general)))
    assert clamped, \
        "对话参数在模型页丢了量程钳制: 手改出界的配置值会被一次保存悄悄改写"

    llm_routes = (Path(__file__).resolve().parent.parent / "src" / "echo" / "api" / "routes" / "llm.py")
    src = llm_routes.read_text(encoding="utf-8")
    assert re.search(r'"llm":\s*\{[^}]*temperature[^}]*max_history[^}]*vision_model', src, re.S), \
        "/api/llm/settings 没有回显温度/历史条数/看图模型: 模型页通用设置的初值没来源"


def test_save_confirmation_survives_the_config_rerender():
    """带保存按钮的两页(人设 / 提醒), 「✓ 已保存」必须扛得住保存自己触发的重渲染。

    实测(浏览器里记 #cfg-result 的变化): 提示在第 314ms 出现, 3ms 后就被 WS config 广播触发的
    重渲染冲掉 —— 用户点了保存, 却从来看不到任何确认。桌宠页早有 restoreResult 兜底
    (操作反馈存模块级, 重渲染后回填), 这两页一直没接。"""
    js = _SETTINGS.read_text(encoding="utf-8")
    save = js.split("async function saveConfig")[1]
    assert "showResult(" in save, "saveConfig 没有走 showResult: 结果只写进当前节点, 重渲染即丢"
    for start, end, name in (("const personaSection", "const alertsSection", "人设"),
                             ("const alertsSection", "const ACT_META", "提醒")):
        assert "restoreResult()" in _between(js, start, end), f"{name}页重渲染后没有回填保存结果(restoreResult)"


def test_settings_controls_keep_a11y_semantics():
    """T56 换控件时别把语义换丢(评审发现的四处):
    (1) 分组标题插在 role=tablist 里对读屏是非法内容模型 → aria-hidden 退为纯视觉;
    (2) 桌宠大小从原生 radio 组改成按钮段, 没有 pressed 语义读屏听不出当前档位 → aria-pressed 并随点击同步;
    (3) 单选卡的选中态只靠 :has —— 不支持的引擎上选中完全不可见 → JS 同步 .sel 类兜底;
    (4) 删空触发器后空态提示要回来(它只在初始渲染时存在)。"""
    js = _SETTINGS.read_text(encoding="utf-8")
    assert 'class="scat-group" aria-hidden="true"' in js, \
        "导航分组标题没有 aria-hidden: role=tablist 里混入非 tab 节点, 读屏用户会听到一堆孤儿文本"
    pet = _between(js, "const petSection", "/* 当前参数猫的名字")
    assert 'id="pet-scale-seg" role="group"' in pet and 'aria-pressed="' in pet, \
        "桌宠大小的分段控件没有 pressed 语义: 读屏听不出当前是哪一档"
    assert "classList.toggle(\"active\", x === b);" in js and "aria-pressed" in \
        re.search(r'querySelectorAll\("#pet-scale-seg button"\)\.forEach\(x => \{(.*?)\}\);', js, re.S).group(1), \
        "点击分段控件时没有同步 aria-pressed"
    assert 'choice-card ${petMode === v ? "sel" : ""}' in pet and \
        re.search(r'querySelectorAll\("#settings-body \.choice-card"\)\.forEach\(c =>\s*\n?\s*c\.classList\.toggle\("sel"', js), \
        "单选卡缺 .sel 类兜底: 不支持 :has 的引擎上选中态不可见"
    trig = _between(js, "function removeTrigRow", "/* 触发器的一行")
    assert "trig-empty" in trig, "删空触发器后没有恢复空态提示: 那块卡片会永远空白"


def test_desktop_only_settings_stay_inside_tauri_guards():
    """壳功能进设置页(T62), 但桌面专属的控件必须全部躲在 inTauri() 里:
    浏览器/PWA 打开设置页时这些控件不存在, invoke 不该被碰到(否则整页抛异常)。
    开机自启/检查更新走 lib.rs 的三个窄命令(布尔或无参, 页面指定不了任何路径);
    跟随鼠标只转发 pet-toggle-follow 让宠物窗自翻转(双写 localStorage 会竞态)。"""
    js = _SETTINGS.read_text(encoding="utf-8")
    conn = _between(js, "const connSection", "/* 当前参数猫的名字")
    assert "inTauri()" in conn, "「本机」卡没有桌面环境判断: 浏览器打开设置页会 invoke 失败"
    for cmd in ("autostart_get", "autostart_set"):
        assert f'invoke("{cmd}"' in conn, f"连接页缺壳命令 {cmd} 的调用(autostart_set 带参数, 不查右括号)"
    # 更新卡片(更新器 v2): 壳是状态机, 页面按事件渲染 —— 命令全部由 mountUpdatePanel
    # 的 inTauri 路径发起, 浏览器打开设置页时一个 invoke 也不会被碰到
    assert "mountUpdatePanel()" in conn, "连接页没挂更新卡片"
    panel = _between(js, "function mountUpdatePanel()", "/* ---------- ⑦ 运行状态")
    assert "function mountUpdatePanel()" in js and "inTauri()" in panel, \
        "mountUpdatePanel 没有 inTauri 守卫: 浏览器端会调不存在的壳命令"
    for cmd in ("update_status", "update_check", "update_download", "update_cancel", "update_install"):
        assert f'invoke("{cmd}"' in js, f"更新卡片缺壳命令 {cmd}"
    assert 'listen("update-status"' in js and 'listen("update-open"' in js, \
        "更新卡片没监听壳的事件(进度全靠它推送)"
    pet = _between(js, "const petSection", "const SECTIONS")   # 接线在 bindPetPage 里, 段要盖到 SECTIONS 前
    assert "pet-toggle-follow" in pet and "pet_follow" in pet, \
        "桌宠页缺「跟随鼠标」开关: 应只转发事件让宠物窗自翻转, 不双写存储"


def test_notify_switch_and_push_server_config_are_wired():
    """桌面/浏览器的系统通知要有开关(notify 首行短路), 推送服务端要能在页面配置(T62):
    开关即点即存、密钥一键生成(私钥不出 API)、subject 可改。"""
    push = (WEB / "js" / "push.js").read_text(encoding="utf-8")
    notify = re.search(r"async function notify\(title, body\)\s*\{(.*?)\n\}", push, re.S)
    assert notify, "找不到 notify —— 这条测试的前提变了"
    assert "echo_notify_off" in notify.group(1), \
        "notify 没读系统通知开关: 关掉后系统通知照弹"
    js = _SETTINGS.read_text(encoding="utf-8")
    notify_sec = _between(js, "const notifySection", "const petSection")
    assert 'id="cfg-notify-off"' in notify_sec and "echo_notify_off" in notify_sec, \
        "通知页缺系统通知开关(或没写 echo_notify_off): 只有读者没有写者, 开关是死的"
    for needle, why in (('"cfg-webpush-enabled"', "缺推送服务端开关"),
                        ('"cfg-webpush-subject"', "缺 subject 输入"),
                        ("btn-vapid-generate", "缺「生成密钥」按钮"),
                        ("/push/vapid/generate", "没有调生成接口"),
                        ("saveSwitch", "webpush.enabled 不走统一开关入口")):
        assert needle in notify_sec, why
    assert re.search(r'saveSwitch\(\s*e\.target,\s*\{\s*webpush:\s*\{\s*enabled:\s*e\.target\.checked\s*\}\s*\}', notify_sec), \
        "webpush.enabled 开关没有走 saveSwitch"


def test_vision_model_setting_is_exposed():
    """专用看图模型是模型的事(T63): 归「模型 → 通用设置」, 与思考档位、对话参数并列;
    留空 = 用主模型(后端既有语义)。"""
    models_js = (WEB / "js" / "ui" / "models.js").read_text(encoding="utf-8")
    assert "vision_model" in models_js, "模型页缺看图模型"
    js = _SETTINGS.read_text(encoding="utf-8")
    persona = _between(js, "const personaSection", "const alertsSection")
    assert "cfg-llm-vision_model" not in persona, "看图模型该在模型页, 不该留在人设页"
    save = js.split("async function saveConfig")[1]
    assert "vision_model" not in save, "人设页的 saveConfig 还在收集看图模型(已归模型页)"


def test_vision_model_is_a_real_select():
    """看图模型必须是真下拉(T63 回归; 用户反馈「下拉显示又是文字输入」).

    `<input list=datalist>` 是原生组合框: 带下拉箭头却接受任意文字, 弹出的原生
    列表不可控、会溢出盖住说明 —— 思考档位(c37a156)已经踩过同一个坑并改成真
    select. 看图模型是有限集合(当前供应商已存的模型), 同样用 select：
    - 空选项 = 用主模型(沿用 placeholder 文案);
    - 已存值不在清单时补进选项(换过供应商/手改过配置), 不能被 select 静默换掉;
    - 帮助文案不能再承诺「也可手输」.
    """
    models_js = (WEB / "js" / "ui" / "models.js").read_text(encoding="utf-8")
    general = models_js.split("function renderGeneral")[1].split("function renderEmbedding")[0]
    assert re.search(r'<select id="mp-vision"[^>]*class="[^"]*\bmp-select\b', general), \
        "看图模型不是真下拉(又退回 input+datalist 了)"
    assert "datalist" not in general.lower(), "看图模型还在用 datalist"
    assert "visionOptions(" in general, "通用设置没有用统一的下拉选项构造"
    helper = models_js.split("function visionOptions")[1].split("function renderGeneral")[0]
    assert "modelList(activeId())" in helper, "下拉没列当前供应商已存的模型"
    assert "models.visionPlaceholder" in helper, "空选项「留空 = 用主模型」缺失"
    assert re.search(r"!all\.includes\(v\)", helper), \
        "已存值不在清单时没补进选项: select 会静默显示成别的值"
    zh = (WEB / "js" / "locales" / "zh-CN.js").read_text(encoding="utf-8")
    en = (WEB / "js" / "locales" / "en-US.js").read_text(encoding="utf-8")
    assert "也可手输" not in zh, "看图模型改成下拉后, 帮助文案还写着「也可手输」"
    assert "you can also type" not in en.lower(), "英文帮助文案还写着可以手输"


def test_delivery_dot_guides_to_notify_category():
    """T61 两级红点: 齿轮 → 设置分类「通知与推送」→ 打开该分类即已读.

    用户实测反馈: 齿轮红点点进设置后不知道是哪个分类——引导必须落到具体分类上。"""
    pushdot = (WEB / "js" / "ui" / "pushdot.js").read_text(encoding="utf-8")
    assert '"#settings-dot"' in pushdot and '"#notify-dot"' in pushdot, \
        "pushdot 必须同时维护齿轮与分类两级红点"
    settings = _SETTINGS.read_text(encoding="utf-8")
    assert re.search(r'id="notify-dot"', settings), "设置导航的「通知与推送」缺少引导点"
    assert re.search(r's\.id === "notify"', settings), "引导点只应挂在通知分类上"
    assert "refreshPushDot()" in settings, "导航列(重)建后没有刷新分类红点"
    assert "ackPushDot()" in settings, "通知区挂载没有触发已读(红点点进去不消失)"


def test_delivery_status_line_is_semantically_styled():
    """T61 状态行视觉分层: 失败=红主行/琥珀出路/灰细节, 成功=绿, 未配置=灰.

    用户实测反馈: 报错一整块灰字一眼看不出哪条是错误、哪句是出路。"""
    settings = _SETTINGS.read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert 'class="status-line"' in settings, "状态行没接新样式类"
    assert "status-line fail" in settings and "status-line ok" in settings
    assert ".status-line.fail b" in css, "失败主行没有红色加粗"
    assert ".status-line.fail .hint" in css, "出路提示没有独立配色"
    assert ".status-line.fail .detail" in css, "原始错误没有弱化成小字"


def test_setup_wizard_keeps_draft_across_reopens():
    """首次配置时后台请求吃 401 会反复重开连接向导并把字段重置成默认值
    (openSetup 每次 value=state||默认, chat.js 的 setUnauthorizedHandler 逢 401 必调)——
    用户输入的地址/令牌不能被打掉: 输入即存草稿(main.js), openSetup 恢复草稿,
    连接成功由 finishConnect 清除。"""
    setup_js = (WEB / "js" / "ui" / "setup.js").read_text(encoding="utf-8")
    main_js = (WEB / "js" / "main.js").read_text(encoding="utf-8")
    for key in ("echo_setup_url_draft", "echo_setup_token_draft"):
        assert f'getItem("{key}")' in setup_js, f"openSetup 未恢复草稿 {key}: 切页/401 后用户输入会被重置成默认地址"
        assert f'removeItem("{key}")' in setup_js, f"finishConnect 未清草稿 {key}: 连上后旧草稿会一直顶着"
        assert f'{key}' in main_js, f"main.js 缺 {key} 的 input 监听: 草稿根本不会落盘"


def test_unauthorized_prompt_yields_to_user_dismissal():
    """T67: 后台 401 不能把用户点掉的连接向导一直弹回来.

    浏览器打开启了鉴权的后端而未填令牌: 启动/切页/30s 探活都会吃 401,
    401 处理器原来无条件 openSetup → 点「先不用，回头再配」后一点别的页面
    (或等 30 秒)向导就弹回来, 等于关不掉。401 传播(自动)打开须带 auto 标记,
    且用户关闭后自动打开短路; 显式打开/连接成功重新放行。"""
    setup_js = (WEB / "js" / "ui" / "setup.js").read_text(encoding="utf-8")
    chat_js = (WEB / "js" / "ui" / "chat.js").read_text(encoding="utf-8")
    assert "openSetup(msg, { auto: true })" in chat_js, "401 处理器没标 auto: 后台 401 仍会把向导弹回来"
    m = re.search(r'function openSetup\(err = "", \{ auto = false \} = \{\}\) \{(.*?)\n\}', setup_js, re.S)
    assert m, "openSetup 缺少 auto 选项 —— 这条测试的前提变了"
    body = m.group(1)
    assert "auto && autoSuppressed" in body, "auto 打开没有在用户关闭后短路: 向导还是会弹回来"
    assert "if (!auto) autoSuppressed = false" in body, "显式打开没解除抑制: 点了后端地址向导也不出来"
    close = re.search(r"function closeSetup\(\) \{(.*?)\n\}", setup_js, re.S)
    assert close and "autoSuppressed = true" in close.group(1), "关闭向导没记下抑制标记"
    assert "autoSuppressed = false" in setup_js.split("async function finishConnect")[1], \
        "连接成功后没清除抑制标记"


def test_status_panel_only_checkmarks_usable_models():
    """状态面板曾经「名字有值就打 ✓」: 部署模板默认带 glm-4.6/embedding-3 名字,
    空 Key 的新装用户看到的是「✓ glm-4.6 / ✓ embedding-3」——第一次部署就被误导。
    看图必须过 llm.configured, 向量检索必须过 embedding.configured(后端算「真的能用」)。"""
    js = (WEB / "js" / "ui" / "settings.js").read_text(encoding="utf-8")
    assert "s.llm.configured && s.llm.vision" in js, "看图没按 LLM 已配置门控: 空 Key 也会打 ✓"
    assert "s.embedding.configured" in js, "向量检索没按 configured 门控: 空 Key 也会打 ✓"
    assert 's.embedding.enabled ? `<span class="tag-ok">' not in js, \
        "向量检索仍在用 enabled(名字)打 ✓: 模板默认值会被误当成已配置"


def test_home_topbar_has_github_link():
    """T66: 首页顶栏要有 GitHub 仓库入口 —— 图标链接, 新窗口 + noopener, 标题走 i18n."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert '<symbol id="i-github"' in html, "index.html 缺少 #i-github 图标符号"
    box = re.search(r'<div class="home-top-right">(.*?)</div>', html, re.S)
    assert box, "找不到首页顶栏右侧区域(.home-top-right)"
    m = re.search(r'<a[^>]*\bid="h-github"[^>]*>', box.group(1))
    assert m, "首页顶栏右侧缺少 #h-github 入口"
    tag = m.group(0)
    assert 'href="https://github.com/tuxinlab/Echo"' in tag, tag
    assert 'target="_blank"' in tag and "noopener" in tag, f"仓库链接要新窗口+noopener: {tag}"
    assert 'data-i18n-title="nav.github"' in tag, "入口标题没走 i18n(nav.github)"


def test_status_page_has_github_link():
    """T66: 设置 → 关于 → 运行状态的数据卡里有仓库文字链接, 新窗口 + noopener + i18n 标签."""
    js = _SETTINGS.read_text(encoding="utf-8")
    status = _between(js, "const statusSection", "const uiSection")
    assert "https://github.com/tuxinlab/Echo" in status, "运行状态页缺少 GitHub 仓库链接"
    assert 'target="_blank"' in status and 'noopener' in status, "仓库链接要新窗口 + noopener"
    assert 't("settings.about.github")' in status, "仓库行标签没走 i18n(settings.about.github)"


def test_backend_down_settings_keep_shell_capabilities():
    """后端连不上时设置页曾只剩尺寸不一的空白卡(各分类 mount 的半成品容器),
    连「检查更新/开机自启」也跟着消失 —— 更新是本机能力, 不该被后端配置拖下水。
    统一失败卡必须: 有明确文案 + 重试 + 连接入口 + 更新面板(壳内)。"""
    js = _SETTINGS.read_text(encoding="utf-8")
    fn = re.search(r"function showBackendDown\(el, err\)\s*\{(.*?)\n\}", js, re.S)
    assert fn, "缺少后端断开时的统一失败卡 showBackendDown"
    body = fn.group(1)
    assert "data-update-panel" in body, "失败卡里没有更新面板: 后端没配就看不到更新了"
    assert "mountUpdatePanel()" in body, "失败卡没挂更新卡片"
    assert 'id="offline-connect"' in body and "openSetup()" in body, "失败卡缺「连接后端」入口"
    assert 'id="offline-retry"' in body, "失败卡缺重试"
    open_fn = _between(js, "export async function openSettings", "/* 所有配置保存都从这里走")
    assert "showBackendDown(body, e)" in open_fn, \
        "openSettings 失败仍走旧 showLoadError: 半成品容器会留在页面上"

    setup = (WEB / "js" / "ui" / "setup.js").read_text(encoding="utf-8")
    assert 't("setup.foundNeedTokenHint")' in setup and "$(\"#setup-token\").focus()" in setup, \
        "发现的需要令牌实例: 少了聚焦令牌框的引导(直接连接必然 401)"


def test_update_dot_and_clean_labels():
    """发现新版本时工作台/首页的设置齿轮要亮红点(与送达故障红点分开元素);
    按钮文案不该带多余的省略号(检查更新… 之类)。"""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    dot = (WEB / "js" / "ui" / "updatedot.js").read_text(encoding="utf-8")
    main_js = (WEB / "js" / "main.js").read_text(encoding="utf-8")
    assert 'id="update-dot"' in html and 'id="h-update-dot"' in html, \
        "设置齿轮缺更新红点元素(工作台 #btn-settings / 首页 #h-settings)"
    assert 'listen("update-status"' in dot and '"available"' in dot and '"ready"' in dot, \
        "updatedot 没监听 update-status 或没处理 available/ready 状态"
    assert "initUpdateDot()" in main_js, "main.js 没初始化更新红点监听"
    assert "markUpdateSeen()" in main_js and "pendingUpdate()" in main_js, \
        "齿轮点击没把更新红点记为已读/没按待更新落到运行状态页"
    assert 'openSettings("status")' in main_js, "有更新时点齿轮应直接进「运行状态」的更新卡片"
    zh = (WEB / "js" / "locales" / "zh-CN.js").read_text(encoding="utf-8")
    assert '"nav.backToWorkspace": "返回对话"' in zh and '"nav.workspace": "对话"' in zh, "返回键与入口应统一叫「对话」"
    for key, val in (("settings.local.checkUpdate", "检查更新"),
                     ("settings.changeBackend", "更换后端地址"),
                     ("settings.conn.manage", "连接与安全设置"),
                     ("settings.pet.aiBtn", "让 AI 帮我捏一只")):
        assert f'"{key}": "{val}…"' not in zh, f"按钮文案 {key} 不该带省略号"
        assert f'"{key}": "{val}"' in zh, f"缺少 {key} 的按钮文案"
