import { useEffect, useState } from "react";
import { ShieldCheck, Trash2 } from "lucide-react";
import { useHub } from "../../context/HubContext";
import { HubApiClient } from "../../services/api";
import type { ServerProfileId } from "../../services/config";
import { deleteKeychainToken, getKeychainToken, isTauriEnv } from "../../services/native";

export function SettingsPage() {
  const {
    settings,
    updateSettings,
    saveProfileToken,
    refreshHealthAndCore,
    showToast,
  } = useHub();

  const [editingProfile, setEditingProfile] = useState<ServerProfileId>(settings.activeProfile);
  const [urlInput, setUrlInput] = useState<string>(settings.profiles[settings.activeProfile].url);
  const [tokenInput, setTokenInput] = useState<string>("");
  const [tokenPresent, setTokenPresent] = useState<boolean>(false);
  const [testing, setTesting] = useState<boolean>(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; msg: string } | null>(null);

  useEffect(() => {
    setUrlInput(settings.profiles[editingProfile].url);
    setTestResult(null);
    getKeychainToken(editingProfile)
      .then((tk) => {
        setTokenPresent(Boolean(tk));
        setTokenInput("");
      })
      .catch(() => {
        setTokenPresent(false);
        setTokenInput("");
      });
  }, [editingProfile, settings.profiles]);

  const handleSave = async () => {
    const cleanUrl = urlInput.trim().replace(/\/+$/, "");
    if (!cleanUrl) {
      showToast("服务端地址不能为空");
      return;
    }
    updateSettings((prev) => ({
      ...prev,
      activeProfile: editingProfile,
      profiles: {
        ...prev.profiles,
        [editingProfile]: {
          ...prev.profiles[editingProfile],
          url: cleanUrl,
        },
      },
    }));
    if (tokenInput.trim()) {
      await saveProfileToken(editingProfile, tokenInput.trim());
      setTokenPresent(true);
      setTokenInput("");
    }
    showToast(`已切换并保存「${settings.profiles[editingProfile].label}」配置`);
    setTimeout(() => void refreshHealthAndCore(), 80);
  };

  const handleClearToken = async () => {
    await deleteKeychainToken(editingProfile);
    await saveProfileToken(editingProfile, "");
    setTokenPresent(false);
    setTokenInput("");
    showToast("已从 Keychain 清除该环境的 Bearer Token");
  };

  const handleTest = async () => {
    const cleanUrl = urlInput.trim().replace(/\/+$/, "");
    if (!cleanUrl) return;
    setTesting(true);
    setTestResult(null);
    try {
      const effectiveToken = tokenInput.trim() || (await getKeychainToken(editingProfile));
      const probe = new HubApiClient(cleanUrl, effectiveToken);
      const t0 = performance.now();
      const h = await probe.getHealth();
      const ms = Math.round(performance.now() - t0);
      // Also verify an authenticated endpoint
      await probe.getWatchlist();
      setTestResult({
        ok: true,
        msg: `连接与鉴权通过 · ${h.service} v${h.version} · ${ms}ms`,
      });
    } catch (err) {
      setTestResult({
        ok: false,
        msg: err instanceof Error ? err.message : "连接测试失败",
      });
    } finally {
      setTesting(false);
    }
  };

  const toggleBool = (
    key: "notifyBrokenLimit" | "notifyLargeSweep" | "notifyWorkerDone" | "traySummaryEnabled"
  ) => {
    updateSettings((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  return (
    <div className="settings-grid">
      <div className="panel">
        <div className="panel-head">
          <h2 className="panel-title">远程 Go 数据中台连接与鉴权 (C-2)</h2>
          <span className="badge down">
            <ShieldCheck size={11} />
            {isTauriEnv() ? "macOS Keychain 加密托管" : "浏览器预览会话态"}
          </span>
        </div>

        <div className="panel-body">
          <div className="form-row">
            <label>运行环境预设（一键切换本地调试 / 远程 2C2G 正式）</label>
            <div className="seg-group">
              <button
                type="button"
                className={`seg-btn ${editingProfile === "local" ? "active" : ""}`}
                onClick={() => setEditingProfile("local")}
              >
                本地调试 (127.0.0.1:8080)
              </button>
              <button
                type="button"
                className={`seg-btn ${editingProfile === "remote" ? "active" : ""}`}
                onClick={() => setEditingProfile("remote")}
              >
                远程 2C2G 正式 (Tailscale / HTTPS)
              </button>
            </div>
          </div>

          <div className="form-row">
            <label htmlFor="sa-server-url">服务端地址（严禁公网明文 HTTP 传 Token）</label>
            <input
              id="sa-server-url"
              className="input mono"
              type="text"
              value={urlInput}
              onChange={(e) => setUrlInput(e.target.value)}
              placeholder="http://127.0.0.1:8080 或 https://hub.your-tailnet.ts.net"
            />
          </div>

          <div className="form-row">
            <label htmlFor="sa-api-token">
              Bearer Token（{tokenPresent ? "已存入 Keychain，留空保持不变" : "当前未配置"}）
            </label>
            <div style={{ display: "flex", gap: 6 }}>
              <input
                id="sa-api-token"
                className="input mono"
                type="password"
                style={{ flex: 1 }}
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                placeholder={tokenPresent ? "••••••••••••••••（输入新 Token 覆盖）" : "输入服务端 HUB_API_TOKEN"}
              />
              {tokenPresent && (
                <button
                  type="button"
                  className="btn"
                  onClick={() => void handleClearToken()}
                  title="从 Keychain 删除当前环境 Token"
                >
                  <Trash2 size={12} />
                </button>
              )}
            </div>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 8 }}>
            <button type="button" className="btn primary" onClick={() => void handleSave()}>
              保存并启用此环境
            </button>
            <button
              type="button"
              className="btn"
              disabled={testing}
              onClick={() => void handleTest()}
            >
              {testing ? "检测中..." : "测试连接与鉴权"}
            </button>
          </div>

          {testResult && (
            <div
              className={`mono ${testResult.ok ? "down" : "warn"}`}
              style={{ marginTop: 10, fontSize: 11.5 }}
            >
              {testResult.msg}
            </div>
          )}
        </div>
      </div>

      <div className="panel">
        <div className="panel-head">
          <h2 className="panel-title">macOS 原生通知与界面偏好 (C-6)</h2>
          <span className="badge">Tauri v2 Native</span>
        </div>

        <div className="panel-body">
          <div className="toggle-row">
            <div>
              <div style={{ fontWeight: 500 }}>焦点股 / 自选股炸板即时通知</div>
              <div className="muted" style={{ fontSize: 11 }}>
                L3 焦点池或自选股触发打开涨停时推送 macOS 原生横幅
              </div>
            </div>
            <button
              type="button"
              className={`switch ${settings.notifyBrokenLimit ? "on" : ""}`}
              aria-pressed={settings.notifyBrokenLimit}
              onClick={() => toggleBool("notifyBrokenLimit")}
            />
          </div>

          <div className="toggle-row">
            <div>
              <div style={{ fontWeight: 500 }}>大单扫板封涨停提醒</div>
              <div className="muted" style={{ fontSize: 11 }}>
                单笔扫板封涨停金额 ≥ 3,000 万时发送系统通知
              </div>
            </div>
            <button
              type="button"
              className={`switch ${settings.notifyLargeSweep ? "on" : ""}`}
              aria-pressed={settings.notifyLargeSweep}
              onClick={() => toggleBool("notifyLargeSweep")}
            />
          </div>

          <div className="toggle-row">
            <div>
              <div style={{ fontWeight: 500 }}>盘后 AI 推荐就绪通知</div>
              <div className="muted" style={{ fontSize: 11 }}>
                Python Worker 盘后流水线执行完成时发送提醒
              </div>
            </div>
            <button
              type="button"
              className={`switch ${settings.notifyWorkerDone ? "on" : ""}`}
              aria-pressed={settings.notifyWorkerDone}
              onClick={() => toggleBool("notifyWorkerDone")}
            />
          </div>

          <div className="toggle-row">
            <div>
              <div style={{ fontWeight: 500 }}>macOS 菜单栏情绪摘要</div>
              <div className="muted" style={{ fontSize: 11 }}>
                在顶部系统菜单栏显示当日情绪指数与涨停家数
              </div>
            </div>
            <button
              type="button"
              className={`switch ${settings.traySummaryEnabled ? "on" : ""}`}
              aria-pressed={settings.traySummaryEnabled}
              onClick={() => toggleBool("traySummaryEnabled")}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
