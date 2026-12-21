"""
组合级净值回测（双基准对照）与 LLM 终审 vs 纯模型 Top-3 A/B 评估服务（XUE-20 / F-6 / F-7）。

核心原则：
1. 严格零未来函数：仅使用交易所日历精确下一交易日 ``track_date == next_session(rec_date)``，
   自动忽略跨日错位行；``model_top3_filtered`` 仅依据 T 日特征与涨停明细做可成交性硬过滤。
2. 实盘可买口径：按 T+1 开盘等权买入 → T+1 收盘卖出，剔除 ``is_buyable=0`` 的 T+1 一字涨停股；
   当日有推荐但全部不可买记为空仓日（0.0% 收益、不扣费）；行情缺失记为 ``None`` 绝不伪造。
3. 双基准对照：同期「全买涨停池基准」（同口径 T+1 开盘可买等权）与「沪深 300 基准」（同期指数收盘涨跌幅）。
4. 全部数据库写入经 ``BacktestRepository`` 执行，不改动原有 ``track_results`` 历史证据。
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import date as Date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd
from loguru import logger

from app.external.akshare_client import fetch_index_daily, fetch_stock_daily
from app.repository import session_scope
from app.repository.backtest_repo import BacktestRepository
from app.repository.limit_up_repo import LimitUpRepository
from app.schemas.responses import (
    BacktestABComparison,
    BacktestABDiff,
    BacktestPoint,
    BacktestStrategyMetrics,
    BacktestSummary,
)
from app.services.track_service import get_limit_up_threshold
from app.services.tradability_filter import evaluate_tradability
from app.utils.market_calendar import is_session, next_session

STRATEGY_LLM = "llm"
STRATEGY_MODEL_TOP3_FILTERED = "model_top3_filtered"
STRATEGY_MODEL_TOP3_RAW = "model_top3_raw"
STRATEGY_BENCH_LIMIT_UP = "benchmark_limit_up"
STRATEGY_BENCH_CSI300 = "benchmark_csi300"

STRATEGY_ORDER = (
    STRATEGY_LLM,
    STRATEGY_MODEL_TOP3_FILTERED,
    STRATEGY_MODEL_TOP3_RAW,
    STRATEGY_BENCH_LIMIT_UP,
    STRATEGY_BENCH_CSI300,
)

STRATEGY_LABELS = {
    STRATEGY_LLM: "LLM 精选",
    STRATEGY_MODEL_TOP3_FILTERED: "纯模型 Top-3 (可买过滤)",
    STRATEGY_MODEL_TOP3_RAW: "纯模型 Top-3 (原始)",
    STRATEGY_BENCH_LIMIT_UP: "全买涨停池基准",
    STRATEGY_BENCH_CSI300: "沪深 300 基准",
}


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def _parse_row_date(val: Any) -> Optional[Date]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, Date):
        return val
    text = str(val).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _select_bar_from_df(df: Optional[pd.DataFrame], target_date: Date) -> Optional[dict]:
    if df is None or df.empty:
        return None
    date_col = next((c for c in ("date", "日期", "trade_date") if c in df.columns), None)
    row = None
    if date_col is not None:
        for _, candidate in df.iterrows():
            if _parse_row_date(candidate.get(date_col)) == target_date:
                row = candidate
                break
        if row is None:
            return None
    else:
        if len(df) != 1:
            return None
        row = df.iloc[0]

    return {
        "open": _safe_float(row.get("open")),
        "high": _safe_float(row.get("high")),
        "low": _safe_float(row.get("low")),
        "close": _safe_float(row.get("close")),
        "pre_close": _safe_float(row.get("pre_close")),
    }


def evaluate_t1_quote(
    stock_code: str,
    stock_name: str,
    quote: Optional[dict],
    limit_up_codes: Optional[set] = None,
    fallback_pre_close: Optional[float] = None,
) -> dict:
    """
    按与 TrackService 严格一致的口径计算单只股票在 T+1 的收益、可买性与涨停命中。
    """
    threshold = get_limit_up_threshold(stock_code, stock_name)
    if not quote:
        return {
            "open_price": None,
            "high_price": None,
            "close_price": None,
            "low_price": None,
            "max_return": None,
            "close_return": None,
            "open_max_return": None,
            "open_close_return": None,
            "is_buyable": None,
            "buyability_reason": "missing_quote",
            "is_hit": None,
        }

    open_p = _safe_float(quote.get("open"))
    high_p = _safe_float(quote.get("high"))
    low_p = _safe_float(quote.get("low"))
    close_p = _safe_float(quote.get("close"))
    pre_close = _safe_float(quote.get("pre_close"))
    if (pre_close is None or pre_close <= 0) and fallback_pre_close and fallback_pre_close > 0:
        pre_close = float(fallback_pre_close)

    max_ret = None
    close_ret = None
    is_hit = None
    if pre_close and pre_close > 0:
        if high_p is not None:
            max_ret = round((high_p - pre_close) / pre_close * 100.0, 2)
        if close_p is not None:
            close_ret = round((close_p - pre_close) / pre_close * 100.0, 2)
            is_hit = 1 if close_ret >= threshold else 0
    elif limit_up_codes is not None:
        is_hit = 1 if stock_code in limit_up_codes else 0

    open_max_ret = None
    open_close_ret = None
    if open_p is None or open_p <= 0:
        is_buyable = 0
        buyability_reason = "invalid_open_price"
    else:
        opened_at_limit = bool(
            pre_close
            and pre_close > 0
            and (open_p - pre_close) / pre_close * 100.0 >= threshold
        )
        never_broke_below_open = (
            low_p is not None and low_p >= open_p - 1e-6
        ) or (
            low_p is None
            and high_p is not None
            and close_p is not None
            and abs(open_p - high_p) <= 1e-6
            and abs(open_p - close_p) <= 1e-6
        )
        if opened_at_limit and never_broke_below_open:
            is_buyable = 0
            buyability_reason = "t1_one_word_limit_up"
        else:
            is_buyable = 1
            buyability_reason = "buyable_reopened" if opened_at_limit else "buyable"
            if high_p is not None:
                open_max_ret = round((high_p - open_p) / open_p * 100.0, 2)
            if close_p is not None:
                open_close_ret = round((close_p - open_p) / open_p * 100.0, 2)

    return {
        "open_price": open_p,
        "high_price": high_p,
        "close_price": close_p,
        "low_price": low_p,
        "max_return": max_ret,
        "close_return": close_ret,
        "open_max_return": open_max_ret,
        "open_close_return": open_close_ret,
        "is_buyable": is_buyable,
        "buyability_reason": buyability_reason,
        "is_hit": is_hit,
    }


def _load_duckdb_bars_for_dates(
    duckdb_path: str,
    dates: Sequence[Date],
    codes: Iterable[str],
) -> Dict[Tuple[Date, str], dict]:
    """只读读取本地 DuckDB 历史日线表（可选离线回放加速，绝不写入）。"""
    path = Path(duckdb_path)
    code_list = sorted({c for c in codes if c})
    date_list = sorted({d for d in dates if d is not None})
    if not path.is_file() or not code_list or not date_list:
        return {}
    import duckdb

    con = duckdb.connect(str(path), read_only=True)
    try:
        date_strs = [d.isoformat() for d in date_list]
        rows = con.execute(
            """
            SELECT CAST(trade_date AS VARCHAR) AS td,
                   split_part(thscode, '.', 1) AS code,
                   open_price, high_price, low_price, close_price
            FROM bars
            WHERE CAST(trade_date AS VARCHAR) = ANY(?)
              AND split_part(thscode, '.', 1) = ANY(?)
            """,
            [date_strs, code_list],
        ).fetchall()
    finally:
        con.close()

    out: Dict[Tuple[Date, str], dict] = {}
    for td_str, code, op, hp, lp, cp in rows:
        d = _parse_row_date(td_str)
        if d is None or not code:
            continue
        out[(d, str(code).strip().zfill(6))] = {
            "open": _safe_float(op),
            "high": _safe_float(hp),
            "low": _safe_float(lp),
            "close": _safe_float(cp),
            "pre_close": None,
        }
    return out


def _aggregate_day_items(items: Sequence[dict], cost_bps: float) -> dict:
    """将单日个股 T+1 评估结果聚合为组合日频记录（净值与回撤在外层递推）。"""
    total = len(items)
    buyable_rets = [
        float(it["open_close_return"])
        for it in items
        if it.get("is_buyable") == 1 and it.get("open_close_return") is not None
    ]
    buyable_count = len(buyable_rets)
    unbuyable_count = sum(1 for it in items if it.get("is_buyable") == 0)
    eval_hits = [it for it in items if it.get("is_hit") is not None]
    hit_count = sum(1 for it in eval_hits if it.get("is_hit") == 1)
    legacy_closes = [
        float(it["close_return"]) for it in items if it.get("close_return") is not None
    ]
    legacy_close_ret = (
        round(sum(legacy_closes) / len(legacy_closes), 4) if legacy_closes else None
    )

    if buyable_count > 0:
        gross_ret = round(sum(buyable_rets) / buyable_count, 4)
        net_ret = round(gross_ret - float(cost_bps) / 100.0, 4)
    elif unbuyable_count > 0:
        # 当日有标的但全部一字板买不进：真实持现空仓（0% 收益，零交易成本）
        gross_ret = 0.0
        net_ret = 0.0
    else:
        gross_ret = None
        net_ret = None

    return {
        "total_count": total,
        "buyable_count": buyable_count,
        "unbuyable_count": unbuyable_count,
        "hit_count": hit_count,
        "evaluated_hit_count": len(eval_hits),
        "gross_daily_return": gross_ret,
        "daily_return": net_ret,
        "legacy_close_return": legacy_close_ret,
    }


def _compute_nav_and_mdd(returns: Sequence[Optional[float]]) -> Tuple[List[float], List[float], float, float]:
    """按严格时间升序递推净值与峰值回撤。"""
    nav = 1.0
    peak = 1.0
    navs: List[float] = []
    dds: List[float] = []
    min_dd = 0.0
    for ret in returns:
        if ret is not None:
            nav = nav * (1.0 + ret / 100.0)
            if nav > peak:
                peak = nav
        dd = (nav / peak - 1.0) * 100.0 if peak > 0 else 0.0
        if dd < min_dd:
            min_dd = dd
        navs.append(round(nav, 6))
        dds.append(round(dd, 4))
    return navs, dds, round(nav, 6), round(min_dd, 4)


def _compute_strategy_metrics(
    strategy: str,
    rows: Sequence[dict],
    limit_up_cum_ret: Optional[float],
    csi300_cum_ret: Optional[float],
) -> BacktestStrategyMetrics:
    """从按 rec_date 升序排列的日频记录计算单策略汇总指标。"""
    sorted_rows = sorted(rows, key=lambda r: (r["rec_date"], r["track_date"]))
    evaluated = [r for r in sorted_rows if r.get("daily_return") is not None]
    active = [r for r in evaluated if r.get("buyable_count", 0) > 0]
    cash_days = sum(
        1 for r in evaluated if r.get("buyable_count", 0) == 0 and r.get("unbuyable_count", 0) > 0
    )

    _, _, final_nav, max_dd = _compute_nav_and_mdd([r.get("daily_return") for r in sorted_rows])
    cum_ret = round((final_nav - 1.0) * 100.0, 4)

    active_rets = [float(r["daily_return"]) for r in active]
    wins = [x for x in active_rets if x > 0]
    losses = [x for x in active_rets if x < 0]
    win_rate = round(len(wins) / len(active_rets), 4) if active_rets else None
    avg_daily = round(sum(active_rets) / len(active_rets), 4) if active_rets else None
    if wins and losses:
        avg_win = sum(wins) / len(wins)
        avg_loss = abs(sum(losses) / len(losses))
        pl_ratio = round(avg_win / avg_loss, 4) if avg_loss > 0 else None
    else:
        pl_ratio = None

    total_picks = sum(int(r.get("total_count", 0)) for r in sorted_rows)
    buyable_picks = sum(int(r.get("buyable_count", 0)) for r in sorted_rows)
    unbuyable_picks = sum(int(r.get("unbuyable_count", 0)) for r in sorted_rows)
    hit_count = sum(int(r.get("hit_count", 0)) for r in sorted_rows)
    eval_hit_count = sum(int(r.get("evaluated_hit_count", 0)) for r in sorted_rows)
    hit_rate = round(hit_count / eval_hit_count, 4) if eval_hit_count > 0 else None

    excess_lu = None
    if strategy != STRATEGY_BENCH_LIMIT_UP and limit_up_cum_ret is not None and evaluated:
        excess_lu = round(cum_ret - limit_up_cum_ret, 4)
    excess_csi = None
    if strategy != STRATEGY_BENCH_CSI300 and csi300_cum_ret is not None and evaluated:
        excess_csi = round(cum_ret - csi300_cum_ret, 4)

    return BacktestStrategyMetrics(
        strategy=strategy,
        label=STRATEGY_LABELS.get(strategy, strategy),
        trading_days=len(evaluated),
        active_days=len(active),
        cash_days=cash_days,
        total_picks=total_picks,
        buyable_picks=buyable_picks,
        unbuyable_picks=unbuyable_picks,
        hit_count=hit_count,
        evaluated_hit_count=eval_hit_count,
        hit_rate=hit_rate,
        final_nav=final_nav,
        cumulative_return_pct=cum_ret,
        max_drawdown_pct=max_dd,
        win_rate=win_rate,
        profit_loss_ratio=pl_ratio,
        avg_daily_return_pct=avg_daily,
        excess_vs_limit_up_pct=excess_lu,
        excess_vs_csi300_pct=excess_csi,
    )


def _compute_ab_diff(
    llm_by_date: Dict[str, dict],
    base_by_date: Dict[str, dict],
    baseline_strategy: str,
) -> BacktestABDiff:
    """严格在双方同时存在有效日收益的重叠交易日上计算 LLM vs 纯模型差异。"""
    overlap = sorted(
        d for d in (set(llm_by_date.keys()) & set(base_by_date.keys()))
        if llm_by_date[d].get("daily_return") is not None
        and base_by_date[d].get("daily_return") is not None
    )
    if not overlap:
        return BacktestABDiff(baseline_strategy=baseline_strategy, overlap_days=0)

    llm_rows = [llm_by_date[d] for d in overlap]
    base_rows = [base_by_date[d] for d in overlap]

    llm_rets = [float(r["daily_return"]) for r in llm_rows]
    base_rets = [float(r["daily_return"]) for r in base_rows]
    _, _, llm_nav, llm_mdd = _compute_nav_and_mdd(llm_rets)
    _, _, base_nav, base_mdd = _compute_nav_and_mdd(base_rets)
    llm_cum = round((llm_nav - 1.0) * 100.0, 4)
    base_cum = round((base_nav - 1.0) * 100.0, 4)

    llm_active = [float(r["daily_return"]) for r in llm_rows if r.get("buyable_count", 0) > 0]
    base_active = [float(r["daily_return"]) for r in base_rows if r.get("buyable_count", 0) > 0]
    llm_wr = len([x for x in llm_active if x > 0]) / len(llm_active) if llm_active else None
    base_wr = len([x for x in base_active if x > 0]) / len(base_active) if base_active else None
    wr_diff = round(llm_wr - base_wr, 4) if (llm_wr is not None and base_wr is not None) else None

    llm_eval_h = sum(int(r.get("evaluated_hit_count", 0)) for r in llm_rows)
    base_eval_h = sum(int(r.get("evaluated_hit_count", 0)) for r in base_rows)
    llm_hr = sum(int(r.get("hit_count", 0)) for r in llm_rows) / llm_eval_h if llm_eval_h > 0 else None
    base_hr = sum(int(r.get("hit_count", 0)) for r in base_rows) / base_eval_h if base_eval_h > 0 else None
    hr_diff = round(llm_hr - base_hr, 4) if (llm_hr is not None and base_hr is not None) else None

    avg_diff = round((sum(llm_rets) / len(llm_rets)) - (sum(base_rets) / len(base_rets)), 4)
    # MDD 为负数（如 LLM -2.0%，基线 -5.0%），差值 +3.0% 表示 LLM 回撤控制更优
    mdd_diff = round(llm_mdd - base_mdd, 4)

    return BacktestABDiff(
        baseline_strategy=baseline_strategy,
        overlap_days=len(overlap),
        llm_cumulative_return_pct=llm_cum,
        baseline_cumulative_return_pct=base_cum,
        cumulative_return_diff_pct=round(llm_cum - base_cum, 4),
        avg_daily_return_diff_pct=avg_diff,
        win_rate_diff=wr_diff,
        hit_rate_diff=hr_diff,
        max_drawdown_diff_pct=mdd_diff,
    )


def build_backtest_summary_from_rows(
    rows: Sequence[dict],
    cost_bps: float,
    start_date: Optional[Date] = None,
    end_date: Optional[Date] = None,
) -> BacktestSummary:
    """将按策略分组的日频回测记录汇总为标准 BacktestSummary 契约对象。"""
    if not rows:
        return BacktestSummary(
            start_date=start_date.isoformat() if start_date else "",
            end_date=end_date.isoformat() if end_date else "",
            cost_bps=float(cost_bps),
            total_days=0,
            strategies=[],
            ab_comparison=BacktestABComparison(
                llm_vs_model_top3_filtered=BacktestABDiff(baseline_strategy=STRATEGY_MODEL_TOP3_FILTERED),
                llm_vs_model_top3_raw=BacktestABDiff(baseline_strategy=STRATEGY_MODEL_TOP3_RAW),
            ),
            points=[],
        )

    by_strategy: Dict[str, Dict[str, dict]] = {s: {} for s in STRATEGY_ORDER}
    date_to_track: Dict[str, str] = {}
    for r in rows:
        s = r["strategy"]
        rd = r["rec_date"].isoformat() if isinstance(r["rec_date"], Date) else str(r["rec_date"])
        td = r["track_date"].isoformat() if isinstance(r["track_date"], Date) else str(r["track_date"])
        date_to_track[rd] = td
        if s in by_strategy:
            by_strategy[s][rd] = {**r, "rec_date": rd, "track_date": td}

    all_dates = sorted(date_to_track.keys())

    # 先按所选区间重新递推净值与回撤（确保局部日期切片起点归一化到 NAV=1.0）
    recomputed_by_strategy: Dict[str, Dict[str, dict]] = {}
    for s in STRATEGY_ORDER:
        s_rows = [by_strategy[s][d] for d in all_dates if d in by_strategy[s]]
        navs, dds, _, _ = _compute_nav_and_mdd([r.get("daily_return") for r in s_rows])
        recomputed_by_strategy[s] = {}
        for r, nv, dd in zip(s_rows, navs, dds):
            recomputed_by_strategy[s][r["rec_date"]] = {**r, "nav": nv, "drawdown": dd}

    # 先算双基准累计收益供超额计算
    lu_rows = list(recomputed_by_strategy[STRATEGY_BENCH_LIMIT_UP].values())
    csi_rows = list(recomputed_by_strategy[STRATEGY_BENCH_CSI300].values())
    lu_eval = [r for r in lu_rows if r.get("daily_return") is not None]
    csi_eval = [r for r in csi_rows if r.get("daily_return") is not None]
    lu_cum = round((lu_rows[-1]["nav"] - 1.0) * 100.0, 4) if lu_eval else None
    csi_cum = round((csi_rows[-1]["nav"] - 1.0) * 100.0, 4) if csi_eval else None

    strategies = [
        _compute_strategy_metrics(
            s,
            list(recomputed_by_strategy[s].values()),
            limit_up_cum_ret=lu_cum,
            csi300_cum_ret=csi_cum,
        )
        for s in STRATEGY_ORDER
    ]

    ab_comparison = BacktestABComparison(
        llm_vs_model_top3_filtered=_compute_ab_diff(
            recomputed_by_strategy[STRATEGY_LLM],
            recomputed_by_strategy[STRATEGY_MODEL_TOP3_FILTERED],
            STRATEGY_MODEL_TOP3_FILTERED,
        ),
        llm_vs_model_top3_raw=_compute_ab_diff(
            recomputed_by_strategy[STRATEGY_LLM],
            recomputed_by_strategy[STRATEGY_MODEL_TOP3_RAW],
            STRATEGY_MODEL_TOP3_RAW,
        ),
    )

    points: List[BacktestPoint] = []
    for rd in all_dates:
        llm_r = recomputed_by_strategy[STRATEGY_LLM].get(rd)
        m_f = recomputed_by_strategy[STRATEGY_MODEL_TOP3_FILTERED].get(rd)
        m_raw = recomputed_by_strategy[STRATEGY_MODEL_TOP3_RAW].get(rd)
        lu_r = recomputed_by_strategy[STRATEGY_BENCH_LIMIT_UP].get(rd)
        csi_r = recomputed_by_strategy[STRATEGY_BENCH_CSI300].get(rd)
        points.append(
            BacktestPoint(
                rec_date=rd,
                track_date=date_to_track[rd],
                llm_nav=llm_r["nav"] if llm_r and llm_r.get("daily_return") is not None else None,
                llm_return=llm_r.get("daily_return") if llm_r else None,
                llm_buyable=int(llm_r.get("buyable_count", 0)) if llm_r else 0,
                llm_unbuyable=int(llm_r.get("unbuyable_count", 0)) if llm_r else 0,
                model_top3_nav=m_f["nav"] if m_f and m_f.get("daily_return") is not None else None,
                model_top3_return=m_f.get("daily_return") if m_f else None,
                model_top3_buyable=int(m_f.get("buyable_count", 0)) if m_f else 0,
                model_top3_raw_nav=m_raw["nav"] if m_raw and m_raw.get("daily_return") is not None else None,
                model_top3_raw_return=m_raw.get("daily_return") if m_raw else None,
                limit_up_nav=lu_r["nav"] if lu_r and lu_r.get("daily_return") is not None else None,
                limit_up_return=lu_r.get("daily_return") if lu_r else None,
                csi300_nav=csi_r["nav"] if csi_r and csi_r.get("daily_return") is not None else None,
                csi300_return=csi_r.get("daily_return") if csi_r else None,
            )
        )

    return BacktestSummary(
        start_date=all_dates[0],
        end_date=all_dates[-1],
        cost_bps=float(cost_bps),
        total_days=len(all_dates),
        strategies=strategies,
        ab_comparison=ab_comparison,
        points=points,
    )


class BacktestService:
    """组合级双基准回测与 LLM vs 纯模型 Top-3 对照服务。"""

    def __init__(self, session_scope_fn: Optional[Callable] = None):
        self._session_scope_fn = session_scope_fn

    def _session_scope(self):
        fn = self._session_scope_fn or session_scope
        return fn()

    def _resolve_stock_quote(
        self,
        code: str,
        track_date: Date,
        hub_map: Dict[str, dict],
        duckdb_bars: Dict[Tuple[Date, str], dict],
        rec_date: Date,
        limit_up_close_map: Dict[str, Optional[float]],
        allow_network: bool,
        quote_fetcher: Optional[Callable[[str, str], pd.DataFrame]],
        mem_cache: Dict[Tuple[Date, str], Optional[dict]],
    ) -> Optional[dict]:
        cache_key = (track_date, code)
        if cache_key in mem_cache:
            return mem_cache[cache_key]

        quote = None
        if code in hub_map:
            quote = dict(hub_map[code])
        elif (track_date, code) in duckdb_bars:
            quote = dict(duckdb_bars[(track_date, code)])
            if quote.get("pre_close") is None:
                prev_bar = duckdb_bars.get((rec_date, code))
                if prev_bar and prev_bar.get("close"):
                    quote["pre_close"] = prev_bar["close"]
        elif quote_fetcher is not None:
            df = quote_fetcher(code, track_date.strftime("%Y%m%d"))
            quote = _select_bar_from_df(df, track_date)
        elif allow_network:
            df = fetch_stock_daily(code, track_date.strftime("%Y%m%d"))
            quote = _select_bar_from_df(df, track_date)

        if quote is not None and (quote.get("pre_close") is None or quote.get("pre_close", 0) <= 0):
            lu_close = limit_up_close_map.get(code)
            if lu_close and lu_close > 0:
                quote["pre_close"] = lu_close

        mem_cache[cache_key] = quote
        return quote

    def track_model_top_n(
        self,
        rec_date: Date,
        top_n: int = 3,
        *,
        allow_network: bool = False,
        quote_fetcher: Optional[Callable[[str, str], pd.DataFrame]] = None,
        duckdb_path: Optional[str] = None,
    ) -> int:
        """为单个推荐日追踪纯模型 Top-N（可买过滤版 + 原始版）T+1 表现并入库。"""
        if not is_session(rec_date):
            return 0
        track_date = next_session(rec_date)
        if track_date is None:
            return 0

        with self._session_scope() as session:
            repo = BacktestRepository(session)
            preds = repo.get_predictions_by_date(rec_date)
            if not preds:
                return 0
            limit_up_repo = LimitUpRepository(session)
            obs = limit_up_repo.get_limit_up_observation(track_date)
            limit_up_codes = set(obs.codes or ()) if obs.complete else None

            feat_map = repo.get_features_map_by_date(rec_date)
            lu_list = repo.get_limit_up_by_date(rec_date)
            lu_map = {r.stock_code: r for r in lu_list}
            lu_close_map = {r.stock_code: _safe_float(r.close_price) for r in lu_list}

            raw_picks = preds[:top_n]
            filtered_picks = []
            for p in preds:
                tr = evaluate_tradability(feat_map.get(p.stock_code), lu_map.get(p.stock_code))
                if tr.tradable:
                    filtered_picks.append(p)
                    if len(filtered_picks) >= top_n:
                        break

            needed_codes = sorted({p.stock_code for p in raw_picks} | {p.stock_code for p in filtered_picks})
            hub_map = repo.get_hub_daily_bars_map(track_date, needed_codes)
            duckdb_bars = (
                _load_duckdb_bars_for_dates(duckdb_path, [rec_date, track_date], needed_codes)
                if duckdb_path
                else {}
            )
            # 也复用同日 track_results 已有完整 OHLC
            existing_tr = {r.stock_code: r for r in repo.get_track_results_by_rec_date(rec_date)}
            mem_cache: Dict[Tuple[Date, str], Optional[dict]] = {}

            rows_to_save: List[dict] = []
            for strategy, picks in (
                (STRATEGY_MODEL_TOP3_FILTERED, filtered_picks),
                (STRATEGY_MODEL_TOP3_RAW, raw_picks),
            ):
                for idx, pred in enumerate(picks, start=1):
                    code = pred.stock_code
                    quote = self._resolve_stock_quote(
                        code,
                        track_date,
                        hub_map,
                        duckdb_bars,
                        rec_date,
                        lu_close_map,
                        allow_network=allow_network,
                        quote_fetcher=quote_fetcher,
                        mem_cache=mem_cache,
                    )
                    if quote is None and code in existing_tr:
                        tr_row = existing_tr[code]
                        if tr_row.open_price is not None and tr_row.close_price is not None:
                            inferred_pre = lu_close_map.get(code)
                            if (
                                (inferred_pre is None or inferred_pre <= 0)
                                and tr_row.close_return is not None
                                and (1.0 + tr_row.close_return / 100.0) > 0
                            ):
                                inferred_pre = tr_row.close_price / (1.0 + tr_row.close_return / 100.0)
                            quote = {
                                "open": tr_row.open_price,
                                "high": tr_row.high_price,
                                "low": tr_row.low_price,
                                "close": tr_row.close_price,
                                "pre_close": inferred_pre,
                            }

                    ev = evaluate_t1_quote(
                        code,
                        pred.stock_name,
                        quote,
                        limit_up_codes=limit_up_codes,
                        fallback_pre_close=lu_close_map.get(code),
                    )
                    rows_to_save.append({
                        "rec_date": rec_date,
                        "track_date": track_date,
                        "strategy": strategy,
                        "stock_code": code,
                        "stock_name": pred.stock_name,
                        "model_prob": float(pred.limit_up_prob),
                        "rank": idx,
                        **ev,
                    })

            return repo.save_ab_track_results(rows_to_save)

    def run_backtest(
        self,
        start_date: Optional[Date] = None,
        end_date: Optional[Date] = None,
        *,
        cost_bps_list: Tuple[float, ...] = (0.0, 15.0),
        top_n: int = 3,
        allow_network: bool = False,
        quote_fetcher: Optional[Callable[[str, str], pd.DataFrame]] = None,
        index_fetcher: Optional[Callable[[str, str, str], pd.DataFrame]] = None,
        duckdb_path: Optional[str] = None,
        recompute_ab: bool = True,
    ) -> BacktestSummary:
        """
        运行完整组合级双基准回测与 LLM vs 纯模型 A/B 对照，并落表 ``backtest_daily``。
        """
        with self._session_scope() as session:
            repo = BacktestRepository(session)
            eval_dates = repo.get_distinct_eval_dates(start_date, end_date)
            if not eval_dates:
                return build_backtest_summary_from_rows([], cost_bps_list[0], start_date, end_date)

            # 预加载 DuckDB 历史日线（仅在显式提供 duckdb_path 时只读加载一次，极大提升全历史速度）
            all_needed_dates = set()
            all_needed_codes = set()
            date_meta: Dict[Date, dict] = {}

            for rec_date in eval_dates:
                track_date = next_session(rec_date)
                if track_date is None:
                    continue
                recs = repo.get_recommendations_by_date(rec_date)
                tr_rows = repo.get_track_results_by_rec_date(rec_date)
                preds = repo.get_predictions_by_date(rec_date)
                lu_list = repo.get_limit_up_by_date(rec_date)
                feat_map = repo.get_features_map_by_date(rec_date)
                date_meta[rec_date] = {
                    "track_date": track_date,
                    "recs": recs,
                    "track_results": tr_rows,
                    "preds": preds,
                    "limit_up": lu_list,
                    "feat_map": feat_map,
                }
                all_needed_dates.add(rec_date)
                all_needed_dates.add(track_date)
                for r in recs:
                    all_needed_codes.add(r.stock_code)
                for r in tr_rows:
                    all_needed_codes.add(r.stock_code)
                for r in preds[: max(top_n * 4, 20)]:
                    all_needed_codes.add(r.stock_code)
                for r in lu_list:
                    all_needed_codes.add(r.stock_code)

            duckdb_bars = (
                _load_duckdb_bars_for_dates(duckdb_path, sorted(all_needed_dates), all_needed_codes)
                if duckdb_path
                else {}
            )

            # 加载/获取沪深 300 日线收益映射（优先本次 fetcher/network，缺省保留库内已有缓存）
            csi300_map: Dict[Date, float] = {}
            cached_csi = repo.get_cached_benchmark_returns(STRATEGY_BENCH_CSI300, cost_bps=0.0)
            for (_, td), ret in cached_csi.items():
                csi300_map[td] = ret

            track_dates = sorted({m["track_date"] for m in date_meta.values()})
            if track_dates and (index_fetcher is not None or allow_network):
                idx_start = track_dates[0].strftime("%Y%m%d")
                idx_end = track_dates[-1].strftime("%Y%m%d")
                idx_df = (
                    index_fetcher("sh000300", idx_start, idx_end)
                    if index_fetcher is not None
                    else fetch_index_daily("sh000300", idx_start, idx_end)
                )
                if idx_df is not None and not idx_df.empty:
                    for _, row in idx_df.iterrows():
                        d = _parse_row_date(row.get("date"))
                        pct = _safe_float(row.get("pct_change"))
                        if d is not None and pct is not None:
                            csi300_map[d] = round(pct, 4)

            limit_up_repo = LimitUpRepository(session)
            mem_cache: Dict[Tuple[Date, str], Optional[dict]] = {}
            ab_existing = {}
            for ab in repo.get_ab_track_results(start_date, end_date):
                ab_existing.setdefault((ab.rec_date, ab.strategy), []).append(ab)

            per_date_items: Dict[str, List[Tuple[Date, Date, dict]]] = {s: [] for s in STRATEGY_ORDER}
            ab_rows_to_save: List[dict] = []

            for rec_date in sorted(date_meta.keys()):
                meta = date_meta[rec_date]
                track_date: Date = meta["track_date"]
                lu_list = meta["limit_up"]
                lu_map = {r.stock_code: r for r in lu_list}
                lu_close_map = {r.stock_code: _safe_float(r.close_price) for r in lu_list}
                obs = limit_up_repo.get_limit_up_observation(track_date)
                t1_lu_codes = set(obs.codes or ()) if obs.complete else None

                day_codes = sorted(
                    {r.stock_code for r in meta["recs"]}
                    | {r.stock_code for r in meta["track_results"]}
                    | {r.stock_code for r in meta["preds"][: max(top_n * 4, 20)]}
                    | {r.stock_code for r in lu_list}
                )
                hub_map = repo.get_hub_daily_bars_map(track_date, day_codes)

                # --- 1) LLM 策略（优先用已有 track_results，老数据缺新列时离线无损重算可买性） ---
                llm_items: List[dict] = []
                tr_rows = meta["track_results"]
                if tr_rows:
                    for tr in tr_rows:
                        if tr.is_buyable is not None:
                            llm_items.append({
                                "stock_code": tr.stock_code,
                                "open_close_return": tr.open_close_return,
                                "close_return": tr.close_return,
                                "is_buyable": tr.is_buyable,
                                "is_hit": tr.is_hit,
                            })
                        else:
                            # 老版本 track_results 缺 is_buyable / low_price：优先补真实日线，否则用已有 OHLC 无损推算
                            quote = self._resolve_stock_quote(
                                tr.stock_code,
                                track_date,
                                hub_map,
                                duckdb_bars,
                                rec_date,
                                lu_close_map,
                                allow_network=False,
                                quote_fetcher=quote_fetcher,
                                mem_cache=mem_cache,
                            )
                            if quote is None and tr.open_price is not None and tr.close_price is not None:
                                inferred_pre = lu_close_map.get(tr.stock_code)
                                if (
                                    (inferred_pre is None or inferred_pre <= 0)
                                    and tr.close_return is not None
                                    and (1.0 + tr.close_return / 100.0) > 0
                                ):
                                    inferred_pre = tr.close_price / (1.0 + tr.close_return / 100.0)
                                quote = {
                                    "open": tr.open_price,
                                    "high": tr.high_price,
                                    "low": tr.low_price,
                                    "close": tr.close_price,
                                    "pre_close": inferred_pre,
                                }
                            ev = evaluate_t1_quote(
                                tr.stock_code,
                                tr.stock_name,
                                quote,
                                limit_up_codes=t1_lu_codes,
                                fallback_pre_close=lu_close_map.get(tr.stock_code),
                            )
                            if ev["is_hit"] is None and tr.is_hit is not None:
                                ev["is_hit"] = tr.is_hit
                            if ev["close_return"] is None and tr.close_return is not None:
                                ev["close_return"] = tr.close_return
                            llm_items.append(ev)
                elif meta["recs"]:
                    for rec in meta["recs"]:
                        quote = self._resolve_stock_quote(
                            rec.stock_code,
                            track_date,
                            hub_map,
                            duckdb_bars,
                            rec_date,
                            lu_close_map,
                            allow_network=allow_network,
                            quote_fetcher=quote_fetcher,
                            mem_cache=mem_cache,
                        )
                        if quote is not None:
                            llm_items.append(
                                evaluate_t1_quote(
                                    rec.stock_code,
                                    rec.stock_name,
                                    quote,
                                    limit_up_codes=t1_lu_codes,
                                    fallback_pre_close=lu_close_map.get(rec.stock_code),
                                )
                            )

                # --- 2) 纯模型 Top-3（可买过滤版 + 原始版） ---
                preds = meta["preds"]
                feat_map = meta["feat_map"]
                raw_picks = preds[:top_n]
                filtered_picks = []
                for p in preds:
                    tr_eval = evaluate_tradability(feat_map.get(p.stock_code), lu_map.get(p.stock_code))
                    if tr_eval.tradable:
                        filtered_picks.append(p)
                        if len(filtered_picks) >= top_n:
                            break

                tr_by_code = {r.stock_code: r for r in tr_rows}
                ab_items_by_strategy: Dict[str, List[dict]] = {
                    STRATEGY_MODEL_TOP3_FILTERED: [],
                    STRATEGY_MODEL_TOP3_RAW: [],
                }
                for strategy, picks in (
                    (STRATEGY_MODEL_TOP3_FILTERED, filtered_picks),
                    (STRATEGY_MODEL_TOP3_RAW, raw_picks),
                ):
                    saved_rows = ab_existing.get((rec_date, strategy), [])
                    if saved_rows and not recompute_ab:
                        ab_items_by_strategy[strategy] = [
                            {
                                "open_close_return": r.open_close_return,
                                "close_return": r.close_return,
                                "is_buyable": r.is_buyable,
                                "is_hit": r.is_hit,
                            }
                            for r in saved_rows
                        ]
                        continue
                    for idx, pred in enumerate(picks, start=1):
                        code = pred.stock_code
                        quote = self._resolve_stock_quote(
                            code,
                            track_date,
                            hub_map,
                            duckdb_bars,
                            rec_date,
                            lu_close_map,
                            allow_network=allow_network,
                            quote_fetcher=quote_fetcher,
                            mem_cache=mem_cache,
                        )
                        if quote is None and code in tr_by_code:
                            tr_row = tr_by_code[code]
                            if tr_row.open_price is not None and tr_row.close_price is not None:
                                inferred_pre = lu_close_map.get(code)
                                if (
                                    (inferred_pre is None or inferred_pre <= 0)
                                    and tr_row.close_return is not None
                                    and (1.0 + tr_row.close_return / 100.0) > 0
                                ):
                                    inferred_pre = tr_row.close_price / (1.0 + tr_row.close_return / 100.0)
                                quote = {
                                    "open": tr_row.open_price,
                                    "high": tr_row.high_price,
                                    "low": tr_row.low_price,
                                    "close": tr_row.close_price,
                                    "pre_close": inferred_pre,
                                }
                        ev = evaluate_t1_quote(
                            code,
                            pred.stock_name,
                            quote,
                            limit_up_codes=t1_lu_codes,
                            fallback_pre_close=lu_close_map.get(code),
                        )
                        ab_items_by_strategy[strategy].append(ev)
                        ab_rows_to_save.append({
                            "rec_date": rec_date,
                            "track_date": track_date,
                            "strategy": strategy,
                            "stock_code": code,
                            "stock_name": pred.stock_name,
                            "model_prob": float(pred.limit_up_prob),
                            "rank": idx,
                            **ev,
                        })

                # --- 3) 基准 1：全买涨停池（同口径 T+1 开盘可买等权） ---
                lu_items: List[dict] = []
                for lu in lu_list:
                    quote = self._resolve_stock_quote(
                        lu.stock_code,
                        track_date,
                        hub_map,
                        duckdb_bars,
                        rec_date,
                        lu_close_map,
                        allow_network=allow_network,
                        quote_fetcher=quote_fetcher,
                        mem_cache=mem_cache,
                    )
                    if quote is None and lu.stock_code in tr_by_code:
                        tr_row = tr_by_code[lu.stock_code]
                        if tr_row.open_price is not None and tr_row.close_price is not None:
                            inferred_pre = lu_close_map.get(lu.stock_code)
                            if (
                                (inferred_pre is None or inferred_pre <= 0)
                                and tr_row.close_return is not None
                                and (1.0 + tr_row.close_return / 100.0) > 0
                            ):
                                inferred_pre = tr_row.close_price / (1.0 + tr_row.close_return / 100.0)
                            quote = {
                                "open": tr_row.open_price,
                                "high": tr_row.high_price,
                                "low": tr_row.low_price,
                                "close": tr_row.close_price,
                                "pre_close": inferred_pre,
                            }
                    if quote is not None:
                        lu_items.append(
                            evaluate_t1_quote(
                                lu.stock_code,
                                lu.stock_name,
                                quote,
                                limit_up_codes=t1_lu_codes,
                                fallback_pre_close=lu_close_map.get(lu.stock_code),
                            )
                        )

                # 仅在至少有一个策略或基准有有效行情数据时记入该评估日
                has_any = any(
                    it.get("is_buyable") is not None
                    for it in (
                        llm_items
                        + ab_items_by_strategy[STRATEGY_MODEL_TOP3_FILTERED]
                        + ab_items_by_strategy[STRATEGY_MODEL_TOP3_RAW]
                        + lu_items
                    )
                ) or (track_date in csi300_map)
                if not has_any:
                    continue

                per_date_items[STRATEGY_LLM].append((rec_date, track_date, {"items": llm_items}))
                per_date_items[STRATEGY_MODEL_TOP3_FILTERED].append(
                    (rec_date, track_date, {"items": ab_items_by_strategy[STRATEGY_MODEL_TOP3_FILTERED]})
                )
                per_date_items[STRATEGY_MODEL_TOP3_RAW].append(
                    (rec_date, track_date, {"items": ab_items_by_strategy[STRATEGY_MODEL_TOP3_RAW]})
                )
                per_date_items[STRATEGY_BENCH_LIMIT_UP].append((rec_date, track_date, {"items": lu_items}))
                per_date_items[STRATEGY_BENCH_CSI300].append(
                    (rec_date, track_date, {"csi_ret": csi300_map.get(track_date)})
                )

            if ab_rows_to_save:
                repo.save_ab_track_results(ab_rows_to_save)

            # 对每个 cost_bps 递推净值并幂等落表 backtest_daily
            rows_by_cost: Dict[float, List[dict]] = {}
            for cost_bps in cost_bps_list:
                c_bps = float(cost_bps)
                daily_rows: List[dict] = []
                for strategy in STRATEGY_ORDER:
                    seq = per_date_items[strategy]
                    aggs = []
                    for rec_date, track_date, payload in seq:
                        if strategy == STRATEGY_BENCH_CSI300:
                            csi_ret = payload.get("csi_ret")
                            aggs.append({
                                "rec_date": rec_date,
                                "track_date": track_date,
                                "strategy": strategy,
                                "cost_bps": c_bps,
                                "total_count": 1 if csi_ret is not None else 0,
                                "buyable_count": 1 if csi_ret is not None else 0,
                                "unbuyable_count": 0,
                                "hit_count": 0,
                                "evaluated_hit_count": 0,
                                "gross_daily_return": csi_ret,
                                "daily_return": csi_ret,
                                "legacy_close_return": csi_ret,
                            })
                        else:
                            agg = _aggregate_day_items(payload["items"], cost_bps=c_bps)
                            aggs.append({
                                "rec_date": rec_date,
                                "track_date": track_date,
                                "strategy": strategy,
                                "cost_bps": c_bps,
                                **agg,
                            })

                    navs, dds, _, _ = _compute_nav_and_mdd([a["daily_return"] for a in aggs])
                    for a, nv, dd in zip(aggs, navs, dds):
                        a["nav"] = nv
                        a["drawdown"] = dd
                        daily_rows.append(a)

                if daily_rows:
                    repo.save_backtest_daily(daily_rows)
                rows_by_cost[c_bps] = daily_rows

            primary_cost = float(cost_bps_list[0])
            return build_backtest_summary_from_rows(
                rows_by_cost.get(primary_cost, []),
                cost_bps=primary_cost,
                start_date=start_date,
                end_date=end_date,
            )

    def get_summary(
        self,
        start_date: Optional[Date] = None,
        end_date: Optional[Date] = None,
        cost_bps: float = 0.0,
    ) -> BacktestSummary:
        """
        纯只读查询组合回测与 A/B 对照汇总。

        若指定 ``cost_bps`` 已落表则直接读取；否则由 ``cost_bps=0.0`` 的 ``gross_daily_return``
        确定性扣除交易成本派生，保证任意费率口径一致且零写库副作用。
        """
        req_cost = float(cost_bps)
        with self._session_scope() as session:
            repo = BacktestRepository(session)
            db_rows = repo.get_backtest_daily(start_date, end_date, cost_bps=req_cost)
            derived = False
            if not db_rows and req_cost != 0.0:
                db_rows = repo.get_backtest_daily(start_date, end_date, cost_bps=0.0)
                derived = True

            dict_rows: List[dict] = []
            for r in db_rows:
                gross = r.gross_daily_return
                daily_ret = r.daily_return
                if derived:
                    if r.strategy == STRATEGY_BENCH_CSI300:
                        daily_ret = gross
                    elif r.buyable_count > 0 and gross is not None:
                        daily_ret = round(gross - req_cost / 100.0, 4)
                    elif r.unbuyable_count > 0:
                        daily_ret = 0.0
                    else:
                        daily_ret = None
                dict_rows.append({
                    "rec_date": r.rec_date,
                    "track_date": r.track_date,
                    "strategy": r.strategy,
                    "cost_bps": req_cost,
                    "total_count": r.total_count,
                    "buyable_count": r.buyable_count,
                    "unbuyable_count": r.unbuyable_count,
                    "hit_count": r.hit_count,
                    "evaluated_hit_count": r.evaluated_hit_count,
                    "gross_daily_return": gross,
                    "daily_return": daily_ret,
                    "legacy_close_return": r.legacy_close_return,
                    "nav": r.nav,
                    "drawdown": r.drawdown,
                })

            return build_backtest_summary_from_rows(
                dict_rows, cost_bps=req_cost, start_date=start_date, end_date=end_date
            )

    def sync_after_track(
        self,
        rec_date: Date,
        *,
        quote_fetcher: Optional[Callable[[str, str], pd.DataFrame]] = None,
        allow_network: bool = False,
    ) -> None:
        """盘后 TrackService 完成 LLM 跟踪后，增量同步同日纯模型 Top-3 并刷新 backtest_daily。"""
        try:
            self.track_model_top_n(
                rec_date,
                top_n=3,
                allow_network=allow_network,
                quote_fetcher=quote_fetcher,
            )
            self.run_backtest(
                cost_bps_list=(0.0, 15.0),
                allow_network=False,
                quote_fetcher=quote_fetcher,
                recompute_ab=False,
            )
        except Exception as exc:
            logger.warning(f"Post-track backtest sync skipped for {rec_date}: {exc}")


def _cli() -> None:
    parser = argparse.ArgumentParser(description="运行 StockAdvisor 组合级双基准回测与 A/B 对照 (XUE-20)")
    parser.add_argument("--start", type=str, default=None, help="起始推荐日 YYYY-MM-DD")
    parser.add_argument("--end", type=str, default=None, help="截止推荐日 YYYY-MM-DD")
    parser.add_argument("--duckdb", type=str, default=None, help="可选只读历史 DuckDB 路径")
    parser.add_argument("--allow-network", action="store_true", default=False, help="允许网络拉取缺失个股与沪深 300 日线")
    parser.add_argument("--cost-bps", type=float, default=0.0, help="输出展示费率基点（默认 0，同时落表 0 与 15）")
    args = parser.parse_args()

    from app.models.database import init_db

    init_db()
    start_d = Date.fromisoformat(args.start) if args.start else None
    end_d = Date.fromisoformat(args.end) if args.end else None
    costs = (0.0, 15.0) if args.cost_bps in (0.0, 15.0) else (0.0, 15.0, float(args.cost_bps))
    svc = BacktestService()
    svc.run_backtest(
        start_date=start_d,
        end_date=end_d,
        cost_bps_list=costs,
        allow_network=args.allow_network,
        duckdb_path=args.duckdb,
        recompute_ab=True,
    )
    summary = svc.get_summary(start_date=start_d, end_date=end_d, cost_bps=args.cost_bps)
    print(json.dumps(summary.model_dump(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _cli()
