# GitHub 仓库跳转入口 —— 设计文档

日期：2026-12-15
状态：已批准（对话内确认：设置页 + 首页顶栏右侧；桌面端由共用前端覆盖，不加托盘项）

## 目标

在 Echo 界面加两处指向项目仓库 `https://github.com/tuxinlab/Echo` 的跳转入口：

1. **首页顶栏右侧**：GitHub 图标链接（日期与「工作台」按钮之间）。
2. **设置 → 关于 → 运行状态页「数据」卡**：新增一行文字链接「项目主页 → github.com/tuxinlab/Echo」。

浏览器与桌面版都生效——Tauri 壳的 `frontendDist` 指向 `web/`，两端共用同一份前端。

## 非目标

- 不加桌面托盘菜单项（用户确认：共用前端已覆盖桌面端）。
- 不改后端、不改 Rust 壳、不新增配置项（仓库地址是项目固有常量，写死即可）。
- 不做 Releases / Issues 等多链接入口（仓库主页上都有，YAGNI）。

## 现状与依据

- **外链机制现成**：web 端 `<a target="_blank">` 浏览器开新标签页；桌面壳由 [main.js:117-130](web/js/main.js#L117-L130) 的 `initTauriOpeners` 捕获 `a[target='_blank']` 并转发 `plugin:opener|open_url` 走系统默认浏览器。零新增壳代码。
- **设置页结构**：`statusSection`（id=status，group="about"，「关于」组唯一条目）的「数据」卡已有 后端/版本（桌面端带检查更新）/鉴权 三行。
- **图标表**：`web/index.html` 内联 `<symbol>` 表，Lucide stroke 风格；`test_icon_symbols_are_well_formed_and_unique` 钉死闭合/唯一/id 引用有定义。
- **i18n**：`data-i18n-title` / `data-i18n-aria` 由 [i18n.js:74-76](web/js/i18n.js#L74-L76) 处理；`tests/test_i18n.py` 钉中英 key 对等；`settings.js` 的 `t()` key 由 `test_settings_strings_are_all_localized` 校验存在。
- **样式**：`.icon-btn`（32×32，与设置齿轮同族）；`.home-top-right` flex `gap: 8px`；`.mp-link` 已是现成文字链接样式（models 页「获取 API Key」用）。

## 设计

### 1. 首页顶栏右侧

`web/index.html` 的 `.home-top-right` 内、`<time id="h-date">` 之后、「工作台」按钮之前插入：

```html
<a class="icon-btn" id="h-github" href="https://github.com/tuxinlab/Echo"
   target="_blank" rel="noopener noreferrer"
   title="GitHub 仓库" data-i18n-title="nav.github"
   aria-label="GitHub 仓库" data-i18n-aria="nav.github">
  <svg class="ic"><use href="#i-github"/></svg>
</a>
```

### 2. 设置运行状态页「数据」卡

`web/js/ui/settings.js` 数据卡版本行之后新增一行：

```js
<div class="kv"><b>${t("settings.about.github")}</b><span><a class="mp-link small"
  href="https://github.com/tuxinlab/Echo" target="_blank"
  rel="noopener noreferrer">github.com/tuxinlab/Echo</a></span></div>
```

### 3. 图标

`web/index.html` symbol 表新增 `#i-github`：Lucide 的 github 图标（stroke path，24 格视图框，与现有表同风格）。

### 4. 文案（两份语言表同步）

- `nav.github`：中「GitHub 仓库」/ 英 "GitHub repository"（首页按钮 title/aria）。
- `settings.about.github`：中「项目主页」/ 英 "Project home"（设置页行标签）。

### 5. 窄屏策略

390px 手机宽度下顶栏多 32px 图标可能拥挤。真机验证：若溢出，`@media (max-width: 560px)` 下隐藏 `#h-github`（设置页入口兜底）；不溢出则保留。

## 测试

- `tests/test_web_assets.py` 新增 1 条契约：`index.html` 与 `settings.js` 中均存在指向 `https://github.com/tuxinlab/Echo` 的 `<a>`，且带 `target="_blank"`、`rel` 含 `noopener`。
- 图标符号完整性、i18n 对等、settings 的 t() key 存在性由既有测试自动覆盖。

## 影响

仅 web 前端：`web/index.html`、`web/js/ui/settings.js`、`web/js/locales/zh-CN.js`、`web/js/locales/en-US.js`、可能 `web/style.css`（窄屏兜底）+ `tests/test_web_assets.py`。不碰后端、Rust 壳、安装包。

## 风险

- 顶栏窄屏拥挤：媒体查询兜底 + 无头 Chrome 真机验证。
- 链接用 `rel="noopener noreferrer"`，安全语义与现有 autolink/mp-link 一致。
