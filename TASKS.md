# Echo · 任务卡

> 面向"主要自己写"的开发节奏：每张卡独立可做、有入口文件和验收标准。
> 1.0 重构已完成(2026-09)：src/echo 分层(api/services/agent/memory/llm/db)、uv 工具链、mem0 双后端、前端 ES 模块化。
> 现行架构文档 docs/architecture.md，决策记录 docs/adr.md。
> 2026-09 二轮调研产出：docs/research-2026-09.md；ADR-009（双轨记忆+打扰预算）约束所有主动性相关卡（T4/T5/T27/T28）。
> 2026-09 三轮定位收敛为"个人状态 OS"（Memory/Intent/Task × Time → Recall/Plan/Resurface）：记忆可信化与意图生命周期升为一等公民，落地卡 T30/T33/T34；三条产品理念（第二大脑替我记/它知道何时找我/总管不是老板）作为各卡验收口径。
> 2026-09 四轮（材料§七补全）：T35 事件/时间事实与待办分轨——七类数据模型（Raw/Semantic/Episodic/Intention/Task/Event/Inbox）至此全部落地。
> 旧入口 echo/api.py → src/echo/api/routes/*，echo/chat.py → src/echo/services/chat.py + agent/*。

## V0.4 待办与计划（需求核心："帮我规划工作和生活"）

- [x] **T1 待办日/周视图** ✅2026-09
  落地：`GET /api/tasks?view=day|week|all`(day=今日+逾期+无日期, week=未来7天含逾期+无日期)＋排序改为 逾期→优先级→到期；待办 Tab 顶部分段开关(记忆在 localStorage)；优先级徽标 高/中/低
  验收：✅ 三视图过滤有测试(test_task_view_filters)；无日期任务进 day/week(否则聊天工具/投递箱转的待办在默认 day 视图"消失")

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
  剩余(可选深化)：独立 P2"意图复活"消息已落地(归 T34)；意图时间线视图已落地(2026-09 修复轮)——`GET /api/memories/{mid}/chain` 返回按时间正序的取代链成员(带生效区间/状态)，记忆面板 ⧗ 按钮就地展开"v1⏳→└现行"时间线，旧 id 也能反查整条链
  验收：✅ 意图抽取/再次提及计数/连延计数均有测试

## V0.6 碎片投递（"截图丢给它，别再忘了"）

- [x] **T6 手机投递通道（PWA 分享目标）** ✅2026-09
  落地：`web/manifest.webmanifest`(share_target **POST multipart** → /share.html, 参数 title/text/url/**files**) + `web/sw.js`(直通网络不做离线缓存——本地模式离线无意义、云端模式缓存造成版本粘滞；唯一拦截：分享 POST 用 formData() 取载荷暂存 Cache 后 303 回 ?shared=1，文件载荷只能由 SW 读出) + `web/share.html`(自包含秒开页：取载荷(兼容查询参数) → localStorage 令牌 → 找/建「Echo 提醒」会话 → 文件逐个传 /api/attachments(不支持的类型逐个提示不阻断) → 带 attachment_ids POST /api/chat 消费 SSE；401 就地展开后端地址/令牌表单，与主应用同一份存储键)；index.html 挂 manifest+theme-color+apple-touch-icon，main.js 在 isSecureContext 注册 SW(Tauri 壳跳过)；**服务端零改动**；专属图标 tools/make_pwa_icons.py(icon-192/512/512-maskable 纯几何泡泡，不再借用 pet-default)
  验收：✅ 分享文字/链接/图片 → 落入「Echo 提醒」会话(图片进附件→看图记事→可建待办)；旧装 PWA 若分享落空，开一次主应用刷新 SW 即恢复；静态契约有测试锁定(tests/test_web_assets.py)
- [x] **T32 iOS 快捷指令捕获（与 T6 互补：Android 走分享目标，iOS 走快捷指令）** ✅2026-09
  落地：README「手机投递」章节给出完整配方(共享表单 → POST /api/attachments multipart 文件 / POST /api/chat JSON 文字, 头部 `Authorization: Bearer <令牌>`)；服务端零改动；专用 shortcuts.html 接收页从简未做(直连 API 已够用, 需要时再补)
  验收：✅ 配方步骤可直接照做；iPhone 截图 → 快捷指令 → 附件落入投递箱(看图→记事→建待办链路已有)
- [x] **T7 碎片投递箱视图** ✅2026-09：web"投递箱"Tab(`ui/inbox.js`)，`GET /api/memories?kind=episode` 只列素材；每条 [→待办](建任务后素材标记已处理) [丢弃] 按钮；Today 页 📥 段与本视图同源
- [x] **T29 Today 整合页（T1/T2/T5/T7/T27 的共同验收出口）** ✅2026-09(核心)
  落地：`api/routes/today.py` `GET /api/today` 五段聚合(今日+逾期/高提及意图/episode 素材计数+最近5条/休眠意图 stale_days/连延点名≥3)；web 右栏"今日"Tab 设为默认落地页(`ui/today.js`)，空段友好占位，连延任务一键"先放下"
  剩余：🤖 段接 T2 每日计划产出；📥 段内转待办/丢弃按钮归 T7 投递箱；各段跳转已接(2026-09 修缮轮)——🔥/🤖 事项点击→待办、💭/🕰→记忆、📥→投递箱，段内按钮(仍想做/放下)不触发跳转
  验收：✅ 五段数据源有端到端测试(test_today_endpoint)

## V0.7 手机 App

- [ ] **T19 手机壳选型与骨架**：uni-app 或 Flutter 包同一套页面逻辑（后端地址+WS+SSE 已是载体无关协议）；或 Tauri v2 mobile（iOS/Android 支持已 GA，可最大限度复用 Rust 壳经验）
  验收：手机上填后端地址 → 聊天/待办/通知全通

## V0.8 记忆深化（2026-09 调研产出，见 docs/research-2026-09.md）

- [x] **T30 记忆时间有效期 + 可信化审计（时间与置信度作为一等公民）** ✅2026-09（ADR-010）
  落地：迁移 v4/v5 加 `occurred_at/valid_from/valid_until/confidence/status/created_by/supersedes_id/last_recalled_at/recall_count/last_confirmed_at`；有效性 = `active AND valid_until IS NULL`（用户忘记与时间失效正交，rejected 行永不物理删）；合并器 DELETE 语义退役、新增 `supersede` 裁决——旧行 `valid_until=now`+status=corrected 留档、新行 `valid_from=now`+`supersedes_id` 开启；全部常规召回（向量缓存/FTS/LIKE/画像/recent/stale/top_intentions/today episode）只取现行有效；抽取管线随行本轮消息 id，记忆回链 `source_message_id`；`recall` 工具加 `include_history`（放开有效期+附取代链生效区间，答"我以前是不是喜欢晚上工作"）；新增 `trends` 工具（"我最近都在想什么"）；API 补 `PATCH /api/memories/{mid}`(content/kind/importance/status)、`POST /{mid}/confirm|unsure`、`GET /{mid}/source` 反查来源会话；记忆面板升级审计页：语义置信标签（✓你确认过/?存疑/我说起过N次/我猜的，不暴露数字）+ ✓确认/✎修改/?存疑/↩跳回来源对话/✕忘记 + "含历史"开关；上下文注入与 agent_recall 记召回追踪（recall_count/last_recalled_at）；mem0 后端补齐协议方法（顺手修两个 latent bug：`recent(kind=)` TypeError、today/triggers 调用的 `top_intentions/stale` 未实现）
  验收：✅ 取代/历史召回/取代链时间线/状态机/来源回链/趋势均有测试（tests/test_memory.py, test_api.py）；排除并行会话在写的 test_events.py 后全量 104 passed
  修缮(审查轮)：PATCH /api/memories/{mid} 校验 status 合法性——非法值明确拒绝(ok=false+原因)而非静默丢弃后误报成功（tests/test_memories_api.py）
  剩余（归 T33/T34）：scoring 纳入 confidence/status 降权加权、注入措辞分级；shelved 状态暂只有枚举位，生命周期（先放下/复活/P2 复活消息）归 T34
  备注：历史向量检索在 mem0 后端走本地目录 FTS/LIKE 兜底（qdrant 只存现行条目）；`occurred_at` 列已备好，抽取提示词产出事件时间属后续深化
- [x] **T31 MCP server（第二大脑对外开放出口）** ✅2026-09
  落地：手写 JSON-RPC 2.0（MCP Streamable HTTP 的最小合规实现：POST 请求/响应 + 通知 202，无状态不建 SSE 流，零新依赖，弃 FastMCP 挂载）；`config.mcp.enabled`（默认关，config.yaml 开关不进页面编辑白名单——路由挂载需重启）开启后挂 `/api/mcp`；鉴权白拿——挂在 /api 路由树内复用 require_auth（Bearer 头或 ?token=）；4 个工具 `echo_remember/echo_recall/echo_tasks/echo_create_task`（echo_ 前缀防与宿主客户端其它 MCP 工具撞名，内部映射到 agent.tools.ToolRegistry——与聊天智能体同一套实现，外部 AI 与 Echo 对话共享同一记忆/待办库）；initialize 协商 protocolVersion（客户端声明在支持集则沿用，否则回落 2024-11-05，不随客户端漂移；GET 返回 405 带 Allow: POST）；tools/call 故障按 MCP 约定以 isError 返回
  验收：✅ 握手/工具清单/记忆写入→召回往返/建待办与 UI 同源/未知方法 -32601/鉴权 401/默认关闭均有测试（tests/test_mcp.py）；全量 132 passed
  备注：外部接入配方——Claude Desktop 连接器/mcp-remote 指向 `http://<host>:8317/api/mcp?token=<令牌>`；Echo 自身体验不依赖此卡
- [x] **T33 可信度贯穿召回（"永远不让 LLM 相信它知道的一切"）** ✅2026-09
  落地：`scoring.trust()` 乘数接入向量与 FTS 两路打分——confirmed 1.1 / corrected 1.0 / unsure·shelved 0.55 / unconfirmed 0.9+0.1×confidence 且超 30 天未确认再 ×0.85(衰减)；注入格式 `_mem_line`——confirmed/corrected(或确认过) 直陈，unconfirmed 标（未确认）、unsure 标（存疑）、shelved 标（已放下），**状态优先于 last_confirmed_at**（确认过又存疑/放下的不直陈，审查轮修缮）；`_dedupe_same_topic`(difflib ≥0.55) 同主题只留得分最高一条；措辞分级提示（"我记得你之前提过…如果不对请纠正我"）只在存在降信标注时注入；EXTRACT 提示词加"不抽一时情绪/玩笑/当天状态"，MERGE 新增 `downgrade` 裁决（情绪性否定只降权不取代）+ 引擎两次规则——同一条再次被 downgrade(已 unsure) 自动升级为 supersede；recall 工具结果带 status 供模型措辞；简报素材(_build_context)过滤已被取代与已放下的记忆（审查轮修缮）
  验收：✅ trust 排序/注入标记与提示/同主题去重/情绪性否定两次才取代/标签状态优先级/简报过滤均有测试（tests/test_memory.py）
- [x] **T34 意图生命周期（"答应过自己的事"有始有终）** ✅2026-09
  落地：迁移 v7 加 `memories.shelve_count`；引擎 `shelve()`——第一次放下只降一档+计数（该问的是还想不想做，不是继续催），**连续放下 ≥2 次自动 shelved**；`revive()`——「仍想做✓」算一次用户确认(status=confirmed)+提及+1+放下计数清零+恢复一档；shelved 意图退出 `top_intentions`/`stale`/Today 💭🕰 三处点名但保留在库（recall 仍可检索，审计页"已放下"组专查可复活）；睡眠反思 `reflect()` 确定性预扫——超过 stale_days×2 无人问津的意图自动降一档（"已经不重要"的软出口，不搁置不删除）；P2「意图复活」独立消息生产者 `scan_intention_revival` 接入已实现未接线的 p2_allow/p2_record 预算门（等级≥4+每日限额+冷却+同一意图 7 天静默账本+失败当天记 intention_revival_fail 账不再 30s 重试敲门，审查轮修缮）；API `POST /memories/{mid}/shelve|revive` + `GET /memories?status=shelved`；Today 意图卡 [✓仍想做][😴放下] 按钮；记忆页「已放下」开关与 ▶复活；修复轮补齐 `trends()` 同步排除 shelved——已放下的意图不再出现在"我最近在想什么"(trends 工具/agent_trends 一致)
  验收：✅ 一次放下仍可见/两次自动搁置并退出三处点名/复活恢复/审计页专查/API 全流程/P2 预算限额与 7 天静默/失败退避/低等级静默/反思降档，均有测试（tests/test_intention.py）
- [x] **T35 事件/时间事实（Event 与 Task 分轨）** ✅2026-09
  落地：迁移 v6 建 `events` 表(title/at/recur/notes)——"世界什么时候发生什么"(生日/例会/汇报)与"我要做什么"分轨，事件没有完成/延后语义，只有"下一次什么时候"；`services/events.py`：`next_occurrence` 周期推进（月/年加法保持日不变、溢出贴月末 1月31→2月28）+ `roll_recurring` 只滚**昨天以前**的到期事件（当天已过时刻仍保留，保证当天扫描还能点名）；`GET/POST/PATCH/DELETE /api/events`；调度器 `scan_event_due`：今天发生的事件当天点名一次（P0 预算门、先落账再发、每事件每天至多一次、at 变自然重新武装、LLM 挂了走兜底模板绝不漏提醒）；聊天工具 `add_event/list_events/delete_event`（"9月10日要汇报""每年生日"对话即录）；上下文注入【近期日程】7 天窗口；Today 页新增 📅 近期日程段；顺手 `parse_due` 支持 ISO 秒格式
  验收：✅ 周期推进(月末贴齐/年滚/未知周期视单次)/CRUD 路由/当天一次+周期重武装/level=0 完全静默/Today 段窗口过滤/聊天工具全链路，均有测试（tests/test_events.py）
- [x] **T21 Web Push 离线推送** ✅2026-09：所有客户端都不在线时的兜底（VAPID + service worker）
  落地：可选组 `echo-brain[webpush]`(pywebpush；dev 组同步装入以便测试跑真依赖)；`WebPushCfg`(enabled/public_key/private_key/subject，不进页面编辑白名单——同 mcp 需改 config.yaml)；`scripts/gen_vapid_keys.py` 一键出密钥；订阅存 `data/webpush_subscriptions.json`(endpoint 去重，免迁移)；API `GET /push/vapid`(只发公钥) + `POST /push/subscribe|unsubscribe`(挂 /api 复用 Bearer)；投递钩子在 `_deliver`——**WS 在线客户端数为 0 才发**(在线时 WS 已实时送达，再推系统通知=双重打扰，同 ADR-009 预算哲学)，404/410 死订阅投递时顺手清理，pywebpush 未安装/未启用静默跳过；web/sw.js 加 push/notificationclick(tag 去重、点通知回 Echo)；设置页"推送转发"段加浏览器订阅开关(push.js `toggleWebPush`：权限申请→PushManager.subscribe→落服务端；桌面壳隐藏走系统通知)
  验收：✅ 订阅存取与覆盖/公钥下发与关闭隐藏/离线才投递(在线不发、无 hub 发)/死订阅清理/未启用不碰网络，均有测试(tests/test_webpush.py)
- [ ] **T22 开机自启**：Tauri autostart 插件 + 托盘菜单开关
- [x] **T23 桌面安装包 CI** ✅2026-09：`.github/workflows/desktop.yml`——workflow_dispatch + `v*` tag 触发，windows-latest 上 `npm ci + tauri build`(bundle.targets=nsis)，Swatinem/rust-cache 加速 Rust 编译，安装包上传 artifact(echo-desktop-windows)；扩 mac/linux 时加 matrix 与对应 bundle 目标即可

## V1.0 虚拟形象（情绪价值）

- [ ] **T16 Live2D 形象**：pixi-live2d-display + 情绪事件驱动表情（SSE `emotion` 事件协议已就绪）；参考 [Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber) 前端
- [ ] **T17 形象真动画（管线已通，缺你的素材）**：`tools/make_pet_sheet.py` 已实现 视频→抽帧→rembg/色键抠透明→对齐→spritesheet+pet.json；桌宠运行时已支持 idle/click/drag 状态机。剩余动作素材用豆包/即梦按 README 提示词生成即可
- [ ] **T18 人格系统**：persona 配置拆分为 人设/口癖/称呼/梗百科，随记忆沉淀用户专属梗；文件化约定可参考 OpenClaw 的 SOUL.md/IDENTITY.md 社区模式（已核验：该约定出自 openclaw/openclaw 工作区，非 Hermes）
- [x] **T24 桌宠增强**：拖拽移动位置并记住、点击穿透(仅形象区域可点)、消息免打扰时段、双击桌宠快速记待办
- [x] **T25 双宠物模式（已完成）**：① 内置宠物默认模式——打包 6 只 [vscode-pets](https://github.com/tonybaloney/vscode-pets)(MIT) 像素宠物（`tools/build_builtin_pets.py` → `web/pets/`，动作 GIF→多行精灵表），设置页点选即切、WS 热切换；② 我的专属——按动作上传视频自动合并（idle/walk/click 各一段，`process_multi` 跨动作联合对齐，idle 必选防半成品，DELETE 单删/全清），设置页内置三动作五段式图生视频提示词。桌面端新增 🐾 跟随鼠标（窗口向光标挪动，走/跑动作切换+朝向翻转，Rust `get_cursor_pos` 命令）；顺手修复 pet.js 未定义的 spriteClickReact/spriteDragReact、操作条无显示逻辑、app.js 重复 onchange 三处重构遗留问题
- [ ] **T26 内置宠物扩展（可选）**：接入 Shimeji 式自主行为（随机溜达/爬窗沿/睡觉）、多只同屏、vscode-pets 其余物种（龟/猴/蜗牛/蛇等）
