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

- [x] **T43 提醒不再以会话示人 + 会话历史按页回翻** ✅2026-11
  落地：迁移 v9 加 `sessions.kind`(chat|inbox)，存量「Echo 提醒」按标题回标 inbox；`GET /api/sessions` 过滤 inbox——主动提醒/手机分享只落同一本投递账(数据不丢、按 id 仍可读)，不再以会话身份挤在侧栏列表里；share.js 弃"列表按标题找/建"(列表里没有就会另立新会话造成两本账)，改走 `GET /api/sessions/inbox`(缺则建)；`triggers.ensure_inbox()` 收拢找/建逻辑，提醒与投递共用；会话消息接口加 `limit` + `(before_at, before_id)` 游标(created_at 只到秒，同秒靠 id 决胜，单时间游标会漏/重)——以前一次拉 500 条全量渲染，超 500 条的更早历史还在 API 层被静默截断；前端首屏只取最近 60 条，顶部「加载更早的消息」按页回翻：锚点恢复视线不跳(smooth 滚动临时切 auto)、10 分钟段落戳在拼接边界按真邻居重算、`[m:xxxx]` 徽章补装饰，副标题"已加载 N 条/共 N 条消息"如实反映
  验收：✅ inbox 不进列表但按 id 可读/两次投递共用同一条/迁移回标/翻页 150 条不重不漏(页边界刻意落在同秒簇)/入口与提醒同账，均有测试(tests/test_api.py)

- [x] **T44 界面实时刷新 + 聊天区回归"内部滚动"** ✅2026-11
  落地：**刷新**——新增 `api/changes.py`：ChangeFeed 挂在 SQLAlchemy 事件层(before_cursor_execute 识别 tasks/events/memories/sessions/messages 的写语句)，commit 后经 WS 广播 `{"type":"change","kinds":[…]}`，0.12s 合并窗口把一轮对话的连发提交并成一次；挂在 SQL 层意味着 ORM flush/Core 批量写/调度器后台改动/手机分享/MCP/以后新加的路径一律自动覆盖，不再依赖"每个调用点记得刷新哪些面板"(聊天收尾曾只刷待办，今日面板要切页面才更新)。前端新增 `js/live.js`：refreshChanged(kinds) 按"当前看得见的视图"分发(桌面右栏常驻/手机 show-panel 拉开才算)，250ms 限流闸吸收本地操作+广播的双重刷新；push.js 接 change 帧，WS 重连与回前台(visibilitychange)自动对账断线期间错过的变更；initLive 每分钟重画可见主视图(逾期/跨天自然翻转)；聊天收尾/手动加待办改走集散。**布局**——#chat-pane 是定高 grid(#app) 的分栏却漏了 min-height:0(grid 项默认 min-height:auto=内容高)，聊天一长整行被撑出视口、#messages 永远等于内容高度不自己滚，滚的是整页(标题栏输入框被卷走、新消息只把页面往下拉长)——从基线版本一直存在；补上之后消息列表真正内部滚动，新消息向上顶；scrollBottom/锚点恢复改瞬时滚动(#messages 的 smooth 会让流式跟随越落越远、掉出 nearBottom 阈值后彻底不跟)；顺手修 T43 翻页的边界分隔线 bug(旧首条节点要在插入前抓住，按下标找会找错人)。契约测试锁住"定高 grid 的每个分栏必须可收缩"(从 index.html 推导子元素，新加分栏漏配直接红)
  验收：✅ 只读/回滚/无关表不广播、ORM flush 与 Core 批量写都算、相邻提交并一次、HTTP 写入→WS 客户端收到、聊天→sessions 变更，均有测试(tests/test_push_channel.py)；布局契约 test_web_assets.py；浏览器实测：71 条会话 #messages 573px 视口内滚动/文档不再被撑高/翻页锚点 69→68px/流式跟随落底
  修缮轮(2026-11)：聊天出错时 SDK 原样串过来的 `Error code: 401 - {'error': …}` 不再怼进气泡——前端 prettyError 抽出状态码与 message 并附出路(401→检查密钥/429→额度/5xx→稍后再试)，后端已人话化的话术原样放行；副标题消息计数随每轮对话漂移→发送完按 DOM 实况重算(refreshSubCount)；会话侧栏每条消息广播都全量重绘(打断悬停/删除按钮闪没)→签名比对无变化一个节点不动；bark 推送 4xx 的日志给得出路(占位 url/key 是最常见原因)而非干巴巴一句 400(tests/test_push_channel.py)

- [x] **T45 会话侧栏与模型设置页照 ZCode 的界面重做** ✅2026-11
  落地：对照 ZCode 源码(packages/ui/src)的一手组件逐项移植为原生 CSS/JS，不是凭印象调内距圆角。**侧栏**(project-sidebar / TaskListItem)：骨架改为「导航行 → 分隔线 → 列表头 → 滚动区 → 底部工具条」，去掉品牌标题栏(窗口标题栏已写 Echo)，回首页入口改为导航行「首页」；新对话是幽灵行(气泡加号图标 + 右端快捷键提示 Ctrl N / ⌘ N，快捷键已接)；列表头 = 标题「会话」+ 搜索钮，搜索是标题包含式过滤(输入即滤、回车打开首条、Esc 关闭并清过滤、无匹配有空态)；行规格取 TaskListItem 默认态——16px 状态槽(回复中转圈, 其余留空对齐) + 标题 + 右侧 12px 时间，行高 28px 外包 1px，标题右缘 24px 渐隐代替省略号；滚动区按滚动位置切上下各 24px 的边缘渐隐(ScrollFadeViewport) 并隐藏滚动条；分组/时间文案与分桶算法同 timelineDates(taskTimeline.{today…older} / 刚刚·{m}分·{h}小时·{d}天)；侧栏加宽到 ZCode 最小宽 264px。**模型设置**(ModelProviderSection)：描边圆角卡片内「224px 供应商导航 | 详情」，导航分「智谱 / 其他」两组，项 = 品牌 logo + 名称 + 状态点(使用中: 绿=就绪/黄=缺密钥, 其余灰)，当前生效的那家标「使用中」；详情是标签在上、输入在下的堆叠表单(Base URL / API Key 行右对齐「获取 API Key ↗」/ 模型列表 + 添加模型 / 思考等级)；≤768px 导航收成 56px 图标列、状态点贴图标右下角。logo 用 ZCode 同一份品牌资产(web/icons/: bigmodel.svg 原样复制, deepseek.png 去白底转透明, 深浅主题通用)，Ollama/自定义用中性图标。**换供应商防呆**：后端是单一连接(一份密钥, 留空=不修改)，从 A 换到 B 不填新密钥会让 B 拿 A 的密钥去请求——现在提示"已保存的密钥属于「A」"、占位文字改「输入 API Key」并禁用保存，直到填入密钥(Ollama 这类免密钥的不拦)；切供应商时清掉上一家敲了一半的密钥。新增契约：图标表完整性(每个 symbol 闭合、id 唯一、引用都有定义——加图标时真吞过一次齿轮的起始标签)与本地图片资产存在性
  未做(如实): 每家供应商各存一份密钥/模型已在 T46 落地; 仍未搬 ZCode 的多供应商同时启用/停用、按模型编辑思考等级、命令面板式搜索
  验收：✅ 无头 Chrome 真实渲染 + 真实鼠标事件实测(浅色/深色/390px 手机宽)：行高 28px·内距 4/4/4/10·标题起点 x=42·底部渐隐生效·悬停时时间让位删除钮；搜索过滤 6/6 匹配且保持分组、Esc 清过滤、回车打开首条、「首页」回到首页；模型页双栏 224/654、logo 全部加载、切 DeepSeek 出提示并禁用保存、填密钥后恢复、Ollama 不拦；令牌生效后零 JS 异常零控制台错误(tests/test_web_assets.py 13 项契约, 全量 311 passed)

- [x] **T46 模型页重做：每家供应商各存一份 + 预设只填密钥 + 模型切换/管理** ✅2026-11
  落地：**后端**——`LLMCfg.providers`(每家一份 base_url/api_key/models/model) + `LLMCfg.provider`(当前启用哪家)。运行时网关仍只读平铺字段：启用哪家 = 把那家的连接写到平铺字段(`activate_llm_provider`)，下次调用即走这家；`upsert` 留空保留密钥；`import_llm_provider` 把旧配置的平铺连接归档到地址对应的那家(环境变量给的密钥不落档案)；正在使用的那家不能删；嵌套密钥在 `public_dict` 脱敏，通用 PUT 带 providers 时同样留空保留。新路由 `/api/llm/settings | providers/{id} | import | activate | test | discover`(向服务商拉 `GET {地址}/models` 的实时清单)，回执带磁盘版本号。本机端点(回环地址)不再要求密钥(`config.key_required`，网关 `configured()` 同步放宽)。**前端**——`providers.js` 供应商目录：国内 11 家 + 国外 5 家 + 本地 2 家(地址、密钥申请地址、常见模型取自 ZCode 内置目录；ZCode 里走 Anthropic 协议的那几家换成各自的 OpenAI 兼容地址，逐个探测过) + 「其它 OpenAI 兼容」自定义条目；`ui/models.js` 取代旧模型区：面板铺满可用高度，左导航(分组滚动 + 底部固定「通用设置 / 向量检索」)与右详情各自滚动——整页不再被内容撑长、左栏不再是空白立柱；详情是标签在上的堆叠表单；模型表支持 点行切换 / 从服务商获取 / 添加 / 就地改 ID / 删除 / 拖动排序 / 单行测试。品牌图标由 `tools/import_provider_icons.py` 从 ZCode 仓库导入(白底图标只清与边缘连通的白，深色单色标在深色主题下垫白底)。
  实测修掉的三处(单元测试够不着)：①删除自定义条目后没吸收回执 → 版本号停在旧值 → 下一次通用保存 409；现在每个写接口的回执都过 absorb，真遇到 409(配置在别处被改过)会自动同步状态、再点一次保存即可 ②手机上设置分类条被 100% 宽的「返回工作区」挤成 0 宽(实测 clientWidth=0)，根本切不了设置分类；改为返回键独占一行、分类条占满下一行横向滑动 ③窄屏里「模型 + 提示 + 两个按钮」挤不下一行，提示被压成一字一行的竖条
  验收：✅ 后端 31 项(tests/test_llm_providers.py：留空保留 / 归档 / 启用写入运行时字段 / 拒绝不完整档案 / 本机免密钥且不带走上一家密钥 / env 锁定不被覆盖 / 脱敏不泄漏 / 落盘读回 / 接口状态码 / 拉取清单)；端到端 `node tools/e2e_models.mjs`(隔离实例 + 进程内假 OpenAI 服务 + 无头 Chrome 真实鼠标键盘事件，每步用后端接口核对) 42 项全过：旧配置归档 → 预设只填密钥 → 增删改切换 → 自定义条目添加/获取/切换/测试 → 错误密钥 → 本机免密钥 → 删除确认 → 409 恢复 → 通用设置与向量检索保存 → 深色 / 手机布局；全量 342 passed

- [x] **T47 会话行悬停弹跳修复 + 借鉴 ZCode 会话行：标题跑马灯 / 双击重命名 / 右键菜单** ✅2026-11
  根因(实测)：悬停时时间标签 `display:none` 离场、24px 的删除钮进场，20px 的行内容被撑到 24px —— 整行 28→32px，下方所有行下移 4px，标题可用宽度同时变 0.5~5px。T45 移植 ZCode 的 TaskListItem 时漏了「行高定死」。顺带查出第二个问题：`.sb-groups` 的 12px 间隔落在每一行之间(行距 42px)，而 ZCode 只有分组之间才隔开。
  落地：**修弹跳**——行卡片定死 30px(28px 行线 + 上下各 1px 透明边框，同 ZCode `h-7` + `border`)；时间与删除钮叠进同一个「尾槽」，悬停/键盘聚焦只对调 `visibility`、不进出场 —— 行高、标题宽度、下方行的位置全部不动；每个日期分组包成 `<section class="sb-group">`，行距 42→32px；触屏上删除钮常驻、尾槽改横排。**借鉴 ZCode 会话行**(packages/ui/src/project-sidebar、TaskTitleOverflowText)：① 被截断的标题悬停 1 秒后向左匀速滚动(40px/秒、单趟不少于 6 秒、趟间停 2 秒、两份标题隔 24px 首尾相接)，系统开「减少动态效果」时不滚并保留原生 tooltip ② 双击行重命名，新路由 `PATCH /api/sessions/{sid}`(空白 400、超 120 字 422、不存在 404；显式钉住 `updated_at` —— 模型上它带 onupdate，不钉住改个名就会被顶到最前) ③ 右键菜单「重命名… / 删除」，取代以前「右键直接进删除确认」。
  实测修掉的：看了截图才发现两份标题在静止时都显示(短标题的行成了「短 短」)，而断言只量几何尺寸所以全过 —— 第二份改为只在滚动时可见，并补了断言。
  有意未搬：每组「显示更多」分页、Ctrl+K 命令面板、拖拽排序(要重写 dnd-kit)。
  验收：✅ 端到端新增 `[7.5] 侧栏会话行` 一节(tools/e2e_models.mjs，27 项)：先在旧代码上跑红(`悬停不改行高(28 → 32)`)，修后 行高 30→30、标题宽度 174.98→174.98、下一行 top 560→560、鼠标停在行底边缘 48 帧只有 1 种状态、键盘聚焦同样不变；跑马灯(截断的滚、没截断的不滚、移开复位、静止时第二份不显示)、双击重命名(不动 updated_at、不置顶、聊天区标题跟着变)、右键菜单(两项、贴着指针、Esc 收起、取消不改)、删除确认 —— 全脚本 72 项全过；pytest 345 passed(新增：重命名状态码、改名不置顶、会话行的 :hover/:focus-within 规则不得含 display 且行高必须定死；触屏兜底契约从 opacity 扩到 visibility)。规划与执行分离：GLM-5.4 出规格(.zcode/plans/T47-sidebar-hover.md)、GLM-5.3-Flash 落编辑(.zcode/agents/flash-editor.md)。

- [x] **T48 提醒看得见：应用内横幅 + 右侧「提醒」页签 + 到点才提醒** ✅2026-11
  起因：用户测「过两分钟去接水 / 一分钟后提醒我接水」—— 一没弹框二没记录，只有一个待办。查库：后端 13:14:12 / 13:15:19 / 13:26:24 触发了三次、内容都生成了、全落在「Echo 提醒」会话里。两个缺口：①T43 把提醒会话从会话列表拿掉之后，界面上再没有地方显示提醒；前端只发系统通知，网页在前台时不发(`document.hidden` 才发)，桌面壳要看 Windows 通知权限/勿扰，bark 推送又是占位地址每条 400 ②到期前 30 分钟内的新待办立刻被预提醒 —— 刚说「两分钟后」，8 秒后就催「该起身去接杯水啦」。
  落地：**后端**——`GET /api/reminders`(账本按时间倒序，同一秒按写入顺序；带关联待办/日程；只收带 trigger 标记的消息，手机分享不算)；`scan_task_due` 两条规则：预提醒只给「早就排好的事」(到期时间离建出来/最近一次修改超过预提醒窗口)，刚建或刚改期的短期待办到点才提醒，刚过点说「到点了」而不是「已过期」；逾期或延后期满超过两天的事不再每天点名(账本里 7 条九、十月的旧待办每天刷一条「该处理了」)，延后期满后有新的两天点名期。**前端**——右侧面板新增「提醒」页签(历史 + 关联待办就地完成 + 未读点，首次使用把存量算已读)；提醒到达时应用内弹横幅(右上角、只放正文、最多叠三张、10 秒收起、点开直达「提醒」页签)，不再依赖系统通知；系统通知只在窗口不在前台时补发；桌面壳通知失败不再静默吞掉。
  验收：✅ pytest 349 passed(新增 4：短期待办到点才提醒 / 逾期两天后不再点名 / 延后期满恢复点名 / 提醒接口只列提醒且带关联待办；两条旧用例按新规则改写)；端到端新增 `[8.5] 提醒`(隔离实例里真实等调度器的 30 秒周期)：建一条「两分钟后」的待办 → 等一个周期没有提醒也没横幅 → 改成「就是现在」→ 到点横幅出现、正文就是提醒原文、「提醒」页签亮未读点 → 点横幅直达页签 → 记录带关联待办、未读点熄灭 → 就地点完成 → 待办变已完成；全脚本 82 项全过。规划与执行同 T47(GLM-5.4 出规格 .zcode/plans/T48-reminders-visible.md、GLM-5.3-Flash 落编辑)。
  未做(如实)：首页视图上只有横幅、没有未读点；手机底部导航没加「提醒」(已有 7 个按钮，从面板页签行进)；bark 推送要用户填真实设备 key；桌面壳的系统通知当时为何没弹没有查实(Windows 侧)，现在的横幅不依赖它。
- [x] **T49 察言观色包：密码防偷窥 + 全屏勿扰 + AI 干活演出** ✅2026-11（借鉴 KuroCat，MIT）
  落地：**壳(Rust)**——main.rs(385 行)按 KuroCat「每功能一模块」拆成 lib.rs + tray/sidecar/hit_test/caption/privacy/fullscreen/autostart/updater，main.rs 只剩薄入口(命令全部保持私有：`#[tauri::command]` 对 pub 函数会生成 `#[macro_export]` 隐藏宏，与 crate root 同名定义冲突 E0255)；`privacy.rs` 两层检测——Win32 快速路径(前台线程焦点 HWND 类名 ∈ Edit/RichEdit + ES_PASSWORD 位 + EM_GETPASSWORDCHAR，SendMessageTimeoutW 30ms 超时防卡) + UIA 兜底(GetFocusedElement.CurrentIsPassword，覆盖浏览器密码框) + 简化熔断器(UIA 单次 >80ms 按前台进程罚 15/30/60 分钟，宁漏报不拖卡)，400ms 轮询仅宠物窗可见时跑，退出 2 tick 防抖，边沿广播 `pet-privacy`；`fullscreen.rs` 2s 轮询 SHQueryUserNotificationState(D3D 独占全屏/QUNS_BUSY)，边沿广播 `pet-fullscreen`；emit_all 同时发 pet+main 双窗。**后端**——chat 路由 SSE 循环里相位变化才广播 `agent_status`(thinking/tool+工具名/idle，推模型参考 KuroCat：业务方推而非端上轮询；fire-and-forget 任务持引用防 GC；异常退出兜底广播 idle 防桌宠永远"思考中")。**前端**——pet.js：隐私态 🙈 徽标+隐藏气泡+冻结跟随/漫步(不看也不动)、全屏时气泡静默、agent_status 驱动状态 chip(「思考中…/正在用 xx…」)+素材含 typing 动作行就代打(纯视觉，永不注真键)；push.js：全屏/输密码时横幅+系统通知静音，未读点照常亮(静音的是"弹出来"不是"有消息")。架构守住了 ADR-009 的 P0 必达：静音只在呈现层，提醒照常落「Echo 提醒」会话。
  验收：✅ cargo clippy 干净 + 壳首个单测 4 项过(版本三段比较/解析失败宁可不升/NSIS 选包 `_x64-setup.exe` 整段后缀防 arm64 误匹配/digest 必须 sha256: 前缀)；pytest 362 passed(全量，新增 2：agent_status 广播序列 thinking→tool→thinking→idle、相位变化才发 + SSE→相位映射钉死会话事件不算干活)；tauri dev 冒烟：壳带新模块(托盘勾选项/自启插件/privacy/fullscreen/updater 线程)正常启动无 panic。**UI 链路(密码→🙈、F11→静默、发消息→chip)未逐项点验**——事件管线两端各有测试/冒烟覆盖，中间的 webview 事件转发是 Tauri 成熟机制，留给日常使用首验(见未做)。
  未做(如实)：🐱 精灵素材还没有 typing 动作行(等 T17 素材，chip+摇晃兜底已够看)；UIA 兜底没做 KuroCat 的多语言语义匹配和 MSAA 第三层；全屏检测没做 KuroCat 的 ~130 游戏白名单/反作弊清单(QUNS API 已覆盖 D3D 全屏场景，Echo 无键盘监听不需要护航)；mac/linux 检测路径全空(壳目前只出 Windows 包)。
- [x] **T50 自动更新：GitHub Releases 清单 + 流式 SHA-256 + NSIS 静默安装** ✅2026-11（照搬 KuroCat 自写路线，MIT）
  落地：不引 tauri-plugin-updater(免 minisign 签名体系)，`updater.rs` 自写——清单 = GitHub API `releases/latest`(ureq+rustls，UA 头必需)；选包按 `*_x64-setup.exe` 整段后缀(防 arm64 含 "x64" 子串误配)；下载逐块喂 sha2、结尾比对 GitHub 自动算的 `assets[].digest`(`sha256:<hex>`)，不符删 `.part`；MessageBoxW 两次确认(发现新版→下载校验完→关闭安装)，`CREATE_BREAKAWAY_FROM_JOB` 脱离 Job 对象跑 `installer /S` 后壳退出；启动 8s 后自动查(只发系统通知不打断) + 托盘「检查更新」；托盘菜单重建刷新勾选态。CI：tag 触发时把 tag 版本写进 tauri.conf.json(装包版本=tag，版本比较才有意义) + softprops/action-gh-release 发 NSIS 包(workflow_dispatch 只出 artifact 不发 release)。`UPDATE_REPO` 常量留空 = 更新器优雅禁用(托盘提示未配置，自动检查跳过)。
  验收：✅ 单测钉住版本比较/选包/digest 规则；更新链路手测需先填 UPDATE_REPO(见未做)。CI 链路本地无法全验，待首次 tag 触发核对 digest 字段出现。
  未做(如实)：UPDATE_REPO 已于 2026-12-11 填入 `tuxinlab/Echo`(开源准备, 历史改写提交)；下载无进度 UI(MessageBox 提示代替，KuroCat 有进度 toast)；macOS/Linux 的下载与安装路径未写(壳仅 Windows)；无代码签名(完整性只靠 SHA-256，KuroCat 同款取舍)。
- [x] **T51 参数猫双路线：参数化程序生成(默认 + AI 捏) 与 素材精灵表并存** ✅2026-12（借鉴 KuroCat 参数化宠物路线，MIT）
  落地：**参数猫 = 一份 JSON 参数 + 前端 canvas 程序化渲染**（KuroCat 2D 引擎同款；不上 three.js —— 守住 ADR-007 零构建）。后端 `src/echo/pet/design.py`：`DEFAULT_DESIGN`(小黑猫) + `normalize_design`(宽松归一：非法颜色/枚举/数值回退默认并记 warning，只有整体非对象才拒) + `merge_design`(合并式捏猫，KuroCat `patch_cat` 思想) + `load_design`(坏文本回退默认猫，桌宠永远有猫看)；`PersonaCfg` 加 `pet_design`、`pet_mode` 默认改 `"parametric"`(存量盘上的 builtin/custom 不受影响)。前端 `web/param-pet.js`(405 行)：`drawCat` 分层绘制(身体椭圆+chubbiness / 花纹 solid·tuxedo·tabby·calico·siamese / 耳朵内衬 / 异瞳 + round·slit 瞳孔 + 眨眼 / 尾巴 up·curled·fluffy / 斑点) + 7 个程序化动作(idle 呼吸眨眼 / walk·wander·run 步态相位差 / click 弹簧挥手 / typing 双爪高频代打 / drag 耷耳) + `ParamPet` RAF 循环 + `drawPreview` 缩略图 + `PET_PRESETS` 五只预设(小黑/大橘/暹罗/三花/奶牛)。`pet.js` 改 ES module + 三路分派(parametric/builtin/custom)，`hasAction`/`playAction`/`applyFacing`/`animOn` 全部双引擎兼容 —— 跟随鼠标、漫步、T49 代打、拖拽在参数猫上原生可用。设置页三选一 radio + 五预设缩略图 + 「让 AI 帮我捏」+ 恢复默认。**AI 捏全入口**：agent 工具 `design_pet`(合并式写 persona + 广播热切换) + `draft_pet_prompt`(素材路线代写五段式提示词) + MCP `echo_design_pet`(外部 AI 也能捏)；`ToolRegistry` 扩 `cfg`/`hub` 依赖(默认 None，缺失时明确报错)，`AppState` 调整 hub 先于 chat 装配。五段式提示词从前端硬编码迁到 `src/echo/pet/prompts.py` 唯一真相源，设置页改 `GET /api/pet/prompts` 拉取，与工具共用。
  验收：✅ 375 passed(新增 test_pet_design.py 12 项：颜色/枚举/圆胖度钳制/spot 截断/合并只动给过字段/坏 JSON 回退/捏猫落盘与广播/缺 hub 报错/提示词描述融入与动作过滤/prompts 端点)；ruff 干净；`test_mcp`(5 工具)、`test_web_assets`(import 图与预加载表、工具译名)、`test_push_channel`(三模式回环) 全部同步更新并通过。**浏览器实测**(隔离后端 8401 + IAB)：小黑猫渲染 17654 非透明像素/393 色、大橘 79.3% 橙色像素、暹罗深色面罩蓝眼、五预设缩略图全部出图(2282–2375 像素)、设置页三卡片显隐与 radio 状态正确、提示词从后端拉取成功；**热切换实测**：PUT config → WS `{"type":"config"}` → 桌宠重绘，橙色占比 0.4%→79.3%。design_pet 工具链冒烟：合并式(只改异瞳其余保持)、非法颜色回退并给 warning、每次变更广播 config。
  修掉的真实 bug(实测发现)：① 隐藏标签页里 `requestAnimationFrame` 完全不触发 → 首帧永远不画，桌宠窗初始 `visible:false` 会一直空白 —— 改 `start()` 同步渲染首帧 + `visibilitychange` 恢复补帧；② 设置页 `param-pet.js` import 路径错(`../` → `../../`)；③ index.html 缺 `modulepreload`。
  **使用反馈修复轮(2026-12-02，用户实测"点击切换都切换不了")**：④ `settings.js` 用了 `normalizeDesign` 却没 import —— 预设网格的绑定 IIFE 第一行就 ReferenceError，**整段中断导致预设按钮/AI 按钮/恢复默认全部没绑上**(这是"点了没反应"的根因)；⑤ 预设选中态不跟随：恢复默认后仍亮着上一只，改为统一 `syncPresetSelection()` 按当前设计重算；⑥ 操作反馈被 WS 重渲染冲掉：保存 → 后端广播 config → 设置页重渲染 → 新渲染的 `#cfg-result` 是空的，用户看到"点了没反应" —— 加 `showResult`/`restoreResult` 记住最近反馈并在重渲染后延迟补画(400ms/1200ms 覆盖广播延迟窗口)，12 秒过期；⑦ 设置页不响应 config 广播：聊天里 AI 捏猫后停在设置页看不到更新 —— `push.js` 收到 WS config 派发 `echo:config-changed` 事件，设置页订阅后重渲染当前分类(用事件而非直接 import，避免 settings ↔ push 循环依赖)。
  修复轮验收：✅ 浏览器逐项实测(隔离后端 8402)——五预设点击(状态行/选中态/反馈三者一致)、恢复默认、三模式切换(卡片显隐+落盘+提示)、内置 6 只选择(backend `crab-red` 落盘)、AI 按钮预填开场白、AI 捏猫后设置页自动同步(状态行变「AI捏的」、预设选中态清空)；375 passed + ruff 干净。排查中发现浏览器模块缓存会让旧代码继续跑，验证时需带 cache-busting 查询串。
  未做(如实)：3D/three.js(零构建红线)；素材路线全自动视频生成(需绑定视频 API，列为可选 extra)；参数猫逐字段编辑表单(预设 + AI 捏 + 手改 config 兜底)；图像 API 自动生成概念图；参数猫暂只有 cat 一个 species(design.py 的枚举位已留)。
- [x] **T52 桌宠大小可调 + 提醒按「桌宠开关」路由** ✅2026-12（缩放交互照搬 KuroCat 档位思路）
  落地：**缩放**——`PersonaCfg.pet_scale`(0.5-2.0，默认 1.0)；设置页桌宠页新增「大小」四档按钮(75/100/125/150%，非标值显示"自定义")，即点即存走 WS config 广播链；`pet_size.rs`(新模块)——`PetScale` AtomicU32 state(×100 存整数，hit_test 每 150ms 读零开销) + `set_pet_scale` 命令(钳制 0.5-2.0 → `LogicalSize` resize 窗口 → `clamp_into_monitor` 按窗口实际尺寸把位置钳回显示器，防放大后右下扩出屏——无边框窗掉出去没有 UI 手段找回，公式泛化自 pet.js 位置记忆的 104/160 保底边距)；`hit_test.rs` 三块穿透分区每轮 ×zoom(CSS zoom 后页面坐标 = 基准×zoom，三处联动单点真相在 Rust)；pet.json 刻意无 set-size 权限——窗口尺寸与穿透必须一起变，收敛 Rust 侧。`pet.js`：`loadPetConfig` 读 `pet_scale`(变化才应用，60s 轮询不反复 resize) → `document.documentElement.style.zoom` + `invoke("set_pet_scale")`；三处固定坐标修正——followTick 形象中心 230/356 与距离阈值、HIT_ZONES 右键钳位(抽 `scaledZones()`)、漫步步长/范围。**提醒路由**——`push.js` 加 `petShown` 状态：初始 `invoke("get_pet_visible")` 拉一次 + `listen("pet-visibility")` 事件驱动(托盘/右键/设置页三处开关都走 set_pet_mode→广播)；`onTrigger` 中桌宠开着 → 只弹宠物气泡，主窗横幅与系统通知不发；关着/浏览器 → 原有横幅 + 主窗隐藏时系统通知。`reminderArrived()` 未读点在任何分支都更新(静音的只是"弹出来")。
  验收：✅ cargo clippy 干净 + 6 单测过(缩放钳制边界/位置钳制四象限：右缘略出屏但左上角在屏内不动——与 pet.js 位置记忆同语义)；pytest 378 passed(roundtrip 扩展 pet_scale 落盘)；浏览器实测——pet.html 配置 1.5 后 `#pet-touch` 渲染 192px(128×1.5) zoom 生效、设置页四档初始选中态/点击落盘(0.75)/反馈文案全对；tauri dev 冒烟壳带新命令启动无 panic。桌面手测项留给用户：四档切换看穿透与跟随、开/关桌宠验证提醒只在一处弹。
  未做(如实)：桌宠开着但主窗关到托盘时系统通知不兜底(严格"开着就宠物弹"，要兜底可加开关)；滑条连续缩放(选了档位)；缩放动画过渡(直接跳变)。
  **使用反馈修复轮(2026-12-03，用户实测"设置了没反应+页面跳顶")**：⑧ 根因——桌面壳连的是用户 12/2 起的 `main.py` 旧进程(8317)，其代码无 `pet_scale` 字段，pydantic 对未知字段**静默忽略** → PUT 返回 ✓ 但字段被丢 → 桌宠窗读不到缩放值。"没反应"不是缩放只支持参数猫(实为整窗缩放，三模式通用)。**修 `apply_edit`：未知字段显式 400**("未知字段 X —— 后端可能是旧版本，请重启后端后重试")，版本漂移从假成功变为一句话指路的报错；已实测(新后端 PUT/GET 1.25 生效 + 未知字段 400)。⑨ 页面跳顶——保存大小 → config 广播 → 设置页重渲染 → `scrollTop=0` 跳回页首；改 `openSettings(cat, opts)` 支持 `keepScroll`，`echo:config-changed` 监听器传入当前滚动位置，外部变更重渲染不再乱跳(用户切分类仍回页首)。
  修复轮验收：✅ pytest 21 passed(新增未知字段 400 + 原子拒绝断言)；真实 8317 后端(重启后)实测 PUT 1.25 → GET 生效、未知字段 400、pet_scale 恢复 1.0；桌面壳前端刷新(tauri dev 文件监听自动重载)后生效。

- [x] **T53 界面中英文切换（i18n）** ✅2026-12（参考 ZCode 自研轻量方案）
  落地：**零依赖零构建 i18n**——`web/js/i18n.js`(~110 行)：`t(id, {vars})` 扁平点号 key + `{name}` 占位替换、`tn()` 单复数(英文 one/other 后缀)、`setLang()/initI18n()/onLangChange()`、`data-i18n` 系列静态标记改写、localStorage `echo-lang`(沿用连字符约定)；`web/js/locales/{zh-CN,en-US}.js` 各 **491 条**完全对等(测试钉住键集合与占位符)；`i18n-locales.js` 根表聚合(模块自持表 + spread，ZCode localeMessages.ts 同构)。设置 → 外观 → **「界面语言：中文 / English」**，切换即时生效并持久化。**覆盖**：13 个主站面板 + 桌宠页 + index.html 32 处静态标记 + 设置分区 title/desc 改 getter(避免 import 时冻结)；`dom.js` 的 TOOL_LABEL/EMOTION_LABEL 改为指向语言表 key(消费处 `toolLabel()/emotionLabel()`)，日期相对时间走 `t()`。**回复语言跟随界面**：`persona.reply_lang` + `context.py` 注入语言指令(人设另有要求时以人设为准)。**边界**(与 ZCode 一致)：不翻译日志/协议枚举/工具名标识/给模型的提示词/后端返回的错误正文——所以切英文后助手正文与提醒正文仍是中文(取决于人设)。E2E 固定 `echo-lang=zh-CN` 保护 13 处中文断言。
  验收：✅ pytest **384 passed**(新增 tests/test_i18n.py 5 项：键集对等/占位符一致/英文无漏翻/API 导出/表可解析)；ruff 干净；全量 JS 语法通过。**浏览器实测**(隔离后端)：中文→English 切换后导航(New chat/Home/Chats/Today/Reminders/To-dos/Inbox/Memories)、文档标题(Echo · Second Brain)、输入框 placeholder、聊天空态(chips/提示语)、待办分段(Today/This week/All)、设置分区标题与说明全部变英文，切回中文完整复原，刷新后语言保持。**顺手修的缺陷**：`test_web_assets` 的 import 图遍历漏掉裸 `import "x"` 副作用导入(新模块 modulepreload 断言因此失败)。
  未做(如实)：后端 26 处 HTTPException + 28 处 `{ok:false,error}` 中文、触发器正文/系统通知标题、Rust 托盘菜单 7 项(桌面壳层，属另一层)；share.html/share.js 分享页；第三方语言(ja/ru/ko，i18n.js 已留 SUPPORTED_LANGS 扩展位)；日期 `toLocaleString` 格式本地化(仍固定 zh-CN，数字/日期格式跟随可后续加)；供应商显示名(providers.js 的品牌名，通常不译)。

- [x] **T54 本机 Echo 实例发现 + 内置后端数据冲突提示** ✅2026-12
  起因：用户实测点了「内置后端」再点「自定义」后"数据都没了"。真相是桌面壳的内置后端用独立空库(`%LOCALAPPDATA%`)，而用户全部数据在源码实例的 `data/`(8317)。要连上那份数据，得自己去翻 config.yaml 抄令牌——纯折磨。
  落地：**Rust `discover.rs`(新)**——`discover_local_instances` 扫 8317-8326，TCP 400ms + `GET /api/health` 判定(200=免认证 / 401=需令牌，用候选令牌逐个试)；候选令牌来源三层：壳的 sidecar 令牌(`%LOCALAPPDATA%/<id>/echo-desktop.json`) → Roaming 的 config.yaml → 项目根 config.yaml；手写 YAML `auth.tokens` 解析(支持块状 `- x` 与行内 `[a, b]`，不引 YAML 库)；命中后顺带读 `/api/config` 拿 `storage.data_dir` 用于展示。`builtin_has_data` 判断壳自己的库是否已有数据。**前端 `setup.js`**——向导打开即后台探测，把实例渲染成"点一下就连"的卡片(有令牌/有数据的排前面，显示端口+数据目录)；`connectLocal` 在内置后端启动前先探测，发现带数据的实例则弹确认框：「连接现有实例(推荐，数据在那)」vs「启动空库」，默认建议连接。样式 `.setup-found` 卡片(绿色描边标识"这是你的数据")。
  验收：✅ `cargo test` **10 passed**(新增 4 项：YAML 块状/行内 tokens、无 tokens 段、tokens 段结束后不误读后续列表)；`cargo clippy` 干净；pytest 384 passed + i18n 键对等(9 个新 key)；桌面壳实测启动正常。**用户手测项**：向导顶部出现 8317 卡片、点击直连原始数据、内置后端前的冲突确认框。
  未做(如实)：只扫本机 127.0.0.1(不扫局域网/远程)；令牌候选只读上述三处文件，手动 `--token` 启动且未写 config 的实例会被识别为"需令牌"但填不上；不提供数据迁移向导(把源码 data/ 搬到桌面版目录)。

- [x] **T55 设置页 MCP 开关(即时生效) + 后端恢复后视图自愈** ✅2026-12
  起因(用户实测两连)：① 桌面壳先启动、后端晚几十秒才起 → 状态点绿了、WS 也连上了，会话栏/面板却停在「连不上后端」，不重新「确认连接」就一直不恢复；② MCP 出口只能手改 config.yaml(T31 当时路由在启动时决定挂不挂，必须重启)，设置里找不到开关，以为功能没做完。
  落地 **A 自愈(修复)**：`health.js` 探活"明确不通→通"的转换广播 `echo:backend-recovered`(事件解耦，`live.js→sessions.js→chat.js→health.js` 直接 import 会成环)；`live.js` 新增统一对账入口 `reconcile()` + `RECONCILE_KINDS`，回到前台/WS 重连/探活恢复三个入口共用；`push.js` 的"是否连上过"标记从 `connectWS()` 函数体内挪到模块级——原写法每次重连都重新算"首次"，而 onopen 每个 socket 只触发一次，对账分支是永远走不到的死代码；错误态提示「切到别的页面再回来可以重试」改如实(实际是等探活/重连自动对账，`setView` 并不重拉会话栏)。
  落地 **B 开关**：`"mcp"` 进 `EDITABLE_SECTIONS`(页面可编辑分区白名单, 露出 `{enabled}` 字段)；`/api/mcp` 改为常驻挂载 + handler 首行 `_require_enabled()` 运行时读 `cfg.mcp.enabled`——开关改完同一进程即时生效(关着时与没挂一样 404)；设置 → 运行状态页新增「对外开放 (MCP)」卡：开关即点即存(走 `putConfig` 带磁盘版本)、接入地址显示、鉴权时给「复制接入地址(含令牌)」按钮与令牌用法提示、免令牌时给风险提示；认回执里的 `config.mcp.enabled` 而不是只看 HTTP 200(旧后端会静默忽略 mcp 分区、假成功)。
  验收：✅ pytest **393 passed**(新增 tests/test_web_assets.py 4 项: 恢复对账/重连对账/提示如实/设置页开关走 putConfig 且认回执; tests/test_mcp.py 2 项: 不重启即生效+落盘/非法值 400)；ruff 干净；**无头 Chrome 真机复现**(隔离实例+模拟后端不可达启动) 修复前 11/16 → 修复后 **16/16**(WS 重连对账/探活恢复对账/用户实际时序不操作 28.5s 自行恢复)；**设置页真机验证** 令牌与免令牌两形态各 **13/13**(开关即时生效 404→200、写回 config.yaml、复制地址带令牌、英文界面无漏翻、旧后端假成功弹回开关并报错、关闭即时 404)。
  未做(如实)：设置页开关只管 `mcp.enabled`；`auth.tokens` 仍只认 config.yaml(安全项不进页面编辑)；探活周期 30s 决定了恢复的最长等待(~30s，可在设置页后续加"立即重试"按钮)。

- [x] **T56 设置页整理：分类归属 · 排版 · 控件统一 · 补漏 · 三页文案双语** ✅2026-12
  起因(用户反馈"排版、分类很乱")。截图+量化诊断：① 导航 6 项平铺无分组，「运行状态」里混着写操作的设置(MCP 开关/更换后端)；② 布尔项是裸 checkbox、桌宠模式是一排裸 radio、触发器类型下拉里是内部标识(`morning_brief`)；③ 双列卡片不等高留洞(状态页左 251px/右 287px)、宽卡里输入框横向拉满 ~740px；④ 手机 390px 下「提醒与推送」横向溢出 78px；⑤ 英文界面下人设/提醒/桌宠三页 81 条硬编码中文；⑥ 配置里有、界面没有：`llm.temperature`、`llm.max_history`、`ingest.allow_private`。
  落地 **分类**：导航分「设置 / 关于」两组——设置 = 外观 · 模型 · 人设与记忆 · 提醒与推送 · 桌宠 · **连接与安全**(新)；关于 = 运行状态。新增 `connSection`(后端地址/鉴权/更换后端 + 对外开放 MCP + **链接抓取内网开关**，从状态页迁入并补齐)；「运行状态」变成纯只读(零输入控件)，触发器显示类型人话而非内部名。默认落点不变。**控件**：布尔项统一纯 CSS 胶囊开关(仍是原生 checkbox，键盘/读屏语义不变)；桌宠模式改单选卡、大小改分段控件；触发器类型显示人话(value 仍是后端标识)；栅格 `align-items: stretch` 同行等高；输入/下拉/开关行统一 420px 限宽。**对话参数**：人设页新增「回复发散度」滑杆(温度 0–1，step 0.01)与「携带最近几条消息」，随该页保存按钮走 `saveConfig` 的 `llm` 分区(只提交这两个字段，提交前夹回量程)。**文案**：三页 81 条全部接入语言表(T56 块新增 137 个 key + 2 个改名，× 中英)。
  手机溢出的真因(浏览器里逐项隐藏实验，**推翻了最初"触发器行顶宽"的诊断**)：栅格项默认 `min-width:auto`，同列一张卡里的 `<select>`(固有宽度 = 最长选项文字宽)就能把整列顶到 452px，同列其余卡跟着被截断——把那一行整行隐藏，卡片仍是 452px。修法：栅格项 `min-width:0` + 行内 `<input>` 可收缩 + 放不下时换行、普通字段行的标签落到控件上一行。顺手修的既有缺陷：人设/提醒两页的「✓ 已保存」只活 3ms 就被保存自己触发的重渲染冲掉(实测 314ms 出现、317ms 消失)——接入桌宠页既有的 `restoreResult` 兜底；添加触发器后空态提示不再残留。
  验收：✅ pytest **445 passed**(全量, 含并行会话的在途测试; 本卡新增 tests/test_web_assets.py 8 项: 导航分组与状态页只读/即点即存开关认回执(含回执回调)/布尔项统一开关/排版规则(含真因)/文案全部走语言表且代码不留中文字面量(逐行 CJK 扫描)/遗漏设置已补(含步长与量程钳制)/保存确认扛得住重渲染/控件语义(a11y))；ruff 干净。**真机(无头 Chrome + 隔离实例, 真实鼠标点击) 29/29**：导航分组与顺序、状态页零输入控件、内网抓取开关即存并写回 config.yaml、MCP 在新位置 404→200→404、对话参数落盘且不冲掉同分区其它字段、触发器类型人话+标识正确、桌宠单选卡/分段控件即存、旧后端假成功弹回并报错、英文界面六分类零裸露 key。**横向溢出** 390(中)/360(英)/800/1200 四种宽度 × 7 分类全部为 0(改前 alerts 页 468>390)。**英文残留中文** 人设 15→0、提醒 24→0、桌宠 42→0(剩 14 条是预设猫名/内置宠物名/后端给视频平台的提示词，属数据)。`node tools/e2e_models.mjs` 与纯 HEAD 副本对照结果一致(两边的 409 控制台报告都来自脚本第 [7] 步故意制造的并发冲突，非本卡引入)。
  评审轮(独立评审 ×2：正确性回归 / 样式·可访问性·响应式；均无 blocker/major，意见已全部处理)：测试的 CJK 守卫从"只扫双引号串"改为逐行扫描(模板串里的中文同样会印给用户)；状态页对后端不认识的触发器 style 显示条目名(旧状态页行为)而非误标「自定义」；温度滑杆 step 0.05→0.01 + 提交前钳制(0.73 会被浏览器吸附成 0.75、1.2 会静默变 1.0——配置值与显示值不一致时保存就是悄悄改写)；max_history 提交前钳 1–200(后端无约束，负值在 SQLite 里等于不限条数)；saveSwitch 测试补钉回执回调表达式(一个"永远返回 on"的错回调能重现 T52 假成功)；开关/单选卡的键盘焦点保留全局 accent 描边(只留 --ring 淡环对比不足 1.6:1)；桌宠大小分段控件补 role=group + aria-pressed 并随点击同步(原生 radio 组换成按钮后读屏听不出当前档位)；单选卡加 JS 同步的 .sel 兜底(:has 不可用时选中不可见)；.scat-group 加 aria-hidden(role=tablist 内容模型)；删空触发器后恢复空态提示；`mcp.py` 的 404 文案与模块注释同步为新位置(一行，逻辑未动)；清理死样式 `.pet-mode-row*` 与死 key `pet.mode.parametric/builtin/custom`(× 中英)。
  未做(如实)：**浏览器推送服务端配置**(`webpush.enabled` + VAPID 密钥)需改后端 `config.py` 进可编辑白名单 + 密钥脱敏 + 生成密钥接口，当时该文件正被并行会话修改，按约定列为后续任务；`llm.vision_model` 归模型页「通用设置」(并行会话作业面)，未动；交互模型未统一(人设/提醒仍是保存按钮，其余即点即存)；`persona.name` 是死字段(后端零读取点)未加界面；开机自启刻意只在托盘；状态页 12 秒窗口内的重渲染会重放上一条提示(含旧语言，`showResult` 的既有窗口机制，轻微 UX)。**未提交**：按用户要求留在工作区，由用户决定提交时机(并行会话已提交 0700a83，当前未暂存改动均为 T56-only)。

- [x] **T62 设置页补全第二轮：壳功能进设置页 + 推送服务端配置 + 看图模型 + 通知/跟随开关** ✅2026-12
  起因(用户反馈"还是不全, 开机启动/检查更新/托盘里的设置页没有")：对账出 6 项缺口——开机自启与检查更新只在托盘(`tray.rs` 明文设计「壳的功能不入 web 能力面」)、跟随鼠标只在桌宠悬浮条/Alt+P、系统通知无处关、`vision_model` 与 `webpush.*` 配置有界面无。用户拍板：最小命令方案(页面不可传自由参数) + 四项全补。
  落地 **壳(T62)**：`lib.rs` 三个窄命令——`autostart_get() -> bool` / `autostart_set(on)`(切换后调 `tray::refresh`(改 pub(crate)) 同步托盘勾选态) / `check_update`(转发托盘同款检查)；命令只有布尔或无参，页面指定不了任何路径/地址，更新流程的下载与安装确认仍走原生对话框。**后端**：`webpush` 进 `EDITABLE_SECTIONS`、`("webpush","private_key")` 进 `SECRET_FIELDS`(私钥永不回显)；`POST /api/push/vapid/generate`——服务端生成 P-256 密钥对(与 `scripts/gen_vapid_keys.py` 同算法抽成 `generate_vapid_keys()`)、生成即启用并落盘、**只把公钥给页面**；已有密钥时拒绝(重新生成会作废全部已订阅浏览器)，返回带 `version` 并广播 `config`(与 PUT 同契约：不这样设置页的下一次保存必 409——独立评审抓到的)；`WebPushCfg.subject` 加校验(非空必须 mailto:/https://，非法值原要到投递时才炸且只落一条 warning——「推送悄悄不发了」最难查)；缺可选依赖(cryptography)时明确报「uv sync --extra webpush」而非 500。**前端**：连接页「本机」卡(开机自启开关 + 检查更新按钮，整卡 `inTauri()` 门，浏览器不渲染)；桌宠页「跟随鼠标」开关——**不双写 localStorage**，只 `emitTo("pet","pet-toggle-follow")` 让宠物窗自翻转(状态权威在宠物窗；悬浮条/Alt+P/设置页三处同一事件)，两拍重读(300/900ms)同步显示；提醒页「系统通知」开关(`echo_notify_off`，notify() 首行短路——关掉后提醒照常入库、横幅照常) + 「推送服务端」卡(enabled 即点即存走 saveSwitch 认回执 / subject 失焦即存带前端格式校验 / 生成按钮成功后同步 CFG.version)；人设页「看图模型」随保存按钮提交(留空=用主模型，显式提交空串才清得掉)。文案中英全走 `t()`。
  验收：✅ pytest **452+ passed**(test_webpush.py +3: 配置可编辑且私钥不回显/留空保留/非法值 400; 生成写入配置只回公钥且 /push/vapid 立即可用; 缺依赖降级；test_web_assets.py +3: 桌面控件全在 inTauri 门内/通知开关两侧都有/看图模型接线)；**cargo test 10 passed + clippy 零告警**(updater 加 `IN_FLIGHT` AtomicBool 在途守卫——invoke 与托盘都是即发即忘，连点会叠原生对话框且两线程并发写同一个 .part 文件打架，启动自动检查共用同一道闸；评审抓到)；ruff 干净；**真机(无头 Chrome + 隔离实例, 真实点击) 15/15 + JS 异常 0**：浏览器降级(本机卡/跟随开关不渲染)、开关即存、subject 落盘、生成→私钥落盘 43 字符而 API 响应无明文、已有密钥拒绝、看图模型保存/清空、英文零裸 key；溢出 390/920/1200 为 0。
  评审轮(独立评审 ×2：权限面与正确性 / 前端一致性 UX；无 blocker，意见全部处理)：**通知开关死代码**(push.js 读了键、设置页没有控件——只有读者没有写者，补控件并把测试补成两侧断言)；**generate 后本页必 409**(落盘改 mtime 但响应无 version 不广播——同 PUT 契约补齐)；**check_update 连点并发**(AtomicBool 守卫 + 前端 25s 禁用带「检查中」文案，替代原固定 3s)；subject 前端+后端双侧校验；serverOff 过期文案与「先生成密钥」顺序提示；跟随开关双读自愈；updateHint 措辞(UPDATE_REPO 未配置不等于"开发态没有")；清理 TDD 占位断言。
  未做(如实)：**壳侧真机交互**(点设置页开关对真实注册表/HKCU 的写、更新对话框链)需重建桌面壳后用户手测——UPDATE_REPO 已填(2026-12-11)，检查更新走真实 Releases 仓库；`autostart::is_enabled` 的 `unwrap_or(false)` 保留(T22 既有设计，托盘勾选态同源，改 Result 会让两处调用点变啰嗦而收益趋零)；web push 兜底通知不经 notify() 开关(hint 已说明，全静音走主动性等级 0)；vision_model 仍是自由文本输入(模型列表归模型页供应商档案)。**提交隔离**：config.py 与 settings.js 与并行会话(T57-T60 已提交；工作树另有其未提交的 config 校验器改动)同文件不同块——config.py 按块摘取仅含本卡的 3 处(白名单/脱敏/subject 校验)，其配套测试文件不入本提交。

- [x] **T63 设置页分类再梳理：按功能作用归位 + 「通知与推送」拆分** ✅2026-12
  起因(用户反馈)：①「看图模型也是模型，应该放模型页」——T62 把它放在了人设页(当时的取舍是避开并行会话的模型页作业面)，归属确实不对；②「对话参数在人设里也不合理」——发散度/历史条数是**模型调用行为**不是人设；③分类还可以拆细，参考开源软件按功能作用归类。
  落地：**「提醒与推送」拆成两个分类**——「提醒与主动性」(触发器 + 打扰预算，强耦合：触发器产生主动消息，预算门决定送达) / 「通知与推送」(系统通知 + 推送转发 ntfy/Bark + 浏览器离线推送 + 推送服务端，全是「消息怎么到达你」)；设置组 6→7 项。**模型 → 通用设置**收编三样模型调用行为：温度滑杆(step 0.01 + 提交前夹回量程)、携带历史条数、看图模型(input + datalist 列当前供应商已存模型，留空=用主模型)——与思考档位同卡，随该页保存按钮经 `putGlobal` 五字段提交；`/api/llm/settings` 补回显三字段(初值来源)。**运行状态**的版本号旁加「检查更新」入口(桌面端，复用 T62 的壳命令，浏览器不渲染)。人设页保存回归 `persona+memory` 两分区。
  验收：✅ pytest **505 passed**(test_web_assets 契约更新：8 分类顺序/对话参数与看图模型不在人设页且在模型页/通用设置五字段提交+量程钳制/后端回显/状态页检查更新入口)；ruff 干净；**真机(无头 Chrome + 隔离实例, 真实点击) 17/17 + JS 异常 0**：导航两组 8 项、人设页无对话参数控件、通用设置初值回显(温度 0.50/历史 15/看图空)+datalist 列当前供应商模型+保存五字段落盘且思考档位共存、提醒与主动性页无推送卡、通知与推送页四卡齐(转发选 Bark 未填 key 被后端 400 拒——55b5571 的校验正确工作，填 key 后保存落盘)、状态页检查更新入口浏览器端不渲染、英文分类名更新且 8 分类零裸 key；溢出 390/920/1200 为 0。
  备注：本次动了 models.js(T57 并行会话的文件，其作业面已收尾、工作区当时干净)；`settings.alerts.title` 改名「提醒与主动性」(id 不变，无持久化影响)。

- [x] **T58 向量缺失自动回填（启动巡检自愈）** ✅2026-12
  起因：启动巡检(T39 向量指纹)只迁移「有向量但指纹不符」的行——中途才配置 embedding 的用户，关键词时期写入的记忆没有向量，运行时永不回填，唯一出路是 `scripts/reembed.py`；普通用户不会去跑脚本，历史记忆就一直缺席语义召回。
  落地：`MemoryEngine` 新增 `backfill_missing`(默认开) ＋ `_embed_todo()` 统一两处巡检查询条件——开启时把「向量为空」的现行记忆也纳入待处理；空白内容不进队列(没有语义可补；trim 显式列全空白字符——SQLite `trim()` 默认只去 ASCII 空格，须显式列全含 NBSP/窄 NBSP)。mem0 后端的目录账本按设计不存向量，构造时关掉回填(否则 mem0 模式每条记忆要打两次 embedding)；不回填分支原样保留 `embedding IS NOT NULL`——没有向量的行 `embedding_model` 必为空，去掉它会被「指纹不符」误命中(这个错被目录层守卫测试抓到过)。`reembed_mismatched` 重写为「快照 → 会话外 embed → 条件写回」，三道防线(对抗评审发现的三类问题)：**updated_at 显式钉住原值**(补向量是维护不是活跃度——stale/trends/时近性半衰期都读它，刷成现在会把旧记忆伪装成新话题；会话重命名同款先例)、**WHERE content 未被并发改过才写**(批次等 embedding 的几秒里 update_content 提交的新内容+新向量不被旧向量盖掉)、**返回条数与输入不符即告警停机**(按位 zip 会错配、fixed 虚报、空清单无限重选；某行被端点永久拒绝时每次启动停在同一批且告警可见，不虚报进度)。向量缓存加「已加载」标记(三处协作，缺一不可，独立评审两轮抓全)：`__init__` 初值 **False**(进程启动时缓存同样未加载——重启后首次写入先于首次检索时，半空索引不能被当完整索引，库里既有向量行不能丢)；`bump()` 置 False(回填 bump 后的并发写入不进半空缓存)；`_vectors()` 全量重载完成置回 True(漏了这步，第一次 bump 之后标记永远是 False——增量维护永久失效，退化成每次检索全量重载 O(N)/次；这个回归在评审中真实发生过并用变异验证钉死)。`/api/memories/embedding_status` 的 `mismatch` 语义扩展为「缺失或指纹不符」(字段名不变)；巡检日志改「补齐」措辞，完成/未完成按**重查后的剩余待处理数**判定(等待 embedding 期间并发写入可能已补上部分行，固定比 `fixed<n` 会假告警)。顺手修 `scripts/reembed.py`：写回漏 `embedding_model` 指纹(T39 起就有的 bug，跑完仍被判待重嵌白做一遍)＋ `updated_at` 同款钉住。
  验收：✅ pytest **406 passed**(已提交代码干净副本上 393 → +13：tests/test_memory.py 12 项——补齐后回到向量召回(查询与记忆无字面相交，只走向量路) / 已失效·已忘记的记忆不动 / 空白不进队列 / 端点失败不写半截向量且可续跑 / updated_at 钉住 / 并发改内容不被旧向量覆盖 / 返回条数不符即停 / bump 后并发写入不产生残缺缓存 / **bump 重载后增量维护恢复** / **重启后先写后查不丢既有向量行** / +既有增量维护契约测试的预热更新；tests/test_mem0_backend.py 1 项目录层不回填；tests/test_mcp.py 1 项属 T59)；两条缓存回归均做过变异验证(拆掉对应修复行→测试红→恢复绿)；ruff 干净；**实进程验证**(隔离实例 ＋ 假 OpenAI 兼容 embedding 端点，走真实 lifespan 链路) **16/16**：未配向量时零调用 → 配好后重启，日志「检测到 3 条现行记忆的向量缺失…」「记忆补齐完成: 3 条」、库内行带上向量与指纹、空白记忆仍无向量、经 MCP recall 可召回 → 再重启幂等、零新增调用。
  未做(如实)：只在启动时巡检(运行期间端点恢复不会自动续跑，Ollama 晚于 Echo 启动要等下次重启)；已失效的历史记忆不回填(与向量缓存「只取现行有效」同规；带现行指纹的失效行仍可走历史向量扫描答「我以前是不是」)；mem0 模式目录层不回填；被端点永久拒绝的行不做逐条隔离(停在同一批，告警可见，需人工处理)；空白但带旧指纹向量的行换模型后不再重嵌(空白过滤对 stale 分支同样生效，无害)；每批提交广播一次 change{memories}，上千行回填会让前端跟着刷几十次；关机时不取消巡检任务(中途退出的表现未实测)；`remember` 工具不校验空内容(空白记忆能写进库，属独立的数据质量卡)；全量重载与 bump 并发仍有窄窗口(重载读库期间落盘的写入要等下次重载，代数计数器可彻底关掉，属可选优化)。

- [x] **T59 MCP 能力补全：画像 / 趋势 / 桌宠提示词对外暴露** ✅2026-12
  起因：外部 agent 经 MCP 只有 `echo_recall` 一个读记忆的工具(按话题检索)，而 Echo 自家模型每轮吃的是"画像常驻注入 + 固定检索"——**外部 agent 没有注入管线，画像与趋势没有工具就永远看不见**；`trends`(registry 已有)与 `draft_pet_prompt`(T51 只暴露了 design_pet 配套的写提示词没暴露)也缺席。
  落地：`ToolRegistry` 新增 `profiles` 工具(列全部 kind=profile 沉淀，带 id[:8]/kind/content/importance/status 可信度标记；不经检索，delegate `memory.profiles()` 两后端都实现)；MCP 出口 `_TOOLS`/`_MCP_TO_REGISTRY` 补 `echo_trends`/`echo_profiles`/`echo_draft_pet_prompt` 三项映射(与聊天内智能体同一套实现，mcp.py 既有约定)；工具描述给外部模型引导(何时用画像 vs recall)。刻意不做(留待单独卡片确认)：会话历史/提醒箱/今日计划的暴露(涉及会话粒度、分页与敏感面设计)。
  验收：✅ pytest(tests/test_mcp.py：tools/list 13 项契约更新 + 新增 画像/趋势/提示词三件套往返——profile 直列不经检索、trends 只含 fact/intention、draft_pet_prompt 缺省给全四动作) 13 passed 全文件；主工作区 ruff 干净；干净副本(HEAD+T58+T59)全量 **403 passed**。
  未做(如实)：`echo_profiles` 无分页/过滤参数(画像量级小，`memory.profiles()` 上限 30)；会话历史等大面未暴露。

- [x] **T60 MCP 能力补全 II：记忆数据面（浏览 + 生命周期动作）** ✅2026-12
  起因：用户拍板「后端是核心，桌面/浏览器/MCP 三壳等权」——外部 agent 经 MCP 只能检索记忆(echo_recall/echo_profiles)，**浏览过滤与生命周期动作(审计页 ✓?✎、意图生命周期 T34)只有 UI 能做**；会话历史明确不暴露(用户排除)。
  落地：先落 ToolRegistry 再映射 MCP(与聊天内同一套实现的既有约定，Echo 自家模型同步受益——"把那条放下""那条记对了"现在有工具可用)。`list_memories`(kind/status/q/limit/include_expired 过滤，delegate `memory.recent()`，status 白名单与 engine.update_meta 同款) ＋ `memory_action`(confirm/unsure/shelve/revive/edit 五动作，by_ref 解析 8 位短 id，shelve 返回"第 N 次放下/已自动搁置"、revive 返回 mention_count；edit 经 `getattr(memory, "_emb")` 重嵌——local 引擎补向量，mem0 后端无 _emb、语义侧由 mem0.update 自行处理，避免改内容留旧向量的坑)。
  验收：✅ pytest(tests/test_mcp.py：tools/list 15 项契约 + 新增 浏览/生命周期往返——kind 过滤只给画像、q 子串、确认翻 confirmed、连续放下 2 次自动 shelved、复活回 confirmed 且 mention_count≥2、edit 后按新内容可检索、未知动作与不存在 id 走工具层 ok=False) 14 passed 全文件；i18n 键对等；工具标签契约(test_every_agent_tool_has_a_ui_label)通过；ruff 干净；干净副本全量见 T58 卡(403 + 本卡 1 = 404 passed)。
  未做(如实)：会话历史/提醒箱不暴露(用户拍板)；echo_today 聚合不做(组合视图，部件已可单独取)；plan_today 不做(LLM 重能力，外部 agent 自会规划)；碎片投递(attachments 管线)属另一张卡；edit 的 include_expired 行不走 by_ref 之外的存在性校验(停用行仍可动作，与审计页一致)。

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
  落地：手写 JSON-RPC 2.0（MCP Streamable HTTP 的最小合规实现：POST 请求/响应 + 通知 202，无状态不建 SSE 流，零新依赖，弃 FastMCP 挂载）；`config.mcp.enabled`（默认关；开关在 T55 补进了设置页与页面可编辑白名单，handler 运行时读配置，改完即时生效，不必重启）开启后挂 `/api/mcp`；鉴权白拿——挂在 /api 路由树内复用 require_auth（Bearer 头或 ?token=）；4 个工具 `echo_remember/echo_recall/echo_tasks/echo_create_task`（echo_ 前缀防与宿主客户端其它 MCP 工具撞名，内部映射到 agent.tools.ToolRegistry——与聊天智能体同一套实现，外部 AI 与 Echo 对话共享同一记忆/待办库）；initialize 协商 protocolVersion（客户端声明在支持集则沿用，否则回落 2024-11-05，不随客户端漂移；GET 返回 405 带 Allow: POST）；tools/call 故障按 MCP 约定以 isError 返回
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
- [x] **T22 开机自启** ✅2026-11：tauri-plugin-autostart(Rust 侧 autolaunch 直调，不下放 JS 能力) + 托盘 CheckMenuItem「开机自启」，勾选态实时回读 `is_enabled`(用户在系统层面改掉注册表后菜单照样是对的)，切换后重建托盘菜单刷新勾选
  验收：✅ cargo clippy/test 通过；tauri dev 冒烟——壳带新托盘/插件正常启动、注册表默认无 Echo 项(不勾不写)。托盘点击→注册表写入的实际链路是官方插件的成熟路径，未逐项点验(见未做)
- [x] **T23 桌面安装包 CI** ✅2026-09：`.github/workflows/desktop.yml`——workflow_dispatch + `v*` tag 触发，windows-latest 上 `npm ci + tauri build`(bundle.targets=nsis)，Swatinem/rust-cache 加速 Rust 编译，安装包上传 artifact(echo-desktop-windows)；扩 mac/linux 时加 matrix 与对应 bundle 目标即可

## V1.0 虚拟形象（情绪价值）

- [ ] **T16 Live2D 形象**：pixi-live2d-display + 情绪事件驱动表情（SSE `emotion` 事件协议已就绪）；参考 [Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber) 前端
- [ ] **T17 形象真动画（管线已通，缺你的素材）**：`tools/make_pet_sheet.py` 已实现 视频→抽帧→rembg/色键抠透明→对齐→spritesheet+pet.json；桌宠运行时已支持 idle/click/drag 状态机。剩余动作素材用豆包/即梦按 README 提示词生成即可
- [ ] **T18 人格系统**：persona 配置拆分为 人设/口癖/称呼/梗百科，随记忆沉淀用户专属梗；文件化约定可参考 OpenClaw 的 SOUL.md/IDENTITY.md 社区模式（已核验：该约定出自 openclaw/openclaw 工作区，非 Hermes）
- [x] **T24 桌宠增强**：拖拽移动位置并记住、点击穿透(仅形象区域可点)、消息免打扰时段、双击桌宠快速记待办
- [x] **T25 双宠物模式（已完成）**：① 内置宠物默认模式——打包 6 只 [vscode-pets](https://github.com/tonybaloney/vscode-pets)(MIT) 像素宠物（`tools/build_builtin_pets.py` → `web/pets/`，动作 GIF→多行精灵表），设置页点选即切、WS 热切换；② 我的专属——按动作上传视频自动合并（idle/walk/click 各一段，`process_multi` 跨动作联合对齐，idle 必选防半成品，DELETE 单删/全清），设置页内置三动作五段式图生视频提示词。桌面端新增 🐾 跟随鼠标（窗口向光标挪动，走/跑动作切换+朝向翻转，Rust `get_cursor_pos` 命令）；顺手修复 pet.js 未定义的 spriteClickReact/spriteDragReact、操作条无显示逻辑、app.js 重复 onchange 三处重构遗留问题
- [ ] **T26 内置宠物扩展（可选）**：接入 Shimeji 式自主行为（随机溜达/爬窗沿/睡觉）、多只同屏、vscode-pets 其余物种（龟/猴/蜗牛/蛇等）
