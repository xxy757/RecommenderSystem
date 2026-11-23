"""app/external/deepseek_client.py + app/services/llm_service.py 测试（对应旧 test_llm_recommend.py / test_prompt_builder.py）。"""

from datetime import date

from app.models.orm import DailySentiment, ModelPrediction, StockFeatures, DailyLimitUp
from app.repository.sentiment_repo import SentimentRepository
from app.repository.prediction_repo import PredictionRepository
from app.external.deepseek_client import parse_response, call_deepseek
from app.services.llm_service import LLMService


# ---------------------------------------------------------------------------
# parse_response（纯函数）
# ---------------------------------------------------------------------------

def test_parse_response_markdown_wrapped():
    """验证 markdown 代码块包裹的 JSON 可解析。"""
    response = '''```json
[
  {"stock_code": "000001", "stock_name": "平安银行", "rank": 1,
   "reason": "强势封板", "risk": "高位风险"}
]
```'''
    items = parse_response(response)
    assert len(items) == 1
    assert items[0]["stock_code"] == "000001"
    assert items[0]["stock_name"] == "平安银行"
    assert items[0]["rank"] == 1
    assert items[0]["reason"] == "强势封板"
    assert items[0]["risk"] == "高位风险"


def test_parse_response_raw_json():
    """验证纯 JSON 文本可解析。"""
    response = '''[
  {"stock_code": "000001", "stock_name": "test", "rank": 1,
   "reason": "good", "risk": "medium"}
]'''
    assert len(parse_response(response)) == 1


def test_parse_response_multiple():
    """验证多条推荐解析。"""
    response = '''```json
[
  {"stock_code": "A", "stock_name": "a", "rank": 1, "reason": "r1", "risk": "k1"},
  {"stock_code": "B", "stock_name": "b", "rank": 2, "reason": "r2", "risk": "k2"},
  {"stock_code": "C", "stock_name": "c", "rank": 3, "reason": "r3", "risk": "k3"}
]
```'''
    assert len(parse_response(response)) == 3


def test_parse_response_edge_cases():
    """验证空输入/无效 JSON/非列表 JSON 均返回空列表。"""
    assert parse_response("") == []
    assert parse_response("not valid json at all") == []
    assert parse_response('{"key": "value"}') == []


# ---------------------------------------------------------------------------
# call_deepseek（无真实 API 调用）
# ---------------------------------------------------------------------------

def test_call_deepseek_no_api_key(monkeypatch):
    """验证未配置 API key 时返回空字符串，不发起网络调用。"""
    monkeypatch.setattr("app.external.deepseek_client.DEEPSEEK_API_KEY", "")
    assert call_deepseek("test prompt") == ""


# ---------------------------------------------------------------------------
# LLMService
# ---------------------------------------------------------------------------

def test_recommend_skips_when_llm_unavailable(session, fake_scope, monkeypatch):
    """验证 LLM 不可用时 recommend 直接返回空列表。"""
    monkeypatch.setattr("app.services.llm_service.session_scope", fake_scope)
    monkeypatch.setattr("app.services.llm_service.is_llm_available", lambda: False)

    assert LLMService().recommend(date(2025, 1, 3)) == []


def test_build_prompt_contains_market_and_candidates(session, fake_scope, monkeypatch):
    """验证提示词包含市场概况与候选股信息。"""
    monkeypatch.setattr("app.services.llm_service.session_scope", fake_scope)

    SentimentRepository(session).upsert(
        trade_date=date(2025, 1, 3),
        up_count=2000, down_count=1500, limit_up_count=50,
        limit_down_count=10, blinked_count=5, max_board_height=6,
    )
    PredictionRepository(session).save_predictions(
        [{"stock_code": "000001", "stock_name": "平安银行", "limit_up_prob": 0.75}],
        date(2025, 1, 3),
    )
    session.flush()

    prompt = LLMService()._build_prompt(date(2025, 1, 3), top_n=20)
    assert len(prompt) > 0
    assert "2025-01-03" in prompt
    assert "000001" in prompt
    assert "3~5" in prompt
    assert "JSON" in prompt


def test_candidates_text_includes_feature_details(session, fake_scope, monkeypatch):
    """候选股必须带封板时间/封单强度/换手/板块，LLM 才有独立判断依据。"""
    monkeypatch.setattr("app.services.llm_service.session_scope", fake_scope)
    d = date(2025, 1, 3)

    PredictionRepository(session).save_predictions(
        [{"stock_code": "000001", "stock_name": "平安银行", "limit_up_prob": 0.75}], d,
    )
    session.add(StockFeatures(
        trade_date=d, stock_code="000001", stock_name="平安银行",
        board_time_minutes=0, seal_strength=0.03, is_first_board=1,
        board_height=1, turnover_rate=5.5,
    ))
    session.add(DailyLimitUp(
        trade_date=d, stock_code="000001", stock_name="平安银行", sector="银行",
    ))
    session.flush()

    text = LLMService()._get_candidates_text(d, 20)
    assert "封板0分钟" in text
    assert "封单/流通3.00%" in text
    assert "换手5.5%" in text
    assert "板块: 银行" in text


def test_attach_model_probs(session, fake_scope, monkeypatch):
    """验证模型概率正确关联到推荐条目；不在库中的为 None。"""
    monkeypatch.setattr("app.services.llm_service.session_scope", fake_scope)

    PredictionRepository(session).save_predictions(
        [{"stock_code": "000001", "stock_name": "test", "limit_up_prob": 0.75}],
        date(2025, 1, 3),
    )
    session.flush()

    items = [
        {"stock_code": "000001", "stock_name": "t1", "rank": 1},
        {"stock_code": "000002", "stock_name": "t2", "rank": 2},
    ]
    result = LLMService()._attach_model_probs(items, date(2025, 1, 3))
    assert result[0]["model_prob"] == 0.75
    assert result[1]["model_prob"] is None


def test_attach_model_probs_empty():
    """验证空列表直接返回。"""
    assert LLMService()._attach_model_probs([], date(2025, 1, 3)) == []


def test_market_overview_fallback(session, fake_scope, monkeypatch):
    """验证无当日情绪数据时回退到最近交易日。"""
    monkeypatch.setattr("app.services.llm_service.session_scope", fake_scope)

    SentimentRepository(session).upsert(
        trade_date=date(2025, 1, 2), limit_up_count=40, max_board_height=4,
    )
    session.flush()

    overview = LLMService()._get_market_overview(date(2025, 1, 3))
    assert "2025-01-02" in overview  # 显示最近交易日
    assert "40" in overview


def test_market_overview_no_data(session, fake_scope, monkeypatch):
    """验证完全无情绪数据时的降级文案。"""
    monkeypatch.setattr("app.services.llm_service.session_scope", fake_scope)
    overview = LLMService()._get_market_overview(date(2099, 12, 31))
    assert "数据暂缺" in overview or "2099" in overview
