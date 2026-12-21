"""app/services/label_service.py + app/utils/trade_date.py + label_source 测试。"""

import csv
import json
from datetime import date

import pandas as pd
import pytest
from sqlalchemy import text

from app.models.orm import DailyLimitUp, StockFeatures, TrackResult
from app.repository.limit_up_repo import LimitUpRepository
from app.repository.feature_repo import FeatureRepository
from app.repository.label_source import RULES_VERSION, resolve_labels
from app.utils.trade_date import get_next_trading_day, find_last_trading_day
from app.services.label_service import LabelService


# ---------------------------------------------------------------------------
# trade_date 工具
# ---------------------------------------------------------------------------

def test_get_next_trading_day_found(session):
    """验证 T+1 数据存在时能找到下一个交易日（跨周末）。"""
    session.add(DailyLimitUp(
        trade_date=date(2025, 1, 6),  # 周一
        stock_code="000001", stock_name="test",
    ))
    session.flush()

    next_date = get_next_trading_day(session, date(2025, 1, 3))  # 周五
    assert next_date == date(2025, 1, 6)


def test_get_next_trading_day_not_found(session):
    """日历覆盖末端之后返回 None，不猜下一日。"""
    assert get_next_trading_day(session, date(2027, 12, 31)) is None
    assert get_next_trading_day(session, date(2028, 1, 4)) is None


def test_get_next_trading_day_rejects_distant_gap(session):
    """数据缺口另一端的日期不能被当成 T+1；精确日历下一日无观测则返回 None。"""
    session.add(DailyLimitUp(
        trade_date=date(2025, 1, 20),
        stock_code="000001", stock_name="test",
    ))
    session.flush()
    assert get_next_trading_day(session, date(2025, 1, 3)) is None


def test_find_last_trading_day(session):
    """验证回溯查找最近交易日（周一回溯到上周五）。"""
    session.add(DailyLimitUp(
        trade_date=date(2025, 1, 3),  # 周五
        stock_code="000001", stock_name="test",
    ))
    session.flush()

    last = find_last_trading_day(session, date(2025, 1, 6))  # 周一
    assert last == date(2025, 1, 3)


def test_find_last_trading_day_fallback(session):
    """无数据时仍使用交易日历返回上一交易日，而非自然日。"""
    last = find_last_trading_day(session, date(2025, 1, 6))
    assert last == date(2025, 1, 3)


# ---------------------------------------------------------------------------
# 快照辅助
# ---------------------------------------------------------------------------

def _ensure_hub_tables(session):
    session.execute(text("""
        CREATE TABLE IF NOT EXISTS hub_snapshots (
            dataset TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            source TEXT NOT NULL,
            available_at TEXT NOT NULL,
            quality TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            PRIMARY KEY (dataset, trade_date, snapshot_id)
        )
    """))
    session.execute(text("""
        CREATE TABLE IF NOT EXISTS hub_current (
            dataset TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            PRIMARY KEY (dataset, trade_date)
        )
    """))


def _add_snapshot(
    session,
    trade_date,
    codes,
    *,
    quality="complete",
    snapshot_id="snap-1",
    available_at="2025-01-06T16:00:00+08:00",
    make_current=True,
    dataset="limit_up",
    is_final=None,
):
    _ensure_hub_tables(session)
    payload_obj = {"codes": codes}
    if is_final is not None:
        payload_obj["is_final"] = is_final
    session.execute(
        text(
            "INSERT OR REPLACE INTO hub_snapshots "
            "(dataset, trade_date, snapshot_id, source, available_at, quality, payload_json) "
            "VALUES (:dataset, :d, :sid, 'test', :avail, :quality, :payload)"
        ),
        {
            "dataset": dataset,
            "d": trade_date.isoformat(),
            "sid": snapshot_id,
            "avail": available_at,
            "quality": quality,
            "payload": json.dumps(payload_obj),
        },
    )
    if make_current:
        session.execute(
            text(
                "INSERT OR REPLACE INTO hub_current (dataset, trade_date, snapshot_id) "
                "VALUES (:dataset, :d, :sid)"
            ),
            {"dataset": dataset, "d": trade_date.isoformat(), "sid": snapshot_id},
        )
    session.flush()


# ---------------------------------------------------------------------------
# LabelService
# ---------------------------------------------------------------------------

def _add_features(session, trade_date, labeled=None, codes=("000001", "000002")):
    """插入测试特征，可选预置 label。"""
    repo = FeatureRepository(session)
    records = []
    for code in codes:
        rec = {
            "trade_date": trade_date, "stock_code": code, "stock_name": f"s{code}",
            "board_time_minutes": 30, "seal_strength": 1.0,
            "is_first_board": 1, "board_height": 1, "turnover_rate": 5.0,
        }
        if labeled is not None and code in labeled:
            rec["label"] = labeled[code]
        records.append(rec)
    repo.save_from_dicts(records)


def test_compute_for_date(session, fake_scope, monkeypatch):
    """验证 T+1 涨停股 label=1，未涨停股 label=0。"""
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)

    limit_up_repo = LimitUpRepository(session)
    limit_up_repo.save_from_dataframe(
        pd_limit_up(["000001"]), date(2025, 1, 6)  # T+1 只有 000001 涨停
    )
    _add_features(session, date(2025, 1, 3))
    session.flush()

    count = LabelService().compute_for_date(date(2025, 1, 3))
    assert count == 2

    f1 = session.query(StockFeatures).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001").first()
    f2 = session.query(StockFeatures).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000002").first()
    assert f1.label == 1
    assert f2.label == 0


def test_compute_for_date_skips_already_labeled(session, fake_scope, monkeypatch):
    """验证已标注的记录不会被重复标注。"""
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)

    LimitUpRepository(session).save_from_dataframe(
        pd_limit_up(["000001"]), date(2025, 1, 6)
    )
    _add_features(session, date(2025, 1, 3), labeled={"000001": 1})  # 已标注
    session.flush()

    count = LabelService().compute_for_date(date(2025, 1, 3))
    assert count == 1  # 只有 000002 被标注

    f2 = session.query(StockFeatures).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000002").first()
    assert f2.label == 0


def test_compute_for_date_no_next_day(session, fake_scope, monkeypatch):
    """验证无 T+1 数据时返回 0 且不报错。"""
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)

    _add_features(session, date(2025, 1, 3))
    session.flush()

    assert LabelService().compute_for_date(date(2025, 1, 3)) == 0


def test_complete_empty_snapshot_is_real_negative(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)
    _add_snapshot(session, date(2025, 1, 6), [])
    _add_features(session, date(2025, 1, 3))
    session.flush()

    assert LabelService().compute_for_date(date(2025, 1, 3)) == 2
    labels = [f.label for f in FeatureRepository(session).get_by_date(date(2025, 1, 3))]
    assert labels == [0, 0]


def test_partial_or_failed_snapshot_never_negative_even_with_legacy_rows(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)
    LimitUpRepository(session).save_from_dataframe(pd_limit_up(["000001"]), date(2025, 1, 6))
    _add_snapshot(session, date(2025, 1, 6), ["000001"], quality="partial", make_current=False)
    _add_features(session, date(2025, 1, 3))
    session.flush()

    assert LabelService().compute_for_date(date(2025, 1, 3)) == 0
    assert all(f.label is None for f in FeatureRepository(session).get_by_date(date(2025, 1, 3)))


def test_current_failed_snapshot_unknown_no_fallback(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)
    LimitUpRepository(session).save_from_dataframe(pd_limit_up(["000001"]), date(2025, 1, 6))
    _add_snapshot(session, date(2025, 1, 6), [], quality="failed")
    _add_features(session, date(2025, 1, 3))
    session.flush()

    assert LabelService().compute_for_date(date(2025, 1, 3)) == 0
    assert all(f.label is None for f in FeatureRepository(session).get_by_date(date(2025, 1, 3)))


def test_non_final_snapshot_payload_stays_unknown(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)
    _add_snapshot(session, date(2025, 1, 6), ["000001"], is_final=False)
    _add_features(session, date(2025, 1, 3))
    session.flush()

    assert LabelService().compute_for_date(date(2025, 1, 3)) == 0
    assert all(f.label is None for f in FeatureRepository(session).get_by_date(date(2025, 1, 3)))

    # 无该字段或 is_final=true 的历史收盘清单继续兼容
    _add_snapshot(session, date(2025, 1, 6), ["000001"], snapshot_id="snap-2", is_final=True)
    assert LabelService().compute_for_date(date(2025, 1, 3)) == 2


def test_long_holiday_uses_exact_next_session(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)
    _add_snapshot(
        session, date(2026, 2, 24), ["000001"],
        available_at="2026-02-24T16:00:00+08:00",
    )
    _add_features(session, date(2026, 2, 13))
    session.flush()

    assert LabelService().compute_for_date(date(2026, 2, 13)) == 2
    rows = {f.stock_code: f.label for f in FeatureRepository(session).get_by_date(date(2026, 2, 13))}
    assert rows == {"000001": 1, "000002": 0}


def test_late_arrival_backfill_idempotent_and_preserves_existing(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)
    _add_features(session, date(2025, 1, 3), labeled={"000001": 0})
    session.flush()

    # 迟到：首次没有目标日观测 -> 保留未知
    assert LabelService().compute_for_date(date(2025, 1, 3)) == 0
    assert session.query(StockFeatures).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000002").first().label is None

    # 迟到补齐：已有标签保持不变，空值填入
    _add_snapshot(session, date(2025, 1, 6), ["000001"])
    assert LabelService().compute_for_date(date(2025, 1, 3)) == 1
    assert session.query(StockFeatures).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001").first().label == 0
    assert session.query(StockFeatures).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000002").first().label == 0
    # 重跑幂等
    assert LabelService().compute_for_date(date(2025, 1, 3)) == 0


def test_as_of_visibility_uses_shanghai_natural_date(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)
    # 2025-01-06T18:00:00Z == 2025-01-07 02:00 Asia/Shanghai
    _add_snapshot(
        session, date(2025, 1, 6), ["000001"],
        available_at="2025-01-06T18:00:00Z",
    )
    _add_features(session, date(2025, 1, 3))
    session.flush()

    assert LabelService().compute_for_date(date(2025, 1, 3), as_of=date(2025, 1, 6)) == 0
    assert LabelService().compute_for_date(date(2025, 1, 3), as_of=date(2025, 1, 7)) == 2


def test_build_labels_for_pipeline_does_not_see_future_target(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.label_service.session_scope", fake_scope)
    _add_snapshot(session, date(2025, 1, 6), ["000001"], available_at="2025-01-06T16:00:00+08:00")
    _add_snapshot(session, date(2025, 1, 7), ["000002"], available_at="2025-01-07T16:00:00+08:00")
    _add_features(session, date(2025, 1, 3), codes=("000001",))
    _add_features(session, date(2025, 1, 6), codes=("000002",))
    session.flush()

    count = LabelService().build_labels_for_pipeline(date(2025, 1, 6))
    assert count == 1
    jan3 = FeatureRepository(session).get_by_date(date(2025, 1, 3))[0]
    jan6 = FeatureRepository(session).get_by_date(date(2025, 1, 6))[0]
    assert jan3.label == 1
    assert jan6.label is None


def pd_limit_up(codes):
    """构造涨停池 DataFrame 辅助。"""
    return pd.DataFrame([
        {"代码": c, "名称": f"stock_{c}", "首次封板时间": "10:00:00", "连板数": 1}
        for c in codes
    ])


# ---------------------------------------------------------------------------
# label_source.resolve_labels
# ---------------------------------------------------------------------------

def test_resolve_labels_old_source_exact_next_day_and_as_of(session, monkeypatch):
    monkeypatch.delenv("STOCK_LABEL_BATCH", raising=False)
    LimitUpRepository(session).save_from_dataframe(pd_limit_up(["000001"]), date(2025, 1, 6))
    _add_features(session, date(2025, 1, 3))
    _add_features(session, date(2025, 1, 4))  # 周六，不是受支持交易日
    session.flush()

    labels = resolve_labels(session, date(2025, 1, 1), date(2025, 1, 10), date(2025, 1, 6))
    assert labels == {
        (date(2025, 1, 3), "000001"): 1,
        (date(2025, 1, 3), "000002"): 0,
    }
    assert resolve_labels(session, date(2025, 1, 1), date(2025, 1, 10), date(2025, 1, 3)) == {}


def test_resolve_labels_old_source_complete_empty_and_failed(session, monkeypatch):
    monkeypatch.delenv("STOCK_LABEL_BATCH", raising=False)
    _add_snapshot(session, date(2025, 1, 6), [])
    _add_features(session, date(2025, 1, 3), codes=("000001",))
    session.flush()
    assert resolve_labels(session, date(2025, 1, 3), date(2025, 1, 3), date(2025, 1, 6)) == {
        (date(2025, 1, 3), "000001"): 0,
    }

    # 已知失败/不完整的目标日保持未知，即使旧表有行
    LimitUpRepository(session).save_from_dataframe(pd_limit_up(["000001"]), date(2025, 1, 7))
    _add_snapshot(session, date(2025, 1, 7), [], quality="failed")
    _add_features(session, date(2025, 1, 6), codes=("000001",))
    session.flush()
    assert resolve_labels(session, date(2025, 1, 6), date(2025, 1, 6), date(2025, 1, 7)) == {}


def test_resolve_labels_timezone_visibility(session, monkeypatch):
    monkeypatch.delenv("STOCK_LABEL_BATCH", raising=False)
    _add_snapshot(session, date(2025, 1, 6), ["000001"], available_at="2025-01-06T18:00:00Z")
    _add_features(session, date(2025, 1, 3), codes=("000001",))
    session.flush()
    assert resolve_labels(session, date(2025, 1, 3), date(2025, 1, 3), date(2025, 1, 6)) == {}
    assert resolve_labels(session, date(2025, 1, 3), date(2025, 1, 3), date(2025, 1, 7)) == {
        (date(2025, 1, 3), "000001"): 1,
    }


def _write_batch(path, rows, *, audit_version="la-0123456789abcdef", rules_version=RULES_VERSION,
                 counts=None, calendar_ok=True, inputs_ok=True):
    path.mkdir(parents=True, exist_ok=True)
    fields = [
        "audit_version", "rules_version", "trade_date", "stock_code",
        "stock_name", "candidate_label", "candidate_label_status",
        "target_session_date", "coverage_status",
    ]
    with (path / "candidates.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            full = {k: "" for k in fields}
            full.update(row)
            writer.writerow(full)
    if counts is None:
        labeled = sum(1 for r in rows if str(r.get("candidate_label", "")) != "")
        unknown = len(rows) - labeled
        counts = {
            "stock_feature_rows": len(rows),
            "candidate_labeled": labeled,
            "candidate_unknown": unknown,
            "candidate_positive": sum(1 for r in rows if str(r.get("candidate_label", "")) == "1"),
            "candidate_negative": sum(1 for r in rows if str(r.get("candidate_label", "")) == "0"),
        }
    summary = {
        "audit_version": audit_version,
        "artifact_dir_name": audit_version,
        "rules_version": rules_version,
        "calendar": {"ok": calendar_ok},
        "inputs": {"sqlite_unchanged": inputs_ok, "duckdb_unchanged": inputs_ok},
        "counts": counts,
    }
    (path / "summary.json").write_text(json.dumps(summary), encoding="utf-8")


def test_stock_label_batch_explicit_override_and_restore_old(session, tmp_path, monkeypatch):
    LimitUpRepository(session).save_from_dataframe(pd_limit_up(["000001"]), date(2025, 1, 6))
    _add_features(session, date(2025, 1, 3))
    session.flush()

    batch = tmp_path / "la-0123456789abcdef"
    _write_batch(batch, [
        {
            "audit_version": "la-0123456789abcdef", "rules_version": RULES_VERSION,
            "trade_date": "2025-01-03", "stock_code": "000001",
            "candidate_label": "0", "candidate_label_status": "labeled_negative",
            "target_session_date": "2025-01-06", "coverage_status": "complete_nonempty",
        },
        {
            "audit_version": "la-0123456789abcdef", "rules_version": RULES_VERSION,
            "trade_date": "2025-01-03", "stock_code": "000002",
            "candidate_label": "", "candidate_label_status": "unknown",
            "target_session_date": "2025-01-06", "coverage_status": "missing_coverage",
        },
    ])
    monkeypatch.setenv("STOCK_LABEL_BATCH", str(batch))
    labels = resolve_labels(session, date(2025, 1, 3), date(2025, 1, 3), date(2025, 1, 6))
    assert labels == {(date(2025, 1, 3), "000001"): 0}
    assert resolve_labels(session, date(2025, 1, 3), date(2025, 1, 3), date(2025, 1, 5)) == {}

    # 还原旧源
    monkeypatch.delenv("STOCK_LABEL_BATCH", raising=False)
    old = resolve_labels(session, date(2025, 1, 3), date(2025, 1, 3), date(2025, 1, 6))
    assert old == {(date(2025, 1, 3), "000001"): 1, (date(2025, 1, 3), "000002"): 0}


@pytest.mark.parametrize("case", [
    "missing_summary", "missing_csv", "bad_rules", "bad_audit", "bad_target",
    "bad_label", "bad_status", "count_mismatch", "bad_calendar", "empty_env",
    "duplicate_unknown", "bad_version_format", "dir_mismatch",
])
def test_stock_label_batch_bad_version_never_falls_back(session, tmp_path, monkeypatch, case):
    LimitUpRepository(session).save_from_dataframe(pd_limit_up(["000001"]), date(2025, 1, 6))
    _add_features(session, date(2025, 1, 3))
    session.flush()

    batch = tmp_path / "la-0123456789abcdef"
    row = {
        "audit_version": "la-0123456789abcdef", "rules_version": RULES_VERSION,
        "trade_date": "2025-01-03", "stock_code": "000001",
        "candidate_label": "1", "candidate_label_status": "labeled_positive",
        "target_session_date": "2025-01-06", "coverage_status": "complete_nonempty",
    }
    if case == "missing_summary":
        batch.mkdir()
        (batch / "candidates.csv").write_text("audit_version\n", encoding="utf-8")
    elif case == "missing_csv":
        batch.mkdir()
        (batch / "summary.json").write_text("{}", encoding="utf-8")
    elif case == "bad_rules":
        _write_batch(batch, [row], rules_version="xue-24.old")
    elif case == "bad_audit":
        _write_batch(batch, [dict(row, audit_version="la-0000000000000000")])
    elif case == "bad_target":
        _write_batch(batch, [dict(row, target_session_date="2025-01-07")])
    elif case == "bad_label":
        _write_batch(batch, [dict(row, candidate_label="2")])
    elif case == "bad_status":
        _write_batch(batch, [dict(row, candidate_label_status="labeled_negative")])
    elif case == "count_mismatch":
        _write_batch(batch, [row], counts={"stock_feature_rows": 2})
    elif case == "bad_calendar":
        _write_batch(batch, [row], calendar_ok=False)
    elif case == "empty_env":
        batch = tmp_path / "unused"
    elif case == "duplicate_unknown":
        unknown = dict(row, stock_code="000002", candidate_label="",
                       candidate_label_status="unknown",
                       coverage_status="missing_coverage")
        _write_batch(batch, [row, unknown, dict(row, candidate_label="0",
                                                candidate_label_status="labeled_negative")],
                     counts={"stock_feature_rows": 3, "candidate_labeled": 2,
                             "candidate_unknown": 1, "candidate_positive": 1,
                             "candidate_negative": 1})
    elif case == "bad_version_format":
        bad_version = "batch-nope"
        batch2 = tmp_path / bad_version
        _write_batch(batch2, [dict(row, audit_version=bad_version)], audit_version=bad_version)
        batch = batch2
    elif case == "dir_mismatch":
        batch2 = tmp_path / "la-ffffffffffffffff"
        _write_batch(batch2, [row])
    monkeypatch.setenv("STOCK_LABEL_BATCH", str(batch) if case != "empty_env" else "")
    with pytest.raises(ValueError):
        resolve_labels(session, date(2025, 1, 3), date(2025, 1, 3), date(2025, 1, 6))
