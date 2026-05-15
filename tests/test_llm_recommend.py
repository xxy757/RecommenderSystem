"""llm_recommend.py 测试 —— DeepSeek 集成与响应解析。"""

import pytest
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture(scope="module")
def test_engine():
    from db import Base
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def session(test_engine):
    conn = test_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn)
    yield session
    session.close()
    trans.rollback()
    conn.close()


# ---------------------------------------------------------------------------
# parse_response 测试（无需 API 调用）
# ---------------------------------------------------------------------------

def test_parse_response_valid_json():
    """验证有效 JSON 响应的解析。"""
    from llm_recommend import parse_response

    response = '''```json
[
  {"stock_code": "000001", "stock_name": "平安银行", "rank": 1,
   "reason": "强势封板", "risk": "高位风险"}
]
```'''
    items = parse_response(response)
    assert len(items) == 1
    assert items[0].stock_code == "000001"
    assert items[0].stock_name == "平安银行"
    assert items[0].rank == 1
    assert items[0].reason == "强势封板"
    assert items[0].risk == "高位风险"


def test_parse_response_raw_json():
    """验证不含代码块的纯 JSON 解析。"""
    from llm_recommend import parse_response

    response = '''[
  {"stock_code": "000001", "stock_name": "test", "rank": 1,
   "reason": "good", "risk": "medium"}
]'''
    items = parse_response(response)
    assert len(items) == 1


def test_parse_response_multiple():
    """验证多条推荐的解析。"""
    from llm_recommend import parse_response

    response = '''```json
[
  {"stock_code": "A", "stock_name": "a", "rank": 1, "reason": "r1", "risk": "k1"},
  {"stock_code": "B", "stock_name": "b", "rank": 2, "reason": "r2", "risk": "k2"},
  {"stock_code": "C", "stock_name": "c", "rank": 3, "reason": "r3", "risk": "k3"}
]
```'''
    items = parse_response(response)
    assert len(items) == 3


def test_parse_response_empty():
    """验证空字符串返回空列表。"""
    from llm_recommend import parse_response

    items = parse_response("")
    assert items == []


def test_parse_response_invalid_json():
    """验证无效 JSON 返回空列表。"""
    from llm_recommend import parse_response

    items = parse_response("not valid json at all")
    assert items == []


def test_parse_response_not_list():
    """验证非列表 JSON 返回空列表。"""
    from llm_recommend import parse_response

    items = parse_response('{"key": "value"}')
    assert items == []


# ---------------------------------------------------------------------------
# attach_model_probs tests
# ---------------------------------------------------------------------------

def test_attach_model_probs(session, monkeypatch):
    """Verify model probabilities are attached correctly."""
    from db import ModelPrediction
    from llm_recommend import attach_model_probs, RecommendationItem

    monkeypatch.setattr("llm_recommend.get_session", lambda: session)

    p = ModelPrediction(
        trade_date=date(2025, 1, 3),
        stock_code="000001",
        stock_name="test",
        limit_up_prob=0.75,
    )
    session.add(p)
    session.flush()

    items = [
        RecommendationItem(stock_code="000001", stock_name="t1", rank=1, reason="r", risk="k"),
        RecommendationItem(stock_code="000002", stock_name="t2", rank=2, reason="r", risk="k"),
    ]

    result = attach_model_probs(items, date(2025, 1, 3))
    assert result[0].model_prob == 0.75
    assert result[1].model_prob is None  # Not in DB


def test_attach_model_probs_empty():
    """Verify empty list returns empty list."""
    from llm_recommend import attach_model_probs

    result = attach_model_probs([], date(2025, 1, 3))
    assert result == []


# ---------------------------------------------------------------------------
# save_recommendations tests
# ---------------------------------------------------------------------------

def test_save_recommendations(session, monkeypatch):
    """Verify recommendations are saved to DB."""
    from db import Recommendation
    from llm_recommend import save_recommendations, RecommendationItem

    monkeypatch.setattr("llm_recommend.get_session", lambda: session)

    items = [
        RecommendationItem(stock_code="000001", stock_name="t1", rank=1,
                          reason="good signal", risk="market risk", model_prob=0.75),
        RecommendationItem(stock_code="000002", stock_name="t2", rank=2,
                          reason="sector leader", risk="high PE", model_prob=0.60),
    ]

    count = save_recommendations(items, date(2025, 1, 3))
    assert count == 2

    rows = session.query(Recommendation).filter_by(trade_date=date(2025, 1, 3)).all()
    assert len(rows) == 2


def test_save_recommendations_empty():
    """Verify empty items returns 0."""
    from llm_recommend import save_recommendations

    count = save_recommendations([], date(2025, 1, 3))
    assert count == 0


# ---------------------------------------------------------------------------
# call_deepseek (without real API key)
# ---------------------------------------------------------------------------

def test_call_deepseek_no_api_key(monkeypatch):
    """Verify returns empty when no API key configured."""
    from llm_recommend import call_deepseek

    monkeypatch.setattr("llm_recommend.DEEPSEEK_API_KEY", "")
    result = call_deepseek("test prompt")
    assert result == ""
