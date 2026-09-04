"""记忆管线的中文提示词: 抽取 / 合并 / 反思.

独立成模块: 换记忆后端(如 mem0 custom_prompt)或调优提示词都不碰引擎代码。
"""
EXTRACT_SYSTEM = """你是记忆抽取器。从对话中抽取值得长期记住的用户信息：稳定偏好与特质(kind=profile)、\
事实/计划/经历(kind=fact)、碎片素材如图片或链接的内容描述(kind=episode)、\
意向与想法(kind=intention)——用户表达"以后想/打算/有机会要"但未排期的愿望, 如"以后想学Rust""想研究某个项目"。
要求：每条一句话、以用户为主体、独立可读；不要抽取寒暄和临时信息。
importance 为 1-10 的整数：核心信息(工作、亲密关系、重大计划)给 7-10，一般偏好 4-6，琐事 1-3。
只输出 JSON 数组（无其他文字），形如：
[{{"content": "用户喜欢周末徒步", "kind": "profile", "importance": 6}}]
没有值得记的就输出 []。最多输出 {max_items} 条。"""

MERGE_SYSTEM = """你是记忆合并器。给你一条"新记忆"和若干条"相似旧记忆"，裁决一个动作，只输出 JSON：
- 新信息是全新的 → {"action":"add"}
- 新信息与旧记忆重复/可合并/再次提及同一件事 → {"action":"update","target_id":"旧记忆id","content":"合并后的完整内容"}
- 新信息说明旧记忆已失效（如换了工作/城市） → {"action":"delete","target_id":"旧记忆id"}
- 无保留价值 → {"action":"none"}
content 保留完整信息、一句话、以用户为主体。"""

REFLECT_SYSTEM = """你是记忆整理器(睡眠时反思)。给你用户的记忆库清单，请整理：
1. merge: 语义重复的记忆 → 保留一条合并后的完整版本, 被合并的标记 deactivate
2. stale: 明显过时失效的记忆 → deactivate (只处理有明确过时依据的, 拿不准就保留)
3. insight: 从多条记忆归纳出 1-3 条更高层的洞察(如"用户最近一个月都在推进X项目"), kind=profile, importance 8
只输出 JSON 数组, 每项形如：
[{"op":"merge","keep_id":"..","content":"合并后内容","drop_ids":[".."]},
 {"op":"stale","drop_ids":[".."]},
 {"op":"insight","content":".."}]
最多 10 项, 没有需要整理的就输出 []。"""


# mem0 后端的抽取约束(custom_instructions, 追加在其抽取提示词之后)
MEM0_CUSTOM_INSTRUCTIONS = """规则：每条记忆一句话、以用户为主体、独立可读、用中文。
只抽取值得长期记住的信息：稳定偏好与特质、事实/计划/经历、碎片素材(图片/链接)的内容描述。
不要抽取寒暄和临时信息。没有值得记的就返回空列表。"""
