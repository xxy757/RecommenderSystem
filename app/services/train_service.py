"""
模型训练服务。
负责 LightGBM 滚动窗口训练，模型持久化。
"""

from datetime import date as Date
from typing import Optional

from loguru import logger

from app.ml.trainer import run_rolling_train


class TrainService:
    """模型训练服务 — 负责 Step 4 的全部工作。"""

    def train(self, trade_date: Date) -> Optional[dict]:
        """
        使用滚动窗口训练 LightGBM 模型。

        参数:
            trade_date: 目标预测日期（训练数据截止到 trade_date - 1）

        返回:
            训练指标字典（auc, precision, recall, n_samples 等），
            训练被跳过时返回 None。
        """
        logger.info(f"Training model up to {trade_date}")
        metrics = run_rolling_train(trade_date)
        if metrics:
            logger.info(
                f"Model trained: AUC={metrics.get('auc', 'N/A'):.4f}, "
                f"precision={metrics.get('precision', 'N/A'):.4f}, "
                f"samples={metrics.get('n_samples', 0)}"
            )
            return metrics
        else:
            logger.warning(f"Skipped model training (insufficient data)")
            return None
