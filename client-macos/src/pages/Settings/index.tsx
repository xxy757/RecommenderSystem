import { useEffect, useState } from "react";
import { ShieldCheck, Trash2 } from "lucide-react";
import { TwoPaneSplit } from "../../components/SplitPane";
import { useHub } from "../../context/HubContext";
import { HubApiClient } from "../../services/api";
import type { ServerProfileId } from "../../services/config";
import { DEFAULT_PANEL_LAYOUTS } from "../../services/layout";
import { getKeychainToken, isTauriEnv } from "../../services/native";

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
    if (!window.confirm("清除该环境保存的访问令牌？再次连接时需要重新输入。")) return;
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
    <TwoPaneSplit
      storageKey="settings"
      defaultRatio={DEFAULT_PANEL_LAYOUTS.settings}
      minLeft={320}
      minRight={300}
      className="settings-grid"
      handleLabel="调整设置分栏宽度"
      testIdPrefix="settings"
      left={
      <div className="panel">
        <div className="panel-head">
          <h2 className="panel-title">行情服务连接</h2>
          <span className="badge down">
            <ShieldCheck size={11} />
            {isTauriEnv() ? "macOS Keychain 加密托管" : "浏览器预览会话态"}
          </span>
        </div>

        <div className="panel-body">
          <div className="form-row">
            <label>连接方式</label>
            <div className="seg-group">
              <button
                type="button"
                className={`seg-btn ${editingProfile === "local" ? "active" : ""}`}
                onClick={() => setEditingProfile("local")}
              >
                本地 / SSH 隧道
              </button>
              <button
                type="button"
                className={`seg-btn ${editingProfile === "remote" ? "active" : ""}`}
                onClick={() => setEditingProfile("remote")}
              >
                远程 HTTPS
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
              onChange={(e) => { setTestResult(null); setUrlInput(e.target.value); }}
              placeholder="http://127.0.0.1:8080 或 https://hub.your-tailnet.ts.net"
            />
          </div>

          <div className="form-row">
            <label htmlFor="sa-api-token">
              Bearer Token（{tokenPresent ? "已保存，留空保持不变" : "当前未配置"}）
            </label>
            <div style={{ display: "flex", gap: 6 }}>
              <input
                id="sa-api-token"
                className="input mono"
                type="password"
                style={{ flex: 1 }}
                value={tokenInput}
                onChange={(e) => { setTestResult(null); setTokenInput(e.target.value); }}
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
      }
      right={
      <div className="panel">
        <div className="panel-head">
          <h2 className="panel-title">通知与偏好</h2>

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
              aria-label="炸板提醒"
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
              aria-label="大单扫板提醒"
              aria-pressed={settings.notifyLargeSweep}
              onClick={() => toggleBool("notifyLargeSweep")}
            />
          </div>

          <div className="toggle-row">
            <div>
              <div style={{ fontWeight: 500 }}>盘后 AI 推荐就绪通知</div>
              <div className="muted" style={{ fontSize: 11 }}>
                盘后推荐生成后发送提醒
              </div>
            </div>
            <button
              type="button"
              className={`switch ${settings.notifyWorkerDone ? "on" : ""}`}
              aria-label="推荐就绪通知"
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
              aria-label="菜单栏情绪摘要"
              aria-pressed={settings.traySummaryEnabled}
              onClick={() => toggleBool("traySummaryEnabled")}
            />
          </div>
          <h3 className="panel-title" style={{ marginTop: 22 }}>常用操作</h3>
          {[
            ["切换工作台 / 打开设置", "⌘1–7 / ⌘,"],
            ["搜索股票、席位和工作台", "⌘K"],
            ["后退 / 前进", "⌘[ / ⌘]"],
            ["显示或收起异动雷达", "⌘\\"],
            ["股票操作菜单", "右键 / ⇧F10"],
            ["竞价、龙虎榜查看个股", "双击股票行"],
            ["切换焦点股 / 查看日 K", "↑ ↓ / 双击"],
            ["放大图表 / 退出放大", "双击图表 / Esc"],
            ["恢复分栏宽度", "双击分隔线"],
          ].map(([label, shortcut]) => (
            <div key={label} className="toggle-row">
              <span>{label}</span><span className="muted">{shortcut}</span>
            </div>
          ))}
        </div>
      </div>
      }
    />
  );
}
