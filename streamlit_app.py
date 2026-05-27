"""
StockAdvisor 数据看板 — 三页 Streamlit 应用。
通过 FastAPI 后端获取数据，前后端分离。
支持在页面上手动触发流水线运行。
Pages: 今日推荐（最新）, 历史表现（跟踪 + 历史推荐）, 数据监控。
"""

import sys
from datetime import date, datetime, timedelta

import streamlit as st
import pandas as pd
import requests


# ---------------------------------------------------------------------------
# API 基础配置
# ---------------------------------------------------------------------------
API_BASE = "http://localhost:8000/api"
API_ROOT = "http://localhost:8000"
PIPELINE_TIMEOUT = 180

# ---------------------------------------------------------------------------
# 页面配置
# ---------------------------------------------------------------------------
st.set_page_config(page_title="StockAdvisor", page_icon="📊", layout="wide")


# ===========================================================================
# 辅助函数
# ===========================================================================

_API_CONNECTION_ERROR = object()


def _check_backend() -> bool:
    if "backend_ok" not in st.session_state:
        try:
            resp = requests.get(f"{API_ROOT}/", timeout=3)
            st.session_state["backend_ok"] = resp.status_code == 200
        except Exception:
            st.session_state["backend_ok"] = False
    return st.session_state["backend_ok"]


def _api_get(path: str):
    try:
        resp = requests.get(f"{API_BASE}{path}", timeout=10)
        resp.raise_for_status()
        return resp.json()
    except requests.ConnectionError:
        st.warning("⚠ 无法连接到后端服务。请先启动: python -m uvicorn app.main:app --port 8000")
        return _API_CONNECTION_ERROR
    except Exception as e:
        st.error(f"数据请求失败: {e}")
        return _API_CONNECTION_ERROR


def _api_post(path: str, timeout: int = 10) -> dict:
    try:
        resp = requests.post(f"{API_BASE}{path}", timeout=timeout)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except ValueError:
                detail = resp.text or resp.reason
            st.error(f"❌ {detail}")
            return {}
        return resp.json()
    except requests.ConnectionError:
        st.warning(f"⚠ 无法连接到后端服务 ({API_BASE})")
        return {}
    except requests.Timeout:
        st.error("流水线执行超时（超过 180 秒），请检查后端日志。")
        return {}
    except Exception as e:
        st.error(f"请求失败: {e}")
        return {}


def _render_rec_cards(recs: list):
    """渲染推荐卡片列表。"""
    cols = st.columns(len(recs))
    for i, rec in enumerate(recs):
        with cols[i]:
            prob = rec.get("model_prob")
            model_pct = f"{prob * 100:.1f}%" if prob is not None else "N/A"
            st.metric(
                label=f"#{rec.get('rank', '?')} {rec.get('stock_name', '?')}",
                value=rec.get("stock_code", "?"),
                delta=f"模型评分: {model_pct}",
            )
            with st.expander("详情"):
                st.markdown(f"**推荐理由:** {rec.get('reason', '暂无')}")
                st.markdown(f"**风险提示:** {rec.get('risk', '暂无')}")


def _render_sentiment(data: dict):
    """渲染市场情绪指标。"""
    st.markdown("---")
    st.subheader("市场情绪")
    c1, c2, c3, c4 = st.columns(4)
    blink_rate = data.get("blink_rate")
    c1.metric("涨停家数", data.get("limit_up_count", "N/A") or 0)
    c2.metric("跌停家数", data.get("limit_down_count", "N/A") or 0)
    c3.metric("炸板率", f"{blink_rate * 100:.1f}%" if blink_rate is not None else "N/A")
    max_bh = data.get("max_board_height")
    c4.metric("最高连板", f"{max_bh}板" if max_bh is not None else "N/A")


def _render_top20_predictions(trade_date: str):
    """渲染模型 Top 20 预测表。"""
    st.markdown("---")
    st.subheader("模型 Top 20 候选")
    with st.spinner("加载预测数据..."):
        pred_data = _api_get(f"/predictions/top?trade_date_str={trade_date}&top_n=20")
    if pred_data is _API_CONNECTION_ERROR:
        return
    top = pred_data.get("top_predictions", [])
    if top:
        df = pd.DataFrame([
            {"排名": p["rank"], "代码": p["stock_code"], "名称": p["stock_name"],
             "涨停概率": f"{p['limit_up_prob']:.3f}"}
            for p in top
        ])
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("暂无模型预测数据")


# ===========================================================================
# 侧边栏 — 导航 + 运行面板
# ===========================================================================

st.sidebar.title("📊 StockAdvisor")

page = st.sidebar.radio("导航", ["今日推荐", "历史表现", "数据监控"])

st.sidebar.markdown("---")
st.sidebar.subheader("🚀 运行流水线")

if "last_run_date" not in st.session_state:
    st.session_state["last_run_date"] = None
if "last_run_status" not in st.session_state:
    st.session_state["last_run_status"] = None
if "last_run_result" not in st.session_state:
    st.session_state["last_run_result"] = None

col1, col2 = st.sidebar.columns([3, 2])
with col1:
    run_date = st.date_input(
        "交易日", value=date.today(),
        help="选择交易日运行流水线。未来日期/周末/收盘前不可用。",
        label_visibility="collapsed",
        max_value=date.today(),
    )
with col2:
    run_button = st.button("⚡ 运行", type="primary", use_container_width=True)

now = datetime.now()
if run_date > date.today():
    st.sidebar.error("❌ 不能选择未来日期")
elif run_date.weekday() >= 5:
    st.sidebar.warning("⚠️ 周末会自动回退到周五")
elif run_date == date.today() and now.hour < 15:
    st.sidebar.warning("⚠️ 今天尚未收盘，建议收盘后（15:00）再运行")

if run_button:
    if run_date.weekday() >= 5:
        run_date = run_date - timedelta(days=run_date.weekday() - 4)

    with st.sidebar:
        with st.spinner(f"⏳ 正在运行 {run_date} 的流水线..."):
            result = _api_post(f"/pipeline/run/{run_date.isoformat()}", timeout=PIPELINE_TIMEOUT)

        if result:
            status = result.get("overall_status", "unknown")
            st.session_state["last_run_date"] = run_date.isoformat()
            st.session_state["last_run_status"] = status
            st.session_state["last_run_result"] = result
            st.rerun()
        else:
            st.error("流水线调用失败，请检查后端是否正常。")

if st.session_state["last_run_date"]:
    status = st.session_state["last_run_status"]
    icon = {"success": "✅", "partial": "⚠️", "error": "❌"}.get(status, "")
    st.sidebar.caption(f"上次运行: {st.session_state['last_run_date']} {icon}")
    if st.session_state.get("last_run_result"):
        with st.sidebar.expander("查看上次运行详情"):
            for step in st.session_state["last_run_result"].get("steps", []):
                step_icon = {"success": "✅", "warning": "⚠️", "error": "❌"}.get(step["status"], "❓")
                st.caption(f"{step_icon} {step['step']}")
                st.caption(f"　 {step['message']}")

st.sidebar.markdown("---")
st.sidebar.caption("v1.0 — FastAPI 后端")


# ===========================================================================
# 页面 1：今日推荐（固定最新日期）
# ===========================================================================
def page_today_picks():
    st.title("📊 今日推荐精选")
    st.caption("基于 LightGBM 模型 + DeepSeek LLM 综合分析 — 最新交易日")

    with st.spinner("正在加载推荐数据..."):
        data = _api_get("/recommendations/today")
    if data is _API_CONNECTION_ERROR:
        return
    if not data or not data.get("recommendations"):
        st.info("暂无推荐数据。请在左侧 👈 点击「运行」按钮执行流水线。")
        return

    trade_date = data["trade_date"]
    recs = data["recommendations"]

    st.subheader(f"推荐日期: {trade_date}")
    _render_rec_cards(recs)
    _render_sentiment(data)
    _render_top20_predictions(trade_date)


# ===========================================================================
# 页面 2：历史表现（跟踪数据 + 历史推荐浏览）
# ===========================================================================
def page_historical_performance():
    st.title("📈 历史表现")

    tab1, tab2 = st.tabs(["T+1 收益跟踪", "历史推荐浏览"])

    with tab1:
        _page_tracking_data()

    with tab2:
        _page_historical_recs()


def _page_tracking_data():
    """T+1 收益跟踪子页面。"""
    with st.spinner("正在加载跟踪数据..."):
        data = _api_get("/tracking/performance")
    if data is _API_CONNECTION_ERROR:
        return
    if not data:
        return

    details = data.get("details", [])
    if not details:
        st.info("暂无跟踪数据。请先运行流水线生成推荐，T+1 日后自动产生跟踪数据。")
        return

    total = data["total"]
    hits = data["hits"]
    hit_rate = data["hit_rate"]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("总推荐数", total)
    c2.metric("涨停命中", f"{hits} ({hit_rate * 100:.1f}%)" if total else "0")
    c3.metric("平均最大收益", f"{data['avg_max_return']:.2f}%")
    c4.metric("平均收盘收益", f"{data['avg_close_return']:.2f}%")

    st.markdown("---")
    st.subheader("详细记录")
    df = pd.DataFrame([
        {
            "推荐日期": r.get("rec_date"), "跟踪日期": r.get("track_date"),
            "代码": r.get("stock_code"), "名称": r.get("stock_name"),
            "排名": r.get("rec_rank"), "最大收益%": r.get("max_return"),
            "收盘收益%": r.get("close_return"),
            "涨停命中": "✓" if r.get("is_hit") == 1 else "✗",
        }
        for r in details
    ])
    st.dataframe(df, use_container_width=True, hide_index=True)

    st.markdown("---")
    st.subheader("按排名分组命中率")
    rank_data = {}
    for r in details:
        rank = r.get("rec_rank", 0) or 0
        if rank not in rank_data:
            rank_data[rank] = {"total": 0, "hits": 0}
        rank_data[rank]["total"] += 1
        rank_data[rank]["hits"] += 1 if r.get("is_hit") == 1 else 0

    rank_df = pd.DataFrame([
        {"排名": rk, "总数": v["total"], "命中": v["hits"],
         "命中率": f"{v['hits'] / v['total'] * 100:.1f}%"}
        for rk, v in sorted(rank_data.items())
    ])
    st.dataframe(rank_df, use_container_width=True, hide_index=True)


def _page_historical_recs():
    """历史推荐浏览子页面。"""
    st.subheader("历史推荐浏览")
    st.caption("选择日期查看该交易日的 LLM 推荐和模型预测")

    with st.spinner("正在加载日期列表..."):
        available_dates = _api_get("/recommendations/dates")
    if available_dates is _API_CONNECTION_ERROR:
        return
    if not available_dates:
        st.info("暂无推荐数据，请先运行流水线。")
        return

    selected_date = st.selectbox("选择日期", options=available_dates, index=0)

    with st.spinner("正在加载推荐数据..."):
        recs = _api_get(f"/recommendations/date/{selected_date}")
    if recs is _API_CONNECTION_ERROR:
        return
    if not recs:
        st.info(f"{selected_date} 暂无推荐记录。")
        return

    st.markdown(f"**{selected_date}** — {len(recs)} 条 LLM 推荐")
    _render_rec_cards(recs)

    _render_top20_predictions(selected_date)


# ===========================================================================
# 页面 3：数据监控
# ===========================================================================
def page_data_monitor():
    st.title("🔍 数据监控")

    import sqlite3
    from pathlib import Path

    db_path = Path(__file__).parent / "data" / "stock_advisor.db"

    env_path = Path(__file__).parent / ".env"
    if env_path.exists():
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("SQLITE_PATH="):
                    env_val = line.split("=", 1)[1].strip()
                    if env_val:
                        db_path = Path(__file__).parent / env_val
                    break

    if not db_path.exists():
        st.info("数据库文件不存在，请先在左侧运行流水线。")
        return

    conn = None
    try:
        conn = sqlite3.connect(str(db_path))
        cursor = conn.cursor()

        st.subheader("数据表记录数")
        tables = [
            ("涨停板明细", "daily_limit_up"),
            ("市场情绪", "daily_sentiment"),
            ("个股特征", "stock_features"),
            ("模型预测", "model_predictions"),
            ("LLM推荐", "recommendations"),
            ("跟踪结果", "track_results"),
        ]
        cols = st.columns(len(tables))
        for i, (name, table) in enumerate(tables):
            cursor.execute(f"SELECT COUNT(*) FROM {table}")
            cols[i].metric(name, cursor.fetchone()[0])

        st.markdown("---")
        tab1, tab2 = st.tabs(["最新涨停板", "最新推荐"])
        with tab1:
            cursor.execute("""SELECT trade_date, stock_code, stock_name, limit_up_time, limit_up_rank
                FROM daily_limit_up ORDER BY trade_date DESC LIMIT 50""")
            rows = cursor.fetchall()
            if rows:
                st.dataframe(pd.DataFrame(rows, columns=["日期", "代码", "名称", "封板时间", "连板"]),
                             use_container_width=True, hide_index=True)
            else:
                st.info("暂无涨停板数据")
        with tab2:
            cursor.execute("""SELECT trade_date, stock_code, stock_name, rank, model_prob
                FROM recommendations ORDER BY trade_date DESC, rank LIMIT 50""")
            rows = cursor.fetchall()
            if rows:
                st.dataframe(pd.DataFrame(rows, columns=["日期", "代码", "名称", "排名", "模型概率"]),
                             use_container_width=True, hide_index=True)
            else:
                st.info("暂无推荐数据")
    except Exception as e:
        st.error(f"数据库访问失败: {e}")
    finally:
        if conn is not None:
            conn.close()


# ===========================================================================
# 入口
# ===========================================================================
def main():
    if page in ("今日推荐", "历史表现") and not _check_backend():
        st.warning("⚠ 后端服务未连接，部分功能不可用。请先启动: `python -m uvicorn app.main:app --port 8000`")

    if page == "今日推荐":
        page_today_picks()
    elif page == "历史表现":
        page_historical_performance()
    elif page == "数据监控":
        page_data_monitor()


if __name__ == "__main__":
    main()
