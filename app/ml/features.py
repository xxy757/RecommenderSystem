"""
ML 特征定义模块。
提供特征列列表和特征计算辅助函数。
"""

from datetime import date as Date
from typing import Optional, List

import pandas as pd


# ---------------------------------------------------------------------------
# 特征列定义（模型训练/推理统一使用）
# ---------------------------------------------------------------------------
def coerce_numeric_frame(df: pd.DataFrame) -> pd.DataFrame:
    """
    将特征 DataFrame 强制转为 float 数值型。

    函数作用:
        整列 NULL 的特征列 dtype 为 object（pandas 推断），fillna 只填值不改
        dtype，LightGBM 会以 "pandas dtypes must be int, float or bool" 拒收。
        本函数在所有 DB→DataFrame 装配点和模型入口统一数值化：无法解析的值
        coerced 为 NaN 后填 0。

    入参:
        df: 特征 DataFrame。

    返回值:
        pd.DataFrame: 全列为 float64 的 DataFrame。
    """
    return df.apply(pd.to_numeric, errors="coerce").fillna(0).astype(float)
def get_feature_columns() -> List[str]:
    """
    返回用于模型训练的特征列名列表。

    函数作用:
        定义模型训练和推理统一使用的特征列，排除无效/未计算的特征列。
        这些特征将用于LightGBM模型的训练和预测。

    入参:
        无。

    返回值:
        List[str]: 特征列名列表，包含10个特征：
        - board_time_minutes: 封板时间（距9:30的分钟数）
        - seal_strength: 封板强度（封单金额/流通市值）
        - is_first_board: 是否首板
        - board_height: 连板高度
        - turnover_rate: 换手率
        - gap_pct: 开盘涨幅
        - day_range_pct: 日内振幅
        - prev_limit_up_count: 前一日涨停家数
        - prev_blink_rate: 前一日炸板率
        - prev_market_sent_idx: 前一日综合情绪指数
    """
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

    函数作用:
        解析封板时间（如"10:15"），计算距开盘时间的分钟数。
        数值越小表示封板越快，买方力量越强。

    入参:
        limit_up_time_str: 封板时间字符串，格式如"10:15"。

    返回值:
        int或None: 距开盘的分钟数，无法解析时返回None。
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

    函数作用:
        根据连板数判断是否为首次涨停（首板）。
        首板通常表示个股刚开始启动，强度较高。

    入参:
        rank: 连板数，1表示首板，2表示二连板，以此类推。

    返回值:
        int或None: 1表示首板，0表示非首板（连板数>1），None表示未知。
    """
    if rank is None:
        return None
    return 1 if rank <= 1 else 0


def compute_seal_strength(seal_amount: Optional[float], float_market_cap: Optional[float]) -> float:
    """
    计算封板强度。

    函数作用:
        计算封单金额与流通市值的比值，表示买方封板力量的相对强度。
        数值越大表示封板力量越强，次日继续涨停的概率可能更高。

    入参:
        seal_amount: 封单金额（元）。
        float_market_cap: 流通市值（元）。

    返回值:
        float: 封板强度（封单金额/流通市值），输入无效时返回0.0。
    """
    if seal_amount is None or float_market_cap is None:
        return 0.0
    if float_market_cap <= 0:
        return 0.0
    return round(seal_amount / float_market_cap, 6)
