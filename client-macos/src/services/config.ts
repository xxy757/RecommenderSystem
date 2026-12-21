// Non-secret desktop preferences stored in localStorage.
// Bearer Tokens are NEVER stored here; they live exclusively in macOS Keychain via native.ts.

export type ServerProfileId = "local" | "remote";
export type ThemeMode = "dark" | "light";

export interface ServerProfile {
  label: string;
  url: string;
}

export interface AppSettings {
  activeProfile: ServerProfileId;
  profiles: Record<ServerProfileId, ServerProfile>;
  theme: ThemeMode;
  alertsRailOpen: boolean;
  notifyBrokenLimit: boolean;
  notifyLargeSweep: boolean;
  notifyWorkerDone: boolean;
  traySummaryEnabled: boolean;
}

const STORAGE_KEY = "stockadvisor.desktop.settings.v1";

export const DEFAULT_SETTINGS: AppSettings = {
  activeProfile: "local",
  profiles: {
    local: { label: "本地调试", url: "http://127.0.0.1:8080" },
    remote: { label: "远程 2C2G 正式", url: "https://hub.stockadvisor.ts.net:8443" },
  },
  theme: "dark",
  alertsRailOpen: true,
  notifyBrokenLimit: true,
  notifyLargeSweep: true,
  notifyWorkerDone: true,
  traySummaryEnabled: false,
};

export function loadSettings(): AppSettings {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_SETTINGS;
    const parsed = JSON.parse(raw) as Partial<AppSettings>;
    return {
      ...DEFAULT_SETTINGS,
      ...parsed,
      profiles: {
        local: { ...DEFAULT_SETTINGS.profiles.local, ...(parsed.profiles?.local ?? {}) },
        remote: { ...DEFAULT_SETTINGS.profiles.remote, ...(parsed.profiles?.remote ?? {}) },
      },
    };
  } catch {
    return DEFAULT_SETTINGS;
  }
}

export function saveSettings(settings: AppSettings): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
  } catch {
    // Ignore quota errors
  }
}

export function getActiveBaseUrl(settings: AppSettings): string {
  const raw = settings.profiles[settings.activeProfile]?.url ?? "http://127.0.0.1:8080";
  return raw.trim().replace(/\/+$/, "");
}
