# 安全策略

## 攻击面模型

Echo 设计为**单用户私有应用**：owner 拥有服务端与全部数据；威胁模型主要是"服务暴露到网络后的未授权访问"。

## 防护措施（现状）

- Bearer Token 认证（`auth.tokens`），对全 API 与 WS 生效
- **免 token 模式只对同源/桌面壳开放**：CORS 是 `*`，若不加限制，浏览器里打开的任意网页都能
  `fetch http://127.0.0.1:8317/api/memories` 把整份记忆读走。现在无 token 时按 `Origin`/`Host`
  严格同源判定（HTTP 403 / WS 4403 拒绝跨站）；无 `Origin` 的客户端（curl/CLI）与 Tauri 壳照常放行。
  跨机器、跨源的部署（含"页面与后端不同源"）必须配 `auth.tokens`
- 链接摄取拒访回环/链路本地/保留地址（含重定向后的最终地址），且边读边限大小——
  否则"贴个链接"就等于让服务端去读 Echo 自己的 API 或云主机元数据接口，内容还会被摘要进记忆
- Web Push 订阅端点强制 https 并过同一套内网判定，订阅总数封顶（50）：
  `/push/subscribe` 是"服务端将来主动 POST 过去的地址"，不设限就是第二条 SSRF
- 桌宠精灵图生成（ffmpeg + 逐帧抠图，分钟级 CPU）跑在线程池里，不会冻住对话与推送；
  使用自定义桌宠时启动后台预热抠图模型（首次约 170MB 下载）
- 配置/账本/订阅/日计划全部原子写（`fsio.atomic_write_text`）：崩溃或断电不会留下半截文件
- `auth.tokens` 为空且 `server.host` 非本机或 `mcp.enabled` 打开时，启动会打 WARNING
- 响应带 `X-Content-Type-Options: nosniff` 与 `Referrer-Policy: same-origin`（后者避免
  `?token=` 查询串随 referer 泄给第三方）
- 后端统一下发 CSP 基线（`default-src 'self'; script-src 'self'` 等，见 `src/echo/api/app.py`
  的 `_security_headers`）：web/ 下所有 `<script>` 均为外联文件，无内联脚本
  （HTML 禁止内联 `<script>` 由 tests/test_local_mode_guard.py 钉死）。
  基线有意放宽四处：`style-src 'unsafe-inline'`（share.html 存在内联 `<style>`）、
  `img-src * data: blob:`、`connect-src *`（浏览器模式需可配置任意远程后端）、
  `font-src 'self' data:`
- 附件上传 MIME 白名单（图片/txt/pdf），拒 SVG（可携带脚本）；文件服务带 `X-Content-Type-Options: nosniff`
- 所有前端渲染经 HTML 转义（esc 覆盖 `& < > " '`），Markdown 只放行 `http(s):` 链接；
  后端能发出的 SSE 事件类型由测试锁定为前端全部可识别（tests/test_local_mode_guard.py）
- API key 只写不回显（`public_dict` 掩码）；`ECHO_LLM_*` 环境变量注入的值不会被写回 config.yaml
- 数据不出配置端点；`MEM0_TELEMETRY=FALSE` 默认关闭 mem0 遥测

## 已知边界（自托管下的取舍）

- `?token=` 仍被文件服务/WS/分享页/MCP 接受（浏览器无法给 `<img>` 加请求头）。令牌因此可能
  进入反向代理访问日志与浏览器历史：反代请做日志脱敏，或只在内网使用。长期方向是短期签名 URL。
- 时间戳按 naive 本地时间存储与比较：容器默认 UTC，与浏览器时区不一致时提醒时刻与"今天"
  的边界会错位。请把容器时区设成你的时区（见 docs/deploy.md）。
- 桌面端自动更新没有签名体系：安装包完整性依赖 HTTPS 传输 + sha256 digest——
  1.2.2 起更新器优先读取随 Release 托管的 `latest.json`（其 sha256 由 CI 计算，
  与 GitHub 为资产自动算的 digest 互为佐证；走 github.com 下载通道，不占匿名
  API 的 60 次/小时配额），旧版本 Release 没有该资产时回退 API。
  1.2.8 起更新来源顺序：GitHub latest.json → GitHub API → 国内镜像
  `https://tuxinlab.cn/echo-update/latest.json`（能连上 GitHub 的用户不经过自建
  服务器；GitHub 不可达时才回退）。GitHub 清单可达但下载 CDN 超时时，下载回退镜像的
  同版本安装包——要求同 tag 且 sha256 与 GitHub 清单完全一致才采用，否则拒绝。镜像
  由服务器每小时从 GitHub Release 同步并校验 sha256 一致后发布。更新源的可信度等价于
  tuxinlab.cn 的 TLS 与 GitHub 账号 / Releases 的安全（见
  `desktop/src-tauri/src/updater.rs`）。

## 报告漏洞

请勿公开提 issue。通过 GitHub Security Advisories（Private vulnerability reporting）报告：

https://github.com/tuxinlab/Echo/security/advisories/new

会在 7 天内响应。修复后会在发布说明里致谢（除非你要求匿名）。

## 部署者自查清单

- [ ] 对外暴露时 `auth.tokens` 已配置长随机串
- [ ] 反代日志脱敏（`?token=` 可能出现在访问日志里），或仅内网可达
- [ ] 容器时区已设为本地时区（`TZ`），否则提醒时刻与"今天"边界会错
- [ ] `server.host` 按需最小暴露（本机用默认 127.0.0.1）
- [ ] HTTPS 由反向代理终结（见 docs/deploy.md）
- [ ] `data/` 目录权限收紧（含全部记忆与附件）
