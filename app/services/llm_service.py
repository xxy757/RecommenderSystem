"""
LLM 推荐服务。
负责构建提示词、调用 DeepSeek、解析响应、关联模型概率、入库。
"""

from datetime import date as Date
from typing import List

from loguru import logger
from sqlalchemy import desc

from app.repository import session_scope
from app.repository.prediction_repo import PredictionRepository
from app.repository.recommendation_repo import RecommendationRepository
from app.repository.sentiment_repo import SentimentRepository
from app.models.orm import ModelPrediction, DailySentiment, StockFeatures, DailyLimitUp
from app.external.deepseek_client import call_deepseek, parse_response
from app.config import is_llm_available


class LLMService:
    """
    LLM推荐服务。

    函数作用:
        负责Step 6的完整工作：构建提示词、调用DeepSeek、解析响应、
        关联模型概率、入库。

    入参:
        无。

    返回值:
        无直接返回值，通过实例方法返回操作结果。
    """

    def recommend(self, trade_date: Date, top_n: int = 20) -> List[dict]:
        """
        完整的LLM推荐流水线。

        函数作用:
            1. 构建提示词（市场概况 + 候选股列表）
            2. 调用DeepSeek API
            3. 解析JSON响应
            4. 关联模型预测概率
            5. 写入recommendations表

        入参:
            trade_date: 目标交易日期。
            top_n: 发送给LLM的候选股票数量，默认为20。

        返回值:
            List[dict]: 推荐结果列表，每个字典包含stock_code、stock_name、rank、
            reason、risk、model_prob等字段。
        """
        if not is_llm_available():
            logger.info("DeepSeek API key not configured, skipping LLM recommend")
            return []

        # 1. 构建提示词
        prompt = self._build_prompt(trade_date, top_n)
        logger.info(f"Built prompt for {trade_date} ({len(prompt)} chars)")

        # 2. 调用 DeepSeek
        response = call_deepseek(prompt)
        if not response:
            logger.warning(f"No response from DeepSeek for {trade_date}")
            return []

        # 3. 解析响应
        items = parse_response(response)
        if not items:
            logger.warning(f"No valid recommendations parsed for {trade_date}")
            return []

        # 4. 关联模型概率
        items = self._attach_model_probs(items, trade_date)

        # 5. 保存到数据库
        with session_scope() as session:
            repo = RecommendationRepository(session)
            repo.save_recommendations(items, trade_date)

        logger.info(f"Saved {len(items)} LLM recommendations for {trade_date}")
        return items

    # =====================================================================
    # 提示词构建（内部方法）
    # =====================================================================

    def _build_prompt(self, trade_date: Date, top_n: int = 20) -> str:
        """
        构建完整的LLM提示词。

        函数作用:
            组合市场概况摘要和候选股列表，生成结构化的中文提示词。

        入参:
            trade_date: 目标交易日期。
            top_n: 候选股票数量。

        返回值:
            str: 完整的LLM提示词文本。
        """
        market = self._get_market_overview(trade_date)
        candidates_text = self._get_candidates_text(trade_date, top_n)

        return f"""你是一位中国A股短线交易专家，专注于涨停板策略。

## 今日市场概况
{market}

## 模型预测候选股 (Top {top_n})
{candidates_text}

## 任务要求
请从候选股中选出 3~5 只你认为明日最有可能继续涨停的个股，给出推荐理由和风险提示。

请严格按照以下JSON格式输出，不要包含任何其他文字：
```json
[
  {{{{
    "stock_code": "股票代码",
    "stock_name": "股票名称",
    "rank": 排名数字,
    "reason": "推荐理由（基于技术面、情绪面、板块效应的综合判断）",
    "risk": "风险提示"
  }}}}
]
```

## 选股原则
1. 优先选择封板时间早、封单强度大的个股
2. 关注连板龙头，但也警惕高位分歧风险與一字板次日买不进或炸板大面的风险
3. 结合市场整体情绪，弱市时降低风险偏好
4. 重点考虑板块联动效应，优先选择当日涨停家数多（主线热门板块）中的前排龙头股
5. 高度重视模型评分 Top-5 的高胜率候选股，在此基础上结合封板时间、封单强度、换手率、连板高度和板块梯队热度综合优中选优
"""

    def _get_market_overview(self, trade_date: Date) -> str:
        """
        构建中文市场概况摘要。

        函数作用:
            从数据库查询市场情绪数据，生成可读的市场概况描述。

        入参:
            trade_date: 目标交易日期。

        返回值:
            str: 市场概况描述文本。
        """
        with session_scope() as session:
            sentiment_repo = SentimentRepository(session)
            sentiment = sentiment_repo.get_by_date(trade_date)

            def _fmt(val, suffix="", is_pct=False):
                if val is None:
                    return "N/A"
                if is_pct:
                    return f"{val * 100:.1f}%"
                return f"{val}{suffix}"

            if not sentiment:
                recent = sentiment_repo.get_previous(trade_date)
                if recent:
                    return (
                        f"日期: {trade_date}\n"
                        f"最近交易日: {recent.trade_date}\n"
                        f"上涨家数: {_fmt(recent.up_count)}, 下跌家数: {_fmt(recent.down_count)}\n"
                        f"涨停家数: {_fmt(recent.limit_up_count)}, 跌停家数: {_fmt(recent.limit_down_count)}\n"
                        f"炸板率: {_fmt(recent.blink_rate, is_pct=True)}\n"
                        f"最高连板: {_fmt(recent.max_board_height, '板')}\n"
                    )
                return f"日期: {trade_date}\n市场数据暂缺，请基于候选股数据做判断。\n"

            total = (sentiment.up_count or 0) + (sentiment.down_count or 0)
            up_ratio = f"{(sentiment.up_count or 0) / total * 100:.1f}%" if total > 0 else "N/A"

            # 统计当日涨停最集中的 Top 5 热门板块
            limit_up_rows = (
                session.query(DailyLimitUp)
                .filter(DailyLimitUp.trade_date == trade_date)
                .all()
            )
            sector_counts = {}
            for r in limit_up_rows:
                sec = (r.sector or "").strip()
                if sec:
                    sector_counts[sec] = sector_counts.get(sec, 0) + 1
            top_sectors = sorted(sector_counts.items(), key=lambda x: x[1], reverse=True)[:5]
            hot_sectors_line = (
                f"  主线热门板块: {', '.join(f'{s}({c}家涨停)' for s, c in top_sectors)}\n"
                if top_sectors else ""
            )

            return (
                f"日期: {trade_date}\n"
                f"市场情绪:\n"
                f"  上涨: {_fmt(sentiment.up_count)} ({up_ratio}), 下跌: {_fmt(sentiment.down_count)}\n"
                f"  涨停: {_fmt(sentiment.limit_up_count)}, 跌停: {_fmt(sentiment.limit_down_count)}\n"
                f"  炸板率: {_fmt(sentiment.blink_rate, is_pct=True)}\n"
                f"  最高连板: {_fmt(sentiment.max_board_height, '板')}\n"
                f"{hot_sectors_line}"
            )

    def _get_candidates_text(self, trade_date: Date, top_n: int) -> str:
        """
        获取候选股文本描述。

        函数作用:
            从数据库查询模型预测概率最高的股票，并把封板时间、封单强度、
            换手率、连板高度、板块等原始特征一并交给 LLM。只给模型评分
            会让 LLM 机械照抄排序，无法按提示词里的选股原则独立判断。

        入参:
            trade_date: 目标交易日期。
            top_n: 返回的候选股票数量。

        返回值:
            str: 候选股列表文本（含特征明细）。
        """
        with session_scope() as session:
            repo = PredictionRepository(session)
            top = repo.get_top_by_date(trade_date, top_n)

            if not top:
                return "   暂无模型预测数据。"

            codes = [r.stock_code for r in top]
            features = {
                f.stock_code: f
                for f in session.query(StockFeatures)
                .filter(
                    StockFeatures.trade_date == trade_date,
                    StockFeatures.stock_code.in_(codes),
                )
                .all()
            }
            all_lu = (
                session.query(DailyLimitUp)
                .filter(DailyLimitUp.trade_date == trade_date)
                .all()
            )
            sector_counts = {}
            for row in all_lu:
                sec = (row.sector or "").strip()
                if sec:
                    sector_counts[sec] = sector_counts.get(sec, 0) + 1

            sectors = {
                row.stock_code: row.sector
                for row in all_lu
                if row.stock_code in codes
            }

            def _fmt(value, spec: str, suffix: str = "") -> str:
                return "N/A" if value is None else f"{value:{spec}}{suffix}"

            lines = []
            for r in top:
                f = features.get(r.stock_code)
                if f is None:
                    detail = "特征缺失"
                else:
                    seal = (
                        "N/A" if f.seal_strength is None
                        else f"{f.seal_strength * 100:.2f}%"
                    )
                    one_word_tag = " [竞价/秒板]" if f.board_time_minutes == 0 else ""
                    detail = (
                        f"封板{_fmt(f.board_time_minutes, 'd')}分钟{one_word_tag}, "
                        f"封单/流通{seal}, "
                        f"{_fmt(f.board_height, 'd')}板, "
                        f"换手{_fmt(f.turnover_rate, '.1f')}%"
                    )
                sec_name = sectors.get(r.stock_code) or "N/A"
                sec_cnt = sector_counts.get(sec_name.strip()) if sec_name != "N/A" else None
                sec_display = f"{sec_name}({sec_cnt}家涨停)" if sec_cnt else sec_name
                lines.append(
                    f"  {r.stock_code} {r.stock_name} "
                    f"(模型评分: {r.limit_up_prob:.3f}; {detail}; "
                    f"板块: {sec_display})"
                )
            return "\n".join(lines)

    def _attach_model_probs(self, items: List[dict], trade_date: Date) -> List[dict]:
        """
        从数据库查询模型概率，关联到推荐条目上。

        函数作用:
            根据推荐股票代码查询对应的模型预测概率，填充到推荐结果中。

        入参:
            items: 推荐结果列表。
            trade_date: 目标交易日期。

        返回值:
            List[dict]: 关联了模型概率的推荐结果列表。
        """
        if not items:
            return items

        with session_scope() as session:
            repo = PredictionRepository(session)
            codes = [item["stock_code"] for item in items]
            probs = repo.get_by_date_and_codes(trade_date, codes)

            for item in items:
                item["model_prob"] = probs.get(item["stock_code"])

        return items
