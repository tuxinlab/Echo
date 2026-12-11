"""送达账本(T61): 渠道投递结果记账/已读/并发安全 —— 假网关不触网."""
from pathlib import Path

from conftest import make_test_cfg


def test_record_ack_unread_roundtrip(tmp_path):
    """fail 未读 → unread True; ack → 已读熄灯; 成功覆盖 → 直接 unread False."""
    from echo.services.triggers import (
        ack_delivery,
        load_delivery,
        record_delivery,
        unread_delivery,
    )

    cfg = make_test_cfg(tmp_path)
    assert load_delivery(cfg) == {} and unread_delivery(cfg) is False
    record_delivery(cfg, "push", result="fail", hint="4xx 多为 key 不对")
    d = load_delivery(cfg)
    assert d["push"]["result"] == "fail" and d["push"]["read"] is False
    assert unread_delivery(cfg) is True
    ack_delivery(cfg)
    assert load_delivery(cfg)["push"]["read"] is True and unread_delivery(cfg) is False
    record_delivery(cfg, "push", result="ok")
    assert unread_delivery(cfg) is False


def test_save_state_preserves_delivery_section(tmp_path):
    """调度整本覆写与送达记账各写各的段(生产里是同一个文件): 谁也不能抹掉对方的账.

    场景: 设置页 ack 之后, 调度循环拿着内存账(没有 delivery 键)落账,
    已读标记必须幸存; 反向亦然。"""
    from echo.services.triggers import (
        _load_state,
        _save_state,
        load_delivery,
        record_delivery,
        unread_delivery,
    )

    cfg = make_test_cfg(tmp_path)
    Path(cfg.storage.data_dir).mkdir(parents=True, exist_ok=True)
    state_path = Path(cfg.storage.data_dir) / "triggers_state.json"
    _save_state(state_path, {"task_due": {"t1": {"due": "2026-12-11 11:13"}}})
    record_delivery(cfg, "push", result="fail", hint="x")
    # 调度循环的内存账不含 delivery 键, 整本覆写 → 盘上送达账本必须幸存
    _save_state(state_path,
                {"task_due": {"t1": {"due": "2026-12-11 11:13", "overdue_date": "2026-12-11"}}})
    d = load_delivery(cfg)
    assert d["push"]["result"] == "fail" and unread_delivery(cfg) is True
    assert _load_state(state_path)["task_due"]["t1"]["overdue_date"] == "2026-12-11"
