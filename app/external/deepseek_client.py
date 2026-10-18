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
    """
    创建兼容OpenAI接口的DeepSeek客户端。

    函数作用:
        使用配置中的API密钥和基础URL创建OpenAI兼容客户端。

    入参:
        无。

    返回值:
        OpenAI: OpenAI兼容客户端实例。
    """
    return OpenAI(
        api_key=DEEPSEEK_API_KEY,
        base_url=DEEPSEEK_BASE_URL,
    )


def call_deepseek(prompt: str, max_retries: int = 3) -> str:
    """
    调用DeepSeek API，生成文本响应。

    函数作用:
        向DeepSeek API发送提示词，接收LLM生成的文本响应。
        内置指数退避重试机制，提高调用成功率。

    入参:
        prompt: 发送给LLM的提示词文本。
        max_retries: 最大重试次数，默认为3。

    返回值:
        str: LLM生成的原始响应文本，失败时返回空字符串。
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
                max_tokens=8192,
            )
            text = response.choices[0].message.content
            # 推理模型（如 deepseek-v4-pro）会先产出 reasoning_content：max_tokens 耗尽在
            # 推理阶段时 content 为空串、finish_reason=length。显式报错而非静默返回空串。
            if not text:
                finish = response.choices[0].finish_reason
                if finish == "length":
                    raise ValueError(
                        "DeepSeek returned empty content with finish_reason=length: "
                        "max_tokens exhausted during reasoning phase, raise max_tokens or use non-reasoning model (deepseek-chat)"
                    )
                logger.warning(f"DeepSeek returned empty content (finish_reason={finish})")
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
    解析DeepSeek返回的JSON响应，转换为字典列表。

    函数作用:
        解析LLM返回的JSON文本，自动处理markdown代码块包裹的情况。
        提取股票代码、名称、排名、推荐理由和风险提示。

    入参:
        response_text: LLM返回的原始响应文本。

    返回值:
        List[dict]: 推荐结果列表，每个字典包含stock_code、stock_name、
        rank、reason、risk等字段。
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
