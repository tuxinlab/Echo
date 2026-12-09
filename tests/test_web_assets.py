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
    # (HIT_ZONES 数组保留 —— 右键菜单弹出定位仍按它钳位置)
    assert "setupTodoCardHover" not in js, "旧 document mousemove 悬停检测(setupTodoCardHover)应整体删除"
    assert 'document.addEventListener("mousemove"' not in js, \
        "待办卡不许再靠 document mousemove 扫矩形显形 —— 触发源应与 #pet-ops 一致"
    assert "HIT_ZONES" in js, "HIT_ZONES 数组仍被右键菜单定位使用, 不能随旧悬停检测一起删掉"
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
        "sessions", "tasks", "events", "memories", "reminders"}, "对账范围变了: 五类数据视图都要覆盖"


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


def test_mcp_switch_is_in_status_settings_and_saves_through_putconfig():
    """MCP 出口的开关要能在设置页里改(T55)。

    以前只有 config.yaml 一条路: 路由在启动时按配置决定挂不挂, 所以没进页面可编辑白名单
    (T31 的当时取舍), 用户以为"这个功能没做完"。现在 handler 运行时读配置, 开关放进
    「运行状态」页, 即点即存。"""
    js = (WEB / "js" / "ui" / "settings.js").read_text(encoding="utf-8")
    status = js.split("const statusSection")[1].split("const uiSection")[0]
    assert 'id="cfg-mcp-enabled"' in status, "运行状态页缺 MCP 开关"
    assert "needsCfg: true" in status, \
        "运行状态页必须先取 /api/config(needsCfg): PUT 要带磁盘版本, 漏了就是 409"
    assert re.search(r"putConfig\(\{\s*mcp:\s*\{\s*enabled:\s*on\s*\}\s*\}\)", status), \
        "MCP 开关必须走 putConfig 保存(统一带磁盘版本)"
    # 旧后端不认识 mcp 分区会静默忽略并回 200(T52 教训里的「假成功」): 必须认回执里的实际值
    assert "r.config?.mcp?.enabled !== on" in status, \
        "开关只看 HTTP 200 就当存上了: 旧后端会静默忽略 mcp 分区, 用户看到已开其实没开"
    # 开关用到的文案两种语言都要有: 缺 key 会把 "settings.mcp.xxx" 原样印在页面上
    zh = (WEB / "js" / "locales" / "zh-CN.js").read_text(encoding="utf-8")
    en = (WEB / "js" / "locales" / "en-US.js").read_text(encoding="utf-8")
    used = set(re.findall(r't\("(settings\.mcp\.[\w.]+)"', status))
    assert used, "运行状态页没有用到 settings.mcp.* 文案 —— 这条测试的前提变了"
    missing = sorted(k for k in used if f'"{k}"' not in zh or f'"{k}"' not in en)
    assert not missing, f"语言表缺 key: {missing}"
