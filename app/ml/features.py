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
    将特征 DataFrame 强制转为 float 数值型，保留缺失值。

    函数作用:
        整列 NULL 的特征列 dtype 为 object（pandas 推断），LightGBM 会以
        "pandas dtypes must be int, float or bool" 拒收。本函数在所有
        DB→DataFrame 装配点和模型入口统一数值化；无法解析的值转成 NaN 而
        不是填 0——LightGBM 原生处理缺失值，填 0 会把"没有数据"伪装成
        "特征值为 0"，污染分裂点。

    入参:
        df: 特征 DataFrame。

    返回值:
        pd.DataFrame: 全列为 float64、缺失值为 NaN 的 DataFrame。
    """
    return df.apply(pd.to_numeric, errors="coerce").astype(float)


def get_feature_columns() -> List[str]:
    """
    返回用于模型训练的特征列名列表。

    函数作用:
        定义模型训练和推理统一使用的特征列，排除无效/未计算的特征列。
        这些特征将用于LightGBM模型的训练和预测。

    入参:
        无。

    返回值:
        List[str]: 特征列名列表，包含7个可计算的个股/情绪特征：
        - board_time_minutes: 封板时间（距9:30的分钟数，集合竞价封板记为0）
        - seal_strength: 封板强度（封单金额/流通市值）
        - is_first_board: 是否首板
        - board_height: 连板高度
        - turnover_rate: 换手率
        - prev_limit_up_count: 前一日涨停家数
        - prev_blink_rate: 前一日炸板率

        注意：gap_pct/day_range_pct 需要开盘价/最高价/最低价，AKShare 涨停池
        不提供；prev_market_sent_idx 从未计算。三者已从模型输入移除，避免整列
        缺失的特征占据模型输入。
    """
    return [
        "board_time_minutes",       # 封板时间（距 9:30 的分钟数）
        "seal_strength",            # 封板强度（封单金额 / 流通市值）
        "is_first_board",           # 是否首板
        "board_height",             # 连板高度
        "turnover_rate",            # 换手率
        "prev_limit_up_count",      # 前一日涨停家数
        "prev_blink_rate",          # 前一日炸板率
    ]


# ---------------------------------------------------------------------------
# 特征计算函数
# ---------------------------------------------------------------------------
def compute_board_time_minutes(limit_up_time_str: Optional[str]) -> Optional[int]:
    """
    将封板时间字符串转换为距开盘（9:30）的分钟数。

    函数作用:
        解析封板时间，计算距开盘时间的分钟数。数值越小表示封板越快，
        买方力量越强。兼容 AKShare 的 "HHMMSS"/"HHMM" 与手工输入的
        "HH:MM"/"HH:MM:SS"。集合竞价阶段（早于 9:30）封板视为 0。

    入参:
        limit_up_time_str: 封板时间，如 "092501"、"10:15"、"14:30:00"。

    返回值:
        int或None: 距开盘的分钟数（>=0），无法解析时返回None。
    """
    if limit_up_time_str is None:
        return None
    text = str(limit_up_time_str).strip()
    if not text or text.lower() == "nan":
        return None

    try:
        if ":" in text:
            parts = text.split(":")
            if len(parts) < 2:
                return None
            hours, minutes = int(parts[0]), int(parts[1])
        else:
            digits = "".join(ch for ch in text if ch.isdigit())
            if len(digits) == 6:      # HHMMSS
                hours, minutes = int(digits[:2]), int(digits[2:4])
            elif len(digits) == 4:    # HHMM
                hours, minutes = int(digits[:2]), int(digits[2:])
            elif len(digits) == 3:    # HMM，如 930
                hours, minutes = int(digits[:1]), int(digits[1:])
            else:
                return None
    except (TypeError, ValueError):
        return None

    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        return None
    return max((hours - 9) * 60 + (minutes - 30), 0)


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


def compute_seal_strength(
    seal_amount: Optional[float],
    float_market_cap: Optional[float],
) -> Optional[float]:
    """
    计算封板强度。

    函数作用:
        计算封单金额与流通市值的比值，表示买方封板力量的相对强度。
        数值越大表示封板力量越强，次日继续涨停的概率可能更高。

    入参:
        seal_amount: 封单金额（元）。
        float_market_cap: 流通市值（元）。

    返回值:
        float或None: 封板强度（封单金额/流通市值）；任一输入缺失或市值非正
        时返回 None，由模型按缺失值处理，而不是伪装成 0 强度。
    """
    if seal_amount is None or float_market_cap is None:
        return None
    if float_market_cap <= 0:
        return None
    return round(seal_amount / float_market_cap, 6)
