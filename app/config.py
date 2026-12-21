"""
StockAdvisor 中央配置模块。
所有配置值均从环境变量读取，并提供合理的默认值。
"""

import os
import sys
from pathlib import Path


def _get_env(key: str, default: str = None) -> str:
    """从环境变量获取配置值，支持可选默认值；缺少必需配置时提前退出。"""
    value = os.getenv(key, default)
    if value is None:
        print(f"[FATAL] Missing required environment variable: {key}")
        sys.exit(1)
    return value


# ---------------------------------------------------------------------------
# 尽早加载 .env 文件
# ---------------------------------------------------------------------------
try:
    from dotenv import load_dotenv
    _env_file = Path(__file__).resolve().parent.parent / ".env"
    if _env_file.exists():
        load_dotenv(_env_file)
except ImportError:
    pass

# ---------------------------------------------------------------------------
# 项目根路径
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# 数据库配置
# ---------------------------------------------------------------------------
SQLITE_PATH = _get_env("SQLITE_PATH", str(PROJECT_ROOT / "data" / "stock_advisor.db"))
DATABASE_URL = f"sqlite:///{SQLITE_PATH}"

# 确保数据目录存在
os.makedirs(Path(SQLITE_PATH).parent, exist_ok=True)

# ---------------------------------------------------------------------------
# DeepSeek / LLM 配置
# ---------------------------------------------------------------------------
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = _get_env("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
DEEPSEEK_MODEL = _get_env("DEEPSEEK_MODEL", "deepseek-chat")

# 检查 LLM 是否可用
def is_llm_available() -> bool:
    return bool(DEEPSEEK_API_KEY and DEEPSEEK_API_KEY not in ("", "your_deepseek_api_key_here"))

# ---------------------------------------------------------------------------
# 模型训练配置
# ---------------------------------------------------------------------------
TRAIN_WINDOW_DAYS = int(_get_env("TRAIN_WINDOW_DAYS", "180"))
MIN_TRAIN_SAMPLES = int(_get_env("MIN_TRAIN_SAMPLES", "10"))
EARLY_STOPPING_ROUNDS = int(_get_env("EARLY_STOPPING_ROUNDS", "50"))

# ---------------------------------------------------------------------------
# 板块涨停判定阈值（百分比，集中配置）
# ---------------------------------------------------------------------------
LIMIT_UP_THRESHOLDS = {
    "st": float(_get_env("LIMIT_UP_THRESHOLD_ST", "4.8")),
    "star_chinext": float(_get_env("LIMIT_UP_THRESHOLD_STAR_CHINEXT", "19.6")),
    "bse": float(_get_env("LIMIT_UP_THRESHOLD_BSE", "29.4")),
    "main": float(_get_env("LIMIT_UP_THRESHOLD_MAIN", "9.8")),
}

# ---------------------------------------------------------------------------
# 调度器配置
# ---------------------------------------------------------------------------
SCHEDULE_TIME = _get_env("SCHEDULE_TIME", "15:45")
# 默认关闭 FastAPI 内置调度，由 Go Data Hub 统一调度
ENABLE_EMBEDDED_SCHEDULER = _get_env("ENABLE_EMBEDDED_SCHEDULER", "false").lower() == "true"

# ---------------------------------------------------------------------------
# 日志配置
# ---------------------------------------------------------------------------
LOG_LEVEL = _get_env("LOG_LEVEL", "INFO")
LOG_FILE = _get_env("LOG_FILE", str(PROJECT_ROOT / "data" / "stock_advisor.log"))

# ---------------------------------------------------------------------------
# 路径配置
# ---------------------------------------------------------------------------
MODEL_DIR = PROJECT_ROOT / "models"
DATA_DIR = PROJECT_ROOT / "data"

os.makedirs(MODEL_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)
