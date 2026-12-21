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
            使用从历史到trade_date-1且在trade_date盘后已可用的标签训练模型，
            按交易日约70/10/20划分训练、早停与独立留出；留出仅做最终评估。
            模型训练完成后保存到models目录，跳过时返回None。

        入参:
            trade_date: 目标预测日期（训练数据截止到trade_date-1）。

        返回值:
            dict或None: 训练指标字典（包含auc、precision、recall、n_samples等），
            训练被跳过时返回None（数据不足时）。
        """
        logger.info(f"Training model up to {trade_date}")
        metrics = run_rolling_train(trade_date)
        if not metrics or metrics.get("status") == "skipped":
            reason = (metrics or {}).get("reason", "insufficient_data")
            logger.warning(f"Skipped model training: {reason}")
            return None

        segments = metrics.get("segments", {})

        def _fmt(value) -> str:
            if value is None:
                return "unavailable"
            try:
                if value != value:  # NaN
                    return "unavailable"
                return f"{value:.4f}"
            except (TypeError, ValueError):
                return str(value)

        logger.info(
            f"Model trained: version={metrics.get('version')}, "
            f"AUC={_fmt(metrics.get('auc'))}, "
            f"precision={_fmt(metrics.get('precision', 0))}, "
            f"P@3={_fmt(metrics.get('precision_at_3', 0))}, "
            f"P@5={_fmt(metrics.get('precision_at_5', 0))}, "
            f"holdout_samples={metrics.get('n_samples', 0)}, "
            f"train={segments.get('train')}, "
            f"early_stop={segments.get('early_stop')}, "
            f"holdout={segments.get('holdout')}, "
            f"best_iteration={metrics.get('best_iteration')}"
        )
        # 下游流水线按数值格式化 AUC；单类留出以 NaN + auc_available=False 表示不可用
        result = dict(metrics)
        if result.get("auc") is None:
            result["auc"] = float("nan")
        return result
