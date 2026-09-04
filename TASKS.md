# Echo · 任务卡

> 面向"主要自己写"的开发节奏：每张卡独立可做、有入口文件和验收标准。
> 1.0 重构已完成(2026-09)：src/echo 分层(api/services/agent/memory/llm/db)、uv 工具链、mem0 双后端、前端 ES 模块化。
> 现行架构文档 docs/architecture.md，决策记录 docs/adr.md。
> 2026-09 二轮调研产出：docs/research-2026-09.md；ADR-009（双轨记忆+打扰预算）约束所有主动性相关卡（T4/T5/T27/T28）。
> 旧入口 echo/api.py → src/echo/api/routes/*，echo/chat.py → src/echo/services/chat.py + agent/*。

## V0.4 待办与计划（需求核心："帮我规划工作和生活"）

- [x] **T1 待办日/周视图** ✅2026-09
  落地：`GET /api/tasks?view=day|week|all`(day=今日+逾期, week=未来7天含逾期)＋排序改为 逾期→优先级→到期；待办 Tab 顶部分段开关(记忆在 localStorage)；优先级徽标 高/中/低
  验收：✅ 三视图过滤有测试(test_task_view_filters)；<960px 右栏展开归 T9 未做

- [x] **T2 每日计划生成** ✅2026-09
  落地：`services/planner.py`——当天待办(带id/优先级/到期)+高提及意图喂 LLM，产出 top≤3 + 逐条优先级写回(模型 id 必须在候选集内才写回,T13) + 一句话建议；入口两个: 待办 Tab ✨计划按钮(POST /api/today/plan)与 `daily_plan` 触发风格(设置页可选,随预算门 P1 送达)；待办按 逾期→优先级→到期 排序
  验收：✅ 写回/编造id防御/无待办友好提示均有测试(test_daily_plan_*)

- [x] **T3 延后策略** ✅2026-09
  落地：`resolve_snooze_preset()`(明天/3天/周末/下周一, 服务端解析免时区坑)同时接 update_task 工具(snooze_preset 参数, "推到下周一"必计连延)与 PATCH /api/tasks 路由；待办卡 😴 变下拉菜单(一天/明天/3天/周末/下周一)＋连延≥2 次红标；显式延后必计数的语义由 is_postponed 收敛为两参+explicit 标志承担
  验收：✅ 预设解析/工具调用/连延计数均有测试

## V0.5 主动性完善（"太监主动来找皇上下棋"）

- [x] **T28 打扰预算引擎（先于 T4/T5/T27 合入，它们的消息发送统一走这道门）** ✅2026-09
  落地：`triggers.py` `gate()/p2_allow()/p2_record()` 三件套 + `_deliver()` 统一送达；`config.ProactivityCfg`（level 0-5 / P2 冷却 / 到期提前量 / 久违阈值）进页面编辑白名单；预算账本在 triggers_state.json；所有主动消息 meta 携带 trigger/level/reason（"为什么现在来找你"）
  附带修复：app.py lifespan `sched.cancel()` 后未 await 就 dispose 引擎——到期扫描让调度循环启动即触库，暴露该竞态（aiosqlite dispose 死锁，测试套件挂起）；现先等任务退出再 dispose

- [x] **T4 待办到期推送** ✅2026-09
  落地：`triggers.py scan_task_due()`——临期(提前 due_ahead_min)/逾期合并成一条人话提醒；每条每天至多一次、改期重新武装；先落账再发(提醒宁缺勿重)；LLM 挂了走兜底模板，**绝不漏提醒**；事件 `task_due`(带 level/reason)，web/pet 两端气泡+原生通知已接
  验收：✅ 同日不重发/改期重发/level=0 完全静默，均有测试(tests/test_proactivity.py)

- [x] **T5 久违话题召回** ✅2026-09
  落地：`MemoryEngine.stale(k_days)`(importance 优先+最旧优先)注入早报/晚报上下文"很久没提的话题"，模型自然回访；阈值 `proactivity.stale_days`(0=关闭)；随 P1 简报走预算门，不占 P2 额度

- [x] **T27 意图追踪与复活（"很久以前你想做"）** ✅2026-09(核心) / 剩余见备注
  落地：`Memory.kind` 加 `intention`(抽取提示词+remember 工具同步)；迁移 v3 加 `memories.mention_count` / `tasks.snooze_count`；合并裁决 update 命中意图时 mention_count+1(target 须在候选集内)；`top_intentions()` 注入简报"用户反复提起的意向(提过N次)"；待办列表对 snooze_count≥3 的打"已延后N次"标签、简报提示词对 ≥4 次的关心式点名("还想做还是先放下")
  剩余(可选深化)：独立 P2"意图复活"消息(现并入简报,P2 机制已就绪待生产者)；意图时间线视图("我是不是一直想做这个")归入 T29 Today 页
  验收：✅ 意图抽取/再次提及计数/连延计数均有测试

## V0.6 碎片投递（"截图丢给它，别再忘了"）

- [ ] **T6 手机投递通道（PWA 分享目标）**
  入口：`web/` 加 `manifest.json` + `share_target` 声明 + `web/share.html` 处理页
  内容：手机浏览器"分享→Echo"直接把图片/文字发进投递箱（POST /api/attachments + /api/chat）
  验收：Android Chrome / iOS Safari 分享一张截图 → 落入"Echo 提醒"会话并生成待办
- [ ] **T32 iOS 快捷指令捕获（与 T6 互补：Android 走分享目标，iOS 走快捷指令）**
  入口：`web/shortcuts.html`（接收页，可选）+ README 快捷指令配置说明
  内容：iOS 快捷指令"分享表单→截图/剪贴板→POST /api/attachments"；服务端零改动（Bearer 鉴权已支持），本质是给 iOS 用户提供一个官方配方文档
  验收：iPhone 截图 → 快捷指令 → 落入"Echo 提醒"会话生成待办
- [x] **T7 碎片投递箱视图** ✅2026-09：web"投递箱"Tab(`ui/inbox.js`)，`GET /api/memories?kind=episode` 只列素材；每条 [→待办](建任务后素材标记已处理) [丢弃] 按钮；Today 页 📥 段与本视图同源
- [x] **T29 Today 整合页（T1/T2/T5/T7/T27 的共同验收出口）** ✅2026-09(核心)
  落地：`api/routes/today.py` `GET /api/today` 五段聚合(今日+逾期/高提及意图/episode 素材计数+最近5条/休眠意图 stale_days/连延点名≥3)；web 右栏"今日"Tab 设为默认落地页(`ui/today.js`)，空段友好占位，连延任务一键"先放下"
  剩余：🤖 段接 T2 每日计划产出；📥 段内转待办/丢弃按钮归 T7 投递箱；各段跳转目前只接了今天→待办
  验收：✅ 五段数据源有端到端测试(test_today_endpoint)

## V0.7 手机 App

- [ ] **T19 手机壳选型与骨架**：uni-app 或 Flutter 包同一套页面逻辑（后端地址+WS+SSE 已是载体无关协议）；或 Tauri v2 mobile（iOS/Android 支持已 GA，可最大限度复用 Rust 壳经验）
  验收：手机上填后端地址 → 聊天/待办/通知全通

## V0.8 记忆深化（2026-09 调研产出，见 docs/research-2026-09.md）

- [ ] **T30 记忆时间有效期 + 审计（时间作为一等公民）**
  入口：`src/echo/db/migrations.py`（v3）+ `memory/engine.py` + `web/js/ui/memories.js`
  内容：memories 加 `valid_from/valid_until/confidence/last_confirmed_at` 列；LLM 裁决 UPDATE 时不再覆盖——旧记忆 `valid_until=now` 关闭、新记忆 `valid_from=now` 开启（"以前喜欢晚上工作，现在不喜欢"可追溯）；常规召回默认只取有效记忆，明确问历史时放开；面板按钮从 ✕ 扩展为 ✓确认(刷 last_confirmed) / ✎修改 / ×删除
  验收：对话制造偏好变更后，旧记忆退出常规召回但"我以前是不是喜欢晚上工作"能答；确认/修改落库
  备注：动手前精读 Hindsight 的时间感知检索（22.3k★ MIT，已核验）与 GBrain 的记忆透明可审计设计（garrytan/gbrain 29.5k★ MIT，已核验），均见 docs/research-2026-09.md 二
- [ ] **T31 MCP server（第二大脑对外开放出口）**
  入口：`src/echo/api/routes/mcp.py`（FastMCP 挂载或手写 JSON-RPC）+ config 开关
  内容：把 remember/recall/待办列表暴露为 MCP 工具，任何支持 MCP 的 AI 前端可直接复用 Echo 的记忆与任务；复用 Bearer 鉴权
  验收：外部 MCP 客户端（如 Claude Desktop）连上后能 recall 到 Echo 记忆、能建待办
  备注：Echo 自身体验不依赖此卡；默认关闭

## 工程债（顺手做，随时插队）

- [x] **T8 schema 迁移机制** ✅1.0：`src/echo/db/migrations.py`（PRAGMA user_version + 顺序幂等迁移，未引 alembic）
- [x] **T9 手机端右栏** ✅2026-09：<960px 底部导航条(💬聊天/🗂会话/🌅今日/✅待办/📥投递/🧠记忆/⚙️设置)，右栏与会话侧栏改左右浮层，选中会话自动收起；main.js 抽出 activateTab 与右栏 Tab 共用刷新逻辑
- [x] **T10 历史附件回显** ✅2026-09：messageHtml 渲染 m.attachments——图片缩略图(lazy)、文件下载链接；URL 经 require_auth 已支持的 `?token=` 通道(`<img>` 带不了 Authorization 头)
- [ ] **T11 Markdown 渲染**：助手回复目前纯文本；引入 marked + DOMPurify（或 esc 后有限渲染）
- [x] **T12 update_task 入参校验** ✅1.0(TaskPatch Pydantic body, api/routes/tasks.py)
- [x] **T13 _merge_one 优化** ✅2026-09：search/similar 支持 qv 透传，合并管线同文本只 embed 一次(检索/存储共用, 省一半调用)；target_id 校验已随 T27(planner/mention)落地；测试 test_merge_pipeline_single_embedding 用假网关计数锁定
- [x] **T14 FTS 长查询召回** ✅1.0(短查询 AND / 长查询 OR+rank, memory/text.py)
- [ ] **T20 配置编辑增强**：custom 触发器的 prompt 字段无编辑入口；push provider 切换时显隐对应字段
- [ ] **T21 Web Push 离线推送**：所有客户端都不在线时的兜底（VAPID + service worker），后端 ws.py 广播时同时投递
- [ ] **T22 开机自启**：Tauri autostart 插件 + 托盘菜单开关
- [ ] **T23 桌面安装包 CI**：`npm run build` 已产出 NSIS 安装包；加 GitHub Actions 或本地脚本一键出包

## V1.0 虚拟形象（情绪价值）

- [ ] **T16 Live2D 形象**：pixi-live2d-display + 情绪事件驱动表情（SSE `emotion` 事件协议已就绪）；参考 [Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber) 前端
- [ ] **T17 形象真动画（管线已通，缺你的素材）**：`tools/make_pet_sheet.py` 已实现 视频→抽帧→rembg/色键抠透明→对齐→spritesheet+pet.json；桌宠运行时已支持 idle/click/drag 状态机。剩余动作素材用豆包/即梦按 README 提示词生成即可
- [ ] **T18 人格系统**：persona 配置拆分为 人设/口癖/称呼/梗百科，随记忆沉淀用户专属梗；文件化约定可参考 OpenClaw 的 SOUL.md/IDENTITY.md 社区模式（已核验：该约定出自 openclaw/openclaw 工作区，非 Hermes）
- [x] **T24 桌宠增强**：拖拽移动位置并记住、点击穿透(仅形象区域可点)、消息免打扰时段、双击桌宠快速记待办
- [x] **T25 双宠物模式（已完成）**：① 内置宠物默认模式——打包 6 只 [vscode-pets](https://github.com/tonybaloney/vscode-pets)(MIT) 像素宠物（`tools/build_builtin_pets.py` → `web/pets/`，动作 GIF→多行精灵表），设置页点选即切、WS 热切换；② 我的专属——按动作上传视频自动合并（idle/walk/click 各一段，`process_multi` 跨动作联合对齐，idle 必选防半成品，DELETE 单删/全清），设置页内置三动作五段式图生视频提示词。桌面端新增 🐾 跟随鼠标（窗口向光标挪动，走/跑动作切换+朝向翻转，Rust `get_cursor_pos` 命令）；顺手修复 pet.js 未定义的 spriteClickReact/spriteDragReact、操作条无显示逻辑、app.js 重复 onchange 三处重构遗留问题
- [ ] **T26 内置宠物扩展（可选）**：接入 Shimeji 式自主行为（随机溜达/爬窗沿/睡觉）、多只同屏、vscode-pets 其余物种（龟/猴/蜗牛/蛇等）
