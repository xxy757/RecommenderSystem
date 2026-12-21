"""
LightGBM 模型训练模块。
提供数据加载、模型训练、评估和持久化功能。
"""

import inspect
import math
import pickle
from datetime import date as Date, timedelta
from pathlib import Path
from typing import Optional, Tuple

import numpy as np
import pandas as pd
from loguru import logger

import lightgbm as lgb
from sklearn.model_selection import train_test_split
from sklearn.metrics import roc_auc_score, accuracy_score, precision_score, recall_score

from app.ml.features import get_feature_columns, coerce_numeric_frame
from app.ml.calibrator import (
    ProbabilityCalibrator,
    compute_calibration_metrics,
    fit_calibrator,
)
from app.config import TRAIN_WINDOW_DAYS, MIN_TRAIN_SAMPLES, EARLY_STOPPING_ROUNDS, MODEL_DIR
from app.repository import session_scope
from app.models.orm import StockFeatures


# ===========================================================================
# 数据加载
# ===========================================================================

def load_training_data(
    start_date: Date,
    end_date: Date,
    return_dates: bool = False,
    as_of: Optional[Date] = None,
):
    """
    加载带标签的特征数据用于训练。

    函数作用:
        从数据库查询指定时间范围内的特征数据，并通过标签来源接口
        读取在 as_of 时点已可用的标签。只包含已可用标签的样本，
        不使用特征表中可能残留的历史标签列。

    入参:
        start_date: 开始日期。
        end_date: 结束日期。
        return_dates: 是否同时返回每条样本对应的 trade_date Series。
        as_of: 标签可见性截止日期（通常为预测日盘后日期）；
            未指定时保守使用 end_date。

    返回值:
        默认返回 Tuple[pd.DataFrame, pd.Series]: (X, y)元组；
        当 return_dates=True 时返回 (X, y, trade_dates)。
    """
    if as_of is None:
        as_of = end_date

    from app.repository.label_source import resolve_labels

    with session_scope() as session:
        rows = (
            session.query(StockFeatures)
            .filter(
                StockFeatures.trade_date >= start_date,
                StockFeatures.trade_date <= end_date,
            )
            .order_by(StockFeatures.trade_date, StockFeatures.stock_code)
            .all()
        )

        if not rows:
            logger.warning(f"No feature data in [{start_date}, {end_date}]")
            if return_dates:
                return pd.DataFrame(), pd.Series(dtype=int), pd.Series(dtype=object)
            return pd.DataFrame(), pd.Series(dtype=int)

        labels = resolve_labels(session, start_date, end_date, as_of)

        feature_cols = get_feature_columns()
        records = []
        for r in rows:
            key = (r.trade_date, r.stock_code)
            if key not in labels or labels[key] is None:
                continue
            d = {}
            for col in feature_cols:
                d[col] = getattr(r, col, None)
            d["label"] = int(labels[key])
            d["trade_date"] = r.trade_date
            records.append(d)

        if not records:
            logger.warning(
                f"No available labels in [{start_date}, {end_date}] as_of {as_of}"
            )
            if return_dates:
                return pd.DataFrame(), pd.Series(dtype=int), pd.Series(dtype=object)
            return pd.DataFrame(), pd.Series(dtype=int)

        df = pd.DataFrame(records)
        X = coerce_numeric_frame(df[feature_cols])
        y = df["label"].astype(int)
        trade_dates = df["trade_date"]

        logger.info(
            f"Loaded {len(X)} labeled samples across {trade_dates.nunique()} trading days "
            f"from {start_date} to {end_date} as_of={as_of}"
        )
        if return_dates:
            return X, y, trade_dates
        return X, y


def split_by_trade_date(
    X: pd.DataFrame,
    y: pd.Series,
    trade_dates: Optional[pd.Series] = None,
    train_ratio: float = 0.8,
) -> Tuple[pd.DataFrame, pd.Series, pd.DataFrame, pd.Series, Optional[pd.Series]]:
    """
    按交易日（trade_date）边界切分训练集与验证集，防止同日横截面样本同时出现在训练和验证集。

    函数作用:
        如果提供了 trade_dates 且包含至少 2 个不同交易日，则按唯一交易日排序后
        以 train_ratio 切分交易日集合，确保同一交易日的所有股票完整落在训练集或验证集；
        若只有 1 个交易日或未提供 trade_dates，则退化为按样本顺序切分。

    入参:
        X: 特征 DataFrame。
        y: 标签 Series。
        trade_dates: 每条样本对应的交易日 Series（可选）。
        train_ratio: 训练集比例，默认 0.8。

    返回值:
        Tuple[X_train, y_train, X_val, y_val, val_dates]
    """
    if trade_dates is not None and len(trade_dates) == len(X):
        unique_dates = sorted(pd.Series(trade_dates).dropna().unique())
        if len(unique_dates) >= 2:
            n_train_days = max(1, min(int(len(unique_dates) * train_ratio), len(unique_dates) - 1))
            cutoff_date = unique_dates[n_train_days - 1]
            train_mask = (trade_dates <= cutoff_date).values
            val_mask = ~train_mask
            if train_mask.sum() >= MIN_TRAIN_SAMPLES and val_mask.sum() > 0:
                return (
                    X.iloc[train_mask].reset_index(drop=True),
                    y.iloc[train_mask].reset_index(drop=True),
                    X.iloc[val_mask].reset_index(drop=True),
                    y.iloc[val_mask].reset_index(drop=True),
                    trade_dates.iloc[val_mask].reset_index(drop=True),
                )

    split_idx = int(len(X) * train_ratio)
    val_dates = trade_dates.iloc[split_idx:].reset_index(drop=True) if trade_dates is not None else None
    return (
        X.iloc[:split_idx].reset_index(drop=True),
        y.iloc[:split_idx].reset_index(drop=True),
        X.iloc[split_idx:].reset_index(drop=True),
        y.iloc[split_idx:].reset_index(drop=True),
        val_dates,
    )


def split_temporal_segments(
    trade_dates: pd.Series,
    train_ratio: float = 0.7,
    early_stop_ratio: float = 0.1,
) -> Optional[dict]:
    """
    按交易日将样本划分为训练、早停、独立留出三段（约 70/10/20）。

    函数作用:
        只在唯一交易日边界切分，不拆开同一交易日的横截面样本。
        交易日不足 3 天时无法形成三个独立时段，返回 None。

    入参:
        trade_dates: 每条样本对应的交易日 Series。
        train_ratio: 训练段日期比例，默认 0.7。
        early_stop_ratio: 早停段日期比例，默认 0.1。

    返回值:
        Optional[dict]: 三段起止日期与日期列表；日期不足时返回 None。
    """
    unique_dates = sorted(pd.Series(trade_dates).dropna().unique())
    n = len(unique_dates)
    if n < 3:
        return None

    # 使用累计边界避免分别取整造成的断点漂移；epsilon 规避 0.7+0.1 浮点误差
    eps = 1e-9
    train_end_idx = int(math.floor(n * train_ratio + eps))
    early_end_idx = int(math.floor(n * (train_ratio + early_stop_ratio) + eps))
    train_end_idx = max(1, min(train_end_idx, n - 2))
    early_end_idx = max(train_end_idx + 1, min(early_end_idx, n - 1))

    train_dates = unique_dates[:train_end_idx]
    early_dates = unique_dates[train_end_idx:early_end_idx]
    holdout_dates = unique_dates[early_end_idx:]
    return {
        "train": {"start": train_dates[0], "end": train_dates[-1], "dates": train_dates},
        "early_stop": {"start": early_dates[0], "end": early_dates[-1], "dates": early_dates},
        "holdout": {"start": holdout_dates[0], "end": holdout_dates[-1], "dates": holdout_dates},
    }


def _segment_mask(trade_dates: pd.Series, segment_dates: list) -> pd.Series:
    """返回指定日期列表对应的样本布尔掩码。"""
    return pd.Series(trade_dates).isin(segment_dates)


def _purge_reaching_segment(
    trade_dates: pd.Series,
    eligible_mask: pd.Series,
    next_segment_start: Date,
    next_session_fn,
) -> Tuple[pd.Series, int]:
    """
    剔除标签真实目标日触及下一段的样本（按整日剔除，保留同日横截面）。

    目标日由交易日历的精确下一交易日给出；日历无法确认目标日时也剔除。
    返回保留掩码（仅对 eligible_mask 内样本生效）及剔除行数。
    """
    keep_dates = {}
    purged = 0
    kept = pd.Series(False, index=trade_dates.index)
    for idx in trade_dates.index[eligible_mask]:
        day = trade_dates.loc[idx]
        if day not in keep_dates:
            target = next_session_fn(day)
            keep_dates[day] = target is not None and target < next_segment_start
        if keep_dates[day]:
            kept.loc[idx] = True
        else:
            purged += 1
    return kept, purged


def _has_both_classes(y: pd.Series) -> bool:
    """判断标签中是否同时存在正负类。"""
    if len(y) == 0:
        return False
    pos = int((y == 1).sum())
    return 0 < pos < len(y)


# ===========================================================================
# 模型训练
# ===========================================================================

def train_model(
    X_train: pd.DataFrame,
    y_train: pd.Series,
    X_val: pd.DataFrame,
    y_val: pd.Series,
) -> Optional[lgb.Booster]:
    """
    使用早停（early stopping）训练LightGBM二分类模型。

    函数作用:
        使用LightGBM训练二分类模型，支持早停策略防止过拟合。
        自动计算类别权重处理数据不平衡问题。

    入参:
        X_train: 训练特征数据。
        y_train: 训练标签。
        X_val: 验证特征数据（可选）。
        y_val: 验证标签（可选）。

    返回值:
        lgb.Booster或None: 训练好的模型对象，训练数据不足时返回None。
    """
    if X_train is None or X_train.empty:
        logger.warning("Empty training data, cannot train model")
        return None

    # 入口统一数值化：外部传入的 DataFrame 也可能有 object dtype 列（整列 NULL 等）
    X_train = coerce_numeric_frame(X_train)
    if X_val is not None and len(X_val) > 0:
        X_val = coerce_numeric_frame(X_val)

    if len(X_train) < MIN_TRAIN_SAMPLES:
        logger.warning(
            f"Insufficient training samples: {len(X_train)} < {MIN_TRAIN_SAMPLES}"
        )
        return None

    # 对不平衡数据计算类别权重
    pos_count = int(y_train.sum())
    neg_count = len(y_train) - pos_count
    if pos_count > 0 and neg_count > 0:
        scale_pos_weight = neg_count / pos_count
    else:
        scale_pos_weight = 1.0

    logger.info(
        f"Training: {len(X_train)} samples, pos={pos_count}, "
        f"neg={neg_count}, scale_pos_weight={scale_pos_weight:.2f}"
    )

    train_data = lgb.Dataset(X_train, label=y_train)
    if X_val is not None and len(X_val) > 0:
        val_data = lgb.Dataset(X_val, label=y_val, reference=train_data)
        valid_sets = [train_data, val_data]
        valid_names = ["train", "valid"]
    else:
        valid_sets = None
        valid_names = None

    # 当训练样本量较小时（如单元测试几十条样本），自动下调 min_data_in_leaf 以免无法分裂；
    # 生产环境（几百至上千条样本）使用 min_data_in_leaf=25 配合 num_leaves=15 抑制过拟合。
    min_leaf = min(25, max(5, len(X_train) // 4))

    params = {
        "objective": "binary",
        "metric": "auc",
        "boosting_type": "gbdt",
        "num_leaves": 15,
        "learning_rate": 0.05,
        "feature_fraction": 0.8,
        "bagging_fraction": 0.8,
        "bagging_freq": 5,
        "verbosity": -1,
        "scale_pos_weight": scale_pos_weight,
        "random_state": 42,
        "min_data_in_leaf": min_leaf,
    }

    callbacks = []
    if valid_sets:
        callbacks.append(lgb.early_stopping(EARLY_STOPPING_ROUNDS, verbose=False))

    model = lgb.train(
        params,
        train_data,
        num_boost_round=500,
        valid_sets=valid_sets,
        valid_names=valid_names,
        callbacks=callbacks,
    )

    return model


def _compute_precision_at_k(
    y_true: pd.Series,
    y_score: np.ndarray,
    k: int,
    trade_dates: Optional[pd.Series] = None,
) -> float:
    """
    计算 Precision@K（Top-K 精确率）。

    函数作用:
        如果提供了 trade_dates，则按每个交易日独立取预测概率最高的 Top-K 只股票
        计算命中率，再对所有交易日求平均（与线上每日推荐 Top-K 口径严格一致）；
        若未提供 trade_dates，则在整体测试集上取预测概率最高的 Top-K 计算命中率。
    """
    if len(y_true) == 0 or k <= 0:
        return 0.0

    df_eval = pd.DataFrame({
        "y_true": np.asarray(y_true, dtype=int),
        "y_score": np.asarray(y_score, dtype=float),
    })

    if trade_dates is not None and len(trade_dates) == len(df_eval):
        df_eval["trade_date"] = pd.Series(trade_dates).values
        daily_precisions = []
        for _, grp in df_eval.groupby("trade_date"):
            if grp.empty:
                continue
            top_k = grp.sort_values("y_score", ascending=False).head(k)
            daily_precisions.append(float(top_k["y_true"].mean()))
        if daily_precisions:
            return float(np.mean(daily_precisions))

    top_k = df_eval.sort_values("y_score", ascending=False).head(k)
    return float(top_k["y_true"].mean())


def evaluate_model(
    model: lgb.Booster,
    X_test: pd.DataFrame,
    y_test: pd.Series,
    trade_dates: Optional[pd.Series] = None,
    calibrator: Optional[ProbabilityCalibrator] = None,
) -> dict:
    """
    评估模型并返回各项评估指标。

    函数作用:
        使用测试集评估模型性能，计算AUC、准确率、精确率、召回率以及
        Precision@3、Precision@5 等排序头部指标。当提供已拟合的概率
        校准器时，在独立留出集上同时输出校准后 Brier/ECE/斜率/截距
        与原始 Brier 分数。

    入参:
        model: 训练好的LightGBM模型。
        X_test: 测试特征数据。
        y_test: 测试标签。
        trade_dates: 测试样本对应的交易日 Series（可选，用于按日计算 Precision@K）。
        calibrator: 早停段拟合的概率校准器（可选）。

    返回值:
        dict: 包含以下评估指标的字典：
        - auc: AUC分数
        - accuracy: 准确率
        - precision: 精确率
        - recall: 召回率
        - precision_at_3: Top-3 精确率
        - precision_at_5: Top-5 精确率
        - n_samples: 测试样本数
        - brier_score / raw_brier_score / ece
        - calibration_slope / calibration_intercept / calibration_method
    """
    if X_test.empty:
        return {}

    X_test = coerce_numeric_frame(X_test)
    raw_scores = np.asarray(model.predict(X_test), dtype=float)

    if calibrator is not None and getattr(calibrator, "method", "uncalibrated") != "uncalibrated":
        y_pred_proba = np.asarray(calibrator.transform(raw_scores), dtype=float)
        calibration_method = calibrator.method
    else:
        y_pred_proba = raw_scores
        calibration_method = getattr(calibrator, "method", "uncalibrated") if calibrator is not None else "uncalibrated"

    y_pred = (y_pred_proba >= 0.5).astype(int)

    metrics = {
        "auc": roc_auc_score(y_test, y_pred_proba) if len(set(y_test)) > 1 else 0.5,
        "accuracy": accuracy_score(y_test, y_pred),
        "precision": precision_score(y_test, y_pred, zero_division=0),
        "recall": recall_score(y_test, y_pred, zero_division=0),
        "precision_at_3": _compute_precision_at_k(y_test, y_pred_proba, 3, trade_dates),
        "precision_at_5": _compute_precision_at_k(y_test, y_pred_proba, 5, trade_dates),
        "n_samples": len(y_test),
    }

    cal_metrics = compute_calibration_metrics(y_test, y_pred_proba)
    raw_metrics = compute_calibration_metrics(y_test, raw_scores)
    metrics.update({
        "brier_score": cal_metrics.get("brier_score"),
        "raw_brier_score": raw_metrics.get("brier_score"),
        "ece": cal_metrics.get("ece"),
        "calibration_slope": cal_metrics.get("calibration_slope"),
        "calibration_intercept": cal_metrics.get("calibration_intercept"),
        "calibration_method": calibration_method,
    })
    return metrics


def _evaluate_holdout(
    model: lgb.Booster,
    X_holdout: pd.DataFrame,
    y_holdout: pd.Series,
    holdout_dates: pd.Series,
    calibrator: Optional[ProbabilityCalibrator],
) -> dict:
    """调用 evaluate_model 并兼容不接受 calibrator 的包装/替换实现。"""
    accepts_calibrator = False
    try:
        params = inspect.signature(evaluate_model).parameters
        accepts_calibrator = "calibrator" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        accepts_calibrator = False
    if accepts_calibrator:
        return evaluate_model(
            model,
            X_holdout,
            y_holdout,
            trade_dates=holdout_dates,
            calibrator=calibrator,
        )
    return evaluate_model(
        model, X_holdout, y_holdout, trade_dates=holdout_dates
    )


# ===========================================================================
# 模型持久化
# ===========================================================================

def save_model(
    model: lgb.Booster,
    version: str,
    calibrator: Optional[ProbabilityCalibrator] = None,
) -> Path:
    """
    保存模型到指定目录。

    函数作用:
        将训练好的LightGBM模型保存为pickle文件，
        同时导出特征重要性到CSV文件。若提供概率校准器，
        在同一目录保存向后兼容的 sidecar 文件 calibrator_{version}.pkl。

    入参:
        model: 训练好的LightGBM模型。
        version: 模型版本标识（如日期字符串"20240501"）。
        calibrator: 早停段拟合的概率校准器（可选）。

    返回值:
        Path: 模型文件的保存路径。
    """
    model_path = MODEL_DIR / f"model_{version}.pkl"
    importance_path = MODEL_DIR / f"importance_{version}.csv"

    with open(model_path, "wb") as f:
        pickle.dump(model, f)
    logger.info(f"Model saved to {model_path}")

    if calibrator is not None:
        calibrator_path = MODEL_DIR / f"calibrator_{version}.pkl"
        with open(calibrator_path, "wb") as f:
            pickle.dump(calibrator, f)
        logger.info(f"Calibrator saved to {calibrator_path}")

    feature_cols = get_feature_columns()
    importance_df = pd.DataFrame({
        "feature": feature_cols,
        "importance": model.feature_importance(importance_type="gain"),
    }).sort_values("importance", ascending=False)
    importance_df.to_csv(importance_path, index=False)
    logger.info(f"Feature importance saved to {importance_path}")

    return model_path


def load_calibrator(model_path: Path) -> Optional[ProbabilityCalibrator]:
    """
    加载模型同目录的概率校准器 sidecar。

    函数作用:
        根据模型文件路径推导版本号并尝试读取 calibrator_{version}.pkl；
        旧版模型没有 sidecar 时返回 None，由调用方回退原始分数。

    入参:
        model_path: 模型文件路径（model_YYYYMMDD.pkl）。

    返回值:
        Optional[ProbabilityCalibrator]: 校准器对象，缺失或损坏时返回 None。
    """
    if model_path is None:
        return None
    path = Path(model_path)
    stem = path.stem
    if not stem.startswith("model_"):
        return None
    version = stem[len("model_"):]
    calibrator_path = path.parent / f"calibrator_{version}.pkl"
    if not calibrator_path.exists():
        return None
    try:
        with open(calibrator_path, "rb") as f:
            calibrator = pickle.load(f)
        if isinstance(calibrator, ProbabilityCalibrator):
            return calibrator
        return None
    except Exception as exc:
        logger.warning(f"Failed to load calibrator from {calibrator_path}: {exc}")
        return None


def load_model(model_path: Optional[Path] = None) -> Tuple[Optional[lgb.Booster], Optional[str]]:
    """
    从MODEL_DIR加载模型。

    函数作用:
        加载已保存的LightGBM模型。如果未指定路径，则自动加载最新版本的模型。

    入参:
        model_path: 模型文件路径（可选），如不指定则加载最新模型。

    返回值:
        Tuple[lgb.Booster或None, str或None]: (模型对象, 版本字符串)元组，
        找不到模型时返回(None, None)。
    """
    if model_path:
        path = model_path
    else:
        files = sorted(MODEL_DIR.glob("model_*.pkl"), reverse=True)
        if not files:
            logger.warning("No saved model found")
            return None, None
        path = files[0]

    with open(path, "rb") as f:
        model = pickle.load(f)
    version = path.stem.replace("model_", "")
    logger.info(f"Model loaded from {path}, version={version}")
    return model, version


# ===========================================================================
# 历史版本选择与滚动窗口训练
# ===========================================================================

def _parse_model_version(path: Path) -> Optional[Date]:
    """从 model_YYYYMMDD.pkl 文件名解析合法版本日期，非法名称返回 None。"""
    stem = path.stem
    if not stem.startswith("model_"):
        return None
    version = stem[len("model_"):]
    if len(version) != 8 or not version.isdigit():
        return None
    try:
        return Date(int(version[:4]), int(version[4:6]), int(version[6:]))
    except ValueError:
        return None


def find_model_for_date(trade_date: Date, model_dir: Optional[Path] = None) -> Optional[Path]:
    """
    按截止日期选择最新合法模型文件，不打开或反序列化任何文件。

    只接受合法日期版本且版本日期 <= trade_date 的 model_YYYYMMDD.pkl；
    非法文件名、损坏文件名和未来版本均被忽略。无可用版本返回 None。
    """
    directory = Path(model_dir) if model_dir is not None else MODEL_DIR
    if not directory.exists():
        return None

    candidates = []
    for path in directory.iterdir():
        if not path.is_file() or path.suffix != ".pkl":
            continue
        version_date = _parse_model_version(path)
        if version_date is None or version_date > trade_date:
            continue
        candidates.append((version_date, path))
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item[0], item[1].name))[1]


def load_model_for_date(
    trade_date: Date, model_dir: Optional[Path] = None
) -> Tuple[Optional[lgb.Booster], Optional[str]]:
    """按截止日期选择并加载最新合法模型；无可用版本时返回 (None, None)。"""
    path = find_model_for_date(trade_date, model_dir=model_dir)
    if path is None:
        logger.warning(f"No model version on or before {trade_date}")
        return None, None
    return load_model(path)


def _skip_train(test_date: Date, reason: str, **detail) -> dict:
    """显式返回跳过结果并记录原因。"""
    logger.warning(f"Rolling train skipped for {test_date}: {reason} ({detail})")
    result = {"status": "skipped", "reason": reason}
    result.update(detail)
    return result


def run_rolling_train(test_date: Date) -> dict:
    """
    使用滚动窗口训练模型。

    函数作用:
        执行完整的滚动窗口训练流程：
        1. 加载截止 test_date-1 且在 test_date 盘后已可用的标签
        2. 按交易日约 70/10/20 划分训练、早停、独立留出三段
        3. 剔除训练/早停尾部真实目标日触及下一段的样本
        4. 仅用训练段训练、早停段提前停止，留出段只做最终评估
        5. 保存模型和特征重要性

    入参:
        test_date: 预测目标日期，同时作为标签可见性截止 as_of。

    返回值:
        dict: 成功时包含最终指标与三段可观测范围/行数/剔除数；
        不足或类不足时返回 {"status": "skipped", "reason": ...}。
    """
    from app.utils.market_calendar import next_session

    train_start = test_date - timedelta(days=TRAIN_WINDOW_DAYS)
    train_end = test_date - timedelta(days=1)

    X, y, trade_dates = load_training_data(
        train_start, train_end, return_dates=True, as_of=test_date
    )
    if X.empty or len(X) < MIN_TRAIN_SAMPLES:
        return _skip_train(test_date, "insufficient_total_samples", rows=int(len(X)))

    X = X.reset_index(drop=True)
    y = y.reset_index(drop=True)
    trade_dates = trade_dates.reset_index(drop=True)

    segments = split_temporal_segments(trade_dates)
    if segments is None:
        return _skip_train(
            test_date,
            "insufficient_trading_days",
            trading_days=int(pd.Series(trade_dates).nunique()),
        )

    train_dates = segments["train"]["dates"]
    early_dates = segments["early_stop"]["dates"]
    holdout_dates = segments["holdout"]["dates"]

    train_mask = _segment_mask(trade_dates, train_dates)
    early_mask = _segment_mask(trade_dates, early_dates)
    holdout_mask = _segment_mask(trade_dates, holdout_dates)

    # 训练/早停尾部标签的真实目标日不得触及下一段（不拆同日横截面）
    train_keep, purged_train = _purge_reaching_segment(
        trade_dates, train_mask, segments["early_stop"]["start"], next_session
    )
    early_keep, purged_early = _purge_reaching_segment(
        trade_dates, early_mask, segments["holdout"]["start"], next_session
    )

    train_mask = train_keep
    early_mask = early_keep

    X_train, y_train = X.iloc[train_mask.values].reset_index(drop=True), y.iloc[train_mask.values].reset_index(drop=True)
    X_early, y_early = X.iloc[early_mask.values].reset_index(drop=True), y.iloc[early_mask.values].reset_index(drop=True)
    early_dates_used = trade_dates.iloc[early_mask.values].reset_index(drop=True)
    X_holdout, y_holdout = X.iloc[holdout_mask.values].reset_index(drop=True), y.iloc[holdout_mask.values].reset_index(drop=True)
    holdout_dates_used = trade_dates.iloc[holdout_mask.values].reset_index(drop=True)

    def _range(dates_list) -> dict:
        return {
            "start": dates_list[0].isoformat(),
            "end": dates_list[-1].isoformat(),
            "days": len(dates_list),
        }

    used_train_dates = sorted(trade_dates.iloc[train_mask.values].unique())
    used_early_dates = sorted(early_dates_used.unique())
    used_holdout_dates = sorted(holdout_dates_used.unique())
    segment_info = {
        "train": {
            **(_range(used_train_dates) if used_train_dates else {"start": None, "end": None, "days": 0}),
            "rows": int(len(X_train)),
            "purged_rows": int(purged_train),
        },
        "early_stop": {
            **(_range(used_early_dates) if used_early_dates else {"start": None, "end": None, "days": 0}),
            "rows": int(len(X_early)),
            "purged_rows": int(purged_early),
        },
        "holdout": {
            **(_range(used_holdout_dates) if used_holdout_dates else {"start": None, "end": None, "days": 0}),
            "rows": int(len(X_holdout)),
            "purged_rows": 0,
        },
    }

    if len(X_train) < MIN_TRAIN_SAMPLES:
        return _skip_train(
            test_date,
            "insufficient_train_samples",
            rows=int(len(X_train)),
            segments=segment_info,
        )
    for name, count in (
        ("early_stop", len(X_early)),
        ("holdout", len(X_holdout)),
    ):
        if count == 0:
            return _skip_train(
                test_date,
                f"empty_{name}_samples",
                segments=segment_info,
            )

    # 训练/早停需要两类标签；留出段标签不影响是否拟合模型
    for name, labels in (
        ("train", y_train),
        ("early_stop", y_early),
    ):
        if not _has_both_classes(labels):
            return _skip_train(
                test_date,
                f"class_insufficient_{name}",
                segments=segment_info,
            )

    model = train_model(X_train, y_train, X_early, y_early)
    if model is None:
        return _skip_train(test_date, "training_failed", segments=segment_info)

    # 概率校准器严格只在早停段拟合，绝不触碰 holdout
    early_raw_scores = model.predict(X_early)
    calibrator = fit_calibrator(early_raw_scores, y_early)

    version = test_date.strftime("%Y%m%d")
    save_model(model, version, calibrator=calibrator)

    # 独立留出段只用于最终评估，绝不参与早停、模型选择或校准拟合
    metrics = _evaluate_holdout(
        model, X_holdout, y_holdout, holdout_dates_used, calibrator
    )
    holdout_auc_available = _has_both_classes(y_holdout)
    if not holdout_auc_available:
        metrics["auc"] = None
        metrics["evaluation_status"] = "auc_unavailable_single_class"
    else:
        metrics["evaluation_status"] = "evaluated"

    metrics.update({
        "status": "evaluated",
        "version": version,
        "auc_available": holdout_auc_available,
        "best_iteration": int(getattr(model, "best_iteration", 0) or 0),
        "num_trees": int(model.num_trees()),
        "early_stopping_used": True,
        "holdout_used_for_early_stopping": False,
        "calibration_method": getattr(calibrator, "method", "uncalibrated"),
        "holdout_used_for_calibration": False,
        "segments": segment_info,
    })
    logger.info(f"Rolling train complete: test_date={test_date}, metrics={metrics}")
    return metrics
