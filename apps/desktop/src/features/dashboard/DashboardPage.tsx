import { formatLocalizedDuration } from "../../lib/formatting";
import { useProFunnelExposure } from "../../lib/analytics/useProFunnelExposure";
import { classifiedDashboardSegmentIds } from "./hasClassifiedDashboardResult";
import { useMemo, useRef, useState, type ReactNode } from "react";
import { ModalPresence } from "../../components/ModalPresence";
import type { ActivityCategory, ActivitySegment, AppIconMap, CategoryDuration, ClassificationOptions, DeviceTimelineFilter, FlowBlock, ProductivityDuration, ProductivityLabel, ProjectAssignmentRecord, ProjectWindowAssignmentRecord } from "@drifty/domain";
import type { BillingInterval } from "../billing/billingService";
import type { DashboardPeriod } from "./dashboardPeriods";
import { AppUsagePanel, type AppUsagePanelItem } from "./AppUsagePanel";
import { useDayChartHeightTransfer } from "./useDayChartHeightTransfer";
import { FlowChartView } from "../flow-chart/FlowChartView";
import { YOUR_DAY_FLOW_INTERVAL_MINUTES } from "../flow-chart/flowChartDetailPreference";
import type { FlowBlockHoverGroup } from "../flow-chart/flowHoverGroups";
import type { FlowColorMode } from "../flow-chart/FlowChartTypes";
import type { ProjectLegendEntry } from "../flow-chart/projectFlowView";
import { CATEGORY_COLORS } from "../../lib/activityLabels";
import { formatLocalizedCompactDurationFromSeconds, formatLocalizedDayLabel, logicalTodayIsoDate } from "../../lib/formatting";
import { CompactRingChart } from "./CompactRingChart";
import { CompactClassificationBar } from "./CompactClassificationBar";
import { buildActiveCategoryEntries, buildProductivityCenterPercent, buildProductivityRingEntries } from "./FlowCompactSplitChart";
import { neutralSecondsByCategory, withLevelRingEntries } from "../productivity-levels/productivityLevelView";
import { useProductivityLevels } from "../settings/categoryCustomizationStore";
import { buildCompactClassificationBreakdown } from "./compactChartBreakdown";
import { ActivityInspectionProvider, YOUR_DAY_ROWS_INSPECTION } from "./ActivityInspectionContext";
import { BreakdownSidePanel } from "./BreakdownSidePanelChrome";
import type { CompactRingEntry } from "./CompactRingChart";
import { HistoryCalendarPanel } from "./HistoryCalendarPanel";
import { WeekDashboard } from "./WeekDashboard";
import type { WeekCalendarEvent, WeekDayRow } from "./weekCalendar";
import { MonthDashboardLoadingSkeleton } from "./DashboardPeriodLoadingSkeletons";
import { BreakdownLoadingRail } from "./DashboardLoadingParts";
import { persistDashboardBreakdownOpen, resolveInitialDashboardBreakdownOpen } from "../settings/settingsStorage";
import { useTimelineZoomPreference } from "./timelineZoom";
import type { DashboardAiUnavailableState } from "./dashboardAiUnavailableState";
import { DashboardAiRecoveryOverlay } from "./DashboardAiRecoveryOverlay";
import { DashboardDemoReplayBanner, type DashboardDemoReplayBannerState } from "./DashboardDemoReplayBanner";
import { BrowserHistoryBootstrapNotice, type BrowserHistoryBootstrapNoticeModel } from "./BrowserHistoryBootstrapPrompt";
import { SettingsSelect } from "../settings/SettingsSelect";
import { DashboardPageHeader } from "./DashboardPageHeader";
import { DayWeekToggle, type DayWeekPeriod } from "../../components/DayWeekToggle";
import type { ActivityInspectorProjectOption, ActivityInspectorSaveHandler } from "./WeekActivityInspector";
import { useLocalization } from "../localization/LocalizationContext";
import { localizedCategoryLabel, localizedProductivityLabel } from "../localization/activityTranslations";
import type { GoogleCalendarWeekEvent } from "../calendar/googleCalendarWeek";
import type { GoogleCalendarWeekStatus } from "../calendar/useGoogleCalendarWeek";
import type { IndividualPricingQuote } from "../billing/individualPricing";
import type { CategoryEditorTarget } from "../categories/categoryEditorModel";
import { YourDayCardLane, YourDayLaneTitle, type YourDayLaneSource } from "./YourDayCardLane";
import { logicalMinuteOfDay } from "@drifty/domain";
import { YourDayUsageSummary } from "./YourDayUsageSummary";
import { FocusSessionDayList } from "../focus-session/FocusSessionDayList";
import type { FlowChartRowAside } from "../flow-chart/FlowChartGrid";
import "./your-day-rows.css";
import "./your-day-notes.css";
import type { PhoneTimeBlock } from "../phone-time/phoneFlowCells";
import type { RecordingHealth, RecordingRecoveryAction } from "../ai-connection/recordingHealth";
import { DashboardRecordingGuidance, isRecordingStopped, recordingNeedsGuidance } from "./DashboardRecordingGuidance";

const EMPTY_ACTIVITY_INSPECTOR_PROJECT_OPTIONS: readonly ActivityInspectorProjectOption[] = [];
const EMPTY_PROJECT_BY_SEGMENT_ID: ReadonlyMap<string, string | null> = new Map();

type DashboardPageProps = {
  readonly funnelEnabled?: boolean;
  readonly funnelResultEnabled?: boolean;
  readonly appIcons: AppIconMap;
  readonly billingCheckoutLoadingInterval: BillingInterval | null;
  readonly billingPlansDisabled?: boolean;
  readonly billingPortalLoading?: boolean;
  readonly individualPricingQuote?: IndividualPricingQuote | null;
  readonly currentMinuteOfDay: number | null;
  readonly dashboardAiRecoveryState: DashboardAiUnavailableState | null;
  readonly dashboardAppUsage: AppUsagePanelItem[];
  readonly dashboardSegments: readonly ActivitySegment[];
  readonly dashboardClassificationOptions: ClassificationOptions;
  readonly dashboardCategoryTotals: CategoryDuration[];
  readonly dashboardDateNavigator: ReactNode;
  readonly dashboardProductivityTotals: ProductivityDuration[];
  readonly dashboardReplay: DashboardDemoReplayBannerState | null;
  readonly dashboardActivityActionsEnabled?: boolean;
  readonly dashboardRange: {
    readonly startDay: string;
    readonly endDay: string;
  };
  readonly dashPeriod: DashboardPeriod;
  readonly flowBlocks: FlowBlock[];
  /** Stable 5-minute blocks for summaries whose meaning must not change with the chart display preference. */
  readonly summaryFlowBlocks: FlowBlock[];
  readonly weekProjectAssignments?: readonly ProjectAssignmentRecord[];
  readonly weekProjectWindowAssignments?: readonly ProjectWindowAssignmentRecord[];
  readonly projectModeAvailable?: boolean;
  readonly projectLegend?: readonly ProjectLegendEntry[];
  readonly activityInspectorProjectOptions?: readonly ActivityInspectorProjectOption[];
  readonly activityInspectorProjectBySegmentId?: ReadonlyMap<string, string | null>;
  readonly deviceLabelById?: ReadonlyMap<string, string>;
  readonly deviceTimelineFilter?: DeviceTimelineFilter;
  readonly onDeviceTimelineFilterChange?: (filter: DeviceTimelineFilter) => void;
  readonly flowProjectRingEntries?: readonly CompactRingEntry[];
  readonly flowProjectCenterPercent?: number;
  readonly focusDriftSection: ReactNode;
  readonly dayBreakdownTiles: ReactNode;
  readonly hasTimelineData: boolean;
  readonly historyClassificationOptions: ClassificationOptions;
  readonly historySegments: ActivitySegment[];
  readonly browserHistoryBootstrapNotice: BrowserHistoryBootstrapNoticeModel | null;
  readonly initialDataLoading: boolean;
  readonly dayNavigationState?: "loading" | "error";
  readonly selectedDay: string;
  readonly selectedDayLabel: string;
  readonly startOfDayMinutes: number;
  readonly statusRunning: boolean;
  readonly recordingHealth?: RecordingHealth;
  readonly onRecordingRecovery?: (action: RecordingRecoveryAction) => Promise<void>;
  readonly onOpenStorageSettings?: () => void;
  readonly totalSeconds: number;
  readonly weekCalendarEvents: Map<string, WeekCalendarEvent[]>;
  readonly googleCalendarWeekEvents?: Map<string, GoogleCalendarWeekEvent[]>;
  readonly googleCalendarWeekStatus?: GoogleCalendarWeekStatus;
  readonly weekRefreshStatus: "idle" | "loading" | "error";
  readonly weekRows: WeekDayRow[];
  readonly weekCurrentCalendarDay: string | null;
  readonly weekCurrentMinuteOfDay: number | null;
  readonly onDismissDashboardAiRecovery: () => void;
  readonly onOpenDashboardAiSetup: () => void;
  readonly shareAccountScope?: string | null;
  readonly onManageCloudBilling?: () => void;
  readonly onSelectBillingPlan: (billingInterval: BillingInterval) => void;
  readonly onPeriodChange: (period: DayWeekPeriod) => void;
  readonly onSelectDay: (day: string) => void;
  readonly onSaveDashboardActivityValues?: ActivityInspectorSaveHandler;
  readonly onClassifyDashboardActivity?: (
    segments: readonly ActivitySegment[],
    category: ActivityCategory,
    productivity: ProductivityLabel,
  ) => Promise<void>;
  readonly onAssignDashboardProject?: (
    segments: readonly ActivitySegment[],
    projectId: string | null,
  ) => Promise<void>;
  readonly onDeleteDashboardActivity?: (segmentIds: readonly string[]) => Promise<void>;
  /** Opens the category editor from the legend, the breakdown, and the activity inspector. */
  readonly onEditCategories?: (target: CategoryEditorTarget) => void;
  /** A record opened from another surface; the Day or Week view opens its card. */
  readonly revealSegmentId?: string | null;
  readonly selectRevealedProjectRecord?: boolean;
  readonly onRevealSettled?: () => void;
  /** Hours down unless the person chose the previous layout in Settings (dashboardLayout.ts). */
  readonly yourDayRows?: boolean;
  /** Approximate iPhone time for the selected day, shown on the Day chart and its activity lane. */
  readonly phoneTimeBlocks?: readonly PhoneTimeBlock[];
};

export function DashboardPage({
  funnelEnabled = false,
  funnelResultEnabled = false,
  appIcons,
  billingCheckoutLoadingInterval,
  billingPlansDisabled = false,
  billingPortalLoading = false,
  individualPricingQuote = null,
  currentMinuteOfDay,
  dashboardAiRecoveryState,
  dashboardAppUsage,
  dashboardSegments,
  dashboardClassificationOptions,
  dashboardCategoryTotals,
  dashboardDateNavigator,
  dashboardProductivityTotals,
  dashboardReplay,
  dashboardActivityActionsEnabled = false,
  dashboardRange,
  dashPeriod,
  flowBlocks,
  summaryFlowBlocks,
  projectModeAvailable,
  projectLegend,
  activityInspectorProjectOptions = EMPTY_ACTIVITY_INSPECTOR_PROJECT_OPTIONS,
  activityInspectorProjectBySegmentId = EMPTY_PROJECT_BY_SEGMENT_ID,
  weekProjectAssignments,
  weekProjectWindowAssignments,
  deviceLabelById,
  deviceTimelineFilter = "all",
  onDeviceTimelineFilterChange,
  flowProjectRingEntries,
  flowProjectCenterPercent,
  focusDriftSection,
  dayBreakdownTiles,
  hasTimelineData,
  historyClassificationOptions,
  historySegments,
  browserHistoryBootstrapNotice,
  initialDataLoading,
  dayNavigationState,
  selectedDay,
  selectedDayLabel,
  startOfDayMinutes,
  statusRunning,
  recordingHealth,
  onRecordingRecovery,
  onOpenStorageSettings,
  totalSeconds,
  weekCalendarEvents,
  googleCalendarWeekEvents,
  googleCalendarWeekStatus,
  weekRefreshStatus,
  weekRows,
  weekCurrentCalendarDay,
  weekCurrentMinuteOfDay,
  onDismissDashboardAiRecovery,
  onOpenDashboardAiSetup,
  shareAccountScope = null,
  onManageCloudBilling,
  onSelectBillingPlan,
  onPeriodChange,
  onSelectDay,
  onSaveDashboardActivityValues,
  onAssignDashboardProject,
  onClassifyDashboardActivity,
  onDeleteDashboardActivity,
  onEditCategories,
  revealSegmentId = null,
  selectRevealedProjectRecord = false,
  onRevealSettled,
  yourDayRows = true,
  phoneTimeBlocks,
}: DashboardPageProps) {
  const { effectiveLanguage, t } = useLocalization();
  // The hours-down layout brings its settled activity details unless a caller chooses others.
  // The hours-down Day opens activities in the Breakdown panel; the hours-across layout keeps the popover.
  const inspection = yourDayRows ? YOUR_DAY_ROWS_INSPECTION : undefined;
  const productivityLevels = useProductivityLevels();
  const dayMainRef = useRef<HTMLDivElement>(null);
  // The loading Day draws the same chart and trend panels, so the transfer runs then too.
  useDayChartHeightTransfer(dayMainRef, dashPeriod === "Today" && !yourDayRows);
  const rememberedDayMinutes = useRef(new Map<string, number>());
  const dayScrollKey = JSON.stringify([shareAccountScope, deviceTimelineFilter, startOfDayMinutes, selectedDay]);
  const dayZoom = useTimelineZoomPreference("day");
  const weekZoom = useTimelineZoomPreference("week");
  const yourDayZoomPercent = dayZoom.percent;
  const [flowColorMode, setFlowColorMode] = useState<FlowColorMode>("category");
  // Shared by the Day view and WeekDashboard: the Breakdown side panel is one
  // surface across both dashboards, so its collapse state lives here (and in
  // localStorage) instead of per view.
  const [breakdownOpen, setBreakdownOpen] = useState(resolveInitialDashboardBreakdownOpen);
  const toggleBreakdown = () => {
    setBreakdownOpen((open) => {
      persistDashboardBreakdownOpen(!open);
      return !open;
    });
  };
  const classifiedResultIds = useMemo(
    () => classifiedDashboardSegmentIds(dashboardSegments, dashboardClassificationOptions),
    [dashboardSegments, dashboardClassificationOptions],
  );
  const resultRef = useProFunnelExposure<HTMLDivElement>(funnelEnabled,
    funnelResultEnabled && !initialDataLoading && !dashboardReplay && !dashboardAiRecoveryState
      && dashPeriod !== "Month" && (dashPeriod !== "Week" || weekRefreshStatus === "idle") && classifiedResultIds.size > 0
      ? { step: "classified_result_viewed", dashboard_period: dashPeriod === "Week" ? "week" : "day" }
      : null,
  );
  const pageClassName = [
    "page",
    dashPeriod === "Week" ? "page--week-dashboard" : null,
    initialDataLoading ? "page--loading-skeleton" : null,
  ].filter(Boolean).join(" ");
  const isDashboardReplayActive = dashboardReplay !== null;
  const flowPhoneTime = useMemo(
    () => (phoneTimeBlocks && phoneTimeBlocks.length > 0 && !isDashboardReplayActive ? { day: selectedDay, blocks: phoneTimeBlocks } : undefined),
    [isDashboardReplayActive, phoneTimeBlocks, selectedDay],
  );
  const hasMeasuredActivity = totalSeconds > 0 || hasTimelineData || isDashboardReplayActive;
  const logicalToday = logicalTodayIsoDate(startOfDayMinutes);
  const todayLogicalMinute = selectedDay === logicalToday && currentMinuteOfDay !== null
    ? logicalMinuteOfDay(currentMinuteOfDay, startOfDayMinutes)
    : null;
  const selectedDayDisplayLabel = effectiveLanguage !== "en" ? formatLocalizedDayLabel(selectedDay, effectiveLanguage) : selectedDayLabel;
  const emptyTimelineDetail = browserHistoryBootstrapNotice?.detail
    ?? (selectedDay !== logicalToday
      ? t("dashboard.today.noActivityForDayDetail", { date: selectedDayDisplayLabel })
      : statusRunning
      ? t("dashboard.today.trackerLiveDetail", { date: selectedDayDisplayLabel })
      : t("dashboard.today.trackerPausedDetail"));
  const showEmptyDayNote = !initialDataLoading && !hasTimelineData && !isDashboardReplayActive;
  // This computer's recording state explains only today's local timeline.
  const todayLocalHealth = !initialDataLoading && !isDashboardReplayActive && selectedDay === logicalToday
    && (deviceTimelineFilter === "all" || deviceTimelineFilter === "local") ? recordingHealth ?? null : null;
  const emptyDayHealth = showEmptyDayNote && !browserHistoryBootstrapNotice ? todayLocalHealth : null;
  // Earlier records do not imply this computer is still saving new activity.
  const databaseUnavailable = todayLocalHealth?.kind === "databaseUnavailable";
  const timelineHealth = todayLocalHealth?.kind === "storageFull" || databaseUnavailable ? todayLocalHealth : emptyDayHealth;
  const timelineGuidanceHealth = recordingNeedsGuidance(timelineHealth) ? timelineHealth : null;
  // The current-time annotation can cover activity cards on a populated day.
  // Give the full-disk action its own row and keep the time marker itself.
  const populatedStorageNote = timelineHealth?.kind === "storageFull" && !showEmptyDayNote;
  const guidanceAtNow = Boolean(yourDayRows) && showEmptyDayNote
    && timelineGuidanceHealth !== null && todayLogicalMinute !== null;
  const todayRecordingStopped = todayLocalHealth !== null && isRecordingStopped(todayLocalHealth);
  const focusSeconds = dashboardProductivityTotals.find((entry) => entry.productivity === "focus")?.totalSeconds ?? 0;
  const focusDuration = hasMeasuredActivity
    ? focusSeconds > 0
      ? formatLocalizedCompactDurationFromSeconds(focusSeconds, effectiveLanguage)
      : formatLocalizedDuration(0, effectiveLanguage)
    : null;
  const dayActiveCategoryEntries = buildActiveCategoryEntries(dashboardCategoryTotals);
  // The legend's group cards read the same totals as the Breakdown panel.
  const dayLegendCategorySeconds = Object.fromEntries(dashboardCategoryTotals.map((entry) => [entry.category, entry.totalSeconds])) as Partial<Record<ActivityCategory, number>>;
  const dayProductivityRingEntries = withLevelRingEntries(
    buildProductivityRingEntries(dashboardProductivityTotals).map((entry) => ({
      ...entry,
      label: localizedProductivityLabel(entry.key as ProductivityLabel, t),
    })),
    productivityLevels,
    neutralSecondsByCategory(dashboardCategoryTotals),
  );
  const dayProductivityCenterPercent = buildProductivityCenterPercent(dashboardProductivityTotals);
  const showProjectDonut = flowColorMode === "project" && (flowProjectRingEntries?.length ?? 0) > 0;
  // The day's timeline cards beside the rows, as the Week calendar draws
  // them. A block opens the activity card through its first painted cell.
  const openYourDayMinute = (minuteOfDay: number, target?: HTMLElement) => {
    const grid = dayMainRef.current?.querySelector<HTMLElement>(".flow-chart-grid--hours-down");
    if (!grid) return;
    // Use the first cell beginning inside the task. The containing cell can
    // still belong to the previous task when a card starts between ticks.
    const step = YOUR_DAY_FLOW_INTERVAL_MINUTES;
    const first = minuteOfDay + ((step - (((minuteOfDay - startOfDayMinutes) % step + step) % step)) % step);
    for (let offset = 0; offset < 60; offset += YOUR_DAY_FLOW_INTERVAL_MINUTES) {
      const cell = grid.querySelector<HTMLButtonElement>(`button.flow-cell[data-flow-minute="${(((first + offset) % 1440) + 1440) % 1440}"]`);
      if (cell) {
        // Carry keyboard intent from the activity card into the shared inspector.
        if (inspection?.presentation === "panel" && target?.matches(":focus-visible")) cell.focus({ preventScroll: true });
        cell.click();
        return;
      }
    }
  };
  const [yourDayHoveredGroup, setYourDayHoveredGroup] = useState<FlowBlockHoverGroup | null>(null);
  const yourDayLaneSource: YourDayLaneSource = {
    day: selectedDay,
    segments: dashboardSegments,
    classificationOptions: dashboardClassificationOptions,
    startOfDayMinutes,
    colorMode: flowColorMode === "project" && !projectModeAvailable ? "category" : flowColorMode,
    projectBySegmentId: activityInspectorProjectBySegmentId,
    projectLegend,
  };
  const yourDayRowAside: FlowChartRowAside | undefined = yourDayRows ? {
    header: <YourDayLaneTitle />,
    overlay: (phoneCellsByMinute, historySegmentId) => (
      <YourDayCardLane
        {...yourDayLaneSource}
        appIcons={appIcons}
        highlightedGroup={yourDayHoveredGroup}
        phoneCellsByMinute={phoneCellsByMinute}
        historySegmentId={historySegmentId}
        onOpenMinute={openYourDayMinute}
      />
    ),
    // Earlier records do not change whether this computer is recording now.
    now: guidanceAtNow || todayRecordingStopped || databaseUnavailable ? {
      recording: todayRecordingStopped ? "off" : databaseUnavailable ? "unknown" : null,
      note: guidanceAtNow ? <DashboardRecordingGuidance health={timelineGuidanceHealth} fallback={emptyTimelineDetail} placement="now"
        onRecover={onRecordingRecovery} onOpenStorage={onOpenStorageSettings} /> : null,
    } : undefined,
  } : undefined;
  // Day and Week keep the header in their main column whether or not the data
  // has arrived, so loading never moves it. It stays interactive during loading
  // so view changes never wait on tracker data.
  const headInsideBlock = dashPeriod === "Week" || dashPeriod === "Today";
  const pageHead = (
    <DashboardPageHeader
      dashPeriod={dashPeriod}
      initialDataLoading={initialDataLoading}
      dateNavigator={dashboardDateNavigator}
      deviceSelect={onDeviceTimelineFilterChange && deviceLabelById && deviceLabelById.size > 0 ? (
        <div title={deviceTimelineFilter === "all" ? t("dashboard.deviceElapsedTime") : undefined}>
          <SettingsSelect<DeviceTimelineFilter> ariaLabel={t("dashboard.deviceFilter")}
            className="dashboard-device-select" triggerVariant="header-action" value={deviceTimelineFilter}
            options={[
              { value: "all", label: t("dashboard.allDevices") },
              { value: "local", label: t("dashboard.thisMac") },
              ...[...deviceLabelById].map(([value, label]) => ({ value, label, title: label })),
            ]}
            onChange={onDeviceTimelineFilterChange} placement="below" />
        </div>
      ) : null}
      periodToggle={dashPeriod !== "Month" ? (
        <DayWeekToggle
          ariaLabel={t("dashboard.range.aria")}
          dayLabel={t("common.day")}
          period={dashPeriod}
          weekLabel={t("common.week")}
          onChange={onPeriodChange}
        />
      ) : null}
      focusDuration={focusDuration}
    />
  );

  return (
    <ActivityInspectionProvider
      options={inspection}
      scopeKey={`${dashPeriod}:${dashboardRange.startDay}:${dashboardRange.endDay}:${selectedDay}:${dayNavigationState ?? "ready"}`}
      onRequestOpen={() => { setBreakdownOpen(true); persistDashboardBreakdownOpen(true); }}
    >
    <div className={pageClassName}>
      <ModalPresence>
        {dashboardAiRecoveryState ? (
        <DashboardAiRecoveryOverlay
          funnelEnabled={funnelEnabled}
          billingCheckoutLoadingInterval={billingCheckoutLoadingInterval}
          billingPlansDisabled={billingPlansDisabled}
          billingPortalLoading={billingPortalLoading}
          individualPricingQuote={individualPricingQuote}
          state={dashboardAiRecoveryState}
          onClose={onDismissDashboardAiRecovery}
          onManageCloudBilling={onManageCloudBilling}
          onOpenAiSetup={onOpenDashboardAiSetup}
          onSelectBillingPlan={onSelectBillingPlan}
        />
        ) : null}
      </ModalPresence>

      {headInsideBlock ? null : pageHead}

      <DashboardDemoReplayBanner replay={dashboardReplay} />

      {dashPeriod === "Week" ? (
        <WeekDashboard
          colorMode={flowColorMode}
          onColorModeChange={setFlowColorMode}
          projectAssignments={weekProjectAssignments}
          projectWindowAssignments={weekProjectWindowAssignments}
          projectAssignmentsPending={weekProjectAssignments === undefined}
          projectModeHint={projectModeAvailable}
          funnelResultRef={resultRef}
          classifiedResultIds={classifiedResultIds}
          header={headInsideBlock ? pageHead : null}
          initialDataLoading={initialDataLoading}
          rows={weekRows}
          calendarEvents={weekCalendarEvents}
          googleCalendarEvents={googleCalendarWeekEvents}
          googleCalendarStatus={googleCalendarWeekStatus}
          segments={dashboardSegments}
          classificationOptions={dashboardClassificationOptions}
          appIcons={appIcons}
          startDay={dashboardRange.startDay}
          endDay={dashboardRange.endDay}
          categoryEntries={dashboardCategoryTotals}
          productivityEntries={dashboardProductivityTotals}
          totalSeconds={totalSeconds}
          refreshStatus={weekRefreshStatus}
          startOfDayMinutes={startOfDayMinutes}
          currentCalendarDay={weekCurrentCalendarDay ?? undefined}
          currentMinuteOfDay={weekCurrentMinuteOfDay ?? undefined}
          timeZoom={yourDayRows ? weekZoom : undefined}
          sideOpen={breakdownOpen}
          onToggleSide={toggleBreakdown}
          onSelectDay={(day) => {
            onPeriodChange("Today");
            onSelectDay(day);
          }}
          deviceLabelById={deviceLabelById}
          activityActionsEnabled={dashboardActivityActionsEnabled && !isDashboardReplayActive}
          projectOptions={activityInspectorProjectOptions}
          projectBySegmentId={activityInspectorProjectBySegmentId}
          onSaveActivityValues={onSaveDashboardActivityValues}
          onAssignProject={onAssignDashboardProject}
          onClassifyActivity={onClassifyDashboardActivity}
          onDeleteActivity={onDeleteDashboardActivity}
          onEditCategories={onEditCategories}
          revealSegmentId={revealSegmentId}
          selectRevealedProjectRecord={selectRevealedProjectRecord}
          onRevealSettled={onRevealSettled}
        />
      ) : dashPeriod === "Month" ? (initialDataLoading ? <MonthDashboardLoadingSkeleton /> : (
        <HistoryCalendarPanel
          segments={historySegments}
          selectedDay={selectedDay}
          classificationOptions={historyClassificationOptions}
          startOfDayMinutes={startOfDayMinutes}
          onSelectDay={onSelectDay}
        />
      )) : (
        // A loading Day draws this same chart frame and Breakdown rail with
        // placeholders, so nothing moves when the day arrives.
        <div
          className={`week-v2-grid week-v2-grid--calendar week-v2-grid--day${breakdownOpen ? " week-v2-grid--side-open" : ""}${yourDayRows ? " your-day-rows" : ""}${initialDataLoading ? " dashboard-loading-skeleton dashboard-loading-skeleton--today" : ""}`}
          data-time-zoom-percent={yourDayRows ? yourDayZoomPercent : undefined}
          data-day={selectedDay}
          data-day-navigation={dayNavigationState}
          role={initialDataLoading ? "status" : undefined}
          aria-live={initialDataLoading ? "polite" : undefined}
          aria-busy={initialDataLoading || dayNavigationState === "loading" || undefined}
          aria-label={initialDataLoading ? t("dashboard.loadingAria") : undefined}
        >
          <div className="day-split__main" ref={dayMainRef}>
            {headInsideBlock ? pageHead : null}
            {populatedStorageNote ? (
              <div className="dashboard-flow-storage-note" role="note">
                <DashboardRecordingGuidance health={timelineHealth}
                  fallback={emptyTimelineDetail} onOpenStorage={onOpenStorageSettings} />
              </div>
            ) : null}
            {/* Always render the flow chart frame — with the fixed legend and
                time axis and an empty grid when there's no data — so a data-less
                day (or a brief load) keeps the same block instead of collapsing
                to a bare card. */}
            <div className="flow-breakdown-layout flow-breakdown-layout--full" {...(dayNavigationState ? { inert: "" } : {})}>
              <div className="flow-breakdown-layout__chart" ref={resultRef}>
                <FlowChartView
                  classifiedResultIds={classifiedResultIds}
                  blocks={flowBlocks}
                  appIcons={appIcons}
                  currentMinuteOfDay={initialDataLoading ? null : currentMinuteOfDay}
                  intervalMinutes={YOUR_DAY_FLOW_INTERVAL_MINUTES}
                  startOfDayMinutes={startOfDayMinutes}
                  /* Keep the frame (legend + axis + empty grid) whenever there
                     are no blocks — an empty day, replay, OR the brief moment
                     mid day-navigation before the next day's blocks arrive —
                     so the chart never blanks out to nothing. */
                  showEmptyGrid={initialDataLoading || flowBlocks.length === 0 || isDashboardReplayActive}
                  loading={initialDataLoading}
                  categorySeconds={dayLegendCategorySeconds}
                  projectModeAvailable={projectModeAvailable}
                  projectLegend={projectLegend}
                  projectOptions={activityInspectorProjectOptions}
                  colorMode={flowColorMode}
                  onColorModeChange={setFlowColorMode}
                  deviceLabelById={deviceLabelById}
                  segments={dashboardSegments}
                  activityActionsEnabled={dashboardActivityActionsEnabled && !isDashboardReplayActive}
                  onSaveActivityValues={onSaveDashboardActivityValues}
                  onAssignProject={onAssignDashboardProject}
                  onClassifyActivity={onClassifyDashboardActivity}
                  onDeleteActivity={onDeleteDashboardActivity}
                  onEditCategories={onEditCategories}
                  classificationOptions={dashboardClassificationOptions}
                  revealSegmentId={revealSegmentId}
                  onRevealSettled={onRevealSettled}
                  timeZoom={yourDayRows ? dayZoom : undefined}
                  orientation={yourDayRows ? "hoursDown" : "hoursAcross"}
                  rowAside={yourDayRowAside}
                  scrollScale={yourDayRows && yourDayZoomPercent > 100 ? {
                    zoomPercent: yourDayZoomPercent,
                    onReadMinuteChange: minute => {
                      const memory = rememberedDayMinutes.current;
                      memory.delete(dayScrollKey);
                      memory.set(dayScrollKey, minute);
                      // Session-only reading positions, bounded even when browsing years of history.
                      if (memory.size > 32) memory.delete(memory.keys().next().value!);
                    },
                    dayKey: dayScrollKey,
                    initialScrollMinute: rememberedDayMinutes.current.get(dayScrollKey) ?? null,
                    // Every date opens at its first record; today waits for its
                    // records and uses now only when it has none.
                    initialMinute: flowBlocks.length
                      ? Math.min(...flowBlocks.map(block => logicalMinuteOfDay(block.minuteOfDay, startOfDayMinutes)))
                      : initialDataLoading ? null : todayLogicalMinute ?? 0,
                    nowMinute: todayLogicalMinute,
                  } : undefined}
                  onHoverGroupChange={yourDayRows ? setYourDayHoveredGroup : undefined}
                  phoneTime={initialDataLoading ? undefined : flowPhoneTime}
                />
              </div>
            </div>
            {(showEmptyDayNote || databaseUnavailable && !yourDayRows) && !guidanceAtNow ? (
              <div className="dashboard-flow-empty-note" role="note">
                <DashboardRecordingGuidance health={timelineHealth}
                  fallback={emptyTimelineDetail} onRecover={onRecordingRecovery} onOpenStorage={onOpenStorageSettings} />
                {browserHistoryBootstrapNotice ? (
                  <BrowserHistoryBootstrapNotice notice={browserHistoryBootstrapNotice} />
                ) : null}
              </div>
            ) : null}

            {yourDayRows ? null : (
              <>
                <div className="dashboard-insight-stack">
                  {focusDriftSection}
                </div>

                <AppUsagePanel
                  items={dashboardAppUsage}
                  periodLabel={dashPeriod.toLowerCase()}
                  totalSeconds={totalSeconds}
                  appIcons={appIcons}
                  emptyPresentation={isDashboardReplayActive ? "blank" : "message"}
                  loading={initialDataLoading}
                />
              </>
            )}
          </div>

          <BreakdownSidePanel
            interactionDisabled={Boolean(dayNavigationState)}
            open={breakdownOpen}
            onToggle={toggleBreakdown}
            ariaLabel={t("dashboard.today.breakdownAria")}
            toggleSubject="day breakdown"
            title={t("dashboard.today.breakdown")}
            showLabel={t("dashboard.today.showBreakdown")}
            collapseLabel={t("dashboard.today.collapseBreakdown")}
          >
            {initialDataLoading ? (
              <BreakdownLoadingRail period="day" showApps={yourDayRows} />
            ) : !hasMeasuredActivity ? (
              <div className="dashboard-breakdown-empty" role="status" aria-label={t("dashboard.today.breakdownAvailability")}>
                <span className="dashboard-breakdown-empty__marker" aria-hidden="true">—</span>
                <div>
                  <strong>{t("dashboard.today.noActivity")}</strong>
                  <p>{t("dashboard.today.noActivityDetail")}</p>
                </div>
              </div>
            ) : (
              <>
                {showProjectDonut ? (
                  <CompactRingChart
                    title={t("dashboard.today.projects")}
                    ariaLabel={t("dashboard.today.compactClassificationAria", { title: t("dashboard.today.projects") })}
                    entries={flowProjectRingEntries ?? []}
                    totalSeconds={totalSeconds}
                    centerPercent={flowProjectCenterPercent ?? 0}
                    flowBlocks={summaryFlowBlocks}
                    appIcons={appIcons}
                    language={effectiveLanguage}
                  />
                ) : (
                  <CompactRingChart
                    title={t("dashboard.today.productivity")}
                    ariaLabel={t("dashboard.today.compactClassificationAria", { title: t("dashboard.today.productivity") })}
                    entries={dayProductivityRingEntries}
                    totalSeconds={totalSeconds}
                    centerPercent={dayProductivityCenterPercent}
                    flowBlocks={summaryFlowBlocks}
                    appIcons={appIcons}
                    language={effectiveLanguage}
                  />
                )}
                <CompactClassificationBar<CategoryDuration>
                  title={t("dashboard.today.categories")}
                  ariaLabel={t("dashboard.today.compactClassificationAria", { title: t("common.category") })}
                  entries={dayActiveCategoryEntries}
                  totalSeconds={totalSeconds}
                  getKey={(entry) => entry.category}
                  getLabel={(entry) => localizedCategoryLabel(entry.category, t)}
                  getColor={(entry) => CATEGORY_COLORS[entry.category]}
                  getDotClassName={(entry) => `category-dot--${entry.category}`}
                  getAppBreakdown={(entry) => buildCompactClassificationBreakdown(summaryFlowBlocks, (block) => block.category === entry.category)}
                  appIcons={appIcons}
                  visibleLimit={5}
                  language={effectiveLanguage}
                />
                {dayBreakdownTiles}
                {yourDayRows ? <YourDayUsageSummary items={dashboardAppUsage} appIcons={appIcons} totalSeconds={totalSeconds} /> : null}
                <FocusSessionDayList day={selectedDay} startOfDayMinutes={startOfDayMinutes} />
              </>
            )}
          </BreakdownSidePanel>
        </div>
      )}
    </div>
    </ActivityInspectionProvider>
  );
}
