import { useEffect, useMemo, useRef, useState } from "react";
import { Search } from "lucide-react";
import { useHub } from "../context/HubContext";
import { fmtPct } from "../utils/format";

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
}

interface CmdItem {
  id: string;
  kind: string;
  gold?: boolean;
  title: string;
  sub: string;
  run: () => void;
}

export function CommandPalette({ open, onClose }: CommandPaletteProps) {
  const { focusList, setActiveView, jumpToFocusStock } = useHub();
  const [query, setQuery] = useState("");
  const [idx, setIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setIdx(0);
      setTimeout(() => inputRef.current?.focus(), 10);
    }
  }, [open]);

  const items = useMemo<CmdItem[]>(() => {
    const q = query.trim();
    const ql = q.toLowerCase();

    const pages: CmdItem[] = [
      { id: "p-market", kind: "工作台", title: "全市场行情总览", sub: "⌘1", run: () => setActiveView("market") },
      { id: "p-sent", kind: "工作台", title: "市场情绪监控", sub: "⌘2", run: () => setActiveView("sentiment") },
      { id: "p-sec", kind: "工作台", title: "题材板块监控", sub: "⌘3", run: () => setActiveView("sectors") },
      { id: "p-focus", kind: "工作台", title: "涨停焦点 L3 全量盘口", sub: "⌘4", run: () => setActiveView("focus") },
      { id: "p-alpha", kind: "工作台", title: "AI 选股推荐子模块", sub: "⌘5", run: () => setActiveView("alpha") },
      { id: "p-set", kind: "系统", title: "远程连接与 Keychain 设置", sub: "⌘,", run: () => setActiveView("settings") },
    ];

    const stocks: CmdItem[] = focusList.map((s) => ({
      id: `s-${s.code}`,
      kind: "L3 焦点股",
      gold: true,
      title: `${s.name || s.code}  ${s.code}`,
      sub: `${s.industry || "焦点池"} · ${fmtPct(s.quote?.pct_change)}`,
      run: () => jumpToFocusStock(s.code),
    }));

    const merged = [...stocks, ...pages];
    const filtered = ql
      ? merged.filter((it) => `${it.title} ${it.sub}`.toLowerCase().includes(ql))
      : merged;

    // Allow jumping directly to any valid 6-digit A-share code on demand (FetchFocusOnDemand)
    if (/^\d{6}$/.test(q) && !filtered.some((it) => it.id === `s-${q}`)) {
      filtered.unshift({
        id: `adhoc-${q}`,
        kind: "按需直达 L3",
        gold: true,
        title: `拉取个股 ${q} 实时五档与分笔`,
        sub: "FetchFocusOnDemand",
        run: () => jumpToFocusStock(q),
      });
    }

    return filtered;
  }, [query, focusList, setActiveView, jumpToFocusStock]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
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
        items[idx].run();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, items, idx, onClose]);

  if (!open) return null;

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
            placeholder="输入任意 6 位股票代码、焦点股名称或工作台..."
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
                onClick={() => {
                  it.run();
                  onClose();
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span className={`badge ${it.gold ? "gold" : ""}`}>{it.kind}</span>
                  <span>{it.title}</span>
                </div>
                <span className="mono muted" style={{ fontSize: 11 }}>
                  {it.sub}
                </span>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
