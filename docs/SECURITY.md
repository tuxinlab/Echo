# 安全策略

## 攻击面模型

Echo 设计为**单用户私有应用**：owner 拥有服务端与全部数据；威胁模型主要是"服务暴露到网络后的未授权访问"。

## 防护措施（现状）

- Bearer Token 认证（`auth.tokens`），对全 API 与 WS 生效；留空仅适合 `127.0.0.1` 监听
- 附件上传 MIME 白名单（图片/txt/pdf），拒 SVG（可携带脚本）；文件服务带 `X-Content-Type-Options: nosniff`
- 所有前端渲染经 HTML 转义（esc），无 innerHTML 注入用户原文的路径
- API key 只写不回显（`public_dict` 掩码）
- 数据不出配置端点；`MEM0_TELEMETRY=FALSE` 默认关闭 mem0 遥测

## 报告漏洞

请勿公开提 issue。通过 GitHub Security Advisories（Private vulnerability reporting）报告，或联系仓库 owner。
会在 7 天内响应。修复后会在发布说明里致谢（除非你要求匿名）。

## 部署者自查清单

- [ ] 对外暴露时 `auth.tokens` 已配置长随机串
- [ ] `server.host` 按需最小暴露（本机用默认 127.0.0.1）
- [ ] HTTPS 由反向代理终结（见 docs/deploy.md）
- [ ] `data/` 目录权限收紧（含全部记忆与附件）
