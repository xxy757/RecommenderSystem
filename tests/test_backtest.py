"""XUE-20 (F-6 / F-7) 组合级双基准回测与 LLM vs 纯模型 Top-3 对照测试（纯离线）。"""

from datetime import date

import pandas as pd
import pytest

from app.models.orm import (
    BacktestDaily,
    DailyLimitUp,
    ModelABTrackResult,
    ModelPrediction,
    Recommendation,
    StockFeatures,
    TrackResult,
)
from app.repository.backtest_repo import BacktestRepository
from app.services.backtest_service import (
    STRATEGY_BENCH_CSI300,
    STRATEGY_BENCH_LIMIT_UP,
    STRATEGY_LLM,
    STRATEGY_MODEL_TOP3_FILTERED,
    STRATEGY_MODEL_TOP3_RAW,
    BacktestService,
)


def _quote_df(target_date: date, open_: float, high: float, low: float, close: float, pre_close: float):
    return pd.DataFrame([{
        "date": target_date.isoformat(),
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "pre_close": pre_close,
    }])


def _seed_day(
    session,
    rec_date: date,
    track_date: date,
    *,
    limit_ups: list[dict],
    features: list[dict],
    predictions: list[dict],
    recommendations: list[dict],
    track_rows: list[dict],
):
    for lu in limit_ups:
        session.add(DailyLimitUp(trade_date=rec_date, **lu))
    for feat in features:
        session.add(StockFeatures(trade_date=rec_date, **feat))
    for pred in predictions:
        session.add(ModelPrediction(trade_date=rec_date, **pred))
    for rec in recommendations:
        session.add(Recommendation(trade_date=rec_date, **rec))
    for tr in track_rows:
        session.add(TrackResult(rec_date=rec_date, track_date=track_date, **tr))
    session.flush()


def test_b1_portfolio_nav_unbuyable_cash_day_cost_and_benchmarks(session, fake_scope):
    """
    B1: 验证 T+1 开盘可买等权净值、一字板剔除、全不可买空仓日(0%不扣费)、
    0bps vs 15bps 费率扣减、最大回撤/胜率/盈亏比及双基准对照。
    """
    d1, t1 = date(2026, 12, 7), date(2026, 12, 8)
    d2, t2 = date(2026, 12, 8), date(2026, 12, 9)
    d3, t3 = date(2026, 12, 9), date(2026, 12, 10)

    # Day 1 (12-07 -> 12-08):
    # - 000001 可买 (+5.0% open->close, hit=1)
    # - 000002 T+1 全天一字涨停不可买 (open=high=low=close=11.0, pre_close=10.0)
    # - 000003 普通涨停池股 (-2.0% open->close)
    _seed_day(
        session, d1, t1,
        limit_ups=[
            {"stock_code": "000001", "stock_name": "A1", "open_price": 9.5, "high_price": 10.0, "low_price": 9.4, "close_price": 10.0, "turn_over": 8.0, "seal_amount": 1e7, "float_market_cap": 1e9},
            {"stock_code": "000002", "stock_name": "A2", "open_price": 10.0, "high_price": 10.0, "low_price": 10.0, "close_price": 10.0, "turn_over": 0.5, "seal_amount": 2e8, "float_market_cap": 1e9},
            {"stock_code": "000003", "stock_name": "A3", "open_price": 9.6, "high_price": 10.0, "low_price": 9.5, "close_price": 10.0, "turn_over": 6.0, "seal_amount": 1e7, "float_market_cap": 1e9},
        ],
        features=[
            {"stock_code": "000001", "stock_name": "A1", "turnover_rate": 8.0, "seal_strength": 0.01, "day_range_pct": 6.0, "board_time_minutes": 15},
            {"stock_code": "000002", "stock_name": "A2", "turnover_rate": 0.5, "seal_strength": 0.20, "day_range_pct": 0.0, "board_time_minutes": 0},
            {"stock_code": "000003", "stock_name": "A3", "turnover_rate": 6.0, "seal_strength": 0.01, "day_range_pct": 5.0, "board_time_minutes": 30},
        ],
        predictions=[
            {"stock_code": "000002", "stock_name": "A2", "limit_up_prob": 0.90},  # T日一字板 -> filtered 应剔除
            {"stock_code": "000001", "stock_name": "A1", "limit_up_prob": 0.80},
            {"stock_code": "000003", "stock_name": "A3", "limit_up_prob": 0.70},
        ],
        recommendations=[
            {"stock_code": "000001", "stock_name": "A1", "rank": 1, "model_prob": 0.80},
            {"stock_code": "000002", "stock_name": "A2", "rank": 2, "model_prob": 0.90},
        ],
        track_rows=[
            {"stock_code": "000001", "stock_name": "A1", "rec_rank": 1, "open_price": 10.0, "high_price": 11.0, "low_price": 9.9, "close_price": 10.5, "max_return": 10.0, "close_return": 5.0, "open_max_return": 10.0, "open_close_return": 5.0, "is_buyable": 1, "buyability_reason": "buyable", "is_hit": 0},
            {"stock_code": "000002", "stock_name": "A2", "rec_rank": 2, "open_price": 11.0, "high_price": 11.0, "low_price": 11.0, "close_price": 11.0, "max_return": 10.0, "close_return": 10.0, "open_max_return": None, "open_close_return": None, "is_buyable": 0, "buyability_reason": "t1_one_word_limit_up", "is_hit": 1},
        ],
    )

    # Day 2 (12-08 -> 12-09): LLM 唯一推荐 000002 全天一字不可买 -> 空仓日 (0.0%，零扣费)
    _seed_day(
        session, d2, t2,
        limit_ups=[
            {"stock_code": "000001", "stock_name": "A1", "open_price": 10.0, "high_price": 11.0, "low_price": 9.9, "close_price": 11.0, "turn_over": 7.0},
            {"stock_code": "000002", "stock_name": "A2", "open_price": 10.5, "high_price": 11.0, "low_price": 10.4, "close_price": 11.0, "turn_over": 6.0},
        ],
        features=[
            {"stock_code": "000001", "stock_name": "A1", "turnover_rate": 7.0, "seal_strength": 0.02, "day_range_pct": 10.0, "board_time_minutes": 20},
            {"stock_code": "000002", "stock_name": "A2", "turnover_rate": 6.0, "seal_strength": 0.02, "day_range_pct": 5.0, "board_time_minutes": 25},
        ],
        predictions=[
            {"stock_code": "000001", "stock_name": "A1", "limit_up_prob": 0.85},
            {"stock_code": "000002", "stock_name": "A2", "limit_up_prob": 0.75},
        ],
        recommendations=[
            {"stock_code": "000002", "stock_name": "A2", "rank": 1, "model_prob": 0.75},
        ],
        track_rows=[
            {"stock_code": "000002", "stock_name": "A2", "rec_rank": 1, "open_price": 12.1, "high_price": 12.1, "low_price": 12.1, "close_price": 12.1, "max_return": 10.0, "close_return": 10.0, "open_max_return": None, "open_close_return": None, "is_buyable": 0, "buyability_reason": "t1_one_word_limit_up", "is_hit": 1},
        ],
    )

    # Day 3 (12-09 -> 12-10): LLM 亏损 (-4.0%)，产生明确回撤与盈亏比
    _seed_day(
        session, d3, t3,
        limit_ups=[
            {"stock_code": "000001", "stock_name": "A1", "open_price": 10.0, "high_price": 10.5, "low_price": 9.9, "close_price": 10.5, "turn_over": 6.0},
            {"stock_code": "000003", "stock_name": "A3", "open_price": 10.0, "high_price": 10.5, "low_price": 9.9, "close_price": 10.5, "turn_over": 6.0},
        ],
        features=[
            {"stock_code": "000001", "stock_name": "A1", "turnover_rate": 6.0, "seal_strength": 0.01, "day_range_pct": 5.0, "board_time_minutes": 15},
            {"stock_code": "000003", "stock_name": "A3", "turnover_rate": 6.0, "seal_strength": 0.01, "day_range_pct": 5.0, "board_time_minutes": 15},
        ],
        predictions=[
            {"stock_code": "000001", "stock_name": "A1", "limit_up_prob": 0.78},
            {"stock_code": "000003", "stock_name": "A3", "limit_up_prob": 0.82},
        ],
        recommendations=[
            {"stock_code": "000001", "stock_name": "A1", "rank": 1, "model_prob": 0.78},
        ],
        track_rows=[
            {"stock_code": "000001", "stock_name": "A1", "rec_rank": 1, "open_price": 10.0, "high_price": 10.2, "low_price": 9.5, "close_price": 9.6, "max_return": -2.86, "close_return": -8.57, "open_max_return": 2.0, "open_close_return": -4.0, "is_buyable": 1, "buyability_reason": "buyable", "is_hit": 0},
        ],
    )

    quotes = {
        (t1.strftime("%Y%m%d"), "000001"): _quote_df(t1, 10.0, 11.0, 9.9, 10.5, 10.0),   # +5.0%
        (t1.strftime("%Y%m%d"), "000002"): _quote_df(t1, 11.0, 11.0, 11.0, 11.0, 10.0),  # 一字不可买
        (t1.strftime("%Y%m%d"), "000003"): _quote_df(t1, 10.0, 10.1, 9.7, 9.8, 10.0),    # -2.0%
        (t2.strftime("%Y%m%d"), "000001"): _quote_df(t2, 11.0, 11.6, 10.8, 11.33, 11.0), # +3.0%
        (t2.strftime("%Y%m%d"), "000002"): _quote_df(t2, 12.1, 12.1, 12.1, 12.1, 11.0),  # 一字不可买
        (t3.strftime("%Y%m%d"), "000001"): _quote_df(t3, 10.0, 10.2, 9.5, 9.6, 10.5),    # -4.0%
        (t3.strftime("%Y%m%d"), "000003"): _quote_df(t3, 10.0, 10.5, 9.9, 10.2, 10.5),   # +2.0%
    }

    def fake_quote_fetcher(code: str, dt_str: str) -> pd.DataFrame:
        return quotes.get((dt_str, code), pd.DataFrame())

    def fake_index_fetcher(symbol: str, s: str, e: str) -> pd.DataFrame:
        # 故意缺少 t3 的沪深 300 数据，验证 B2 缺失留空不造假
        return pd.DataFrame([
            {"date": t1, "open": 4000, "high": 4050, "low": 3990, "close": 4040, "pre_close": 4000, "pct_change": 1.0},
            {"date": t2, "open": 4040, "high": 4045, "low": 4010, "close": 4019.8, "pre_close": 4040, "pct_change": -0.5},
        ])

    svc = BacktestService(session_scope_fn=fake_scope)
    summary_0 = svc.run_backtest(
        cost_bps_list=(0.0, 15.0),
        quote_fetcher=fake_quote_fetcher,
        index_fetcher=fake_index_fetcher,
    )
    summary_15 = svc.get_summary(cost_bps=15.0)

    # 幂等重跑不产生重复行
    before_bt_cnt = session.query(BacktestDaily).count()
    before_ab_cnt = session.query(ModelABTrackResult).count()
    svc.run_backtest(
        cost_bps_list=(0.0, 15.0),
        quote_fetcher=fake_quote_fetcher,
        index_fetcher=fake_index_fetcher,
    )
    assert session.query(BacktestDaily).count() == before_bt_cnt
    assert session.query(ModelABTrackResult).count() == before_ab_cnt

    by_s0 = {s.strategy: s for s in summary_0.strategies}
    by_s15 = {s.strategy: s for s in summary_15.strategies}

    # LLM 0bps: Day1 +5.0%, Day2 0.0% (cash day), Day3 -4.0%
    llm0 = by_s0[STRATEGY_LLM]
    assert llm0.trading_days == 3
    assert llm0.active_days == 2
    assert llm0.cash_days == 1
    assert llm0.buyable_picks == 2
    assert llm0.unbuyable_picks == 2
    assert llm0.final_nav == pytest.approx(1.05 * 1.0 * 0.96, abs=1e-5)
    assert llm0.cumulative_return_pct == pytest.approx(0.8, abs=1e-3)
    assert llm0.max_drawdown_pct == pytest.approx(-4.0, abs=1e-3)
    assert llm0.win_rate == pytest.approx(0.5, abs=1e-4)
    assert llm0.profit_loss_ratio == pytest.approx(1.25, abs=1e-4)  # 5.0 / 4.0

    # LLM 15bps: Day1 +4.85%, Day2 0.0% (空仓日零扣费!), Day3 -4.15%
    llm15 = by_s15[STRATEGY_LLM]
    assert llm15.final_nav == pytest.approx(1.0485 * 1.0 * 0.9585, abs=1e-5)
    assert summary_15.points[1].llm_return == 0.0  # 空仓日绝不扣 0.15%

    # 纯模型 Top-3 (可买过滤) Day1 应剔除 T日一字板 000002，保留 000001(+5%) 与 000003(-2%) -> 均 +1.5%
    mf0 = by_s0[STRATEGY_MODEL_TOP3_FILTERED]
    assert summary_0.points[0].model_top3_return == pytest.approx(1.5, abs=1e-4)
    # Day2: 000001(+3%) 可买, 000002 不可买 -> +3.0%
    assert summary_0.points[1].model_top3_return == pytest.approx(3.0, abs=1e-4)
    # Day3: 000003(+2%), 000001(-4%) -> -1.0%
    assert summary_0.points[2].model_top3_return == pytest.approx(-1.0, abs=1e-4)
    assert mf0.final_nav == pytest.approx(1.015 * 1.03 * 0.99, abs=1e-5)

    # 验证 A/B 差异（3 天全重叠）
    ab_f = summary_0.ab_comparison.llm_vs_model_top3_filtered
    assert ab_f.overlap_days == 3
    assert ab_f.cumulative_return_diff_pct == pytest.approx(
        llm0.cumulative_return_pct - mf0.cumulative_return_pct, abs=1e-3
    )
    assert ab_f.max_drawdown_diff_pct == pytest.approx(
        llm0.max_drawdown_pct - mf0.max_drawdown_pct, abs=1e-3
    )

    # 验证双基准：
    # 全买涨停池 Day1: 000001(+5%) + 000003(-2%) = +1.5% (000002 一字不可买被剔除)
    assert summary_0.points[0].limit_up_return == pytest.approx(1.5, abs=1e-4)
    # 沪深 300 Day1 +1.0%, Day2 -0.5%, Day3 缺失保持 None（不伪造 0.0）
    csi0 = by_s0[STRATEGY_BENCH_CSI300]
    assert csi0.trading_days == 2
    assert summary_0.points[2].csi300_return is None
    assert summary_0.points[2].csi300_nav is None

    # 离线重算（不传 index_fetcher 且 allow_network=False）必须保留已缓存的沪深 300 收益
    summary_cached = svc.run_backtest(
        cost_bps_list=(0.0, 15.0),
        quote_fetcher=fake_quote_fetcher,
        allow_network=False,
    )
    csi_cached = {s.strategy: s for s in summary_cached.strategies}[STRATEGY_BENCH_CSI300]
    assert csi_cached.trading_days == 2
    assert csi_cached.final_nav == pytest.approx(1.01 * 0.995, abs=1e-5)


def test_b2_b3_wrong_date_filtered_and_ab_overlap_aligned_and_legacy_rows(session, fake_scope):
    """
    B2/B3: 验证跨日错位行（12-07 -> 12-15）被彻底剔除、A/B 严格在重叠日对齐、
    老版本缺 is_buyable 列的 track_results 行无损重算且不修改原表。
    """
    d1, t1 = date(2026, 12, 7), date(2026, 12, 8)
    d2, t2 = date(2026, 12, 8), date(2026, 12, 9)

    # 跨日脏行：rec_date=12-07, track_date=12-15（绝不可计入）
    session.add(TrackResult(
        rec_date=d1, track_date=date(2026, 12, 15),
        stock_code="000999", stock_name="WRONG_DATE",
        open_price=10.0, high_price=15.0, close_price=15.0,
        max_return=50.0, close_return=50.0, open_max_return=50.0, open_close_return=50.0,
        is_buyable=1, is_hit=1, rec_rank=1,
    ))

    # Day 1: 仅有 model_predictions（无 LLM 正确日 track_results）-> 不应污染 LLM，但进入纯模型序列
    session.add(DailyLimitUp(trade_date=d1, stock_code="000001", stock_name="S1", open_price=9.5, high_price=10.0, low_price=9.4, close_price=10.0, turn_over=5.0))
    session.add(ModelPrediction(trade_date=d1, stock_code="000001", stock_name="S1", limit_up_prob=0.88))

    # Day 2: 老版本 track_results（is_buyable=None, open_close_return=None, low_price=None）
    # open=10.0, high=10.8, close=10.6, close_return=6.0 -> pre_close=10.0 -> 非一字板，open_close_return=+6.0%
    session.add(DailyLimitUp(trade_date=d2, stock_code="000001", stock_name="S1", open_price=9.5, high_price=10.0, low_price=9.4, close_price=10.0, turn_over=6.0))
    session.add(ModelPrediction(trade_date=d2, stock_code="000001", stock_name="S1", limit_up_prob=0.81))
    session.add(Recommendation(trade_date=d2, stock_code="000001", stock_name="S1", rank=1, model_prob=0.81))
    session.add(TrackResult(
        rec_date=d2, track_date=t2,
        stock_code="000001", stock_name="S1",
        open_price=10.0, high_price=10.8, close_price=10.6,
        low_price=None, max_return=8.0, close_return=6.0,
        open_max_return=None, open_close_return=None,
        is_buyable=None, buyability_reason=None,
        is_hit=0, rec_rank=1,
    ))
    session.flush()

    quotes = {
        (t1.strftime("%Y%m%d"), "000001"): _quote_df(t1, 10.0, 10.3, 9.8, 10.2, 10.0),  # +2.0%
        (t2.strftime("%Y%m%d"), "000001"): _quote_df(t2, 10.0, 10.8, 9.9, 10.6, 10.0),  # +6.0%
    }

    svc = BacktestService(session_scope_fn=fake_scope)
    summary = svc.run_backtest(
        cost_bps_list=(0.0,),
        quote_fetcher=lambda c, dt: quotes.get((dt, c), pd.DataFrame()),
    )

    by_s = {s.strategy: s for s in summary.strategies}
    # 跨日脏行 000999 (+50%) 必须被彻底过滤；LLM 仅在 d2 有 1 天 (+6.0%)
    assert by_s[STRATEGY_LLM].trading_days == 1
    assert by_s[STRATEGY_LLM].cumulative_return_pct == pytest.approx(6.0, abs=1e-3)
    # 纯模型 Top-3 有 2 天 (d1 +2%, d2 +6%)
    assert by_s[STRATEGY_MODEL_TOP3_FILTERED].trading_days == 2
    # A/B 差异必须严格对齐在重叠的 1 天 (d2)，此时两者同选 000001，差值为 0.0%
    ab = summary.ab_comparison.llm_vs_model_top3_filtered
    assert ab.overlap_days == 1
    assert ab.llm_cumulative_return_pct == pytest.approx(6.0, abs=1e-3)
    assert ab.baseline_cumulative_return_pct == pytest.approx(6.0, abs=1e-3)
    assert ab.cumulative_return_diff_pct == pytest.approx(0.0, abs=1e-3)

    # 原 track_results 表未被改写
    orig = session.query(TrackResult).filter_by(rec_date=d2, stock_code="000001").first()
    assert orig.is_buyable is None
    assert orig.open_close_return is None

    # 任意未落盘费率（例如 25bps）只读查询能从 0bps 行确定性派生
    derived_25 = svc.get_summary(cost_bps=25.0)
    llm_25 = {s.strategy: s for s in derived_25.strategies}[STRATEGY_LLM]
    assert llm_25.cumulative_return_pct == pytest.approx(5.75, abs=1e-3)


def test_backtest_api_route_and_empty_db(tmp_path, monkeypatch):
    """验证 FastAPI /api/backtest/summary 端点在未建表/空库与有数据时的返回格式。"""
    from contextlib import contextmanager
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.main import app
    from app.models.orm import Base

    db_file = tmp_path / "api_backtest.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})

    @contextmanager
    def _tmp_scope():
        s = Session(eng, expire_on_commit=False)
        try:
            yield s
            s.commit()
        finally:
            s.close()

    monkeypatch.setattr("app.services.backtest_service.session_scope", _tmp_scope)
    client = TestClient(app)

    # 1) 甚至尚未建表时也应优雅返回空 200
    resp = client.get("/api/backtest/summary?cost_bps=15")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_days"] == 0
    assert body["cost_bps"] == 15.0
    assert body["points"] == []
    assert body["ab_comparison"]["llm_vs_model_top3_filtered"]["overlap_days"] == 0

    # 2) 建表并写入 1 天数据后应返回完整结构
    Base.metadata.create_all(eng)
    with _tmp_scope() as s:
        BacktestRepository(s).save_backtest_daily([
            {
                "rec_date": date(2026, 12, 8),
                "track_date": date(2026, 12, 9),
                "strategy": STRATEGY_LLM,
                "cost_bps": 0.0,
                "total_count": 2,
                "buyable_count": 2,
                "unbuyable_count": 0,
                "hit_count": 1,
                "evaluated_hit_count": 2,
                "gross_daily_return": 4.0,
                "daily_return": 4.0,
                "nav": 1.04,
                "drawdown": 0.0,
            },
            {
                "rec_date": date(2026, 12, 8),
                "track_date": date(2026, 12, 9),
                "strategy": STRATEGY_MODEL_TOP3_FILTERED,
                "cost_bps": 0.0,
                "total_count": 3,
                "buyable_count": 3,
                "unbuyable_count": 0,
                "hit_count": 1,
                "evaluated_hit_count": 3,
                "gross_daily_return": 2.0,
                "daily_return": 2.0,
                "nav": 1.02,
                "drawdown": 0.0,
            },
        ])
    resp2 = client.get("/api/backtest/summary?cost_bps=15")
    assert resp2.status_code == 200
    b2 = resp2.json()
    assert b2["total_days"] == 1
    assert b2["ab_comparison"]["llm_vs_model_top3_filtered"]["overlap_days"] == 1
    assert b2["ab_comparison"]["llm_vs_model_top3_filtered"]["cumulative_return_diff_pct"] == pytest.approx(2.0, abs=1e-3)
    assert b2["points"][0]["llm_return"] == pytest.approx(3.85, abs=1e-3)
    eng.dispose()
