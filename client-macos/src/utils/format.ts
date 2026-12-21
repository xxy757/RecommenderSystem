// Formatting helpers calibrated strictly to server-go real units

export const SENTIMENT_FORMULA_TIP =
  "后端版本化综合情绪公式 market.sentiment.v2：4 项必需分项（广度 35%、涨跌停强度 25%、封板成功度 20%、昨涨停溢价 20%）按 ST 口径统一计算。任一必需分项缺失或分母为 0 时 sentiment_score 返回 null 并明确显示「暂无数据」，真实零分返回 0.0；阶段由后端统一划分（<30 冰点 / <50 修复 / <70 发酵 / ≥70 高潮），market.sentiment.v1 保留对照。";

export function fmtYuan(yuan: number | null | undefined, showPlus = false): string {
  if (yuan === null || yuan === undefined || Number.isNaN(yuan) || yuan === 0) {
    return "—";
  }
  const abs = Math.abs(yuan);
  const sign = yuan < 0 ? "-" : showPlus ? "+" : "";
  if (abs >= 1e8) return `${sign}${(abs / 1e8).toFixed(2)}亿`;
  if (abs >= 1e4) return `${sign}${(abs / 1e4).toFixed(0)}万`;
  return `${sign}${abs.toFixed(0)}`;
}

export function fmtYi(yi: number | null | undefined): string {
  if (yi === null || yi === undefined || Number.isNaN(yi) || yi <= 0) return "—";
  if (yi >= 10000) return `${(yi / 10000).toFixed(2)}万亿`;
  return `${yi.toFixed(0)}亿`;
}

export function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const sign = v > 0 ? "+" : "";
  return `${sign}${v.toFixed(digits)}%`;
}

/** Converts a 0..1 ratio (such as Go's blink_rate or seal_float_ratio) to percentage text. */
export function fmtRatioPct(ratio: number | null | undefined, digits = 1): string {
  if (ratio === null || ratio === undefined || Number.isNaN(ratio)) return "—";
  return `${(ratio * 100).toFixed(digits)}%`;
}

export function fmtPrice(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v) || v <= 0) return "—";
  return v.toFixed(2);
}

export function pctClass(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v) || Math.abs(v) < 0.0001) return "muted";
  return v > 0 ? "up" : "down";
}

export function sentimentCycleLabel(
  score: number | null | undefined,
  backendStageLabel?: string
): string {
  if (backendStageLabel && backendStageLabel.trim()) return backendStageLabel.trim();
  if (score === null || score === undefined || Number.isNaN(score)) return "暂无数据";
  if (score < 30) return "冰点";
  if (score < 50) return "修复";
  if (score < 70) return "发酵";
  return "高潮";
}

export function phaseLabel(phase: string): string {
  switch (phase) {
    case "pre_market":
      return "盘前准备";
    case "trading":
      return "盘中交易";
    case "lunch_break":
      return "午间休市";
    case "post_market":
      return "盘后归档";
    case "closed":
      return "休市";
    default:
      return phase || "未知";
  }
}

export function providerStatusLabel(status: string): string {
  switch (status) {
    case "ok":
      return "正常";
    case "degraded":
      return "降级";
    case "circuit_open":
      return "熔断退避";
    case "idle":
      return "休眠";
    default:
      return status || "未知";
  }
}

export function formatUptime(sec: number): string {
  if (!sec || sec < 0) return "0s";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${sec % 60}s`;
}

export function formatBoardTime(raw: string): string {
  if (!raw) return "—";
  if (raw.includes(":")) return raw.slice(0, 8);
  if (raw.length === 6) return `${raw.slice(0, 2)}:${raw.slice(2, 4)}:${raw.slice(4, 6)}`;
  return raw;
}
