#!/usr/bin/env node
/**
 * End-to-end real-browser verification of XUE-28 replay/live isolation.
 *
 * Boots the built client-macos/dist against a deterministic in-process mock
 * HTTP + WebSocket hub, drives real headless Chrome over CDP, and asserts all
 * five replay-isolation transitions on the rendered DOM.
 */
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import net from "node:net";
import crypto from "node:crypto";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DIST_DIR = path.resolve(__dirname, "../dist");
const CHROME_PATH =
  process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

const EFF_DATE = "2026-12-21";
const D1 = "2026-12-18";
const D2 = "2026-12-15";
const TOKEN = "verify-token";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function assert(cond, msg) {
  if (!cond) throw new Error(`ASSERT FAILED: ${msg}`);
}

function createGate() {
  let release;
  let released = false;
  const promise = new Promise((resolve) => {
    release = () => {
      if (!released) {
        released = true;
        resolve();
      }
    };
  });
  return {
    promise,
    release: () => release(),
    get released() {
      return released;
    },
  };
}

// ---------------------------------------------------------------------------
// Mock data builders
// ---------------------------------------------------------------------------
function makeQuote(code, name, price, pct, date = EFF_DATE) {
  const bids = Array.from({ length: 5 }, (_, i) => ({
    price: Number((price - 0.01 * (i + 1)).toFixed(2)),
    volume_lots: 1000 - i * 100,
  }));
  const asks = Array.from({ length: 5 }, (_, i) => ({
    price: Number((price + 0.01 * (i + 1)).toFixed(2)),
    volume_lots: 800 - i * 100,
  }));
  return {
    code,
    market: "sz",
    name,
    price,
    pre_close: Number((price / (1 + pct / 100)).toFixed(2)),
    open: price,
    high: price,
    low: price,
    change: Number((price * (pct / 100)).toFixed(2)),
    pct_change: pct,
    volume_lots: 12000,
    amount_yuan: 120_000_000,
    outer_vol_lots: 6000,
    inner_vol_lots: 5000,
    turnover_rate: 5.5,
    volume_ratio: 1.2,
    float_market_cap_yuan: 12_000_000_000,
    total_market_cap_yuan: 15_000_000_000,
    limit_up_price: price,
    limit_down_price: 0,
    bids,
    asks,
    main_net_inflow: null,
    super_large_net_inflow: null,
    money_flow_status: "unknown",
    quote_time: `${date} 15:00:00`,
    updated_at: `${date}T15:00:00+08:00`,
  };
}

function makeFocusItem(code, name, price, pct, extra = {}) {
  return {
    code,
    name,
    industry: "测试行业",
    tags: extra.tags ?? ["limit_up"],
    board_height: extra.board_height ?? 2,
    ...(name === "LIVE_B" ? {
      last_limit_up_date: "2026-12-17", last_broken_date: "2026-12-18",
      tags: ["rolling"], board_height: 0, trigger_reason: "broken", last_trigger_date: "2026-12-18",
    } : {}),
    ...(name === "LIVE_A" ? {
      gain_triggers: [{ days: 5, percent: 20, trade_date: EFF_DATE }, { days: 10, percent: 30, trade_date: EFF_DATE }],
      expires_on: "2027-01-05",
    } : {}),
    open_count: 1,
    quote: makeQuote(code, name, price, pct, extra.date ?? EFF_DATE),
    bid1_seal_yuan: extra.seal ?? 50_000_000,
    seal_float_ratio: 0.05,
    large_buy_yuan: 1_200_000,
    large_sell_yuan: 400_000,
    net_large_yuan: 800_000,
    large_order_count: 2,
    seal_history: [],
    recent_ticks: [],
    updated_at: `${extra.date ?? EFF_DATE}T15:00:00+08:00`,
  };
}

function makeLiveDetail(code, name, price, pct, tickTime, tickPrice) {
  const base = makeFocusItem(code, name, price, pct);
  return {
    ...base,
    seal_history: [
      {
        time: "09:31:00",
        price,
        pct_change: pct,
        bid1_price: price,
        bid1_volume_lots: 1000,
        bid1_amount_yuan: 10_000_000,
        ask1_price: 0,
        ask1_volume_lots: 0,
        is_sealed: true,
      },
    ],
    recent_ticks: [
      {
        trade_date: EFF_DATE,
        code,
        tick_time: tickTime,
        price: tickPrice,
        volume_lots: 321,
        amount_yuan: 1_234_567,
        trade_count: 5,
        side: "B",
        is_large_order: true,
      },
      {
        trade_date: EFF_DATE,
        code,
        tick_time: "10:30:01",
        price: tickPrice,
        volume_lots: 88,
        amount_yuan: 234_567,
        trade_count: 2,
        side: "S",
        is_large_order: false,
      },
    ],
  };
}

function makeReplayDetail(date, code, tag, tickTime, tickPrice) {
  return {
    mode: "replay",
    trade_date: date,
    code,
    name: `${tag}_ARCHIVE_${code}`,
    ticks: [
      {
        trade_date: date,
        code,
        tick_time: tickTime,
        price: tickPrice,
        volume_lots: 520,
        amount_yuan: tickPrice * 520 * 100,
        trade_count: 3,
        side: "B",
        is_large_order: true,
      },
      {
        trade_date: date,
        code,
        tick_time: tickTime.slice(0, 6) + "30",
        price: Number((tickPrice + 0.02).toFixed(2)),
        volume_lots: 260,
        amount_yuan: (tickPrice + 0.02) * 260 * 100,
        trade_count: 2,
        side: "S",
        is_large_order: false,
      },
    ],
    seal_history: [
      {
        time: "09:46:00",
        price: tickPrice,
        pct_change: 9.9,
        bid1_price: tickPrice,
        bid1_volume_lots: 1000,
        bid1_amount_yuan: tickPrice * 1000 * 100,
        ask1_price: 0,
        ask1_volume_lots: 0,
        is_sealed: true,
      },
    ],
    daily_bar: {
      trade_date: date,
      code,
      open: Number((tickPrice - 0.1).toFixed(2)),
      high: tickPrice,
      low: Number((tickPrice - 0.2).toFixed(2)),
      close: tickPrice,
      volume_shares: 5_000_000,
      amount_yuan: 30_000_000,
    },
    orderbook_available: false,
    missing_fields: ["orderbook"],
  };
}

function makeMinuteResp(code, date, mode, available = true) {
  if (!available) {
    return {
      code,
      market: "sz",
      name: "MOCK_MINUTE",
      trade_date: date,
      pre_close: 0,
      mode,
      source: "mock",
      available: false,
      points: [],
      missing_reason: "historical_minute_unavailable",
    };
  }
  const base = code === "000001" ? 11.11 : 22.22;
  const preClose = Number((base / 1.1).toFixed(2));
  const mid = Number(((preClose + base) / 2).toFixed(2));
  const points = [
    {
      time: "09:15",
      price: Number((preClose * 1.005).toFixed(2)),
      avg_price: 0,
      volume_lots: 0,
      amount_yuan: 0,
      phase: "open_auction",
    },
    {
      time: "09:26",
      price: Number((preClose * 1.01).toFixed(2)),
      avg_price: Number((preClose * 1.01).toFixed(2)),
      volume_lots: 420,
      amount_yuan: Math.round(420 * 100 * preClose * 1.01),
      phase: "open_auction",
    },
    {
      time: "09:30",
      price: Number((preClose * 1.01).toFixed(2)),
      avg_price: Number((preClose * 1.005).toFixed(2)),
      volume_lots: 1200,
      amount_yuan: Math.round(1200 * 100 * preClose * 1.01),
      phase: "continuous",
    },
    {
      time: "10:30",
      price: mid,
      avg_price: mid,
      volume_lots: 800,
      amount_yuan: Math.round(800 * 100 * mid),
      phase: "continuous",
    },
    {
      time: "14:00",
      price: base,
      avg_price: Number(((mid + base) / 2).toFixed(2)),
      volume_lots: 650,
      amount_yuan: Math.round(650 * 100 * base),
      phase: "continuous",
    },
    {
      time: "15:00",
      price: base,
      avg_price: Number(((mid + base) / 2).toFixed(2)),
      volume_lots: 300,
      amount_yuan: Math.round(300 * 100 * base),
      phase: "close_auction",
    },
  ];
  return {
    code,
    market: "sz",
    name: "MOCK_MINUTE",
    trade_date: date,
    pre_close: preClose,
    mode,
    source: "mock",
    available: true,
    points,
  };
}

function makeKlineResp(code, endDate, days, adjust, mode) {
  const bars = [];
  const basePrice = code === "000001" ? 11.0 : 22.0;
  const endMs = Date.parse(`${endDate}T00:00:00Z`);
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(endMs - i * 86400000);
    const tradeDate = d.toISOString().slice(0, 10);
    const step = days - i;
    const wave = Math.sin(step / 11) * 0.08 + step * 0.0004;
    const close = Number((basePrice * (1 + wave)).toFixed(2));
    const open = Number((close * (0.992 + ((i % 5) * 0.002))).toFixed(2));
    const high = Number((Math.max(open, close) * 1.015).toFixed(2));
    const low = Number((Math.min(open, close) * 0.985).toFixed(2));
    const volumeLots = 5000 + ((i * 137) % 9000);
    const amountYuan = Math.round(volumeLots * 100 * close);
    const pctChange = Number((((close - open) / open) * 100).toFixed(2));
    bars.push({
      trade_date: tradeDate,
      open,
      high,
      low,
      close,
      volume_lots: volumeLots,
      amount_yuan: amountYuan,
      pct_change: pctChange,
    });
  }
  return {
    code,
    market: "sz",
    name: "MOCK_KLINE",
    adjust,
    as_of_date: endDate,
    mode,
    source: "mock",
    bars,
  };
}

function makeOverview(date, mode, extras = {}) {
  const isReplay = mode === "replay";
  return {
    mode,
    trade_date: date,
    phase: isReplay ? "" : "afternoon",
    updated_at: `${EFF_DATE}T15:00:00+08:00`,
    indices: [
      {
        symbol: "sh000001",
        code: "sh000001",
        name: extras.indexName ?? (isReplay ? "HIST_INDEX" : "LIVE_IDX"),
        price: isReplay ? 3000.15 : 3333.21,
        pre_close: 3300,
        open: 3301,
        high: 3340,
        low: 3290,
        change: 33.21,
        pct_change: 1.11,
        amount_yuan: 456_000_000_000,
        quote_time: `${date} 15:00:00`,
      },
    ],
    total_stocks: 5000,
    up_count: 3000,
    down_count: 1800,
    flat_count: 200,
    limit_up_count: isReplay ? 42 : 66,
    limit_down_count: 3,
    broken_count: 8,
    blink_rate: 0.16,
    max_board_height: 4,
    prev_zt_avg_pct: 1.8,
    total_amount_yi: extras.amount ?? (isReplay ? 777.15 : 1234.5),
    sentiment_score: extras.score !== undefined ? extras.score : isReplay ? 48.5 : 66.6,
    distribution: isReplay
      ? []
      : [
          { label: "涨停", count: 66 },
          { label: "跌停", count: 3 },
        ],
    formula_version: "market.sentiment.v2",
    sentiment_stage: extras.stage ?? "ferment",
    sentiment_stage_label: extras.stageLabel ?? "发酵",
    sentiment_quality: extras.quality ?? "complete",
    sentiment_st_scope: "include_st",
    sentiment_components: {
      breadth_score: 60,
      limit_strength_score: 70,
      seal_success_score: 80,
      prev_zt_premium_score: 55,
    },
    sentiment_missing_reasons: extras.missingReasons ?? [],
    missing_fields: extras.missingFields ?? (isReplay ? ["distribution"] : []),
  };
}

function makeFocusList(date, mode, tag, price, pct) {
  const items = [
    makeFocusItem("000001", `${tag}_A`, price, pct, { date, tags: ["limit_up"] }),
    makeFocusItem("000002", `${tag}_B`, price, pct, { date, tags: ["broken"] }),
  ];
  return {
    mode,
    trade_date: date,
    count: items.length,
    items,
    missing_fields: mode === "replay" ? ["orderbook"] : [],
  };
}

// ---------------------------------------------------------------------------
// WebSocket framing helpers (RFC 6455, no external dependency)
// ---------------------------------------------------------------------------
function wsAccept(key) {
  return crypto
    .createHash("sha1")
    .update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11")
    .digest("base64");
}

function wsEncodeText(text) {
  const payload = Buffer.from(text, "utf8");
  const len = payload.length;
  let header;
  if (len < 126) {
    header = Buffer.from([0x81, len]);
  } else if (len <= 0xffff) {
    header = Buffer.alloc(4);
    header[0] = 0x81;
    header[1] = 126;
    header.writeUInt16BE(len, 2);
  } else {
    header = Buffer.alloc(10);
    header[0] = 0x81;
    header[1] = 127;
    header.writeBigUInt64BE(BigInt(len), 2);
  }
  return Buffer.concat([header, payload]);
}

function wsDecodeFrames(bufferState, chunk) {
  bufferState.buf = Buffer.concat([bufferState.buf, chunk]);
  const frames = [];
  while (bufferState.buf.length >= 2) {
    const b = bufferState.buf;
    const opcode = b[0] & 0x0f;
    const masked = (b[1] & 0x80) !== 0;
    let len = b[1] & 0x7f;
    let offset = 2;
    if (len === 126) {
      if (b.length < 4) break;
      len = b.readUInt16BE(2);
      offset = 4;
    } else if (len === 127) {
      if (b.length < 10) break;
      len = Number(b.readBigUInt64BE(2));
      offset = 10;
    }
    const maskLen = masked ? 4 : 0;
    if (b.length < offset + maskLen + len) break;
    const payload = Buffer.alloc(len);
    if (masked) {
      const mask = b.subarray(offset, offset + 4);
      const body = b.subarray(offset + 4, offset + 4 + len);
      for (let i = 0; i < len; i++) payload[i] = body[i] ^ mask[i % 4];
    } else {
      b.copy(payload, 0, offset, offset + len);
    }
    bufferState.buf = b.subarray(offset + maskLen + len);
    frames.push({ opcode, payload });
  }
  return frames;
}

// ---------------------------------------------------------------------------
// Mock server
// ---------------------------------------------------------------------------
const state = {
  boardReady: false,
  followedSeats: new Map(),
  delayLiveAFocus: true,
  liveAGate: createGate(),
  pendingLiveA: 0,
  releasedLiveA: false,
  replayGates: new Map(),
  pendingByDate: new Map(),
  replayRequestLog: [],
  liveFocusDetailCount: 0,
  wsLog: [],
  wsClients: new Set(),
  requestLog: [],
};

function createMockServer() {
  const ws = (channel, data) => {
    const text = JSON.stringify({
      channel,
      time: new Date().toISOString(),
      data,
    });
    const frame = wsEncodeText(text);
    for (const client of state.wsClients) {
      try {
        client.socket.write(frame);
      } catch {
        // ignore broken client
      }
    }
  };

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    const pathname = url.pathname;
    state.requestLog.push({ path: pathname, search: url.search });

    const sendJson = (obj, status = 200) => {
      if (res.writableEnded) return;
      const body = JSON.stringify(obj);
      res.writeHead(status, {
        "Content-Type": "application/json; charset=utf-8",
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
        "Cache-Control": "no-store",
      });
      res.end(body);
    };

    if (req.method === "OPTIONS") {
      res.writeHead(204, {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
      });
      res.end();
      return;
    }

    if (pathname === "/api/v1/seats/followed") {
      return sendJson({ items: [...state.followedSeats.values()] });
    }
    if (pathname.startsWith("/api/v1/seats/followed/")) {
      const seatId = decodeURIComponent(pathname.slice("/api/v1/seats/followed/".length));
      if (req.method === "DELETE") {
        state.followedSeats.delete(seatId);
        return sendJson({ status: "removed", seat_id: seatId });
      }
      if (req.method === "PUT") {
        let raw = "";
        for await (const chunk of req) raw += chunk;
        const parsed = raw ? JSON.parse(raw) : {};
        const now = new Date().toISOString();
        const prev = state.followedSeats.get(seatId);
        const item = {
          seat_id: seatId,
          seat_kind: parsed.seat_kind || (seatId.startsWith("hm:") ? "hot_money" : "dept"),
          seat_name: parsed.seat_name || prev?.seat_name || seatId,
          note: parsed.note ?? prev?.note ?? "",
          created_at: prev?.created_at || now,
          updated_at: now,
        };
        state.followedSeats.set(seatId, item);
        return sendJson({ status: "saved", item });
      }
    }

    const waitReplayGateIfAny = async (date) => {
      if (!date) return;
      state.replayRequestLog.push({ path: pathname, date, search: url.search });
      const gate = state.replayGates.get(date);
      if (!gate) return;
      state.pendingByDate.set(date, (state.pendingByDate.get(date) || 0) + 1);
      try {
        await gate.promise;
      } finally {
        addPending(date, -1);
      }
    };
    function addPending(date, delta) {
      state.pendingByDate.set(date, (state.pendingByDate.get(date) || 0) + delta);
    }

    if (pathname.startsWith("/api/v1/insights/")) {
      const kind = pathname.split("/").pop();
      const requested = url.searchParams.get("date") || EFF_DATE;
      const stock = { code: "000002", name: "DESK_STOCK", price: 11, pct: 3, amount: 100000 };
      const views = {
        dragon: {
          day: state.boardReady ? EFF_DATE : D1,
          boards: ["all", "org", "hot_money"],
          items: [
            {
              ...stock,
              days: 1,
              net: 52000000,
              buy: 88000000,
              sell: 36000000,
              org: 15000000,
              org_buy: 20000000,
              org_sell: 5000000,
              buyers: 1,
              sellers: 1,
              money: 31000000,
              themes: ["样本概念"],
              traders: ["宁波桑田路"],
              trader_details: [{ name: "宁波桑田路", net: 31000000 }],
              seats_ready: true,
              buy_seats: [
                { id: "T000029774", name: "开源证券股份有限公司西安西大街证券营业部", short_name: "开源证券西安西大街", net: 42000000, both: false },
                { id: "THS59", name: "机构专用", short_name: "机构专用", net: null, both: false },
              ],
              sell_seats: [
                { id: "T004759358", name: "中信证券股份有限公司上海分公司", short_name: "中信证券上海分公司", net: -18000000, both: false },
              ],
            },
          ],
        },
        seats: {
          day: state.boardReady ? EFF_DATE : D1,
          items: [
            {
              id: "T000029774",
              kind: "dept",
              name: "开源证券股份有限公司西安西大街证券营业部",
              short_name: "开源证券西安西大街",
              total_count: 1358,
              classic: { code: "000002", name: "DESK_STOCK", pattern: "5天5板" },
              today_count: 1,
              today_net: 42000000,
              recent_net: 120000000,
              win_rate: 62.5,
              avg_next_pct: 2.35,
              limit_up_rate: 70.0,
              next_samples: 8,
              peers: [{ id: "T004759358", name: "中信证券上海分公司", short_name: "中信证券上海分公司", count: 2 }],
              ops: [
                { day: state.boardReady ? EFF_DATE : D1, code: "000002", name: "DESK_STOCK", days: 1, net: 42000000, pct: 10.0, next_pct: null, limit_up: true },
                { day: D2, code: "000001", name: "LIVE_A", days: 1, net: 26000000, pct: 9.98, next_pct: 3.12, limit_up: true },
              ],
            },
            {
              id: "hm:宁波桑田路",
              kind: "hot_money",
              name: "宁波桑田路",
              short_name: "宁波桑田路",
              total_count: 300,
              classic: null,
              today_count: 1,
              today_net: 31000000,
              recent_net: 90000000,
              win_rate: 58.0,
              avg_next_pct: 1.9,
              limit_up_rate: 65.0,
              next_samples: 12,
              peers: [],
              ops: [
                { day: state.boardReady ? EFF_DATE : D1, code: "000002", name: "DESK_STOCK", days: 1, net: 31000000, pct: 10.0, next_pct: null, limit_up: true },
              ],
            },
          ],
        },
        auction: { day: requested, final: true, items: [stock], events: [
          { ...stock, label: "竞价抢筹", time: 1797816300000, type: "68713" }
        ] },
        pulse: { day: requested, items: [{ ...stock, up: true, broken: false }] },
        sectors: { day: requested, items: [{ id: "THS", name: "同题材样本", codes: ["000002"], kind: "cn_concept" }] }
      };
      return sendJson({trade_date: requested, views: requested === EFF_DATE ? [views[kind]] : [], dates: []});
    }

    if (pathname === "/health") {
      return sendJson({
        service: "StockAdvisor Data Hub (Go mock)",
        version: "0.2.0",
        status: "ok",
        trade_date: EFF_DATE,
        phase: "afternoon",
        uptime_sec: 120,
        mem_alloc_mb: 18.5,
        mem_sys_mb: 40.2,
        goroutines: 12,
        ws_clients: state.wsClients.size,
        hot_quotes_count: 2,
        focus_pool_count: 2,
        providers: [{ name: "mock", status: "ok", consecutive_errors: 0, last_latency_ms: 5 }],
      });
    }

    if (pathname === "/api/v1/market/overview") {
      const date = url.searchParams.get("date") || "";
      if (date && date !== EFF_DATE) {
        await waitReplayGateIfAny(date);
        if (date === D1) {
          return sendJson(
            makeOverview(D1, "replay", {
              indexName: "HIST_D1_INDEX",
              amount: 999.18,
              score: 0.0,
              stage: "freezing",
              stageLabel: "冰点",
            })
          );
        }
        return sendJson(
          makeOverview(D2, "replay", {
            indexName: "HIST_D2_INDEX",
            amount: 777.15,
            score: null,
            stage: "unavailable",
            stageLabel: "暂无数据",
            quality: "missing",
            missingReasons: ["breadth_score_missing"],
            missingFields: ["distribution", "sentiment"],
          })
        );
      }
      return sendJson(makeOverview(EFF_DATE, "live", { indexName: "LIVE_IDX", amount: 1234.5, score: 66.6 }));
    }

    if (pathname === "/api/v1/market/quote/000001" || pathname.startsWith("/api/v1/market/quote/")) {
      const code = pathname.split("/").pop();
      const date = url.searchParams.get("date") || "";
      if (date && date !== EFF_DATE) {
        return sendJson({
          trade_date: date,
          code,
          open: 6.0,
          high: 6.18,
          low: 5.9,
          close: 6.18,
          volume_shares: 100000,
          amount_yuan: 618000,
        });
      }
      return sendJson(makeQuote(code, "LIVE_QUOTE", 22.22, 4.44));
    }

    const minuteMatch = pathname.match(/^\/api\/v1\/market\/minute\/([^/]+)$/);
    if (minuteMatch) {
      const code = decodeURIComponent(minuteMatch[1]);
      const date = url.searchParams.get("date") || "";
      if (date && date !== EFF_DATE) {
        return sendJson(makeMinuteResp(code, date, "replay", false));
      }
      return sendJson(makeMinuteResp(code, EFF_DATE, "live", true));
    }

    const klineMatch = pathname.match(/^\/api\/v1\/market\/kline\/([^/]+)$/);
    if (klineMatch) {
      const code = decodeURIComponent(klineMatch[1]);
      const date = url.searchParams.get("date") || "";
      const days = Math.max(
        1,
        Math.min(640, Number(url.searchParams.get("days") || "320") || 320)
      );
      const adjust = url.searchParams.get("adjust") || "qfq";
      const isReplay = Boolean(date && date !== EFF_DATE);
      return sendJson(
        makeKlineResp(
          code,
          isReplay ? date : EFF_DATE,
          days,
          adjust,
          isReplay ? "replay" : "live"
        )
      );
    }

    if (pathname === "/api/v1/focus") {
      const date = url.searchParams.get("date") || "";
      if (date && date !== EFF_DATE) {
        await waitReplayGateIfAny(date);
        if (date === D1) {
          return sendJson(makeFocusList(D1, "replay", "D1", 6.18, 9.9));
        }
        return sendJson(makeFocusList(D2, "replay", "D2", 5.15, 8.8));
      }
      return sendJson(makeFocusList(EFF_DATE, "live", "LIVE", 22.22, 4.44));
    }

    const focusDetailMatch = pathname.match(/^\/api\/v1\/focus\/([^/]+)$/);
    if (focusDetailMatch) {
      const code = decodeURIComponent(focusDetailMatch[1]);
      const date = url.searchParams.get("date") || "";
      if (date && date !== EFF_DATE) {
        await waitReplayGateIfAny(date);
        if (date === D1) {
          return sendJson(makeReplayDetail(D1, code, "D1", "09:45:00", 6.18));
        }
        return sendJson(makeReplayDetail(D2, code, "D2", "09:30:15", 5.15));
      }
      // Live mode
      if (code === "000001" && state.delayLiveAFocus) {
        state.pendingLiveA += 1;
        try {
          await state.liveAGate.promise;
        } finally {
          state.pendingLiveA -= 1;
        }
        if (!res.writableEnded) {
          state.releasedLiveA = true;
          return sendJson(makeLiveDetail("000001", "LIVE_A", 11.11, 10.0, "09:11:11", 11.11));
        }
        return;
      }
      if (code === "000001") {
        return sendJson(makeLiveDetail("000001", "LIVE_A", 11.11, 10.0, "09:11:11", 11.11));
      }
      state.liveFocusDetailCount += 1;
      return sendJson(makeLiveDetail("000002", "LIVE_B", 22.22, 4.44, "10:22:33", 22.22));
    }

    if (pathname === "/api/v1/sentiment/intraday") {
      const date = url.searchParams.get("date") || "";
      if (date && date !== EFF_DATE) {
        await waitReplayGateIfAny(date);
        if (date === D1) {
          return sendJson({
            mode: "replay",
            trade_date: D1,
            formula_version: "market.sentiment.v2",
            missing_fields: [],
            points: [
              {
                trade_date: D1,
                time_label: "09:31",
                up_count: 2000,
                down_count: 1500,
                limit_up_count: 20,
                limit_down_count: 1,
                broken_count: 3,
                blink_rate: 0.13,
                max_board_height: 3,
                prev_zt_avg_pct: 1.5,
                total_amount_yi: 300,
                sentiment_score: 61.8,
                formula_version: "market.sentiment.v2",
                sentiment_stage: "ferment",
                sentiment_stage_label: "发酵",
                sentiment_quality: "complete",
                sentiment_st_scope: "include_st",
              },
            ],
          });
        }
        return sendJson({
          mode: "replay",
          trade_date: D2,
          formula_version: "market.sentiment.v2",
          missing_fields: ["intraday_sentiment"],
          points: [],
        });
      }
      return sendJson({
        mode: "live",
        trade_date: EFF_DATE,
        formula_version: "market.sentiment.v2",
        points: [
          {
            trade_date: EFF_DATE,
            time_label: "09:30",
            up_count: 3000,
            down_count: 1800,
            limit_up_count: 66,
            limit_down_count: 3,
            broken_count: 8,
            blink_rate: 0.16,
            max_board_height: 4,
            prev_zt_avg_pct: 1.8,
            total_amount_yi: 1234.5,
            sentiment_score: 66.6,
            formula_version: "market.sentiment.v2",
            sentiment_stage: "ferment",
            sentiment_stage_label: "发酵",
            sentiment_quality: "complete",
            sentiment_st_scope: "include_st",
          },
        ],
      });
    }

    if (pathname === "/api/v1/sentiment/history") {
      return sendJson({
        mode: "replay",
        days: 10,
        end_date: url.searchParams.get("end_date") || "",
        formula_version: "market.sentiment.v2",
        points: [
          {
            trade_date: D2,
            time_label: D2,
            up_count: 2000,
            down_count: 1700,
            limit_up_count: 30,
            limit_down_count: 4,
            broken_count: 10,
            blink_rate: 0.25,
            max_board_height: 3,
            prev_zt_avg_pct: 0.8,
            total_amount_yi: 700,
            sentiment_score: 38.5,
            formula_version: "market.sentiment.v2",
            sentiment_stage: "repair",
            sentiment_stage_label: "修复",
            sentiment_quality: "complete",
            sentiment_st_scope: "include_st",
          },
          {
            trade_date: D1,
            time_label: D1,
            up_count: 2200,
            down_count: 1500,
            limit_up_count: 42,
            limit_down_count: 3,
            broken_count: 8,
            blink_rate: 0.16,
            max_board_height: 4,
            prev_zt_avg_pct: 1.8,
            total_amount_yi: 999,
            sentiment_score: 0.0,
            formula_version: "market.sentiment.v2",
            sentiment_stage: "freezing",
            sentiment_stage_label: "冰点",
            sentiment_quality: "complete",
            sentiment_st_scope: "include_st",
          },
        ],
      });
    }

    if (pathname === "/api/v1/sectors") {
      return sendJson({
        mode: url.searchParams.get("date") ? "replay" : "live",
        trade_date: url.searchParams.get("date") || EFF_DATE,
        kind: url.searchParams.get("kind") || "concept",
        items: [],
      });
    }
    if (/^\/api\/v1\/sectors\/[^/]+\/stocks$/.test(pathname)) {
      return sendJson({
        mode: url.searchParams.get("date") ? "replay" : "live",
        trade_date: url.searchParams.get("date") || EFF_DATE,
        sector_code: pathname.split("/")[4] || "BK",
        stock_codes: [],
        quotes: [],
        daily_bars: [],
        missing_fields: [],
      });
    }
    if (pathname.startsWith("/api/v1/pools/")) {
      return sendJson({
        trade_date: url.searchParams.get("date") || EFF_DATE,
        pool_type: pathname.split("/").pop(),
        count: 0,
        items: [],
      });
    }
    if (pathname === "/api/v1/alerts") {
      return sendJson({ count: 0, items: [] });
    }
    if (pathname === "/api/v1/watchlist" && req.method === "GET") {
      return sendJson({ codes: [] });
    }
    if (pathname === "/api/v1/worker/status") {
      return sendJson({ running: false, last_status: "idle" });
    }
    if (pathname === "/api/v1/recommendations/dates") {
      return sendJson([D1, D2]);
    }
    if (pathname === "/api/v1/recommendations/today") {
      return sendJson({
        trade_date: D1,
        recommendations: [
          {
            trade_date: D1,
            stock_code: "000001",
            stock_name: "LIVE_STOCK_A",
            reason: "换手充分，封板稳健",
            risk: "注意板块分歧",
            model_prob: 0.782,
            rank: 1,
          },
        ],
      });
    }
    if (pathname === "/api/v1/predictions/top") {
      return sendJson({
        trade_date: D1,
        top_predictions: [
          {
            trade_date: D1,
            rank: 1,
            stock_code: "000001",
            stock_name: "LIVE_STOCK_A",
            limit_up_prob: 0.782,
            model_version: "20261218",
          },
        ],
      });
    }
    if (pathname === "/api/v1/tracking/performance") {
      return sendJson({
        total: 2,
        evaluated: 2,
        hits: 1,
        hit_rate: 0.5,
        avg_max_return: 8.0,
        avg_close_return: 4.5,
        buyable_count: 1,
        unbuyable_count: 1,
        avg_open_max_return: 6.0,
        avg_open_close_return: 3.2,
        start_date: D2,
        end_date: D1,
        details: [
          {
            rec_date: D1,
            track_date: EFF_DATE,
            stock_code: "000001",
            stock_name: "LIVE_STOCK_A",
            open_price: 10.0,
            high_price: 10.6,
            close_price: 10.32,
            low_price: 9.9,
            max_return: 6.0,
            close_return: 3.2,
            open_max_return: 6.0,
            open_close_return: 3.2,
            is_buyable: 1,
            buyability_reason: "buyable",
            is_hit: 0,
            rec_rank: 1,
          },
          {
            rec_date: D2,
            track_date: D1,
            stock_code: "000002",
            stock_name: "LIVE_STOCK_B",
            open_price: 11.0,
            high_price: 11.0,
            close_price: 11.0,
            low_price: 11.0,
            max_return: 10.0,
            close_return: 10.0,
            open_max_return: null,
            open_close_return: null,
            is_buyable: 0,
            buyability_reason: "t1_one_word_limit_up",
            is_hit: 1,
            rec_rank: 1,
          },
        ],
      });
    }
    if (pathname === "/api/v1/backtest/summary") {
      const bps = Number(url.searchParams.get("cost_bps") || "0");
      const fee = bps / 100;
      const llmCum = Number((5.2 - fee * 3).toFixed(2));
      const mCum = Number((2.8 - fee * 3).toFixed(2));
      const diffCum = Number((llmCum - mCum).toFixed(2));
      return sendJson({
        start_date: "2026-12-08",
        end_date: D1,
        cost_bps: bps,
        total_days: 3,
        strategies: [
          {
            strategy: "llm",
            label: "LLM 精选",
            trading_days: 3,
            active_days: 3,
            cash_days: 0,
            total_picks: 6,
            buyable_picks: 5,
            unbuyable_picks: 1,
            hit_count: 2,
            evaluated_hit_count: 6,
            hit_rate: 0.3333,
            final_nav: Number((1 + llmCum / 100).toFixed(4)),
            cumulative_return_pct: llmCum,
            max_drawdown_pct: Number((-1.8 - fee).toFixed(2)),
            win_rate: 0.6667,
            profit_loss_ratio: 1.85,
            avg_daily_return_pct: Number((llmCum / 3).toFixed(2)),
            excess_vs_limit_up_pct: Number((llmCum - 1.4).toFixed(2)),
            excess_vs_csi300_pct: Number((llmCum - 0.6).toFixed(2)),
          },
          {
            strategy: "model_top3_filtered",
            label: "纯模型 Top-3 (可买过滤)",
            trading_days: 3,
            active_days: 3,
            cash_days: 0,
            total_picks: 9,
            buyable_picks: 8,
            unbuyable_picks: 1,
            hit_count: 2,
            evaluated_hit_count: 9,
            hit_rate: 0.2222,
            final_nav: Number((1 + mCum / 100).toFixed(4)),
            cumulative_return_pct: mCum,
            max_drawdown_pct: -2.4,
            win_rate: 0.6667,
            profit_loss_ratio: 1.35,
            avg_daily_return_pct: Number((mCum / 3).toFixed(2)),
            excess_vs_limit_up_pct: Number((mCum - 1.4).toFixed(2)),
            excess_vs_csi300_pct: Number((mCum - 0.6).toFixed(2)),
          },
          {
            strategy: "benchmark_limit_up",
            label: "全买涨停池基准",
            trading_days: 3,
            active_days: 3,
            cash_days: 0,
            total_picks: 90,
            buyable_picks: 75,
            unbuyable_picks: 15,
            hit_count: 20,
            evaluated_hit_count: 90,
            hit_rate: 0.2222,
            final_nav: 1.014,
            cumulative_return_pct: 1.4,
            max_drawdown_pct: -1.5,
            win_rate: 0.6667,
            profit_loss_ratio: 1.1,
            avg_daily_return_pct: 0.46,
            excess_vs_limit_up_pct: null,
            excess_vs_csi300_pct: 0.8,
          },
          {
            strategy: "benchmark_csi300",
            label: "沪深 300 基准",
            trading_days: 3,
            active_days: 3,
            cash_days: 0,
            total_picks: 3,
            buyable_picks: 3,
            unbuyable_picks: 0,
            hit_count: 0,
            evaluated_hit_count: 0,
            hit_rate: null,
            final_nav: 1.006,
            cumulative_return_pct: 0.6,
            max_drawdown_pct: -0.7,
            win_rate: 0.6667,
            profit_loss_ratio: 1.2,
            avg_daily_return_pct: 0.2,
            excess_vs_limit_up_pct: -0.8,
            excess_vs_csi300_pct: null,
          },
        ],
        ab_comparison: {
          llm_vs_model_top3_filtered: {
            baseline_strategy: "model_top3_filtered",
            overlap_days: 3,
            llm_cumulative_return_pct: llmCum,
            baseline_cumulative_return_pct: mCum,
            cumulative_return_diff_pct: diffCum,
            avg_daily_return_diff_pct: 0.8,
            win_rate_diff: 0.0,
            hit_rate_diff: 0.1111,
            max_drawdown_diff_pct: 0.6,
          },
          llm_vs_model_top3_raw: {
            baseline_strategy: "model_top3_raw",
            overlap_days: 3,
            llm_cumulative_return_pct: llmCum,
            baseline_cumulative_return_pct: Number((mCum - 0.5).toFixed(2)),
            cumulative_return_diff_pct: Number((diffCum + 0.5).toFixed(2)),
            avg_daily_return_diff_pct: 0.96,
            win_rate_diff: 0.0,
            hit_rate_diff: 0.1111,
            max_drawdown_diff_pct: 0.9,
          },
        },
        points: [
          {
            rec_date: "2026-12-08",
            track_date: "2026-12-09",
            llm_nav: Number((1.03 - fee / 100).toFixed(4)),
            llm_return: Number((3.0 - fee).toFixed(2)),
            llm_buyable: 2,
            llm_unbuyable: 0,
            model_top3_nav: 1.015,
            model_top3_return: 1.5,
            model_top3_buyable: 3,
            model_top3_raw_nav: 1.01,
            model_top3_raw_return: 1.0,
            limit_up_nav: 1.01,
            limit_up_return: 1.0,
            csi300_nav: 1.004,
            csi300_return: 0.4,
          },
          {
            rec_date: D2,
            track_date: D1,
            llm_nav: Number((1.011 - (fee * 2) / 100).toFixed(4)),
            llm_return: Number((-1.8 - fee).toFixed(2)),
            llm_buyable: 2,
            llm_unbuyable: 0,
            model_top3_nav: 0.992,
            model_top3_return: -2.26,
            model_top3_buyable: 2,
            model_top3_raw_nav: 0.988,
            model_top3_raw_return: -2.17,
            limit_up_nav: 0.996,
            limit_up_return: -1.38,
            csi300_nav: 0.998,
            csi300_return: -0.6,
          },
          {
            rec_date: D1,
            track_date: EFF_DATE,
            llm_nav: Number((1 + llmCum / 100).toFixed(4)),
            llm_return: Number((4.0 - fee).toFixed(2)),
            llm_buyable: 1,
            llm_unbuyable: 1,
            model_top3_nav: Number((1 + mCum / 100).toFixed(4)),
            model_top3_return: 3.62,
            model_top3_buyable: 3,
            model_top3_raw_nav: Number((1 + (mCum - 0.5) / 100).toFixed(4)),
            model_top3_raw_return: 3.54,
            limit_up_nav: 1.014,
            limit_up_return: 1.8,
            csi300_nav: 1.006,
            csi300_return: 0.8,
          },
        ],
      });
    }

    // Static client assets / SPA fallback
    let rel = decodeURIComponent(pathname);
    if (rel === "/") rel = "/index.html";
    let filePath = path.resolve(DIST_DIR, "." + rel);
    if (!filePath.startsWith(DIST_DIR)) {
      res.writeHead(403);
      res.end("forbidden");
      return;
    }
    if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) {
      filePath = path.join(DIST_DIR, "index.html");
    }
    const ext = path.extname(filePath).toLowerCase();
    const mime =
      ext === ".html"
        ? "text/html; charset=utf-8"
        : ext === ".js"
        ? "text/javascript; charset=utf-8"
        : ext === ".css"
        ? "text/css; charset=utf-8"
        : ext === ".svg"
        ? "image/svg+xml"
        : "application/octet-stream";
    res.writeHead(200, { "Content-Type": mime, "Cache-Control": "no-store" });
    fs.createReadStream(filePath).pipe(res);
  });

  server.on("upgrade", (req, socket) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    if (url.pathname !== "/ws/v1/stream") {
      socket.destroy();
      return;
    }
    const key = req.headers["sec-websocket-key"];
    if (!key) {
      socket.destroy();
      return;
    }
    const accept = wsAccept(String(key));
    socket.write(
      "HTTP/1.1 101 Switching Protocols\r\n" +
        "Upgrade: websocket\r\n" +
        "Connection: Upgrade\r\n" +
        `Sec-WebSocket-Accept: ${accept}\r\n\r\n`
    );
    const client = {
      socket,
      channels: new Set(["market_overview", "sentiment", "alerts"]),
      bufferState: { buf: Buffer.alloc(0) },
    };
    state.wsClients.add(client);
    socket.on("data", (chunk) => {
      const frames = wsDecodeFrames(client.bufferState, chunk);
      for (const frame of frames) {
        if (frame.opcode === 0x8) {
          socket.end();
          return;
        }
        if (frame.opcode === 0x9) {
          // Ping -> Pong
          const pong = Buffer.from([0x8a, frame.payload.length, ...frame.payload]);
          try {
            socket.write(pong);
          } catch {}
          continue;
        }
        if (frame.opcode === 0x1) {
          try {
            const cmd = JSON.parse(frame.payload.toString("utf8"));
            if (cmd && Array.isArray(cmd.channels)) {
              for (const ch of cmd.channels) {
                if (cmd.action === "subscribe") client.channels.add(ch);
                else if (cmd.action === "unsubscribe") client.channels.delete(ch);
                state.wsLog.push({
                  action: cmd.action,
                  channel: ch,
                  ts: Date.now(),
                });
              }
            }
          } catch {
            // ignore malformed client command
          }
        }
      }
    });
    socket.on("close", () => {
      state.wsClients.delete(client);
    });
    socket.on("error", () => {
      state.wsClients.delete(client);
    });
  });

  return {
    server,
    ws,
    async listen() {
      await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
      return server.address().port;
    },
    close() {
      for (const c of state.wsClients) {
        try {
          c.socket.destroy();
        } catch {}
      }
      state.wsClients.clear();
      return new Promise((resolve) => server.close(resolve));
    },
  };
}

// ---------------------------------------------------------------------------
// Minimal CDP client
// ---------------------------------------------------------------------------
class CdpClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = new Map();
    this.ws.addEventListener("message", (ev) => {
      let msg;
      try {
        msg = JSON.parse(String(ev.data));
      } catch {
        return;
      }
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`CDP error: ${JSON.stringify(msg.error)}`));
        else resolve(msg.result);
      } else if (msg.method) {
        const list = this.listeners.get(msg.method) || [];
        for (const fn of list) fn(msg.params);
      }
    });
  }
  async open() {
    if (this.ws.readyState === WebSocket.OPEN) return;
    await new Promise((resolve, reject) => {
      const t = setTimeout(() => reject(new Error("CDP websocket open timeout")), 8000);
      this.ws.addEventListener(
        "open",
        () => {
          clearTimeout(t);
          resolve();
        },
        { once: true }
      );
      this.ws.addEventListener(
        "error",
        (e) => {
          clearTimeout(t);
          reject(new Error(`CDP websocket error: ${e?.message || "error"}`));
        },
        { once: true }
      );
    });
  }
  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
      setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error(`CDP timeout: ${method}`));
        }
      }, 15000);
    });
  }
  close() {
    try {
      this.ws.close();
    } catch {}
  }
}

async function getFreePort() {
  return new Promise((resolve, reject) => {
    const s = net.createServer();
    s.once("error", reject);
    s.listen(0, "127.0.0.1", () => {
      const port = s.address().port;
      s.close(() => resolve(port));
    });
  });
}

async function waitUntil(desc, fn, timeoutMs = 10000, intervalMs = 60) {
  const start = Date.now();
  let lastErr;
  while (Date.now() - start < timeoutMs) {
    try {
      const v = await fn();
      if (v) return v;
    } catch (err) {
      lastErr = err;
    }
    await sleep(intervalMs);
  }
  throw new Error(`TIMEOUT waiting for ${desc}${lastErr ? `: ${lastErr.message}` : ""}`);
}

async function main() {
  if (!fs.existsSync(path.join(DIST_DIR, "index.html"))) {
    throw new Error(`Built client dist not found at ${DIST_DIR}. Run vite build first.`);
  }
  const mock = createMockServer();
  const port = await mock.listen();
  const origin = `http://127.0.0.1:${port}`;
  const cdpPort = await getFreePort();
  const userDir = fs.mkdtempSync(path.join(os.tmpdir(), "stockadvisor-verify-"));
  const chrome = spawn(
    CHROME_PATH,
    [
      "--headless=new",
      "--disable-gpu",
      "--no-sandbox",
      "--no-first-run",
      "--no-default-browser-check",
      "--disable-background-networking",
      "--disable-extensions",
      "--disable-sync",
      "--disable-features=Translate,BackForwardCache",
      "--window-size=1440,1000",
      `--remote-debugging-port=${cdpPort}`,
      `--user-data-dir=${userDir}`,
      "about:blank",
    ],
    { stdio: "ignore" }
  );

  let cdp = null;
  const results = [];
  const pass = (id, detail) => {
    results.push({ id, ok: true, detail });
    console.log(`PASS ${id}: ${detail}`);
  };

  try {
    await waitUntil(
      "Chrome DevTools endpoint",
      async () => {
        const r = await fetch(`http://127.0.0.1:${cdpPort}/json/version`);
        return r.ok;
      },
      12000,
      120
    );

    let target;
    const newResp = await fetch(`http://127.0.0.1:${cdpPort}/json/new?about:blank`, {
      method: "PUT",
    });
    if (newResp.ok) {
      target = await newResp.json();
    } else {
      const listResp = await fetch(`http://127.0.0.1:${cdpPort}/json/list`);
      const list = await listResp.json();
      target = list.find((t) => t.type === "page");
    }
    if (!target || !target.webSocketDebuggerUrl) throw new Error("No Chrome page target found");

    cdp = new CdpClient(target.webSocketDebuggerUrl);
    await cdp.open();
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");
    const consoleErrors = [];
    cdp.listeners.set("Runtime.exceptionThrown", [
      (params) => {
        const d = params?.exceptionDetails;
        consoleErrors.push(
          `exception: ${d?.text || d?.exception?.description || "unknown"}`
        );
      },
    ]);
    cdp.listeners.set("Log.entryAdded", [
      (params) => {
        const e = params?.entry;
        if (e && e.level === "error") consoleErrors.push(`console: ${e.text}`);
      },
    ]);
    await cdp.send("Log.enable");
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: 1440,
      height: 1000,
      deviceScaleFactor: 1,
      mobile: false,
    });

    const settings = {
      activeProfile: "local",
      profiles: {
        local: { label: "mock", url: origin },
        remote: { label: "remote", url: origin },
      },
      theme: "dark",
      alertsRailOpen: false,
      notifyBrokenLimit: false,
      notifyLargeSweep: false,
      notifyWorkerDone: false,
      traySummaryEnabled: false,
    };
    const inject = `
      try {
        localStorage.setItem('stockadvisor.desktop.settings.v1', ${JSON.stringify(
          JSON.stringify(settings)
        )});
        sessionStorage.setItem('sa.dev.token.local', ${JSON.stringify(TOKEN)});
      } catch (e) {}
    `;
    await cdp.send("Page.addScriptToEvaluateOnNewDocument", { source: inject });

    const evaluate = async (expression) => {
      const res = await cdp.send("Runtime.evaluate", {
        expression,
        returnByValue: true,
        awaitPromise: true,
        userGesture: true,
      });
      if (res.exceptionDetails) {
        throw new Error(
          `JS exception: ${res.exceptionDetails.text || JSON.stringify(res.exceptionDetails)}`
        );
      }
      return res.result ? res.result.value : undefined;
    };

    const bodyText = async () => {
      const t = await evaluate("document.body ? document.body.innerText : ''");
      return String(t || "");
    };
    const waitExpr = async (desc, expr, timeout = 10000) => {
      await waitUntil(
        desc,
        async () => {
          try {
            return Boolean(await evaluate(expr));
          } catch {
            return false;
          }
        },
        timeout,
        70
      );
    };
    const clickButtonByText = async (text) => {
      const ok = await evaluate(`(() => {
        const btn = [...document.querySelectorAll('button')].find((b) => (b.innerText || '').includes(${JSON.stringify(
          text
        )}));
        if (!btn) return false;
        btn.click();
        return true;
      })()`);
      if (!ok) throw new Error(`button not found: ${text}`);
    };
    const clickFocusRow = async (matcher) => {
      const ok = await evaluate(`(() => {
        const row = [...document.querySelectorAll('.focus-row')].find((r) => (r.innerText || '').includes(${JSON.stringify(
          matcher
        )}));
        if (!row) return false;
        row.click();
        return true;
      })()`);
      if (!ok) throw new Error(`focus row not found: ${matcher}`);
    };
    const setDateInput = async (value) => {
      const ok = await evaluate(`(() => {
        const input = document.querySelector('.top-date-input');
        if (!input) return false;
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
        setter.call(input, ${JSON.stringify(value)});
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
        return true;
      })()`);
      if (!ok) throw new Error("date input not found");
    };
    const inputValue = async () =>
      String(await evaluate("document.querySelector('.top-date-input')?.value || ''"));

    await cdp.send("Page.navigate", { url: `${origin}/` });
    await waitExpr(
      "initial app shell and live date loaded",
      `document.querySelector('.top-date-input') && document.querySelector('.top-date-input').value === ${JSON.stringify(
        EFF_DATE
      )} && document.querySelector('.brand-text')?.textContent === 'StockAdvisor'`,
      12000
    );
    // Dismiss any potential error banners? Not needed for mock.
    await waitUntil("mock WS connected", () => state.wsClients.size > 0, 8000, 80);
    await clickButtonByText("焦点");
    await waitExpr(
      "live focus list rendered",
      `document.querySelectorAll('.focus-row').length >= 2 && document.body.innerText.includes('LIVE_A')`
    );

    // ---------------------------------------------------------------------
    await clickButtonByText("炸板");
    await waitExpr("retained touches shown without a live board height", `document.querySelectorAll('.focus-row').length === 1 &&
      ['LIVE_B', '涨停 12/17', '炸板 12/18'].every(x => document.querySelector('.focus-row').innerText.includes(x))`);
    await clickButtonByText("涨停");
    await waitExpr("both live and retained limit ups", "document.querySelectorAll('.focus-row').length === 2");
    await clickButtonByText("累涨");
    await waitExpr("gain filter and overlapping hits", `document.querySelectorAll('.focus-row').length === 1 &&
      ['涨停 · 2板', '5日累涨≥20%', '10日累涨≥30%'].every(x => document.querySelector('.focus-row').innerText.includes(x)) &&
      document.querySelector('.focus-header-strip')?.innerText.includes('留池至 2027-01-05')`);
    await clickButtonByText("全部");
    await waitExpr("reset gain filter", "document.querySelectorAll('.focus-row').length >= 2");
    // Scenario 1: select A -> quickly select B while A response delayed.
    // ---------------------------------------------------------------------
    console.log("---- Scenario 1: live stock A -> B with delayed A response ----");
    await clickFocusRow("LIVE_A");
    await waitUntil("live focus A request in flight", () => state.pendingLiveA > 0, 6000, 50);
    await clickFocusRow("LIVE_B");
    await waitExpr(
      "live focus B detail rendered",
      `document.body.innerText.includes('10:22:33') && document.body.innerText.includes('22.22')`
    );
    // Release A's late response after B has rendered.
    state.liveAGate.release();
    await waitUntil("late A response processed", () => state.releasedLiveA === true, 5000, 50);
    await sleep(250);
    const s1Body = await bodyText();
    assert(s1Body.includes("10:22:33"), "scenario1: B live tick time missing");
    assert(s1Body.includes("22.22"), "scenario1: B live price missing");
    await waitExpr("B header shows historical triggers", `['涨停 12/17','炸板 12/18'].every(x => document.querySelector('.focus-header-strip').innerText.includes(x))`);
    assert(s1Body.includes("LIVE_B"), "scenario1: B header name missing");
    assert(!s1Body.includes("09:11:11"), "scenario1: late A tick leaked into B DOM");
    assert(!s1Body.includes("11.11"), "scenario1: late A price leaked into B DOM");
    pass(
      "R2-1",
      "live A->B race: delayed A response discarded, DOM shows only stock B (22.22 / 10:22:33)"
    );

    // ---------------------------------------------------------------------
    // Scenario 2: live WS frames -> switch to Replay D1 -> push live WS
    // market_overview + focus frame with different live price.
    // ---------------------------------------------------------------------
    console.log("---- Scenario 2: live -> replay D1 with late live WS frames ----");
    const wsLogBeforeS2 = state.wsLog.length;
    await setDateInput(D1);
    await waitExpr(
      "replay D1 focus archive and overview rendered",
      `document.querySelector('.top-date-input')?.value === ${JSON.stringify(
        D1
      )} && document.body.innerText.includes('09:45:00') && document.body.innerText.includes('6.18') && document.body.innerText.includes('复盘 ${D1}') && document.body.innerText.includes('HIST_D1_INDEX')`
    );
    await waitUntil(
      "focus WS unsubscribed in replay mode",
      () =>
        state.wsLog
          .slice(wsLogBeforeS2)
          .some((e) => e.action === "unsubscribe" && e.channel === "focus:000002"),
      5000,
      50
    );
    const s2Before = await bodyText();
    assert(s2Before.includes("HIST_D1_INDEX"), "scenario2: replay D1 overview index missing");
    assert(
      Boolean(await evaluate(`Boolean(document.querySelector('[data-testid="orderbook-unavailable"]'))`)),
      "scenario2: replay D1 should show unavailable orderbook panel"
    );
    // Push live WS frames after entering replay.
    const liveOverviewWs = makeOverview(EFF_DATE, "live", {
      indexName: "LIVE_WS_INDEX",
      amount: 8888.88,
      score: 99.9,
    });
    const liveFocusWsA = makeLiveDetail("000001", "LIVE_WS_FOCUS_A", 77.77, 9.99, "14:59:59", 77.77);
    const liveFocusWsB = makeLiveDetail("000002", "LIVE_WS_FOCUS_B", 79.99, 9.99, "14:58:58", 79.99);
    mock.ws("market_overview", liveOverviewWs);
    mock.ws("focus:000001", liveFocusWsA);
    mock.ws("focus:000002", liveFocusWsB);
    await sleep(300);
    const s2After = await bodyText();
    assert(await inputValue() === D1, "scenario2: date input changed away from D1");
    assert(s2After.includes("09:45:00") && s2After.includes("6.18"), "scenario2: D1 archive tick lost after WS frames");
    assert(s2After.includes("复盘 " + D1), "scenario2: replay title lost");
    assert(!s2After.includes("LIVE_WS_FOCUS_A"), "scenario2: live WS focus A leaked into replay");
    assert(!s2After.includes("LIVE_WS_FOCUS_B"), "scenario2: live WS focus B leaked into replay");
    assert(!s2After.includes("77.77") && !s2After.includes("79.99"), "scenario2: live WS price leaked into replay");
    assert(!s2After.includes("LIVE_WS_INDEX"), "scenario2: live WS overview leaked into replay");
    assert(!s2After.includes("88.88"), "scenario2: live WS overview amount leaked");
    pass(
      "R2-2",
      "live->replay D1: WS market_overview/focus frames stayed in live slots; DOM kept D1 archive (6.18 / 09:45:00)"
    );

    // ---------------------------------------------------------------------
    // Scenario 3: replay D1 -> D2 while D1 requests are still in flight,
    // then release D1 late responses.
    // ---------------------------------------------------------------------
    console.log("---- Scenario 3: replay D1 -> D2 while D1 still in flight ----");
    await clickButtonByText("回实时");
    await waitExpr(
      "returned to live mode",
      `document.querySelector('.top-date-input')?.value === ${JSON.stringify(EFF_DATE)} && Boolean(document.querySelector('.book-section'))`
    );
    const d1Gate = createGate();
    state.replayGates.set(D1, d1Gate);
    const replayLogBefore = state.replayRequestLog.length;
    await setDateInput(D1);
    await waitUntil(
      "replay D1 requests pending",
      () =>
        state.replayRequestLog
          .slice(replayLogBefore)
          .some((r) => r.date === D1) && (state.pendingByDate.get(D1) || 0) >= 1,
      6000,
      50
    );
    await setDateInput(D2);
    await waitExpr(
      "replay D2 archive rendered",
      `document.querySelector('.top-date-input')?.value === ${JSON.stringify(
        D2
      )} && document.body.innerText.includes('09:30:15') && document.body.innerText.includes('5.15')`
    );
    // Release the late D1 responses now.
    d1Gate.release();
    state.replayGates.delete(D1);
    await sleep(350);
    const s3Body = await bodyText();
    assert(await inputValue() === D2, "scenario3: date input is not D2");
    assert(s3Body.includes("09:30:15") && s3Body.includes("5.15"), "scenario3: D2 archive data lost");
    assert(!s3Body.includes("09:45:00"), "scenario3: late D1 tick time leaked into D2");
    assert(!s3Body.includes("6.18"), "scenario3: late D1 price leaked into D2");
    assert(!s3Body.includes("D1_ARCHIVE"), "scenario3: late D1 archive name leaked into D2");
    assert(s3Body.includes("D2_ARCHIVE"), "scenario3: D2 archive name missing");
    pass(
      "R2-3",
      "replay D1->D2: late D1 responses discarded; DOM shows only D2 (5.15 / 09:30:15)"
    );

    // ---------------------------------------------------------------------
    // Scenario 4: replay date with archived ticks + orderbook_available=false
    // ---------------------------------------------------------------------
    console.log("---- Scenario 4: replay archived ticks + unavailable orderbook ----");
    const tickRowCount = await evaluate(
      "document.querySelectorAll('.tick-list .tick-row').length"
    );
    const obText = await evaluate(
      "document.querySelector('[data-testid=\"orderbook-unavailable\"]')?.innerText || ''"
    );
    const bookSectionCount = await evaluate("document.querySelectorAll('.book-section').length");
    const s4Body = await bodyText();
    assert(Number(tickRowCount) >= 2, `scenario4: expected archived tick rows, got ${tickRowCount}`);
    assert(
      String(obText).includes("历史复盘暂无五档盘口快照"),
      `scenario4: explicit unavailable notice missing, got: ${obText}`
    );
    assert(Number(bookSectionCount) === 0, "scenario4: live 5-level orderbook rendered in replay");
    assert(!s4Body.includes("22.22"), "scenario4: live quote price leaked into replay DOM");
    assert(
      !s4Body.includes("22.20") && !s4Body.includes("22.19"),
      "scenario4: live bid/ask price leaked into replay DOM"
    );
    pass(
      "R2-4",
      `replay ticks table rendered ${tickRowCount} rows; explicit unavailable panel shown; zero live bid/ask`
    );

    // ---------------------------------------------------------------------
    // Scenario 5: switch back to live -> WS resubscribes and updates live DOM
    // ---------------------------------------------------------------------
    console.log("---- Scenario 5: replay -> live WS resubscribe & update ----");
    const liveDetailCountBefore = state.liveFocusDetailCount;
    const wsLogBefore = state.wsLog.length;
    await clickButtonByText("回实时");
    await waitExpr(
      "live mode restored with live focus detail",
      `document.querySelector('.top-date-input')?.value === ${JSON.stringify(
        EFF_DATE
      )} && Boolean(document.querySelector('.book-section')) && document.body.innerText.includes('22.22')`
    );
    await waitUntil(
      "live focus detail refetched after returning live",
      () => state.liveFocusDetailCount > liveDetailCountBefore,
      6000,
      50
    );
    await waitUntil(
      "focus WS resubscribed after returning live",
      () =>
        state.wsLog
          .slice(wsLogBefore)
          .some((e) => e.action === "subscribe" && e.channel === "focus:000002"),
      6000,
      50
    );
    const resumedDetail = makeLiveDetail(
      "000002",
      "LIVE_RESUMED_B",
      88.88,
      8.88,
      "11:44:55",
      88.88
    );
    resumedDetail.ticks_fetched_at = EFF_DATE + "T11:44:59+08:00";
    mock.ws("focus:000002", resumedDetail);
    mock.ws("focus_updates", {trade_date: EFF_DATE, membership:false, items:[
      {code:"000001", price:10, pct:7.34, net:8120000, seal:1800000, open:1, tags:"limit_up"}
    ]});
    await waitExpr("unselected stock list and selected tick fetch time update together",
      `Array.from(document.querySelectorAll(".focus-row")).some(el=>el.innerText.includes("7.34%")) &&
        document.body.innerText.includes("11:44:59")`);
    await waitExpr(
      "live WS frame applied to live DOM",
      `document.body.innerText.includes('88.88') && document.body.innerText.includes('11:44:55') && document.body.innerText.includes('LIVE_RESUMED_B')`
    );
    const s5Body = await bodyText();
    assert(!s5Body.includes("历史复盘暂无五档盘口快照"), "scenario5: replay placeholder still on live DOM");
    const hasBook = await evaluate("Boolean(document.querySelector('.book-section'))");
    assert(Boolean(hasBook), "scenario5: live orderbook did not restore");
    pass(
      "R2-5",
      "replay->live: WS focus channel resubscribed, live frame updated DOM (88.88 / 11:44:55 / LIVE_RESUMED_B)"
    );

    // ---------------------------------------------------------------------
    // Scenario U1: three-tab chart switch + bottom metrics bar not clipped
    // ---------------------------------------------------------------------
    console.log("---- Scenario U1: chart tabs (minute / kline / seal) & metrics bar layout ----");
    const clickChartTab = async (id) => {
      const ok = await evaluate(`(() => {
        const btn = document.querySelector('[data-testid="chart-tab-${id}"]');
        if (!btn) return false;
        btn.click();
        return true;
      })()`);
      if (!ok) throw new Error(`chart tab not found: ${id}`);
    };
    await waitUntil(
      "live minute API requested for selected stock",
      () =>
        state.requestLog.some(
          (r) => r.path === "/api/v1/market/minute/000002" && !r.search.includes("readonly")
        ),
      6000,
      50
    );
    await waitExpr(
      "minute chart canvas rendered",
      `Boolean(document.querySelector('[data-testid="focus-chart-body"] canvas'))`
    );
    await clickChartTab("kline");
    await waitUntil(
      "live kline API requested with days=320&adjust=qfq",
      () =>
        state.requestLog.some(
          (r) =>
            r.path === "/api/v1/market/kline/000002" &&
            r.search.includes("days=320") &&
            r.search.includes("adjust=qfq")
        ),
      6000,
      50
    );
    await waitExpr(
      "kline chart canvas rendered with adjust badge",
      `Boolean(document.querySelector('[data-testid="focus-chart-body"] canvas')) && document.body.innerText.includes('前复权 · 320日')`
    );
    const metricsBarWithinPanel = () =>
      evaluate(`(() => {
        const bar = document.querySelector('.focus-metrics-bar');
        const panel = bar ? bar.closest('.panel') : null;
        if (!bar || !panel) return { ok: false, reason: 'missing bar or panel' };
        const b = bar.getBoundingClientRect();
        const p = panel.getBoundingClientRect();
        const cells = [...bar.querySelectorAll('.focus-metric-cell')];
        const vh = window.innerHeight;
        const within = (child, parent, tol = 0.6) =>
          child.top >= parent.top - tol &&
          child.bottom <= parent.bottom + tol &&
          child.left >= parent.left - tol &&
          child.right <= parent.right + tol;
        return {
          ok:
            b.height > 0 &&
            within(b, p) &&
            b.bottom <= vh + 0.6 &&
            b.top >= 0 &&
            cells.length === 4 &&
            cells.every((c) => within(c.getBoundingClientRect(), b, 1)),
          bar: { top: b.top, bottom: b.bottom, height: b.height },
          panel: { top: p.top, bottom: p.bottom, height: p.height },
          vh,
          text: bar.innerText.replace(/\s+/g, " ").trim(),
        };
      })()`);
    const assertMetricsBarFits = async (label) => {
      const res = await metricsBarWithinPanel();
      assert(res.ok, `${label}: .focus-metrics-bar clipped or missing: ${JSON.stringify(res)}`);
      assert(
        res.text.includes("大单主动买") &&
          res.text.includes("大单主动卖") &&
          res.text.includes("大单净额") &&
          res.text.includes("大单笔数"),
        `${label}: .focus-metrics-bar labels missing: ${res.text}`
      );
    };
    await assertMetricsBarFits("U1-1440x1000-kline");
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: 1440,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await sleep(180);
    await assertMetricsBarFits("U1-1440x900-kline");
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: 1280,
      height: 800,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await sleep(180);
    await assertMetricsBarFits("U1-1280x800-kline");
    await clickChartTab("minute");
    await waitExpr(
      "minute chart restored after switching back",
      `document.querySelector('[data-testid="chart-tab-minute"]')?.getAttribute('aria-selected') === 'true' && Boolean(document.querySelector('[data-testid="focus-chart-body"] canvas'))`
    );
    await assertMetricsBarFits("U1-1280x800-minute");
    await clickChartTab("seal");
    await waitExpr(
      "seal tab active",
      `document.querySelector('[data-testid="chart-tab-seal"]')?.getAttribute('aria-selected') === 'true'`
    );
    await assertMetricsBarFits("U1-1280x800-seal");
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: 1440,
      height: 1000,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await sleep(180);
    assert(
      consoleErrors.length === 0,
      `U1: uncaught browser errors during chart tabs: ${JSON.stringify(consoleErrors)}`
    );
    pass(
      "U1",
      "minute/kline/seal tabs switch cleanly; /market/minute + /market/kline?days=320&adjust=qfq fetched; .focus-metrics-bar stays unclipped inside .panel at 1440x1000, 1440x900 and 1280x800"
    );

    // ---------------------------------------------------------------------
    // Supplemental: MarketOverview replay 0.0 (冰点) vs null (暂无数据 + reasons)
    // ---------------------------------------------------------------------
    console.log("---- Supplemental: replay sentiment 0.0 vs null rendering ----");
    await clickButtonByText("总览");
    await waitExpr(
      "market overview live page rendered",
      `document.body.innerText.includes('综合情绪指数')`
    );
    await setDateInput(D1);
    await waitExpr(
      "replay D1 overview zero score rendered",
      `document.body.innerText.includes('0.0') && document.body.innerText.includes('冰点') && document.body.innerText.includes('历史复盘日 ${D1} 暂无全市场涨跌分布归档')`
    );
    const sZeroBody = await bodyText();
    assert(sZeroBody.includes("0.0") && sZeroBody.includes("冰点"), "supplemental: 0.0 must render as 0.0/冰点");
    assert(!sZeroBody.includes("暂无全市场 L1 快照分布"), "supplemental: replay distribution placeholder not explicit");

    await setDateInput(D2);
    await waitExpr(
      "replay D2 overview null score rendered",
      `document.body.innerText.includes('缺失分项：breadth_score_missing') && document.body.innerText.includes('暂无数据')`
    );
    const sNullBody = await bodyText();
    const scoreText = String(
      await evaluate("document.querySelector('[data-testid=\"sentiment-score\"]')?.innerText || ''")
    );
    const stageText = String(
      await evaluate("document.querySelector('[data-testid=\"sentiment-stage-label\"]')?.innerText || ''")
    );
    assert(scoreText.trim() === "—", `supplemental: null score should render dash, got ${scoreText}`);
    assert(stageText.trim() === "暂无数据", `supplemental: null stage should render 暂无数据, got ${stageText}`);
    assert(sNullBody.includes("缺失分项：breadth_score_missing"), "supplemental: missing reasons notice absent");
    pass(
      "R2-6",
      "replay sentiment edge: 0.0->0.0/冰点, null->—/暂无数据 with missing reasons and distribution placeholder"
    );

    // ---------------------------------------------------------------------
    // Scenario B1: Recommender 4-curve backtest + A/B KPIs + cost_bps toggle
    // ---------------------------------------------------------------------
    console.log("---- Scenario B1: Recommender backtest 4-curve & cost toggle ----");
    await clickButtonByText("荐股");
    await waitUntil(
      "backtest summary cost_bps=0 requested",
      () => state.requestLog.some((r) => r.path === "/api/v1/backtest/summary" && r.search.includes("cost_bps=0")),
      6000,
      50
    );
    await waitExpr(
      "backtest chart canvas and KPI metrics rendered",
      `Boolean(document.querySelector('[data-testid="bt-chart-body"] canvas')) && document.body.innerText.includes('+5.20%') && document.body.innerText.includes('+2.40%')`
    );
    const kpiBefore = String(
      await evaluate("document.querySelector('[data-testid=\"bt-kpi-strip\"]')?.innerText || ''")
    );
    assert(
      kpiBefore.includes("+5.20%") && kpiBefore.includes("+2.40%") && kpiBefore.includes("费率 0%"),
      `B1: unexpected 0bps KPI strip: ${kpiBefore}`
    );
    await evaluate(`document.querySelector('[data-testid="bt-cost-15"]')?.click()`);
    await waitUntil(
      "backtest summary cost_bps=15 requested",
      () => state.requestLog.some((r) => r.path === "/api/v1/backtest/summary" && r.search.includes("cost_bps=15")),
      6000,
      50
    );
    await waitExpr(
      "backtest KPI updated to 15bps cost",
      `document.body.innerText.includes('+4.75%') && document.body.innerText.includes('费率 0.15%')`
    );
    await clickButtonByText("T+1 跟踪明细");
    await waitExpr(
      "tracking table shows open-to-close return and one-word unbuyable badge",
      `document.body.innerText.includes('一字不可买') && document.body.innerText.includes('+3.20%')`
    );
    assert(
      consoleErrors.length === 0,
      `B1: uncaught browser errors on Recommender page: ${JSON.stringify(consoleErrors)}`
    );
    pass(
      "B1",
      "Recommender 4-curve backtest & A/B KPIs rendered; 0% -> 0.15% cost_bps toggle re-fetched and updated (+5.20% -> +4.75%); T+1 open-to-close & unbuyable column verified with zero browser errors"
    );

    // Verify redesigned 7-entry navigation, Buy5/Sell5 seat details, Seat Tracking & persistence
    await waitExpr("7 primary nav items rendered", "document.querySelectorAll('.nav-rail .nav-group:first-child .nav-item').length === 7");
    await evaluate(`document.querySelector('.nav-rail button[title*="集合竞价"]').click()`);
    await waitExpr("no live events on missing historical date", "document.querySelector('[data-testid=\"auction-workbench\"]')?.innerText.includes('暂无竞价数据')");
    await clickButtonByText("回实时");
    await waitExpr("auction event visible", "document.querySelector('.desk-grid')?.innerText.includes('竞价抢筹')");

    // Open Dragon workbench via top-level nav
    await evaluate(`document.querySelector('.nav-rail button[title*="龙虎榜"]').click()`);
    await waitExpr("prior board explicitly dated", "document.querySelector('.desk-caption')?.innerText.includes('待发布')");
    state.boardReady = true;
    mock.ws("insights_changed", "dragon " + EFF_DATE + " 2");
    await waitExpr("board automatically published with buy5/sell5 seats", "document.querySelector('.desk-caption')?.innerText.includes('盘后') && document.querySelector('[data-testid=\"seat-breakdown\"]')?.innerText.includes('开源证券西安西大街')");

    // Click seat name in Buy5 -> drills straight into Seat Tracker for that seat
    await evaluate(`document.querySelector('.seat-name-btn').click()`);
    await waitExpr("seat tracker shows daily timeline and stats", "document.querySelector('[data-testid=\"seat-tracker\"]')?.innerText.includes('开源证券西安西大街') && document.querySelector('[data-testid=\"seat-tracker\"]')?.innerText.includes('次日 +3.12%')");

    // Follow seat + add custom note -> persists to mock server SQLite API
    await clickButtonByText("添加备注");
    await evaluate(`(() => { const inp = document.querySelector('.seat-note-form input'); const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; setter.call(inp, '主攻连板席位'); inp.dispatchEvent(new Event('input', { bubbles: true })); })()`);
    await clickButtonByText("保存");
    await waitExpr("seat note persisted and shown", "document.querySelector('[data-testid=\"seat-tracker\"]')?.innerText.includes('主攻连板席位') && document.querySelector('[data-testid=\"seat-tracker\"]')?.innerText.includes('我的关注 (1)')");

    // Switch to Hot Money tab inside Seat Tracker
    await clickButtonByText("知名游资 (1)");
    await waitExpr("hot money seat shown", "document.querySelector('[data-testid=\"seat-tracker\"]')?.innerText.includes('宁波桑田路')");

    // Click stock in Seat Tracker daily ops -> jumps to FocusMonitor & shows Buy5/Sell5 in stock Dragon tab
    await evaluate(`document.querySelector('.seat-op-row').click()`);
    await waitExpr("jumped to focus monitor from seat op", "document.querySelector('[data-testid=\"focus-chart-tabs\"]') !== null");
    await evaluate(`document.querySelector('[data-testid=\"chart-tab-dragon\"]').click()`);
    await waitExpr("focus stock dragon tab displays buy5/sell5", "document.querySelector('[data-testid=\"stock-dragon-board\"]')?.innerText.includes('买入前五营业部') && document.querySelector('[data-testid=\"stock-dragon-board\"]')?.innerText.includes('开源证券西安西大街')");

    // Open CommandPalette and search for tracked seat
    await evaluate(`document.querySelector('.cmdk-trigger').click()`);
    await waitExpr("cmdk shows followed seat and new workbenches", "document.querySelector('.cmdk-dialog')?.innerText.includes('集合竞价异动与终态') && document.querySelector('.cmdk-dialog')?.innerText.includes('开源证券西安西大街')");
    await evaluate(`window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`);

    // Unified Sectors workbench: in-page tab switching without overlay
    await evaluate(`document.querySelector('.nav-rail button[title*="板块"]').click()`);
    await waitExpr("sector linkage default tab renders members", "document.querySelector('.sectors-desk aside')?.innerText.includes('DESK_STOCK') && document.querySelector('.sectors-desk tbody tr td:nth-child(3)')?.innerText === '1'");
    await clickButtonByText("主力资金流");
    await waitExpr("sector flow tab renders in-place", "document.body.innerText.includes('板块主力资金流排行') && !document.querySelector('.insight-desk')");

    assert(consoleErrors.length === 0, "insights browser errors");
    pass("THS", "7-entry nav, auction, Buy5/Sell5 seats, seat tracker + follow/note persistence, Focus stock dragon seats, CmdK seat search, and unified sectors tabs verified");
    await evaluate(`document.querySelector('.nav-rail button[title*="集合竞价"]').click()`);
    const stockRow = "document.querySelector('.stage tr[data-stock-code]')";
    await waitExpr("auction stock row", `Boolean(${stockRow})`);
    const code = await evaluate(stockRow + ".dataset.stockCode");
    await evaluate(`${stockRow}.dispatchEvent(new MouseEvent('contextmenu', {
      bubbles: true, cancelable: true, clientX: innerWidth - 1, clientY: innerHeight - 1
    }))`);
    await waitExpr("menu anchored inside screen for the clicked stock", `(() => {
      const menu = document.querySelector('.stock-menu');
      if (!menu || !menu.innerText.includes(${JSON.stringify(code)})) return false;
      const box = menu.getBoundingClientRect();
      return box.right <= innerWidth && box.bottom <= innerHeight;
    })()`);
    await clickButtonByText("查看日 K");
    await waitExpr("same stock K chart", `document.querySelector('.focus-header-strip')?.dataset.stockCode === ${JSON.stringify(code)}
      && !!document.querySelector('[data-testid="chart-tab-kline"][aria-selected="true"]')`);
    await evaluate(`document.querySelector('[aria-label="后退"]').click()`);
    await waitExpr("back to auction", "!!document.querySelector('[data-testid=auction-workbench]')");
    await evaluate(`document.querySelector('[aria-label="前进"]').click()`);
    await waitExpr("forward to stock", "!!document.querySelector('.focus-header-strip')");
    assert(consoleErrors.length === 0, "stock menu browser errors");
    pass("UX", "Stock menu viewport bounds, selected stock K chart and workspace back/forward");
    console.log("\nALL REPLAY ISOLATION SCENARIOS PASSED");
    console.log(JSON.stringify({ passed: results.length, results }, null, 2));
  } finally {
    if (cdp) cdp.close();
    try {
      chrome.kill("SIGKILL");
    } catch {}
    await mock.close().catch(() => {});
    try {
      fs.rmSync(userDir, { recursive: true, force: true });
    } catch {}
  }
}

main().catch((err) => {
  console.error("\nREPLAY ISOLATION VERIFICATION FAILED");
  console.error(err && err.stack ? err.stack : err);
  process.exitCode = 1;
});
