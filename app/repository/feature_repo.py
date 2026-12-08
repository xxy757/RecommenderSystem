"""
个股特征数据访问仓库。
提供个股特征数据的查询和写入操作。
"""

from datetime import date as Date
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.orm import StockFeatures
from app.models.database import upsert


class FeatureRepository:
    """
    个股特征数据仓库。

    函数作用:
        封装个股特征数据的数据库访问操作，包括特征记录的增删改查。

    入参:
        session: SQLAlchemy会话对象

    返回值:
        无直接返回值，通过实例方法返回查询或操作结果。
    """

    def __init__(self, session: Session):
        """
        初始化特征仓库。

        函数作用:
            创建FeatureRepository实例，关联数据库会话。

        入参:
            session: SQLAlchemy会话对象，用于执行数据库操作。

        返回值:
            无。
        """
        self.session = session

    def save_from_dicts(self, records: List[dict]) -> int:
        """
        从字典列表批量upsert特征数据。

        函数作用:
            将特征数据字典列表批量写入数据库，使用upsert策略保证幂等性。

        入参:
            records: 特征数据字典列表，每个字典包含以下字段:
                - trade_date: 交易日期
                - stock_code: 股票代码
                - stock_name: 股票名称
                - board_time_minutes: 封板时间（分钟）
                - seal_strength: 封单强度
                - is_first_board: 是否首板
                - board_height: 连板高度
                - turnover_rate: 换手率
                - volume_ratio: 量比
                - sector_strength: 板块强度
                - gap_pct: 跳空幅度
                - day_range_pct: 日内振幅
                - prev_limit_up_count: 前日涨停数量
                - prev_blink_rate: 前日炸板率
                - prev_market_sent_idx: 前日市场情绪指数
                - label: 标签（可选）

        返回值:
            int: 写入的记录数量。
        """
        count = 0
        for row in records:
            values = {
                "trade_date": row["trade_date"],
                "stock_code": row["stock_code"],
                "stock_name": row["stock_name"],
                "board_time_minutes": row.get("board_time_minutes"),
                "seal_strength": row.get("seal_strength"),
                "is_first_board": row.get("is_first_board"),
                "board_height": row.get("board_height"),
                "turnover_rate": row.get("turnover_rate"),
                "volume_ratio": row.get("volume_ratio"),
                "sector_strength": row.get("sector_strength"),
                "gap_pct": row.get("gap_pct"),
                "day_range_pct": row.get("day_range_pct"),
                "prev_limit_up_count": row.get("prev_limit_up_count"),
                "prev_blink_rate": row.get("prev_blink_rate"),
                "prev_market_sent_idx": row.get("prev_market_sent_idx"),
            }
            # 仅当显式提供非 None 的 label 时才写入/更新 label，避免重算特征时将已有标签洗成 NULL
            if row.get("label") is not None:
                values["label"] = row["label"]
            upsert(self.session, StockFeatures, values, ["trade_date", "stock_code"])
            count += 1
        return count

    def get_by_date(self, trade_date: Date) -> List[StockFeatures]:
        """
        获取指定日期的全部特征记录。

        函数作用:
            查询指定交易日期的所有个股特征数据。

        入参:
            trade_date: 目标交易日期。

        返回值:
            List[StockFeatures]: 该日期的特征记录列表。
        """
        return (
            self.session.query(StockFeatures)
            .filter(StockFeatures.trade_date == trade_date)
            .all()
        )

    def get_unlabeled(self, before_date: Date) -> List[StockFeatures]:
        """
        获取指定日期之前未打标签的特征记录。

        函数作用:
            查询在指定日期之前创建但尚未标注的个股特征，用于标签构建。

        入参:
            before_date: 日期上限，不包含此日期。

        返回值:
            List[StockFeatures]: 未标注的特征记录列表。
        """
        return (
            self.session.query(StockFeatures)
            .filter(
                StockFeatures.trade_date < before_date,
                StockFeatures.label.is_(None),
            )
            .all()
        )

    def has_unlabeled(self, before_date: Date) -> bool:
        """
        检查指定日期之前是否存在未打标签的特征。

        函数作用:
            快速检查是否存在需要标注的记录，用于决定是否进行批量回填。

        入参:
            before_date: 日期上限。

        返回值:
            bool: 存在未标注记录返回True，否则返回False。
        """
        return (
            self.session.query(StockFeatures)
            .filter(
                StockFeatures.trade_date < before_date,
                StockFeatures.label.is_(None),
            )
            .first() is not None
        )

    def update_labels(self, trade_date: Date, labels: dict) -> int:
        """
        批量更新指定日期的标签。

        函数作用:
            根据T+1日涨停数据，为指定日期的特征记录更新标签。

        入参:
            trade_date: 目标交易日期。
            labels: 标签字典，格式为 {stock_code: 0/1}，1表示T+1涨停，0表示未涨停。

        返回值:
            int: 更新的记录数量。
        """
        features = self.get_by_date(trade_date)
        count = 0
        for f in features:
            if f.label is None and f.stock_code in labels:
                f.label = labels[f.stock_code]
                count += 1
        return count

    def get_count(self) -> int:
        """
        获取特征表中总记录数。

        函数作用:
            统计stock_features表中的总记录数量。

        入参:
            无。

        返回值:
            int: 表中总记录数。
        """
        return self.session.query(StockFeatures).count()
