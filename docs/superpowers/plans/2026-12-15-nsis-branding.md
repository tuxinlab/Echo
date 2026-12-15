# NSIS 安装器品牌化 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 Windows 安装包 `Echo_x.y.z_x64-setup.exe` 的安装器图标、卸载器图标、向导页头图、欢迎页竖幅全部换成 Echo 品牌素材。

**Architecture:** 新增 `tools/make_nsis_images.py` 生成两张 NSIS 硬性尺寸的 24 位 BMP（复用 `tools/make_pwa_icons.py` 的泡泡记号与玄米令牌，单一真值源），再在 `tauri.conf.json` 的 `bundle.windows.nsis` 补 4 个既有字段（字段存在性已对照本地 `@tauri-apps/cli` 的 `config.schema.json` 确认）。pytest 契约测试锁住「素材格式/配色」与「配置指向的文件真实存在」两件事。

**Tech Stack:** Pillow（已在 dev 依赖组 `pillow>=12.3`，CI 可用）、Tauri v2 NSIS bundler、pytest、ruff。

**Spec:** `docs/superpowers/specs/2026-12-15-nsis-branding-design.md`

## Global Constraints

- BMP 尺寸是 NSIS 硬性要求：`installer-header.bmp` **150×57**、`installer-sidebar.bmp` **164×314**；位深必须 **24 位**（Pillow `RGB` 模式存 BMP 即 24 位，`RGBA` 会变 32 位、NSIS 不吃）。
- 配色只能取 `web/style.css` 深色令牌 `--bg`(#141413=RGB(20,20,19)) 与 `--accent`(#efebe3=RGB(239,235,227))；记号几何只能从 `tools/make_pwa_icons.py` 导入（`BUBBLES`/`STROKE`/`SS`/`draw_mark`），不得另抄一份。
- `tauri.conf.json` 只新增且仅新增 4 个键：`installerIcon`、`uninstallerIcon`、`headerImage`、`sidebarImage`；路径相对 `desktop/src-tauri/`（与既有 `icon` 字段同规）。
- 不做代码签名（spec 非目标）；不碰 Rust 壳、web 运行时、Python 后端；不重建 sidecar（`desktop/src-tauri/binaries/echo-backend-x86_64-pc-windows-msvc.exe` 已存在，实包验证直接复用）。
- 提交信息：conventional commits 前缀 + `(desktop)` scope + 中文描述并引用 `T65`；末尾加 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。
- 每步完成即验证：ruff 零告警、pytest 全绿（提交前 `uv run pytest -q` 与 `uv run ruff check src tests main.py scripts tools`）。
- 开工前先 `git status --short`：必须干净。若有并行会话的未提交改动，暂停并告知用户，不得覆盖对方文件。**并行会话已于计划定稿后把版本升到 1.2.1（`tauri.conf.json` version=1.2.1）**：产物文件名按实际版本，不要按旧版本号断言。
- 会话内临时文件（PNG 预览等）放仓库内 `.tmp-nsis/`，用完删除，不入库。

---

### Task 1: 生成脚本 + 品牌 BMP 素材 + 格式/配色契约测试

**Files:**
- Create: `tests/test_nsis_assets.py`
- Create: `tools/make_nsis_images.py`
- Generate: `desktop/src-tauri/icons/installer-header.bmp`（二进制，入库）
- Generate: `desktop/src-tauri/icons/installer-sidebar.bmp`（二进制，入库）

**Interfaces:**
- Consumes: `tools/make_pwa_icons.py` 的 `BUBBLES`、`STROKE`、`BG`、`ACCENT`、`SS`、`draw_mark(d, size, center)`（签名：Pillow `ImageDraw.ImageDraw`、24 格视图框缩放后的边长 `float`、记号中心 `tuple[float, float]`）。
- Produces: 两个 BMP 文件，路径固定为 `desktop/src-tauri/icons/installer-header.bmp` 与 `desktop/src-tauri/icons/installer-sidebar.bmp`；`tests/test_nsis_assets.py` 中的常量 `NSIS_BITMAPS = {"installer-header.bmp": (150, 57), "installer-sidebar.bmp": (164, 314)}` 供 Task 2 的配置契约测试复用。

- [ ] **Step 1: 写失败的契约测试**

新建 `tests/test_nsis_assets.py`：

```python
"""NSIS 安装器视觉素材契约(T65): setup.exe 的安装/卸载图标与向导页头图必须是 Echo 品牌.

背景(2026-12): 资源管理器里 setup.exe 显示 NSIS 默认图标 —— 主程序 Echo.exe 的
icon.ico 早就是品牌记号, 但 tauri.conf.json 的 nsis 段没配 installerIcon, 安装器
落到 NSIS 自带图标。BMP 由 tools/make_nsis_images.py 生成; 改了玄米令牌没重跑
脚本时, 配色断言会在这里变红。
"""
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
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `uv run pytest tests/test_nsis_assets.py -q`
Expected: 2 failed，断言信息为 `installer-header.bmp 不存在`（文件尚未生成）。

- [ ] **Step 3: 写生成脚本**

新建 `tools/make_nsis_images.py`：

```python
"""生成 NSIS 安装器的品牌图(T65): 向导页头图 / 欢迎页竖幅, 记号与 PWA 图标同一只.

uv run python tools/make_nsis_images.py
→ desktop/src-tauri/icons/installer-header.bmp  (150x57, 24 位 BMP)
→ desktop/src-tauri/icons/installer-sidebar.bmp (164x314, 24 位 BMP)

尺寸是 NSIS 的硬性要求(见 @tauri-apps/cli 的 config.schema.json, 写错构建期才炸);
记号几何与玄米配色直接从 tools/make_pwa_icons.py 导入, 不另抄一份 —— 改了令牌
记得重跑, tests/test_nsis_assets.py 会红。
"""
from pathlib import Path

from PIL import Image, ImageDraw

from make_pwa_icons import BG, SS, draw_mark

OUT = Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "icons"

HEADER_SIZE = (150, 57)     # NSIS 向导内页头图
SIDEBAR_SIZE = (164, 314)   # NSIS 欢迎页/完成页左侧竖幅


def draw_header() -> Image.Image:
    """横幅: 记号靠左、垂直居中, 右侧留呼吸空间(记号内容约占包围盒 65%)."""
    w, h = HEADER_SIZE
    big = Image.new("RGB", (w * SS, h * SS), BG)
    box = h * 1.08 * SS                  # 内容高 ≈ 0.65×box ≈ 0.7×57px
    draw_mark(ImageDraw.Draw(big), box, (8 * SS + box / 2, h * SS / 2))
    return big.resize(HEADER_SIZE, Image.LANCZOS)


def draw_sidebar() -> Image.Image:
    """竖幅: 记号水平居中、垂直居中偏上(下方留给文字区)."""
    w, h = SIDEBAR_SIZE
    big = Image.new("RGB", (w * SS, h * SS), BG)
    box = w * 0.9 * SS                   # 内容宽 ≈ 0.65×0.9×164 ≈ 96px
    draw_mark(ImageDraw.Draw(big), box, (w * SS / 2, h * SS * 0.42))
    return big.resize(SIDEBAR_SIZE, Image.LANCZOS)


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
```

- [ ] **Step 4: 运行脚本生成素材**

Run: `uv run python tools/make_nsis_images.py`
Expected: 两行输出 `installer-header.bmp: 150x57 24-bit BMP` 与 `installer-sidebar.bmp: 164x314 24-bit BMP`；脚本内自检通过（无 AssertionError）。

- [ ] **Step 5: 运行测试，确认通过**

Run: `uv run pytest tests/test_nsis_assets.py -q`
Expected: **2 passed**。

- [ ] **Step 6: 目检预览（转 PNG 查看）**

Run:

```bash
mkdir -p .tmp-nsis && uv run python -c "
from PIL import Image
for n in ('installer-header', 'installer-sidebar'):
    im = Image.open(f'desktop/src-tauri/icons/{n}.bmp').convert('RGB')
    im.resize((im.width * 3, im.height * 3), Image.NEAREST).save(f'.tmp-nsis/{n}.png')
"
```

用 Read 工具查看 `.tmp-nsis/installer-header.png` 与 `.tmp-nsis/installer-sidebar.png`：应为黑底 #141413 上米色泡泡记号，横幅记号靠左、竖幅居中偏上，无被截断的圆。

- [ ] **Step 7: ruff 与提交**

Run: `uv run ruff check src tests main.py scripts tools`
Expected: `All checks passed!`（若报 I001 导入排序，运行 `uv run ruff check --fix tools/make_nsis_images.py` 后复跑）。

```bash
git add tests/test_nsis_assets.py tools/make_nsis_images.py desktop/src-tauri/icons/installer-header.bmp desktop/src-tauri/icons/installer-sidebar.bmp
git commit -m "feat(desktop): T65 NSIS 安装器品牌图 — 头图/竖幅 BMP 生成脚本与契约测试

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: tauri.conf.json 接线 + 配置契约测试

**Files:**
- Modify: `tests/test_nsis_assets.py`（追加配置契约测试）
- Modify: `desktop/src-tauri/tauri.conf.json`（`bundle.windows.nsis` 补 4 个键）

**Interfaces:**
- Consumes: Task 1 生成的 `desktop/src-tauri/icons/installer-header.bmp`、`desktop/src-tauri/icons/installer-sidebar.bmp` 与既有 `desktop/src-tauri/icons/icon.ico`。
- Produces: `tauri.conf.json` 中 `bundle.windows.nsis.installerIcon = "icons/icon.ico"`、`uninstallerIcon = "icons/icon.ico"`、`headerImage = "icons/installer-header.bmp"`、`sidebarImage = "icons/installer-sidebar.bmp"`（路径相对 `desktop/src-tauri/`），Task 3 的实包构建依赖这 4 个键生效。

- [ ] **Step 1: 追加失败的配置契约测试**

在 `tests/test_nsis_assets.py` 顶部 import 区加入 `import json`（放在 `import re` 之前，保持字母序），并在文件末尾追加：

```python
def test_tauri_nsis_branding_is_wired():
    """配置没接线 = setup.exe 退回默认图标; 路径写错 = 构建期才炸. 两边都锁住."""
    cfg = json.loads((ROOT / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    nsis = cfg["bundle"]["windows"]["nsis"]
    base = ROOT / "desktop" / "src-tauri"
    for key in ("installerIcon", "uninstallerIcon", "headerImage", "sidebarImage"):
        assert key in nsis, f"bundle.windows.nsis 缺 {key}: 安装包会退回默认外观"
        assert (base / nsis[key]).exists(), f"{key} 指向的文件不存在: {nsis[key]}"
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `uv run pytest tests/test_nsis_assets.py -q`
Expected: 1 failed（`bundle.windows.nsis 缺 installerIcon`）+ 2 passed。

- [ ] **Step 3: 改配置**

把 `desktop/src-tauri/tauri.conf.json` 的 `bundle.windows.nsis` 段从：

```json
      "nsis": {
        "languages": ["SimpChinese"],
        "displayLanguageSelector": false
      }
```

改为：

```json
      "nsis": {
        "languages": ["SimpChinese"],
        "displayLanguageSelector": false,
        "installerIcon": "icons/icon.ico",
        "uninstallerIcon": "icons/icon.ico",
        "headerImage": "icons/installer-header.bmp",
        "sidebarImage": "icons/installer-sidebar.bmp"
      }
```

- [ ] **Step 4: 验证 JSON 合法且测试通过**

Run: `node -e "JSON.parse(require('fs').readFileSync('desktop/src-tauri/tauri.conf.json','utf8')); console.log('json ok')"`
Expected: `json ok`。

Run: `uv run pytest tests/test_nsis_assets.py -q`
Expected: **3 passed**。

- [ ] **Step 5: 提交**

```bash
git add desktop/src-tauri/tauri.conf.json tests/test_nsis_assets.py
git commit -m "feat(desktop): T65 setup.exe 安装/卸载图标与向导页头图接入 NSIS 配置

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: 实包验证 + TASKS.md 任务卡补记

**Files:**
- Modify: `TASKS.md`（在 `## V0.6 碎片投递` 章节标题前追加 T65 卡）

**Interfaces:**
- Consumes: Task 1/2 的全部产物；`desktop/src-tauri/binaries/echo-backend-x86_64-pc-windows-msvc.exe`（已存在，构建 sidecar 无需重跑）。
- Produces: 本地 NSIS 安装包 `desktop/src-tauri/target/release/bundle/nsis/*-setup.exe`（当前版本 1.2.1；构建产物，不入库）与验证凭证（图标 PNG、生成 nsi 中的素材引用行、pytest/ruff 结果），写进 T65 卡的验收段。

- [ ] **Step 1: 本地出包**

Run: `cd desktop && npm run build`
Expected: 构建成功，输出中可见 `Finished 1 NSIS installer` 或等价提示，产物为 `desktop/src-tauri/target/release/bundle/nsis/Echo_<版本>_x64-setup.exe`（当前版本 1.2.1，文件名以实际为准）。若首次运行需下载 NSIS 工具链属正常，等它完成即可。

- [ ] **Step 2: 提取 setup.exe 图标目检**

Run（Git Bash，经 powershell.exe 调用；单引号防 bash 展开 `$`）：

```bash
powershell -NoProfile -Command 'Add-Type -AssemblyName System.Drawing; $setup = Get-ChildItem "desktop/src-tauri/target/release/bundle/nsis/*-setup.exe" | Select-Object -First 1; Write-Output "目标: $($setup.Name)"; $ico = [System.Drawing.Icon]::ExtractAssociatedIcon($setup.FullName); $out = [System.IO.Path]::Combine($env:TEMP, "echo-setup-icon.png"); $ico.ToBitmap().Save($out); Write-Output "已保存: $out"'
```

用 Read 工具查看 `%TEMP%\echo-setup-icon.png`：应为黑底米色泡泡记号（与 `web/assets/icon-512.png` 同款），**不再是** NSIS 默认的绿色/白色小图标。若 `ExtractAssociatedIcon` 返回空（罕见），改从 `desktop/src-tauri/icons/icon.ico` 与生成 nsi 的 `MUI_ICON` 行交叉确认，并在 T65 卡「未做」注明图标提取手段受限。

- [ ] **Step 3: 确认生成的 NSIS 脚本真实引用了素材**

Run: `grep -rn "installer-header.bmp\|installer-sidebar.bmp\|MUI_ICON\|MUI_HEADERIMAGE" desktop/src-tauri/target/release/bundle/ --include=*.nsi`
Expected: 命中行包含 `!define MUI_ICON` 指向 `icon.ico`，以及 `MUI_HEADERIMAGE_BITMAP`/`MUI_WELCOMEFINISHPAGE_BITMAP` 指向两张 BMP 的绝对路径（具体宏名以 tauri-bundler 生成脚本为准，命中关键字即可）。

- [ ] **Step 4: 全量测试与 lint**

Run: `uv run pytest -q`
Expected: 全绿（当前基线 510 个 + 本次 3 个 = 513 左右；以实际输出为准）。

Run: `uv run ruff check src tests main.py scripts tools`
Expected: `All checks passed!`。

- [ ] **Step 4.5: 向导界面目检（用户手测项，代理不代替）**

向用户说明：双击 `desktop/src-tauri/target/release/bundle/nsis/` 下本次新出的 `*-setup.exe`，走一遍向导，确认①欢迎页左侧竖幅、②内页顶部横幅都是品牌图。**代理不自动安装**（会在用户机落 Program Files、且本机已装旧版本，避免擅自改动用户环境）。若用户选择跳过手测，在 T65 卡「未做」如实记一条。

- [ ] **Step 5: 清理临时文件**

Run: `rm -rf .tmp-nsis`
确认 `git status --short` 中无 `.tmp-nsis` 残留。

- [ ] **Step 6: TASKS.md 追加 T65 卡并提交**

在 `TASKS.md` 的 `## V0.6 碎片投递（"截图丢给它，别再忘了"）` 标题行**之前**插入（把验收证据替换为 Step 1–4 的实际输出，数字按实际结果填写）：

```markdown
- [x] **T65 Windows 安装包品牌化：setup.exe 图标 + NSIS 向导页头图** ✅2026-12
  起因(用户反馈)：资源管理器里 `Echo_1.2.0_x64-setup.exe` 显示 NSIS 默认图标——主程序 Echo.exe 早就是品牌记号(icon.ico)，但 `bundle.windows.nsis` 只配了语言，`installerIcon` 缺省落到 NSIS 自带图标。同截图的「Windows 已保护你的电脑」弹窗为未签名安装包的 SmartScreen 提示，根治需购买代码签名证书(个人身份走 Azure Trusted Signing 不支持中国区；候选 Certum 开源 OV 约 €49/年)，另行立项，本次未做。
  落地：`tools/make_nsis_images.py` 复用 `tools/make_pwa_icons.py` 的泡泡记号与玄米令牌（单一真值源），生成 NSIS 硬性尺寸的 24 位 BMP——`installer-header.bmp`(150×57) / `installer-sidebar.bmp`(164×314)；`tauri.conf.json` 的 `bundle.windows.nsis` 补 `installerIcon`/`uninstallerIcon`(icon.ico) 与 `headerImage`/`sidebarImage`；`tests/test_nsis_assets.py` 契约锁住格式(RGB 24 位)/尺寸/令牌配色与「配置指向的文件真实存在」。
  验收：✅ 实包凭证(把 Step 1–4 的真实输出摘录在此, 不改写)：`uv run pytest -q` 的全量结果行；`uv run ruff check src tests main.py scripts tools` 的 `All checks passed!`；`npm run build` 的产物路径 `…/bundle/nsis/Echo_<版本>_x64-setup.exe`；`ExtractAssociatedIcon` 提取 PNG 的目检结论(黑底米色泡泡记号 / 非默认图标)；生成 nsi 中 `MUI_ICON` 与 `MUI_HEADERIMAGE_BITMAP` 的原始命中行。
  未做(如实)：**代码签名**未做(SmartScreen 弹窗仍在，证书方案见起因)；卸载器图标只经配置与 schema 确认，未从安装后的卸载器 exe 提取目检；向导界面目检为用户手测项(代理不代为安装，用户实测结果如实记于此)；下次 `v*` tag 出 CI 包时自动生效。
```

```bash
git add TASKS.md
git commit -m "docs(tasks): T65 卡补记 — NSIS 安装包品牌化与实包验证

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

- [ ] **Step 7: 收尾核对**

Run: `git status --short && git log --oneline -3`
Expected: 工作区干净；最近 3 条为 T65 的 feat/feat/docs 提交。向用户汇报：安装包已品牌化、SmartScreen 的签名方案与费用（€49/年 Certum）留待决定。
