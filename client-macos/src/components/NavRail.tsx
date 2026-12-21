import {
  Activity,
  Crosshair,
  Layers,
  LayoutGrid,
  Settings,
  Sparkles,
} from "lucide-react";
import { useHub } from "../context/HubContext";
import type { WorkbenchId } from "../types/api";

const MAIN_ITEMS: Array<{
  id: WorkbenchId;
  label: string;
  title: string;
  Icon: typeof LayoutGrid;
}> = [
  { id: "market", label: "总览", title: "全市场行情总览 (⌘1)", Icon: LayoutGrid },
  { id: "sentiment", label: "情绪", title: "市场情绪监控 (⌘2)", Icon: Activity },
  { id: "sectors", label: "板块", title: "题材板块监控 (⌘3)", Icon: Layers },
  { id: "focus", label: "焦点", title: "涨停焦点 L3 全量盘口 (⌘4)", Icon: Crosshair },
  { id: "alpha", label: "荐股", title: "AI 选股推荐子模块 (⌘5)", Icon: Sparkles },
];

export function NavRail() {
  const { activeView, setActiveView } = useHub();

  return (
    <nav className="nav-rail" aria-label="主工作台导航">
      <div className="nav-group">
        {MAIN_ITEMS.map(({ id, label, title, Icon }) => (
          <button
            key={id}
            type="button"
            className={`nav-item ${activeView === id ? "active" : ""}`}
            onClick={() => setActiveView(id)}
            title={title}
          >
            <Icon size={16} strokeWidth={1.75} />
            <span>{label}</span>
          </button>
        ))}
      </div>

      <div className="nav-group">
        <button
          type="button"
          className={`nav-item ${activeView === "settings" ? "active" : ""}`}
          onClick={() => setActiveView("settings")}
          title="远程服务端与 Keychain 设置 (⌘,)"
        >
          <Settings size={16} strokeWidth={1.75} />
          <span>设置</span>
        </button>
      </div>
    </nav>
  );
}
