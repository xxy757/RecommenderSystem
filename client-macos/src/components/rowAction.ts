import type { KeyboardEvent } from "react";

// Arrow keys move between peers. Only master/detail lists select on movement.
export function rowAction(select: () => void, selected?: boolean, open?: () => void) {
  return {
    tabIndex: 0,
    "aria-selected": selected,
    onClick: select,
    onDoubleClick: open,
    onKeyDown(e: KeyboardEvent<HTMLElement>) {
      if (e.target !== e.currentTarget || e.defaultPrevented || e.nativeEvent.isComposing ||
          e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        if (!e.repeat) (e.key === "Enter" && open ? open : select)();
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const next = e.key === "ArrowDown" ? e.currentTarget.nextElementSibling : e.currentTarget.previousElementSibling;
        if (next instanceof HTMLElement && next.tabIndex === 0) {
          next.focus();
          if (selected !== undefined) next.click();
        }
      }
    },
  };
}

export function sortHeader<Key extends string>(active: Key, direction: number, toggle: (key: Key) => void) {
  return (key: Key, label: string) => ({
    className: "num sortable",
    tabIndex: 0,
    "aria-sort": active !== key ? undefined : direction === 1 ? "ascending" as const : "descending" as const,
    children: active !== key ? label : label + (direction === 1 ? " ↑" : " ↓"),
    title: `按${label}${active === key && direction === -1 ? "升序" : "降序"}排列`,
    onClick: () => toggle(key),
    onKeyDown(e: KeyboardEvent) {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        if (!e.repeat) toggle(key);
      }
    },
  });
}
