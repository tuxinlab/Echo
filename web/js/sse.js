/* SSE 解析: 把 fetch 的流式响应拆成事件对象. */
export async function readSSE(resp, onEvent) {
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = "";

  const emit = (chunk) => {
    const line = chunk.split("\n").find(l => l.startsWith("data: "));
    if (!line) return;
    let ev;
    // 一帧坏 JSON 不该让整条流作废: 以前它一路抛到 chat.js 的 catch,
    // 于是已经吐出来的半段回复后面凭空多出 "[发送失败]"。跳过这一帧, 后面的照常。
    try { ev = JSON.parse(line.slice(6)); } catch { return; }
    onEvent(ev);
  };

  const drain = (final) => {
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i);
      buf = buf.slice(i + 2);
      emit(chunk);
    }
    if (final && buf.trim()) { const rest = buf; buf = ""; emit(rest); }
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      drain(false);
    }
    buf += dec.decode();   // 收尾: 最后一个汉字可能被切在字节边界上, 不冲出来就丢了
    drain(true);
  } finally {
    reader.releaseLock();
  }
}
