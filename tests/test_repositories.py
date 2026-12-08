"""app/repository 各仓库测试（对应旧 test_data_saver.py 的入库行为）。"""

from datetime import date

import pandas as pd

from app.models.orm import DailyLimitUp, DailySentiment, Recommendation, StockFeatures
from app.repository.limit_up_repo import LimitUpRepository
from app.repository.sentiment_repo import SentimentRepository
from app.repository.feature_repo import FeatureRepository
from app.repository.recommendation_repo import RecommendationRepository


# ---------------------------------------------------------------------------
# LimitUpRepository
# ---------------------------------------------------------------------------

def test_limit_up_repo_save_empty_df(session):
    """验证空 DataFrame 返回 0 且不报错。"""
    repo = LimitUpRepository(session)
    count = repo.save_from_dataframe(pd.DataFrame(), date(2025, 1, 3))
    assert count == 0


def test_limit_up_repo_save_with_data(session):
    """验证涨停数据（AKShare 中文列名）能正确解析入库。"""
    repo = LimitUpRepository(session)
    df = pd.DataFrame([
        {
            "代码": "000001",
            "名称": "平安银行",
            "首次封板时间": "10:00:00",
            "连板数": 1,
            "封单金额": 5000,
            "换手率": 5.5,
        }
    ])

    count = repo.save_from_dataframe(df, date(2025, 1, 3))
    assert count == 1

    row = session.query(DailyLimitUp).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).first()
    assert row is not None
    assert row.stock_name == "平安银行"
    assert row.limit_up_time == "10:00:00"
    assert row.limit_up_rank == 1
    assert row.seal_amount == 5000.0
    assert row.turn_over == 5.5


def test_limit_up_repo_maps_akshare_seal_column(session):
    """AKShare 列名是「封板资金」，必须映射到 seal_amount（回归：封单强度恒为0）。"""
    repo = LimitUpRepository(session)
    df = pd.DataFrame([{
        "代码": "000001", "名称": "平安银行", "首次封板时间": "092501",
        "连板数": 1, "封板资金": 123456789.0, "流通市值": 9876543210.0,
    }])

    assert repo.save_from_dataframe(df, date(2025, 1, 3)) == 1
    row = session.query(DailyLimitUp).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).first()
    assert row.seal_amount == 123456789.0
    assert row.float_market_cap == 9876543210.0


def test_limit_up_repo_save_idempotent(session):
    """验证重复保存同一批数据不产生重复行。"""
    repo = LimitUpRepository(session)
    df = pd.DataFrame([
        {"代码": "000001", "名称": "平安银行", "首次封板时间": "10:00:00", "连板数": 1},
    ])
    assert repo.save_from_dataframe(df, date(2025, 1, 3)) == 1

    df2 = pd.DataFrame([
        {"代码": "000001", "名称": "平安银行", "首次封板时间": "09:45:00", "连板数": 1},
    ])
    assert repo.save_from_dataframe(df2, date(2025, 1, 3)) == 1

    rows = session.query(DailyLimitUp).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).all()
    assert len(rows) == 1
    assert rows[0].limit_up_time == "09:45:00"


def test_limit_up_repo_helpers(session):
    """验证 get_limit_up_codes / has_data / get_by_date。"""
    repo = LimitUpRepository(session)
    session.add_all([
        DailyLimitUp(trade_date=date(2025, 1, 3), stock_code="000001", stock_name="a"),
        DailyLimitUp(trade_date=date(2025, 1, 3), stock_code="000002", stock_name="b"),
        DailyLimitUp(trade_date=date(2025, 1, 6), stock_code="000003", stock_name="c"),
    ])
    session.flush()

    assert repo.get_limit_up_codes(date(2025, 1, 3)) == {"000001", "000002"}
    assert repo.has_data(date(2025, 1, 3)) is True
    assert repo.has_data(date(2025, 1, 4)) is False
    assert len(repo.get_by_date(date(2025, 1, 3))) == 2


def test_limit_up_repo_skips_rows_without_code(session):
    """验证缺少股票代码的行被跳过。"""
    repo = LimitUpRepository(session)
    df = pd.DataFrame([
        {"名称": "无代码", "首次封板时间": "10:00:00"},
        {"代码": "000001", "名称": "正常", "首次封板时间": "10:00:00"},
    ])
    assert repo.save_from_dataframe(df, date(2025, 1, 3)) == 1


# ---------------------------------------------------------------------------
# SentimentRepository
# ---------------------------------------------------------------------------

def test_sentiment_upsert_with_blink_rate(session):
    """验证市场情绪入库并自动计算炸板率 blink_rate = 5/(5+50)。"""
    repo = SentimentRepository(session)
    repo.upsert(
        trade_date=date(2025, 1, 3),
        up_count=1500,
        down_count=2000,
        limit_up_count=50,
        limit_down_count=10,
        blinked_count=5,
        max_board_height=6,
    )

    row = session.query(DailySentiment).filter_by(trade_date=date(2025, 1, 3)).first()
    assert row is not None
    assert row.up_count == 1500
    assert row.limit_up_count == 50
    assert abs(row.blink_rate - 0.0909) < 0.001


def test_sentiment_blink_rate_zero_limit_ups(session):
    """验证 limit_up_count=0 时 blink_rate 为 None（不除零）。"""
    repo = SentimentRepository(session)
    repo.upsert(trade_date=date(2025, 1, 4), limit_up_count=0, blinked_count=10)

    row = session.query(DailySentiment).filter_by(trade_date=date(2025, 1, 4)).first()
    assert row.blink_rate is None


def test_sentiment_upsert_updates_existing(session):
    """验证对同一天重复 upsert 是字段级更新而非新增行。"""
    repo = SentimentRepository(session)
    repo.upsert(trade_date=date(2025, 1, 3), limit_up_count=50)
    repo.upsert(trade_date=date(2025, 1, 3), up_count=1500)

    rows = session.query(DailySentiment).filter_by(trade_date=date(2025, 1, 3)).all()
    assert len(rows) == 1
    assert rows[0].limit_up_count == 50   # 未覆盖，保留
    assert rows[0].up_count == 1500       # 新字段已更新


def test_sentiment_get_previous(session):
    """验证 get_previous 返回严格早于参考日的最近记录。"""
    repo = SentimentRepository(session)
    repo.upsert(trade_date=date(2025, 1, 2), limit_up_count=40)
    repo.upsert(trade_date=date(2025, 1, 3), limit_up_count=50)

    prev = repo.get_previous(date(2025, 1, 3))
    assert prev.trade_date == date(2025, 1, 2)
    assert repo.get_previous(date(2025, 1, 2)) is None


def test_sentiment_get_previous_rejects_stale_row(session):
    """最近一条情绪超过 14 天时视为缺失，不能拿旧数据冒充上一交易日。"""
    repo = SentimentRepository(session)
    repo.upsert(trade_date=date(2025, 1, 1), limit_up_count=40)

    assert repo.get_previous(date(2025, 1, 20)) is None
    # 14 天内仍可回退
    assert repo.get_previous(date(2025, 1, 15)).trade_date == date(2025, 1, 1)


# ---------------------------------------------------------------------------
# FeatureRepository
# ---------------------------------------------------------------------------

def _feature_dict(trade_date, stock_code="000001"):
    return {
        "trade_date": trade_date,
        "stock_code": stock_code,
        "stock_name": "测试股",
        "board_time_minutes": 30,
        "seal_strength": 50.0,
        "is_first_board": 1,
        "board_height": 1,
        "turnover_rate": 5.5,
        "gap_pct": 5.0,
        "day_range_pct": 7.0,
        "label": None,
    }


def test_feature_repo_save_and_get(session):
    """验证特征字典批量入库与按日期查询。"""
    repo = FeatureRepository(session)
    count = repo.save_from_dicts([_feature_dict(date(2025, 1, 3))])
    assert count == 1

    rows = repo.get_by_date(date(2025, 1, 3))
    assert len(rows) == 1
    assert rows[0].board_time_minutes == 30
    assert rows[0].seal_strength == 50.0


def test_feature_repo_has_unlabeled(session):
    """验证 has_unlabeled 按日期边界判断未标注记录。"""
    repo = FeatureRepository(session)
    repo.save_from_dicts([
        _feature_dict(date(2025, 1, 2), "000001"),
        _feature_dict(date(2025, 1, 3), "000001"),
    ])

    assert repo.has_unlabeled(date(2025, 1, 10)) is True

    # 全部打标后应返回 False
    for f in repo.get_by_date(date(2025, 1, 2)) + repo.get_by_date(date(2025, 1, 3)):
        f.label = 0
    session.flush()
    assert repo.has_unlabeled(date(2025, 1, 10)) is False


def test_feature_repo_get_unlabeled(session):
    """验证 get_unlabeled 只返回边界之前且未标注的记录。"""
    repo = FeatureRepository(session)
    repo.save_from_dicts([
        _feature_dict(date(2025, 1, 2), "000001"),
        _feature_dict(date(2025, 1, 3), "000001"),
    ])
    labeled = repo.get_by_date(date(2025, 1, 2))[0]
    labeled.label = 1
    session.flush()

    unlabeled = repo.get_unlabeled(date(2025, 1, 10))
    assert [f.trade_date for f in unlabeled] == [date(2025, 1, 3)]


def test_feature_repo_save_preserves_existing_label(session):
    """验证重算特征（传入 label=None）时不会把已打好的 label 洗成 NULL。"""
    repo = FeatureRepository(session)
    d = date(2025, 1, 2)
    repo.save_from_dicts([_feature_dict(d, "000001")])

    row = repo.get_by_date(d)[0]
    row.label = 1
    session.flush()

    # 重跑特征工程，传入 label=None 并更新 turnover_rate
    updated_dict = _feature_dict(d, "000001")
    updated_dict["turnover_rate"] = 12.3
    updated_dict["label"] = None
    repo.save_from_dicts([updated_dict])
    session.expire_all()

    refreshed = repo.get_by_date(d)[0]
    assert refreshed.turnover_rate == 12.3
    assert refreshed.label == 1


# ---------------------------------------------------------------------------
# RecommendationRepository
# ---------------------------------------------------------------------------

def test_recommendation_save_replaces_existing_date(session):
    """重跑同一天时整体替换，旧推荐不能残留（回归：重复 rank/陈旧股票）。"""
    repo = RecommendationRepository(session)
    d = date(2025, 1, 3)

    repo.save_recommendations(
        [{"stock_code": "000001", "stock_name": "旧1", "rank": 1},
         {"stock_code": "000002", "stock_name": "旧2", "rank": 2}], d,
    )
    repo.save_recommendations(
        [{"stock_code": "000003", "stock_name": "新1", "rank": 1}], d,
    )

    rows = session.query(Recommendation).filter_by(trade_date=d).all()
    assert len(rows) == 1
    assert rows[0].stock_code == "000003"
