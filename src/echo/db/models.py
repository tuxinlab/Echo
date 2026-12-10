"""ORM 模型: 全部表定义与公共小工具(now/new_id)."""
from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> dt.datetime:
    return dt.datetime.now().replace(microsecond=0)


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class Session_(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(128), default="新对话")
    summary: Mapped[str] = mapped_column(Text, default="")  # 早期消息的滚动摘要(上下文压缩)
    kind: Mapped[str] = mapped_column(String(16), default="chat")  # chat | inbox(主动提醒投递, 不进会话列表)
    # 会话级模型选择(参考 ZCode 的 modelSelection): 空 = 继承全局默认(cfg.llm 的平铺字段).
    # 只在本次对话里换模型/档位, 不写回全局配置 —— 否则换个对话就把所有历史会话一起改了.
    provider: Mapped[str] = mapped_column(String(40), default="")   # 供应商档案 id
    model: Mapped[str] = mapped_column(String(128), default="")      # 模型 id
    thinking: Mapped[str] = mapped_column(String(16), default="")    # 思考等级(low/high/max; 空=用全局)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant | system
    content: Mapped[str] = mapped_column(Text, default="")
    emotion: Mapped[str | None] = mapped_column(String(16), nullable=True)
    attachments: Mapped[list | None] = mapped_column(JSON, nullable=True)  # [{id,name,mime}]
    meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, index=True)


class Memory(Base):
    __tablename__ = "memories"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(16), default="fact")  # fact | profile | episode | intention
    content: Mapped[str] = mapped_column(Text)
    source_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)  # 生成该向量的模型指纹: 换模型后旧向量不可比, 据此检测并重嵌
    mem0_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    importance: Mapped[int] = mapped_column(Integer, default=5)  # 1-10, 检索打分因子
    mention_count: Mapped[int] = mapped_column(Integer, default=1)  # 意图被再次提及的次数(意图复活用)
    active: Mapped[bool] = mapped_column(Boolean, default=True)  # 用户显式忘记; 与时间有效性正交
    # ---- 双时态(ADR-010): 记录时间 vs 事件时间 / 生效区间, 取代而非删除 ----
    occurred_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)  # 事件实际发生时间(未知的回退 created_at)
    valid_from: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)  # 生效起点
    valid_until: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)  # 失效终点; NULL=现行有效
    confidence: Mapped[float] = mapped_column(Float, default=0.8)  # 0-1 抽取置信度
    # 审计状态机(T30): unconfirmed|confirmed|corrected|rejected|unsure|shelved;
    # rejected/删除置 active=False, 行永不物理删
    status: Mapped[str] = mapped_column(String(16), default="unconfirmed")
    created_by: Mapped[str] = mapped_column(String(16), default="extract")  # extract|user|agent|reflect
    supersedes_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)  # 被本条取代的旧记忆(历史链)
    # ---- 召回追踪 ----
    last_recalled_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    recall_count: Mapped[int] = mapped_column(Integer, default=0)
    last_confirmed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)  # 用户最近一次确认属实
    last_reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)  # 最近一次被反思覆盖(轮转复审: 老记忆也要周期性整理)
    shelve_count: Mapped[int] = mapped_column(Integer, default=0)  # 连续"放下"次数(T34): ≥2 自动 shelved, 复活清零
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(256))
    notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open")  # open|done|dropped
    due_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    snoozed_until: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    snooze_count: Mapped[int] = mapped_column(Integer, default=0)  # 连续延后次数(≥4 触发"还做吗")
    priority: Mapped[int] = mapped_column(Integer, default=2)  # 1高 2中 3低
    created_from_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)
    completed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # sha256 hex
    mime: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    path: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class Event(Base):
    """时间事实(T35, 材料§七): 世界什么时候发生什么——生日/例会/汇报, 与"我要做什么"的 Task 分轨.

    周期事件(recur 非空)过期后由 services/events.roll_recurring 推进到下一次,
    "完成"语义是滚动而非勾掉。
    """
    __tablename__ = "events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(256))
    notes: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[dt.datetime] = mapped_column(DateTime, index=True)  # 下一次发生时刻
    recur: Mapped[str] = mapped_column(String(16), default="")  # ""|weekly|monthly|yearly
    created_from_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Device(Base):
    """预留: 多设备令牌. 认证走 config.auth.tokens."""
    __tablename__ = "devices"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(64), default="")
    token_hash: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    last_active_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
