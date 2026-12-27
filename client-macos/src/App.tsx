import { useCallback, useEffect, useRef, useState } from "react";
import { AuctionDesk, DragonWorkbench } from "./components/InsightDesk";
import { AlertsRail } from "./components/AlertsRail";
import { CommandPalette } from "./components/CommandPalette";
import { HealthPopover } from "./components/HealthPopover";
import { NavRail } from "./components/NavRail";
import { SplitHandle, type LimitEdge } from "./components/SplitPane";
import { StockMenu } from "./components/StockMenu";
import { TopBar } from "./components/TopBar";
import { HubProvider, useHub } from "./context/HubContext";
import { FocusMonitorPage } from "./pages/FocusMonitor";
import { MarketOverviewPage } from "./pages/MarketOverview";
import { RecommenderPage } from "./pages/Recommender";
import { SectorsPage } from "./pages/Sectors";
import { SentimentPage } from "./pages/Sentiment";
import { SettingsPage } from "./pages/Settings";
import {
  DEFAULT_PANEL_LAYOUTS,
  LAYOUT_RESET_EVENT,
  loadAlertsRailWidth,
  saveAlertsRailWidth,
} from "./services/layout";
import type { NavWorkbenchId } from "./types/api";

const NAV_RAIL_WIDTH = 64;
const ALERTS_MIN_WIDTH = 210;
const ALERTS_MAX_WIDTH = 440;
const MIN_STAGE_WIDTH = 824;
const ALERTS_KEY_STEP = 20;
const ALERTS_KEY_STEP_SHIFT = 48;

function resolveAlertsRailWidth(
  shellWidth: number,
  desiredWidth: number
): { width: number; min: number; max: number } {
  if (shellWidth <= 0) {
    const w = Math.round(Math.min(ALERTS_MAX_WIDTH, Math.max(ALERTS_MIN_WIDTH, desiredWidth)));
    return { width: w, min: ALERTS_MIN_WIDTH, max: ALERTS_MAX_WIDTH };
  }
  const available = Math.max(0, shellWidth - NAV_RAIL_WIDTH);
  if (available <= MIN_STAGE_WIDTH + ALERTS_MIN_WIDTH) {
    // Tight viewport fallback: keep AlertsRail visible but never starve main stage
    const tightMin = Math.min(ALERTS_MIN_WIDTH, Math.round(available * 0.24));
    const tightMax = Math.max(tightMin, Math.min(ALERTS_MIN_WIDTH, Math.round(available * 0.34)));
    const w = Math.round(Math.min(tightMax, Math.max(tightMin, desiredWidth)));
    return { width: w, min: tightMin, max: tightMax };
  }
  const maxAllowed = Math.min(ALERTS_MAX_WIDTH, available - MIN_STAGE_WIDTH);
  const w = Math.round(Math.min(maxAllowed, Math.max(ALERTS_MIN_WIDTH, desiredWidth)));
  return { width: w, min: ALERTS_MIN_WIDTH, max: maxAllowed };
}

function DesktopShell() {
  const {
    settings,
    updateSettings,
    activeView,
    goBack,
    goForward,
    setActiveView,
    authError,
    connError,
    toast,
  } = useHub();

  const [cmdkOpen, setCmdkOpen] = useState(false);
  const [initialQuery, setInitialQuery] = useState("");
  const [healthOpen, setHealthOpen] = useState(false);

  const bodyRef = useRef<HTMLDivElement | null>(null);
  const [shellWidth, setShellWidth] = useState(0);
  const [alertsWidth, setAlertsWidth] = useState<number>(() => loadAlertsRailWidth());
  const [resizingAlerts, setResizingAlerts] = useState(false);
  const [alertsLimit, setAlertsLimit] = useState<LimitEdge>(null);
  const alertsWidthRef = useRef(alertsWidth);
  alertsWidthRef.current = alertsWidth;
  const alertsDragCleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    const update = () => {
      const next = el.getBoundingClientRect().width;
      setShellWidth((prev) => (Math.abs(prev - next) >= 0.5 ? next : prev));
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const onReset = () => {
      setAlertsWidth(DEFAULT_PANEL_LAYOUTS.alertsRail);
    };
    window.addEventListener(LAYOUT_RESET_EVENT, onReset);
    return () => {
      window.removeEventListener(LAYOUT_RESET_EVENT, onReset);
      alertsDragCleanupRef.current?.();
    };
  }, []);

  const alertsMetrics = resolveAlertsRailWidth(shellWidth, alertsWidth);

  const handleAlertsResizeStart = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      if (e.button !== 0 || !settings.alertsRailOpen) return;
      const bodyEl = bodyRef.current;
      if (!bodyEl) return;
      e.preventDefault();
      const target = e.currentTarget;
      try {
        target.setPointerCapture(e.pointerId);
      } catch {
        // Fallback safely to window-level pointer tracking
      }

      const curShellWidth = bodyEl.getBoundingClientRect().width;
      const startMetrics = resolveAlertsRailWidth(curShellWidth, alertsWidthRef.current);
      const startX = e.clientX;
      const startW = startMetrics.width;

      setResizingAlerts(true);
      setAlertsLimit(null);
      document.body.classList.add("sa-col-resizing");

      let latest = startW;

      const onMove = (ev: PointerEvent) => {
        const raw = startW - (ev.clientX - startX);
        const clamped = Math.round(Math.min(startMetrics.max, Math.max(startMetrics.min, raw)));
        if (raw < startMetrics.min - 1) setAlertsLimit("min");
        else if (raw > startMetrics.max + 1) setAlertsLimit("max");
        else setAlertsLimit(null);
        latest = clamped;
        setAlertsWidth(clamped);
      };

      const finish = () => {
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", finish);
        window.removeEventListener("pointercancel", finish);
        window.removeEventListener("blur", finish);
        try {
          if (target.hasPointerCapture(e.pointerId)) {
            target.releasePointerCapture(e.pointerId);
          }
        } catch {
          // Ignore capture release errors
        }
        document.body.classList.remove("sa-col-resizing");
        setResizingAlerts(false);
        setAlertsLimit(null);
        saveAlertsRailWidth(latest);
        alertsDragCleanupRef.current = null;
      };

      alertsDragCleanupRef.current = finish;
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", finish);
      window.addEventListener("pointercancel", finish);
      window.addEventListener("blur", finish);
    },
    [settings.alertsRailOpen]
  );

  const handleAlertsReset = useCallback(() => {
    setAlertsWidth(DEFAULT_PANEL_LAYOUTS.alertsRail);
    saveAlertsRailWidth(DEFAULT_PANEL_LAYOUTS.alertsRail);
  }, []);

  const handleAlertsKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (e.key === "Enter" || e.key === "0") {
        e.preventDefault();
        handleAlertsReset();
        return;
      }
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      const step = e.shiftKey ? ALERTS_KEY_STEP_SHIFT : ALERTS_KEY_STEP;
      const delta = e.key === "ArrowLeft" ? step : -step;
      const next = Math.round(
        Math.min(alertsMetrics.max, Math.max(alertsMetrics.min, alertsMetrics.width + delta))
      );
      setAlertsWidth(next);
      saveAlertsRailWidth(next);
    },
    [alertsMetrics.max, alertsMetrics.min, alertsMetrics.width, handleAlertsReset]
  );

  // Close health popover on outside click
  useEffect(() => {
    if (!healthOpen) return;
    const onDocClick = () => setHealthOpen(false);
    window.addEventListener("click", onDocClick);
    return () => window.removeEventListener("click", onDocClick);
  }, [healthOpen]);

  // Global macOS terminal keyboard shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || document.querySelector("dialog[open]")) return;
      const mod = e.metaKey || e.ctrlKey;
      const k = e.key.toLowerCase();

      if (mod && k === "k") {
        e.preventDefault();
        setInitialQuery("");
        setCmdkOpen((v) => !v);
        return;
      }
      if (cmdkOpen || document.querySelector(".stock-menu")) return;
      if (!mod && !e.altKey && /^[0-9]$/.test(k) &&
          !(e.target instanceof Element && e.target.closest('input,select,textarea,[contenteditable],[role="separator"]'))) {
        e.preventDefault();
        setInitialQuery(k);
        setCmdkOpen(true);
        return;
      }
      if (mod && (k === "[" || k === "]")) {
        e.preventDefault();
        (k === "[" ? goBack : goForward)();
        return;
      }
      if (mod && e.key === "\\") {
        e.preventDefault();
        updateSettings((s) => ({ ...s, alertsRailOpen: !s.alertsRailOpen }));
        return;
      }
      if (mod && e.key === ",") {
        e.preventDefault();
        setActiveView("settings");
        return;
      }
      const viewMap: Record<string, NavWorkbenchId> = {
        "1": "market",
        "2": "auction",
        "3": "sentiment",
        "4": "sectors",
        "5": "focus",
        "6": "dragon",
        "7": "alpha",
      };
      if (mod && viewMap[e.key]) {
        e.preventDefault();
        setActiveView(viewMap[e.key]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setActiveView, updateSettings, goBack, goForward, cmdkOpen]);

  return (
    <div className="app-shell">
      <TopBar
        onOpenCmdK={() => { setInitialQuery(""); setCmdkOpen(true); }}
        onToggleHealth={() => setHealthOpen((v) => !v)}
        healthOpen={healthOpen}
      />

      <div
        ref={bodyRef}
        className={`workspace-body ${settings.alertsRailOpen ? "" : "alerts-collapsed"} ${
          resizingAlerts ? "is-resizing" : ""
        }`}
        style={{
          gridTemplateColumns: settings.alertsRailOpen
            ? `${NAV_RAIL_WIDTH}px minmax(0, 1fr) ${alertsMetrics.width}px`
            : `${NAV_RAIL_WIDTH}px minmax(0, 1fr) 0px`,
        }}
      >
        <NavRail />

        <main className="stage">
          {authError && activeView !== "settings" && (
            <div className="status-banner">
              <span>
                <strong>鉴权未通过：</strong>
                {authError}（请在设置页配置服务端 Bearer Token，存储于 macOS Keychain）
              </span>
              <button
                type="button"
                className="btn primary"
                style={{ height: 24, fontSize: 11 }}
                onClick={() => setActiveView("settings")}
              >
                前往配置 Token
              </button>
            </div>
          )}

          {!authError && connError && activeView !== "settings" && (
            <div className="status-banner">
              <span>
                <strong>行情服务未连接：</strong>
                {connError}
              </span>
              <button
                type="button"
                className="btn"
                style={{ height: 24, fontSize: 11 }}
                onClick={() => setActiveView("settings")}
              >
                检查连接设置
              </button>
            </div>
          )}

          {activeView === "market" && <MarketOverviewPage />}
          {activeView === "auction" && <AuctionDesk />}
          {activeView === "sentiment" && <SentimentPage />}
          {activeView === "sectors" && <SectorsPage />}
          {activeView === "focus" && <FocusMonitorPage />}
          {activeView === "dragon" && <DragonWorkbench />}
          {activeView === "alpha" && <RecommenderPage />}
          {activeView === "settings" && <SettingsPage />}
        </main>

        <div className="alerts-rail-shell" data-testid="alerts-rail-shell">
          {settings.alertsRailOpen && (
            <SplitHandle
              variant="edge"
              dragging={resizingAlerts}
              atLimit={alertsLimit}
              badgeText={
                alertsLimit === "min"
                  ? `最小 ${alertsMetrics.width}px`
                  : alertsLimit === "max"
                  ? `已达上限 ${alertsMetrics.width}px`
                  : `${alertsMetrics.width}px`
              }
              ariaLabel="调整右侧异动雷达宽度"
              ariaValueNow={alertsMetrics.width}
              ariaValueMin={alertsMetrics.min}
              ariaValueMax={alertsMetrics.max}
              onPointerDown={handleAlertsResizeStart}
              onDoubleClick={handleAlertsReset}
              onKeyDown={handleAlertsKeyDown}
              testId="alerts-rail-handle"
            />
          )}
          <AlertsRail />
        </div>
      </div>

      <HealthPopover open={healthOpen} onClose={() => setHealthOpen(false)} />
      <CommandPalette initialQuery={initialQuery} open={cmdkOpen} onClose={() => setCmdkOpen(false)} />

      <StockMenu onNavigate={() => setCmdkOpen(false)} />
      {toast && <div role="status" className="toast">{toast}</div>}
    </div>
  );
}

export default function App() {
  return (
    <HubProvider>
      <DesktopShell />
    </HubProvider>
  );
}
