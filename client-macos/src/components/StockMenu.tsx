import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ChartCandlestick, ChartNoAxesCombined, Copy, Files, Landmark, Star, StarOff, Type } from "lucide-react";
import { createPortal } from "react-dom";
import { useHub } from "../context/HubContext";
import "./StockMenu.css";

interface StockMenuSession {
  id: number;
  code: string;
  name: string;
  x: number;
  y: number;
}

interface StockMenuAction {
  id: string;
  label: string;
  hint?: string;
  disabled?: boolean;
  run: () => void;
}

type StockMenuEntry = StockMenuAction | { id: string; separator: true };

function isAction(entry: StockMenuEntry): entry is StockMenuAction {
  return !("separator" in entry);
}

function resolveStockTarget(
  target: EventTarget | null
): { code: string; name: string; el: HTMLElement } | null {
  if (!(target instanceof Element)) return null;
  const el = target.closest<HTMLElement>("[data-stock-code]");
  if (!el) return null;
  const code = (el.getAttribute("data-stock-code") ?? "").trim();
  if (!code) return null;
  const name = (el.getAttribute("data-stock-name") ?? "").trim();
  return { code, name, el };
}

async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to the legacy copy path below.
  }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "-9999px";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  } catch {
    return false;
  }
}

export function StockMenu({ onNavigate }: { onNavigate: () => void }) {
  const {
    settings,
    watchlist,
    toggleWatchlist,
    jumpToFocusStock,

    showToast,
  } = useHub();

  const [menu, setMenu] = useState<StockMenuSession | null>(null);
  const [activeIndex, setActiveIndex] = useState(0);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const sessionSeq = useRef(0);
  const ignoreContextMenuUntil = useRef(0);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const isOpen = menu !== null;

  const closeMenu = useCallback((restoreFocus = false) => {
    setMenu(null);
    setActiveIndex(0);
    const trigger = returnFocusRef.current;
    returnFocusRef.current = null;
    if (restoreFocus && trigger && trigger.isConnected) {
      trigger.focus({ preventScroll: true });
    }
  }, []);

  const openMenu = useCallback(
    (code: string, name: string, x: number, y: number, trigger: HTMLElement) => {
      sessionSeq.current += 1;
      returnFocusRef.current = trigger;
      setActiveIndex(0);
      setMenu({ id: sessionSeq.current, code, name, x, y });
    },
    []
  );

  // Event delegation for native right-click and Shift+F10 on any [data-stock-code].
  useEffect(() => {
    const handleContextMenu = (e: MouseEvent) => {
      const target = resolveStockTarget(e.target);
      if (!target) return;
      e.preventDefault();
      if (performance.now() < ignoreContextMenuUntil.current) {
        ignoreContextMenuUntil.current = 0;
        return;
      }
      const rect = target.el.getBoundingClientRect();
      const x = e.clientX === 0 && e.clientY === 0 ? rect.left : e.clientX;
      const y = e.clientX === 0 && e.clientY === 0 ? rect.bottom + 4 : e.clientY;
      openMenu(target.code, target.name, x, y, target.el);
    };

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "F10" || !e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return;
      const target = resolveStockTarget(e.target);
      if (!target) return;
      e.preventDefault();
      ignoreContextMenuUntil.current = performance.now() + 350;
      const rect = target.el.getBoundingClientRect();
      openMenu(target.code, target.name, rect.left, rect.bottom + 4, target.el);
    };

    window.addEventListener("contextmenu", handleContextMenu, true);
    window.addEventListener("keydown", handleKeyDown, true);
    return () => {
      window.removeEventListener("contextmenu", handleContextMenu, true);
      window.removeEventListener("keydown", handleKeyDown, true);
    };
  }, [openMenu]);

  // Close on outside press, focus loss, window blur, scroll, or resize.
  useEffect(() => {
    if (!isOpen) return;
    const isInside = (target: EventTarget | null) =>
      Boolean(target instanceof Node && menuRef.current?.contains(target));

    const handleOutside = (e: Event) => {
      if (!isInside(e.target)) closeMenu();
    };
    const handleBlur = () => closeMenu();
    const handleResize = () => closeMenu();
    const handleScroll = (e: Event) => {
      if (!isInside(e.target)) closeMenu();
    };

    window.addEventListener("pointerdown", handleOutside, true);
    window.addEventListener("mousedown", handleOutside, true);
    window.addEventListener("click", handleOutside, true);
    window.addEventListener("blur", handleBlur);
    window.addEventListener("resize", handleResize);
    window.addEventListener("scroll", handleScroll, true);
    return () => {
      window.removeEventListener("pointerdown", handleOutside, true);
      window.removeEventListener("mousedown", handleOutside, true);
      window.removeEventListener("click", handleOutside, true);
      window.removeEventListener("blur", handleBlur);
      window.removeEventListener("resize", handleResize);
      window.removeEventListener("scroll", handleScroll, true);
    };
  }, [isOpen, closeMenu]);

  const menuId = menu?.id ?? 0;
  useLayoutEffect(() => {
    if (!menu) return;
    const el = menuRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const pad = 8;
    const viewportW = window.innerWidth || document.documentElement.clientWidth;
    const viewportH = window.innerHeight || document.documentElement.clientHeight;
    const maxX = Math.max(pad, viewportW - rect.width - pad);
    const maxY = Math.max(pad, viewportH - rect.height - pad);
    const nextX = Math.min(Math.max(menu.x, pad), maxX);
    const nextY = Math.min(Math.max(menu.y, pad), maxY);
    if (nextX !== menu.x || nextY !== menu.y) {
      setMenu((prev) =>
        prev && prev.id === menu.id ? { ...prev, x: nextX, y: nextY } : prev
      );
    }
    itemRefs.current[0]?.focus({ preventScroll: true });
  }, [menuId]);

  const inWatchlist = menu ? watchlist.includes(menu.code) : false;

  const entries = useMemo<StockMenuEntry[]>(() => {
    if (!menu) return [];
    const { code, name } = menu;
    const copyCode = async () => {
      const ok = await copyToClipboard(code);
      showToast(ok ? `已复制代码：${code}` : `复制代码失败：${code}`);
    };
    const copyName = async () => {
      if (!name) return;
      const ok = await copyToClipboard(name);
      showToast(ok ? `已复制名称：${name}` : `复制名称失败：${name}`);
    };
    const copyBoth = async () => {
      const text = name ? `${code} ${name}` : code;
      const ok = await copyToClipboard(text);
      showToast(ok ? `已复制代码和名称：${text}` : `复制失败：${text}`);
    };
    return [
      { id: "open-stock", label: "打开个股", hint: "分时", run: () => { onNavigate(); jumpToFocusStock(code); } },
      { id: "open-kline", label: "查看日 K", run: () => { onNavigate(); jumpToFocusStock(code, "kline"); } },
      { id: "open-dragon", label: "查看龙虎榜", run: () => { onNavigate(); jumpToFocusStock(code, "dragon"); } },
      {
        id: "toggle-watchlist",
        label: inWatchlist ? "移出自选" : "加入自选",
        run: () => {
          void toggleWatchlist(code);
        },
      },
      { id: "copy-separator", separator: true },
      {
        id: "copy-code",
        label: "复制代码",
        run: () => {
          void copyCode();
        },
      },
      {
        id: "copy-name",
        label: "复制名称",
        disabled: !name,
        run: () => {
          void copyName();
        },
      },
      {
        id: "copy-both",
        label: "复制代码和名称",
        run: () => {
          void copyBoth();
        },
      },
    ];
  }, [menu, inWatchlist, jumpToFocusStock, onNavigate, toggleWatchlist, showToast]);

  const navigableIndexes = useMemo(() => {
    const indexes: number[] = [];
    entries.forEach((entry, index) => {
      if (isAction(entry) && !entry.disabled) indexes.push(index);
    });
    return indexes;
  }, [entries]);

  const focusIndex = (index: number) => {
    setActiveIndex(index);
    itemRefs.current[index]?.focus({ preventScroll: true });
  };

  const icons: Record<string, typeof Copy> = {
    "open-stock": ChartNoAxesCombined, "open-kline": ChartCandlestick, "open-dragon": Landmark,
    "toggle-watchlist": inWatchlist ? StarOff : Star, "copy-code": Copy, "copy-name": Type, "copy-both": Files,
  };
  const invokeEntry = (entry: StockMenuEntry) => {
    if (!isAction(entry) || entry.disabled) return;
    closeMenu();
    entry.run();
  };

  const handleMenuKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeMenu(true);
      return;
    }
    if (e.key === "Tab") {
      closeMenu();
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Home" || e.key === "End") {
      if (navigableIndexes.length === 0) return;
      e.preventDefault();
      e.stopPropagation();
      const currentPos = navigableIndexes.indexOf(activeIndex);
      let nextPos = currentPos;
      if (e.key === "Home") {
        nextPos = 0;
      } else if (e.key === "End") {
        nextPos = navigableIndexes.length - 1;
      } else {
        const delta = e.key === "ArrowDown" ? 1 : -1;
        nextPos =
          currentPos < 0
            ? delta > 0
              ? 0
              : navigableIndexes.length - 1
            : (currentPos + delta + navigableIndexes.length) % navigableIndexes.length;
      }
      focusIndex(navigableIndexes[nextPos]);
      return;
    }
    if (e.key === "Enter" || e.key === " ") {
      const entry = entries[activeIndex];
      if (entry && isAction(entry) && !entry.disabled) {
        e.preventDefault();
        e.stopPropagation();
        invokeEntry(entry);
      }
    }
  };

  const handleMenuBlur = (e: React.FocusEvent<HTMLDivElement>) => {
    const next = e.relatedTarget;
    if (!(next instanceof Node) || !e.currentTarget.contains(next)) {
      closeMenu();
    }
  };

  if (!menu) return null;

  return createPortal(
    <div
      ref={menuRef}
      className="stock-menu"
      role="menu"
      aria-label={`个股操作：${menu.name ? `${menu.name} ${menu.code}` : menu.code}`}
      data-theme={settings.theme}
      style={{ left: menu.x, top: menu.y }}
      tabIndex={-1}
      onKeyDown={handleMenuKeyDown}
      onBlur={handleMenuBlur}
      onContextMenu={(e) => e.preventDefault()}
    >
      <div className="stock-menu-head" role="presentation">
        {menu.name ? (
          <>
            <span className="stock-menu-name">{menu.name}</span>
            <span className="stock-menu-code mono">{menu.code}</span>
          </>
        ) : (
          <span className="stock-menu-code mono">{menu.code}</span>
        )}
      </div>
      {entries.map((entry, index) => {
        const Icon = icons[entry.id];
        return isAction(entry) ? (
          <button
            key={entry.id}
            ref={(node) => {
              itemRefs.current[index] = node;
            }}
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={`stock-menu-item${activeIndex === index ? " is-active" : ""}${
              entry.disabled ? " is-disabled" : ""
            }`}
            aria-disabled={entry.disabled || undefined}
            onMouseEnter={() => {
              if (!entry.disabled) setActiveIndex(index);
            }}
            onFocus={() => setActiveIndex(index)}
            onClick={() => invokeEntry(entry)}
          >
            <Icon size={15} aria-hidden="true" />
            <span className="stock-menu-label">{entry.label}</span>
            {entry.hint && <span className="stock-menu-hint">{entry.hint}</span>}
          </button>
        ) : (
          <div key={entry.id} className="stock-menu-sep" role="separator" />
        );
      })}
    </div>,
    document.body
  );
}
