import { useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import { EChart, getThemeColors } from "../../components/EChart";
import { useHub } from "../../context/HubContext";
import { ApiError } from "../../services/api";
import type { SentimentPoint } from "../../types/api";
import { SENTIMENT_FORMULA_TIP } from "../../utils/format";

export function SentimentPage() {
  const { api, intradaySentiment, selectedDate, isReplayMode, sentimentVersion, settings } =
    useHub();
  const [replayIntraday, setReplayIntraday] = useState<SentimentPoint[] | null>(null);
  const [replayIntradayDate, setReplayIntradayDate] = useState<string>("");
  const [loadingIntraday, setLoadingIntraday] = useState(false);
  const [historyDays, setHistoryDays] = useState<30 | 60>(60);
  const [historyPoints, setHistoryPoints] = useState<SentimentPoint[]>([]);
  const [historyBoundKey, setHistoryBoundKey] = useState<string>("");
  const [loadingHist, setLoadingHist] = useState(false);
  const intradaySeqRef = useRef(0);
  const intradayAbortRef = useRef<AbortController | null>(null);
  const historySeqRef = useRef(0);
  const historyAbortRef = useRef<AbortController | null>(null);

  const inReplay = isReplayMode || Boolean(selectedDate);

  // Historical replay intraday curve: strictly date+version bound with seq/abort guards.
  useEffect(() => {
    intradayAbortRef.current?.abort();
    intradayAbortRef.current = null;
    const seq = ++intradaySeqRef.current;
    if (!selectedDate) {
      setReplayIntraday(null);
      setReplayIntradayDate("");
      setLoadingIntraday(false);
      return;
    }
    const controller = new AbortController();
    intradayAbortRef.current = controller;
    // Clear stale replay curve immediately on date/version switch.
    setReplayIntradayDate(selectedDate);
    setReplayIntraday([]);
    setLoadingIntraday(true);
    api
      .getSentimentIntraday(selectedDate, {
        version: sentimentVersion,
        signal: controller.signal,
      })
      .then((res) => {
        if (seq !== intradaySeqRef.current) return;
        if (res.mode && res.mode !== "replay") {
          setReplayIntraday([]);
          return;
        }
        if (res.trade_date && res.trade_date !== selectedDate) {
          setReplayIntraday([]);
          return;
        }
        setReplayIntraday(res.points ?? []);
      })
      .catch((err) => {
        if (seq !== intradaySeqRef.current) return;
        if (err instanceof ApiError && err.status === 499) return;
        setReplayIntraday([]);
      })
      .finally(() => {
        if (seq === intradaySeqRef.current) setLoadingIntraday(false);
      });
    return () => {
      controller.abort();
    };
  }, [api, selectedDate, sentimentVersion]);

  // Fetch multi-day sentiment cycle history bounded by selectedDate end_date + version.
  useEffect(() => {
    historyAbortRef.current?.abort();
    historyAbortRef.current = null;
    const seq = ++historySeqRef.current;
    const controller = new AbortController();
    historyAbortRef.current = controller;
    const key = `${selectedDate || ""}|${sentimentVersion}`;
    setHistoryBoundKey(key);
    setLoadingHist(true);
    setHistoryPoints([]);
    api
      .getSentimentHistory(historyDays, {
        endDate: selectedDate || undefined,
        version: sentimentVersion,
        signal: controller.signal,
      })
      .then((res) => {
        if (seq !== historySeqRef.current) return;
        setHistoryPoints(res.points ?? []);
      })
      .catch((err) => {
        if (seq !== historySeqRef.current) return;
        if (err instanceof ApiError && err.status === 499) return;
        setHistoryPoints([]);
      })
      .finally(() => {
        if (seq === historySeqRef.current) setLoadingHist(false);
      });
    return () => {
      controller.abort();
    };
  }, [api, historyDays, selectedDate, sentimentVersion]);

  // Never fall back to live intradaySentiment in replay mode; also guard stale D1 curve.
  const activeIntraday = inReplay
    ? replayIntradayDate === selectedDate
      ? replayIntraday ?? []
      : []
    : intradaySentiment;
  const activeHistoryPoints =
    historyBoundKey === `${selectedDate || ""}|${sentimentVersion}` ? historyPoints : [];

  const intradayOption = useMemo<EChartsOption>(() => {
    const c = getThemeColors();
    return {
      animationDuration: 220,
      tooltip: {
        trigger: "axis",
        backgroundColor: c.bgPanel,
        borderColor: c.borderStrong,
        textStyle: { color: c.textPrimary, fontSize: 11.5, fontFamily: "SF Mono, Menlo, monospace" },
      },
      legend: {
        top: 0,
        right: 6,
        textStyle: { color: c.textSecondary, fontSize: 11 },
      },
      grid: { left: 46, right: 54, top: 32, bottom: 26 },
      xAxis: {
        type: "category",
        data: activeIntraday.map((p) => p.time_label),
        axisLine: { lineStyle: { color: c.border } },
        axisLabel: { color: c.textMuted, fontSize: 10.5, fontFamily: "SF Mono, Menlo, monospace" },
      },
      yAxis: [
        {
          type: "value",
          name: "情绪 / 涨停 / 炸板%",
          nameTextStyle: { color: c.textMuted, fontSize: 10 },
          splitLine: { lineStyle: { color: c.border, type: "dashed" } },
          axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
        },
        {
          type: "value",
          name: "上涨家数",
          nameTextStyle: { color: c.textMuted, fontSize: 10 },
          splitLine: { show: false },
          axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
        },
      ],
      series: [
        {
          name: "综合情绪分",
          type: "line",
          smooth: true,
          connectNulls: false,
          symbol: "circle",
          symbolSize: 4,
          data: activeIntraday.map((p) => p.sentiment_score),
          lineStyle: { color: c.gold, width: 2.2 },
          itemStyle: { color: c.gold },
        },
        {
          name: "涨停家数",
          type: "line",
          smooth: true,
          symbol: "none",
          data: activeIntraday.map((p) => p.limit_up_count),
          lineStyle: { color: c.up, width: 1.8 },
          itemStyle: { color: c.up },
        },
        {
          name: "炸板率%",
          type: "line",
          smooth: true,
          symbol: "none",
          data: activeIntraday.map((p) => Number((p.blink_rate * 100).toFixed(1))),
          lineStyle: { color: c.warn, width: 1.5, type: "dashed" },
          itemStyle: { color: c.warn },
        },
        {
          name: "上涨家数",
          type: "line",
          yAxisIndex: 1,
          smooth: true,
          symbol: "none",
          data: activeIntraday.map((p) => p.up_count),
          lineStyle: { color: c.tech, width: 1.3 },
          areaStyle: { color: c.tech, opacity: 0.08 },
          itemStyle: { color: c.tech },
        },
      ],
    };
  }, [activeIntraday, settings.theme]);

  const historyOption = useMemo<EChartsOption>(() => {
    const c = getThemeColors();
    return {
      animationDuration: 220,
      tooltip: {
        trigger: "axis",
        backgroundColor: c.bgPanel,
        borderColor: c.borderStrong,
        textStyle: { color: c.textPrimary, fontSize: 11.5, fontFamily: "SF Mono, Menlo, monospace" },
      },
      legend: {
        top: 0,
        right: 6,
        textStyle: { color: c.textSecondary, fontSize: 11 },
      },
      grid: { left: 44, right: 52, top: 32, bottom: 44 },
      dataZoom: [
        { type: "inside", start: 0, end: 100 },
        {
          type: "slider",
          height: 14,
          bottom: 6,
          borderColor: c.border,
          fillerColor: c.goldDim,
          handleStyle: { color: c.gold },
        },
      ],
      xAxis: {
        type: "category",
        data: activeHistoryPoints.map((p) => p.trade_date || p.time_label),
        axisLine: { lineStyle: { color: c.border } },
        axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
      },
      yAxis: [
        {
          type: "value",
          name: "最高连板",
          nameTextStyle: { color: c.textMuted, fontSize: 10 },
          splitLine: { lineStyle: { color: c.border, type: "dashed" } },
          axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
        },
        {
          type: "value",
          name: "昨板溢价% / 情绪分",
          nameTextStyle: { color: c.textMuted, fontSize: 10 },
          splitLine: { show: false },
          axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
        },
      ],
      series: [
        {
          name: "最高连板",
          type: "bar",
          barMaxWidth: 16,
          data: activeHistoryPoints.map((p) => ({
            value: p.max_board_height,
            itemStyle: {
              color: p.max_board_height >= 6 ? c.gold : c.tech,
              opacity: 0.8,
              borderRadius: [2, 2, 0, 0],
            },
          })),
        },
        {
          name: "昨涨停溢价%",
          type: "line",
          yAxisIndex: 1,
          smooth: true,
          symbol: "circle",
          symbolSize: 4,
          data: activeHistoryPoints.map((p) => p.prev_zt_avg_pct),
          lineStyle: { color: c.up, width: 2 },
          itemStyle: { color: c.up },
        },
        {
          name: "综合情绪分",
          type: "line",
          yAxisIndex: 1,
          smooth: true,
          connectNulls: false,
          symbol: "none",
          data: activeHistoryPoints.map((p) => p.sentiment_score),
          lineStyle: { color: c.gold, width: 1.5, type: "dashed" },
          itemStyle: { color: c.gold },
        },
      ],
    };
  }, [activeHistoryPoints, settings.theme]);

  return (
    <div className="sentiment-layout">
      <div className="panel">
        <div className="panel-head">
          <h2 className="panel-title" title={SENTIMENT_FORMULA_TIP}>
            盘中分钟级情绪联动曲线
          </h2>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span className="badge gold">图例支持点击开关</span>
            <span className="badge mono">{sentimentVersion === "market.sentiment.v1" ? "v1 对照" : "v2"}</span>
            <span className="badge mono">
              {selectedDate ? `复盘 ${selectedDate}` : `${activeIntraday.length} 分钟点`}
            </span>
          </div>
        </div>
        <div className="panel-body">
          {activeIntraday.length > 0 ? (
            <EChart option={intradayOption} themeKey={settings.theme} />
          ) : (
            <div
              className="empty-state"
              style={{ height: "100%", justifyContent: "center" }}
              data-testid="intraday-empty"
            >
              <span>
                {inReplay && selectedDate
                  ? loadingIntraday
                    ? `正在加载历史复盘日 ${selectedDate} 分钟级情绪归档...`
                    : `历史复盘日 ${selectedDate} 暂无归档分钟级情绪轨迹`
                  : "暂无当日分钟级情绪轨迹点"}
              </span>
              <span>
                {inReplay && selectedDate
                  ? "复盘模式绝不回落实时情绪曲线，也不虚构缺失分时"
                  : "盘中每分钟由 Go 调度器记录并通过 WS 实时追加"}
              </span>
            </div>
          )}
        </div>
      </div>

      <div className="panel">
        <div className="panel-head">
          <h2 className="panel-title">多日情绪周期全景（连板高度 · 昨板溢价 · 情绪分）</h2>
          <div className="seg-group">
            <button
              type="button"
              className={`seg-btn ${historyDays === 30 ? "active" : ""}`}
              onClick={() => setHistoryDays(30)}
            >
              近 30 日
            </button>
            <button
              type="button"
              className={`seg-btn ${historyDays === 60 ? "active" : ""}`}
              onClick={() => setHistoryDays(60)}
            >
              近 60 日
            </button>
          </div>
        </div>
        <div className="panel-body">
          {activeHistoryPoints.length > 0 ? (
            <EChart option={historyOption} themeKey={settings.theme} />
          ) : (
            <div className="empty-state" style={{ height: "100%", justifyContent: "center" }}>
              <span>{loadingHist ? "正在加载历史情绪序列..." : "冷库暂无多日情绪归档"}</span>
              <span>每日 15:15 盘后归档或执行 POST /api/v1/collector/archive 后自动累积</span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
