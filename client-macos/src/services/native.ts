import { invoke } from "@tauri-apps/api/core";
import {
  isPermissionGranted,
  requestPermission,
  sendNotification,
} from "@tauri-apps/plugin-notification";
import type { ServerProfileId } from "./config";

export function isTauriEnv(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

const SESSION_FALLBACK_PREFIX = "sa.dev.token.";

export async function getKeychainToken(profile: ServerProfileId): Promise<string> {
  if (isTauriEnv()) {
    const val = await invoke<string | null>("keychain_get_token", { profile });
    return val ?? "";
  }
  // Browser preview fallback only (session-scoped, never persisted to localStorage)
  return sessionStorage.getItem(SESSION_FALLBACK_PREFIX + profile) ?? "";
}

export async function setKeychainToken(profile: ServerProfileId, token: string): Promise<void> {
  const clean = token.trim();
  if (isTauriEnv()) {
    await invoke("keychain_set_token", { profile, token: clean });
    return;
  }
  if (clean) {
    sessionStorage.setItem(SESSION_FALLBACK_PREFIX + profile, clean);
  } else {
    sessionStorage.removeItem(SESSION_FALLBACK_PREFIX + profile);
  }
}

export async function deleteKeychainToken(profile: ServerProfileId): Promise<void> {
  if (isTauriEnv()) {
    await invoke("keychain_delete_token", { profile });
    return;
  }
  sessionStorage.removeItem(SESSION_FALLBACK_PREFIX + profile);
}

export async function sendDesktopNotification(title: string, body: string): Promise<void> {
  try {
    if (isTauriEnv()) {
      let granted = await isPermissionGranted();
      if (!granted) {
        const res = await requestPermission();
        granted = res === "granted";
      }
      if (granted) {
        sendNotification({ title, body });
      }
      return;
    }
    if (typeof Notification !== "undefined" && Notification.permission === "granted") {
      new Notification(title, { body });
    }
  } catch {
    // Non-fatal: desktop notification permission may be denied by user
  }
}

export async function updateTraySummary(visible: boolean, title: string): Promise<void> {
  if (!isTauriEnv()) return;
  try {
    await invoke("set_tray_summary", { visible, title });
  } catch {
    // Ignore when tray is unavailable
  }
}
