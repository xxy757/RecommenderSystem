import { Maximize2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import * as echarts from "echarts/core";
import { BarChart, LineChart } from "echarts/charts";
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { ECharts } from "echarts/core";
import type { EChartsOption } from "echarts";

echarts.use([
  BarChart,
  LineChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  CanvasRenderer,
]);

interface EChartProps {
  option: EChartsOption;
  style?: React.CSSProperties;
  className?: string;
  themeKey?: string;
}

export function getThemeColors() {
  const s = getComputedStyle(document.documentElement);
  const v = (name: string, fallback: string) => s.getPropertyValue(name).trim() || fallback;
  return {
    bgPanel: v("--sa-bg-panel", "#131823"),
    border: v("--sa-border", "rgba(255,255,255,0.08)"),
    borderStrong: v("--sa-border-strong", "rgba(255,255,255,0.15)"),
    textPrimary: v("--sa-text-primary", "#eceff4"),
    textSecondary: v("--sa-text-secondary", "#9ca8bf"),
    textMuted: v("--sa-text-muted", "#6b778f"),
    gold: v("--sa-gold", "#c9a96e"),
    goldDim: v("--sa-gold-dim", "rgba(201,169,110,0.13)"),
    tech: v("--sa-tech", "#4e8cff"),
    up: v("--sa-up", "#e5484d"),
    down: v("--sa-down", "#2eb88a"),
    warn: v("--sa-warn", "#e5a038"),
  };
}

export function EChart(props: EChartProps) {
  const [expanded, setExpanded] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const expand = () => {
    setExpanded(true);
    dialog.current?.showModal();
  };
  return (
    <div className={`chart-frame ${props.className ?? ""}`}
         style={{ position: "relative", width: "100%", height: "100%", minHeight: 170, ...props.style }}
         onDoubleClick={e => { if (e.target instanceof HTMLCanvasElement && !expanded) expand(); }}>
      <ChartCanvas option={props.option} themeKey={props.themeKey} />
      <button type="button" className="chart-expand" title="放大图表（也可双击）" aria-label="放大图表" onClick={expand}>
        <Maximize2 size={14} />
      </button>
      <dialog className="chart-dialog" role="dialog" aria-label="放大图表" ref={dialog}
        onClose={() => setExpanded(false)}
        onClick={e => { if (e.target === e.currentTarget) dialog.current?.close(); }}>
        {expanded && <>
          <button type="button" className="btn" onClick={() => dialog.current?.close()}>
            <X size={14} /> 退出放大 · Esc
          </button>
          <ChartCanvas option={props.option} themeKey={props.themeKey} />
        </>}
      </dialog>
    </div>
  );
}

function ChartCanvas({ option, themeKey }: EChartProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<ECharts | null>(null);

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const chart = echarts.init(el);
    chartRef.current = chart;

    let rafId: number | null = null;
    const ro = new ResizeObserver(() => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        rafId = null;
        if (!chart.isDisposed()) {
          chart.resize();
        }
      });
    });
    ro.observe(el);

    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      ro.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.setOption(option, { notMerge: true });
  }, [option, themeKey]);

  return (
    <div
      ref={hostRef}
      style={{ width: "100%", height: "100%", minHeight: 0 }}
    />
  );
}
