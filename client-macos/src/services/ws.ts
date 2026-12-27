import type { WSEnvelope } from "../types/api";

export type WSStatus = "disconnected" | "connecting" | "connected" | "reconnecting";

type MessageListener = (envelope: WSEnvelope) => void;
type StatusListener = (status: WSStatus, attempt: number) => void;
type ReconnectListener = () => void;

export class HubWSManager {
  private baseUrl = "";
  private token = "";
  private ws: WebSocket | null = null;
  private wantedChannels = new Set<string>([
    "market_overview",
    "focus_updates",
    "insights_changed",
    "sentiment",
    "alerts",
    "sectors_concept",
    "sectors_industry",
  ]);
  private msgListeners = new Set<MessageListener>();
  private statusListeners = new Set<StatusListener>();
  private reconnectListeners = new Set<ReconnectListener>();
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private attempt = 0;
  private hasConnectedOnce = false;
  private manualClose = false;
  private status: WSStatus = "disconnected";

  connect(baseUrl: string, token: string) {
    this.baseUrl = baseUrl.trim().replace(/\/+$/, "");
    this.token = token.trim();
    this.manualClose = false;
    this.attempt = 0;
    this.closeSocketOnly();
    this.openSocket();
  }

  disconnect() {
    this.manualClose = true;
    this.clearReconnectTimer();
    this.closeSocketOnly();
    this.setStatus("disconnected");
  }

  subscribe(channels: string[]) {
    const added: string[] = [];
    for (const ch of channels) {
      if (ch && !this.wantedChannels.has(ch)) {
        this.wantedChannels.add(ch);
        added.push(ch);
      }
    }
    if (added.length > 0) {
      this.sendCommand("subscribe", added);
    }
  }

  unsubscribe(channels: string[]) {
    const removed: string[] = [];
    for (const ch of channels) {
      if (ch && this.wantedChannels.has(ch)) {
        this.wantedChannels.delete(ch);
        removed.push(ch);
      }
    }
    if (removed.length > 0) {
      this.sendCommand("unsubscribe", removed);
    }
  }

  onMessage(fn: MessageListener): () => void {
    this.msgListeners.add(fn);
    return () => this.msgListeners.delete(fn);
  }

  onStatus(fn: StatusListener): () => void {
    this.statusListeners.add(fn);
    fn(this.status, this.attempt);
    return () => this.statusListeners.delete(fn);
  }

  onReconnected(fn: ReconnectListener): () => void {
    this.reconnectListeners.add(fn);
    return () => this.reconnectListeners.delete(fn);
  }

  private buildWsUrl(): string {
    const wsBase = this.baseUrl.replace(/^https:/i, "wss:").replace(/^http:/i, "ws:");
    const q = this.token ? `?token=${encodeURIComponent(this.token)}` : "";
    return `${wsBase}/ws/v1/stream${q}`;
  }

  private openSocket() {
    if (!this.baseUrl) return;
    this.clearReconnectTimer();
    this.setStatus(this.attempt > 0 ? "reconnecting" : "connecting");

    let socket: WebSocket;
    try {
      socket = new WebSocket(this.buildWsUrl());
    } catch {
      this.scheduleReconnect();
      return;
    }

    this.ws = socket;

    socket.onopen = () => {
      if (this.ws !== socket) return;
      const wasReconnect = this.hasConnectedOnce && this.attempt > 0;
      this.hasConnectedOnce = true;
      this.attempt = 0;
      this.setStatus("connected");
      if (this.wantedChannels.size > 0) {
        this.sendCommand("subscribe", Array.from(this.wantedChannels));
      }
      if (wasReconnect) {
        this.reconnectListeners.forEach((fn) => fn());
      }
    };

    socket.onmessage = (ev) => {
      try {
        const parsed = JSON.parse(String(ev.data)) as WSEnvelope;
        if (parsed && parsed.channel) {
          this.msgListeners.forEach((fn) => fn(parsed));
        }
      } catch {
        // Ignore malformed frames
      }
    };

    socket.onerror = () => {
      // onclose handles reconnect
    };

    socket.onclose = () => {
      if (this.ws === socket) {
        this.ws = null;
      }
      if (!this.manualClose) {
        this.scheduleReconnect();
      }
    };
  }

  private scheduleReconnect() {
    this.clearReconnectTimer();
    this.attempt += 1;
    // Fast bounded exponential backoff (1s -> 1.5s -> 2.3s -> 3.5s -> max 4.2s)
    // Guarantees reconnection well within 5s after Go server restarts (C-2).
    const delayMs = Math.min(4200, Math.round(1000 * Math.pow(1.45, this.attempt - 1)));
    this.setStatus("reconnecting");
    this.reconnectTimer = setTimeout(() => {
      if (!this.manualClose) {
        this.openSocket();
      }
    }, delayMs);
  }

  private sendCommand(action: "subscribe" | "unsubscribe", channels: string[]) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN && channels.length > 0) {
      try {
        this.ws.send(JSON.stringify({ action, channels }));
      } catch {
        // Ignore write error; reconnect will replay subscriptions
      }
    }
  }

  private closeSocketOnly() {
    if (this.ws) {
      try {
        this.ws.onopen = null;
        this.ws.onmessage = null;
        this.ws.onerror = null;
        this.ws.onclose = null;
        this.ws.close();
      } catch {
        // ignore
      }
      this.ws = null;
    }
  }

  private clearReconnectTimer() {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private setStatus(next: WSStatus) {
    this.status = next;
    this.statusListeners.forEach((fn) => fn(next, this.attempt));
  }
}
