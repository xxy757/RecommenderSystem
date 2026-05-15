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

from app.ml.features import get_feature_columns
from app.config import TRAIN_WINDOW_DAYS, MIN_TRAIN_SAMPLES, EARLY_STOPPING_ROUNDS, MODEL_DIR
from app.repository import session_scope
from app.models.orm import StockFeatures


# ===========================================================================
# 数据加载
# ===========================================================================

def load_training_data(start_date: Date, end_date: Date) -> Tuple[pd.DataFrame, pd.Series]:
    """
    加载带标签的特征数据用于训练。
    时间范围：start_date <= trade_date <= end_date。
    返回 (X, y)，其中 y = label 列。
    """
    with session_scope() as session:
        rows = (
            session.query(StockFeatures)
            .filter(
                StockFeatures.trade_date >= start_date,
                StockFeatures.trade_date <= end_date,
                StockFeatures.label.isnot(None),
            )
            .order_by(StockFeatures.trade_date)
            .all()
        )

        if not rows:
            logger.warning(f"No labeled data in [{start_date}, {end_date}]")
            return pd.DataFrame(), pd.Series(dtype=int)

        feature_cols = get_feature_columns()
        records = []
        for r in rows:
            d = {}
            for col in feature_cols:
                d[col] = getattr(r, col, None)
            d["label"] = r.label
            records.append(d)

        df = pd.DataFrame(records)
        X = df[feature_cols].fillna(0)
        y = df["label"].astype(int)

        logger.info(f"Loaded {len(X)} samples from {start_date} to {end_date}")
        return X, y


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
    使用早停（early stopping）训练 LightGBM 二分类模型。
    训练数据不足时返回 None。

    参数:
        X_train: 训练特征
        y_train: 训练标签
        X_val: 验证特征
        y_val: 验证标签
    """
    if X_train is None or X_train.empty:
        logger.warning("Empty training data, cannot train model")
        return None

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

    params = {
        "objective": "binary",
        "metric": "auc",
        "boosting_type": "gbdt",
        "num_leaves": 31,
        "learning_rate": 0.05,
        "feature_fraction": 0.8,
        "bagging_fraction": 0.8,
        "bagging_freq": 5,
        "verbosity": -1,
        "scale_pos_weight": scale_pos_weight,
        "random_state": 42,
        "min_data_in_leaf": 5,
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


def evaluate_model(model: lgb.Booster, X_test: pd.DataFrame, y_test: pd.Series) -> dict:
    """评估模型并返回包含各项指标的字典。"""
    if X_test.empty:
        return {}

    y_pred_proba = model.predict(X_test)
    y_pred = (y_pred_proba >= 0.5).astype(int)

    metrics = {
        "auc": roc_auc_score(y_test, y_pred_proba) if len(set(y_test)) > 1 else 0.5,
        "accuracy": accuracy_score(y_test, y_pred),
        "precision": precision_score(y_test, y_pred, zero_division=0),
        "recall": recall_score(y_test, y_pred, zero_division=0),
        "n_samples": len(y_test),
    }
    return metrics


# ===========================================================================
# 模型持久化
# ===========================================================================

def save_model(model: lgb.Booster, version: str) -> Path:
    """保存模型 pickle 文件和特征重要性 CSV。"""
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
    从 MODEL_DIR 加载最新模型，或加载指定路径的模型。
    找不到模型时返回 (None, None)。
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
    使用滚动窗口训练模型，窗口截止到 (test_date - 1)。
    数据划分：窗口数据的后 20% 作为验证集。
    返回指标字典；训练被跳过时返回空字典。
    """
    train_start = test_date - timedelta(days=TRAIN_WINDOW_DAYS)
    train_end = test_date - timedelta(days=1)

    X, y = load_training_data(train_start, train_end)
    if X.empty or len(X) < MIN_TRAIN_SAMPLES:
        logger.warning(f"Not enough data for rolling train at {test_date}")
        return {}

    # 按时间顺序划分：验证集取最后 20%
    split_idx = int(len(X) * 0.8)
    X_train, X_val = X.iloc[:split_idx], X.iloc[split_idx:]
    y_train, y_val = y.iloc[:split_idx], y.iloc[split_idx:]

    model = train_model(X_train, y_train, X_val, y_val)
    if model is None:
        return {}

    metrics = evaluate_model(model, X_val, y_val)

    version = test_date.strftime("%Y%m%d")
    save_model(model, version)

    logger.info(f"Rolling train complete: test_date={test_date}, metrics={metrics}")
    return metrics
