/* 全局状态: 唯一可变状态容器, 其余模块只读引用或经函数修改. */
export const INBOX_TITLE = "Echo 提醒";

export const state = {
  backend: localStorage.getItem("echo_backend"),  // null=未配置, ""=同源
  token: localStorage.getItem("echo_token") || "",
  sessionId: null,
  sessions: [],
  attachments: [],   // {id, name, mime, localUrl}
  sending: false,
  // 新会话还没落库时的模型选择(首条消息带走); 有 sessionId 后以会话记录为准
  pickProvider: "",
  pickModel: "",
  pickThinking: "",
  ws: null,
  wsBackoff: 1000,
  wsTimer: 0,          // 重连定时器要能被取消, 否则多次触发会叠成风暴
};

export const inTauri = () => !!(window.__TAURI_INTERNALS__ || window.__TAURI__);
