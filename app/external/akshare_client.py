"""
AKShare 数据获取客户端。
统一封装所有外部数据源的调用，内置重试机制。
所有函数返回 DataFrame；网络异常会被优雅处理。
"""

import time
from datetime import date as Date, datetime
from typing import Any, Optional

import pandas as pd
from loguru import logger


MAX_RETRIES = 3
RETRY_DELAY = 5  # 重试间隔（秒）


def _retry(func=None, *, max_retries: int = MAX_RETRIES, delay: int = RETRY_DELAY):
    """
    带重试逻辑的装饰器；最终失败时返回空 DataFrame。
    支持 @_retry(max_retries=3, delay=5) 和 _retry(some_func) 两种用法。
    """
    def decorator(f):
        def wrapper(*args: Any, **kwargs: Any) -> pd.DataFrame:
            last_exc: Optional[Exception] = None
            for attempt in range(1, max_retries + 1):
                try:
                    result = f(*args, **kwargs)
                    if result is None:
                        return pd.DataFrame()
                    return result
                except Exception as e:
                    last_exc = e
                    logger.warning(
                        f"{f.__name__} attempt {attempt}/{max_retries} failed: {e}"
                    )
                    if attempt < max_retries:
                        time.sleep(delay)
            logger.error(f"{f.__name__} all retries exhausted: {last_exc}")
            return pd.DataFrame()
        return wrapper

    if func is not None:
        return decorator(func)()
    return decorator


# ===========================================================================
# AKShare 数据接口
# ===========================================================================

def fetch_limit_up_pool(trade_date: str) -> pd.DataFrame:
    """
    获取指定交易日的涨停板股票池。
    trade_date 格式："YYYYMMDD"（AKShare 约定格式）。
    """

    def _do_fetch():
        import akshare as ak
        df = ak.stock_zt_pool_em(date=trade_date) #东财接口获取涨停信息
        if df is None or df.empty:
            logger.info(f"No limit-up data for {trade_date}")
            return pd.DataFrame()
        logger.info(f"Fetched {len(df)} limit-up stocks for {trade_date}")
        return df

    return _retry(_do_fetch)


def fetch_previous_limit_up_performance(trade_date: str) -> pd.DataFrame:
    """
    获取前一交易日涨停个股的表现数据。
    用于分析涨停的连续性 / 次日表现。
    """

    def _do_fetch():
        import akshare as ak
        df = ak.stock_zt_pool_previous_em(date=trade_date)
        if df is None or df.empty:
            logger.info(f"No previous limit-up performance data for {trade_date}")
            return pd.DataFrame()
        logger.info(f"Fetched {len(df)} previous limit-up records for {trade_date}")
        return df

    return _retry(_do_fetch)


def fetch_market_breadth(trade_date: str) -> pd.DataFrame:
    """
    获取指定日期的市场广度数据（涨跌家数统计）。
    通过全市场实时行情数据计算上涨/下跌/跌停家数。
    trade_date 格式："YYYYMMDD"。
    """
    import akshare as ak

    def _do_fetch():
        df = ak.stock_zh_a_spot_em()
        if df is None or df.empty:
            logger.warning(f"No spot market data for {trade_date}")
            return pd.DataFrame()

        pct_col = None
        for col in ["涨跌幅", "pct_change"]:
            if col in df.columns:
                pct_col = col
                break

        if pct_col is None:
            logger.error(
                f"fetch_market_breadth: 无法识别涨跌幅列，可用列: {df.columns.tolist()}"
            )
            return pd.DataFrame()

        up_count = int((df[pct_col] > 0).sum())
        down_count = int((df[pct_col] < 0).sum())
        limit_down_count = int((df[pct_col] <= -9.9).sum())

        target = _parse_akshare_date(trade_date)
        result = pd.DataFrame([{
            "date": target,
            "上涨家数": up_count,
            "下跌家数": down_count,
            "跌停家数": limit_down_count,
            "total": len(df),
        }])

        logger.info(
            f"Market breadth for {trade_date}: "
            f"up={up_count}, down={down_count}, limit_down={limit_down_count}"
        )
        return result

    return _retry(_do_fetch)


def fetch_stock_daily(stock_code: str, trade_date: str) -> pd.DataFrame:
    """
    获取指定个股在指定交易日的日线行情数据。
    stock_code: 如 "000001"
    trade_date: "YYYYMMDD" (AKShare 约定格式)
    """

    def _do_fetch():
        import akshare as ak
        df = ak.stock_zh_a_hist(
            symbol=stock_code, period="daily",
            start_date=trade_date, end_date=trade_date, adjust=""
        )
        if df is None or df.empty:
            logger.info(f"No daily data for {stock_code} on {trade_date}")
            return pd.DataFrame()

        col_map = {
            "开盘": "open", "最高": "high", "最低": "low",
            "收盘": "close", "涨跌幅": "pct_change",
            "成交量": "volume", "成交额": "amount",
            "换手率": "turnover_rate",
        }
        df = df.rename(columns={k: v for k, v in col_map.items() if k in df.columns})

        if "close" in df.columns and "pct_change" in df.columns:
            df["pre_close"] = df.apply(
                lambda row: round(row["close"] / (1 + row["pct_change"] / 100), 4)
                if (row["pct_change"] is not None
                    and row["close"] is not None)
                else None,
                axis=1,
            )

        logger.info(f"Fetched daily data for {stock_code} on {trade_date}")
        return df

    return _retry(_do_fetch)


# ===========================================================================
# 内部工具函数
# ===========================================================================

def _parse_akshare_date(date_str: str) -> Optional[Date]:
    """解析 AKShare 日期字符串 'YYYY-MM-DD' 或 'YYYYMMDD' 为 datetime.date。"""
    if not date_str or pd.isna(date_str):
        return None
    date_str = str(date_str).strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(date_str, fmt).date()
        except ValueError:
            continue
    return None
