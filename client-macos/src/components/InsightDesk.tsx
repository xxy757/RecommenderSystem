import { rowAction } from "./rowAction";
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, Award, Check, Pencil, Star } from "lucide-react";
import { useHub } from "../context/HubContext";
import { fmtPct, fmtPrice, fmtYuan, pctClass } from "../utils/format";
import "./InsightDesk.css";

type Num = number | null;
type View = { day: string; updated: string };
type Stock = { code: string; name: string };

export type SeatSlot = {
  id: string;
  name: string;
  short_name?: string;
  net: Num;
  both?: boolean;
};

export type TraderDetail = {
  name: string;
  net: Num;
};

export type Dragon = Stock & {
  symbol?: string;
  days: number;
  net: Num;
  org: Num;
  org_buy?: Num;
  org_sell?: Num;
  money: Num;
  buy: Num;
  sell: Num;
  traders: string[];
  trader_details?: TraderDetail[];
  themes: string[];
  reason?: string;
  buyers?: number;
  sellers?: number;
  seats_ready?: boolean;
  buy_seats?: SeatSlot[];
  sell_seats?: SeatSlot[];
};

type Board = View & { items: Dragon[]; boards: string[] };

export type SeatOp = {
  day: string;
  code: string;
  name: string;
  days: number;
  net: Num;
  pct: Num;
  next_pct: Num;
  limit_up?: boolean;
};

export type SeatPeer = {
  id: string;
  name: string;
  short_name?: string;
  count: number;
};

export type SeatProfile = {
  id: string;
  kind: "dept" | "hot_money";
  name: string;
  short_name: string;
  total_count: number;
  classic?: { code: string; name: string; pattern: string } | null;
  today_count: number;
  today_net: Num;
  recent_net: Num;
  win_rate: Num;
  avg_next_pct: Num;
  limit_up_rate: Num;
  next_samples: number;
  peers: SeatPeer[];
  ops: SeatOp[];
};

type SeatsViewData = View & { items: SeatProfile[] };

type Bid = Stock & {
  price: Num;
  pct: Num;
  amount: Num;
  ratio?: Num;
  unmatched?: Num;
  turnover?: Num;
  observed?: string;
};
type Signal = Bid & {
  time: number;
  label: string;
  type: string;
  previous: Num;
};
type Auction = View & {
  items: Bid[];
  events: Signal[];
  final: boolean;
  events_complete: boolean;
  benchmark: { ticker: string; name: string }[];
};
type Theme = { id: string; name: string; kind: string; codes: string[] };
type Pulse = Stock & {
  pct: Num;
  amount: Num;
  price: Num;
  up: boolean;
  broken: boolean;
};

const ORG_SEAT_ID = "THS59";

function useView<T extends View>(kind: string) {
  const { api, ws, selectedDate, health, tokenLoaded } = useHub();
  const day = selectedDate || health?.trade_date || "";
  const id = day + (selectedDate ? "-archive" : "-now");
  const [data, set] = useState<{ id: string; views: T[]; error?: string }>({
    id: "",
    views: [],
  });
  useEffect(() => {
    if (!day || !tokenLoaded) return;
    let abort: AbortController | undefined;
    const load = () => {
      abort?.abort();
      const request = new AbortController();
      abort = request;
      api
        .getInsight<T>(kind, selectedDate, request.signal)
        .then((r) => {
          if (request.signal.aborted || r.trade_date !== day) return;
          set({ id, views: r.views });
        })
        .catch(() => {
          if (!request.signal.aborted)
            set({ id, views: [], error: "同步失败，请检查行情服务连接" });
        });
    };
    load();
    const off = ws.onMessage((e) => {
      if (selectedDate) return;
      if (
        (kind === "pulse" && e.channel === "market_overview") ||
        e.channel === "insights_changed"
      )
        load();
    });
    const reconnect = ws.onReconnected(load);
    return () => {
      abort?.abort();
      off();
      reconnect();
    };
  }, [id, day, kind, tokenLoaded, selectedDate, api, ws]);
  const active = data.id === id;
  return {
    day,
    views: active ? data.views : [],
    message: active ? data.error || "" : "正在读取…",
  };
}

export function useDragons() {
  return useView<Board>("dragon");
}

export function useSeats() {
  return useView<SeatsViewData>("seats");
}

const money = (v: Num | undefined, sign = true) =>
  v === 0 ? "0" : fmtYuan(v, sign);
const val = (v: Num | undefined) =>
  v == null ? "—" : v.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
const clock = (ms: number) =>
  new Date(ms + 28800000).toISOString().slice(11, 19);
const rank = (v: Num | undefined) => v ?? -Infinity;
const match = (x: Stock, q: string) =>
  !q || x.code.includes(q) || x.name?.toLowerCase().includes(q.toLowerCase());

function usePool() {
  const { focusList } = useHub();
  return useMemo(() => new Set(focusList.map((x) => x.code)), [focusList]);
}

function Search({
  query,
  set,
  placeholder = "名称、代码或题材",
}: {
  query: string;
  set: (v: string) => void;
  placeholder?: string;
}) {
  return (
    <input
      className="input"
      aria-label="查找"
      type="search"
      value={query}
      placeholder={placeholder}
      onChange={(e) => set(e.target.value.trim())}
    />
  );
}

function Count({ n }: { n: number }) {
  return <span className="desk-count mono">{n.toLocaleString()} 项</span>;
}

function Empty({ text }: { text?: string }) {
  return <div className="empty-state">{text || "没有符合筛选条件的记录"}</div>;
}

function Jump({ code, name }: Stock) {
  const { jumpToFocusStock } = useHub();
  return (
    <button
      type="button"
      className="btn primary"
      data-stock-code={code} data-stock-name={name}
      onClick={() => jumpToFocusStock(code)}
    >
      查看个股 <ArrowUpRight size={13} />
    </button>
  );
}

function Scope({
  on,
  set,
  label = "仅焦点",
}: {
  on: boolean;
  set: (v: boolean) => void;
  label?: string;
}) {
  return (
    <label className="desk-filter">
      <input
        type="checkbox"
        checked={on}
        onChange={(e) => set(e.target.checked)}
      />
      {label}
    </label>
  );
}

function Amount({ n }: { n: Num | undefined }) {
  return <span className={pctClass(n)}>{money(n)}</span>;
}

function SeatListSide({
  title,
  side,
  seats,
}: {
  title: string;
  side: "buy" | "sell";
  seats: SeatSlot[];
}) {
  const { followedSeatMap, openSeatTracker, toggleFollowSeat } = useHub();
  if (!seats.length) return null;
  const tagPrefix = side === "buy" ? "买" : "卖";
  return (
    <div className="seat-side">
      <div className="seat-side-head">
        <span className={side === "buy" ? "up" : "down"}>{title}</span>
        <span className="muted">席位净额</span>
      </div>
      <div className="seat-rows">
        {seats.map((seat, idx) => {
          const isOrg = seat.id === ORG_SEAT_ID || seat.name === "机构专用";
          const followed = seat.id ? followedSeatMap.get(seat.id) : undefined;
          const displayName = seat.short_name || seat.name || seat.id;
          return (
            <div
              key={`${side}-${idx}-${seat.id}`}
              className={`seat-row ${followed ? "is-followed" : ""}`}
            >
              <span className={`seat-rank ${side === "buy" ? "is-buy" : "is-sell"}`}>
                {tagPrefix}
                {idx + 1}
              </span>
              <div className="seat-main">
                <button
                  type="button"
                  className="seat-name-btn"
                  title={`${seat.name || displayName}${seat.id ? ` (${seat.id})` : ""} · 点击查看该席位追踪`}
                  onClick={() => seat.id && openSeatTracker(seat.id)}
                  disabled={!seat.id}
                >
                  {displayName}
                </button>
                <span className="seat-badges">
                  {isOrg && <span className="badge gold">机构</span>}
                  {seat.both && (
                    <span
                      className="badge"
                      title="同一营业部同时出现在买五和卖五（日内做T），两侧共享同一席位净额"
                    >
                      做T
                    </span>
                  )}
                  {followed?.note && (
                    <span className="badge gold" title={`备注：${followed.note}`}>
                      {followed.note}
                    </span>
                  )}
                </span>
              </div>
              <span className={`seat-net mono ${pctClass(seat.net)}`}>
                {seat.net == null ? "—" : money(seat.net)}
              </span>
              {!isOrg && seat.id ? (
                <button
                  type="button"
                  className={`star-btn seat-star ${followed ? "starred" : ""}`}
                  title={followed ? "取消关注此席位" : "关注此席位（追踪每日操作）"}
                  aria-label={followed ? `取消关注${displayName}` : `关注${displayName}`}
                  onClick={() =>
                    void toggleFollowSeat({
                      seat_id: seat.id,
                      seat_kind: "dept",
                      seat_name: displayName,
                    })
                  }
                >
                  <Star size={12} fill={followed ? "currentColor" : "none"} />
                </button>
              ) : (
                <span className="seat-star-spacer" />
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function BoardInfo({ row, day }: { row: Dragon; day: string }) {
  const { followedSeatMap, openSeatTracker, toggleFollowSeat } = useHub();
  const traders: TraderDetail[] =
    row.trader_details && row.trader_details.length > 0
      ? row.trader_details
      : (row.traders || []).map((name) => ({ name, net: null }));
  const hasOrgSummary =
    row.org != null ||
    row.org_buy != null ||
    row.org_sell != null ||
    (row.buyers ?? 0) > 0 ||
    (row.sellers ?? 0) > 0;
  const buySeats = row.buy_seats ?? [];
  const sellSeats = row.sell_seats ?? [];
  const hasSeats = row.seats_ready && (buySeats.length > 0 || sellSeats.length > 0);

  return (
    <div className="desk-record">
      <div className="desk-between">
        <b className="mono">{day}</b>
        <span className="badge gold">{row.days} 日榜</span>
      </div>
      <div className="desk-value mono">
        <Amount n={row.net} />
      </div>
      <dl className="mono">
        <dt>买入总额</dt>
        <dd>{money(row.buy, false)}</dd>
        <dt>卖出总额</dt>
        <dd>{money(row.sell, false)}</dd>
        <dt>机构净额</dt>
        <dd>
          <Amount n={row.org} />
        </dd>
        {hasOrgSummary && (row.org_buy != null || row.org_sell != null) && (
          <>
            <dt>机构总买 / 总卖</dt>
            <dd>
              <span className="up">{money(row.org_buy, false)}</span>
              {" / "}
              <span className="down">{money(row.org_sell, false)}</span>
            </dd>
          </>
        )}
        {row.buyers != null && (
          <>
            <dt>机构买 / 卖家数</dt>
            <dd>
              {row.buyers} / {row.sellers ?? "—"}
            </dd>
          </>
        )}
        <dt>游资净额</dt>
        <dd>
          <Amount n={row.money} />
        </dd>
      </dl>

      {traders.length > 0 && (
        <div className="seat-traders-block">
          <div className="seat-block-label">知名游资（点击追踪每日操作）</div>
          <div className="desk-tags">
            {traders.map((t) => {
              const hmId = `hm:${t.name}`;
              const followed = followedSeatMap.get(hmId);
              return (
                <span key={t.name} className={`trader-chip ${followed ? "is-followed" : ""}`}>
                  <button
                    type="button"
                    className="trader-chip-main"
                    onClick={() => openSeatTracker(hmId)}
                    title={`查看 ${t.name} 每日操作流水`}
                  >
                    <span>{t.name}</span>
                    {t.net != null && (
                      <span className={`mono ${pctClass(t.net)}`}>{money(t.net)}</span>
                    )}
                  </button>
                  <button
                    type="button"
                    className={`star-btn trader-chip-star ${followed ? "starred" : ""}`}
                    title={followed ? "取消关注此游资" : "关注此游资"}
                    onClick={() =>
                      void toggleFollowSeat({
                        seat_id: hmId,
                        seat_kind: "hot_money",
                        seat_name: t.name,
                      })
                    }
                  >
                    <Star size={11} fill={followed ? "currentColor" : "none"} />
                  </button>
                </span>
              );
            })}
          </div>
        </div>
      )}

      {hasSeats ? (
        <div className="seat-breakdown" data-testid="seat-breakdown">
          <SeatListSide title="买入前五营业部" side="buy" seats={buySeats} />
          <SeatListSide title="卖出前五营业部" side="sell" seats={sellSeats} />
          <p className="seat-footnote">
            单席位金额为同花顺席位净买额；机构专用仅展示机构汇总买卖额，不拆单席位。点击席位直达追踪页。
          </p>
        </div>
      ) : (
        <div className="seat-missing-note">
          该日期仅归档龙虎榜资金汇总，暂无买五/卖五营业部明细
        </div>
      )}

      {row.reason && <p className="desk-reason">{row.reason}</p>}
      {row.themes?.length > 0 && (
        <div className="desk-tags">
          {row.themes.map((t) => (
            <span key={t} className="badge">
              {t}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

function boardStatus(board: Board | undefined, day: string) {
  if (!board) return "该日暂无已发布榜单";
  const missing = [
    !board.boards.includes("org") ? "机构榜" : "",
    !board.boards.includes("hot_money") ? "游资榜" : "",
  ].filter(Boolean);
  return (
    (board.day === day
      ? board.day + " 盘后"
      : day + " 待发布 · 最近 " + board.day) +
    (missing.length
      ? " · " + missing.join("、") + "待核实"
      : " · 总榜、机构、游资")
  );
}

export function StockBoard({
  code,
  data,
}: {
  code: string;
  data: ReturnType<typeof useDragons>;
}) {
  const { openDragonBoard } = useHub();
  const rows = data.views.flatMap((v) =>
    v.items.filter((r) => r.code === code).map((row) => ({ row, day: v.day }))
  );
  return (
    <div className="insight stock-board" data-testid="stock-dragon-board">
      <div className="desk-between" style={{ padding: "4px 2px 8px" }}>
        <span className="secondary">
          {data.message || boardStatus(data.views[0], data.day)}
        </span>
        <button
          type="button"
          className="btn"
          data-stock-code={code} data-stock-name={rows[0]?.row.name}
          onClick={() => openDragonBoard(code)}
        >
          全市场龙虎榜 <ArrowUpRight size={12} />
        </button>
      </div>
      {rows.length ? (
        rows.map(({ row, day }, i) => (
          <BoardInfo key={day + "-" + row.days + "-" + i} row={row} day={day} />
        ))
      ) : (
        <Empty
          text={
            data.message ||
            (!data.views.length
              ? "暂无对应日期榜单"
              : "最近 " + data.views.length + " 个可用榜单日未见该股")
          }
        />
      )}
    </div>
  );
}

function rowHasFollowedSeat(row: Dragon, followedMap: Map<string, unknown>): boolean {
  if (followedMap.size === 0) return false;
  for (const s of row.buy_seats ?? []) {
    if (s.id && followedMap.has(s.id)) return true;
  }
  for (const s of row.sell_seats ?? []) {
    if (s.id && followedMap.has(s.id)) return true;
  }
  for (const t of row.traders ?? []) {
    if (followedMap.has(`hm:${t}`)) return true;
  }
  return false;
}

function DragonBoardView({
  dragons,
}: {
  dragons: ReturnType<typeof useDragons>;
}) {
  const { views, day, message } = dragons;
  const { selectedFocusCode, dragonStockCode, followedSeatMap, jumpToFocusStock } = useHub();
  const pool = usePool();
  const [query, setQuery] = useState("");
  const [span, setSpan] = useState("1");
  const [onlyFocus, setOnlyFocus] = useState(false);
  const [onlyFollowed, setOnlyFollowed] = useState(false);
  const [sort, setSort] = useState<"net" | "money" | "org">("net");
  const [picked, setPicked] = useState(
    (dragonStockCode || selectedFocusCode) + "-1"
  );

  useEffect(() => {
    if (dragonStockCode) {
      setPicked(dragonStockCode + "-1");
    }
  }, [dragonStockCode]);

  const board = views[0];
  if (!board) return <Empty text={message || day + " 暂无已发布榜单"} />;

  const ql = query.toLowerCase();
  const rows = board.items
    .filter((r) => {
      if (span !== "all" && String(r.days) !== span) return false;
      if (onlyFocus && !pool.has(r.code)) return false;
      if (onlyFollowed && !rowHasFollowedSeat(r, followedSeatMap)) return false;
      if (!ql) return true;
      if (match(r, query)) return true;
      const seatNames = [
        ...(r.buy_seats ?? []).map((s) => `${s.name} ${s.short_name || ""}`),
        ...(r.sell_seats ?? []).map((s) => `${s.name} ${s.short_name || ""}`),
      ];
      return [...r.themes, ...r.traders, ...seatNames].some((n) =>
        n.toLowerCase().includes(ql)
      );
    })
    .sort((a, b) => rank(b[sort]) - rank(a[sort]));

  const current =
    rows.find((r) => r.code + "-" + r.days === picked) ||
    rows.find((r) => dragonStockCode && r.code === dragonStockCode) ||
    rows[0];

  const seatReadyCount = board.items.filter((x) => x.seats_ready).length;

  return (
    <div className="desk-grid dragon-grid">
      <div className="panel">
        <div className="desk-tools">
          <Search
            query={query}
            set={setQuery}
            placeholder="股票、题材、游资或营业部"
          />
          <select
            value={span}
            aria-label="上榜区间"
            onChange={(e) => setSpan(e.target.value)}
          >
            <option value="all">全部区间</option>
            {[...new Set([1, ...board.items.map((x) => x.days)])]
              .sort((a, b) => a - b)
              .map((n) => (
                <option key={n} value={n}>
                  {n} 日榜
                </option>
              ))}
          </select>
          <select
            aria-label="金额排序"
            value={sort}
            onChange={(e) => setSort(e.target.value as typeof sort)}
          >
            <option value="net">榜单净额 ↓</option>
            <option value="org">机构净额 ↓</option>
            <option value="money">游资净额 ↓</option>
          </select>
          <Scope on={onlyFocus} set={setOnlyFocus} label="仅焦点" />
          <Scope
            on={onlyFollowed}
            set={setOnlyFollowed}
            label="含关注席位"
          />
          <Count n={rows.length} />
        </div>
        <div className="desk-caption">
          {boardStatus(board, day)} ·{" "}
          {new Set(board.items.map((x) => x.code)).size} 只 A 股 · 多个区间分列
          {seatReadyCount > 0 ? ` · ${seatReadyCount} 条含买五卖五明细` : ""}
        </div>
        <div className="desk-scroll">
          <table>
            <thead>
              <tr>
                <th>股票</th>
                <th>区间</th>
                <th>榜单净额</th>
                <th>机构净额</th>
                <th>游资净额</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => {
                const hitFollow = rowHasFollowedSeat(r, followedSeatMap);
                return (
                  <tr
                    key={`${r.code}-${r.days}-${i}`}
                    className={current === r ? "picked" : ""}
                    data-stock-code={r.code} data-stock-name={r.name}
                    title="单击联动详情，双击或回车查看个股"
                    {...rowAction(() => setPicked(r.code + "-" + r.days), current === r, () => jumpToFocusStock(r.code))}
                  >
                    <td>
                      <b>{r.name}</b>{" "}
                      {hitFollow && (
                        <span className="gold" title="包含你关注的营业部或游资">
                          ★
                        </span>
                      )}{" "}
                      <small className="mono">{r.code}</small>
                    </td>
                    <td>{r.days} 日</td>
                    <td className="mono">
                      <Amount n={r.net} />
                    </td>
                    <td className="mono">
                      <Amount n={r.org} />
                    </td>
                    <td className="mono">
                      <Amount n={r.money} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!current && <Empty />}
        </div>
      </div>

      <aside className="panel">
        {current ? (
          <>
            <div className="panel-head">
              <b data-stock-code={current.code} data-stock-name={current.name}>
                {current.name} · <span className="mono">{current.code}</span>
              </b>
              <Jump code={current.code} name={current.name} />
            </div>
            <div className="desk-scroll">
              <BoardInfo row={current} day={board.day} />
              <h4>近五个榜单日 · 同股记录</h4>
              {views.flatMap((v) =>
                v.items
                  .filter((r) => r.code === current.code)
                  .map((r, i) => (
                    <div className="desk-pair" key={v.day + "-" + r.days + "-" + i}>
                      <span className="mono">
                        {v.day} · {r.days} 日
                      </span>
                      <span className="mono">
                        <Amount n={r.net} />
                      </span>
                    </div>
                  ))
              )}
              <p className="desk-caption">
                — 表示未提供。机构和游资口径可能重叠，不能相加推算总额。
              </p>
            </div>
          </>
        ) : (
          <Empty />
        )}
      </aside>
    </div>
  );
}

function SeatTrackerView({
  seatsData,
}: {
  seatsData: ReturnType<typeof useSeats>;
}) {
  const {
    selectedSeatId,
    setSelectedSeatId,
    followedSeats,
    followedSeatMap,
    toggleFollowSeat,
    saveSeatNote,
    jumpToFocusStock,
  } = useHub();

  const snapshot = seatsData.views[0];
  const [scope, setScope] = useState<"followed" | "dept" | "hot_money">(() =>
    followedSeats.length > 0 ? "followed" : "dept"
  );
  const [query, setQuery] = useState("");
  const [todayOnly, setTodayOnly] = useState(false);
  const [sort, setSort] = useState<
    "today_net" | "today_count" | "recent_net" | "win_rate" | "total_count"
  >("today_net");
  const [opDir, setOpDir] = useState<"all" | "buy" | "sell">("all");
  const [opQuery, setOpQuery] = useState("");
  const [editingNote, setEditingNote] = useState(false);
  const [noteDraft, setNoteDraft] = useState("");

  const profileById = useMemo(() => {
    const map = new Map<string, SeatProfile>();
    for (const s of snapshot?.items ?? []) map.set(s.id, s);
    return map;
  }, [snapshot]);

  // Only auto-align scope when selectedSeatId changes (e.g. drilldown from DragonBoard or CmdK),
  // never fighting manual scope tab clicks by the user.
  const syncedSeatRef = useRef<string>("");
  useEffect(() => {
    if (!selectedSeatId || selectedSeatId === syncedSeatRef.current) return;
    syncedSeatRef.current = selectedSeatId;
    const p = profileById.get(selectedSeatId);
    const f = followedSeatMap.get(selectedSeatId);
    const targetKind: "dept" | "hot_money" =
      p?.kind === "hot_money" || selectedSeatId.startsWith("hm:")
        ? "hot_money"
        : "dept";
    setScope((prev) => {
      if (prev === "followed" && f) return prev;
      return targetKind;
    });
  }, [selectedSeatId, profileById, followedSeatMap]);

  const handleScopeChange = (next: "followed" | "dept" | "hot_money") => {
    setScope(next);
    if (!selectedSeatId) return;
    const p = profileById.get(selectedSeatId);
    const inNext =
      next === "followed"
        ? followedSeatMap.has(selectedSeatId)
        : next === "hot_money"
          ? p?.kind === "hot_money" || selectedSeatId.startsWith("hm:")
          : p?.kind === "dept";
    if (!inNext) {
      syncedSeatRef.current = "";
      setSelectedSeatId("");
    }
  };

  const allProfiles = useMemo(() => {
    const base = [...(snapshot?.items ?? [])];
    // Keep user-followed seats visible even if not present in a historical snapshot.
    for (const fs of followedSeats) {
      if (!profileById.has(fs.seat_id)) {
        base.push({
          id: fs.seat_id,
          kind: fs.seat_kind,
          name: fs.seat_name || fs.seat_id,
          short_name: fs.seat_name || fs.seat_id,
          total_count: 0,
          classic: null,
          today_count: 0,
          today_net: null,
          recent_net: null,
          win_rate: null,
          avg_next_pct: null,
          limit_up_rate: null,
          next_samples: 0,
          peers: [],
          ops: [],
        });
      }
    }
    return base;
  }, [snapshot, followedSeats, profileById]);

  const counts = useMemo(() => {
    let dept = 0;
    let hm = 0;
    for (const s of snapshot?.items ?? []) {
      if (s.kind === "hot_money") hm++;
      else dept++;
    }
    return { followed: followedSeats.length, dept, hm };
  }, [snapshot, followedSeats.length]);

  const list = useMemo(() => {
    const ql = query.toLowerCase();
    return allProfiles
      .filter((s) => {
        if (scope === "followed" && !followedSeatMap.has(s.id)) return false;
        if (scope === "dept" && s.kind !== "dept") return false;
        if (scope === "hot_money" && s.kind !== "hot_money") return false;
        if (todayOnly && s.today_count <= 0) return false;
        if (!ql) return true;
        const note = followedSeatMap.get(s.id)?.note ?? "";
        const hay = `${s.name} ${s.short_name} ${s.id} ${note} ${s.classic?.name ?? ""}`.toLowerCase();
        if (hay.includes(ql)) return true;
        return s.ops.some(
          (o) => o.code.includes(ql) || o.name.toLowerCase().includes(ql)
        );
      })
      .sort((a, b) => {
        if (sort === "today_net") {
          return (
            Number(b.today_count > 0) - Number(a.today_count > 0) ||
            rank(b.today_net) - rank(a.today_net) ||
            b.total_count - a.total_count
          );
        }
        if (sort === "today_count") {
          return (
            b.today_count - a.today_count ||
            rank(b.today_net) - rank(a.today_net)
          );
        }
        if (sort === "recent_net") {
          return rank(b.recent_net) - rank(a.recent_net);
        }
        if (sort === "win_rate") {
          return (
            rank(b.win_rate) - rank(a.win_rate) ||
            b.next_samples - a.next_samples
          );
        }
        return b.total_count - a.total_count;
      });
  }, [allProfiles, scope, followedSeatMap, todayOnly, query, sort]);

  const current =
    (selectedSeatId && (list.find((s) => s.id === selectedSeatId) || allProfiles.find((s) => s.id === selectedSeatId))) ||
    list[0] ||
    null;

  const currentFollow = current ? followedSeatMap.get(current.id) : undefined;

  useEffect(() => {
    setEditingNote(false);
    setNoteDraft(currentFollow?.note ?? "");
  }, [current?.id, currentFollow?.note]);

  const groupedOps = useMemo(() => {
    if (!current) return [];
    const ql = opQuery.trim().toLowerCase();
    const filtered = current.ops.filter((op) => {
      if (opDir === "buy" && (op.net ?? 0) <= 0) return false;
      if (opDir === "sell" && (op.net ?? 0) >= 0) return false;
      if (ql && !op.code.includes(ql) && !op.name.toLowerCase().includes(ql))
        return false;
      return true;
    });
    const groups = new Map<string, SeatOp[]>();
    for (const op of filtered) {
      const arr = groups.get(op.day) ?? [];
      arr.push(op);
      groups.set(op.day, arr);
    }
    return [...groups.entries()].map(([day, ops]) => {
      // Avoid double-counting 1-day and 3-day board amounts for the same stock on the same day.
      const byCode = new Map<string, SeatOp>();
      for (const o of ops) {
        const prev = byCode.get(o.code);
        if (!prev || o.days < prev.days) byCode.set(o.code, o);
      }
      const nets = [...byCode.values()]
        .map((o) => o.net)
        .filter((x): x is number => x != null);
      const dayNet = nets.length ? nets.reduce((a, b) => a + b, 0) : null;
      return { day, ops, dayNet };
    });
  }, [current, opDir, opQuery]);

  if (!snapshot && followedSeats.length === 0) {
    return (
      <Empty
        text={seatsData.message || seatsData.day + " 暂无已发布席位追踪数据"}
      />
    );
  }

  return (
    <div className="desk-grid seat-tracker-grid" data-testid="seat-tracker">
      <div className="panel">
        <div className="desk-tools">
          <div className="seg-group" role="tablist" aria-label="席位追踪分组">
            <button
              type="button"
              role="tab"
              aria-selected={scope === "followed"}
              className={`seg-btn ${scope === "followed" ? "active" : ""}`}
              onClick={() => handleScopeChange("followed")}
            >
              我的关注 ({counts.followed})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={scope === "dept"}
              className={`seg-btn ${scope === "dept" ? "active" : ""}`}
              onClick={() => handleScopeChange("dept")}
            >
              活跃营业部 ({counts.dept})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={scope === "hot_money"}
              className={`seg-btn ${scope === "hot_money" ? "active" : ""}`}
              onClick={() => handleScopeChange("hot_money")}
            >
              知名游资 ({counts.hm})
            </button>
          </div>
          <Search
            query={query}
            set={setQuery}
            placeholder="席位、游资、备注或股票"
          />
          <select
            aria-label="席位排序"
            value={sort}
            onChange={(e) => setSort(e.target.value as typeof sort)}
          >
            <option value="today_net">当日净额 ↓</option>
            <option value="today_count">当日出手数 ↓</option>
            <option value="recent_net">近30笔净额 ↓</option>
            <option value="win_rate">次日胜率 ↓</option>
            <option value="total_count">历史上榜数 ↓</option>
          </select>
          <Scope on={todayOnly} set={setTodayOnly} label="仅当日上榜" />
          <Count n={list.length} />
        </div>
        <div className="desk-caption">
          {snapshot
            ? `截至 ${snapshot.day} · 营业部与同花顺知名游资双视角 · 点击 ★ 加入服务端追踪（盘后优先更新）`
            : `${seatsData.day} 暂无席位切片 · 仅显示已关注清单`}
        </div>
        <div className="desk-scroll">
          {scope === "followed" && counts.followed === 0 ? (
            <div className="empty-state" style={{ padding: "28px 16px" }}>
              <span>尚未关注任何营业部或游资</span>
              <span className="muted">
                在「活跃营业部」「知名游资」或「每日榜单」的买五卖五中点击 ☆ 即可追踪每日操作
              </span>
              <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
                <button
                  type="button"
                  className="btn primary"
                  onClick={() => setScope("dept")}
                >
                  浏览活跃营业部
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => setScope("hot_money")}
                >
                  浏览知名游资
                </button>
              </div>
            </div>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>席位 / 游资</th>
                  <th>当日净额</th>
                  <th>近30笔净额</th>
                  <th>次日胜率</th>
                  <th>总上榜</th>
                </tr>
              </thead>
              <tbody>
                {list.map((s) => {
                  const f = followedSeatMap.get(s.id);
                  const isPicked = current?.id === s.id;
                  return (
                    <tr
                      key={s.id}
                      className={isPicked ? "picked" : ""}
                      {...rowAction(() => setSelectedSeatId(s.id), isPicked)}
                    >
                      <td>
                        <div className="seat-list-cell">
                          <button
                            type="button"
                            className={`star-btn seat-star ${f ? "starred" : ""}`}
                            title={f ? "取消关注" : "关注追踪"}
                            onClick={(e) => {
                              e.stopPropagation();
                              void toggleFollowSeat({
                                seat_id: s.id,
                                seat_kind: s.kind,
                                seat_name: s.short_name || s.name,
                              });
                            }}
                          >
                            <Star size={12} fill={f ? "currentColor" : "none"} />
                          </button>
                          <div className="seat-list-text">
                            <div className="seat-list-title">
                              {s.today_count > 0 && (
                                <span
                                  className="status-pip pip-up"
                                  title={`当日出手 ${s.today_count} 只股票`}
                                />
                              )}
                              <b title={s.name}>{s.short_name || s.name}</b>
                              {scope === "followed" && (
                                <span className="badge">
                                  {s.kind === "hot_money" ? "游资" : "营业部"}
                                </span>
                              )}
                              {f?.note && (
                                <span className="badge gold">{f.note}</span>
                              )}
                            </div>
                            {s.classic && (
                              <small>
                                经典 · {s.classic.name} {s.classic.pattern}
                              </small>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className="mono">
                        {s.today_count > 0 ? (
                          <div>
                            <Amount n={s.today_net} />
                            <div>
                              <small>{s.today_count} 只</small>
                            </div>
                          </div>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                      <td className="mono">
                        <Amount n={s.recent_net} />
                      </td>
                      <td className="mono">
                        {s.win_rate != null ? (
                          <span className={s.win_rate >= 50 ? "up" : "down"}>
                            {s.win_rate.toFixed(1)}%
                          </span>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                      <td className="mono">{s.total_count || "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          {!(scope === "followed" && counts.followed === 0) && !list.length && (
            <Empty />
          )}
        </div>
      </div>

      <aside className="panel">
        {current ? (
          <>
            <div className="panel-head seat-detail-head">
              <div style={{ minWidth: 0 }}>
                <div className="seat-detail-title">
                  <span className="badge gold">
                    {current.kind === "hot_money" ? "知名游资" : "营业部席位"}
                  </span>
                  <b title={current.name}>{current.short_name || current.name}</b>
                </div>
                {current.name !== current.short_name && (
                  <div className="muted seat-full-name">{current.name}</div>
                )}
              </div>
              <button
                type="button"
                className={`btn ${currentFollow ? "primary" : ""}`}
                onClick={() =>
                  void toggleFollowSeat({
                    seat_id: current.id,
                    seat_kind: current.kind,
                    seat_name: current.short_name || current.name,
                  })
                }
              >
                <Star size={12} fill={currentFollow ? "currentColor" : "none"} />
                {currentFollow ? "已关注" : "关注席位"}
              </button>
            </div>

            <div className="desk-scroll">
              <div className="seat-note-bar">
                {editingNote ? (
                  <form
                    className="seat-note-form"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void saveSeatNote(
                        {
                          seat_id: current.id,
                          seat_kind: current.kind,
                          seat_name: current.short_name || current.name,
                        },
                        noteDraft
                      ).then(() => setEditingNote(false));
                    }}
                  >
                    <input
                      className="input"
                      type="text"
                      maxLength={200}
                      value={noteDraft}
                      onChange={(e) => setNoteDraft(e.target.value)}
                      placeholder="输入自定义备注（如游资绰号、操盘风格）..."
                      autoFocus
                    />
                    <button type="submit" className="btn primary">
                      <Check size={12} /> 保存
                    </button>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => {
                        setEditingNote(false);
                        setNoteDraft(currentFollow?.note ?? "");
                      }}
                    >
                      取消
                    </button>
                  </form>
                ) : (
                  <div className="seat-note-display">
                    <span className={currentFollow?.note ? "" : "muted"}>
                      备注：{currentFollow?.note || "未添加自定义备注"}
                    </span>
                    <button
                      type="button"
                      className="btn-link"
                      onClick={() => setEditingNote(true)}
                    >
                      <Pencil size={11} />{" "}
                      {currentFollow?.note ? "编辑备注" : "添加备注"}
                    </button>
                  </div>
                )}
              </div>

              {current.classic && (
                <div className="seat-classic-bar">
                  <span className="seat-classic-label">
                    <Award size={12} className="gold" /> 经典代表作
                  </span>
                  <button
                    type="button"
                    className="btn-link"
                    data-stock-code={current.classic.code} data-stock-name={current.classic.name}
                    onClick={() => jumpToFocusStock(current.classic!.code)}
                  >
                    {current.classic.name} ({current.classic.code}) ·{" "}
                    <span className="gold">{current.classic.pattern}</span>{" "}
                    <ArrowUpRight size={11} />
                  </button>
                </div>
              )}

              <div className="seat-kpi-grid">
                <div className="seat-kpi">
                  <div className="seat-kpi-label">当日净额</div>
                  <div className="seat-kpi-val mono">
                    <Amount n={current.today_net} />
                  </div>
                  <div className="seat-kpi-sub mono">
                    {current.today_count > 0
                      ? `出手 ${current.today_count} 股`
                      : "当日未上榜"}
                  </div>
                </div>
                <div className="seat-kpi">
                  <div className="seat-kpi-label">近 30 笔净额</div>
                  <div className="seat-kpi-val mono">
                    <Amount n={current.recent_net} />
                  </div>
                  <div className="seat-kpi-sub mono">
                    历史总上榜 {current.total_count} 次
                  </div>
                </div>
                <div className="seat-kpi">
                  <div className="seat-kpi-label">买方次日胜率</div>
                  <div
                    className={`seat-kpi-val mono ${
                      current.win_rate == null
                        ? ""
                        : current.win_rate >= 50
                          ? "up"
                          : "down"
                    }`}
                  >
                    {current.win_rate == null
                      ? "—"
                      : `${current.win_rate.toFixed(1)}%`}
                  </div>
                  <div className="seat-kpi-sub mono">
                    有效样本 {current.next_samples} 笔
                  </div>
                </div>
                <div className="seat-kpi">
                  <div className="seat-kpi-label">次日均溢价</div>
                  <div
                    className={`seat-kpi-val mono ${pctClass(current.avg_next_pct)}`}
                  >
                    {current.avg_next_pct == null
                      ? "—"
                      : fmtPct(current.avg_next_pct)}
                  </div>
                  <div className="seat-kpi-sub mono">
                    上榜涨停率{" "}
                    {current.limit_up_rate == null
                      ? "—"
                      : `${current.limit_up_rate.toFixed(0)}%`}
                  </div>
                </div>
              </div>

              {current.peers?.length > 0 && (
                <div className="seat-peers">
                  <h4>近期买方同车席位</h4>
                  <div className="desk-tags desk-indent">
                    {current.peers.map((p) => (
                      <button
                        type="button"
                        key={p.id}
                        className="badge peer-chip"
                        title={p.name}
                        onClick={() => setSelectedSeatId(p.id)}
                      >
                        {p.short_name || p.name} ×{p.count}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div className="seat-ops-head">
                <h4>每日操作流水 · {current.ops.length} 笔</h4>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <div className="seg-group">
                    {(
                      [
                        ["all", "全部"],
                        ["buy", "净买"],
                        ["sell", "净卖"],
                      ] as const
                    ).map(([id, label]) => (
                      <button
                        key={id}
                        type="button"
                        className={`seg-btn ${opDir === id ? "active" : ""}`}
                        onClick={() => setOpDir(id)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  <input
                    className="input"
                    type="search"
                    aria-label="筛选操作股票"
                    value={opQuery}
                    onChange={(e) => setOpQuery(e.target.value)}
                    placeholder="筛股票..."
                    style={{ width: 96, height: 24, fontSize: 11 }}
                  />
                </div>
              </div>

              {groupedOps.length === 0 ? (
                <Empty text="当前筛选下暂无该席位操作记录" />
              ) : (
                groupedOps.map((g) => (
                  <div key={g.day} className="seat-day-group">
                    <div className="seat-day-head mono">
                      <b>{g.day}</b>
                      <span className="muted">{g.ops.length} 笔</span>
                      <span style={{ marginLeft: "auto" }}>
                        日净额 <Amount n={g.dayNet} />
                      </span>
                    </div>
                    <div className="seat-day-rows">
                      {g.ops.map((op, i) => (
                        <div
                          key={`${g.day}-${op.code}-${op.days}-${i}`}
                          className="seat-op-row"
                          role="button"
                          data-stock-code={op.code} data-stock-name={op.name}
                          {...rowAction(() => jumpToFocusStock(op.code))}
                        >
                          <div className="seat-op-stock">
                            <b>{op.name}</b>{" "}
                            <small className="mono">{op.code}</small>{" "}
                            <span className="badge">{op.days}日</span>
                            {op.limit_up && (
                              <span className="badge up">涨停</span>
                            )}
                          </div>
                          <div className="seat-op-metrics mono">
                            <span className={pctClass(op.pct)} title="上榜日涨跌幅">
                              {op.pct == null ? "—" : fmtPct(op.pct)}
                            </span>
                            <span className="seat-op-net" title="席位净买额">
                              <Amount n={op.net} />
                            </span>
                            <span
                              className={`seat-op-next ${pctClass(op.next_pct)}`}
                              title="紧邻下一交易日复权涨跌幅"
                            >
                              {op.next_pct == null
                                ? "次日 —"
                                : `次日 ${fmtPct(op.next_pct)}`}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ))
              )}

              <p className="desk-caption">
                次日涨跌幅基于加密库前复权日 K 线计算，严格截止所选日期防未来函数；买方胜率仅统计净买入笔数。
              </p>
            </div>
          </>
        ) : (
          <Empty text="点击左侧任意营业部或游资查看每日操作记录" />
        )}
      </aside>
    </div>
  );
}

export function DragonWorkbench() {
  const {
    dragonTab,
    setDragonTab,
    selectedDate,
    health,
    wsStatus,
    followedSeatMap,
  } = useHub();
  const dragons = useDragons();
  const seatsData = useSeats();

  const followedActiveToday = useMemo(() => {
    const items = seatsData.views[0]?.items ?? [];
    return items.filter((s) => followedSeatMap.has(s.id) && s.today_count > 0)
      .length;
  }, [seatsData.views, followedSeatMap]);

  return (
    <section className="insight workbench-shell" data-testid="dragon-workbench">
      <div className="workbench-bar">
        <div className="seg-group" role="tablist" aria-label="龙虎榜视角">
          <button
            type="button"
            role="tab"
            aria-selected={dragonTab === "board"}
            className={`seg-btn ${dragonTab === "board" ? "active" : ""}`}
            onClick={() => setDragonTab("board")}
          >
            每日榜单
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={dragonTab === "seats"}
            className={`seg-btn ${dragonTab === "seats" ? "active" : ""}`}
            onClick={() => setDragonTab("seats")}
          >
            席位追踪
            {followedActiveToday > 0 && (
              <span className="tab-pill up">出手 {followedActiveToday}</span>
            )}
          </button>
        </div>
        <div className="desk-right mono" style={{ fontSize: 11 }}>
          同花顺龙虎与席位 · {selectedDate || health?.trade_date || ""} ·{" "}
          {selectedDate
            ? "历史复盘"
            : wsStatus === "connected"
              ? "盘后自动更新"
              : "连接中断"}
        </div>
      </div>

      {dragonTab === "board" ? (
        <DragonBoardView dragons={dragons} />
      ) : (
        <SeatTrackerView seatsData={seatsData} />
      )}
    </section>
  );
}

export function AuctionDesk() {
  const { selectedDate, health, wsStatus, jumpToFocusStock } = useHub();
  const { day, views, message } = useView<Auction>("auction");
  const snap = views[0],
    pool = usePool();
  const [query, setQuery] = useState(""),
    [only, setOnly] = useState(false),
    [signal, setSignal] = useState("events");
  const [picked, pick] = useState(""),
    [order, setOrder] = useState("time");
  const [limit, setLimit] = useState(300);
  useEffect(() => setLimit(300), [day, signal, query, only, order]);
  const data = useMemo(() => {
    const signals = new Map<string, Signal[]>(),
      all = new Map<string, Bid>(),
      counts = new Map<string, Set<string>>();
    for (const r of snap?.items ?? []) all.set(r.code, r);
    for (const ev of snap?.events ?? []) {
      if (!signals.has(ev.code)) signals.set(ev.code, []);
      signals.get(ev.code)!.push(ev);
      if (!all.has(ev.code)) all.set(ev.code, ev);
      if (!counts.has(ev.label)) counts.set(ev.label, new Set());
      counts.get(ev.label)!.add(ev.code);
    }
    const list = [...all.values()].map((r) => ({
      ...r,
      events: signals.get(r.code) || [],
    }));
    return { counts, list, n: signals.size };
  }, [snap]);

  const metric = (r: (typeof data.list)[number]) =>
    order === "time"
      ? r.events[0]?.time || 0
      : order === "amount"
        ? rank(r.amount)
        : order === "ratio"
          ? rank(r.ratio)
          : rank(r.pct);
  const rows = data.list
    .filter(
      (r) =>
        match(r, query) &&
        (!only || pool.has(r.code)) &&
        (signal === "all" ||
          (signal === "events"
            ? r.events.length
            : r.events.some((x) => x.label === signal)))
    )
    .sort((a, b) => metric(b) - metric(a) || rank(b.amount) - rank(a.amount));
  const current = rows.find((r) => r.code === picked) || rows[0];
  const benchmark = snap?.benchmark ?? [];

  return (
    <section className="insight workbench-shell" data-testid="auction-workbench">
      <div className="workbench-bar">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <strong style={{ fontSize: 13 }}>集合竞价异动与终态</strong>
          <span className="badge gold mono">09:15 – 09:25</span>
        </div>
        <div className="desk-right mono" style={{ fontSize: 11 }}>
          同花顺竞价 · {selectedDate || health?.trade_date || ""} ·{" "}
          {selectedDate
            ? "历史复盘"
            : wsStatus === "connected"
              ? "自动更新"
              : "连接中断"}
        </div>
      </div>

      {!snap ? (
        <div className="panel" style={{ flex: 1 }}>
          <Empty text={message || day + " 暂无竞价数据，等待交易日采集"} />
        </div>
      ) : (
        <div className="desk-grid">
          <div className="panel">
            <div className="desk-tools">
              <input
                className="input"
                type="search"
                aria-label="竞价搜索"
                placeholder="名称或代码"
                value={query}
                onChange={(e) => setQuery(e.target.value.trim())}
              />
              <select
                aria-label="异动类型"
                value={signal}
                onChange={(e) => setSignal(e.target.value)}
              >
                <option value="events">全部异动 · {data.n}</option>
                <option value="all">所有股票 · {data.list.length}</option>
                {[...data.counts].map(([k, v]) => (
                  <option key={k} value={k}>
                    {k} · {v.size}
                  </option>
                ))}
              </select>
              <select
                aria-label="竞价排序"
                value={order}
                onChange={(e) => setOrder(e.target.value)}
              >
                <option value="time">最新异动</option>
                <option value="amount">竞价金额 ↓</option>
                <option value="ratio">量比 ↓</option>
                <option value="pct">高开幅度 ↓</option>
              </select>
              <Scope on={only} set={setOnly} />
              <Count n={rows.length} />
            </div>
            <div className="desk-caption">
              {day} ·{" "}
              {snap.final
                ? "终态"
                : snap.items.length
                  ? "竞价中 · 暂定"
                  : "仅异动记录"}{" "}
              · {snap.items.length.toLocaleString()} 只快照 ·{" "}
              {snap.events.length} 条异动
              {!snap.events_complete && "（分批更新中）"}
            </div>
            <div className="desk-scroll">
              <table>
                <thead>
                  <tr>
                    <th>股票</th>
                    <th>最新信号</th>
                    <th>竞价涨幅</th>
                    <th>竞价金额</th>
                    <th>量比</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.slice(0, limit).map((r) => (
                    <tr
                      key={r.code}
                      className={r === current ? "picked" : ""}
                      data-stock-code={r.code} data-stock-name={r.name}
                      title="单击联动详情，双击或回车查看个股"
                      {...rowAction(() => pick(r.code), current === r, () => jumpToFocusStock(r.code))}
                    >
                      <td>
                        <b>{r.name}</b> <small className="mono">{r.code}</small>
                      </td>
                      <td>
                        {r.events[0]?.label || "—"}{" "}
                        {r.events.length > 1 && <small>×{r.events.length}</small>}
                      </td>
                      <td className={`mono ${pctClass(r.pct)}`}>{fmtPct(r.pct)}</td>
                      <td className="mono">{money(r.amount, false)}</td>
                      <td className="mono">{val(r.ratio)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!rows.length && <Empty />}
              {rows.length > limit && (
                <div className="desk-caption">
                  <button
                    type="button"
                    className="btn"
                    onClick={() => setLimit((n) => n + 300)}
                  >
                    继续显示 · 还有 {rows.length - limit} 只
                  </button>
                </div>
              )}
            </div>
          </div>
          <aside className="panel">
            {current && (
              <>
                <div className="panel-head">
                  <b data-stock-code={current.code} data-stock-name={current.name}>
                    {current.name} · <span className="mono">{current.code}</span>
                  </b>
                  <Jump code={current.code} name={current.name} />
                </div>
                <div className="desk-scroll">
                  <div className="desk-record">
                    <small className="mono">
                      {current.observed?.slice(11, 19) || day} ·{" "}
                      {snap.items.some((r) => r.code === current.code)
                        ? "竞价快照"
                        : "信号匹配值"}
                    </small>
                    <div className={"desk-value mono " + pctClass(current.pct)}>
                      {fmtPrice(current.price)}　{fmtPct(current.pct)}
                    </div>
                    <dl className="mono">
                      <dt>竞价金额</dt>
                      <dd>{money(current.amount, false)}</dd>
                      <dt>未匹配量</dt>
                      <dd>{val(current.unmatched)}</dd>
                      <dt>竞价量比</dt>
                      <dd>{val(current.ratio)}</dd>
                      <dt>竞价换手</dt>
                      <dd>
                        {current.turnover == null
                          ? "—"
                          : val(current.turnover) + "%"}
                      </dd>
                    </dl>
                  </div>
                  <h4>异动时间线 · {current.events.length}</h4>
                  {current.events.map((ev, i) => (
                    <div key={i} className="desk-event">
                      <span className="mono">{clock(ev.time)}</span>
                      <b>{ev.label}</b>
                      <span className={`mono ${pctClass(ev.pct)}`}>
                        {fmtPct(ev.pct)}
                      </span>
                      <small className="mono">
                        匹配价 {fmtPrice(ev.price)} · {money(ev.amount, false)}
                      </small>
                    </div>
                  ))}
                  {benchmark.length > 0 && (
                    <>
                      <h4>短线风向标</h4>
                      <div className="desk-tags desk-indent">
                        {benchmark.map((s, i) => (
                          <button
                            type="button"
                            className="badge"
                            key={i}
                            onClick={() => {
                              setSignal("all");
                              setOnly(false);
                              setQuery(s.ticker);
                              pick(s.ticker);
                            }}
                          >
                            {s.name}
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                  <p className="desk-caption">
                    同股多条事件分别保留，匹配金额不累加。
                  </p>
                </div>
              </>
            )}
          </aside>
        </div>
      )}
    </section>
  );
}

export function SectorsDesk() {
  const themes = useView<View & { items: Theme[] }>("sectors");
  const quotes = useView<View & { items: Pulse[]; live?: boolean }>("pulse");
  const auction = useView<Auction>("auction");
  const { jumpToFocusStock } = useHub(),
    pool = usePool();
  const [kind, setKind] = useState("cn_concept"),
    [query, setQuery] = useState(""),
    [pick, setPick] = useState(""),
    [only, setOnly] = useState(false);
  const [order, setOrder] = useState<
    "up" | "avg" | "bid" | "broken" | "active"
  >("up");
  const pulse = quotes.views[0],
    map = themes.views[0],
    snap = auction.views[0];
  const model = useMemo(() => {
    const market = new Map(pulse?.items.map((r) => [r.code, r]));
    const prices = new Map(snap?.items.map((r) => [r.code, r]));
    const signal = new Set(
      snap?.events.filter((r) => r.label === "竞价抢筹").map((r) => r.code)
    );
    const sectors = (map?.items || [])
      .filter((g) => g.kind === kind)
      .map((g) => {
        let up = 0,
          broken = 0,
          active = 0,
          bid = 0,
          total = 0,
          n = 0,
          red = 0,
          bids = 0;
        for (const code of g.codes) {
          const q = market.get(code);
          if (q?.up) up++;
          if (q?.broken) broken++;
          if (q?.pct != null) {
            total += q.pct;
            n++;
            if (q.pct > 0) red++;
          }
          if (pool.has(code)) active++;
          if (signal.has(code)) bid++;
          if ((prices.get(code)?.pct ?? 0) > 0) bids++;
        }
        return {
          ...g,
          up,
          broken,
          active,
          bid,
          avg: n ? total / n : null,
          n,
          red,
          bids,
        };
      });
    return { market, prices, signal, sectors };
  }, [map, pulse, snap, kind, pool]);
  const groups = model.sectors
    .filter(
      (g) =>
        !query ||
        g.name.includes(query) ||
        g.codes.some(
          (c) => c.includes(query) || model.market.get(c)?.name.includes(query)
        )
    )
    .sort(
      (a, b) => rank(b[order]) - rank(a[order]) || rank(b.avg) - rank(a.avg)
    );
  const g = groups.find((s) => s.id === pick) || groups[0];
  const members = (g?.codes || [])
    .filter((c) => !only || pool.has(c))
    .map((c) => ({ code: c, q: model.market.get(c), b: model.prices.get(c) }))
    .sort(
      (a, b) =>
        rank(pulse ? b.q?.pct : b.b?.pct) - rank(pulse ? a.q?.pct : a.b?.pct)
    );
  const missing = themes.message || quotes.message;
  if (!map) {
    return (
      <div className="panel" style={{ flex: 1 }}>
        <Empty text={missing || "该日期暂无可用的历史板块成分"} />
      </div>
    );
  }
  return (
    <div className="insight desk-grid sectors-desk">
      <div className="panel">
        <div className="desk-tools">
          <Search query={query} set={setQuery} placeholder="板块、股票或代码" />
          <select
            aria-label="板块类型"
            value={kind}
            onChange={(e) => {
              setKind(e.target.value);
              setPick("");
            }}
          >
            <option value="cn_concept">概念</option>
            <option value="industry">行业</option>
            <option value="region">地域</option>
            <option value="tszs">特色</option>
          </select>
          <select
            aria-label="板块排序"
            value={order}
            onChange={(e) => setOrder(e.target.value as typeof order)}
          >
            <option value="up">涨停数 ↓</option>
            <option value="avg">等权涨幅 ↓</option>
            <option value="bid">竞价抢筹 ↓</option>
            <option value="active">焦点数 ↓</option>
            <option value="broken">炸板数 ↓</option>
          </select>
          <Count n={groups.length} />
        </div>
        <div className="desk-caption">
          成分 {map.day} ·{" "}
          {pulse
            ? (pulse.live ? "实时行情 " : "收盘行情 ") + pulse.day
            : "暂无当日行情"}{" "}
          · {snap ? "竞价 " + snap.day : "暂无竞价"}
        </div>
        <div className="desk-scroll">
          <table>
            <thead>
              <tr>
                <th>板块</th>
                <th>等权涨幅</th>
                <th>涨停</th>
                <th>炸板</th>
                <th>抢筹</th>
                <th>焦点</th>
              </tr>
            </thead>
            <tbody>
              {groups.map((s) => (
                <tr
                  key={s.id}
                  className={s === g ? "picked" : ""}
                  {...rowAction(() => setPick(s.id), s === g)}
                >
                  <td>
                    <b>{s.name}</b> <small className="mono">{s.codes.length}</small>
                  </td>
                  <td className={`mono ${pctClass(s.avg)}`}>{fmtPct(s.avg)}</td>
                  <td className={`mono ${s.up ? "up" : ""}`}>{s.n ? s.up : "—"}</td>
                  <td className="mono">{s.n ? s.broken : "—"}</td>
                  <td className="mono">{snap ? s.bid : "—"}</td>
                  <td className="mono">{s.active}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!groups.length && <Empty />}
        </div>
      </div>
      <aside className="panel">
        {g && (
          <>
            <div className="panel-head">
              <b>
                {g.name} · <span className="mono">{members.length}</span>
              </b>
              <Scope on={only} set={setOnly} />
            </div>
            <div className="desk-caption">
              上涨 {g.red} / {g.n} 只有效报价 · 竞价高开{" "}
              {snap?.items.length ? g.bids : "—"} 只
            </div>
            <div className="desk-scroll">
              <table>
                <thead>
                  <tr>
                    <th>成分股</th>
                    <th>竞价</th>
                    <th>涨幅</th>
                    <th>成交额</th>
                  </tr>
                </thead>
                <tbody>
                  {members.map(({ code, q, b }) => (
                    <tr key={code}
                      data-stock-code={code} data-stock-name={q?.name || b?.name}
                      {...rowAction(() => jumpToFocusStock(code))}
                    >
                      <td>
                        <b>{q?.name || b?.name || code}</b>{" "}
                        {pool.has(code) && <span className="gold">★</span>}
                        {model.signal.has(code) && (
                          <small className="up"> 抢筹</small>
                        )}
                        <div className="muted mono">{code}</div>
                      </td>
                      <td className={`mono ${pctClass(b?.pct)}`}>{fmtPct(b?.pct)}</td>
                      <td className={`mono ${pctClass(q?.pct)}`}>{fmtPct(q?.pct)}</td>
                      <td className="mono">{money(q?.amount, false)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!members.length && <Empty />}
            </div>
            <div className="desk-caption">
              ★ 焦点池 · 点击股票查看详情 · 等权涨幅按有效成分计算
            </div>
          </>
        )}
      </aside>
    </div>
  );
}

export function AuctionRail({ focusOnly }: { focusOnly: boolean }) {
  const { jumpToFocusStock } = useHub();
  const { views, message } = useView<Auction>("auction");
  const pool = usePool();
  const list =
    views[0]?.events
      .filter(
        (r, i, all) =>
          (!focusOnly || pool.has(r.code)) &&
          (i === 0 ||
            r.time !== all[i - 1].time ||
            r.code !== all[i - 1].code ||
            r.type !== all[i - 1].type)
      )
      .slice(0, 80) ?? [];
  if (!list.length) return <Empty text={message || "暂无竞价异动"} />;
  return (
    <>
      {list.map((r, i) => (
        <div
          key={i}
          className="alert-row"
          role="button"
          data-stock-code={r.code} data-stock-name={r.name}
          {...rowAction(() => jumpToFocusStock(r.code))}
        >
          <div className="alert-top">
            <b className="gold">{r.label}</b>
            <span className="mono muted">{clock(r.time)}</span>
          </div>
          <div className="alert-mid">
            <b>
              {r.name} <small className="muted mono">{r.code}</small>
            </b>
            <span className={`mono ${pctClass(r.pct)}`}>{fmtPct(r.pct)}</span>
          </div>
          <div className="alert-detail mono">
            匹配 {fmtPrice(r.price)} · {money(r.amount, false)}
          </div>
        </div>
      ))}
    </>
  );
}
