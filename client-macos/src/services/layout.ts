// Persisted horizontal split-pane widths & ratios stored in localStorage.
// Every value is validated on load and dynamically clamped to strict min/max
// bounds by SplitPane / DesktopShell so no pane can ever collapse to zero.

export type TwoPaneLayoutKey = "marketMid" | "sectors" | "alpha" | "settings";

export interface FocusPaneLayout {
  left: number;
  right: number;
}

export interface PanelLayouts {
  alertsRail: number;
  focus: FocusPaneLayout;
  marketMid: number;
  sectors: number;
  alpha: number;
  settings: number;
}

const STORAGE_KEY = "stockadvisor.desktop.panel-layouts.v1";
export const LAYOUT_RESET_EVENT = "stockadvisor:layout-reset";

export const DEFAULT_PANEL_LAYOUTS: PanelLayouts = {
  alertsRail: 256,
  focus: { left: 256, right: 278 },
  marketMid: 1.25 / 2.25,
  sectors: 1.25 / 2.25,
  alpha: 1.02 / 2.08,
  settings: 1.15 / 2.15,
};

function validNumber(v: unknown, fallback: number, min: number, max: number): number {
  if (typeof v !== "number" || !Number.isFinite(v)) return fallback;
  return Math.min(max, Math.max(min, v));
}

export function loadPanelLayouts(): PanelLayouts {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...DEFAULT_PANEL_LAYOUTS, focus: { ...DEFAULT_PANEL_LAYOUTS.focus } };
    const parsed = JSON.parse(raw) as Partial<PanelLayouts>;
    return {
      alertsRail: validNumber(parsed.alertsRail, DEFAULT_PANEL_LAYOUTS.alertsRail, 180, 520),
      focus: {
        left: validNumber(parsed.focus?.left, DEFAULT_PANEL_LAYOUTS.focus.left, 180, 520),
        right: validNumber(parsed.focus?.right, DEFAULT_PANEL_LAYOUTS.focus.right, 180, 520),
      },
      marketMid: validNumber(parsed.marketMid, DEFAULT_PANEL_LAYOUTS.marketMid, 0.15, 0.85),
      sectors: validNumber(parsed.sectors, DEFAULT_PANEL_LAYOUTS.sectors, 0.15, 0.85),
      alpha: validNumber(parsed.alpha, DEFAULT_PANEL_LAYOUTS.alpha, 0.15, 0.85),
      settings: validNumber(parsed.settings, DEFAULT_PANEL_LAYOUTS.settings, 0.15, 0.85),
    };
  } catch {
    return { ...DEFAULT_PANEL_LAYOUTS, focus: { ...DEFAULT_PANEL_LAYOUTS.focus } };
  }
}

export function savePanelLayouts(next: PanelLayouts): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Ignore storage quota errors
  }
}

export function loadTwoPaneRatio(key: TwoPaneLayoutKey, fallback: number): number {
  const layouts = loadPanelLayouts();
  return layouts[key] ?? fallback;
}

export function saveTwoPaneRatio(key: TwoPaneLayoutKey, ratio: number): void {
  const current = loadPanelLayouts();
  current[key] = validNumber(ratio, DEFAULT_PANEL_LAYOUTS[key], 0.15, 0.85);
  savePanelLayouts(current);
}

export function loadFocusLayout(): FocusPaneLayout {
  return loadPanelLayouts().focus;
}

export function saveFocusLayout(focus: FocusPaneLayout): void {
  const current = loadPanelLayouts();
  current.focus = {
    left: validNumber(focus.left, DEFAULT_PANEL_LAYOUTS.focus.left, 180, 520),
    right: validNumber(focus.right, DEFAULT_PANEL_LAYOUTS.focus.right, 180, 520),
  };
  savePanelLayouts(current);
}

export function loadAlertsRailWidth(): number {
  return loadPanelLayouts().alertsRail;
}

export function saveAlertsRailWidth(width: number): void {
  const current = loadPanelLayouts();
  current.alertsRail = validNumber(width, DEFAULT_PANEL_LAYOUTS.alertsRail, 180, 520);
  savePanelLayouts(current);
}

export function resetAllPanelLayouts(): void {
  const defaults: PanelLayouts = {
    ...DEFAULT_PANEL_LAYOUTS,
    focus: { ...DEFAULT_PANEL_LAYOUTS.focus },
  };
  savePanelLayouts(defaults);
  window.dispatchEvent(new CustomEvent(LAYOUT_RESET_EVENT));
}
