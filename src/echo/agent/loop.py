"""AgentLoop: 模型流式调用 + 工具调用循环.

参考 OpenAI Agents SDK 的 Runner 语义: AgentLoop 只负责"调模型→执行工具→回填→再调模型"
的循环与事件产出, 不感知持久化/HTTP/SSE —— 上层拿到的是纯事件流:
  {"type":"delta","text":...}                       原样透传的文本增量
  {"type":"tool","name":...,"result":...}           一次工具执行(一轮可多个)
  {"type":"final","content":...,"used_tools":...}   循环结束(含流中断时的部分文本)
异常向上抛出, 由调用方决定兜底行为。
"""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator

log = logging.getLogger("echo.agent")

MAX_TOOL_ROUNDS = 4


class AgentLoop:
    def __init__(self, gateway, tools, max_rounds: int = MAX_TOOL_ROUNDS):
        self.gw = gateway
        self.tools = tools
        self.max_rounds = max_rounds

    async def run(self, messages: list[dict], model: str | None = None,
                  message_id: str | None = None,
                  provider: str | None = None,
                  thinking: str | None = None) -> AsyncIterator[dict]:
        """messages 会被原地追加(assistant/tool 轮次), 调用方事后可复用完整 transcript.
        message_id: 本轮用户消息 id, 原样交给工具做来源回链(本类不感知它的含义).
        provider/thinking: 会话级选择(空 = 全局默认); 工具循环的每一轮都带上它们,
        否则第 2 轮起会静默换回默认家/默认档。"""
        full_content = ""
        used_tools = False
        for _round in range(self.max_rounds):
            round_text = ""
            end_ev: dict | None = None
            async for ev in self.gw.astream(messages, tools=self.tools.defs, model=model,
                                            provider=provider, thinking=thinking):
                if ev["type"] == "delta":
                    round_text += ev["text"]
                    yield ev
                elif ev["type"] == "end":
                    end_ev = ev
            if end_ev is None:
                # 流中途失败/取消: 保留本轮已流出的部分文本
                full_content = _merge(full_content, round_text)
                break
            text = end_ev["content"] or round_text
            full_content = _merge(full_content, text)
            round_text = ""  # 本轮文本已并入 full_content, 防异常兜底时重复
            calls = end_ev["tool_calls"]
            if not calls:
                break
            used_tools = True
            messages.append({"role": "assistant", "content": end_ev["content"] or None, "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": c["args"]}}
                for c in calls]})
            for c in calls:
                try:
                    args = json.loads(c["args"]) if c["args"].strip() else {}
                except json.JSONDecodeError:
                    args, result = {}, {"ok": False, "error": "参数解析失败"}
                else:
                    try:
                        result = await self.tools.execute(c["name"], args, message_id)
                    except Exception as e:  # noqa: BLE001
                        # 工具炸了不能炸整条聊天流: 把错误回填给模型, 让它继续或向用户解释
                        log.warning("工具 %s 执行失败: %s", c["name"], e, exc_info=e)
                        result = {"ok": False, "error": f"工具执行失败: {e}"[:200]}
                yield {"type": "tool", "name": c["name"], "result": result}
                messages.append({"role": "tool", "tool_call_id": c["id"],
                                 "content": json.dumps(result, ensure_ascii=False)})
            model = None  # 后续轮次用主模型
        yield {"type": "final", "content": full_content, "used_tools": used_tools}


def _merge(acc: str, text: str) -> str:
    if acc and text:
        return acc + "\n" + text
    return acc + text
