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

def load_training_data(start_date: Date, end_date: Date) -> Tuple[pd.DataFrame, pd.Series]:
    """
    加载带标签的特征数据用于训练。

    函数作用:
        从数据库查询指定时间范围内的带标签特征数据，
        用于模型训练。时间范围为start_date到end_date（含）。

    入参:
        start_date: 开始日期。
        end_date: 结束日期。

    返回值:
        Tuple[pd.DataFrame, pd.Series]: (X, y)元组，X为特征数据DataFrame，
        y为标签Series。X的列由get_feature_columns()定义。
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
        X = coerce_numeric_frame(df[feature_cols])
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
    """
    评估模型并返回各项评估指标。

    函数作用:
        使用测试集评估模型性能，计算AUC、准确率、精确率、召回率等指标。

    入参:
        model: 训练好的LightGBM模型。
        X_test: 测试特征数据。
        y_test: 测试标签。

    返回值:
        dict: 包含以下评估指标的字典：
        - auc: AUC分数
        - accuracy: 准确率
        - precision: 精确率
        - recall: 召回率
        - n_samples: 测试样本数
    """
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
