import { useEffect, useMemo, useRef, useState } from "react";
import { Search } from "lucide-react";
import { useSeats } from "./InsightDesk";
import { useHub } from "../context/HubContext";
import { resetAllPanelLayouts } from "../services/layout";
import { fmtPct } from "../utils/format";

interface CommandPaletteProps {
  open: boolean;
  initialQuery: string;
  onClose: () => void;
}

interface CmdItem {
  id: string;
  kind: string;
  gold?: boolean;
  code?: string;
  name?: string;
  title: string;
  sub: string;
  run: () => void;
}

function CommandPaletteDialog({ onClose, initialQuery }: CommandPaletteProps) {
  const {
    focusList,
    followedSeats,
    followedSeatMap,
    setActiveView,
    setSectorTab,
    openDragonBoard,
    openSeatTracker,
    jumpToFocusStock,
    showToast,
  } = useHub();
  const seatsData = useSeats();
  const [query, setQuery] = useState(initialQuery);
  const [recent] = useState<string[]>(() => {
    try { return JSON.parse(localStorage.getItem("sa.recent") || "[]"); }
    catch { return []; }
  });
  const select = (it: CmdItem) => {
    if (!it.id.startsWith("act-")) {
      localStorage.setItem("sa.recent", JSON.stringify([it.id, ...recent.filter(id => id !== it.id)].slice(0, 5)));
    }
    it.run();
    onClose();
  };
  const [idx, setIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  const items = useMemo<CmdItem[]>(() => {
    const q = query.trim();
    const ql = q.toLowerCase();

    const pages: CmdItem[] = [
      { id: "p-market", kind: "工作台", title: "全市场行情总览", sub: "⌘1", run: () => setActiveView("market") },
      { id: "p-auction", kind: "工作台", title: "集合竞价异动与终态", sub: "⌘2", run: () => setActiveView("auction") },
      { id: "p-sent", kind: "工作台", title: "市场情绪周期监控", sub: "⌘3", run: () => setActiveView("sentiment") },
      {
        id: "p-sec-link",
        kind: "工作台",
        title: "板块联动 · 同花顺概念行业",
        sub: "⌘4",
        run: () => {
          setSectorTab("linkage");
          setActiveView("sectors");
        },
      },
      {
        id: "p-sec-flow",
        kind: "工作台",
        title: "板块主力资金流排行",
        sub: "⌘4",
        run: () => {
          setSectorTab("flow");
          setActiveView("sectors");
        },
      },
      { id: "p-focus", kind: "工作台", title: "涨停焦点 L3 全量盘口", sub: "⌘5", run: () => setActiveView("focus") },
      {
        id: "p-dragon-board",
        kind: "工作台",
        title: "龙虎榜 · 每日榜单与买五卖五",
        sub: "⌘6",
        run: () => openDragonBoard(),
      },
      {
        id: "p-dragon-seats",
        kind: "工作台",
        title: "龙虎榜 · 席位追踪与知名游资",
        sub: "⌘6",
        run: () => openSeatTracker(),
      },
      { id: "p-alpha", kind: "工作台", title: "AI 选股推荐", sub: "⌘7", run: () => setActiveView("alpha") },
      { id: "p-set", kind: "系统", title: "连接与偏好设置", sub: "⌘,", run: () => setActiveView("settings") },
      {
        id: "act-reset-layout",
        kind: "布局",
        title: "重置所有页面分栏宽度为默认",
        sub: "双击分隔条也可单独恢复",
        run: () => {
          resetAllPanelLayouts();
          showToast("已恢复所有页面默认分栏宽度");
        },
      },
    ];

    const seenSeats = new Set<string>();
    const seatItems: CmdItem[] = [];
    for (const fs of followedSeats) {
      seenSeats.add(fs.seat_id);
      seatItems.push({
        id: `seat-${fs.seat_id}`,
        kind: fs.seat_kind === "hot_money" ? "★ 游资" : "★ 席位",
        gold: true,
        title: fs.seat_name || fs.seat_id,
        sub: fs.note || "已关注席位 · 查看每日操作",
        run: () => openSeatTracker(fs.seat_id),
      });
    }
    for (const s of seatsData.views[0]?.items ?? []) {
      if (seenSeats.has(s.id)) continue;
      if (!ql && seatItems.length >= 16) break;
      const f = followedSeatMap.get(s.id);
      seatItems.push({
        id: `seat-${s.id}`,
        kind: s.kind === "hot_money" ? "知名游资" : "营业部",
        gold: Boolean(f),
        title: s.short_name || s.name,
        sub: [f?.note, s.name !== s.short_name ? s.name : "", s.today_count ? `当日出手 ${s.today_count} 股` : `历史 ${s.total_count} 次`]
          .filter(Boolean)
          .join(" · "),
        run: () => openSeatTracker(s.id),
      });
    }

    const stocks: CmdItem[] = focusList.map((s) => ({
      id: `s-${s.code}`,
      kind: "焦点股", code: s.code, name: s.name,
      gold: true,
      title: `${s.name || s.code}  ${s.code}`,
      sub: `${s.industry || "焦点池"} · ${fmtPct(s.quote?.pct_change)}`,
      run: () => jumpToFocusStock(s.code),
    }));

    const all = [...pages, ...seatItems, ...stocks];
    const previous = recent.flatMap(id => {
      const item = all.find(i => i.id === id);
      if (item) return [{ ...item, kind: "最近" }];
      if (/^adhoc-\d{6}$/.test(id)) {
        const code = id.slice(6);
        return [{ id, code, title: code, kind: "最近", sub: "查看个股", run: () => jumpToFocusStock(code) }];
      }
      return [];
    });
    const merged = ql ? all : [...pages, ...seatItems.slice(0, 6), ...stocks.slice(0, 30)];
    const filtered = ql
      ? merged.filter((it) => `${it.title} ${it.sub}`.toLowerCase().includes(ql))
      : [...previous, ...merged.filter(item => !recent.includes(item.id))];

    // Allow jumping directly to any valid 6-digit A-share code on demand (按代码打开)
    if (/^\d{6}$/.test(q) && !filtered.some((it) => it.id === `s-${q}`)) {
      filtered.unshift({
        id: `adhoc-${q}`,
        kind: "个股", code: q,
        gold: true,
        title: `查看个股 ${q}`,
        sub: "按代码打开",
        run: () => jumpToFocusStock(q),
      });
    }

    if (/^\d+$/.test(q)) filtered.sort((a,b) => Number(!!b.code?.startsWith(q)) - Number(!!a.code?.startsWith(q)));
    return filtered.slice(0, 50);
  }, [
    query,
    recent,
    focusList,
    followedSeats,
    followedSeatMap,
    seatsData.views,
    setActiveView,
    setSectorTab,
    openDragonBoard,
    openSeatTracker,
    jumpToFocusStock,
    showToast,
  ]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing || e.defaultPrevented || document.querySelector(".stock-menu")) return;
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      } else if (e.key === "ArrowDown" && items.length > 0) {
        e.preventDefault();
        setIdx((i) => (i + 1) % items.length);
      } else if (e.key === "ArrowUp" && items.length > 0) {
        e.preventDefault();
        setIdx((i) => (i - 1 + items.length) % items.length);
      } else if (e.key === "Enter" && items[idx]) {
        e.preventDefault();
        select(items[idx]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [items, idx, onClose]);

  useEffect(() => {
    document.querySelector(".cmdk-item.active")?.scrollIntoView({ block: "nearest" });
  }, [idx]);
  return (
    <div
      className="cmdk-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="cmdk-dialog" role="dialog" aria-label="全局快速跳转">
        <div className="cmdk-input-wrap">
          <Search size={14} className="muted" />
          <input
            ref={inputRef}
            className="cmdk-input"
            type="text"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setIdx(0);
            }}
            placeholder="输入 6 位代码、焦点股、营业部席位、游资或工作台..."
            autoComplete="off"
          />
          <span className="kbd">ESC</span>
        </div>

        <div className="cmdk-results">
          {items.length === 0 ? (
            <div className="empty-state" style={{ padding: 18 }}>
              无匹配项（输入 6 位代码可直接按需拉取任意 A 股 L3 盘口）
            </div>
          ) : (
            items.map((it, i) => (
              <div
                key={it.id}
                className={`cmdk-item ${i === idx ? "active" : ""}`}
                data-stock-code={it.code} data-stock-name={it.name}
                onMouseMove={() => setIdx(i)}
                onClick={() => select(it)}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                  <span className={`badge ${it.gold ? "gold" : ""}`}>{it.kind}</span>
                  <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {it.title}
                  </span>
                </div>
                <span className="mono muted" style={{ fontSize: 11, flexShrink: 0, maxWidth: 220, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {it.sub}
                </span>
              </div>
            ))
          )}
        </div>
        <div className="palette-guide">↑ ↓ 选择　 回车打开　 右键股票查看更多操作</div>
      </div>
    </div>
  );
}

export function CommandPalette(props: CommandPaletteProps) {
  return props.open ? <CommandPaletteDialog {...props} /> : null;
}
