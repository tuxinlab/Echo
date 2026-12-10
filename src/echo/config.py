"""配置加载: YAML + 环境变量覆盖 + 页面可编辑(API 持久化)."""
from __future__ import annotations

import copy
import os
import re
import sys
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, Field, PrivateAttr, field_validator

from .fsio import atomic_write_text

# 本机端点(Ollama / LM Studio 等)不校验密钥; 其余地址都要
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0", "host.docker.internal"}


def key_required(base_url: str) -> bool:
    """这个接口地址是否需要 API Key(本机端点不需要). 解析不出主机名时按"需要"处理."""
    try:
        host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return True
    return host not in _LOOPBACK_HOSTS


class ServerCfg(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8317


class StorageCfg(BaseModel):
    data_dir: str = "data"


class LLMProviderCfg(BaseModel):
    """一家供应商自己保存的连接(设置页「模型」左导航的一项).

    网关运行时只读 LLMCfg 的平铺字段; 这里的档案是"各家各存一份"的底账 ——
    启用某一家 = 把它的连接写到平铺字段(见 Config.activate_llm_provider)。"""
    base_url: str = ""
    api_key: str = ""
    name: str = ""                               # 自定义供应商的显示名(预设用目录里的名字)
    models: list[str] = Field(default_factory=list)   # 保存的模型, 顺序即展示顺序
    model: str = ""                              # 在这家之下选用的模型

    def check_base_url(self) -> None:
        """空 = 还没填(允许, 保存流程另有提示); 非空必须是 http(s):// 开头.

        填 "api.openai.com" 或 "abc" 也能存进去, 直到真发请求才报"连不上" ——
        用户看不出是地址格式的问题.
        只在保存时调(upsert_llm_provider), 不在加载时: 历史配置可能有手改的值,
        加载时拒绝会让用户升级后连后端都起不来."""
        v = (self.base_url or "").strip()
        if v and not v.lower().startswith(("http://", "https://")):
            raise ValueError("接口地址要以 http:// 或 https:// 开头(含版本段, 如 /v1)")


class LLMCfg(BaseModel):
    # ↓ 运行时字段: 网关只读这三个, 值 = 当前启用的那家供应商的连接
    base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    api_key: str = ""
    model: str = "glm-4.6"
    vision_model: str = ""
    # 范围与设置页滑杆对齐(前端只提示, 后端兜底)
    temperature: float = Field(default=0.7, ge=0, le=1)
    max_history: int = Field(default=20, ge=1, le=200)
    # 旧版的扁平模型列表(每家各存一份之前); 新版档案落在 providers, 这里只为兼容旧配置保留
    saved_models: list[str] = Field(default_factory=list)
    # 思考型模型(GLM-5.3+ 强制思考)的等级: low/high/max; 留空=不发该参数(DeepSeek/Ollama)
    # 思考型模型的档位: 各家叫法不同, 故不硬枚举; 但钳长度防止异常值被原样发给端点.
    # 空/off 系 = 不发该参数(见 llm/thinking.normalize); 认不出的值网关会降级重发.
    thinking: str = Field(default="low", max_length=16)           # 主对话
    utility_thinking: str = Field(default="low", max_length=16)   # 内部调用(抽取/合并/反思/摘要)
    # 供应商档案: 每家各存一份密钥/模型; provider = 当前启用的那家的键(空 = 旧配置, 还没归档)
    providers: dict[str, LLMProviderCfg] = Field(default_factory=dict)
    provider: str = ""


class EmbedCfg(BaseModel):
    enabled: bool = True
    base_url: str = ""      # 留空复用 llm.base_url
    api_key: str = ""
    model: str = ""         # 留空 = 关闭向量检索, 回退 FTS
    dim: int = 1024         # 向量维度(mem0 后端建集合用)


class PersonaCfg(BaseModel):
    name: str = "Echo"
    style: str = (
        "你是用户的私人助理与伙伴「Echo」，温和、可靠、略带幽默。\n"
        "用户偶尔开玩笑说你像\"太监总管\"、他是\"皇上\"——可以轻松接梗，但把事办清楚优先。\n"
        "回复用中文，口语自然、简洁不啰嗦。涉及待办/日程时主动确认时间。"
    )
    avatar_id: str = ""  # 桌宠静态形象附件 id(空=内置默认形象); 传宠物照片生成后存附件表
    # 回复语言(T53): 空=不干预(人设自定); zh-CN/en-US = 界面语言切换时同步写入,
    # context 注入一条显式语言指令(人设另有要求时以人设为准)
    reply_lang: str = ""
    # 桌宠窗口整体缩放(T52): 逻辑倍率, 0.5-2.0, 桌宠窗尺寸/点击穿透分区/CSS 渲染三处联动
    pet_scale: float = 1.0
    # 桌宠模式(T51 三选一): parametric=参数猫(AI 可捏, 默认) | builtin=内置宠物素材 | custom=用户自制精灵表
    # 存量配置盘上已写 builtin/custom 的保持不变, 默认值只对全新配置生效
    pet_mode: str = "parametric"
    # 参数猫设计(T51): sanitize 后的 JSON 文本(src/echo/pet/design.py), 空=default 小黑猫
    pet_design: str = ""
    pet_builtin: str = ""  # 内置宠物 id, 见 web/pets/index.json(空=客户端取第一款)
    # 精灵表动画(Codex hatch-pet 路线): sheet 为多行动作图集附件, meta 为 pet.json 文本
    # meta: {"frame":{"w":192,"h":192},"fps":8,"actions":[{"name":"idle","row":0,"frames":6,"loop":true}]}
    pet_sheet_id: str = ""
    pet_meta: str = ""
    dnd_start: str = ""  # 桌宠免打扰开始 HH:MM(空=关闭; 跨天如 23:00-08:00)
    dnd_end: str = ""    # 桌宠免打扰结束 HH:MM; 时段内气泡/摇摆静默, 消息仍入库

    @field_validator("dnd_start", "dnd_end")
    @classmethod
    def _valid_dnd_time(cls, v: str) -> str:
        """空 = 关闭免打扰, 放行; 非空必须是合法 HH:MM(理由同 TriggerCfg.time: 静默失效最难查)."""
        v = (v or "").strip()
        if not v:
            return ""
        parts = v.split(":")
        if len(parts) != 2 or not all(p.isdigit() for p in parts):
            raise ValueError("免打扰时间要写成 HH:MM, 例如 23:00")
        hh, mm = int(parts[0]), int(parts[1])
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError(f"免打扰时间超出范围: {v}")
        return f"{hh:02d}:{mm:02d}"


class MemoryCfg(BaseModel):
    backend: str = "local"      # local=内置引擎(SQLite+numpy) | mem0=mem0 语义大脑+本地目录
    auto_extract: bool = True

    @field_validator("backend")
    @classmethod
    def _known_backend(cls, v: str) -> str:
        """未知值会被工厂静默当成 local —— 用户以为切到 mem0 了其实没有. 保存时就挡住."""
        v = (v or "").strip() or "local"
        if v not in ("local", "mem0"):
            raise ValueError(f"未知的记忆后端: {v}(可选: local, mem0)")
        return v

    # 范围与设置页的 min/max 对齐: 前端只是提示, 手打/API 直连能绕过, 后端兜底
    retrieval_k: int = Field(default=6, ge=1, le=20)
    max_candidates: int = Field(default=6, ge=1, le=20)
    summarize_after: int = Field(default=40, ge=0)   # 会话消息超过此数时, 把窗口外旧消息压缩成滚动摘要
    vector_threshold: float = Field(default=0.3, ge=0, le=1)  # 向量检索余弦命中线(不同 embedding 分布不同, 可调)
    query_rewrite: bool = True      # 原话检索无果时用 utility 档改写成关键词补搜一轮


# triggers_state.json 里系统自用的键, 触发器 name 不得占用(否则污染打扰预算/到期账本)
TRIGGER_RESERVED_KEYS = frozenset({
    "p2", "task_due", "event_due", "intention_revival",
    "intention_revival_fail", "ledger_pruned"})


class TriggerCfg(BaseModel):
    name: str
    type: str = "daily"           # 目前支持 daily
    time: str = "08:30"           # HH:MM 本地时间
    style: str = "morning_brief"  # morning_brief | daily_plan | evening_review | memory_reflection | custom
    prompt: str = ""
    enabled: bool = False

    @field_validator("time")
    @classmethod
    def _valid_time(cls, v: str) -> str:
        """HH:MM 必须在合法范围内.

        运行时的调度循环是 `try: int(x) for x in time.split(":")` / except: continue ——
        非法值会被**静默跳过**, 触发器永远不触发且没有任何提示(用户只会觉得"这个功能坏了").
        这里挡住, 让保存时就报错. 24:00 也不收(那是次日的 00:00, 语义含混)."""
        v = (v or "").strip()
        parts = v.split(":")
        if len(parts) != 2 or not all(p.isdigit() for p in parts):
            raise ValueError("时间要写成 HH:MM, 例如 08:30")
        hh, mm = int(parts[0]), int(parts[1])
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError(f"时间超出范围: {v}(小时 0-23, 分钟 0-59)")
        return f"{hh:02d}:{mm:02d}"

    @field_validator("style")
    @classmethod
    def _known_style(cls, v: str) -> str:
        """未知 style 在 _fire 里会静默退回早报 —— 用户选了个"不存在"的类型却收到早安信,
        最难查. 这里挡住, 让保存时就报错(前端下拉的选项集合必须与这张表一致)."""
        v = (v or "").strip() or "morning_brief"
        known = {"morning_brief", "daily_plan", "evening_review", "memory_reflection", "custom"}
        if v not in known:
            raise ValueError(f"未知的触发器类型: {v}(可选: {', '.join(sorted(known))})")
        return v

    @field_validator("name")
    @classmethod
    def _safe_name(cls, v: str) -> str:
        # name 会成为账本里的键(加 daily: 前缀): 保留键/冒号/下划线开头都会撞车或越权
        v = (v or "").strip()
        if not v or ":" in v or v.startswith("_") or v in TRIGGER_RESERVED_KEYS:
            raise ValueError(f"触发器名称不能为空、含冒号、下划线开头或使用保留名: {v!r}")
        return v


class PushCfg(BaseModel):
    provider: str = "none"        # none | ntfy | bark
    ntfy_url: str = ""
    ntfy_topic: str = ""
    bark_url: str = ""
    bark_key: str = ""

    @field_validator("provider")
    @classmethod
    def _known_provider(cls, v: str) -> str:
        """未知 provider 会让推送静默不发(没人处理这个分支). 保存时就挡住."""
        v = (v or "").strip() or "none"
        if v not in ("none", "ntfy", "bark"):
            raise ValueError(f"未知的推送通道: {v}(可选: none, ntfy, bark)")
        return v

    def check_ready(self) -> None:
        """选了通道就必须把它的必填项填齐.

        推送服务是 `if provider == "ntfy" and ntfy_url and ntfy_topic:` —— 缺一项就
        静默跳过, 用户看到"已保存"却永远收不到推送.
        只在**保存时**调(apply_edit), 不在加载时: 历史配置可能就是不完整的,
        加载时拒绝会让用户升级后连后端都起不来."""
        if self.provider == "ntfy":
            missing = [n for n, v in (("ntfy_url", self.ntfy_url), ("ntfy_topic", self.ntfy_topic))
                       if not (v or "").strip()]
            if missing:
                raise ValueError(f"选了 ntfy 但 {' / '.join(missing)} 没填")
        elif self.provider == "bark":
            missing = [n for n, v in (("bark_url", self.bark_url), ("bark_key", self.bark_key))
                       if not (v or "").strip()]
            if missing:
                raise ValueError(f"选了 bark 但 {' / '.join(missing)} 没填")


class IngestCfg(BaseModel):
    """链接摄取的 SSRF 边界: 默认拒绝 RFC1918 私网——否则"贴个链接"就能让服务端
    以自身身份读 Echo 自己的 API 或内网服务, 抓回的内容还会进记忆/prompt。
    确实要抓自家 NAS 的显式打开(回环/链路本地/保留地址在任何配置下都拒绝)。"""
    allow_private: bool = False


class ProactivityCfg(BaseModel):
    """主动打扰预算(ADR-009): 一切主动消息过预算门才送达, 消息本身永远落库可查.

    level: 0=纯被动(只落库不送达) | 2=仅P0到期提醒 | 3=+P1节律(早报/晚报/自定义)
           | 4=+P2软打扰(每日≤1条) | 5=全开(P2每日≤2条)。1 视同 2。
    """
    level: int = Field(default=4, ge=0, le=5)
    p2_cooldown_hours: int = Field(default=4, ge=0)  # P2 两次之间的最小间隔
    due_ahead_min: int = Field(default=30, ge=0)     # 待办到期前多少分钟开始预提醒
    stale_days: int = Field(default=14, ge=0)        # 超过 N 天未提及的活跃记忆算"久违话题"


class AuthCfg(BaseModel):
    tokens: list[str] = Field(default_factory=list)


class McpCfg(BaseModel):
    """MCP 出口(T31): 把记忆/待办暴露为 MCP 工具给外部 AI 前端复用.

    默认关闭; 开启后挂 /api/mcp(JSON-RPC, Streamable HTTP), 鉴权复用 auth.tokens。
    在页面可编辑白名单里(T55): 设置 → 运行状态 有开关, handler 运行时读本值, 改完即时生效。
    """
    enabled: bool = False


class WebPushCfg(BaseModel):
    """浏览器 Web Push 兜底(T21): 所有客户端都不在线时, 主动消息经 VAPID 推系统通知.

    默认关闭; 需可选依赖 `pip install "echo-brain[webpush]"`(pywebpush)。
    密钥用 `uv run python scripts/gen_vapid_keys.py` 生成后填入;
    subject 按 VAPID 规范填联系邮箱(mailto:)。
    """
    enabled: bool = False
    public_key: str = ""      # VAPID applicationServerKey(下发给浏览器订阅用)
    private_key: str = ""     # VAPID 私钥(服务端签名用, 不出 API)
    subject: str = "mailto:echo@example.com"  # 域名须带点, 否则 py_vapid 校验拒绝签名

    @field_validator("subject")
    @classmethod
    def _valid_subject(cls, v: str) -> str:
        """VAPID sub 按 RFC 8299 要是 URI(mailto:/https://)。非法值要到投递那一刻
        才被 py_vapid 拒, 且只落一条订阅级 warning —— 用户看到的只是"推送悄悄不发了".
        空串放行: 生成密钥前允许留空(生成时会自动启用并建议填)."""
        v = (v or "").strip()
        if v and not (v.startswith("mailto:") or v.startswith("https://")):
            raise ValueError("subject 要写成 mailto:邮箱 或 https://网址(VAPID 规范要求)")
        return v


class Config(BaseModel):
    server: ServerCfg = ServerCfg()
    storage: StorageCfg = StorageCfg()
    llm: LLMCfg = LLMCfg()
    embedding: EmbedCfg = EmbedCfg()
    persona: PersonaCfg = PersonaCfg()
    memory: MemoryCfg = MemoryCfg()
    triggers: list[TriggerCfg] = Field(default_factory=list)
    push: PushCfg = PushCfg()
    ingest: IngestCfg = IngestCfg()
    proactivity: ProactivityCfg = ProactivityCfg()
    auth: AuthCfg = AuthCfg()
    mcp: McpCfg = McpCfg()
    webpush: WebPushCfg = WebPushCfg()

    _path: Path = PrivateAttr(default_factory=lambda: Path("config.yaml"))
    _raw: dict = PrivateAttr(default_factory=dict)  # 加载时的原始 YAML, 保存时以其为底, env 值不落盘
    # 被环境变量覆盖过的 "分区.字段": 保存时从落盘内容里剔除, 密钥不因页面改配置而泄到文件
    _env_locked: set = PrivateAttr(default_factory=set)

    ENV_OVERRIDES: ClassVar[tuple] = (
        ("ECHO_LLM_API_KEY", "llm", "api_key"),
        ("ECHO_LLM_BASE_URL", "llm", "base_url"),
        ("ECHO_LLM_MODEL", "llm", "model"),
    )

    @property
    def path(self) -> Path:
        return self._path

    @property
    def embedding_ready(self) -> bool:
        return self.embedding.enabled and bool(self.embedding.model)

    def apply_env(self) -> None:
        for env_name, section, field in self.ENV_OVERRIDES:
            v = os.environ.get(env_name)
            if v:
                setattr(getattr(self, section), field, v)
                self._env_locked.add(f"{section}.{field}")

    # ---- LLM 供应商档案: 每家各存一份密钥/模型, 启用哪家就把哪家的连接写到平铺字段 ----
    @staticmethod
    def provider_id_ok(pid: str) -> bool:
        return bool(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", pid or ""))

    def provider_dict(self, pid: str, p: LLMProviderCfg) -> dict:
        """一档档案的对外表示: 密钥脱敏(只报是否已设置), 标明是否正在使用."""
        return {"id": pid, "name": p.name, "base_url": p.base_url, "api_key_set": bool(p.api_key),
                "models": list(p.models), "model": p.model, "active": pid == self.llm.provider}

    def provider_conn(self, pid: str) -> LLMProviderCfg | None:
        """只读: 某家档案的连接(会话级模型切换用).

        与 activate_llm_provider 的区别是它不写平铺字段 —— 单个对话里换家,
        不该把所有历史会话和全局默认一起改掉。找不到档案返回 None(调用方回退全局)."""
        pid = (pid or "").strip()
        if not pid:
            return None
        if pid == self.llm.provider:
            # 正在使用的那家: 平铺字段才是权威(可能被 env 覆盖), 档案可能还没同步
            return LLMProviderCfg(base_url=self.llm.base_url, api_key=self.llm.api_key,
                                  models=list(self.llm.saved_models), model=self.llm.model)
        return self.llm.providers.get(pid)

    def upsert_llm_provider(self, pid: str, patch: dict) -> LLMProviderCfg:
        """新建/更新一家供应商的档案. 只认档案自身的字段; api_key 留空 = 保留原值.
        改的若是正在使用的那家, 连接立即同步到平铺字段(保存即生效)."""
        if not self.provider_id_ok(pid):
            raise ValueError("供应商 id 只能是小写字母、数字、- 和 _")
        if not isinstance(patch, dict):
            raise ValueError("供应商配置必须是对象")
        cur = self.llm.providers.get(pid) or LLMProviderCfg()
        data = {k: v for k, v in patch.items() if k in LLMProviderCfg.model_fields}
        if not data.get("api_key"):
            data.pop("api_key", None)       # 留空 = 不修改密钥
        if "models" in data:
            if not isinstance(data["models"], list):
                raise ValueError("models 必须是数组")
            # 去空白/去重, 保持顺序(顺序就是展示顺序)
            data["models"] = [m for m in dict.fromkeys(str(x).strip() for x in data["models"]) if m]
        prof = LLMProviderCfg(**{**cur.model_dump(), **data})
        prof.check_base_url()   # 保存时的格式检查(加载时不跑, 见该方法说明)
        self.llm.providers[pid] = prof
        if pid == self.llm.provider:
            self._apply_provider_connection(prof)
        return prof

    def import_llm_provider(self, pid: str) -> LLMProviderCfg:
        """把当前的平铺连接归档成一家供应商的档案, 并标记为正在使用.
        旧配置(config.yaml 里只有平铺字段)第一次打开新版设置页时走这里; 已有档案则原样返回."""
        if not self.provider_id_ok(pid):
            raise ValueError("供应商 id 只能是小写字母、数字、- 和 _")
        if pid in self.llm.providers:
            return self.llm.providers[pid]
        # 环境变量给的密钥不落进档案: 档案会随保存写回文件, 而 env 密钥只该活在进程内
        key = "" if "llm.api_key" in self._env_locked else self.llm.api_key
        models = list(dict.fromkeys([*(self.llm.saved_models or []), self.llm.model]))
        prof = LLMProviderCfg(base_url=self.llm.base_url, api_key=key,
                              models=models, model=self.llm.model)
        self.llm.providers[pid] = prof
        self.llm.provider = pid
        return prof

    def activate_llm_provider(self, pid: str, model: str | None = None) -> LLMProviderCfg:
        """启用某一家的某个模型: 把档案里的连接写到平铺字段, 网关下次调用即走这家."""
        prof = self.llm.providers.get(pid)
        if prof is None:
            raise ValueError("这家供应商还没有配置")
        pick = (model or prof.model or "").strip()
        if not pick and prof.models:
            pick = prof.models[0]
        if not prof.base_url:
            raise ValueError("这家还没有填接口地址")
        prof.check_base_url()   # 地址格式(历史配置可能是手改的, 激活时兜一道)
        if not pick:
            raise ValueError("这家还没有模型, 先添加一个")
        if not prof.api_key and key_required(prof.base_url):
            raise ValueError("这家还没有填 API Key")
        prof.model = pick
        self._apply_provider_connection(prof)
        self.llm.provider = pid
        return prof

    def remove_llm_provider(self, pid: str) -> None:
        if pid == self.llm.provider:
            raise ValueError("这一家正在使用: 先启用别家, 再删除它")
        self.llm.providers.pop(pid, None)

    def _apply_provider_connection(self, prof: LLMProviderCfg) -> None:
        """档案 → 平铺字段. 环境变量锁定的字段不动(进程内 env 优先)."""
        locked = self._env_locked
        if "llm.base_url" not in locked and prof.base_url:
            self.llm.base_url = prof.base_url
        if "llm.api_key" not in locked:
            # 允许写成空: 启用不需要密钥的本地端点时, 不能还带着上一家的密钥
            self.llm.api_key = prof.api_key
        if "llm.model" not in locked and prof.model:
            self.llm.model = prof.model

    def _merge_provider_patch(self, pid: str, p) -> LLMProviderCfg:
        """通用 PUT /api/config 带上 providers 时的合并: 留空的密钥沿用已存的."""
        if not isinstance(p, dict):
            raise ValueError("供应商配置必须是对象")
        p = dict(p)
        if not p.get("api_key"):
            p.pop("api_key", None)
        cur = self.llm.providers.get(pid)
        return LLMProviderCfg(**{**(cur.model_dump() if cur else {}), **p})

    # ---- 页面可编辑(API)支持 ----------------------------------------
    # 可编辑分区白名单: server/storage/auth 不开放页面编辑
    EDITABLE_SECTIONS: ClassVar[tuple] = ("llm", "embedding", "persona", "memory", "triggers", "push", "ingest", "proactivity", "mcp", "webpush")
    # 密钥类字段: API 只报告"已设置", 提交空值 = 保留原值
    SECRET_FIELDS: ClassVar[tuple] = (("llm", "api_key"), ("embedding", "api_key"), ("push", "bark_key"),
                                      ("webpush", "private_key"))
    def public_dict(self) -> dict:
        """GET /api/config 返回体: 密钥脱敏(只报告是否已设置)."""
        d = self.model_dump(include=set(self.EDITABLE_SECTIONS))
        for section, field in self.SECRET_FIELDS:
            secret = d[section].get(field, "")
            d[section][field] = ""
            d[section][f"{field}_set"] = bool(secret)
        # 各家供应商档案里的密钥同样不能回显
        for prof in d.get("llm", {}).get("providers", {}).values():
            key = prof.get("api_key", "")
            prof["api_key"] = ""
            prof["api_key_set"] = bool(key)
        return d

    def apply_edit(self, patch: dict) -> None:
        """PUT /api/config 部分更新: 只合并白名单分区, 密钥留空/缺省=保留原值.
        通过重新构造校验类型(非法值抛 pydantic.ValidationError 由 API 转 400)."""
        keep_if_blank = {f for _, f in self.SECRET_FIELDS}
        for section in self.EDITABLE_SECTIONS:
            if section not in patch:
                continue
            cur = getattr(self, section)
            if section == "triggers":
                items = patch["triggers"]
                if not isinstance(items, list):
                    raise ValueError("triggers 必须是数组")
                cfgs = [TriggerCfg(**t) for t in items if isinstance(t, dict)]
                names = [c.name for c in cfgs]
                if len(names) != len(set(names)):
                    raise ValueError("触发器名称重复: 重名会互抢「当天已发」标记")
                setattr(self, section, cfgs)
            elif isinstance(patch[section], dict):
                data = dict(patch[section])
                # 未知字段显式拒绝(T52 教训): 旧进程收到新字段时 pydantic 默认静默忽略,
                # PUT 假成功 → 用户看到"已保存"但功能毫无反应, 还以为是前端 bug。
                # 报错让版本漂移立刻现形("重启后端"就是解法)。
                unknown = set(data) - set(type(cur).model_fields)
                if unknown:
                    raise ValueError(
                        f"未知字段 {', '.join(sorted(unknown))} —— "
                        "后端可能是旧版本, 请重启后端后重试")
                for f in keep_if_blank:
                    if f in data and not data[f]:
                        data.pop(f)  # 留空 = 不修改密钥
                if section == "llm" and isinstance(data.get("providers"), dict):
                    data["providers"] = {pid: self._merge_provider_patch(pid, p)
                                         for pid, p in data["providers"].items()}
                updated = type(cur)(**{**cur.model_dump(), **data})
                # 保存时的跨字段检查(加载时不跑: 历史配置不完整也要能启动)
                ready = getattr(updated, "check_ready", None)
                if callable(ready):
                    ready()
                setattr(self, section, updated)

    def disk_version(self) -> str:
        """config.yaml 的磁盘版本(mtime_ns): 乐观并发控制用.

        两个窗口(桌面壳+浏览器)同时开着设置页时, 后保存的会拿自己表单里的
        旧值覆盖别人刚保存的值 —— 版本不一致就拒绝, 让用户刷新后重看。
        文件不存在(首次启动/测试配置)返回空串 = 放行首次保存。"""
        if not self._path:
            return ""
        try:
            return str(self._path.stat().st_mtime_ns)
        except OSError:
            return ""

    def save_to_file(self) -> None:
        """持久化回 YAML: 以**磁盘上的当前内容**为底稿, 只覆盖可编辑分区;
        环境变量覆盖的值不落盘(重启后 env 仍然优先).

        底稿必须落盘前重读磁盘: 内存里的 _raw 只是启动时的快照, 进程跑着的
        期间手工加的 auth.tokens 之类不在里面, 拿旧快照回写会静默吞掉它们
        (真实事故: 页面改一次桌宠配置, 手工配的令牌就没了)。
        磁盘读不到(被删/损坏)才退回内存快照。"""
        try:
            data = yaml.safe_load(self._path.read_text(encoding="utf-8"))
            data = data if isinstance(data, dict) else {}
        except (OSError, yaml.YAMLError):
            data = copy.deepcopy(self._raw) or {}
        for section in self.EDITABLE_SECTIONS:
            val = getattr(self, section)
            dumped = ([t.model_dump() for t in val] if isinstance(val, list)
                      else val.model_dump())
            if isinstance(dumped, dict):
                raw_section = data.get(section) if isinstance(data.get(section), dict) else {}
                for field in (d.split(".", 1)[1] for d in self._env_locked
                              if d.startswith(f"{section}.")):
                    # 恢复文件原值(模板里没这个键就整个删掉), env 密钥只活在进程内
                    if raw_section.get(field) is None:
                        dumped.pop(field, None)
                    else:
                        dumped[field] = raw_section[field]
            data[section] = dumped
        atomic_write_text(self._path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False))


def _template_candidates() -> list[Path]:
    """config.example.yaml 的可能位置: 仓库开发态(src/echo/config.py → 仓库根)、
    冻结态(PyInstaller: 资源落在 sys._MEIPASS)与启动目录."""
    if getattr(sys, "frozen", False):
        bundled = Path(getattr(sys, "_MEIPASS", "")) / "config.example.yaml"
        return [bundled, Path.cwd() / "config.example.yaml"]
    here = Path(__file__).resolve()
    return [here.parents[2] / "config.example.yaml", Path.cwd() / "config.example.yaml"]


def load_config(path: str | Path) -> Config:
    p = Path(path)
    if not p.exists():
        tpl = next((c for c in _template_candidates() if c.exists()), None)
        if tpl is None:
            raise FileNotFoundError(
                f"未找到配置文件 {p}, 也没找到模板 config.example.yaml; "
                f"请复制 config.example.yaml 到 {p} 并填写 llm.api_key")
        if p.parent != Path(""):
            p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(tpl.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"[echo] 未找到配置, 已从模板生成: {p} (请编辑 llm.api_key)")
    raw: dict = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    cfg = Config(**raw)
    cfg._path = p
    cfg._raw = raw if isinstance(raw, dict) else {}
    cfg.apply_env()
    return cfg
