"""
流水线编排服务。
统一 run_pipeline.py 和 scheduler.py 的流水线逻辑，
消除代码重复，所有步骤通过独立 Service 执行。
"""

from datetime import date as Date, timedelta
from typing import List

from loguru import logger

from app.models.database import init_db
from app.services.data_service import DataService
from app.services.feature_service import FeatureService
from app.services.label_service import LabelService
from app.services.train_service import TrainService
from app.services.predict_service import PredictService
from app.services.llm_service import LLMService
from app.services.track_service import TrackService


class PipelineService:
    """
    流水线编排服务。

    统一了以下两个入口的逻辑：
        - CLI: run_pipeline.py --date YYYY-MM-DD
        - Scheduler: scheduler.py 每日 15:45 自动触发

    每个步骤独立进行错误隔离，单步失败不影响后续步骤。
    """

    def __init__(self):
        self.data_service = DataService()
        self.feature_service = FeatureService()
        self.label_service = LabelService()
        self.train_service = TrainService()
        self.predict_service = PredictService()
        self.llm_service = LLMService()
        self.track_service = TrackService()

    def run_full_pipeline(self, trade_date: Date) -> dict:
        """
        执行完整 7 步流水线。

        参数:
            trade_date: 目标交易日

        返回:
            {
                "trade_date": date,
                "steps": [{"step": "...", "status": "success/warning/error", "message": "..."}],
                "overall_status": "success/partial/error"
            }
        """
        logger.info(f"=== Starting full pipeline for {trade_date} ===")
        steps = []

        # ---- Step 0: 初始化数据库 ----
        steps.append(self._run_step("Step 0: Init DB", self._step0))

        # ---- Step 1: 数据获取与入库 ----
        steps.append(self._run_step(
            f"Step 1: Fetch & Save data for {trade_date}",
            lambda: self._step1(trade_date)
        ))

        # ---- Step 2: 特征工程 ----
        steps.append(self._run_step(
            f"Step 2: Compute Features for {trade_date}",
            lambda: self._step2(trade_date)
        ))

        # ---- Step 3: 标签构建 ----
        steps.append(self._run_step(
            f"Step 3: Build Labels up to {trade_date}",
            lambda: self._step3(trade_date)
        ))

        # ---- Step 4: 模型训练 ----
        steps.append(self._run_step(
            f"Step 4: Train Model up to {trade_date}",
            lambda: self._step4(trade_date)
        ))

        # ---- Step 5: 预测 ----
        steps.append(self._run_step(
            f"Step 5: Predict for {trade_date}",
            lambda: self._step5(trade_date)
        ))

        # ---- Step 6: LLM 推荐 ----
        steps.append(self._run_step(
            f"Step 6: LLM Recommend for {trade_date}",
            lambda: self._step6(trade_date)
        ))

        # ---- Step 7: T+1 跟踪 ----
        steps.append(self._run_step(
            f"Step 7: Track recommendations",
            lambda: self._step7(trade_date)
        ))

        # 汇总状态
        errors = [s for s in steps if s["status"] == "error"]
        warnings = [s for s in steps if s["status"] == "warning"]
        if errors:
            overall = "partial" if len(errors) < len(steps) else "error"
        elif warnings:
            overall = "partial"
        else:
            overall = "success"

        logger.info(f"=== Pipeline {'completed' if overall != 'error' else 'failed'} for {trade_date} ===")
        return {
            "trade_date": trade_date,
            "steps": steps,
            "overall_status": overall,
        }

    # =====================================================================
    # 各步骤实现（每个步骤独立 try-except）
    # =====================================================================

    def _step0(self) -> str:
        """Step 0: 初始化数据库"""
        init_db()
        return "Database initialized"

    def _step1(self, trade_date: Date) -> str:
        """Step 1: 数据获取与入库"""
        result = self.data_service.fetch_and_save(trade_date)
        limit_up_count = result["limit_up_count"]
        failed = result.get("failed_tasks", [])
        msg = f"Saved {limit_up_count} limit-up records"
        if failed:
            msg += f" (partial failures: {', '.join(failed)})"
        return msg

    def _step2(self, trade_date: Date) -> str:
        """Step 2: 特征工程"""
        count = self.feature_service.compute_and_save(trade_date)
        if count == 0:
            return "No features computed (no limit-up stocks)"
        return f"Saved {count} feature records"

    def _step3(self, trade_date: Date) -> str:
        """Step 3: 标签构建"""
        count = self.label_service.build_labels_for_pipeline(trade_date)
        return f"Built {count} labels"

    def _step4(self, trade_date: Date) -> str:
        """Step 4: 模型训练"""
        metrics = self.train_service.train(trade_date)
        if metrics is None:
            return "Skipped model training (insufficient data)"
        return (
            f"Model trained: AUC={metrics.get('auc', 'N/A'):.4f}, "
            f"precision={metrics.get('precision', 'N/A'):.4f}, "
            f"samples={metrics.get('n_samples', 0)}"
        )

    def _step5(self, trade_date: Date) -> str:
        """Step 5: 预测"""
        count = self.predict_service.predict_and_save(trade_date)
        if count == 0:
            return "No predictions generated"
        return f"Saved {count} predictions"

    def _step6(self, trade_date: Date) -> str:
        """Step 6: LLM 推荐"""
        items = self.llm_service.recommend(trade_date)
        if not items:
            return "No LLM recommendations generated (check API key or data)"
        stock_list = ", ".join(f"#{it['rank']} {it['stock_code']} {it['stock_name']}" for it in items)
        return f"Received {len(items)} LLM recommendations: {stock_list}"

    def _step7(self, trade_date: Date) -> str:
        """Step 7: T+1 跟踪"""
        count = self.track_service.track_yesterday(trade_date)
        if count == 0:
            return "No tracking results (no prior recommendations)"
        return f"Saved {count} tracking results"

    # =====================================================================
    # 内部辅助
    # =====================================================================

    def _run_step(self, step_name: str, func) -> dict:
        """
        执行单个步骤并捕获异常。

        返回:
            {"step": str, "status": "success/warning/error", "message": str}
        """
        logger.info(f"=== {step_name} ===")
        try:
            result = func()
            return {"step": step_name, "status": "success", "message": str(result)}
        except Exception as e:
            logger.error(f"{step_name} failed: {e}", exc_info=True)
            return {"step": step_name, "status": "error", "message": str(e)}
