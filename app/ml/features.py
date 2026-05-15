"""
ML 特征定义模块。
提供特征列列表和特征计算辅助函数。
"""

from datetime import date as Date
from typing import Optional, List


# ---------------------------------------------------------------------------
# 特征列定义（模型训练/推理统一使用）
# ---------------------------------------------------------------------------
def get_feature_columns() -> List[str]:
    """返回用于模型训练的特征列名列表（排除无效/未计算的特征列）。"""
    return [
        "board_time_minutes",       # 封板时间（距 9:30 的分钟数）
        "seal_strength",            # 封板强度（封单金额 / 流通市值）
        "is_first_board",           # 是否首板
        "board_height",             # 连板高度
        "turnover_rate",            # 换手率
        "gap_pct",                  # 开盘涨幅
        "day_range_pct",            # 日内振幅
        "prev_limit_up_count",      # 前一日涨停家数
        "prev_blink_rate",          # 前一日炸板率
        "prev_market_sent_idx",     # 前一日综合情绪指数
    ]


# ---------------------------------------------------------------------------
# 特征计算函数
# ---------------------------------------------------------------------------
def compute_board_time_minutes(limit_up_time_str: Optional[str]) -> Optional[int]:
    """
    将封板时间字符串转换为距开盘（9:30）的分钟数。
    数值越小 = 封板越快 = 信号越强。
    无法解析的时间字符串返回 None。
    """
    if not limit_up_time_str:
        return None
    try:
        parts = str(limit_up_time_str).strip().split(":")
        hours = int(parts[0])
        minutes = int(parts[1])
        total = (hours - 9) * 60 + (minutes - 30)
        return total if total >= 0 else None
    except (ValueError, IndexError):
        return None


def compute_is_first_board(rank: Optional[int]) -> Optional[int]:
    """
    判断是否为首次涨停。
    rank=None → None（未知）, rank=1 → 1（首板）, rank>1 → 0（非首板）。
    """
    if rank is None:
        return None
    return 1 if rank <= 1 else 0


def compute_seal_strength(seal_amount: Optional[float], float_market_cap: Optional[float]) -> float:
    """
    计算封板强度 = 封单金额 / 流通市值。
    数值越大 = 买方力量越强。
    输入无效时返回 0.0。
    """
    if seal_amount is None or float_market_cap is None:
        return 0.0
    if float_market_cap <= 0:
        return 0.0
    return round(seal_amount / float_market_cap, 6)
