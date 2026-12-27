import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  DEFAULT_PANEL_LAYOUTS,
  LAYOUT_RESET_EVENT,
  loadFocusLayout,
  loadTwoPaneRatio,
  saveFocusLayout,
  saveTwoPaneRatio,
  type FocusPaneLayout,
  type TwoPaneLayoutKey,
} from "../services/layout";

export const SPLIT_HANDLE_WIDTH = 10;
const RESET_ANIM_MS = 220;
const KEY_STEP_PX = 20;
const KEY_STEP_SHIFT_PX = 48;

export type LimitEdge = "min" | "max" | null;

export interface SplitHandleProps {
  dragging: boolean;
  atLimit: LimitEdge;
  badgeText?: string;
  ariaLabel: string;
  ariaValueNow: number;
  ariaValueMin: number;
  ariaValueMax: number;
  onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => void;
  onDoubleClick: () => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLDivElement>) => void;
  variant?: "gutter" | "edge";
  testId?: string;
}

export function SplitHandle({
  dragging,
  atLimit,
  badgeText,
  ariaLabel,
  ariaValueNow,
  ariaValueMin,
  ariaValueMax,
  onPointerDown,
  onDoubleClick,
  onKeyDown,
  variant = "gutter",
  testId,
}: SplitHandleProps) {
  return (
    <div
      role="separator"
      tabIndex={0}
      aria-orientation="vertical"
      aria-label={ariaLabel}
      aria-valuemin={Math.round(ariaValueMin)}
      aria-valuemax={Math.round(ariaValueMax)}
      aria-valuenow={Math.round(ariaValueNow)}
      data-testid={testId}
      data-dragging={dragging ? "true" : undefined}
      data-limit={atLimit ?? undefined}
      className={`split-handle split-handle-${variant} ${dragging ? "is-dragging" : ""} ${
        atLimit ? "is-at-limit" : ""
      }`}
      title="左右拖动调整宽度 · 双击恢复默认"
      onPointerDown={onPointerDown}
      onDoubleClick={onDoubleClick}
      onKeyDown={onKeyDown}
    >
      <div className="split-handle-rail" aria-hidden="true" />
      <div className="split-handle-grip" aria-hidden="true" />
      {dragging && badgeText && (
        <div className={`split-handle-badge mono ${atLimit ? "is-limit" : ""}`} aria-hidden="true">
          {badgeText}
        </div>
      )}
    </div>
  );
}

/**
 * Resolve two-pane widths with strict minimum-width protection.
 * Neither pane can ever collapse to zero even on tight viewports.
 */
export function resolveTwoPaneWidths(
  avail: number,
  ratio: number,
  minLeft: number,
  minRight: number
): { left: number; right: number; effMinLeft: number; effMaxLeft: number } {
  const safeAvail = Math.max(0, avail);
  const totalMin = minLeft + minRight;
  if (safeAvail <= totalMin) {
    const share = totalMin > 0 ? minLeft / totalMin : 0.5;
    const left = Math.round(safeAvail * share);
    return {
      left,
      right: Math.max(0, safeAvail - left),
      effMinLeft: left,
      effMaxLeft: left,
    };
  }
  const effMinLeft = minLeft;
  const effMaxLeft = safeAvail - minRight;
  const rawLeft = safeAvail * ratio;
  const left = Math.round(Math.min(effMaxLeft, Math.max(effMinLeft, rawLeft)));
  return {
    left,
    right: Math.max(minRight, safeAvail - left),
    effMinLeft,
    effMaxLeft,
  };
}

/**
 * Resolve three-pane widths (left, flexible center, right) with strict floor
 * protection so none of the three columns can ever disappear or clip.
 */
export function resolveThreePaneWidths(
  avail: number,
  desiredLeft: number,
  desiredRight: number,
  bounds: {
    minLeft: number;
    maxLeft: number;
    minCenter: number;
    minRight: number;
    maxRight: number;
  }
): { left: number; center: number; right: number } {
  const { minLeft, maxLeft, minCenter, minRight, maxRight } = bounds;
  const safeAvail = Math.max(0, avail);
  const totalMin = minLeft + minCenter + minRight;
  if (safeAvail <= totalMin) {
    const scale = totalMin > 0 ? safeAvail / totalMin : 1 / 3;
    const left = Math.round(minLeft * scale);
    const right = Math.round(minRight * scale);
    return { left, center: Math.max(0, safeAvail - left - right), right };
  }

  let left = Math.min(maxLeft, Math.max(minLeft, desiredLeft));
  let right = Math.min(maxRight, Math.max(minRight, desiredRight));
  const maxSides = safeAvail - minCenter;
  if (left + right > maxSides) {
    const excess = left + right - maxSides;
    const leftSlack = Math.max(0, left - minLeft);
    const rightSlack = Math.max(0, right - minRight);
    const totalSlack = leftSlack + rightSlack;
    if (totalSlack > 0) {
      left -= excess * (leftSlack / totalSlack);
      right -= excess * (rightSlack / totalSlack);
    } else {
      left = minLeft;
      right = minRight;
    }
  }
  const leftPx = Math.round(left);
  const rightPx = Math.round(right);
  return {
    left: leftPx,
    center: Math.max(minCenter, safeAvail - leftPx - rightPx),
    right: rightPx,
  };
}

function useContainerWidth(ref: React.RefObject<HTMLDivElement | null>): number {
  const [width, setWidth] = useState(0);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => {
      const next = el.getBoundingClientRect().width;
      setWidth((prev) => (Math.abs(prev - next) >= 0.5 ? next : prev));
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);

  return width;
}

function useTransientAnimation(durationMs = RESET_ANIM_MS): [boolean, () => void] {
  const [animating, setAnimating] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const trigger = useCallback(() => {
    setAnimating(true);
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      setAnimating(false);
    }, durationMs);
  }, [durationMs]);

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  return [animating, trigger];
}

export interface TwoPaneSplitProps {
  storageKey: TwoPaneLayoutKey;
  defaultRatio: number;
  minLeft: number;
  minRight: number;
  left: React.ReactNode;
  right: React.ReactNode;
  className?: string;
  handleLabel?: string;
  testIdPrefix?: string;
}

export function TwoPaneSplit({
  storageKey,
  defaultRatio,
  minLeft,
  minRight,
  left,
  right,
  className = "",
  handleLabel = "调整左右栏宽度",
  testIdPrefix,
}: TwoPaneSplitProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const containerWidth = useContainerWidth(containerRef);
  const [ratio, setRatio] = useState<number>(() => loadTwoPaneRatio(storageKey, defaultRatio));
  const [dragging, setDragging] = useState(false);
  const [atLimit, setAtLimit] = useState<LimitEdge>(null);
  const [animating, triggerAnim] = useTransientAnimation();

  const ratioRef = useRef(ratio);
  ratioRef.current = ratio;
  const dragCleanupRef = useRef<(() => void) | null>(null);

  // Sync with global layout reset command
  useEffect(() => {
    const onReset = () => {
      triggerAnim();
      setRatio(defaultRatio);
    };
    window.addEventListener(LAYOUT_RESET_EVENT, onReset);
    return () => window.removeEventListener(LAYOUT_RESET_EVENT, onReset);
  }, [defaultRatio, triggerAnim]);

  useEffect(() => {
    return () => {
      dragCleanupRef.current?.();
    };
  }, []);

  const avail = Math.max(0, containerWidth - SPLIT_HANDLE_WIDTH);
  const resolved = useMemo(
    () => resolveTwoPaneWidths(avail, ratio, minLeft, minRight),
    [avail, ratio, minLeft, minRight]
  );

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    const host = containerRef.current;
    if (!host) return;
    e.preventDefault();
    const target = e.currentTarget;
    try {
      target.setPointerCapture(e.pointerId);
    } catch {
      // Fallback safely to window-level pointer tracking
    }

    const rectWidth = host.getBoundingClientRect().width;
    const dragAvail = Math.max(0, rectWidth - SPLIT_HANDLE_WIDTH);
    const startMetrics = resolveTwoPaneWidths(dragAvail, ratioRef.current, minLeft, minRight);
    const startX = e.clientX;
    const startLeft = startMetrics.left;

    setDragging(true);
    setAtLimit(null);
    document.body.classList.add("sa-col-resizing");

    let latestRatio = ratioRef.current;

    const onMove = (ev: PointerEvent) => {
      if (dragAvail <= 0) return;
      const rawLeft = startLeft + (ev.clientX - startX);
      const clamped = Math.min(
        startMetrics.effMaxLeft,
        Math.max(startMetrics.effMinLeft, rawLeft)
      );
      if (rawLeft < startMetrics.effMinLeft - 1) setAtLimit("min");
      else if (rawLeft > startMetrics.effMaxLeft + 1) setAtLimit("max");
      else setAtLimit(null);

      latestRatio = clamped / dragAvail;
      setRatio(latestRatio);
    };

    const finish = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", finish);
      window.removeEventListener("blur", finish);
      try {
        if (target.hasPointerCapture(e.pointerId)) {
          target.releasePointerCapture(e.pointerId);
        }
      } catch {
        // Ignore capture release errors
      }
      document.body.classList.remove("sa-col-resizing");
      setDragging(false);
      setAtLimit(null);
      saveTwoPaneRatio(storageKey, latestRatio);
      dragCleanupRef.current = null;
    };

    dragCleanupRef.current = finish;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", finish);
    window.addEventListener("pointercancel", finish);
    window.addEventListener("blur", finish);
  };

  const handleReset = useCallback(() => {
    triggerAnim();
    setRatio(defaultRatio);
    saveTwoPaneRatio(storageKey, defaultRatio);
  }, [defaultRatio, storageKey, triggerAnim]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Enter" || e.key === "0") {
      e.preventDefault();
      handleReset();
      return;
    }
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    if (avail <= 0) return;
    e.preventDefault();
    const step = e.shiftKey ? KEY_STEP_SHIFT_PX : KEY_STEP_PX;
    const delta = e.key === "ArrowLeft" ? -step : step;
    const clamped = Math.min(
      resolved.effMaxLeft,
      Math.max(resolved.effMinLeft, resolved.left + delta)
    );
    const nextRatio = clamped / avail;
    triggerAnim();
    setRatio(nextRatio);
    saveTwoPaneRatio(storageKey, nextRatio);
  };

  const leftShare =
    avail > 0 ? Math.round((resolved.left / avail) * 100) : Math.round(ratio * 100);
  const badgeText =
    atLimit === "min"
      ? `最小 ${resolved.left}px`
      : atLimit === "max"
      ? `右栏最小 ${resolved.right}px`
      : `${leftShare}% · ${100 - leftShare}%`;

  const totalMin = minLeft + minRight;
  const fallbackLeftMin = `min(${minLeft}px, calc((100% - ${SPLIT_HANDLE_WIDTH}px) * ${
    minLeft / totalMin
  }))`;
  const fallbackRightMin = `min(${minRight}px, calc((100% - ${SPLIT_HANDLE_WIDTH}px) * ${
    minRight / totalMin
  }))`;

  const gridTemplateColumns =
    containerWidth > 0
      ? `${resolved.left}px ${SPLIT_HANDLE_WIDTH}px minmax(0, 1fr)`
      : `minmax(${fallbackLeftMin}, ${ratio}fr) ${SPLIT_HANDLE_WIDTH}px minmax(${fallbackRightMin}, ${
          1 - ratio
        }fr)`;

  return (
    <div
      ref={containerRef}
      className={`split-pane-grid ${animating && !dragging ? "is-animating" : ""} ${
        dragging ? "is-dragging" : ""
      } ${className}`}
      style={{ gridTemplateColumns }}
      data-testid={testIdPrefix ? `${testIdPrefix}-split` : undefined}
    >
      <div className="split-pane-slot" data-testid={testIdPrefix ? `${testIdPrefix}-left` : undefined}>
        {left}
      </div>

      <SplitHandle
        dragging={dragging}
        atLimit={atLimit}
        badgeText={badgeText}
        ariaLabel={handleLabel}
        ariaValueNow={resolved.left}
        ariaValueMin={resolved.effMinLeft}
        ariaValueMax={resolved.effMaxLeft}
        onPointerDown={handlePointerDown}
        onDoubleClick={handleReset}
        onKeyDown={handleKeyDown}
        testId={testIdPrefix ? `${testIdPrefix}-handle` : undefined}
      />

      <div
        className="split-pane-slot"
        data-testid={testIdPrefix ? `${testIdPrefix}-right` : undefined}
      >
        {right}
      </div>
    </div>
  );
}

export interface ThreePaneSplitProps {
  defaultLeft?: number;
  defaultRight?: number;
  minLeft: number;
  maxLeft: number;
  minCenter: number;
  minRight: number;
  maxRight: number;
  left: React.ReactNode;
  center: React.ReactNode;
  right: React.ReactNode;
  className?: string;
  testIdPrefix?: string;
}

export function ThreePaneSplit({
  defaultLeft = DEFAULT_PANEL_LAYOUTS.focus.left,
  defaultRight = DEFAULT_PANEL_LAYOUTS.focus.right,
  minLeft,
  maxLeft,
  minCenter,
  minRight,
  maxRight,
  left,
  center,
  right,
  className = "",
  testIdPrefix = "focus",
}: ThreePaneSplitProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const containerWidth = useContainerWidth(containerRef);
  const [desired, setDesired] = useState<FocusPaneLayout>(() => loadFocusLayout());
  const [draggingHandle, setDraggingHandle] = useState<"left" | "right" | null>(null);
  const [atLimit, setAtLimit] = useState<LimitEdge>(null);
  const [animating, triggerAnim] = useTransientAnimation();

  const desiredRef = useRef(desired);
  desiredRef.current = desired;
  const dragCleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    const onReset = () => {
      triggerAnim();
      setDesired({ left: defaultLeft, right: defaultRight });
    };
    window.addEventListener(LAYOUT_RESET_EVENT, onReset);
    return () => window.removeEventListener(LAYOUT_RESET_EVENT, onReset);
  }, [defaultLeft, defaultRight, triggerAnim]);

  useEffect(() => {
    return () => {
      dragCleanupRef.current?.();
    };
  }, []);

  const avail = Math.max(0, containerWidth - SPLIT_HANDLE_WIDTH * 2);
  const bounds = useMemo(
    () => ({ minLeft, maxLeft, minCenter, minRight, maxRight }),
    [minLeft, maxLeft, minCenter, minRight, maxRight]
  );

  const resolved = useMemo(
    () => resolveThreePaneWidths(avail, desired.left, desired.right, bounds),
    [avail, desired.left, desired.right, bounds]
  );

  const startDrag = (side: "left" | "right", e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    const host = containerRef.current;
    if (!host) return;
    e.preventDefault();
    const target = e.currentTarget;
    try {
      target.setPointerCapture(e.pointerId);
    } catch {
      // Fallback safely to window-level pointer tracking
    }

    const rectWidth = host.getBoundingClientRect().width;
    const dragAvail = Math.max(0, rectWidth - SPLIT_HANDLE_WIDTH * 2);
    const startResolved = resolveThreePaneWidths(
      dragAvail,
      desiredRef.current.left,
      desiredRef.current.right,
      bounds
    );
    const startX = e.clientX;
    const startVal = side === "left" ? startResolved.left : startResolved.right;
    const fixedOther = side === "left" ? startResolved.right : startResolved.left;
    const tight = dragAvail <= minLeft + minCenter + minRight;
    const minBound = tight ? startVal : side === "left" ? minLeft : minRight;
    const maxBound = tight
      ? startVal
      : Math.max(
          minBound,
          Math.min(side === "left" ? maxLeft : maxRight, dragAvail - fixedOther - minCenter)
        );

    setDraggingHandle(side);
    setAtLimit(null);
    document.body.classList.add("sa-col-resizing");

    let latest: FocusPaneLayout = {
      left: startResolved.left,
      right: startResolved.right,
    };

    const onMove = (ev: PointerEvent) => {
      if (dragAvail <= 0) return;
      const dx = ev.clientX - startX;
      const raw = side === "left" ? startVal + dx : startVal - dx;
      const clamped = Math.round(Math.min(maxBound, Math.max(minBound, raw)));
      if (raw < minBound - 1) setAtLimit("min");
      else if (raw > maxBound + 1) setAtLimit("max");
      else setAtLimit(null);

      latest =
        side === "left"
          ? { left: clamped, right: fixedOther }
          : { left: fixedOther, right: clamped };
      setDesired(latest);
    };

    const finish = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", finish);
      window.removeEventListener("blur", finish);
      try {
        if (target.hasPointerCapture(e.pointerId)) {
          target.releasePointerCapture(e.pointerId);
        }
      } catch {
        // Ignore capture release errors
      }
      document.body.classList.remove("sa-col-resizing");
      setDraggingHandle(null);
      setAtLimit(null);
      saveFocusLayout(latest);
      dragCleanupRef.current = null;
    };

    dragCleanupRef.current = finish;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", finish);
    window.addEventListener("pointercancel", finish);
    window.addEventListener("blur", finish);
  };

  const resetSide = (side: "left" | "right") => {
    triggerAnim();
    const next: FocusPaneLayout =
      side === "left"
        ? { ...desiredRef.current, left: defaultLeft }
        : { ...desiredRef.current, right: defaultRight };
    setDesired(next);
    saveFocusLayout(next);
  };

  const handleKeyDown = (side: "left" | "right", e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Enter" || e.key === "0") {
      e.preventDefault();
      resetSide(side);
      return;
    }
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    if (avail <= 0) return;
    e.preventDefault();
    const step = e.shiftKey ? KEY_STEP_SHIFT_PX : KEY_STEP_PX;
    const signed = e.key === "ArrowRight" ? step : -step;
    if (side === "left") {
      const maxNow = Math.max(minLeft, Math.min(maxLeft, avail - resolved.right - minCenter));
      const nextLeft = Math.round(Math.min(maxNow, Math.max(minLeft, resolved.left + signed)));
      const next = { left: nextLeft, right: resolved.right };
      triggerAnim();
      setDesired(next);
      saveFocusLayout(next);
    } else {
      const maxNow = Math.max(minRight, Math.min(maxRight, avail - resolved.left - minCenter));
      const nextRight = Math.round(Math.min(maxNow, Math.max(minRight, resolved.right - signed)));
      const next = { left: resolved.left, right: nextRight };
      triggerAnim();
      setDesired(next);
      saveFocusLayout(next);
    }
  };

  const leftMaxNow = Math.max(minLeft, Math.min(maxLeft, avail - resolved.right - minCenter));
  const rightMaxNow = Math.max(minRight, Math.min(maxRight, avail - resolved.left - minCenter));

  const leftBadge =
    atLimit === "min"
      ? `最小 ${resolved.left}px`
      : atLimit === "max"
      ? `已达上限 ${resolved.left}px`
      : `${resolved.left}px`;
  const rightBadge =
    atLimit === "min"
      ? `最小 ${resolved.right}px`
      : atLimit === "max"
      ? `已达上限 ${resolved.right}px`
      : `${resolved.right}px`;

  const gridTemplateColumns =
    containerWidth > 0
      ? `${resolved.left}px ${SPLIT_HANDLE_WIDTH}px minmax(0, 1fr) ${SPLIT_HANDLE_WIDTH}px ${resolved.right}px`
      : `${desired.left}px ${SPLIT_HANDLE_WIDTH}px minmax(0, 1fr) ${SPLIT_HANDLE_WIDTH}px ${desired.right}px`;

  return (
    <div
      ref={containerRef}
      className={`split-pane-grid ${animating && !draggingHandle ? "is-animating" : ""} ${
        draggingHandle ? "is-dragging" : ""
      } ${className}`}
      style={{ gridTemplateColumns }}
      data-testid={`${testIdPrefix}-split`}
    >
      <div className="split-pane-slot" data-testid={`${testIdPrefix}-left`}>
        {left}
      </div>

      <SplitHandle
        dragging={draggingHandle === "left"}
        atLimit={draggingHandle === "left" ? atLimit : null}
        badgeText={leftBadge}
        ariaLabel="调整左侧焦点池宽度"
        ariaValueNow={resolved.left}
        ariaValueMin={minLeft}
        ariaValueMax={leftMaxNow}
        onPointerDown={(e) => startDrag("left", e)}
        onDoubleClick={() => resetSide("left")}
        onKeyDown={(e) => handleKeyDown("left", e)}
        testId={`${testIdPrefix}-handle-left`}
      />

      <div className="split-pane-slot" data-testid={`${testIdPrefix}-center`}>
        {center}
      </div>

      <SplitHandle
        dragging={draggingHandle === "right"}
        atLimit={draggingHandle === "right" ? atLimit : null}
        badgeText={rightBadge}
        ariaLabel="调整右侧五档盘口宽度"
        ariaValueNow={resolved.right}
        ariaValueMin={minRight}
        ariaValueMax={rightMaxNow}
        onPointerDown={(e) => startDrag("right", e)}
        onDoubleClick={() => resetSide("right")}
        onKeyDown={(e) => handleKeyDown("right", e)}
        testId={`${testIdPrefix}-handle-right`}
      />

      <div className="split-pane-slot" data-testid={`${testIdPrefix}-right`}>
        {right}
      </div>
    </div>
  );
}
