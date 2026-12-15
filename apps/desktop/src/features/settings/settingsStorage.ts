import type { AppThemeColorKey, ColorOption } from "./SettingsColorControls";
import type { ActivityCategory, AdaptiveContextSourceFamily, ProductivityLabel } from "@drifty/domain";
import { isCustomActivityCategory, normalizeCategoryCustomizations, normalizeCategoryOrder, normalizeProductivityOrder, normalizeProjectOrder, normalizeProductivityCustomizations, type ProductivityDisplayId, type CategoryCustomizations, type ProductivityCustomizations } from "@drifty/domain";
import { formatStartOfDayOptionLabel } from "../../lib/formatting";
import { darkAccentTone } from "../../lib/accentTone";
import { changedDefinitionKeys, stableJson, stampDefinitions } from "./categoryDefinitionLedger";

export type ThemeMode = "light" | "dark";
export type ThemePreference = ThemeMode | "system";

export type StartOfWeek = "sunday" | "monday" | "saturday";

export type CategoryColorOverrides = Partial<Record<ActivityCategory, string>>;

export type AppThemeColorOverrides = Partial<Record<AppThemeColorKey, string>>;

export const THEME_STORAGE_KEY = "drifty.theme";

export const SIDEBAR_COLLAPSED_STORAGE_KEY = "drifty.sidebar.collapsed";

export const DASHBOARD_BREAKDOWN_OPEN_STORAGE_KEY = "drifty.dashboard.breakdownOpen";

export const DASHBOARD_PERIOD_STORAGE_KEY = "drifty.dashboard.period.v1";

export const AI_CLASSIFICATION_VISIBILITY_STORAGE_KEY = "drifty.dev.showAiClassificationImpact";
export const AI_AVAILABILITY_GATE_DEV_DISABLED_STORAGE_KEY = "drifty.dev.disableAiAvailabilityGate";
export const BUILT_IN_HEURISTICS_UNAVAILABLE_SINCE_STORAGE_KEY = "drifty.classification.builtInHeuristicsUnavailableSince.v1";
export const RECOVERY_RANGE_END_STORAGE_KEY = "drifty.classification.recoveryRangeEnd.v1";

export const DEV_MODE_STORAGE_KEY = "drifty.dev.mode";
export const LEGACY_DEVICE_SYNC_ENABLED_STORAGE_KEY = "drifty.deviceSync.enabled";
const DEVICE_SYNC_ENABLED_STORAGE_PREFIX = "drifty.deviceSync.enabled.v2";
export const WEB_ACCOUNT_PREVIEW_STORAGE_KEY = "drifty.dev.webAccountPreview";

export const TEAMS_BETA_STORAGE_KEY = "drifty.dev.teamsBeta";
export const PROFILE_BETA_STORAGE_KEY = "drifty.dev.profileBeta";
export const AGENTS_BETA_STORAGE_KEY = "drifty.dev.agentsBeta";
export const MEMORY_BETA_STORAGE_KEY = "drifty.dev.memoryBeta";
export const SIDEBAR_ONLY_LAYOUT_BETA_STORAGE_KEY = "drifty.dev.sidebarOnlyLayoutBeta";
export const AI_NOTICE_BETA_STORAGE_KEY = "drifty.dev.aiNoticeBeta";
export const BREAKDOWN_PATTERNS_PREVIEW_STORAGE_KEY = "drifty.dev.breakdownPatternsPreview";
export const WINDOWS_BLUR_STORAGE_KEY = "drifty.windowsBlur.v1";
export const LEGACY_WINDOWS_BLUR_PREVIEW_STORAGE_KEY = "drifty.dev.windowsBlurPreview";
export const FLOATING_COMPANION_DEV_STORAGE_KEY = "drifty.dev.floatingCompanion";
export const ENHANCED_CONTEXT_ENABLED_STORAGE_KEY = "drifty.dev.enhancedContext.enabled";
export const ENHANCED_CONTEXT_CAPTURE_LOCAL_STORAGE_KEY = "drifty.dev.enhancedContext.captureLocal";
export const ENHANCED_CONTEXT_RETRY_LOW_CONFIDENCE_STORAGE_KEY = "drifty.dev.enhancedContext.retryLowConfidence";
export const ENHANCED_CONTEXT_DEBUG_LOGGING_STORAGE_KEY = "drifty.dev.enhancedContext.debugLogging";

export const FORCE_CHROMIUM_AX_CAPTURE_STORAGE_KEY = "drifty.dev.forceChromiumAxCapture";

export const FORCE_FRONTMOST_FALLBACK_CAPTURE_STORAGE_KEY = "drifty.dev.forceFrontmostFallbackCapture";

export const FORCE_BROWSER_HISTORY_URL_FALLBACK_STORAGE_KEY = "drifty.dev.forceBrowserHistoryUrlFallback";

export const FORCE_CHROMIUM_AX_EXTREME_NUDGE_STORAGE_KEY = "drifty.dev.forceChromiumAxExtremeNudge";

export const DAILY_RECORD_PREVIEW_STORAGE_KEY = "drifty.dev.dailyRecordPreview";
export const DEMO_DASHBOARD_REPLAY_PRE_ROLL_SECONDS_STORAGE_KEY = "drifty.dev.dashboardReplay.preRollSeconds";

export const DEMO_DASHBOARD_REPLAY_DURATION_SECONDS_STORAGE_KEY = "drifty.dev.dashboardReplay.durationSeconds";

export const START_OF_DAY_STORAGE_KEY = "drifty.general.startOfDayMinutes";

export const START_OF_WEEK_STORAGE_KEY = "drifty.general.startOfWeek";

export const CATEGORY_COLOR_STORAGE_KEY = "drifty.theme.categoryColors.v1";

/**
 * Category names, descriptions, and productivity preferences (the category
 * editor). Kept on this device; with device sync on, they also sync to the
 * account's other devices through owner-only account storage (see
 * categoryDefinitionsAccountSync). Descriptions are sent only to the user's
 * classification provider, and names never reach shared surfaces.
 */
export const CATEGORY_CUSTOMIZATION_STORAGE_KEY = "drifty.categoryCustomizations.v1";
/** Same-window change signal; other windows observe the storage event. */
export const CATEGORY_CUSTOMIZATION_CHANGED_EVENT = "drifty:category-customizations-changed";
/**
 * Productivity label names and descriptions (the category editor's
 * Productivity group). Same locality as category customizations, and the same
 * change signal so every reader refreshes both together.
 */
export const PRODUCTIVITY_CUSTOMIZATION_STORAGE_KEY = "drifty.productivityCustomizations.v1";
/** The user's category order (ids). Kept and synced like the definitions. */
export const CATEGORY_ORDER_STORAGE_KEY = "drifty.categoryOrder.v1";
export const PRODUCTIVITY_ORDER_STORAGE_KEY = "drifty.productivityOrder.v1";
export const PROJECT_ORDER_STORAGE_KEY = "drifty.projectOrder.v1";

export const APP_THEME_COLOR_STORAGE_KEY = "drifty.theme.appColors.v1";

export const DEFAULT_START_OF_DAY_MINUTES = 4 * 60;

export const DEFAULT_START_OF_WEEK: StartOfWeek = "monday";

export const DEMO_DASHBOARD_REPLAY_PRE_ROLL_DEFAULT_SECONDS = 5;

export const DEMO_DASHBOARD_REPLAY_PRE_ROLL_MIN_SECONDS = 0;

export const DEMO_DASHBOARD_REPLAY_PRE_ROLL_MAX_SECONDS = 15;

export const DEMO_DASHBOARD_REPLAY_DURATION_DEFAULT_SECONDS = 45;

export const DEMO_DASHBOARD_REPLAY_DURATION_MIN_SECONDS = 15;

export const DEMO_DASHBOARD_REPLAY_DURATION_MAX_SECONDS = 180;

export const HEX_COLOR_PATTERN = /^#[0-9a-f]{6}$/i;

export type DemoDashboardReplaySettings = {
  readonly preRollSeconds: number;
  readonly durationSeconds: number;
};

export type EnhancedContextSourceFamily = Exclude<AdaptiveContextSourceFamily, "surface_metadata">;

export type EnhancedContextSourceFamilyOption = {
  readonly family: EnhancedContextSourceFamily;
  readonly label: string;
  readonly description: string;
};

export type EnhancedContextSourceFamilySettings = Readonly<Record<EnhancedContextSourceFamily, boolean>>;

export type EnhancedContextSettings = {
  readonly enabled: boolean;
  readonly captureLocal: boolean;
  readonly retryLowConfidence: boolean;
  readonly debugLogging: boolean;
  readonly sourceFamilies: EnhancedContextSourceFamilySettings;
};

export const ENHANCED_CONTEXT_SOURCE_FAMILY_OPTIONS = [
  {
    family: "document_knowledge",
    label: "Document / knowledge",
    description: "Notion, Confluence, Google Docs, Coda-style page metadata.",
  },
  {
    family: "local_notes_markdown",
    label: "Local notes / markdown",
    description: "Obsidian, Markdown, and exposed local note structure.",
  },
  {
    family: "work_tracker_dev_platform",
    label: "Work trackers / dev platforms",
    description: "Linear, Jira, GitHub, GitLab, Sentry-style issue metadata.",
  },
  {
    family: "design_dev_tool",
    label: "Experimental design context",
    description: "Figma and supported design-surface workspace, page-type, and layer-type metadata.",
  },
  {
    family: "calendar_meeting",
    label: "Calendar / meeting metadata",
    description: "Meeting type, calendar workspace, and non-identifying counts.",
  },
  {
    family: "communication_metadata",
    label: "Communication metadata",
    description: "Workspace, channel, and thread metadata only; no message bodies.",
  },
  {
    family: "ai_conversation",
    label: "AI conversation context",
    description: "ChatGPT, Claude, Gemini, Grok, and supported AI web conversations: conversation title and route type only.",
  },
  {
    family: "developer_workspace",
    label: "Developer workspace context",
    description: "cmux, explicit terminal paths, and supported editors: workspace/project metadata only; no commands or terminal text.",
  },
  {
    family: "document_editor",
    label: "Document editor context",
    description: "PowerPoint, Office, Overleaf, and supported editors: document name and type only; no document body.",
  },
] satisfies readonly EnhancedContextSourceFamilyOption[];

export const ENHANCED_CONTEXT_DOGFOOD_SOURCE_FAMILIES = [
  "design_dev_tool",
] as const satisfies readonly EnhancedContextSourceFamily[];

export const ENHANCED_CONTEXT_SOURCE_FAMILY_STORAGE_KEYS: Readonly<Record<EnhancedContextSourceFamily, string>> = {
  document_knowledge: "drifty.dev.enhancedContext.source.documentKnowledge",
  local_notes_markdown: "drifty.dev.enhancedContext.source.localNotesMarkdown",
  work_tracker_dev_platform: "drifty.dev.enhancedContext.source.workTrackerDevPlatform",
  design_dev_tool: "drifty.dev.enhancedContext.source.designDevTool",
  calendar_meeting: "drifty.dev.enhancedContext.source.calendarMeeting",
  communication_metadata: "drifty.dev.enhancedContext.source.communicationMetadata",
  ai_conversation: "drifty.dev.enhancedContext.source.aiConversation",
  developer_workspace: "drifty.dev.enhancedContext.source.developerWorkspace",
  document_editor: "drifty.dev.enhancedContext.source.documentEditor",
};

export const DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES: EnhancedContextSourceFamilySettings = {
  document_knowledge: true,
  local_notes_markdown: true,
  work_tracker_dev_platform: true,
  // No extraction has ever been observed from this family; keep it opt-in until it is.
  design_dev_tool: false,
  calendar_meeting: true,
  communication_metadata: true,
  ai_conversation: true,
  developer_workspace: true,
  document_editor: true,
};

export const DEFAULT_ENHANCED_CONTEXT_SETTINGS: EnhancedContextSettings = {
  enabled: true,
  captureLocal: true,
  retryLowConfidence: true,
  debugLogging: false,
  sourceFamilies: DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES,
};

type DemoDashboardReplaySettingsInput = {
  readonly preRollSeconds?: string | number | null;
  readonly durationSeconds?: string | number | null;
};

export const START_OF_DAY_OPTIONS: Array<{ value: string; label: string; minutes: number }> = Array.from({ length: 24 }, (_, hour) => {
  const value = `${String(hour).padStart(2, "0")}:00`;
  return { value, label: formatStartOfDayOptionLabel(hour * 60), minutes: hour * 60 };
});

export const START_OF_WEEK_OPTIONS = [
  { value: "monday", label: "Monday" },
  { value: "sunday", label: "Sunday" },
  { value: "saturday", label: "Saturday" },
] satisfies ReadonlyArray<{ value: StartOfWeek; label: string }>;

export const APP_THEME_COLOR_OPTIONS = [
  { key: "accent", label: "Accent", cssVariable: "--accent", defaultColor: "#5f7f31" },
  { key: "productivityFocus", label: "Focus", cssVariable: "--productivity-focus", defaultColor: "#4f751e" },
  { key: "productivityDrift", label: "Drift", cssVariable: "--productivity-drift", defaultColor: "#a34139" },
  { key: "productivityNeutral", label: "Neutral", cssVariable: "--productivity-neutral", defaultColor: "#9b968b" },
] satisfies ReadonlyArray<ColorOption<AppThemeColorKey>>;

export const APP_THEME_PRODUCTIVITY_COLOR_OPTIONS = APP_THEME_COLOR_OPTIONS.filter((option) => option.key !== "accent");

export const CATEGORY_COLOR_OPTIONS = [
  { key: "workspace", label: "Workspace", cssVariable: "--category-workspace", defaultColor: "#5f7f31" },
  { key: "learning", label: "Learning", cssVariable: "--category-learning", defaultColor: "#2f7f78" },
  { key: "communication", label: "Communication", cssVariable: "--category-communication", defaultColor: "#476f8f" },
  { key: "music", label: "Music", cssVariable: "--category-music", defaultColor: "#7b5ea7" },
  { key: "game", label: "Game", cssVariable: "--category-game", defaultColor: "#9a6530" },
  { key: "social_media", label: "Social media", cssVariable: "--category-social-media", defaultColor: "#9b5b91" },
  { key: "entertainment", label: "Entertainment", cssVariable: "--category-entertainment", defaultColor: "#c05d48" },
  { key: "shopping", label: "Shopping", cssVariable: "--category-shopping", defaultColor: "#a1792f" },
  { key: "utility", label: "Utility", cssVariable: "--category-utility", defaultColor: "#66707a" },
  { key: "unknown", label: "Unknown", cssVariable: "--category-unknown", defaultColor: "#c3c0b7" },
] satisfies ReadonlyArray<ColorOption<ActivityCategory>>;

export function categoryControlColor(category: ActivityCategory, overrides: CategoryColorOverrides): string {
  return overrides[category]
    ?? CATEGORY_COLOR_OPTIONS.find((option) => option.key === category)?.defaultColor
    // A user-added category keeps its color with its definition.
    ?? (isCustomActivityCategory(category) ? readCategoryCustomizations()[category]?.color : undefined)
    ?? "#66707a";
}

export function productivityControlColor(productivity: ProductivityLabel, overrides: AppThemeColorOverrides): string {
  switch (productivity) {
    case "focus": return overrides.productivityFocus ?? "#4f751e";
    case "drift": return overrides.productivityDrift ?? "#a34139";
    case "neutral": return overrides.productivityNeutral ?? "#9b968b";
  }
}

const ACCENT_FAMILY_PROPERTIES = [
  "--accent-soft",
  "--accent-mid",
  "--accent-wash",
  "--accent-strong",
  "--on-accent",
] as const;

function channelToLinear(channel: number): number {
  const value = channel / 255;
  return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
}

export function contrastingInk(hex: string): "#0f0f0d" | "#ffffff" {
  const value = hex.replace("#", "");
  const red = Number.parseInt(value.slice(0, 2), 16);
  const green = Number.parseInt(value.slice(2, 4), 16);
  const blue = Number.parseInt(value.slice(4, 6), 16);
  const luminance = 0.2126 * channelToLinear(red) + 0.7152 * channelToLinear(green) + 0.0722 * channelToLinear(blue);
  return luminance > 0.55 ? "#0f0f0d" : "#ffffff";
}

const DEFAULT_ACCENT_COLOR = "#5f7f31";

/**
 * The accent the document should paint for a saved accent in this theme, or
 * undefined to fall back to the built-in tokens. Picking moss itself, which a
 * palette pick stores as its hex, falls back too so dark mode keeps moss's own
 * dark value. Other picks get their lighter dark tone in dark mode.
 */
export function accentColorForTheme(color: string | undefined, theme: ThemeMode): string | undefined {
  if (!color || !isHexColor(color)) return undefined;
  const hex = color.trim().toLowerCase();
  if (hex === DEFAULT_ACCENT_COLOR) return undefined;
  return theme === "dark" ? darkAccentTone(hex) : hex;
}

export function derivedThemeColorCustomProperties(
  key: AppThemeColorKey,
  color: string | undefined,
  theme: ThemeMode = "light",
): ReadonlyArray<{ readonly property: string; readonly value: string | null }> {
  switch (key) {
    case "accent":
      if (!color) return ACCENT_FAMILY_PROPERTIES.map((property) => ({ property, value: null }));
      return [
        { property: "--accent-soft", value: `color-mix(in srgb, ${color} 18%, var(--surface))` },
        { property: "--accent-mid", value: `color-mix(in srgb, ${color} 46%, var(--surface))` },
        { property: "--accent-wash", value: `color-mix(in srgb, ${color} 62%, var(--surface))` },
        { property: "--accent-strong", value: `color-mix(in srgb, ${color} 78%, var(--text))` },
        // A dark-mode accent is always light, and the built-in dark accent
        // carries dark ink, so text on it stays dark there.
        { property: "--on-accent", value: theme === "dark" ? "#0f0f0d" : contrastingInk(color) },
      ];
    case "productivityFocus":
      return [{ property: "--productivity-focus-soft", value: color ? `color-mix(in srgb, ${color} 18%, var(--surface))` : null }];
    case "productivityDrift":
      return [{ property: "--productivity-drift-soft", value: color ? `color-mix(in srgb, ${color} 18%, var(--surface))` : null }];
    default:
      return [];
  }
}

export function applyAppThemeColorOverrides(target: CSSStyleDeclaration, overrides: AppThemeColorOverrides, theme: ThemeMode = "light"): void {
  for (const option of APP_THEME_COLOR_OPTIONS) {
    const color = option.key === "accent" ? accentColorForTheme(overrides.accent, theme) : overrides[option.key];
    if (color) target.setProperty(option.cssVariable, color);
    else target.removeProperty(option.cssVariable);
    for (const derived of derivedThemeColorCustomProperties(option.key, color, theme)) {
      if (derived.value) target.setProperty(derived.property, derived.value);
      else target.removeProperty(derived.property);
    }
  }
}

export const DEFAULT_THEME: ThemePreference = "system";

export function isHexColor(value: string): boolean {
  return HEX_COLOR_PATTERN.test(value);
}

export function snapStartOfDayMinutes(minutes: number): number {
  return Math.min(23 * 60, Math.max(0, Math.round(minutes / 60) * 60));
}

export function minutesToHourlyStartOfDayValue(minutes: number): string {
  const hours = snapStartOfDayMinutes(minutes) / 60;
  return `${String(hours).padStart(2, "0")}:00`;
}

export function hourlyStartOfDayValueToMinutes(value: string): number {
  return START_OF_DAY_OPTIONS.find((option) => option.value === value)?.minutes ?? DEFAULT_START_OF_DAY_MINUTES;
}

function parseDemoDashboardReplaySeconds(value: string | number | null | undefined, defaultValue: number): number {
  if (typeof value === "number") return Number.isFinite(value) ? value : defaultValue;
  if (typeof value !== "string") return defaultValue;
  const trimmedValue = value.trim();
  if (!trimmedValue) return defaultValue;
  const parsedValue = Number(trimmedValue);
  return Number.isFinite(parsedValue) ? parsedValue : defaultValue;
}

function clampSeconds(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function clampDemoDashboardReplaySettings(settings: DemoDashboardReplaySettingsInput): DemoDashboardReplaySettings {
  const preRollSeconds = parseDemoDashboardReplaySeconds(
    settings.preRollSeconds,
    DEMO_DASHBOARD_REPLAY_PRE_ROLL_DEFAULT_SECONDS,
  );
  const durationSeconds = parseDemoDashboardReplaySeconds(
    settings.durationSeconds,
    DEMO_DASHBOARD_REPLAY_DURATION_DEFAULT_SECONDS,
  );
  return {
    preRollSeconds: clampSeconds(
      preRollSeconds,
      DEMO_DASHBOARD_REPLAY_PRE_ROLL_MIN_SECONDS,
      DEMO_DASHBOARD_REPLAY_PRE_ROLL_MAX_SECONDS,
    ),
    durationSeconds: clampSeconds(
      durationSeconds,
      DEMO_DASHBOARD_REPLAY_DURATION_MIN_SECONDS,
      DEMO_DASHBOARD_REPLAY_DURATION_MAX_SECONDS,
    ),
  };
}

export function resolveInitialDemoDashboardReplaySettings(): DemoDashboardReplaySettings {
  if (typeof window === "undefined") return clampDemoDashboardReplaySettings({});
  return clampDemoDashboardReplaySettings({
    preRollSeconds: window.localStorage.getItem(DEMO_DASHBOARD_REPLAY_PRE_ROLL_SECONDS_STORAGE_KEY),
    durationSeconds: window.localStorage.getItem(DEMO_DASHBOARD_REPLAY_DURATION_SECONDS_STORAGE_KEY),
  });
}

export function persistDemoDashboardReplaySettings(settings: DemoDashboardReplaySettingsInput): DemoDashboardReplaySettings {
  const clampedSettings = clampDemoDashboardReplaySettings(settings);
  if (typeof window === "undefined") return clampedSettings;
  window.localStorage.setItem(
    DEMO_DASHBOARD_REPLAY_PRE_ROLL_SECONDS_STORAGE_KEY,
    String(clampedSettings.preRollSeconds),
  );
  window.localStorage.setItem(
    DEMO_DASHBOARD_REPLAY_DURATION_SECONDS_STORAGE_KEY,
    String(clampedSettings.durationSeconds),
  );
  return clampedSettings;
}

export function resetDemoDashboardReplaySettings(): DemoDashboardReplaySettings {
  if (typeof window !== "undefined") {
    window.localStorage.removeItem(DEMO_DASHBOARD_REPLAY_PRE_ROLL_SECONDS_STORAGE_KEY);
    window.localStorage.removeItem(DEMO_DASHBOARD_REPLAY_DURATION_SECONDS_STORAGE_KEY);
  }
  return clampDemoDashboardReplaySettings({});
}

export function resolveInitialStartOfDayMinutes(): number {
  if (typeof window === "undefined") return DEFAULT_START_OF_DAY_MINUTES;
  const savedValue = window.localStorage.getItem(START_OF_DAY_STORAGE_KEY);
  if (!savedValue) return DEFAULT_START_OF_DAY_MINUTES;
  const parsedValue = Number(savedValue);
  if (!Number.isFinite(parsedValue)) return DEFAULT_START_OF_DAY_MINUTES;
  return snapStartOfDayMinutes(parsedValue);
}

export function isStartOfWeek(value: string | null): value is StartOfWeek {
  return START_OF_WEEK_OPTIONS.some((option) => option.value === value);
}

export function resolveInitialStartOfWeek(): StartOfWeek {
  if (typeof window === "undefined") return DEFAULT_START_OF_WEEK;
  const savedValue = window.localStorage.getItem(START_OF_WEEK_STORAGE_KEY);
  return isStartOfWeek(savedValue) ? savedValue : DEFAULT_START_OF_WEEK;
}

export function readColorOverrideMap<T extends string>(storageKey: string, allowedKeys: readonly T[]): Partial<Record<T, string>> {
  if (typeof window === "undefined") return {};
  try {
    const savedValue = window.localStorage.getItem(storageKey);
    if (!savedValue) return {};
    const parsedValue: unknown = JSON.parse(savedValue);
    if (!parsedValue || typeof parsedValue !== "object") return {};
    const record = parsedValue as Record<string, unknown>;
    const next: Partial<Record<T, string>> = {};
    for (const key of allowedKeys) {
      const value = record[key];
      if (typeof value === "string" && isHexColor(value)) next[key] = value;
    }
    return next;
  } catch {
    return {};
  }
}

export function resolveInitialCategoryColorOverrides(): CategoryColorOverrides {
  return readColorOverrideMap(CATEGORY_COLOR_STORAGE_KEY, CATEGORY_COLOR_OPTIONS.map((option) => option.key));
}

export function readCategoryCustomizations(): CategoryCustomizations {
  if (typeof window === "undefined") return {};
  try {
    const savedValue = window.localStorage.getItem(CATEGORY_CUSTOMIZATION_STORAGE_KEY);
    if (!savedValue) return {};
    return normalizeCategoryCustomizations(JSON.parse(savedValue));
  } catch {
    return {};
  }
}

export function writeCategoryCustomizations(customizations: CategoryCustomizations): CategoryCustomizations {
  const normalized = normalizeCategoryCustomizations(customizations);
  if (typeof window === "undefined") return normalized;
  const changed = changedDefinitionKeys(readCategoryCustomizations(), normalized, "category:");
  if (Object.keys(normalized).length === 0) {
    window.localStorage.removeItem(CATEGORY_CUSTOMIZATION_STORAGE_KEY);
  } else {
    window.localStorage.setItem(CATEGORY_CUSTOMIZATION_STORAGE_KEY, JSON.stringify(normalized));
  }
  stampDefinitions(changed);
  window.dispatchEvent(new CustomEvent(CATEGORY_CUSTOMIZATION_CHANGED_EVENT));
  return normalized;
}

export function readCategoryOrder(): ActivityCategory[] {
  if (typeof window === "undefined") return [];
  try {
    return normalizeCategoryOrder(JSON.parse(window.localStorage.getItem(CATEGORY_ORDER_STORAGE_KEY) ?? "[]"));
  } catch {
    return [];
  }
}

export function writeCategoryOrder(order: readonly ActivityCategory[]): ActivityCategory[] {
  const normalized = normalizeCategoryOrder(order);
  if (typeof window === "undefined") return normalized;
  const changed = stableJson(readCategoryOrder()) !== stableJson(normalized);
  if (normalized.length === 0) window.localStorage.removeItem(CATEGORY_ORDER_STORAGE_KEY);
  else window.localStorage.setItem(CATEGORY_ORDER_STORAGE_KEY, JSON.stringify(normalized));
  if (changed) stampDefinitions(["order"]);
  window.dispatchEvent(new CustomEvent(CATEGORY_CUSTOMIZATION_CHANGED_EVENT));
  return normalized;
}

function readDisplayOrder<T extends string>(key: string, normalize: (value: unknown) => T[]): T[] {
  if (typeof window === "undefined") return [];
  try { return normalize(JSON.parse(window.localStorage.getItem(key) ?? "[]")); }
  catch { return []; }
}

function writeDisplayOrder<T extends string>(key: string, order: readonly string[], normalize: (value: unknown) => T[]): T[] {
  const normalized = normalize(order);
  if (typeof window === "undefined") return normalized;
  const changed = stableJson(readDisplayOrder(key, normalize)) !== stableJson(normalized);
  if (normalized.length === 0) window.localStorage.removeItem(key);
  else window.localStorage.setItem(key, JSON.stringify(normalized));
  if (changed) stampDefinitions(["order"]);
  window.dispatchEvent(new CustomEvent(CATEGORY_CUSTOMIZATION_CHANGED_EVENT));
  return normalized;
}

export const readProductivityOrder = (): ProductivityDisplayId[] => readDisplayOrder(PRODUCTIVITY_ORDER_STORAGE_KEY, normalizeProductivityOrder);
export const writeProductivityOrder = (order: readonly ProductivityDisplayId[]): ProductivityDisplayId[] => writeDisplayOrder(PRODUCTIVITY_ORDER_STORAGE_KEY, order, normalizeProductivityOrder);
export const readProjectOrder = (): string[] => readDisplayOrder(PROJECT_ORDER_STORAGE_KEY, normalizeProjectOrder);
export const writeProjectOrder = (order: readonly string[]): string[] => writeDisplayOrder(PROJECT_ORDER_STORAGE_KEY, order, normalizeProjectOrder);

export function readProductivityCustomizations(): ProductivityCustomizations {
  if (typeof window === "undefined") return {};
  try {
    const savedValue = window.localStorage.getItem(PRODUCTIVITY_CUSTOMIZATION_STORAGE_KEY);
    if (!savedValue) return {};
    return normalizeProductivityCustomizations(JSON.parse(savedValue));
  } catch {
    return {};
  }
}

export function writeProductivityCustomizations(customizations: ProductivityCustomizations): ProductivityCustomizations {
  const normalized = normalizeProductivityCustomizations(customizations);
  if (typeof window === "undefined") return normalized;
  const changed = changedDefinitionKeys(readProductivityCustomizations(), normalized, "productivity:");
  if (Object.keys(normalized).length === 0) {
    window.localStorage.removeItem(PRODUCTIVITY_CUSTOMIZATION_STORAGE_KEY);
  } else {
    window.localStorage.setItem(PRODUCTIVITY_CUSTOMIZATION_STORAGE_KEY, JSON.stringify(normalized));
  }
  stampDefinitions(changed);
  window.dispatchEvent(new CustomEvent(CATEGORY_CUSTOMIZATION_CHANGED_EVENT));
  return normalized;
}

/** The productivity colors' keys in the app theme map, by productivity label. */
export const PRODUCTIVITY_THEME_COLOR_KEYS = {
  focus: "productivityFocus",
  neutral: "productivityNeutral",
  drift: "productivityDrift",
} as const satisfies Record<ProductivityLabel, AppThemeColorKey>;

const PRODUCTIVITY_BY_THEME_COLOR_KEY: Readonly<Record<string, ProductivityLabel>> = Object.fromEntries(
  Object.entries(PRODUCTIVITY_THEME_COLOR_KEYS).map(([label, key]) => [key, label as ProductivityLabel]),
);

/** Saves the built-in category colors; a changed color counts as an edit of that category. */
export function persistCategoryColorOverrides(overrides: CategoryColorOverrides): void {
  if (typeof window === "undefined") return;
  const previous = resolveInitialCategoryColorOverrides();
  window.localStorage.setItem(CATEGORY_COLOR_STORAGE_KEY, JSON.stringify(overrides));
  stampDefinitions(changedDefinitionKeys(previous, overrides, "category:"));
}

/** Saves the app theme colors; a changed focus, neutral, or drift color counts as an edit of that label. */
export function persistAppThemeColorOverrides(overrides: AppThemeColorOverrides): void {
  if (typeof window === "undefined") return;
  const previous = resolveInitialAppThemeColorOverrides();
  window.localStorage.setItem(APP_THEME_COLOR_STORAGE_KEY, JSON.stringify(overrides));
  stampDefinitions(changedDefinitionKeys(previous, overrides, "productivity:", (key) => PRODUCTIVITY_BY_THEME_COLOR_KEY[key] ?? null));
}

export function resolveInitialAppThemeColorOverrides(): AppThemeColorOverrides {
  return readColorOverrideMap(APP_THEME_COLOR_STORAGE_KEY, APP_THEME_COLOR_OPTIONS.map((option) => option.key));
}

export function resolveInitialThemePreference(): ThemePreference {
  if (typeof window === "undefined") return DEFAULT_THEME;
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === "light" || saved === "dark" || saved === "system") return saved;
  } catch { /* A blocked preference store must not prevent startup. */ }
  return DEFAULT_THEME;
}

export function resolveSystemTheme(): ThemeMode {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function resolveInitialTheme(): ThemeMode {
  const preference = resolveInitialThemePreference();
  const theme = preference === "system" ? resolveSystemTheme() : preference;
  applyThemeToDocument(theme);
  return theme;
}

export function resolveInitialSidebarCollapsed(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY) === "1";
}

// One preference shared by Calendar Day and Week: the Breakdown side panel
// reads as a single surface across both dashboards, so collapsing it anywhere
// collapses it everywhere, including across relaunches. Open by default.
export function resolveInitialDashboardBreakdownOpen(): boolean {
  if (typeof window === "undefined") return true;
  return window.localStorage.getItem(DASHBOARD_BREAKDOWN_OPEN_STORAGE_KEY) !== "0";
}

export function persistDashboardBreakdownOpen(open: boolean): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(DASHBOARD_BREAKDOWN_OPEN_STORAGE_KEY, open ? "1" : "0");
}

export function resolveInitialDashboardPeriod(): "Today" | "Week" {
  if (typeof window === "undefined") return "Today";
  try {
    return window.localStorage.getItem(DASHBOARD_PERIOD_STORAGE_KEY) === "Week" ? "Week" : "Today";
  } catch {
    return "Today";
  }
}

export function persistDashboardPeriod(period: "Today" | "Week"): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(DASHBOARD_PERIOD_STORAGE_KEY, period);
  } catch {
    // Persistence is optional; a blocked storage API must not block navigation.
  }
}

export function resolveInitialAiClassificationVisibility(): boolean {
  if (typeof window === "undefined") return true;
  return window.localStorage.getItem(AI_CLASSIFICATION_VISIBILITY_STORAGE_KEY) !== "0";
}

export function resolveInitialDevModeEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(DEV_MODE_STORAGE_KEY) === "1";
}

// Off by default (explicit opt-in): device sync uploads raw activity segments to the
// user's private cloud space, so each device must be enabled deliberately — never by a
// build default or a remote flag.
export function getDeviceSyncEnabledStorageKey(userId: string): string {
  const normalizedUserId = userId.trim();
  if (!normalizedUserId) throw new Error("Device sync preference requires an account id.");
  return `${DEVICE_SYNC_ENABLED_STORAGE_PREFIX}.${encodeURIComponent(normalizedUserId)}`;
}

export function resolveDeviceSyncEnabled(userId: string): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(getDeviceSyncEnabledStorageKey(userId)) === "1";
}

export function persistDeviceSyncEnabled(userId: string, enabled: boolean): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(LEGACY_DEVICE_SYNC_ENABLED_STORAGE_KEY);
  window.localStorage.setItem(getDeviceSyncEnabledStorageKey(userId), enabled ? "1" : "0");
}

export function retireLegacyDeviceSyncEnabledPreference(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(LEGACY_DEVICE_SYNC_ENABLED_STORAGE_KEY);
}

export function resolveInitialAiAvailabilityGateDevDisabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(AI_AVAILABILITY_GATE_DEV_DISABLED_STORAGE_KEY) === "1";
}

export function resolveInitialBuiltInHeuristicsUnavailableSince(): string | null {
  if (typeof window === "undefined") return null;
  const value = window.localStorage.getItem(BUILT_IN_HEURISTICS_UNAVAILABLE_SINCE_STORAGE_KEY);
  return value && Number.isFinite(new Date(value).getTime()) ? value : null;
}

export function persistBuiltInHeuristicsUnavailableSince(value: string | null): void {
  if (typeof window === "undefined") return;
  if (value && Number.isFinite(new Date(value).getTime())) {
    window.localStorage.setItem(BUILT_IN_HEURISTICS_UNAVAILABLE_SINCE_STORAGE_KEY, value);
    return;
  }
  window.localStorage.removeItem(BUILT_IN_HEURISTICS_UNAVAILABLE_SINCE_STORAGE_KEY);
}

export function resolveInitialRecoveryRangeEnd(): string | null {
  if (typeof window === "undefined") return null;
  const value = window.localStorage.getItem(RECOVERY_RANGE_END_STORAGE_KEY);
  return value && Number.isFinite(new Date(value).getTime()) ? value : null;
}

export function persistRecoveryRangeEnd(value: string | null): void {
  if (typeof window === "undefined") return;
  if (value && Number.isFinite(new Date(value).getTime())) {
    window.localStorage.setItem(RECOVERY_RANGE_END_STORAGE_KEY, value);
    return;
  }
  window.localStorage.removeItem(RECOVERY_RANGE_END_STORAGE_KEY);
}

// Off by default (opt-in): the Dev-settings toggle is the sole gate for the web account
// preview — it gates both the Profile tab's embed detail-share toggles and the background
// publisher that mirrors an aggregate-only activity summary to the drifty.so account
// dashboard. Nothing extra is published until a developer turns this on in Dev mode.
export function resolveInitialWebAccountPreviewEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(WEB_ACCOUNT_PREVIEW_STORAGE_KEY) === "1";
}

export function resolveInitialTeamsBetaEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(TEAMS_BETA_STORAGE_KEY) === "1";
}

export function resolveInitialProfileBetaEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(PROFILE_BETA_STORAGE_KEY) === "1";
}


/** Breakdown patterns are a Dev opt-in. "1" previews Longest streak and the pattern tiles on Your Day. */
export function resolveInitialBreakdownPatternsPreviewEnabled(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(BREAKDOWN_PATTERNS_PREVIEW_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export function persistBreakdownPatternsPreviewEnabled(enabled: boolean): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(BREAKDOWN_PATTERNS_PREVIEW_STORAGE_KEY, enabled ? "1" : "0");
  } catch {
    // Persistence is optional; the dashboard keeps its default tiles.
  }
}

/** Default-on independently of Dev mode; preserve every explicit Preview choice. */
export function resolveInitialWindowsBlurEnabled(): boolean {
  if (typeof window === "undefined") return false;
  try {
    const current = window.localStorage.getItem(WINDOWS_BLUR_STORAGE_KEY);
    if (current === "0" || current === "1") return current === "1";
    const legacy = window.localStorage.getItem(LEGACY_WINDOWS_BLUR_PREVIEW_STORAGE_KEY);
    if (legacy === "0" || legacy === "1") {
      // A failed migration must still honor the existing preference this session.
      persistWindowsBlurEnabled(legacy === "1");
      return legacy === "1";
    }
    return true;
  } catch {
    return false;
  }
}

export function persistWindowsBlurEnabled(enabled: boolean): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(WINDOWS_BLUR_STORAGE_KEY, enabled ? "1" : "0");
    window.localStorage.removeItem(LEGACY_WINDOWS_BLUR_PREVIEW_STORAGE_KEY);
  } catch {
    // A denied write keeps the previous durable preference and this session usable.
  }
}

/** Your Agents is an independent opt-in in both navigation layouts. */
export function resolveInitialAgentsBetaEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(AGENTS_BETA_STORAGE_KEY) === "1";
}

/** Work memory (the Memory page, its settings and memory in Chat) is a Dev-mode opt-in on macOS. */
export function resolveInitialMemoryBetaEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(MEMORY_BETA_STORAGE_KEY) === "1";
}

export function resolveInitialSidebarOnlyLayoutBetaEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(SIDEBAR_ONLY_LAYOUT_BETA_STORAGE_KEY) === "1";
}

/** The corner AI notice is a separate Dev-mode opt-in. */
export function resolveInitialAiNoticeBetaEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(AI_NOTICE_BETA_STORAGE_KEY) === "1";
}

/** Floating remains a Dev-only preview while the menu-bar Companion ships. */
export function resolveInitialFloatingCompanionDevEnabled(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(FLOATING_COMPANION_DEV_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export function resolveInitialEnhancedContextSettings(): EnhancedContextSettings {
  if (typeof window === "undefined") return DEFAULT_ENHANCED_CONTEXT_SETTINGS;
  return {
    enabled: DEFAULT_ENHANCED_CONTEXT_SETTINGS.enabled,
    captureLocal: DEFAULT_ENHANCED_CONTEXT_SETTINGS.captureLocal,
    retryLowConfidence: DEFAULT_ENHANCED_CONTEXT_SETTINGS.retryLowConfidence,
    debugLogging: readStoredBoolean(ENHANCED_CONTEXT_DEBUG_LOGGING_STORAGE_KEY),
    sourceFamilies: {
      document_knowledge: DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES.document_knowledge,
      local_notes_markdown: DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES.local_notes_markdown,
      work_tracker_dev_platform: DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES.work_tracker_dev_platform,
      design_dev_tool: readStoredFamily("design_dev_tool"),
      calendar_meeting: DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES.calendar_meeting,
      communication_metadata: DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES.communication_metadata,
      ai_conversation: DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES.ai_conversation,
      developer_workspace: DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES.developer_workspace,
      document_editor: DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES.document_editor,
    },
  };
}

function readStoredFamily(family: keyof EnhancedContextSourceFamilySettings): boolean {
  return readStoredBoolean(
    ENHANCED_CONTEXT_SOURCE_FAMILY_STORAGE_KEYS[family],
    DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES[family],
  );
}

export function resolveEffectiveEnhancedContextSettings(
  devModeEnabled: boolean,
  settings: EnhancedContextSettings,
): EnhancedContextSettings {
  return {
    ...DEFAULT_ENHANCED_CONTEXT_SETTINGS,
    debugLogging: devModeEnabled && settings.debugLogging,
    sourceFamilies: {
      ...DEFAULT_ENHANCED_CONTEXT_SOURCE_FAMILIES,
      design_dev_tool: devModeEnabled && settings.sourceFamilies.design_dev_tool,
    },
  };
}

export function persistEnhancedContextSettings(
  settings: EnhancedContextSettings,
  devModeEnabled: boolean,
): EnhancedContextSettings {
  const effectiveSettings = resolveEffectiveEnhancedContextSettings(devModeEnabled, settings);
  if (typeof window === "undefined") return effectiveSettings;
  writeStoredBoolean(ENHANCED_CONTEXT_ENABLED_STORAGE_KEY, effectiveSettings.enabled);
  writeStoredBoolean(ENHANCED_CONTEXT_CAPTURE_LOCAL_STORAGE_KEY, effectiveSettings.captureLocal);
  writeStoredBoolean(ENHANCED_CONTEXT_RETRY_LOW_CONFIDENCE_STORAGE_KEY, effectiveSettings.retryLowConfidence);
  writeStoredBoolean(ENHANCED_CONTEXT_DEBUG_LOGGING_STORAGE_KEY, effectiveSettings.debugLogging);
  for (const option of ENHANCED_CONTEXT_SOURCE_FAMILY_OPTIONS) {
    writeStoredBoolean(
      ENHANCED_CONTEXT_SOURCE_FAMILY_STORAGE_KEYS[option.family],
      effectiveSettings.sourceFamilies[option.family],
    );
  }
  return effectiveSettings;
}

export function resolveInitialForceChromiumAxCaptureEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(FORCE_CHROMIUM_AX_CAPTURE_STORAGE_KEY) === "1";
}

export function resolveInitialForceFrontmostFallbackCaptureEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(FORCE_FRONTMOST_FALLBACK_CAPTURE_STORAGE_KEY) === "1";
}

export function resolveInitialForceBrowserHistoryUrlFallbackEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(FORCE_BROWSER_HISTORY_URL_FALLBACK_STORAGE_KEY) === "1";
}

export function resolveInitialForceChromiumAxExtremeNudgeEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(FORCE_CHROMIUM_AX_EXTREME_NUDGE_STORAGE_KEY) === "1";
}

export function applyThemeToDocument(theme: ThemeMode) {
  if (typeof document === "undefined") return;
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme;
}

function readStoredBoolean(storageKey: string, fallback = false): boolean {
  if (typeof window === "undefined") return fallback;
  const stored = window.localStorage.getItem(storageKey);
  if (stored === null) return fallback;
  return stored === "1";
}

function writeStoredBoolean(storageKey: string, enabled: boolean): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(storageKey, enabled ? "1" : "0");
}

/** Dev mode's Daily record preview: the 하루 기록 page in the sidebar, off by default. */
export function resolveInitialDailyRecordPreviewEnabled(): boolean {
  return readStoredBoolean(DAILY_RECORD_PREVIEW_STORAGE_KEY, false);
}

export function persistDailyRecordPreviewEnabled(enabled: boolean): void {
  writeStoredBoolean(DAILY_RECORD_PREVIEW_STORAGE_KEY, enabled);
}
