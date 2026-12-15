# NSIS 安装器品牌化 —— 设计文档

日期：2026-12-15
状态：已批准（对话内确认）

## 目标

Windows 安装包 `Echo_x.y.z_x64-setup.exe` 的全部可见外观换成 Echo 品牌素材：

1. 安装器图标（资源管理器里的 setup.exe 图标）
2. 卸载器图标
3. 安装向导每页顶部横幅（headerImage，150×57）
4. 欢迎页/完成页左侧竖幅（sidebarImage，164×314）

## 非目标

- **不做代码签名**。SmartScreen「发布者未知」弹窗的根因是缺少 Authenticode 签名，免费手段无法根治；已确认 Azure Trusted Signing 个人身份验证不支持中国地区，待用户决定购买 Certum 开源证书（约 €49/年）后在 CI 接 Tauri 的 `signCommand`，另行立项。
- 不改应用功能、不改 web/PWA 素材、不碰 Rust 壳逻辑。

## 现状与根因

- 主程序 `Echo.exe` 已是品牌图标：`desktop/src-tauri/icons/icon.ico` 内容即品牌「泡泡记号」（黑底 #141413 + 米色 #efebe3 三圆环，与 `web/assets/icon-512.png` 同源）。
- setup.exe 仍是默认图标：`tauri.conf.json` 的 `bundle.windows.nsis` 只配了 `languages`，未配 `installerIcon`，NSIS 落到默认图标。字段存在性依据本地 `@tauri-apps/cli` 的 `config.schema.json`（`NsisConfig.installerIcon / uninstallerIcon / headerImage / sidebarImage`）。

## 设计

### 1. 新脚本 `tools/make_nsis_images.py`

仿照既有 `tools/make_pwa_icons.py` 的模式（项目已有「脚本生成图标素材」惯例）：

- 复用同一只「泡泡记号」：24 格视图框三圆环 `BUBBLES = [(9.5, 14.0, 5.2), (16.6, 7.6, 3.1), (18.4, 15.2, 1.5)]`，线宽 1.7，令牌色 `BG=(20,20,19)`、`ACCENT=(239,235,227)`，4 倍超采样抗锯齿。
- 生成两张 24 位 BMP 到 `desktop/src-tauri/icons/`：
  - `installer-header.bmp`（150×57）：横幅，记号按高度缩放靠左垂直居中，右侧留呼吸空间。
  - `installer-sidebar.bmp`（164×314）：竖幅，记号按宽度 80% 缩放水平居中、垂直居中偏上。
- 脚本尾部自带验证：重开两张 BMP 断言尺寸与模式，不符即退出非零。

### 2. `desktop/src-tauri/tauri.conf.json` 补 4 行

`bundle.windows.nsis` 下新增：

```json
"installerIcon": "icons/icon.ico",
"uninstallerIcon": "icons/icon.ico",
"headerImage": "icons/installer-header.bmp",
"sidebarImage": "icons/installer-sidebar.bmp"
```

### 3. 提交物

- `tools/make_nsis_images.py`（可重跑的生成脚本）
- `desktop/src-tauri/icons/installer-header.bmp`（约 27KB）
- `desktop/src-tauri/icons/installer-sidebar.bmp`（约 155KB）
- `desktop/src-tauri/tauri.conf.json`（+4 行）

## 验证方案

1. 生成脚本自带断言：BMP 尺寸/模式正确。
2. `tauri.conf.json` JSON 合法（`node -e JSON.parse`）。
3. 本地 `cd desktop && npm run build` 出包（`binaries/echo-backend.exe` sidecar 已存在）。
4. PowerShell 提取 `*-setup.exe` 关联图标，确认为品牌记号而非 NSIS 默认图。
5. 安装向导人工目检（本地装一次，看页头横幅与欢迎页竖幅）。
6. 按项目约定提交前 `uv run pytest -q` 全绿（此改动不触 Python 侧，按约定照跑）。

## 风险与影响

- 只影响 NSIS 打包外观；不影响功能、pytest、cargo test。
- 下次打 tag 出 CI 包（desktop.yml）自动生效。
- BMP 为二进制小素材入库，重跑脚本即可再生成。
- Pillow 为可选依赖组 `pet`（开发机已有），生成脚本仅开发期使用，不进运行时依赖。
