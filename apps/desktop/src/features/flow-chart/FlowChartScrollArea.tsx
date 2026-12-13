import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { CALENDAR_HISTORY_EDGE_PX } from "../dashboard/calendarHistoryReveal";

export type FlowChartScrollScale = {
  readonly zoomPercent: number;
  readonly dayKey: string;
  /** Logical minute of the first activity, or of now on an empty today. Null waits for data. */
  readonly initialMinute: number | null;
  /**
   * Today's logical minute. Opening today still starts at the first activity but keeps this in
   * view when the day runs past the screen.
   */
  readonly nowMinute?: number | null;
  /** Optional review anchor, preserving the viewed hour across scale changes. */
  readonly initialScrollMinute?: number | null;
  /** Persist only reader-driven changes, not clamping during zoom. */
  readonly onReadMinuteChange?: (minute: number) => void;
};

/** One scroll owner for the time rail, cells and time-aligned card overlay. */
export function FlowChartScrollArea({ scale, label, historyLinked = false, children }: {
  readonly scale: FlowChartScrollScale;
  readonly label: string;
  readonly historyLinked?: boolean;
  readonly children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [fitHeight, setFitHeight] = useState(0);
  const positionedDay = useRef<string | null>(null);
  const previousHourHeight = useRef(0);
  const viewedMinute = useRef<number | null>(null);
  const expectedScrollTop = useRef<number | null>(null);
  const historyInset = historyLinked ? CALENDAR_HISTORY_EDGE_PX : 0;
  const previousInset = useRef(0);
  const hourHeight = fitHeight / 24 * scale.zoomPercent / 100;
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => {
      // The minute band is a sibling, so this box is exactly the plot viewport.
      // The onboarding picture scales its window. Measure layout pixels so
      // that transform does not apply a second time to the hour spacing.
      const available = element.clientHeight || element.getBoundingClientRect().height;
      // Match the existing fit view: 24 rows, 18px floor and 56px ceiling.
      if (available > 0) setFitHeight(Math.max(18 * 24, Math.min(56 * 24, available)));
    };
    measure();
    // Without ResizeObserver the first measure stands, as in the card lane.
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element || hourHeight <= 0) return;
    if (positionedDay.current === scale.dayKey) {
      if (previousHourHeight.current > 0 && (previousHourHeight.current !== hourHeight || previousInset.current !== historyInset)) {
        // The browser may already have clamped scrollTop to the shorter new
        // content. Use the last read minute, recorded before that clamp.
        const minute = viewedMinute.current ?? (element.scrollTop - previousInset.current) / previousHourHeight.current * 60;
        element.scrollTop = minute / 60 * hourHeight + historyInset;
        expectedScrollTop.current = element.scrollTop;
      }
      previousHourHeight.current = hourHeight;
      previousInset.current = historyInset;
      return;
    }
    const restoredMinute = scale.initialScrollMinute;
    const targetMinute = scale.initialMinute;
    if (restoredMinute == null && targetMinute === null) return;
    // Position once per date, leaving a little context before the first run.
    // Subsequent activity/tick updates must never pull a reader away.
    let plannedMinute = (targetMinute ?? 0) - 30 - 8 / hourHeight * 60;
    if (scale.nowMinute != null) {
      // Today moves down only as far as it takes to keep now 30 minutes above
      // the bottom when its records run past the screen.
      const visibleMinutes = (element.clientHeight || element.getBoundingClientRect().height) / hourHeight * 60;
      plannedMinute = Math.max(plannedMinute, scale.nowMinute + 30 - visibleMinutes);
    }
    viewedMinute.current = restoredMinute ?? Math.max(0, plannedMinute);
    element.scrollTop = viewedMinute.current / 60 * hourHeight + historyInset;
    expectedScrollTop.current = element.scrollTop;
    positionedDay.current = scale.dayKey;
    previousHourHeight.current = hourHeight;
    previousInset.current = historyInset;
  }, [scale.dayKey, hourHeight, scale.initialMinute, scale.nowMinute, scale.initialScrollMinute, historyInset]);
  const style = {
    "--flow-scroll-hour-height": hourHeight + "px",
    paddingBlock: historyLinked ? historyInset : undefined,
  } as CSSProperties;
  return <div ref={ref} className="flow-chart-scroll-area" style={style} role="region" aria-label={label} tabIndex={0} onScroll={event => {
    const top = event.currentTarget.scrollTop;
    if (expectedScrollTop.current !== null && Math.abs(top - expectedScrollTop.current) < 1) return;
    expectedScrollTop.current = null;
    if (hourHeight > 0) {
      viewedMinute.current = (top - historyInset) / hourHeight * 60;
      positionedDay.current = scale.dayKey;
      previousHourHeight.current = hourHeight;
      scale.onReadMinuteChange?.(Math.max(0, viewedMinute.current));
    }
  }}>
    {children}
  </div>;
}
