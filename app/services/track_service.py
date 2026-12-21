"""
T+1 收益跟踪服务。
计算推荐个股在 T+1 日的实际表现（最大收益、收盘收益、涨停命中）。
"""

from datetime import date as Date, date, datetime
from typing import List, Dict, Optional

from loguru import logger

import app.config as app_config
from app.repository import session_scope
from app.repository.track_repo import TrackRepository
from app.repository.recommendation_repo import RecommendationRepository
from app.repository.limit_up_repo import LimitUpRepository
from app.external.akshare_client import fetch_stock_daily
from app.utils.market_calendar import is_session, next_session, previous_session


def get_limit_up_threshold(stock_code: str, stock_name: str = "") -> float:
    """
    根据股票代码和名称返回对应的涨停判定阈值（百分比）。

    规则：
    - ST / *ST 股：4.8%（对应 5% 涨停限制）
    - 科创板（688/689 开头）、创业板（300/301 开头）：19.6%（对应 20% 涨停限制）
    - 北交所（8/4/92 开头）：29.4%（对应 30% 涨停限制）
    - 主板及其他：9.8%（对应 10% 涨停限制）
    """
    thresholds = app_config.LIMIT_UP_THRESHOLDS
    name_upper = (stock_name or "").strip().upper()
    if name_upper.startswith(("ST", "*ST", "SST", "S*ST")):
        return thresholds["st"]

    code = (stock_code or "").strip()
    if code.startswith(("300", "301", "688", "689")):
        return thresholds["star_chinext"]
    if code.startswith(("8", "4", "92")):
        return thresholds["bse"]
    return thresholds["main"]


class TrackService:
    """
    T+1跟踪服务。

    函数作用:
        负责Step 7的完整工作：计算推荐个股在T+1日的实际表现
        （最大收益、收盘收益、涨停命中）。
    """

    def track(self, rec_date: Date) -> int:
        """
        跟踪指定推荐日期个股的T+1表现。

        仅使用交易日历定位推荐的精确下一交易日；目标日没有完整观测时
        不写任何跨日跟踪。目标日个股无行情时保留未知价格/收益/命中，
        不伪造表现。写入按 (rec_date, track_date, stock_code) 幂等，
        不改动其他旧跟踪记录。
        """
        with session_scope() as session:
            rec_repo = RecommendationRepository(session)
            limit_up_repo = LimitUpRepository(session)

            recs = rec_repo.get_by_date(rec_date)
            if not recs:
                logger.info(f"No recommendations for {rec_date}")
                return 0

            if not is_session(rec_date):
                logger.warning(f"{rec_date} is not a covered trading session; skip tracking")
                return 0

            track_date = next_session(rec_date)
            if track_date is None:
                logger.warning(f"No track_date found after {rec_date}")
                return 0

            observation = limit_up_repo.get_limit_up_observation(track_date)
            if not observation.complete:
                logger.warning(
                    f"Target observation unavailable for {track_date} "
                    f"({observation.source}:{observation.reason}); skipping {rec_date}"
                )
                return 0

            limit_up_codes = set(observation.codes or ())

            logger.info(f"Tracking: rec_date={rec_date}, track_date={track_date}")

            # 3. 计算跟踪指标
            results = self._compute_tracking(
                recs, rec_date, track_date, limit_up_rows=limit_up_codes
            )

            # 4. 保存结果（upsert 同一推荐日/跟踪日/代码，保留其他旧日期证据）
            track_repo = TrackRepository(session)
            count = track_repo.save_tracking_results(results, rec_date, track_date)
            logger.info(f"Saved {count} tracking results for rec_date={rec_date}")

        return count

    def _compute_tracking(
        self,
        recs,
        rec_date: Date,
        track_date: Date,
        limit_up_rows: dict = None,
    ) -> List[Dict]:
        """
        计算每条推荐的T+1跟踪指标。

        收益口径保持不变：
        - 参考价为跟踪日行情中的 pre_close（推荐日收盘价）
        - max_return = (最高价 - 参考价) / 参考价 * 100
        - close_return = (收盘价 - 参考价) / 参考价 * 100
        - is_hit = 1 当收盘涨幅 >= 对应板块涨停阈值；若收盘价/参考价缺失，
          仅当有完整目标日涨停池观测时按池成员判定，否则保持未知。
        - 行情缺失或行情日期列指向其他日期时，全部价格/收益/命中保持未知。
        """
        results = []

        for rec in recs:
            track_date_str = track_date.strftime("%Y%m%d")
            df = fetch_stock_daily(rec.stock_code, track_date_str)
            row = self._select_row_for_track_date(df, track_date)
            threshold = get_limit_up_threshold(rec.stock_code, rec.stock_name)

            if row is None:
                results.append({
                    "rec_date": rec_date,
                    "track_date": track_date,
                    "stock_code": rec.stock_code,
                    "stock_name": rec.stock_name,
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
                    "rec_rank": rec.rank,
                })
                continue

            open_p = self._safe_float(row, ["open"])
            high_p = self._safe_float(row, ["high"])
            close_p = self._safe_float(row, ["close"])
            low_p = self._safe_float(row, ["low"])
            pre_close = self._safe_float(row, ["pre_close"])

            max_ret = None
            close_ret = None
            is_hit = None

            if pre_close and pre_close > 0:
                if high_p is not None:
                    max_ret = round((high_p - pre_close) / pre_close * 100, 2)
                if close_p is not None:
                    close_ret = round((close_p - pre_close) / pre_close * 100, 2)
                    is_hit = 1 if close_ret >= threshold else 0
            elif limit_up_rows is not None:
                is_hit = 1 if rec.stock_code in limit_up_rows else 0

            open_max_ret = None
            open_close_ret = None
            is_buyable = None
            buyability_reason = None

            if open_p is None or open_p <= 0:
                is_buyable = 0
                buyability_reason = "invalid_open_price"
            else:
                opened_at_limit = bool(
                    pre_close
                    and pre_close > 0
                    and (open_p - pre_close) / pre_close * 100 >= threshold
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
                    buyability_reason = (
                        "buyable_reopened" if opened_at_limit else "buyable"
                    )
                    if high_p is not None:
                        open_max_ret = round((high_p - open_p) / open_p * 100, 2)
                    if close_p is not None:
                        open_close_ret = round((close_p - open_p) / open_p * 100, 2)

            results.append({
                "rec_date": rec_date,
                "track_date": track_date,
                "stock_code": rec.stock_code,
                "stock_name": rec.stock_name,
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
                "rec_rank": rec.rank,
            })

        hits = sum(1 for r in results if r.get("is_hit") == 1)
        logger.info(
            f"Computed tracking: {rec_date} -> {track_date}, "
            f"{len(results)} stocks, hits={hits}"
        )
        return results

    def track_yesterday(self, trade_date: Date) -> int:
        """
        流水线中的跟踪步骤：用交易日历找到 trade_date 的前一交易日推荐并跟踪。
        """
        if not is_session(trade_date):
            logger.info(f"{trade_date} is not a covered trading session; skip track_yesterday")
            return 0
        yesterday = previous_session(trade_date)
        if yesterday is None:
            return 0
        if next_session(yesterday) != trade_date:
            return 0
        count = self.track(yesterday)
        # XUE-20 / F-7: 同步记录同日纯模型 Top-3 表现并增量刷新 backtest_daily（零阻断既有追踪）
        from app.services.backtest_service import BacktestService

        BacktestService(session_scope_fn=session_scope).sync_after_track(
            yesterday,
            quote_fetcher=fetch_stock_daily,
            allow_network=False,
        )
        return count

    @staticmethod
    def _parse_row_date(value) -> Optional[date]:
        if value is None:
            return None
        try:
            import pandas as pd
            if pd.isna(value):
                return None
        except (TypeError, ValueError):
            pass
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = str(value).strip()
        if not text:
            return None
        head = text.split(" ", 1)[0].split("T", 1)[0]
        for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
            try:
                return datetime.strptime(head, fmt).date()
            except ValueError:
                continue
        return None

    def _select_row_for_track_date(self, df, track_date: Date):
        """选择与 track_date 同日的一行；若日期列存在但错日则拒绝。"""
        if df is None or df.empty:
            return None
        date_cols = [
            col for col in df.columns
            if str(col).strip().lower() in {"date", "trade_date", "tradedate", "日期", "交易日", "时间"}
        ]
        if date_cols:
            col = date_cols[0]
            for _, candidate in df.iterrows():
                if self._parse_row_date(candidate.get(col)) == track_date:
                    return candidate
            return None
        return df.iloc[0]

    @staticmethod
    def _safe_float(row, candidates: List[str]):
        """
        安全地从DataFrame行中获取浮点数值。
        """
        for col in candidates:
            if col in row.index and not (hasattr(row[col], '__len__') and len(row[col]) == 0):
                try:
                    import pandas as pd
                    val = row[col]
                    if pd.isna(val):
                        continue
                    return float(val)
                except (ValueError, TypeError):
                    continue
        return None
