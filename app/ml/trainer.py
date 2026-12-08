"""
LightGBM 模型训练模块。
提供数据加载、模型训练、评估和持久化功能。
"""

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
):
    """
    加载带标签的特征数据用于训练。

    函数作用:
        从数据库查询指定时间范围内的带标签特征数据，
        用于模型训练。时间范围为start_date到end_date（含）。

    入参:
        start_date: 开始日期。
        end_date: 结束日期。
        return_dates: 是否同时返回每条样本对应的 trade_date Series。

    返回值:
        默认返回 Tuple[pd.DataFrame, pd.Series]: (X, y)元组；
        当 return_dates=True 时返回 (X, y, trade_dates)。
    """
    with session_scope() as session:
        rows = (
            session.query(StockFeatures)
            .filter(
                StockFeatures.trade_date >= start_date,
                StockFeatures.trade_date <= end_date,
                StockFeatures.label.isnot(None),
            )
            .order_by(StockFeatures.trade_date, StockFeatures.stock_code)
            .all()
        )

        if not rows:
            logger.warning(f"No labeled data in [{start_date}, {end_date}]")
            if return_dates:
                return pd.DataFrame(), pd.Series(dtype=int), pd.Series(dtype=object)
            return pd.DataFrame(), pd.Series(dtype=int)

        feature_cols = get_feature_columns()
        records = []
        for r in rows:
            d = {}
            for col in feature_cols:
                d[col] = getattr(r, col, None)
            d["label"] = r.label
            d["trade_date"] = r.trade_date
            records.append(d)

        df = pd.DataFrame(records)
        X = coerce_numeric_frame(df[feature_cols])
        y = df["label"].astype(int)
        trade_dates = df["trade_date"]

        logger.info(
            f"Loaded {len(X)} samples across {trade_dates.nunique()} trading days "
            f"from {start_date} to {end_date}"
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
) -> dict:
    """
    评估模型并返回各项评估指标。

    函数作用:
        使用测试集评估模型性能，计算AUC、准确率、精确率、召回率以及
        Precision@3、Precision@5 等排序头部指标。

    入参:
        model: 训练好的LightGBM模型。
        X_test: 测试特征数据。
        y_test: 测试标签。
        trade_dates: 测试样本对应的交易日 Series（可选，用于按日计算 Precision@K）。

    返回值:
        dict: 包含以下评估指标的字典：
        - auc: AUC分数
        - accuracy: 准确率
        - precision: 精确率
        - recall: 召回率
        - precision_at_3: Top-3 精确率
        - precision_at_5: Top-5 精确率
        - n_samples: 测试样本数
    """
    if X_test.empty:
        return {}

    X_test = coerce_numeric_frame(X_test)
    y_pred_proba = model.predict(X_test)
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
    return metrics


# ===========================================================================
# 模型持久化
# ===========================================================================

def save_model(model: lgb.Booster, version: str) -> Path:
    """
    保存模型到指定目录。

    函数作用:
        将训练好的LightGBM模型保存为pickle文件，
        同时导出特征重要性到CSV文件。

    入参:
        model: 训练好的LightGBM模型。
        version: 模型版本标识（如日期字符串"20240501"）。

    返回值:
        Path: 模型文件的保存路径。
    """
    model_path = MODEL_DIR / f"model_{version}.pkl"
    importance_path = MODEL_DIR / f"importance_{version}.csv"

    with open(model_path, "wb") as f:
        pickle.dump(model, f)
    logger.info(f"Model saved to {model_path}")

    feature_cols = get_feature_columns()
    importance_df = pd.DataFrame({
        "feature": feature_cols,
        "importance": model.feature_importance(importance_type="gain"),
    }).sort_values("importance", ascending=False)
    importance_df.to_csv(importance_path, index=False)
    logger.info(f"Feature importance saved to {importance_path}")

    return model_path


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
# 滚动窗口训练
# ===========================================================================

def run_rolling_train(test_date: Date) -> dict:
    """
    使用滚动窗口训练模型。

    函数作用:
        执行完整的滚动窗口训练流程：
        1. 加载指定时间窗口的带标签数据（截止到test_date-1）
        2. 按时间顺序划分训练集和验证集（后20%为验证集）
        3. 训练LightGBM模型
        4. 评估模型性能
        5. 保存模型和特征重要性

    入参:
        test_date: 测试/预测目标日期。

    返回值:
        dict: 包含评估指标的字典，训练被跳过时返回空字典。
    """
    train_start = test_date - timedelta(days=TRAIN_WINDOW_DAYS)
    train_end = test_date - timedelta(days=1)

    X, y, trade_dates = load_training_data(train_start, train_end, return_dates=True)
    if X.empty or len(X) < MIN_TRAIN_SAMPLES:
        logger.warning(f"Not enough data for rolling train at {test_date}")
        return {}

    # 按交易日边界划分：验证集取最后 20% 的交易日，避免同日横截面样本泄漏
    X_train, y_train, X_val, y_val, val_dates = split_by_trade_date(
        X, y, trade_dates, train_ratio=0.8
    )

    model = train_model(X_train, y_train, X_val, y_val)
    if model is None:
        return {}

    metrics = evaluate_model(model, X_val, y_val, trade_dates=val_dates)

    version = test_date.strftime("%Y%m%d")
    save_model(model, version)

    logger.info(f"Rolling train complete: test_date={test_date}, metrics={metrics}")
    return metrics
