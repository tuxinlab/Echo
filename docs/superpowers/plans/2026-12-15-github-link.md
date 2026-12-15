# GitHub 仓库跳转入口 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 Echo 界面加两处指向 `https://github.com/tuxinlab/Echo` 的入口：首页顶栏右侧 GitHub 图标链接 + 设置「运行状态」页数据卡文字链接（浏览器与桌面版共用 `web/` 前端，两端自动生效）。

**Architecture:** 纯 web 前端改动（零构建 ESM，ADR-007）：复用既有 `.icon-btn` / `.mp-link` 样式、内联 `<symbol>` 图标表、`data-i18n-title`/`data-i18n-aria` 文案机制、以及既有外链转发（浏览器 `target="_blank"` 新标签页；桌面壳 `initTauriOpeners` 转发 `plugin:opener|open_url`）。`tests/test_web_assets.py` 加两条契约测试锁住入口。

**Tech Stack:** 原生 HTML/CSS/ES Modules、pytest 契约测试、无头 Chrome 真机探针（chrome-devtools MCP）。

**Spec:** `docs/superpowers/specs/2026-12-15-github-link-design.md`

## Global Constraints

- 仓库地址常量：`https://github.com/tuxinlab/Echo`（两处入口必须完全一致）。
- 所有新增 `<a>` 必须带 `target="_blank" rel="noopener noreferrer"`（与既有 autolink / `.mp-link` 安全语义一致）。
- 图标：`web/index.html` 内联 `<symbol>` 表新增 `#i-github`（单行、`viewBox="0 0 24 24"`、闭合；Feather MIT 的 github path，stroke 风与现有图标表一致）。
- i18n：新 key 必须**同时**加进 `web/js/locales/zh-CN.js` 与 `web/js/locales/en-US.js`（`test_key_sets_are_equal` 锁 key 集合相等）；`settings.js` 代码里的界面文案一律走 `t()`（`test_settings_strings_are_all_localized` 锁）。
- HTML 禁止内联 `<script>`；`data-i18n`（裸属性）只能挂纯文本节点——本功能只用 `data-i18n-title` / `data-i18n-aria`。
- **只允许碰**：`web/index.html`、`web/js/ui/settings.js`、`web/js/locales/zh-CN.js`、`web/js/locales/en-US.js`、`web/style.css`（仅当 Task 3 实测窄屏溢出时才改）、`tests/test_web_assets.py`、`TASKS.md`（Task 3）。**不碰 `desktop/src-tauri/`**——并行会话有未提交的 Rust 改动（`Cargo.toml`、`src/lib.rs`、`src/tray.rs`、`src/updater.rs`），提交时只 `git add` 上面列出的精确路径。
- 开工前先 `git status --short`：只应看到并行会话那 4 个 Rust 文件为 `M`，不得暂存/提交/还原它们。
- 提交信息：conventional commits 前缀 + `(web)` scope + 中文描述 + `T66`；末尾加 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。
- 验证命令：`uv run pytest tests/test_web_assets.py tests/test_i18n.py -q`（相关面）、`uv run pytest -q`（全量，Task 3 提交前）、`uv run ruff check src tests main.py scripts tools`（零告警）。
- 临时探针文件放仓库内 `.tmp-probe/`，用完删除，不入库。

---

### Task 1: 首页顶栏 GitHub 图标入口（图标符号 + 链接 + 文案 + 契约测试）

**Files:**
- Modify: `web/index.html`（图标表 i-gear 之后加 `#i-github`；`.home-top-right` 内、`<time id="h-date">` 与 `#h-work` 按钮之间加链接）
- Modify: `web/js/locales/zh-CN.js`、`web/js/locales/en-US.js`（加 `nav.github`）
- Test: `tests/test_web_assets.py`（文件末尾追加测试）

**Interfaces:**
- Consumes: 既有 `.icon-btn`（32×32 图标按钮，`web/style.css`）、`.home-top-right` flex 布局（`gap: 8px`）、`data-i18n-title`/`data-i18n-aria` 处理（`web/js/i18n.js` 第 74/76 行）、`test_icon_symbols_are_well_formed_and_unique` 契约。
- Produces: `web/index.html` 中 `<a class="icon-btn" id="h-github" ...>`；图标符号 `#i-github`；语言键 `nav.github`（zh「GitHub 仓库」/ en "GitHub repository"）。

- [ ] **Step 1: 追加失败的契约测试**

在 `tests/test_web_assets.py` 文件末尾追加：

```python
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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_web_assets.py::test_home_topbar_has_github_link -q`
Expected: 1 failed，断言信息 `index.html 缺少 #i-github 图标符号`。

- [ ] **Step 3: 加图标符号 `#i-github`**

在 `web/index.html` 的 `<symbol id="i-gear" ...>...</symbol>` 那一行之后插入（保持单行闭合，与现有表同格式；path 来自 Feather MIT `github.svg`）：

```html
<symbol id="i-github" viewBox="0 0 24 24"><path d="M9 19c-5 1.5-5-2.5-7-3m14 6v-3.87a3.37 3.37 0 0 0-.94-2.61c3.14-.35 6.44-1.54 6.44-7A5.44 5.44 0 0 0 20 4.77 5.07 5.07 0 0 0 19.91 1S18.73.65 16 2.48a13.38 13.38 0 0 0-7 0C6.27.65 5.09 1 5.09 1A5.07 5.07 0 0 0 5 4.77a5.44 5.44 0 0 0-1.5 3.78c0 5.42 3.3 6.61 6.44 7A3.37 3.37 0 0 0 9 18.13V22"/></symbol>
```

- [ ] **Step 4: 加首页顶栏链接**

把 `web/index.html` 中这段：

```html
    <div class="home-top-right">
      <time id="h-date" class="clock mono" hidden></time>
      <button id="h-work" class="btn ghost small"><svg class="ic sm"><use href="#i-chat"/></svg><span data-i18n="nav.workspace">工作台</span></button>
    </div>
```

改为：

```html
    <div class="home-top-right">
      <time id="h-date" class="clock mono" hidden></time>
      <a class="icon-btn" id="h-github" href="https://github.com/tuxinlab/Echo" target="_blank" rel="noopener noreferrer" title="GitHub 仓库" data-i18n-title="nav.github" aria-label="GitHub 仓库" data-i18n-aria="nav.github"><svg class="ic"><use href="#i-github"/></svg></a>
      <button id="h-work" class="btn ghost small"><svg class="ic sm"><use href="#i-chat"/></svg><span data-i18n="nav.workspace">工作台</span></button>
    </div>
```

- [ ] **Step 5: 两份语言表加 `nav.github`**

`web/js/locales/zh-CN.js` 中 `"nav.openSettings": "打开设置",` 行之后插入：

```js
  "nav.github": "GitHub 仓库",
```

`web/js/locales/en-US.js` 中 `"nav.openSettings": "Open settings",` 行之后插入：

```js
  "nav.github": "GitHub repository",
```

- [ ] **Step 6: 运行相关测试确认通过**

Run: `uv run pytest tests/test_web_assets.py::test_home_topbar_has_github_link tests/test_web_assets.py::test_icon_symbols_are_well_formed_and_unique tests/test_i18n.py -q`
Expected: 全 passed（含 key 集合相等与图标表完整性）。

- [ ] **Step 7: ruff 与提交**

Run: `uv run ruff check src tests main.py scripts tools`
Expected: `All checks passed!`（若 `tests/test_web_assets.py` 报行号无关问题按提示修）

```bash
git add web/index.html web/js/locales/zh-CN.js web/js/locales/en-US.js tests/test_web_assets.py
git commit -m "feat(web): T66 首页顶栏 GitHub 仓库入口(图标+新窗口链接+i18n)

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: 设置「运行状态」页数据卡 GitHub 文字链接（+ 文案 + 契约测试）

**Files:**
- Modify: `web/js/ui/settings.js`（`statusSection` 的「数据」卡，版本行与鉴权行之间插入仓库行）
- Modify: `web/js/locales/zh-CN.js`、`web/js/locales/en-US.js`（加 `settings.about.github`）
- Test: `tests/test_web_assets.py`（文件末尾追加测试）

**Interfaces:**
- Consumes: 既有 `.kv` 键值行与 `.mp-link` 文字链接样式；`_between(src, start, end)` 与 `_SETTINGS` 辅助（`tests/test_web_assets.py` 内已有）；`t()` i18n。
- Produces: `statusSection` 内的 `<a class="mp-link" ...>github.com/tuxinlab/Echo ↗</a>` 行；语言键 `settings.about.github`（zh「项目主页」/ en "Project home"）。

- [ ] **Step 1: 追加失败的契约测试**

在 `tests/test_web_assets.py` 文件末尾（`test_home_topbar_has_github_link` 之后）追加：

```python
def test_status_page_has_github_link():
    """T66: 设置 → 关于 → 运行状态的数据卡里有仓库文字链接, 新窗口 + noopener + i18n 标签."""
    js = _SETTINGS.read_text(encoding="utf-8")
    status = _between(js, "const statusSection", "const uiSection")
    assert "https://github.com/tuxinlab/Echo" in status, "运行状态页缺少 GitHub 仓库链接"
    assert 'target="_blank"' in status and 'noopener' in status, "仓库链接要新窗口 + noopener"
    assert 't("settings.about.github")' in status, "仓库行标签没走 i18n(settings.about.github)"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_web_assets.py::test_status_page_has_github_link -q`
Expected: 1 failed，断言信息 `运行状态页缺少 GitHub 仓库链接`。

- [ ] **Step 3: 改 settings.js 数据卡**

把 `web/js/ui/settings.js` 中这段：

```js
        <div class="kv"><b>${t("settings.version")}</b><span class="small">v${esc(s.version || "?")}${
          inTauri() ? ` <button id="btn-status-check-update" class="btn ghost tiny" style="margin-left:8px">${t("settings.local.checkUpdate")}</button>` : ""}</span></div>
        <div class="kv"><b>${t("settings.auth")}</b><span class="small">${s.auth_required ? t("settings.authBearer") : t("settings.authOff")}</span></div>
```

改为（在版本行与鉴权行之间插入仓库行）：

```js
        <div class="kv"><b>${t("settings.version")}</b><span class="small">v${esc(s.version || "?")}${
          inTauri() ? ` <button id="btn-status-check-update" class="btn ghost tiny" style="margin-left:8px">${t("settings.local.checkUpdate")}</button>` : ""}</span></div>
        <div class="kv"><b>${t("settings.about.github")}</b><span><a class="mp-link" href="https://github.com/tuxinlab/Echo" target="_blank" rel="noopener noreferrer">github.com/tuxinlab/Echo ↗</a></span></div>
        <div class="kv"><b>${t("settings.auth")}</b><span class="small">${s.auth_required ? t("settings.authBearer") : t("settings.authOff")}</span></div>
```

- [ ] **Step 4: 两份语言表加 `settings.about.github`**

`web/js/locales/zh-CN.js` 中 `"settings.status.desc": "Echo 现在的状态与用量; 数据都在你自己的后端。",` 行之后插入：

```js
  "settings.about.github": "项目主页",
```

`web/js/locales/en-US.js` 中 `"settings.status.desc": "Echo's current state and usage; all data lives in your own backend.",` 行之后插入：

```js
  "settings.about.github": "Project home",
```

- [ ] **Step 5: 运行相关测试确认通过**

Run: `uv run pytest tests/test_web_assets.py tests/test_i18n.py -q`
Expected: 全 passed（含 `test_all_client_js_parses` 对 settings.js 的语法检查、`test_settings_strings_are_all_localized` 的 key 存在性、T65 的 NSIS 契约）。

- [ ] **Step 6: ruff 与提交**

Run: `uv run ruff check src tests main.py scripts tools`
Expected: `All checks passed!`

```bash
git add web/js/ui/settings.js web/js/locales/zh-CN.js web/js/locales/en-US.js tests/test_web_assets.py
git commit -m "feat(web): T66 运行状态页 GitHub 仓库链接(数据卡·i18n·noopener)

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: 真机验证（含 390px 窄屏）+ 按需 CSS 兜底 + TASKS.md 补卡

**Files:**
- Modify（仅当 390px 实测溢出）：`web/style.css`
- Modify: `TASKS.md`（T65 卡之后、`## V0.6 碎片投递` 标题行之前插入 T66 卡）

**Interfaces:**
- Consumes: Task 1/2 的页面改动；项目 e2e 隔离实例模板（`tools/e2e_models.mjs` 第 63–98 行：临时 `config.yaml` + 临时 `storage.data_dir` + 独立端口）；chrome-devtools MCP 工具（`navigate_page` / `evaluate_script` / `resize_page` / `take_screenshot` / `close_page`）。
- Produces: 真机验证凭证（桌面 + 390px 两档、首页 + 设置页两处链接的实测结果、截图目检结论），写入 T66 卡验收段；如实测溢出则 `web/style.css` 补 `#h-github` 窄屏隐藏规则。

- [ ] **Step 1: 起隔离 Echo 实例（不碰真实配置/data）**

Run（仓库根，Git Bash）：

```bash
mkdir -p .tmp-probe/data && cat > .tmp-probe/config.yaml <<EOF
llm:
  base_url: https://open.bigmodel.cn/api/paas/v4
  api_key: probe-key
  model: glm-5.3-flash
  thinking: low
storage:
  data_dir: $(pwd -W)/.tmp-probe/data
triggers: []
EOF
cat .tmp-probe/config.yaml
```

再用 Bash 工具 `run_in_background` 启动：

```bash
uv run python main.py --config .tmp-probe/config.yaml --port 8393
```

等到就绪：

```bash
for i in $(seq 1 40); do code=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8393/ || true); [ "$code" = "200" ] && echo ready && break; sleep 1; done
```

Expected: 打印 `ready`。

- [ ] **Step 2: 首页顶栏实测（chrome-devtools MCP）**

用 ToolSearch 加载 `mcp__chrome-devtools__navigate_page`、`evaluate_script`、`resize_page`、`take_screenshot`、`close_page`，然后导航到 `http://127.0.0.1:8393/`，等待首页渲染（等 `#h-github` 出现），执行：

```js
(() => {
  const a = document.querySelector('#h-github');
  const top = document.querySelector('.home-top');
  return {
    exists: !!a, href: a?.href, target: a?.target, rel: a?.rel,
    title: a?.title, aria: a?.getAttribute('aria-label'),
    use: a?.querySelector('use')?.getAttribute('href'),
    overflow: top ? top.scrollWidth - top.clientWidth : null,
    iw: innerWidth,
  };
})()
```

Expected（桌面宽度）：`exists: true`、`href: "https://github.com/tuxinlab/Echo/"`、`target: "_blank"`、`rel` 含 `noopener noreferrer`、`use: "#i-github"`、`overflow <= 0`。截一张首页图目检图标（黑米配色 stroke 图标，与「工作台」按钮同排、不挤压日期）。

- [ ] **Step 3: 390px 窄屏实测与按需兜底**

`resize_page` 到 390×844，重跑 Step 2 的 evaluate，并补测图标是否在视口内：

```js
(() => {
  const a = document.querySelector('#h-github');
  const r = a?.getBoundingClientRect();
  const top = document.querySelector('.home-top');
  return {
    visible: !!a && r.width > 0 && r.height > 0,
    right: r ? Math.round(r.right) : null,
    vw: innerWidth,
    overflow: top ? top.scrollWidth - top.clientWidth : null,
  };
})()
```

- **若 `overflow > 0` 或 `right > vw`（溢出/被挤出视口）**：在 `web/style.css` 末尾追加（若已有同断点块也可并入，但独立追加最不易碰错）：

```css
@media (max-width: 560px) { #h-github { display: none; } }
```

然后 `resize_page` 390 复测：`visible: false`、`overflow <= 0`；再 `resize_page` 768 复查 `visible: true`（平板宽度仍保留入口）。改完 CSS 后跑 `uv run pytest tests/test_web_assets.py -q` 确认契约未受影响。
- **若不溢出**：不改 CSS，在 T66 卡如实记「390px 无溢出，无需媒体查询兜底」。

- [ ] **Step 4: 设置运行状态页实测**

用 evaluate_script 切到设置并打开「运行状态」分类（复用 e2e 的处理：窄屏走底部栏）：

```js
(async () => {
  const btn = innerWidth <= 960
    ? document.querySelector('#mobile-tabbar button[data-tab="settings"]')
    : document.querySelector('#btn-settings');
  btn?.click();
  await new Promise(r => setTimeout(r, 600));
  document.querySelector('#settings-cats .scat[data-cat="status"]')?.click();
  await new Promise(r => setTimeout(r, 900));
  const a = [...document.querySelectorAll('#settings-body a')]
    .find(x => x.href === 'https://github.com/tuxinlab/Echo/');
  return { exists: !!a, text: a?.textContent, target: a?.target, rel: a?.rel };
})()
```

Expected: `exists: true`、`text: "github.com/tuxinlab/Echo ↗"`、`target: "_blank"`、`rel` 含 `noopener noreferrer`。在桌面宽度（先 `resize_page` 回 1200×800 再进设置）截一张设置页图目检仓库行在「数据与后端」卡里、排版不挤。

- [ ] **Step 5: 清理探针**

- `close_page` 关掉无头页。
- 停掉自己启动的隔离实例（只停自己启动的后台任务：用 Bash 工具的后台任务停止能力，或按该进程 PID `taskkill //PID <pid> //T //F`）。
- 删除临时目录：`rm -rf .tmp-probe`，确认 `git status --short` 里没有 `.tmp-probe` 与任何意外文件（并行会话那 4 个 `M` 的 Rust 文件保持原样、不被暂存）。

- [ ] **Step 6: 全量测试与 lint**

Run: `uv run pytest -q`
Expected: 全绿（记录实际 passed 数）。

Run: `uv run ruff check src tests main.py scripts tools`
Expected: `All checks passed!`

- [ ] **Step 7: TASKS.md 追加 T66 卡并提交**

在 `TASKS.md` 中 T65 卡（`未做(如实)：**代码签名**未做…` 那段）之后、`## V0.6 碎片投递（"截图丢给它，别再忘了"）` 标题行之前插入（验收/真机段填 Step 2–5 的真实输出）：

```markdown
- [x] **T66 界面 GitHub 仓库跳转入口：首页顶栏图标 + 设置运行状态页文字链接** ✅2026-12
  起因(用户要求)：在界面加项目 GitHub 地址跳转，并评估放哪最合适；拍板两处都要（设置页 + 首页顶栏右侧），桌面版由共用前端覆盖（不加托盘项）。
  落地：`web/index.html` 符号表新增 `#i-github`(Feather MIT stroke path)，`.home-top-right` 内加 `<a class="icon-btn" id="h-github" href="https://github.com/tuxinlab/Echo" target="_blank" rel="noopener noreferrer" title/aria 走 data-i18n-title/aria="nav.github">`；`settings.js` 运行状态页「数据与后端」卡版本行与鉴权行之间加 `<a class="mp-link">github.com/tuxinlab/Echo ↗</a>`；语言表加 `nav.github`(GitHub 仓库/GitHub repository) 与 `settings.about.github`(项目主页/Project home)。外链机制零新增：浏览器新标签页，桌面壳由既有 `initTauriOpeners` 转发 `plugin:opener|open_url` 走系统浏览器。
  验收：✅ <填实际：pytest 全量与新增 2 条契约结果、ruff 结果、真机桌面/390px 实测（h-github 属性实测值、overflow 数值、设置页链接存在、截图目检）、是否加窄屏兜底>。
  未做(如实)：<如有：未加托盘菜单项(用户确认共用前端已覆盖)；桌面壳内点击转发逻辑复用既有路径未单独在壳内点测(现有 initTauriOpeners 契约不变)>。
```

```bash
git add TASKS.md
git commit -m "docs(tasks): T66 卡补记 — GitHub 仓库跳转入口与真机验证

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

- [ ] **Step 8: 收尾核对**

Run: `git status --short && git log --oneline -4`
Expected: 只剩并行会话那 4 个 Rust 文件为 `M`（本功能工作区干净）；最近提交为 T66 的 feat/feat/docs（及可能的 css 修复提交并入对应 feat 或单独 `fix(web): T66 ...`）。
