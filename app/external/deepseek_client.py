"""
DeepSeek 大模型客户端。
封装 API 调用、响应解析逻辑，与业务逻辑解耦。
"""

import json
import re
import time
from typing import List, Optional

from loguru import logger
from openai import OpenAI

from app.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL


# ===========================================================================
# API 调用
# ===========================================================================

def _create_client() -> OpenAI:
    """创建兼容 OpenAI 接口的 DeepSeek 客户端。"""
    return OpenAI(
        api_key=DEEPSEEK_API_KEY,
        base_url=DEEPSEEK_BASE_URL,
    )


def call_deepseek(prompt: str, max_retries: int = 3) -> str:
    """
    调用 DeepSeek API，带指数退避重试。
    返回原始响应文本。
    """
    if not DEEPSEEK_API_KEY or DEEPSEEK_API_KEY == "your_deepseek_api_key_here":
        logger.warning("DeepSeek API key not configured, returning empty")
        return ""

    client = _create_client()
    last_exc = None

    for attempt in range(max_retries):
        try:
            response = client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": "你是一位专业的A股短线交易分析师。请严格按照JSON格式输出，不要包含任何额外文字。",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.3,
                max_tokens=2000,
            )
            text = response.choices[0].message.content
            logger.info(f"DeepSeek response received ({len(text)} chars)")
            return text
        except Exception as e:
            last_exc = e
            delay = 2 ** attempt
            logger.warning(
                f"DeepSeek call attempt {attempt + 1}/{max_retries} failed: {e}. "
                f"Retrying in {delay}s..."
            )
            if attempt < max_retries - 1:
                time.sleep(delay)

    logger.error(f"DeepSeek API all retries exhausted: {last_exc}")
    return ""


# ===========================================================================
# 响应解析
# ===========================================================================

def parse_response(response_text: str) -> List[dict]:
    """
    解析 DeepSeek 返回的 JSON 响应，转换为字典列表。
    自动处理 markdown 代码块包裹的情况。

    返回格式:
        [{"stock_code": "...", "stock_name": "...", "rank": 1, "reason": "...", "risk": "..."}, ...]
    """
    if not response_text:
        return []

    # 尝试从 markdown 代码块中提取 JSON
    json_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", response_text)
    if json_match:
        json_str = json_match.group(1).strip()
    else:
        json_str = response_text.strip()

    try:
        data = json.loads(json_str)
        if not isinstance(data, list):
            logger.warning(f"Expected JSON array, got {type(data)}")
            return []
    except json.JSONDecodeError as e:
        logger.warning(f"Failed to parse JSON response: {e}")
        logger.debug(f"Raw response: {response_text[:500]}")
        return []

    items = []
    for item in data:
        try:
            items.append({
                "stock_code": str(item.get("stock_code", "")).strip(),
                "stock_name": str(item.get("stock_name", "")).strip(),
                "rank": int(item.get("rank", len(items) + 1)),
                "reason": str(item.get("reason", "")).strip(),
                "risk": str(item.get("risk", "")).strip(),
            })
        except (ValueError, TypeError) as e:
            logger.warning(f"Skipping malformed item: {item}, error={e}")
            continue

    logger.info(f"Parsed {len(items)} recommendations from response")
    return items
