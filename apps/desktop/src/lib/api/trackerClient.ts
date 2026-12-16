import { invoke } from "@tauri-apps/api/core";
import { feedbackDiagnosticsInvokeCommands } from "./feedbackDiagnosticsClient";
import { confirmTrackerDatabaseRead, TrackerInvokeError } from "./trackerErrors";
import { screenContextPolicyChanging } from "./screenContextPolicyEvents";
import { DEFAULT_EXCLUDED_APPS, restoreCompactTimeline } from "@drifty/domain";
import type {
  SyncedDefinitionInput,
  SyncedDefinitionResult,
  ActivityBlockLabelRecord,
  ActivityTimelineWindowRecord,
  ActivityTimelineWindowSaveInput,
  ActivityTimelineWindowSaveResult,
  ActivityBlockUserLabelInput,
  ActivityClassificationRecord,
  ActivitySegment,
  AppIconMap,
  AppIdentity,
  BrowserHistoryEnvironment,
  BrowserHistoryImportPreview,
  BrowserHistoryImportQuery,
  BrowserHistoryImportResult,
  ClassificationMetrics,
  ClassificationQuery,
  UnclassifiedSegmentsQuery,
  ClassificationRule,
  ClassificationRuleApplyResult,
  ClassificationRuleCandidate,
  ClassificationRuleCandidateQuery,
  ClassificationRuleInput,
  CompactHistoryReuseHint,
  DeleteHistoryRangeQuery,
  DeleteHistoryRangeResult,
  DeveloperDiagnosticsSettings,
  DriftAlarmTrayStatus,
  CurrentActivitySnapshot,
  ExcludedAppRule,
  LiveTailQuery,
  Project,
  ProjectAnchor,
  ProjectAnchorKind,
  ProjectAssignmentCorrection,
  ProjectAssignmentRecord,
  ProjectAssignmentsSaveResult,
  ProjectInput,
  ProjectPassRun,
  ProjectPassRunInput,
  ProjectPassRunRecord,
  ProjectWindowAssignmentRecord,
  AiReviewEvent,
  AiReviewEventInput,
  AiReviewEventRevertResult,
  ProductivityShareMix,
  RawEventsQuery,
  SiteDuration,
  SyncApplyResult,
  SyncDeletionRecord,
  SyncDeletionScope,
  SyncDeletionScopeOptions,
  SyncDeletionsApplyResult,
  SyncedSegmentInput,
  SyncOutboxPage,
  SyncOutboxQuery,
  SyncPushRecoveryCommit,
  SyncStateSnapshot,
  TimelinePage,
  TimelinePageQuery,
  TimelineSearchQuery,
  TimelineQuery,
  TeamProject,
  TeamProjectInput,
  TeamProjectAssignmentRecord,
  TrackerApi,
  TrackerClientCommand,
  TrackerClientCommandArgs,
  TrackerClientCommandResult,
  TrackerLiveTail,
  TrackerStatus,
  TrayDisplayMode,
  TrayIconStyle,
} from "@drifty/domain";
import {
  previewAppIcons,
  previewCorrectProjectAssignment,
  previewClassificationRule,
  previewDeleteExcludedAppHistory,
  previewExcludedAppHistoryCount,
  previewGetClassificationRules,
  previewSaveClassificationRule,
  previewDeleteActivityBlockUserLabel,
  previewGetActivityBlockLabels,
  previewGetActivityTimelineCards,
  previewSaveActivityTimelineWindow,
  previewSaveActivityBlockUserLabel,
  previewDeleteActivitySegments,
  previewDeleteProject,
  previewHourlySummary,
  previewProjectAssignments,
  previewProjects,
  previewSaveClassifications,
  previewSaveProject,
  previewSaveProjectAssignments,
  previewStatus,
  previewTimeline,
  previewTimelinePage,
  previewTimelineSearch,
  previewTopSites,
  shouldUsePreviewData,
} from "./previewData";

function isTauriRuntime() {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

function normalizeStatus(status: Record<string, unknown>): TrackerStatus {
  const trackingPaused = Boolean(status.trackingPaused);
  return {
    // A persisted pause records the user's intent. A failed stop can leave the
    // daemon recording, so preserve the native observation until it is stopped.
    running: Boolean(status.running ?? status.isRunning),
    trackingPaused,
    accessibilityGranted: Boolean(status.accessibilityGranted),
    lastEventAt: (status.lastEventAt as string | null | undefined) ?? null,
    databasePath:
      (status.databasePath as string | null | undefined) ??
      (status.dbPath as string | null | undefined) ??
      null,
    trackerMode:
      (status.trackerMode as string | null | undefined) ??
      (status.sidecarMode as string | null | undefined) ??
      undefined,
    idleSeconds: typeof status.idleSeconds === "number" ? status.idleSeconds : null,
    idleDetectionAvailable: typeof status.idleDetectionAvailable === "boolean" ? status.idleDetectionAvailable : null,
    storageFreeBytes: typeof status.storageFreeBytes === "number" && Number.isFinite(status.storageFreeBytes) && status.storageFreeBytes >= 0
      ? status.storageFreeBytes
      : null,
    ...(["starting", "recording", "idle", "suppressed", "gap", "failed", "unknown"].includes(String(status.captureHealth))
      ? { captureHealth: status.captureHealth as TrackerStatus["captureHealth"] } : {}),
    ...(["storageFull", "storageBusy", "storageIo", "capture"].includes(String(status.captureFailureReason))
      ? { captureFailureReason: status.captureFailureReason as TrackerStatus["captureFailureReason"] } : {}),
    ...(status.statusIssue === "databaseUnavailable" ? { statusIssue: "databaseUnavailable" as const } : {}),
    message: (status.message as string | null | undefined) ?? undefined,
  };
}

function getTrackerUnavailableStatus(message: string): TrackerStatus {
  return {
    running: false,
    accessibilityGranted: false,
    lastEventAt: null,
    databasePath: null,
    trackerMode: "unavailable",
    message,
  };
}

function emptyBrowserHistoryImportPreview(query?: BrowserHistoryImportQuery): BrowserHistoryImportPreview {
  // Mirrors the Rust-side default lookback window (unwrap_or(2)).
  const lookbackDays = query?.lookbackDays ?? 2;
  const windowEnd = new Date();
  const windowStart = new Date(windowEnd.getTime() - lookbackDays * 24 * 60 * 60 * 1000);
  return {
    lookbackDays,
    candidateCount: 0,
    segmentCount: 0,
    estimatedSeconds: 0,
    browserCount: 0,
    profileCount: 0,
    databaseCount: 0,
    errorCount: 0,
    windowStart: windowStart.toISOString(),
    windowEnd: windowEnd.toISOString(),
  };
}

function emptyBrowserHistoryImportResult(query?: BrowserHistoryImportQuery): BrowserHistoryImportResult {
  return {
    ...emptyBrowserHistoryImportPreview(query),
    insertedCount: 0,
    skippedDuplicateCount: 0,
  };
}

async function safeInvoke<C extends TrackerClientCommand>(
  cmd: C,
  ...args: TrackerClientCommandArgs<C> extends undefined ? [] : [args: TrackerClientCommandArgs<C>]
): Promise<TrackerClientCommandResult<C> | null> {
  if (!isTauriRuntime()) {
    return null;
  }
  try {
    return await invoke<TrackerClientCommandResult<C>>(cmd, args[0] as Record<string, unknown> | undefined);
  } catch (error) {
    throw new TrackerInvokeError(cmd, error);
  }
}

/** Support collection has a bounded native read independent of app controls. */
export async function getFeedbackTrackerStatus(): Promise<TrackerStatus | null> {
  if (!isTauriRuntime()) return null;
  return normalizeStatus(await invoke<Record<string, unknown>>(feedbackDiagnosticsInvokeCommands.getTrackerStatus));
}

export const trackerClient: TrackerApi = {
  async getStatus() {
    if (shouldUsePreviewData()) return previewStatus();
    try {
      const status = await safeInvoke("tracker_get_status");
      if (!status) {
        return getTrackerUnavailableStatus("Tracker not available in this environment");
      }
      return normalizeStatus(status);
    } catch (error) {
      const message = error instanceof Error ? error.message : "Tracker status unavailable";
      return getTrackerUnavailableStatus(message);
    }
  },
  async start(options) {
    if (shouldUsePreviewData()) return previewStatus();
    const status = await safeInvoke("tracker_start", options?.resumePaused ? { resumePaused: true } : undefined);
    if (!status) {
      throw new Error("Tracker is not available. Please run the desktop app.");
    }
    return normalizeStatus(status);
  },
  async stop() {
    if (shouldUsePreviewData()) return { ...previewStatus(), running: false };
    const status = await safeInvoke("tracker_stop");
    if (!status) {
      throw new Error("Tracker is not available. Please run the desktop app.");
    }
    return normalizeStatus(status);
  },
  async getTimeline(query: TimelineQuery) {
    if (shouldUsePreviewData()) return previewTimeline(query);
    const startedAt = performance.now();
    const result = await safeInvoke("tracker_get_timeline", { query });
    if (Array.isArray(result)) confirmTrackerDatabaseRead(startedAt);
    return result ?? [];
  },
  async getCompactTimeline(query) {
    if (shouldUsePreviewData()) return previewTimeline(query);
    const packet = await safeInvoke("tracker_get_compact_timeline", { query });
    if (!packet) throw new Error("Tracker is not available. Please run the desktop app.");
    return restoreCompactTimeline(packet);
  },
  async getTimelinePage(query: TimelinePageQuery) {
    if (shouldUsePreviewData()) return previewTimelinePage(query);
    const result = await safeInvoke("tracker_get_timeline_page", { query });
    return result ?? { items: [], hasMore: false, nextCursor: null };
  },
  async searchTimeline(query: TimelineSearchQuery) {
    if (shouldUsePreviewData()) return previewTimelineSearch(query);
    const result = await safeInvoke("tracker_search_timeline", { query });
    return result ?? { items: [], hasMore: false, nextCursor: null };
  },
  async getDashboardWeekTimeline(query) {
    if (shouldUsePreviewData()) return previewTimeline(query);
    const result = await safeInvoke("tracker_get_dashboard_week_timeline", { query });
    return Array.isArray(result) ? result : [];
  },
  async getDashboardWeekTimelineSnapshot(query, reuse?: CompactHistoryReuseHint) {
    if (shouldUsePreviewData()) return previewTimeline(query);
    const result = await safeInvoke("tracker_get_dashboard_week_timeline", { query, snapshot: reuse ? { reuse } : {} });
    return result ?? [];
  },
  async getProjectTrendTimeline(query) {
    if (shouldUsePreviewData()) return previewTimeline(query);
    const result = await safeInvoke("tracker_get_project_trend_timeline", { query });
    return result ?? [];
  },
  async getLiveTail(query: LiveTailQuery) {
    if (shouldUsePreviewData()) {
      const status = previewStatus();
      const timelineQuery: TimelineQuery = query.start && query.end
        ? { start: query.start, end: query.end }
        : { day: new Date().toISOString().slice(0, 10) };
      const afterEndedAtMs = query.afterEndedAt ? new Date(query.afterEndedAt).getTime() : Number.NEGATIVE_INFINITY;
      const afterSegmentId = query.afterSegmentId ? Number(query.afterSegmentId) : null;
      const limit = query.limit ?? 8;
      const segments = previewTimeline(timelineQuery)
        .filter((segment) => {
          const endedAtMs = new Date(segment.endedAt).getTime();
          const segmentId = Number(segment.id);
          return (
            (Number.isFinite(endedAtMs) && endedAtMs > afterEndedAtMs) ||
            (afterSegmentId !== null && Number.isFinite(segmentId) && segmentId > afterSegmentId)
          );
        })
        .slice(-limit);
      return {
        running: Boolean(status.running ?? status.isRunning),
        trackerMode: status.trackerMode ?? null,
        lastEventAt: status.lastEventAt ?? null,
        segments,
      };
    }
    const startedAt = performance.now();
    const result = await safeInvoke("tracker_get_live_tail", { query });
    if (result && Array.isArray(result.segments) && result.trackerMode !== "unavailable") {
      confirmTrackerDatabaseRead(startedAt);
    }
    return result ?? {
      running: false,
      trackerMode: "unavailable",
      lastEventAt: null,
      segments: [],
    };
  },
  async getCurrentSnapshot() {
    const snapshot = await safeInvoke("tracker_get_current_snapshot");
    if (!snapshot) return null;
    // Windows failures use the unknown source. Keep macOS' existing response
    // contract, and allow a verified app whose actual name is Unavailable.
    if (snapshot.source === "unknown" && (snapshot.frontmostCaptureSource === "unavailable"
      || (snapshot.frontmostCaptureSource == null && snapshot.appName.trim() === "Unavailable" && !snapshot.bundleId))) return null;
    return snapshot;
  },
  async getHourlySummary(query: TimelineQuery) {
    if (shouldUsePreviewData()) return previewHourlySummary(query);
    const buckets = await safeInvoke("tracker_get_hourly_summary", { query });

    if (!buckets) return [];

    return buckets.map((bucket) => ({
      hour: bucket.hour ?? bucket.hourLabel ?? "00:00",
      totalSeconds: bucket.totalSeconds ?? bucket.durationSeconds ?? 0,
      appBreakdown:
        bucket.appBreakdown ??
        (bucket.topApps ?? []).map((entry) => ({
          appName: entry.appName,
          totalSeconds: entry.durationSeconds,
        })),
    }));
  },
  async getRawEvents(query: RawEventsQuery) {
    const result = await safeInvoke("tracker_get_raw_events", { query });
    return result ?? [];
  },
  async getTopSites(query: import("@drifty/domain").TopSitesQuery) {
    if (shouldUsePreviewData()) return previewTopSites(query);
    const result = await safeInvoke("tracker_get_top_sites", { query });
    return result ?? [];
  },
  async setBrowserContentIntent(enabled) {
    return safeInvoke("tracker_set_browser_content_intent", { enabled });
  },

  async setDeveloperDiagnostics(settings: DeveloperDiagnosticsSettings) {
    if (shouldUsePreviewData()) return;
    await safeInvoke("tracker_set_developer_diagnostics", { query: settings });
  },
  async setCapturePolicy(policy) {
    if (shouldUsePreviewData()) return;
    await safeInvoke("tracker_set_capture_policy", { query: policy });
  },
  async getAppIcons(apps: AppIdentity[]) {
    if (shouldUsePreviewData()) return previewAppIcons(apps);
    const result = await safeInvoke("tracker_get_app_icons", { query: { apps } });
    if (result) return result;
    if (typeof window !== "undefined" && !("__TAURI_INTERNALS__" in window)) return previewAppIcons(apps);
    return {};
  },
  async getSiteIcons(domains: string[], options?: { cachedOnly?: boolean }) {
    if (shouldUsePreviewData()) return {};
    const result = await safeInvoke("tracker_get_site_icons", { query: { domains, cachedOnly: options?.cachedOnly === true } });
    return result ?? {};
  },
  async clearIconCaches(): Promise<{ reclaimedBytes: number }> {
    if (shouldUsePreviewData()) return { reclaimedBytes: 0 };
    const result = await safeInvoke("tracker_clear_icon_caches");
    return result ?? { reclaimedBytes: 0 };
  },
  async getUnclassifiedSegments(query: UnclassifiedSegmentsQuery) {
    if (shouldUsePreviewData()) return [];
    const result = await safeInvoke("tracker_get_unclassified_segments", { query });
    return result ?? [];
  },
  async getReusableAiClassifications(inputFingerprints: string[]) {
    if (shouldUsePreviewData()) return {};
    const result = await safeInvoke("tracker_get_reusable_ai_classifications", { query: { inputFingerprints } });
    return result ?? {};
  },
  async getClassificationRules() {
    if (shouldUsePreviewData()) return previewGetClassificationRules();
    const result = await safeInvoke("tracker_get_classification_rules");
    return result ?? [];
  },
  async saveClassificationRule(input: ClassificationRuleInput) {
    if (shouldUsePreviewData()) return previewSaveClassificationRule(input);
    const result = await safeInvoke("tracker_save_classification_rule", { query: { input } });
    return result ?? {
      id: "",
      targetKind: input.targetKind,
      targetValue: input.targetValue,
      matchScope: input.matchScope ?? "surface",
      detailKind: input.detailKind ?? null,
      detailValue: input.detailValue ?? null,
      category: input.category,
      productivity: input.productivity,
      enabled: input.enabled ?? true,
      confidence: input.confidence ?? null,
    };
  },
  async deleteClassificationRule(id: string) {
    const result = await safeInvoke("tracker_delete_classification_rule", { query: { id } });
    return result ?? { deleted: 0 };
  },
  async getExcludedApps(query?: { includeTombstones?: boolean }) {
    if (shouldUsePreviewData()) return [...DEFAULT_EXCLUDED_APPS];
    const result = await safeInvoke("tracker_get_excluded_apps", { query });
    return result ?? [...DEFAULT_EXCLUDED_APPS];
  },
  async saveExcludedApp(rule: ExcludedAppRule) {
    if (shouldUsePreviewData()) return rule;
    screenContextPolicyChanging();
    const result = await safeInvoke("tracker_save_excluded_app", { query: rule });
    return result ?? rule;
  },
  async deleteExcludedApp(id: string) {
    if (shouldUsePreviewData()) return { deleted: true };
    screenContextPolicyChanging();
    const result = await safeInvoke("tracker_delete_excluded_app", { query: { id } });
    return result ?? { deleted: false };
  },
  async getExcludedAppHistoryCount(query: { name: string; bundleId?: string | null; siteDomain?: string | null }) {
    if (shouldUsePreviewData()) return previewExcludedAppHistoryCount(query);
    const result = await safeInvoke("tracker_get_excluded_app_history_count", { query });
    return result ?? { count: 0 };
  },
  async deleteExcludedAppHistory(query: { name: string; bundleId?: string | null; siteDomain?: string | null }) {
    if (shouldUsePreviewData()) return previewDeleteExcludedAppHistory(query);
    screenContextPolicyChanging();
    const result = await safeInvoke("tracker_delete_excluded_app_history", { query });
    return result ?? { deleted: 0 };
  },
  async getRecentApps(query?: { limit?: number }) {
    const previewRecents = [
      { name: "Safari", bundleId: "com.apple.Safari", lastSeenAt: "2026-09-11T09:40:00.000Z", totalSeconds: 5400 },
      { name: "Slack", bundleId: "com.tinyspeck.slackmacgap", lastSeenAt: "2026-09-11T09:10:00.000Z", totalSeconds: 3200 },
      { name: "Visual Studio Code", bundleId: "com.microsoft.VSCode", lastSeenAt: "2026-09-11T08:50:00.000Z", totalSeconds: 9100 },
      { name: "Spotify", bundleId: "com.spotify.client", lastSeenAt: "2026-09-11T08:20:00.000Z", totalSeconds: 1800 },
    ].slice(0, query?.limit ?? 4);
    if (shouldUsePreviewData()) return previewRecents;
    const result = await safeInvoke("tracker_get_recent_apps", { query });
    if (result) return result;
    if (typeof window !== "undefined" && !("__TAURI_INTERNALS__" in window)) return previewRecents;
    return [];
  },
  async deleteActivitySegments(ids: readonly string[]) {
    if (shouldUsePreviewData()) return previewDeleteActivitySegments(ids);
    screenContextPolicyChanging();
    const result = await safeInvoke("tracker_delete_activity_segments", { query: { ids } });
    return result ?? { deleted: 0 };
  },
  async deleteHistoryRange(query: DeleteHistoryRangeQuery) {
    if (query.scopes.activity && !query.dryRun) screenContextPolicyChanging();
    const result = await safeInvoke("tracker_delete_history_range", { query });
    return result ?? {
      activitySegments: 0,
      classifications: 0,
      youtubeMetadata: 0,
      dryRun: query.dryRun ?? false,
    };
  },
  async searchClassificationRuleCandidates(query: ClassificationRuleCandidateQuery) {
    const result = await safeInvoke("tracker_search_classification_rule_candidates", { query });
    return result ?? [];
  },
  async previewClassificationRule(input: ClassificationRuleInput) {
    if (shouldUsePreviewData()) return previewClassificationRule(input);
    const result = await safeInvoke("tracker_preview_classification_rule", { query: { input } });
    return result ?? { matchedCount: 0, matchedSeconds: 0, manualCount: 0 };
  },
  async applyClassificationRules(query?: ClassificationQuery) {
    const result = await safeInvoke("tracker_apply_classification_rules", { query });
    return result ?? { matchedCount: 0, appliedCount: 0, skippedCount: 0 };
  },
  async saveClassifications(classifications: ActivityClassificationRecord[]) {
    if (shouldUsePreviewData()) return previewSaveClassifications(classifications);
    const result = await safeInvoke("tracker_save_classifications", { query: { classifications } });
    return result ?? { saved: 0 };
  },
  async refreshNonAiClassifications(query: ClassificationQuery) {
    const result = await safeInvoke("tracker_refresh_non_ai_classifications", { query });
    return result ?? { deleted: 0 };
  },
  async getClassificationMetrics(query: ClassificationQuery) {
    const result = await safeInvoke("tracker_get_classification_metrics", { query });
    return result ?? {
      totalSegments: 0,
      classifiedSegments: 0,
      unclassifiedSegments: 0,
      aiClassifiedSegments: 0,
      staleClassifications: 0,
    };
  },
  async getProjects() {
    if (shouldUsePreviewData()) return previewProjects();
    const result = await safeInvoke("tracker_get_projects");
    return result ?? [];
  },
  async getDevSignals(query: TimelineQuery) {
    // The Rust command takes day/start/end as flat args, mirroring the sidecar payload.
    const result = await safeInvoke("tracker_get_dev_signals", { ...query });
    return result ?? null;
  },
  async getAgentConcurrencyPeak(query: TimelineQuery) {
    const result = await safeInvoke("tracker_get_agent_concurrency_peak", { ...query });
    return result ?? null;
  },
  async getDevRepos() {
    const result = await safeInvoke("tracker_get_dev_repos");
    return result?.repos ?? [];
  },
  async syncDevSignals(backfillDays?: number) {
    const result = await safeInvoke("tracker_sync_dev_signals", backfillDays === undefined ? {} : { backfillDays });
    return result ?? null;
  },
  async listSshAgentSources() {
    const result = await safeInvoke("tracker_list_ssh_agent_sources");
    return result ?? {
      ok: true,
      code: "unavailable",
      message: "SSH config discovery is available in the Drifty desktop app.",
      aliases: [],
    };
  },
  async testSshAgentSource(host: string) {
    const result = await safeInvoke("tracker_test_ssh_agent_source", { host });
    return result ?? {
      ok: false,
      code: "unavailable",
      message: "SSH collection is available in the Drifty desktop app.",
      host,
    };
  },
  async collectSshAgentSource(host: string, backfillDays?: number) {
    const result = await safeInvoke(
      "tracker_collect_ssh_agent_source",
      backfillDays === undefined ? { host } : { host, backfillDays },
    );
    return result ?? {
      ok: false,
      code: "unavailable",
      message: "SSH collection is available in the Drifty desktop app.",
      host,
      providers: [],
      turnsFound: 0,
      turnsIngested: 0,
      commitsFound: 0,
      commitsIngested: 0,
      filesScanned: 0,
      truncated: false,
    };
  },
  async saveProject(input: ProjectInput) {
    if (shouldUsePreviewData()) return previewSaveProject(input);
    const result = await safeInvoke("tracker_save_project", { query: { input } });
    return result ?? {
      id: input.id ?? "",
      name: input.name,
      description: input.description,
      color: input.color ?? "",
      status: input.status ?? "active",
      anchors: [],
      createdAt: "",
      updatedAt: "",
    };
  },
  async deleteProject(id: string) {
    if (shouldUsePreviewData()) return previewDeleteProject(id);
    const result = await safeInvoke("tracker_delete_project", { query: { id } });
    return result ?? { deleted: 0 };
  },
  async saveProjectAnchors(projectId: string, anchors: ProjectAnchor[]) {
    const result = await safeInvoke("tracker_save_project_anchors", { query: { projectId, anchors } });
    return result ?? [];
  },
  async deleteProjectAnchor(projectId: string, kind: ProjectAnchorKind, value: string) {
    const result = await safeInvoke("tracker_delete_project_anchor", { query: { projectId, kind, value } });
    return result ?? { deleted: 0 };
  },
  async saveProjectAssignments(assignments: ProjectAssignmentRecord[]) {
    if (shouldUsePreviewData()) return previewSaveProjectAssignments(assignments);
    const result = await safeInvoke("tracker_save_project_assignments", { query: { assignments } });
    return result ?? { saved: 0, skippedManual: 0 };
  },
  async correctProjectAssignment(correction: ProjectAssignmentCorrection) {
    if (shouldUsePreviewData()) return previewCorrectProjectAssignment(correction);
    const result = await safeInvoke("tracker_save_project_assignments", { query: { correction } });
    return result ?? { saved: 0, skippedManual: 0 };
  },
  async getProjectAssignments(query: TimelineQuery) {
    if (shouldUsePreviewData()) return previewProjectAssignments(query);
    const result = await safeInvoke("tracker_get_project_assignments", { query });
    return result ?? [];
  },
  async saveProjectWindowAssignments(assignments: ProjectWindowAssignmentRecord[]) {
    const result = await safeInvoke("tracker_save_project_window_assignments", { query: { assignments } });
    return result ?? { saved: 0, skippedManual: 0 };
  },
  async getProjectWindowAssignments(query: TimelineQuery) {
    if (shouldUsePreviewData()) return [];
    const result = await safeInvoke("tracker_get_project_window_assignments", { query });
    return result ?? [];
  },
  async getActivityBlockLabels(query: TimelineQuery): Promise<ActivityBlockLabelRecord[]> {
    if (shouldUsePreviewData()) return previewGetActivityBlockLabels(query);
    const result = await safeInvoke("tracker_get_activity_block_labels", { query });
    return result ?? [];
  },
  async getActivityTimelineCards(query: TimelineQuery): Promise<ActivityTimelineWindowRecord[]> {
    if (shouldUsePreviewData()) return previewGetActivityTimelineCards(query);
    const result = await safeInvoke("tracker_get_activity_timeline_cards", { query });
    return result ?? [];
  },
  async saveActivityTimelineWindow(window: ActivityTimelineWindowSaveInput): Promise<ActivityTimelineWindowSaveResult> {
    if (shouldUsePreviewData()) return previewSaveActivityTimelineWindow(window);
    const result = await safeInvoke("tracker_save_activity_timeline_window", { query: { window } });
    return result ?? { saved: 0, replaced: 0, cards: 0 };
  },
  async saveActivityBlockUserLabel(label: ActivityBlockUserLabelInput, previousBlockKey?: string | null): Promise<ActivityBlockLabelRecord> {
    if (shouldUsePreviewData()) return previewSaveActivityBlockUserLabel(label, previousBlockKey);
    const result = await safeInvoke("tracker_save_activity_block_user_label", { query: { label, previousBlockKey: previousBlockKey ?? null } });
    if (!result) throw new Error("The tracker is not available.");
    return result;
  },
  async deleteActivityBlockUserLabel(blockKey: string) {
    if (shouldUsePreviewData()) return previewDeleteActivityBlockUserLabel(blockKey);
    const result = await safeInvoke("tracker_delete_activity_block_user_label", { query: { blockKey } });
    return result ?? { deleted: 0 };
  },
  async getTeamProjects() {
    const result = await safeInvoke("tracker_get_team_projects");
    return result ?? [];
  },
  async upsertTeamProjects(organizationId: string, projects: TeamProjectInput[]) {
    const result = await safeInvoke("tracker_upsert_team_projects", { query: { organizationId, projects } });
    return result ?? [];
  },
  async saveTeamProjectAssignments(assignments: TeamProjectAssignmentRecord[]) {
    const result = await safeInvoke("tracker_save_team_project_assignments", { query: { assignments } });
    return result ?? { saved: 0, skippedManual: 0 };
  },
  async getTeamProjectAssignments(query: TimelineQuery) {
    const result = await safeInvoke("tracker_get_team_project_assignments", { query });
    return result ?? [];
  },
  async recordProjectPass(input: ProjectPassRunInput) {
    const result = await safeInvoke("tracker_record_project_pass", { query: { input } });
    return result ?? { id: 0, ranAt: "" };
  },
  async getProjectPassRuns(query: TimelineQuery) {
    const result = await safeInvoke("tracker_get_project_pass_runs", { query });
    return result ?? [];
  },
  async saveAiReviewEvents(events: AiReviewEventInput[]) {
    const result = await safeInvoke("tracker_save_ai_review_events", { query: { events } });
    return result ?? { saved: 0 };
  },
  async getAiReviewEvents(query: TimelineQuery) {
    const result = await safeInvoke("tracker_get_ai_review_events", { query });
    return result ?? [];
  },
  async revertAiReviewEvent(id: number) {
    const result = await safeInvoke("tracker_revert_ai_review_event", { query: { id } });
    return result ?? { reverted: false, restored: false };
  },
  async previewBrowserHistoryImport(query?: BrowserHistoryImportQuery) {
    if (shouldUsePreviewData()) return emptyBrowserHistoryImportPreview(query);
    const result = await safeInvoke("tracker_preview_browser_history_import", { query: query ?? {} });
    return result ?? emptyBrowserHistoryImportPreview(query);
  },
  async importBrowserHistory(query?: BrowserHistoryImportQuery) {
    if (shouldUsePreviewData()) return emptyBrowserHistoryImportResult(query);
    const result = await safeInvoke("tracker_import_browser_history", { query: query ?? {} });
    return result ?? emptyBrowserHistoryImportResult(query);
  },
  async getBrowserHistoryEnvironment(): Promise<BrowserHistoryEnvironment> {
    const fallback: BrowserHistoryEnvironment = { safariHistoryReadable: false, defaultBrowserIsSafari: false };
    if (shouldUsePreviewData()) return fallback;
    const result = await safeInvoke("tracker_get_browser_history_environment");
    return result ?? fallback;
  },
  async getSyncOutbox(query: SyncOutboxQuery): Promise<SyncOutboxPage> {
    const fallback: SyncOutboxPage = { items: [], batchMaxSeq: query.afterSeq, counterSeq: query.afterSeq, pendingCount: 0 };
    if (shouldUsePreviewData()) return fallback;
    const result = await safeInvoke("tracker_get_sync_outbox", { query });
    return result ?? fallback;
  },
  async getSyncState(): Promise<SyncStateSnapshot> {
    const fallback: SyncStateSnapshot = { state: {}, counterSeq: 0, pendingDeletions: 0 };
    if (shouldUsePreviewData()) return fallback;
    const result = await safeInvoke("tracker_get_sync_state");
    return result ?? fallback;
  },
  async setSyncState(entries: Record<string, string | null>, recovery?: SyncPushRecoveryCommit) {
    if (shouldUsePreviewData()) return { written: 0 };
    const result = await safeInvoke("tracker_set_sync_state", { query: { entries, recovery } });
    return result ?? { written: 0 };
  },
  async setTeamPauseLock(spans) {
    if (shouldUsePreviewData()) return;
    await safeInvoke("tracker_set_team_pause_lock", { spans });
  },
  async applySyncedDefinition(input: SyncedDefinitionInput): Promise<SyncedDefinitionResult> {
    if (shouldUsePreviewData()) return { applied: false, value: null, ledger: "{}", reason: "local_changed" };
    const result = await safeInvoke("tracker_apply_synced_definition", { query: { input } });
    if (!result) throw new Error("The tracker did not acknowledge the synced definition.");
    return result;
  },
  async applySyncedSegments(segments: SyncedSegmentInput[]): Promise<SyncApplyResult> {
    const fallback: SyncApplyResult = { inserted: 0, updated: 0, skipped: segments.length };
    if (shouldUsePreviewData()) return fallback;
    const result = await safeInvoke("tracker_apply_synced_segments", { query: { segments } });
    return result ?? fallback;
  },
  async getPendingSyncDeletions(limit?: number, options?: SyncDeletionScopeOptions): Promise<SyncDeletionRecord[]> {
    if (shouldUsePreviewData()) return [];
    const result = await safeInvoke("tracker_get_pending_sync_deletions", {
      query: {
        limit,
        ...(options?.scope ? { scope: options.scope } : {}),
        ...(options?.createdAfter ? { createdAfter: options.createdAfter } : {}),
      },
    });
    return result ?? [];
  },
  async markSyncDeletionsPushed(deletionUids: readonly string[], options?: { scope?: SyncDeletionScope }) {
    if (shouldUsePreviewData()) return { marked: 0 };
    const result = await safeInvoke("tracker_mark_sync_deletions_pushed", {
      query: { deletionUids, ...(options?.scope ? { scope: options.scope } : {}) },
    });
    return result ?? { marked: 0 };
  },
  async applySyncedDeletions(deletions: SyncDeletionRecord[]): Promise<SyncDeletionsApplyResult> {
    const fallback: SyncDeletionsApplyResult = { applied: 0, skipped: deletions.length };
    if (shouldUsePreviewData()) return fallback;
    const result = await safeInvoke("tracker_apply_synced_deletions", { query: { deletions } });
    return result ?? fallback;
  },
  async purgeRemoteSegments() {
    if (shouldUsePreviewData()) return { purged: 0 };
    const result = await safeInvoke("tracker_purge_remote_segments");
    return result ?? { purged: 0 };
  },
  async updateTrayProductivityIcon(mix: ProductivityShareMix) {
    if (shouldUsePreviewData()) return;
    await safeInvoke("tray_update_productivity_icon", {
      focus: mix.focus,
      drift: mix.drift,
      neutral: mix.neutral,
    });
  },
  async updateTrayIconStyle(style: TrayIconStyle) {
    if (shouldUsePreviewData()) return;
    await safeInvoke("tray_update_icon_style", { style });
  },
  async updateTrayDisplayMode(mode: TrayDisplayMode, focusSeconds: number) {
    if (shouldUsePreviewData()) return;
    await safeInvoke("tray_update_display_mode", { mode, focusSeconds });
  },
  async updateTrayDriftAlarmStatus(status: DriftAlarmTrayStatus) {
    if (shouldUsePreviewData()) return;
    await safeInvoke("tray_update_drift_alarm_status", { status });
  },
  async updateTrayLanguage(language: string) {
    if (shouldUsePreviewData()) return;
    await safeInvoke("tray_set_language", { language });
  },
};
