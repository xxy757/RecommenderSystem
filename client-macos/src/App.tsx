import { useEffect, useState } from "react";
import { AlertsRail } from "./components/AlertsRail";
import { CommandPalette } from "./components/CommandPalette";
import { HealthPopover } from "./components/HealthPopover";
import { NavRail } from "./components/NavRail";
import { TopBar } from "./components/TopBar";
import { HubProvider, useHub } from "./context/HubContext";
import { FocusMonitorPage } from "./pages/FocusMonitor";
import { MarketOverviewPage } from "./pages/MarketOverview";
import { RecommenderPage } from "./pages/Recommender";
import { SectorsPage } from "./pages/Sectors";
import { SentimentPage } from "./pages/Sentiment";
import { SettingsPage } from "./pages/Settings";
import type { WorkbenchId } from "./types/api";

function DesktopShell() {
  const {
    settings,
    updateSettings,
    activeView,
    setActiveView,
    authError,
    connError,
    toast,
  } = useHub();

  const [cmdkOpen, setCmdkOpen] = useState(false);
  const [healthOpen, setHealthOpen] = useState(false);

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
      const mod = e.metaKey || e.ctrlKey;
      const k = e.key.toLowerCase();

      if (mod && k === "k") {
        e.preventDefault();
        setCmdkOpen((v) => !v);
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
      const viewMap: Record<string, WorkbenchId> = {
        "1": "market",
        "2": "sentiment",
        "3": "sectors",
        "4": "focus",
        "5": "alpha",
      };
      if (mod && viewMap[e.key]) {
        e.preventDefault();
        setActiveView(viewMap[e.key]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setActiveView, updateSettings]);

  return (
    <div className="app-shell">
      <TopBar
        onOpenCmdK={() => setCmdkOpen(true)}
        onToggleHealth={() => setHealthOpen((v) => !v)}
        healthOpen={healthOpen}
      />

      <div className={`workspace-body ${settings.alertsRailOpen ? "" : "alerts-collapsed"}`}>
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
                <strong>未连接到 Go 数据中台：</strong>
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
          {activeView === "sentiment" && <SentimentPage />}
          {activeView === "sectors" && <SectorsPage />}
          {activeView === "focus" && <FocusMonitorPage />}
          {activeView === "alpha" && <RecommenderPage />}
          {activeView === "settings" && <SettingsPage />}
        </main>

        <AlertsRail />
      </div>

      <HealthPopover open={healthOpen} onClose={() => setHealthOpen(false)} />
      <CommandPalette open={cmdkOpen} onClose={() => setCmdkOpen(false)} />

      {toast && <div className="toast">{toast}</div>}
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
