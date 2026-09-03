# Echo · 任务卡

> 面向"主要自己写"的开发节奏：每张卡独立可做、有入口文件和验收标准。
> 1.0 重构已完成(2026-09)：src/echo 分层(api/services/agent/memory/llm/db)、uv 工具链、mem0 双后端、前端 ES 模块化。
> 现行架构文档 docs/architecture.md，决策记录 docs/adr.md。
> 旧入口 echo/api.py → src/echo/api/routes/*，echo/chat.py → src/echo/services/chat.py + agent/*。

## V0.4 待办与计划（需求核心："帮我规划工作和生活"）

- [ ] **T1 待办日/周视图**
  入口：`web/js/ui/tasks.js refreshTasks()` + 新增 `GET /api/tasks?view=day|week`（src/echo/api/routes/tasks.py）
  内容：右侧面板加"今天 / 本周 / 全部"三个视图；今天=due 今日或逾期，本周=未来 7 天；逾期红、今日黄、无时间灰
  验收：建 3 条不同时间待办，三视图分组正确；手机宽度(<960px)右栏可展开（顺带修 T9）

- [ ] **T2 每日计划生成**
  入口：`src/echo/services/triggers.py` 加 `daily_plan` 触发风格 + `web` 待办面板"生成今日计划"按钮
  内容：把当天待办+近期记忆喂给 LLM，产出"今日三件事"排序建议写回待办 priority 字段（db 已有 1高/2中/3低）
  验收：点按钮后待办按建议排序并有优先级标记；无待办时给出友好提示

- [ ] **T3 延后策略**
  入口：`src/echo/agent/tools.py` update_task 工具 + `web/js/ui/tasks.js` 待办卡
  内容：延后选项从固定 1 天扩展为 明天/3天/下周一/自定义；连续延后 ≥3 次的待办在早报里被点名提醒
  验收：对话说"这件事推迟到下周一"能正确落库；Task 表可加 `snooze_count` 列（顺带做 T8 迁移）

## V0.5 主动性完善（"太监主动来找皇上下棋"）

- [ ] **T4 待办到期推送**
  入口：`src/echo/services/triggers.py`（触发器循环内加到期扫描）
  内容：每 30s 扫 due_at 临近(提前 30min)/逾期的 open 待办，经 LLM 生成一句人话，`hub.broadcast({"type":"task_due",...})` 推到所有客户端 + 可选 ntfy 转发；同一条待办当天只推一次（参照 triggers_state.json 机制）
  验收：建一条 5 分钟后到期的待办，桌面端弹原生通知；重启服务不重复推
  备注：web 端 `onTrigger()` 同款处理即可，事件协议已预留 `task_due`

- [ ] **T5 久违话题召回**
  入口：`src/echo/memory/engine.py` 新增 `stale(k_days)` 检索 + triggers 每日风格
  内容：早报上下文里附"超过 N 天未被提及的活跃记忆 top3"，让模型自然带一句"你之前提过…后来怎么样了"
  验收：人工造一条 30 天前的记忆，早报文本中出现对该记忆的回访

## V0.6 碎片投递（"截图丢给它，别再忘了"）

- [ ] **T6 手机投递通道（PWA 分享目标）**
  入口：`web/` 加 `manifest.json` + `share_target` 声明 + `web/share.html` 处理页
  内容：手机浏览器"分享→Echo"直接把图片/文字发进投递箱（POST /api/attachments + /api/chat）
  验收：Android Chrome / iOS Safari 分享一张截图 → 落入"Echo 提醒"会话并生成待办
- [ ] **T7 碎片投递箱视图**：web 加第 4 个 Tab，列表展示所有 episode 记忆 + 转待办/丢弃按钮

## V0.7 手机 App

- [ ] **T19 手机壳选型与骨架**：uni-app 或 Flutter 包同一套页面逻辑（后端地址+WS+SSE 已是载体无关协议）；或 Tauri v2 mobile（iOS/Android 支持已 GA，可最大限度复用 Rust 壳经验）
  验收：手机上填后端地址 → 聊天/待办/通知全通

## 工程债（顺手做，随时插队）

- [x] **T8 schema 迁移机制** ✅1.0：`src/echo/db/migrations.py`（PRAGMA user_version + 顺序幂等迁移，未引 alembic）
- [ ] **T9 手机端右栏**：<960px 隐藏右栏导致待办/记忆/设置全不可用；改底部 Tab 切换
- [ ] **T10 历史附件回显**：前端历史消息忽略 m.attachments；messages 接口已返回，前端补 `<img src="{backend}/api/files/{id}">`
- [ ] **T11 Markdown 渲染**：助手回复目前纯文本；引入 marked + DOMPurify（或 esc 后有限渲染）
- [x] **T12 update_task 入参校验** ✅1.0(TaskPatch Pydantic body, api/routes/tasks.py)
- [ ] **T13 _merge_one 优化**：similar() 已 embed 过查询文本，_emb 再调一次（双倍 embedding 费用）；LLM 返回 target_id 需校验在候选集内
- [x] **T14 FTS 长查询召回** ✅1.0(短查询 AND / 长查询 OR+rank, memory/text.py)
- [ ] **T20 配置编辑增强**：custom 触发器的 prompt 字段无编辑入口；push provider 切换时显隐对应字段
- [ ] **T21 Web Push 离线推送**：所有客户端都不在线时的兜底（VAPID + service worker），后端 ws.py 广播时同时投递
- [ ] **T22 开机自启**：Tauri autostart 插件 + 托盘菜单开关
- [ ] **T23 桌面安装包 CI**：`npm run build` 已产出 NSIS 安装包；加 GitHub Actions 或本地脚本一键出包

## V1.0 虚拟形象（情绪价值）

- [ ] **T16 Live2D 形象**：pixi-live2d-display + 情绪事件驱动表情（SSE `emotion` 事件协议已就绪）；参考 [Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber) 前端
- [ ] **T17 形象真动画（管线已通，缺你的素材）**：`tools/make_pet_sheet.py` 已实现 视频→抽帧→rembg/色键抠透明→对齐→spritesheet+pet.json；桌宠运行时已支持 idle/click/drag 状态机。剩余动作素材用豆包/即梦按 README 提示词生成即可
- [ ] **T18 人格系统**：persona 配置拆分为 人设/口癖/称呼/梗百科，随记忆沉淀用户专属梗
- [x] **T24 桌宠增强**：拖拽移动位置并记住、点击穿透(仅形象区域可点)、消息免打扰时段、双击桌宠快速记待办
- [x] **T25 双宠物模式（已完成）**：① 内置宠物默认模式——打包 6 只 [vscode-pets](https://github.com/tonybaloney/vscode-pets)(MIT) 像素宠物（`tools/build_builtin_pets.py` → `web/pets/`，动作 GIF→多行精灵表），设置页点选即切、WS 热切换；② 我的专属——AI 图生视频管线照旧。桌面端新增 🐾 跟随鼠标（窗口向光标挪动，走/跑动作切换+朝向翻转，Rust `get_cursor_pos` 命令）；顺手修复 pet.js 未定义的 spriteClickReact/spriteDragReact、操作条无显示逻辑、app.js 重复 onchange 三处重构遗留问题
- [ ] **T26 内置宠物扩展（可选）**：接入 Shimeji 式自主行为（随机溜达/爬窗沿/睡觉）、多只同屏、vscode-pets 其余物种（龟/猴/蜗牛/蛇等）
