"""
预测服务。
负责对指定日期的涨停股进行涨停概率预测并入库。
"""

from datetime import date as Date
from typing import Optional

import pandas as pd
from loguru import logger

from app.repository import session_scope
from app.repository.prediction_repo import PredictionRepository
from app.ml.predictor import predict_for_date


class PredictService:
    """预测服务 — 负责 Step 5 的全部工作。"""

    def predict_and_save(self, trade_date: Date) -> int:
        """
        对指定日期进行预测并入库。

        返回: 已保存的预测记录数。
        """
        logger.info(f"Predicting for {trade_date}")
        pred_df, actual_version = predict_for_date(trade_date)

        if pred_df.empty:
            logger.warning(f"No predictions generated for {trade_date}")
            return 0

        with session_scope() as session:
            repo = PredictionRepository(session)
            records = pred_df.to_dict("records")
            count = repo.save_predictions(records, trade_date, model_version=actual_version)
            logger.info(f"Saved {count} predictions for {trade_date}")

        if len(pred_df) > 0:
            logger.info(
                f"Top prediction: {pred_df.iloc[0]['stock_code']} "
                f"{pred_df.iloc[0]['stock_name']} "
                f"prob={pred_df.iloc[0]['limit_up_prob']:.4f}"
            )

        return count
