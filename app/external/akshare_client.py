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
    带重试逻辑的装饰器。

    函数作用:
        为函数添加重试机制，最终失败时返回空DataFrame。
        支持指数退避策略，提高网络不稳定时的成功率。

    入参:
        func: 被装饰的函数（可选，支持两种调用方式）。
        max_retries: 最大重试次数，默认为MAX_RETRIES。
        delay: 重试间隔（秒），默认为RETRY_DELAY。

    返回值:
        装饰后的函数，结果为DataFrame类型。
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

    函数作用:
        调用AKShare接口获取东方财富的涨停板股票池数据，
        包括股票代码、名称、封板时间、连板数等信息。

    入参:
        trade_date: 交易日期，格式为"YYYYMMDD"（AKShare约定格式）。

    返回值:
        pd.DataFrame: 涨停板股票池数据，如获取失败返回空DataFrame。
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

    函数作用:
        调用AKShare接口获取昨日涨停股今日表现数据，
        用于分析涨停的连续性和次日表现。

    入参:
        trade_date: 交易日期，格式为"YYYYMMDD"。

    返回值:
        pd.DataFrame: 昨日涨停表现数据，如获取失败返回空DataFrame。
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

    函数作用:
        调用AKShare接口获取全市场实时行情，计算上涨/下跌/跌停家数。
        用于评估市场整体情绪。

    入参:
        trade_date: 交易日期，格式为"YYYYMMDD"。

    返回值:
        pd.DataFrame: 包含date、上涨家数、下跌家数、跌停家数、total等字段。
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

    函数作用:
        调用AKShare接口获取个股日线行情，包括开盘价、最高价、最低价、
        收盘价、涨跌幅、成交量、成交额、换手率等字段。
        自动计算前收盘价（pre_close）。

    入参:
        stock_code: 股票代码，如"000001"。
        trade_date: 交易日期，格式为"YYYYMMDD"（AKShare约定格式）。

    返回值:
        pd.DataFrame: 日线行情数据，如获取失败返回空DataFrame。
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


def fetch_index_daily(
    symbol: str = "sh000300",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> pd.DataFrame:
    """
    获取指数日线行情（默认沪深 300: sh000300），并计算前收盘与收盘涨跌幅。

    入参:
        symbol: 指数代码，如 "sh000300"。
        start_date: 起始日期，支持 "YYYYMMDD" 或 "YYYY-MM-DD"（可选）。
        end_date: 截止日期，支持 "YYYYMMDD" 或 "YYYY-MM-DD"（可选）。

    返回值:
        pd.DataFrame: 包含 date(Date), open, high, low, close, pre_close, pct_change, volume, amount。
    """
    from datetime import timedelta

    start_dt = _parse_akshare_date(start_date) if start_date else None
    end_dt = _parse_akshare_date(end_date) if end_date else None
    # 往前多拉 20 个自然日以保证首个目标交易日能精确计算 pre_close 与 pct_change
    fetch_start = (start_dt - timedelta(days=20)).strftime("%Y%m%d") if start_dt else None
    fetch_end = end_dt.strftime("%Y%m%d") if end_dt else None

    def _do_fetch():
        import akshare as ak

        df = None
        last_err = None
        for fetcher_name, call in (
            ("stock_zh_index_daily", lambda: ak.stock_zh_index_daily(symbol=symbol)),
            ("stock_zh_index_daily_tx", lambda: ak.stock_zh_index_daily_tx(symbol=symbol)),
            (
                "stock_zh_index_daily_em",
                lambda: ak.stock_zh_index_daily_em(
                    symbol=symbol,
                    **({} if not fetch_start else {"start_date": fetch_start}),
                    **({} if not fetch_end else {"end_date": fetch_end}),
                ),
            ),
        ):
            try:
                cand = call()
                if cand is not None and not cand.empty:
                    df = cand
                    logger.info(f"Index {symbol} loaded via {fetcher_name} ({len(df)} raw rows)")
                    break
            except Exception as exc:
                last_err = exc
                logger.warning(f"fetch_index_daily({symbol}) via {fetcher_name} failed: {exc}")

        if df is None or df.empty:
            if last_err is not None:
                raise last_err
            logger.info(f"No index daily data for {symbol} ({start_date}..{end_date})")
            return pd.DataFrame()

        df = pd.DataFrame(df)
        df["date"] = df["date"].apply(_parse_akshare_date)
        df = df[df["date"].notna()].sort_values("date").drop_duplicates(subset=["date"])
        for col in ("open", "high", "low", "close", "volume", "amount"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")

        df["pre_close"] = df["close"].shift(1)
        df["pct_change"] = df.apply(
            lambda r: round((r["close"] - r["pre_close"]) / r["pre_close"] * 100, 4)
            if pd.notna(r["close"]) and pd.notna(r["pre_close"]) and r["pre_close"] > 0
            else None,
            axis=1,
        )

        if start_dt is not None:
            df = df[df["date"] >= start_dt]
        if end_dt is not None:
            df = df[df["date"] <= end_dt]

        logger.info(f"Fetched {len(df)} index daily rows for {symbol}")
        return df.reset_index(drop=True)

    return _retry(_do_fetch)


# ===========================================================================
# 内部工具函数 解析日期
# ===========================================================================

def _parse_akshare_date(date_str: str) -> Optional[Date]:
    """
    解析AKShare日期字符串为datetime.date对象。

    函数作用:
        将AKShare返回的日期字符串解析为标准date对象，
        支持多种常见日期格式。

    入参:
        date_str: 日期字符串，支持格式如'YYYY-MM-DD'、'YYYYMMDD'。

    返回值:
        datetime.date或None: 解析后的日期对象，解析失败返回None。
    """
    if not date_str or pd.isna(date_str):
        return None
    date_str = str(date_str).strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(date_str, fmt).date()
        except ValueError:
            continue
    return None
