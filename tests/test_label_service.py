"""app/services/label_service.py + app/utils/trade_date.py 测试（对应旧 test_label_builder.py）。"""

from datetime import date

from app.models.orm import DailyLimitUp, StockFeatures
from app.repository.limit_up_repo import LimitUpRepository
from app.repository.feature_repo import FeatureRepository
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
    """验证无未来交易日数据时返回 None。"""
    assert get_next_trading_day(session, date(2025, 12, 31)) is None


def test_get_next_trading_day_rejects_distant_gap(session):
    """数据缺口另一端的日期不能被当成 T+1（回归：10-21 用 11-03 打标）。"""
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
    """验证完全无数据时回退到 reference_date - 1。"""
    last = find_last_trading_day(session, date(2025, 1, 6))
    assert last == date(2025, 1, 5)


# ---------------------------------------------------------------------------
# LabelService
# ---------------------------------------------------------------------------

def _add_features(session, trade_date, labeled=None):
    """插入两只测试特征（000001/000002），可选预置 label。"""
    repo = FeatureRepository(session)
    records = []
    for code in ("000001", "000002"):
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


def pd_limit_up(codes):
    """构造涨停池 DataFrame 辅助。"""
    import pandas as pd
    return pd.DataFrame([
        {"代码": c, "名称": f"stock_{c}", "首次封板时间": "10:00:00", "连板数": 1}
        for c in codes
    ])
