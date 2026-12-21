"""
流水线编排服务。
统一 run_pipeline.py 和 scheduler.py 的流水线逻辑，
消除代码重复，所有步骤通过独立 Service 执行。
"""

import os
import sqlite3
from datetime import date as Date
from pathlib import Path
from typing import List, Optional

from loguru import logger

from app.models.database import init_db
from app.services.data_service import DataService
from app.services.feature_service import FeatureService
from app.services.label_service import LabelService
from app.services.train_service import TrainService
from app.services.predict_service import PredictService
from app.services.llm_service import LLMService
from app.services.track_service import TrackService


class StepResult(str):
    """String-compatible step message carrying an explicit business status."""

    def __new__(cls, message: str, status: str = "success"):
        obj = str.__new__(cls, message)
        obj.status = status
        return obj


class PipelineService:
    """
    流水线编排服务。

    统一了以下两个入口的逻辑：
        - CLI: run_pipeline.py --date YYYY-MM-DD
        - Scheduler: scheduler.py 每日 15:45 自动触发

    每个步骤按输入依赖隔离执行，单步失败只阻断依赖步骤。
    """

    def __init__(self):
        self.data_service = DataService()
        self.feature_service = FeatureService()
        self.label_service = LabelService()
        self.train_service = TrainService()
        self.predict_service = PredictService()
        self.llm_service = LLMService()
        self.track_service = TrackService()

    def _snapshot_error(self, trade_date: Date, snapshot_id: str) -> Optional[str]:
        """Verify the worker-provided daily_bars revision is still current and complete."""
        if not snapshot_id:
            return None
        try:
            from app.config import SQLITE_PATH

            db_path = os.getenv("SQLITE_PATH") or SQLITE_PATH
            uri = Path(db_path).resolve().as_uri() + "?mode=ro"
            with sqlite3.connect(uri, uri=True) as con:
                row = con.execute(
                    """
                    SELECT s.quality
                    FROM hub_current c
                    JOIN hub_snapshots s
                      ON s.dataset = c.dataset
                     AND s.trade_date = c.trade_date
                     AND s.snapshot_id = c.snapshot_id
                    WHERE c.dataset = 'daily_bars'
                      AND c.trade_date = ?
                      AND c.snapshot_id = ?
                    """,
                    (trade_date.isoformat(), snapshot_id),
                ).fetchone()
        except Exception as exc:
            return f"snapshot validation failed: {exc}"
        if row is None:
            return f"daily_bars snapshot {snapshot_id} is not current for {trade_date.isoformat()}"
        if row[0] != "complete":
            return f"daily_bars snapshot {snapshot_id} quality is {row[0]}"
        return None

    def _call_step1(self, trade_date: Date, from_hub: bool, snapshot_id: Optional[str]):
        """Call _step1 with hub args while tolerating legacy 1-arg overrides in tests."""
        import inspect

        fn = self._step1
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            params = {}
        accepts = "from_hub" in params and "snapshot_id" in params
        accepts_kwargs = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
        if accepts or accepts_kwargs:
            return fn(trade_date, from_hub=from_hub, snapshot_id=snapshot_id)
        return fn(trade_date)

    def run_full_pipeline(
        self,
        trade_date: Date,
        snapshot_id: Optional[str] = None,
        from_hub: bool = False,
    ) -> dict:
        """
        执行完整 8 步流水线，按依赖隔离并报告业务状态。

        参数:
            trade_date: 目标交易日
            snapshot_id: 可选的已发布日线批次号（Worker 传入时校验同一日期与当前指针）
            from_hub: 是否仅复用 Go 中台已落库数据（禁止回落 AKShare）

        返回:
            {
                "trade_date": date,
                "steps": [{"step": "...", "status": "...", "message": "..."}],
                "overall_status": "success/partial/error"
            }
        """
        logger.info(f"=== Starting full pipeline for {trade_date} ===")
        if snapshot_id:
            err = self._snapshot_error(trade_date, snapshot_id)
            if err:
                logger.error(f"Snapshot validation failed: {err}")
                return {
                    "trade_date": trade_date,
                    "snapshot_id": snapshot_id,
                    "steps": [{"step": "Snapshot Validation", "status": "error", "message": err}],
                    "overall_status": "error",
                }

        specs = [
            ("init", "Step 0: Init DB", self._step0, {}),
            ("fetch", f"Step 1: Fetch & Save data for {trade_date}", lambda: self._call_step1(trade_date, from_hub, snapshot_id), {"init": {"success"}}),
            ("features", f"Step 2: Compute Features for {trade_date}", lambda: self._step2(trade_date), {"fetch": {"success"}}),
            ("labels", f"Step 3: Build Labels up to {trade_date}", lambda: self._step3(trade_date), {"features": {"success"}}),
            ("train", f"Step 4: Train Model up to {trade_date}", lambda: self._step4(trade_date), {"features": {"success"}, "labels": {"success"}}),
            ("predict", f"Step 5: Predict for {trade_date}", lambda: self._step5(trade_date), {"fetch": {"success"}, "features": {"success"}, "train": {"success", "skipped"}}),
            ("llm", f"Step 6: LLM Recommend for {trade_date}", lambda: self._step6(trade_date), {"predict": {"success"}}),
            ("track", "Step 7: Track recommendations", lambda: self._step7(trade_date), {"init": {"success"}}),
        ]

        steps = []
        results = {}
        for key, name, func, deps in specs:
            blocked_by = [
                dep for dep, allowed in deps.items()
                if results.get(dep, {}).get("status") not in allowed
            ]
            if blocked_by:
                step = {
                    "step": name,
                    "status": "blocked",
                    "message": f"Blocked by failed dependency: {', '.join(blocked_by)}",
                }
                logger.warning(f"=== {name} blocked by {', '.join(blocked_by)} ===")
            else:
                step = self._run_step(name, func)
            results[key] = step
            steps.append(step)

        errors = [s for s in steps if s["status"] in ("error", "blocked")]
        partials = [s for s in steps if s["status"] in ("partial", "warning")]
        if errors:
            successes = [s for s in steps if s["status"] == "success"]
            overall = "partial" if successes else "error"
        elif partials:
            overall = "partial"
        else:
            overall = "success"

        logger.info(f"=== Pipeline {'completed' if overall != 'error' else 'failed'} for {trade_date} ===")
        result = {
            "trade_date": trade_date,
            "steps": steps,
            "overall_status": overall,
        }
        if snapshot_id:
            result["snapshot_id"] = snapshot_id
        return result

    # =====================================================================
    # 各步骤实现（每个步骤独立 try-except）
    # =====================================================================

    def _step0(self) -> str:
        """Step 0: 初始化数据库。"""
        init_db()
        return "Database initialized"

    def _step1(
        self,
        trade_date: Date,
        from_hub: bool = False,
        snapshot_id: Optional[str] = None,
    ) -> str:
        """Step 1: 数据获取与入库。"""
        import inspect

        fetch = self.data_service.fetch_and_save
        try:
            params = inspect.signature(fetch).parameters
        except (TypeError, ValueError):
            params = {}
        accepts = "from_hub" in params and "snapshot_id" in params
        accepts_kwargs = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
        if (from_hub or snapshot_id is not None) and (accepts or accepts_kwargs):
            result = fetch(trade_date, from_hub=from_hub, snapshot_id=snapshot_id)
        else:
            result = fetch(trade_date)
        limit_up_count = result["limit_up_count"]
        failed = result.get("failed_tasks", [])
        msg = f"Saved {limit_up_count} limit-up records"
        if failed:
            msg += f" (partial failures: {', '.join(failed)})"
            return StepResult(msg, "partial")
        return msg

    def _step2(self, trade_date: Date) -> str:
        """Step 2: 特征工程。"""
        count = self.feature_service.compute_and_save(trade_date)
        if count == 0:
            return "No features computed (no limit-up stocks)"
        return f"Saved {count} feature records"

    def _step3(self, trade_date: Date) -> str:
        """Step 3: 标签构建。"""
        count = self.label_service.build_labels_for_pipeline(trade_date)
        return f"Built {count} labels"

    def _step4(self, trade_date: Date) -> str:
        """Step 4: 模型训练。"""
        metrics = self.train_service.train(trade_date)
        if metrics is None:
            return StepResult("Skipped model training (insufficient data)", "skipped")
        return (
            f"Model trained: AUC={metrics.get('auc', 0):.4f}, "
            f"precision={metrics.get('precision', 0):.4f}, "
            f"P@3={metrics.get('precision_at_3', 0):.4f}, "
            f"P@5={metrics.get('precision_at_5', 0):.4f}, "
            f"samples={metrics.get('n_samples', 0)}"
        )

    def _step5(self, trade_date: Date) -> str:
        """Step 5: 预测。"""
        count = self.predict_service.predict_and_save(trade_date)
        if count == 0:
            return StepResult("No predictions generated", "skipped")
        return f"Saved {count} predictions"

    def _step6(self, trade_date: Date) -> str:
        """Step 6: LLM推荐。"""
        items = self.llm_service.recommend(trade_date)
        if not items:
            return "No LLM recommendations generated (check API key or data)"
        stock_list = ", ".join(f"#{it['rank']} {it['stock_code']} {it['stock_name']}" for it in items)
        return f"Received {len(items)} LLM recommendations: {stock_list}"

    def _step7(self, trade_date: Date) -> str:
        """Step 7: T+1跟踪。"""
        count = self.track_service.track_yesterday(trade_date)
        if count == 0:
            return "No tracking results (no prior recommendations)"
        return f"Saved {count} tracking results"

    def _run_step(self, step_name: str, func) -> dict:
        """执行单个流水线步骤并捕获异常。"""
        logger.info(f"=== {step_name} ===")
        try:
            result = func()
            status = getattr(result, "status", "success")
            if status not in ("success", "partial", "warning", "skipped", "error"):
                status = "success"
            return {"step": step_name, "status": status, "message": str(result)}
        except Exception as e:
            logger.error(f"{step_name} failed: {e}", exc_info=True)
            return {"step": step_name, "status": "error", "message": str(e)}
