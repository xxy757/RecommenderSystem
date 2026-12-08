"""
模型训练服务。
负责 LightGBM 滚动窗口训练，模型持久化。
"""

from datetime import date as Date
from typing import Optional

from loguru import logger

from app.ml.trainer import run_rolling_train


class TrainService:
    """
    模型训练服务。

    函数作用:
        负责Step 4的完整工作：使用LightGBM滚动窗口训练模型，并持久化模型文件。

    入参:
        无。

    返回值:
        无直接返回值，通过实例方法返回操作结果。
    """

    def train(self, trade_date: Date) -> Optional[dict]:
        """
        使用滚动窗口训练LightGBM模型。

        函数作用:
            使用从历史到trade_date-1的数据训练模型，验证集为最近20%的数据。
            模型训练完成后保存到models目录。

        入参:
            trade_date: 目标预测日期（训练数据截止到trade_date-1）。

        返回值:
            dict或None: 训练指标字典（包含auc、precision、recall、n_samples等），
            训练被跳过时返回None（数据不足时）。
        """
        logger.info(f"Training model up to {trade_date}")
        metrics = run_rolling_train(trade_date)
        if metrics:
            logger.info(
                f"Model trained: AUC={metrics.get('auc', 0):.4f}, "
                f"precision={metrics.get('precision', 0):.4f}, "
                f"P@3={metrics.get('precision_at_3', 0):.4f}, "
                f"P@5={metrics.get('precision_at_5', 0):.4f}, "
                f"samples={metrics.get('n_samples', 0)}"
            )
            return metrics
        else:
            logger.warning(f"Skipped model training (insufficient data)")
            return None
