"""
概率校准模块。

在早停段（early_stop）拟合 Platt / Isotonic 概率校准器，修正
LightGBM 使用 scale_pos_weight 训练后系统性偏高的原始概率；
并提供 holdout 校准质量指标（Brier、ECE、校准斜率/截距）。

依赖约束（G1-PY-ML）：只允许标准库、numpy 与 scipy/sklearn。
"""

import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression


_EPS = 1e-6


def _logit(probs: np.ndarray) -> np.ndarray:
    """将概率裁剪到 [1e-6, 1-1e-6] 后取 logit。"""
    clipped = np.clip(np.asarray(probs, dtype=float), _EPS, 1.0 - _EPS)
    return np.log(clipped / (1.0 - clipped))


@dataclass
class ProbabilityCalibrator:
    """概率校准器（Platt / Isotonic / uncalibrated 直通）。"""

    method: str = "uncalibrated"
    platt_coef: Optional[float] = None
    platt_intercept: Optional[float] = None
    isotonic_x: Optional[List[float]] = None
    isotonic_y: Optional[List[float]] = None

    @property
    def is_fitted(self) -> bool:
        """是否已拟合为可用校准器。"""
        return self.method in ("platt", "isotonic")

    def transform(self, raw_scores: Sequence[float]) -> np.ndarray:
        """
        将原始预测分数转换为校准概率。

        入参:
            raw_scores: 原始模型概率（0~1 或任意标量分数）。

        返回值:
            np.ndarray: 严格位于 [0.0, 1.0] 的校准概率数组。
        """
        scores = np.asarray(raw_scores, dtype=float).ravel()
        if scores.size == 0:
            return scores

        if self.method == "platt" and self.platt_coef is not None and self.platt_intercept is not None:
            z = _logit(scores)
            logits = float(self.platt_coef) * z + float(self.platt_intercept)
            out = 1.0 / (1.0 + np.exp(-logits))
            return np.clip(out, 0.0, 1.0)

        if self.method == "isotonic" and self.isotonic_x and self.isotonic_y:
            out = np.interp(scores, np.asarray(self.isotonic_x, dtype=float), np.asarray(self.isotonic_y, dtype=float))
            return np.clip(out, 0.0, 1.0)

        return np.clip(scores, 0.0, 1.0)


def _resolve_method(method: Optional[str]) -> str:
    """解析校准方法：auto 读取 CALIBRATION_METHOD 环境变量，默认 platt。"""
    value = method
    if value is None or str(value).strip().lower() == "auto":
        value = os.getenv("CALIBRATION_METHOD", "platt")
    value = str(value).strip().lower()
    if value in ("off", "none", "uncalibrated", "disabled", ""):
        return "uncalibrated"
    if value not in ("platt", "isotonic"):
        return "platt"
    return value


def fit_calibrator(
    raw_scores: Sequence[float],
    y_true: Sequence[int],
    method: str = "auto",
) -> ProbabilityCalibrator:
    """
    在给定样本上拟合概率校准器。

    函数作用:
        仅在允许的数据段（训练时为 early_stop 段）拟合 Platt 或 Isotonic
        校准器。样本不足、单类别、退化或非单调时返回 uncalibrated 直通。

    入参:
        raw_scores: 模型原始预测概率。
        y_true: 真实标签（0/1）。
        method: "auto"（默认读取 CALIBRATION_METHOD，未设置用 platt）、
            "platt"、"isotonic" 或 "off"。

    返回值:
        ProbabilityCalibrator: 已拟合或降级的校准器。
    """
    resolved = _resolve_method(method)
    if resolved == "uncalibrated":
        return ProbabilityCalibrator(method="uncalibrated")

    scores = np.asarray(raw_scores, dtype=float).ravel()
    y = np.asarray(y_true, dtype=int).ravel()

    if scores.size != y.size or scores.size < 6:
        return ProbabilityCalibrator(method="uncalibrated")
    if len(np.unique(y)) < 2:
        return ProbabilityCalibrator(method="uncalibrated")

    scores = np.where(np.isfinite(scores), scores, 0.5)
    scores = np.clip(scores, _EPS, 1.0 - _EPS)

    if resolved == "platt":
        try:
            z = _logit(scores).reshape(-1, 1)
            lr = LogisticRegression(C=1e6, solver="lbfgs", max_iter=1000)
            lr.fit(z, y)
            coef = float(lr.coef_[0][0])
            intercept = float(lr.intercept_[0])
            if not np.isfinite(coef) or coef <= 0 or not np.isfinite(intercept):
                return ProbabilityCalibrator(method="uncalibrated")
            return ProbabilityCalibrator(
                method="platt",
                platt_coef=coef,
                platt_intercept=intercept,
            )
        except Exception:
            return ProbabilityCalibrator(method="uncalibrated")

    try:
        iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
        iso.fit(scores, y)
        x_thresholds = np.asarray(getattr(iso, "X_thresholds_", []), dtype=float)
        y_thresholds = np.asarray(getattr(iso, "y_thresholds_", []), dtype=float)
        if x_thresholds.size == 0 or y_thresholds.size == 0:
            return ProbabilityCalibrator(method="uncalibrated")
        return ProbabilityCalibrator(
            method="isotonic",
            isotonic_x=x_thresholds.tolist(),
            isotonic_y=y_thresholds.tolist(),
        )
    except Exception:
        return ProbabilityCalibrator(method="uncalibrated")


def compute_calibration_metrics(
    y_true: Sequence[int],
    probs: Sequence[float],
    n_bins: int = 5,
) -> Dict[str, Any]:
    """
    计算概率校准质量指标。

    函数作用:
        输出 Brier 分数、期望校准误差（ECE）、逻辑校准斜率/截距、
        平均预测概率与正样本比例；单类别或退化时斜率/截距返回 None。

    入参:
        y_true: 真实标签（0/1）。
        probs: 预测概率。
        n_bins: ECE 分箱数量，默认 5。

    返回值:
        dict: brier_score / ece / calibration_slope / calibration_intercept /
        mean_pred / positive_rate。
    """
    y = np.asarray(y_true, dtype=float).ravel()
    p = np.clip(np.asarray(probs, dtype=float).ravel(), 0.0, 1.0)

    if y.size == 0 or y.size != p.size:
        return {
            "brier_score": None,
            "ece": None,
            "calibration_slope": None,
            "calibration_intercept": None,
            "mean_pred": None,
            "positive_rate": None,
        }

    brier_score = float(np.mean((p - y) ** 2))
    mean_pred = float(np.mean(p))
    positive_rate = float(np.mean(y))

    # ECE：按预测概率等宽分箱统计加权绝对偏差
    bins = max(1, int(n_bins))
    edges = np.linspace(0.0, 1.0, bins + 1)
    ece = 0.0
    for idx in range(bins):
        lo, hi = edges[idx], edges[idx + 1]
        if idx == bins - 1:
            mask = (p >= lo) & (p <= hi)
        else:
            mask = (p >= lo) & (p < hi)
        count = int(np.sum(mask))
        if count == 0:
            continue
        ece += (count / p.size) * abs(float(np.mean(p[mask])) - float(np.mean(y[mask])))
    ece = float(ece)

    calibration_slope: Optional[float] = None
    calibration_intercept: Optional[float] = None
    if len(np.unique(y)) >= 2:
        try:
            z = _logit(p).reshape(-1, 1)
            if float(np.std(z)) > 1e-12:
                lr = LogisticRegression(C=1e6, solver="lbfgs", max_iter=1000)
                lr.fit(z, y.astype(int))
                slope = float(lr.coef_[0][0])
                intercept = float(lr.intercept_[0])
                if np.isfinite(slope) and np.isfinite(intercept):
                    calibration_slope = slope
                    calibration_intercept = intercept
        except Exception:
            pass

    return {
        "brier_score": brier_score,
        "ece": ece,
        "calibration_slope": calibration_slope,
        "calibration_intercept": calibration_intercept,
        "mean_pred": mean_pred,
        "positive_rate": positive_rate,
    }
