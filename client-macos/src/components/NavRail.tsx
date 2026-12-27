import {
  Activity,
  Crosshair,
  Flame,
  Landmark,
  Layers,
  LayoutGrid,
  Settings,
  Sparkles,
} from "lucide-react";
import { useHub } from "../context/HubContext";
import type { NavWorkbenchId } from "../types/api";

const MAIN_ITEMS: Array<{
  id: NavWorkbenchId;
  label: string;
  title: string;
  Icon: typeof LayoutGrid;
}> = [
  { id: "market", label: "总览", title: "全市场行情总览 (⌘1)", Icon: LayoutGrid },
  { id: "auction", label: "竞价", title: "集合竞价异动与终态工作台 (⌘2)", Icon: Flame },
  { id: "sentiment", label: "情绪", title: "市场情绪周期监控 (⌘3)", Icon: Activity },
  { id: "sectors", label: "板块", title: "板块联动与主力资金流 (⌘4)", Icon: Layers },
  { id: "focus", label: "焦点", title: "涨停焦点 L3 全量盘口 (⌘5)", Icon: Crosshair },
  { id: "dragon", label: "龙虎", title: "龙虎榜与席位追踪 (⌘6)", Icon: Landmark },
  { id: "alpha", label: "荐股", title: "AI 选股推荐子模块 (⌘7)", Icon: Sparkles },
];

export function NavRail() {
  const { activeView, setActiveView } = useHub();

  return (
    <nav
      className="nav-rail"
      aria-label="主工作台导航"
      onKeyDown={(event) => {
        if (event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return;
        const buttons = Array.from(event.currentTarget.querySelectorAll("button"));
        const current = buttons.indexOf(event.target as HTMLButtonElement);
        if (current === -1) return;
        const destinations: Record<string, number> = {
          ArrowDown: (current + 1) % buttons.length,
          ArrowUp: (current + buttons.length - 1) % buttons.length,
          Home: 0,
          End: buttons.length - 1,
        };
        const next = destinations[event.key];
        if (next === undefined) return;
        event.preventDefault();
        event.stopPropagation();
        buttons[next].focus();
      }}
    >
      <div className="nav-group">
        {MAIN_ITEMS.map(({ id, label, title, Icon }) => (
          <button
            key={id}
            type="button"
            className={`nav-item ${activeView === id ? "active" : ""}`}
            onClick={() => setActiveView(id)}
            title={title}
            aria-current={activeView === id ? "page" : undefined}
          >
            <Icon size={19} strokeWidth={1.75} />
            <span>{label}</span>
          </button>
        ))}
      </div>

      <div className="nav-group">
        <button
          type="button"
          className={`nav-item ${activeView === "settings" ? "active" : ""}`}
          onClick={() => setActiveView("settings")}
          aria-current={activeView === "settings" ? "page" : undefined}
          title="连接与偏好设置 (⌘,)"
        >
          <Settings size={19} strokeWidth={1.75} />
          <span>设置</span>
        </button>
      </div>
    </nav>
  );
}
