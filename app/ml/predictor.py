"""
LightGBM 预测模块。
使用已训练的模型对指定日期个股进行涨停概率预测。
"""

from datetime import date as Date
from typing import Optional, Tuple

import pandas as pd
import numpy as np
from loguru import logger

import lightgbm as lgb

from app.ml.features import get_feature_columns, coerce_numeric_frame
from app.ml.trainer import load_model
from app.repository import session_scope
from app.models.orm import StockFeatures


def predict_for_date(
    trade_date: Date,
    model: Optional[lgb.Booster] = None,
) -> Tuple[pd.DataFrame, Optional[str]]:
    """
    预测指定日期个股的涨停概率。

    函数作用:
        加载指定日期的特征数据，使用LightGBM模型预测涨停概率。
        如果未指定模型，则自动加载最新保存的模型。

    入参:
        trade_date: 目标交易日期。
        model: LightGBM模型对象（可选），如不指定则加载最新模型。

    返回值:
        Tuple[pd.DataFrame, str或None]: (结果DataFrame, 模型版本)元组。
        DataFrame包含stock_code、stock_name、limit_up_prob列，按概率降序排列。
    """
    if model is None:
        model, version = load_model()
        if model is None:
            logger.warning(f"No model available for prediction on {trade_date}")
            return pd.DataFrame(), None
    else:
        version = None

    if model is None:
        logger.warning(f"No model available for prediction on {trade_date}")
        return pd.DataFrame(), None

    with session_scope() as session:
        features = (
            session.query(StockFeatures)
            .filter(StockFeatures.trade_date == trade_date)
            .all()
        )

        if not features:
            logger.info(f"No features found for {trade_date}")
            return pd.DataFrame(), version

        feature_cols = get_feature_columns()
        X_list = []
        meta = []
        for f in features:
            vals = [getattr(f, col, None) for col in feature_cols]
            X_list.append(vals)
            meta.append({
                "stock_code": f.stock_code,
                "stock_name": f.stock_name,
            })

        X = coerce_numeric_frame(pd.DataFrame(X_list, columns=feature_cols))
        probs = model.predict(X)

        result = pd.DataFrame(meta)
        result["limit_up_prob"] = probs
        result = result.sort_values("limit_up_prob", ascending=False).reset_index(drop=True)

        logger.info(
            f"Predicted {len(result)} stocks for {trade_date}, "
            f"top_prob={result.iloc[0]['limit_up_prob']:.4f}" if len(result) > 0
            else f"Predicted 0 stocks for {trade_date}"
        )
        return result, version
