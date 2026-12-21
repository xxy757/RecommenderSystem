"""
候选股可成交性硬过滤与评级模块。

在把候选股送入 LLM 终审之前，按 T 日是否全天一字板以及封单/流通市值比
做确定性硬过滤，剔除实际上买不进的标的；对可成交标的按换手率和振幅
给出 high/medium/low 评级，供 LLM 参考。
"""

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class TradabilityConfig:
    """可成交性过滤阈值配置。默认值可通过环境变量覆盖。"""

    max_seal_ratio: float = 0.08
    one_word_max_range_pct: float = 0.1
    one_word_max_turnover_pct: float = 2.0
    high_turnover_pct: float = 5.0
    high_range_pct: float = 3.0

    @classmethod
    def from_env(cls) -> "TradabilityConfig":
        """从环境变量构建配置，缺失或非法值回落默认值。"""

        def _float_env(name: str, default: float) -> float:
            raw = os.getenv(name)
            if raw is None or not str(raw).strip():
                return default
            try:
                return float(raw)
            except (TypeError, ValueError):
                return default

        return cls(
            max_seal_ratio=_float_env("TRADABILITY_MAX_SEAL_RATIO", 0.08),
            one_word_max_range_pct=_float_env("TRADABILITY_ONE_WORD_MAX_RANGE_PCT", 0.1),
            one_word_max_turnover_pct=_float_env("TRADABILITY_ONE_WORD_MAX_TURNOVER_PCT", 2.0),
            high_turnover_pct=_float_env("TRADABILITY_HIGH_TURNOVER_PCT", 5.0),
            high_range_pct=_float_env("TRADABILITY_HIGH_RANGE_PCT", 3.0),
        )


@dataclass
class TradabilityResult:
    """单只候选股的可成交性评估结果。"""

    tradable: bool
    rating: str
    rating_label: str
    reject_reasons: List[str] = field(default_factory=list)
    is_one_word: bool = False
    seal_ratio: Optional[float] = None
    turnover_rate: Optional[float] = None


_RATING_LABELS = {
    "high": "高(换手充分)",
    "medium": "中(一般可买)",
    "low": "低(偏紧缩量)",
    "untradable": "不可买",
}


def _get_attr(obj: Any, name: str, default: Any = None) -> Any:
    """同时兼容 ORM 对象与字典的字段读取。"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def evaluate_tradability(
    feature: Any = None,
    limit_up: Any = None,
    config: Optional[TradabilityConfig] = None,
) -> TradabilityResult:
    """
    评估单只股票 T 日的可成交性。

    函数作用:
        综合特征表与涨停明细表，判断是否全天一字板以及封单/流通比是否
        超过阈值；命中任一条件即硬剔除为 untradable，否则按换手率、
        振幅给出 high/medium/low 评级。

    入参:
        feature: StockFeatures ORM 对象或对应字典（可选）。
        limit_up: DailyLimitUp ORM 对象或对应字典（可选）。
        config: 阈值配置（可选），默认使用环境变量覆盖后的默认值。

    返回值:
        TradabilityResult: 可成交性评估结果。
    """
    cfg = config or TradabilityConfig.from_env()

    seal_ratio: Optional[float] = None
    feature_seal = _get_attr(feature, "seal_strength")
    if feature_seal is not None:
        seal_ratio = float(feature_seal)
    else:
        seal_amount = _get_attr(limit_up, "seal_amount")
        float_market_cap = _get_attr(limit_up, "float_market_cap")
        if (
            seal_amount is not None
            and float_market_cap is not None
            and float(seal_amount) > 0
            and float(float_market_cap) > 0
        ):
            seal_ratio = float(seal_amount) / float(float_market_cap)

    turnover_rate: Optional[float] = None
    feature_turnover = _get_attr(feature, "turnover_rate")
    if feature_turnover is not None:
        turnover_rate = float(feature_turnover)
    else:
        lu_turnover = _get_attr(limit_up, "turn_over")
        if lu_turnover is not None:
            turnover_rate = float(lu_turnover)

    day_range_pct: Optional[float] = None
    feature_range = _get_attr(feature, "day_range_pct")
    if feature_range is not None:
        day_range_pct = float(feature_range)

    # 1) 全天一字板检测：优先使用完整 OHLC，否则用特征代理
    is_one_word = False
    if limit_up is not None:
        o = _get_attr(limit_up, "open_price")
        h = _get_attr(limit_up, "high_price")
        l = _get_attr(limit_up, "low_price")
        c = _get_attr(limit_up, "close_price")
        if (
            o is not None
            and h is not None
            and l is not None
            and c is not None
            and float(o) > 0
            and float(h) > 0
            and float(l) > 0
            and float(c) > 0
        ):
            prices = [float(o), float(h), float(l), float(c)]
            is_one_word = (max(prices) - min(prices)) <= 1e-6

    if not is_one_word and feature is not None:
        board_time = _get_attr(feature, "board_time_minutes")
        is_one_word = (
            board_time is not None
            and int(board_time) == 0
            and day_range_pct is not None
            and day_range_pct <= cfg.one_word_max_range_pct
            and (
                turnover_rate is None
                or turnover_rate <= cfg.one_word_max_turnover_pct
            )
        )

    reject_reasons: List[str] = []
    if is_one_word:
        reject_reasons.append("full_day_one_word_limit_up")
    if seal_ratio is not None and seal_ratio >= cfg.max_seal_ratio:
        reject_reasons.append("excessive_seal_to_float_ratio")

    if reject_reasons:
        return TradabilityResult(
            tradable=False,
            rating="untradable",
            rating_label=_RATING_LABELS["untradable"],
            reject_reasons=reject_reasons,
            is_one_word=is_one_word,
            seal_ratio=seal_ratio,
            turnover_rate=turnover_rate,
        )

    if (
        (turnover_rate is not None and turnover_rate >= cfg.high_turnover_pct)
        or (day_range_pct is not None and day_range_pct >= cfg.high_range_pct)
    ):
        rating = "high"
    elif (
        (seal_ratio is not None and seal_ratio >= cfg.max_seal_ratio * 0.75)
        or (turnover_rate is not None and turnover_rate < cfg.one_word_max_turnover_pct)
    ):
        rating = "low"
    else:
        rating = "medium"

    return TradabilityResult(
        tradable=True,
        rating=rating,
        rating_label=_RATING_LABELS[rating],
        reject_reasons=[],
        is_one_word=is_one_word,
        seal_ratio=seal_ratio,
        turnover_rate=turnover_rate,
    )


def filter_tradable_candidates(
    predictions: List[Any],
    features_map: Dict[str, Any],
    limit_up_map: Dict[str, Any],
    top_n: int = 20,
    config: Optional[TradabilityConfig] = None,
) -> Tuple[List[Tuple[Any, TradabilityResult]], List[Tuple[Any, TradabilityResult]]]:
    """
    对候选池执行可成交性硬过滤。

    函数作用:
        遍历模型预测候选池，逐只评估可成交性；可成交标的按原始顺序保留
        至多 top_n 只，不可成交标的全部归入 rejected 供 LLM 防幻觉门卫使用。

    入参:
        predictions: 候选预测记录列表（按模型排序）。
        features_map: {stock_code: StockFeatures} 映射。
        limit_up_map: {stock_code: DailyLimitUp} 映射。
        top_n: 可成交候选最多保留数量，默认 20。
        config: 阈值配置（可选）。

    返回值:
        Tuple[accepted, rejected]: 每项均为 (pred, TradabilityResult) 元组列表。
    """
    cfg = config or TradabilityConfig.from_env()
    accepted: List[Tuple[Any, TradabilityResult]] = []
    rejected: List[Tuple[Any, TradabilityResult]] = []

    for pred in predictions or []:
        code = _get_attr(pred, "stock_code")
        feature = features_map.get(code) if features_map else None
        limit_up = limit_up_map.get(code) if limit_up_map else None
        result = evaluate_tradability(feature=feature, limit_up=limit_up, config=cfg)
        if result.tradable:
            if len(accepted) < max(0, int(top_n)):
                accepted.append((pred, result))
        else:
            rejected.append((pred, result))

    return accepted, rejected
