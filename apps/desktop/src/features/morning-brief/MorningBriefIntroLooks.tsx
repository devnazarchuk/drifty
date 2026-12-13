import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { shiftIsoDate } from "@drifty/domain";
import { AppGlyph } from "../../components/AppGlyph";
import driftyMark from "../../assets/drifty-mark.svg";
import driftyIcon from "../../assets/drifty-icon.png";
import codexIcon from "../../assets/agent-tools/codex_light.svg";
import claudeIcon from "../../assets/agent-tools/claude-ai-icon.svg";
import meadowGreen from "../../assets/morning-brief/meadow-green.webp";
import meadowDawn from "../../assets/morning-brief/meadow-dawn.webp";
import meadowDark from "../../assets/morning-brief/meadow-dark.webp";
// Textured gradients: palettes and textures from the 20-card pack used for drifty.so (unofficial reconstructions).
import texIndigo from "../../assets/morning-brief/tex-indigo.svg";
import texFuji from "../../assets/morning-brief/tex-fuji.svg";
import texHarbor from "../../assets/morning-brief/tex-harbor.svg";
import texPersimmon from "../../assets/morning-brief/tex-persimmon.svg";
import texLantern from "../../assets/morning-brief/tex-lantern.svg";
import texTottori from "../../assets/morning-brief/tex-tottori.svg";
import texSage from "../../assets/morning-brief/tex-sage.svg";
import texMoss from "../../assets/morning-brief/tex-moss.svg";
import texKelp from "../../assets/morning-brief/tex-kelp.svg";
import { useLocalization } from "../localization/LocalizationContext";
import { GuidePhrases } from "../onboarding/guideLineBreaks";
import { previewAppIcons, previewBriefDay } from "./briefFixture";
import { useBriefReviewValue } from "./briefReview";
import { PetModeCat } from "../pet-mode/PetModeCat";
import { IVORY_CAT_STYLE } from "../onboarding/components/GuideCatTile";
import { getPetModeCoatStyle } from "../pet-mode/petModeCoats";
import { BriefStandupView, type AppIconLookup } from "./MorningBriefStandup";
import type { MorningBriefController } from "./useMorningBrief";
import type { BriefProvider } from "./briefTypes";

/** How the briefing would be made: the person's own CLI, Drifty Cloud from the records alone, or neither yet. */
type IntroRoute = "cli" | "cloud" | "none";
function introRoute(provider: BriefProvider | null): IntroRoute {
  return provider === "cloud" ? "cloud" : provider ? "cli" : "none";
}

/**
 * Design review only (?briefIntro=, dev server): four ways to introduce the briefing, each with a
 * real briefing drawn from made-up sample data in place of a drawing. ?briefIntroFor=on shows the
 * once-only version for someone whose briefing is already on (a connected Codex or Claude Code).
 */
export const INTRO_LOOKS = ["split", "cover", "steps", "type", "split2", "cover2", "cover3", "guide", "guideOne", "guideStage", "guideGreen", "guideTint", "guideReal", "guideNetPaper", "guideNetSage", "guideNetBokeh", "guideChips"] as const;
export type IntroLook = (typeof INTRO_LOOKS)[number];

/** The candidates drawn in the onboarding guide's card: centred over the app on its scrim, without the close button. */
export function isGuideLook(look: IntroLook | null): boolean {
  return look !== null && look.startsWith("guide");
}

/** The larger guide cards with big pictures (owner review 2026-12-10: the first ones were too small to read). */
const BIG_LOOKS: readonly IntroLook[] = ["guideGreen", "guideTint", "guideReal", "guideNetPaper", "guideNetSage", "guideNetBokeh", "guideChips"];

const WORDS = {
  ko: {
    kicker: "하루 브리핑", title: "어제를 보고, 오늘을 이어서",
    lead: "아침마다 어제 한 일과 오늘 이어서 할 일을 한 화면에 정리해요.",
    done: "어제 한 일", doneBody: "기록에서 찾아 끝낸 시각에 놓아요",
    next: "오늘 이어서 할 일", nextBody: "최근 3일 대화와 어제 기록에서 여섯 개까지",
    proof: "근거", proofBody: "에이전트의 마지막 답과 그때 보던 화면",
    how: "어떻게 만들어지나요",
    send: (provider: string) => "어제 기록과 최근 3일 대화 일부를 내 " + provider + " 계정으로 보내 만들어요",
    keep: "브리핑 내용은 Drifty 서버로 보내지 않고, 이 컴퓨터에만 14일 남아요",
    ends: "메시지는 앞뒤만 읽고, 도구 출력과 파일은 읽지 않아요",
    later: "나중에", enable: "켜기", nextStep: "다음", back: "이전", seen: "브리핑 보기", sample: "예시",
    from: "이 컴퓨터의 기록과 대화", to: (provider: string) => "내 " + provider + " 계정", server: "Drifty 서버",
    skip: "건너뛰기",
    gTitle: "어제를 보고, 오늘을 이어서",
    gBody: "최근 3일 대화와 어제 기록에서 끝낸 일과 이어서 할 일을 찾아, 아침마다 한 화면에 정리해요.",
    // A no-break space keeps "Codex 계정으로" on one line and the second sentence whole.
    gSendTitle: (provider: string) => "내 " + provider + "\u00a0계정으로 보내 만들어요",
    gSendBody: "브리핑 내용은 Drifty 서버로 보내지 않고, 이 컴퓨터에만 14일 남아요. 대화는\u00a0메시지\u00a0앞뒤만 읽어요.",
    gOneBody: (provider: string) => "최근 3일 대화와 어제 기록을 내 " + provider + " 계정으로 보내, 끝낸 일과 이어서 할 일을 정리해요. Drifty 서버로는 보내지 않아요.",
    needsCli: "Codex나 Claude Code를 연결하면 켤 수 있어요.",
    computer: "이 컴퓨터", kept: "브리핑은 14일", sent: "어제 기록 · 3일 대화", back2: "브리핑",
    account: (provider: string) => "내 " + provider + " 계정", made: "여기서 만들어요", notServer: "Drifty 서버로는 보내지 않아요",
    progress: (current: number, total: number) => total + "장 중 " + current + "번째",
    firstToday: "오늘 먼저 이어갈 일", yesterday: "어제",
    gBodyCloud: "어제 기록에서 끝낸 일과 이어서 할 일을 찾아, 아침마다 한 화면에 정리해요.",
    gCloudTitle: "Drifty Cloud로 만들어요",
    gCloudBody: "어제 기록만 보내고, 대화는\u00a0읽지\u00a0않아요. 브리핑을 열 때 한 번 만들고 크레딧을\u00a0써요. 보낸 내용은 Drifty\u00a0서버에 남지\u00a0않아요.",
    gNoneTitle: "만들 곳이 아직 없어요",
    gNoneBody: "이 컴퓨터에 Codex나 Claude Code를 연결하면 내 계정으로, 체험판이나 Pro라면 Drifty Cloud로 만들 수 있어요.",
    gOneBodyCloud: "어제 기록을 Drifty Cloud로 보내 끝낸 일과 이어서 할 일을 정리해요. 대화는 읽지 않고, 열 때 한 번 만들어요.",
    cloudMade: "Claude · 크레딧", sentCloud: "어제 기록만", neverCloud: "대화는 보내지 않아요",
    noneAccount: "Codex · Claude Code", noneMade: "또는 Drifty Cloud", noneNever: "하나를 연결하면 켤 수 있어요",
    madeWith: (provider: string) => "내 " + provider + " 계정으로 만들었어요", madeCloud: "Drifty Cloud로 만들었어요", keptHere: "이 컴퓨터에 14일",
    moodBody: "아침마다, 어제가 끝난 곳에서 다시 시작해요.",
    yesterdayTag: "어제", todayTag: "오늘",
    stepsDone: ["물 주기 알림 모델 추가", "설정 줄 추가"], stepsNext: ["알림 문구 쓰기", "실제 캘린더에서 시험"],
    resumeHere: "어제 여기까지", resumeGo: "이어서 하기", night: "밤", now: "지금",
    goodMorning: "좋은 아침이에요", pickUp: "어제 멈춘 곳에서 이어가요", upTo: (step: string) => "어제 " + step + "까지 했어요",
    moodCliTitle: (provider: string) => "내 " + provider + "로 만들어요",
    moodCliBody: "어제 기록과 최근 대화로 만들고, Drifty\u00a0서버에는 남기지\u00a0않아요.",
    moodCloudBody: "어제 기록만 보내고, 브리핑을 열\u00a0때 크레딧으로 만들어요.",
    moodNoneBody: "Codex나 Claude Code를 연결하거나, 체험판·Pro에서 켤 수 있어요.",
    doneCount: (count: number) => "어제 끝낸 일 " + count + "개", orClaude: "또는 Claude Code",
  },
  en: {
    kicker: "Daily briefing", title: "See yesterday, pick up today",
    lead: "Each morning, what you did yesterday and what to pick up today, on one screen.",
    done: "Done yesterday", doneBody: "Found in your records, placed when you finished",
    next: "Pick up today", nextBody: "Up to six, from three days of threads and yesterday's records",
    proof: "Evidence", proofBody: "The agent's last answer and what was on your screen",
    how: "How it's made",
    send: (provider: string) => "Yesterday's records and parts of three days of threads go to your own " + provider + " account",
    keep: "Nothing from it goes to Drifty's servers; it stays on this computer for 14 days",
    ends: "Only the start and end of each message are read, never tool output or files",
    later: "Not now", enable: "Turn on", nextStep: "Next", back: "Back", seen: "Show my briefing", sample: "Example",
    from: "Records and threads on this computer", to: (provider: string) => "Your " + provider + " account", server: "Drifty's servers",
    skip: "Skip",
    gTitle: "See yesterday, pick up today",
    gBody: "From three days of threads and yesterday's records, what you finished and what to pick up, on one screen each morning.",
    gSendTitle: (provider: string) => "Made with your own " + provider + " account",
    gSendBody: "Nothing from it goes to Drifty's servers; it stays on this computer for 14 days. Only the start and end of each message are read.",
    gOneBody: (provider: string) => "Three days of threads and yesterday's records go to your own " + provider + " account to sort what you finished and what to pick up. Nothing goes to Drifty's servers.",
    needsCli: "Connect Codex or Claude Code to turn it on.",
    computer: "This computer", kept: "Kept 14 days", sent: "Records · 3 days of threads", back2: "Briefing",
    account: (provider: string) => "Your " + provider + " account", made: "Made here", notServer: "Nothing goes to Drifty's servers",
    progress: (current: number, total: number) => "Card " + current + " of " + total,
    firstToday: "Pick up first today", yesterday: "Yesterday",
    gBodyCloud: "From yesterday's records, what you finished and what to pick up, on one screen each morning.",
    gCloudTitle: "Made with Drifty Cloud",
    gCloudBody: "Only yesterday's records are sent; conversations aren't read. It's made once when you open it, using credits. Nothing sent is kept on Drifty's servers.",
    gNoneTitle: "Nothing to make it with yet",
    gNoneBody: "Connect Codex or Claude Code on this computer to use your own account, or use Drifty Cloud with a trial or Pro.",
    gOneBodyCloud: "Yesterday's records go to Drifty Cloud to sort what you finished and what to pick up. Conversations aren't read; it's made when you open it.",
    cloudMade: "Claude · credits", sentCloud: "Yesterday's records only", neverCloud: "Conversations are never sent",
    noneAccount: "Codex · Claude Code", noneMade: "or Drifty Cloud", noneNever: "Connect one to turn it on",
    madeWith: (provider: string) => "Made with your own " + provider + " account", madeCloud: "Made with Drifty Cloud", keptHere: "Kept here 14 days",
    moodBody: "Each morning, pick up where yesterday left off.",
    yesterdayTag: "Yesterday", todayTag: "Today",
    stepsDone: ["Reminder model added", "Settings row added"], stepsNext: ["Write the reminder copy", "Test on a real calendar"],
    resumeHere: "Left off here", resumeGo: "Continue", night: "Night", now: "Now",
    goodMorning: "Good morning", pickUp: "Picking up where yesterday stopped", upTo: (step: string) => "Yesterday you got to: " + step,
    moodCliTitle: (provider: string) => "Made with your " + provider,
    moodCliBody: "From yesterday's records and recent threads; nothing is kept on Drifty's servers.",
    moodCloudBody: "Only yesterday's records are sent; it's made with credits when you open it.",
    moodNoneBody: "Connect Codex or Claude Code, or turn it on with a trial or Pro.",
    doneCount: (count: number) => count + " finished yesterday", orClaude: "or Claude Code",
  },
};

function useWords() {
  const { effectiveLanguage } = useLocalization();
  return effectiveLanguage === "ko" ? WORDS.ko : WORDS.en;
}

/** Every call on the sample's controller does nothing: the sample is a picture. */
const SAMPLE_CONTROLLER = new Proxy({ running: false, error: null, provider: "codex", available: true, runningDay: null, state: { days: [] } } as Record<string, unknown>, {
  get: (target, key) => (key in target ? target[key as string] : () => undefined),
}) as unknown as MorningBriefController;

/** A real briefing from sample data, drawn at the app's size and scaled down, not focusable or clickable. */
function SampleBriefing({ icons, scale, header = false, size }: { readonly icons: AppIconLookup; readonly scale?: number; readonly header?: boolean; readonly size?: readonly [number, number] }) {
  const { effectiveLanguage } = useLocalization();
  const stage = useRef<HTMLDivElement | null>(null);
  const brief = useMemo(() => {
    const today = new Date();
    const day = today.getFullYear() + "-" + String(today.getMonth() + 1).padStart(2, "0") + "-" + String(today.getDate()).padStart(2, "0");
    return previewBriefDay(day, shiftIsoDate(day, -1), effectiveLanguage);
  }, [effectiveLanguage]);
  useEffect(() => { if (stage.current) stage.current.inert = true; }, []);
  return (
    <div className="mbi-sample" data-header={header || undefined} style={{ ...(scale ? { ["--mbi-k" as string]: String(scale) } : {}), ...(size ? { ["--mbi-w" as string]: String(size[0]), ["--mbi-h" as string]: String(size[1]) } : {}) }}>
      <div ref={stage} className="mbi-sample__stage" aria-hidden="true">
        <BriefStandupView brief={brief} controller={SAMPLE_CONTROLLER} icons={icons} />
      </div>
    </div>
  );
}

function Features({ plain = false }: { readonly plain?: boolean }) {
  const w = useWords();
  return (
    <ol className="mbi-features" data-plain={plain || undefined}>
      <li><strong>{w.done}</strong><span>{w.doneBody}</span></li>
      <li><strong>{w.next}</strong><span>{w.nextBody}</span></li>
      <li><strong>{w.proof}</strong><span>{w.proofBody}</span></li>
    </ol>
  );
}

function Privacy({ providerName, heading = false }: { readonly providerName: string; readonly heading?: boolean }) {
  const w = useWords();
  return (
    <div className="mbi-privacy">
      {heading ? <p className="mbi-privacy__head">{w.how}</p> : null}
      <ul>
        <li>{w.send(providerName)}</li>
        <li>{w.keep}</li>
        <li>{w.ends}</li>
      </ul>
    </div>
  );
}

/** Where it goes, in the apps' own icons: this computer, then the person's own CLI account; not Drifty. */
function Flow({ providerName, icons }: { readonly providerName: string; readonly icons: AppIconLookup }) {
  const w = useWords();
  const agent = providerName === "Claude Code" ? "Claude" : icons.Codex ? "Codex" : "ChatGPT";
  return (
    <div className="mbi-flow" aria-hidden="true">
      <span className="mbi-flow__node"><span className="mbi-flow__tile"><img src={driftyMark} alt="" /></span><em>{w.from}</em></span>
      <span className="mbi-flow__arrow" />
      <span className="mbi-flow__node"><span className="mbi-flow__tile"><AppGlyph appName={agent} iconSrc={icons[agent] ?? null} size="sm" /></span><em>{w.to(providerName)}</em></span>
      <span className="mbi-flow__node mbi-flow__node--off"><span className="mbi-flow__tile mbi-flow__tile--off"><img src={driftyMark} alt="" /></span><em>{w.server}</em></span>
    </div>
  );
}

function Actions({ on, available, onEnable, onLater, onSeen, extra }: {
  readonly on: boolean;
  readonly available: boolean;
  readonly onEnable: () => void;
  readonly onLater: () => void;
  readonly onSeen: () => void;
  readonly extra?: ReactNode;
}) {
  const w = useWords();
  return (
    <div className="mbi-actions">
      {extra}
      {on ? (
        <button type="button" className="modal-btn modal-btn--primary morning-brief__initial" onClick={onSeen}>{w.seen}</button>
      ) : (
        <>
          <button type="button" className="morning-brief__link" onClick={onLater}>{w.later}</button>
          {available ? <button type="button" className="modal-btn modal-btn--primary morning-brief__initial" onClick={onEnable}>{w.enable}</button> : null}
        </>
      )}
    </div>
  );
}

export function IntroLookView({ look, on, available, provider = "codex", providerName, icons, onEnable, onLater, onSeen }: {
  readonly look: IntroLook;
  /** The briefing is already on: this is the once-only introduction before the first one. */
  readonly on: boolean;
  readonly available: boolean;
  readonly provider?: BriefProvider | null;
  readonly providerName: string;
  readonly icons: AppIconLookup;
  readonly onEnable: () => void;
  readonly onLater: () => void;
  readonly onSeen: () => void;
}) {
  const w = useWords();
  const [step, setStep] = useState<0 | 1>(0);
  if (isGuideLook(look)) {
    return <GuideIntro look={look} on={on} available={available} route={introRoute(provider)} providerName={providerName} icons={icons} onEnable={onEnable} onLater={onLater} onSeen={onSeen} />;
  }
  const actions = <Actions on={on} available={available} onEnable={onEnable} onLater={onLater} onSeen={onSeen} />;
  const head = (
    <>
      <p className="morning-brief__kicker">{w.kicker}</p>
      <h2 className="morning-brief__headline mbi-title">{w.title}</h2>
    </>
  );
  // Second loop: split2 drops the lead (the three lines say it) and draws the briefing larger,
  // anchored on today's list; cover2 fades the sample further and keeps only what the sheet must say.
  if (look === "split" || look === "split2") {
    const second = look === "split2";
    return (
      <div className={"mbi mbi--split" + (second ? " mbi--split2" : "")}>
        <div className="mbi-copy">
          {head}
          {second ? null : <p className="mbi-lead">{w.lead}</p>}
          <Features />
          <Privacy providerName={providerName} />
          {actions}
        </div>
        <div className="mbi-visual">
          {second ? <SampleBriefing icons={icons} scale={0.66} size={[740, 600]} header /> : <SampleBriefing icons={icons} scale={0.62} header />}
        </div>
      </div>
    );
  }
  // cover3: the sheet in the middle over a dimmed sample, as a choice the person makes before the
  // briefing, rather than a strip along its foot.
  if (look === "cover" || look === "cover2" || look === "cover3") {
    const second = look !== "cover";
    return (
      <div className={"mbi mbi--cover" + (second ? " mbi--cover2" : "") + (look === "cover3" ? " mbi--cover3" : "")}>
        <div className="mbi-backdrop">
          <span className="mbi-badge">{w.sample}</span>
          <SampleBriefing icons={icons} header />
        </div>
        <div className="mbi-sheet">
          {head}
          {second ? null : <p className="mbi-lead">{w.lead}</p>}
          <Privacy providerName={providerName} />
          {actions}
        </div>
      </div>
    );
  }
  if (look === "steps") {
    const dots = (
      <span className="morning-brief__steps mbi-dots" aria-hidden="true">
        <span data-on={step === 0 || undefined} /><span data-on={step === 1 || undefined} />
      </span>
    );
    return (
      <div className="mbi mbi--steps" data-step={step}>
        <div className="mbi-band">
          {step === 0 ? <SampleBriefing icons={icons} scale={0.5} header /> : <Flow providerName={providerName} icons={icons} />}
        </div>
        <div className="mbi-copy">
          <p className="morning-brief__kicker">{w.kicker}</p>
          <h2 className="morning-brief__headline mbi-title">{step === 0 ? w.title : w.how}</h2>
          {step === 0 ? <Features /> : <Privacy providerName={providerName} />}
          {step === 0 ? (
            <div className="mbi-actions">
              {dots}
              {on ? null : <button type="button" className="morning-brief__link" onClick={onLater}>{w.later}</button>}
              <button type="button" className="modal-btn modal-btn--primary morning-brief__initial" onClick={() => setStep(1)}>{w.nextStep}</button>
            </div>
          ) : (
            <Actions on={on} available={available} onEnable={onEnable} onLater={() => setStep(0)} onSeen={onSeen} extra={dots} />
          )}
        </div>
      </div>
    );
  }
  return (
    <div className="mbi mbi--type">
      <div className="mbi-copy">
        {head}
        <p className="mbi-lead">{w.lead}</p>
        <Features plain />
        <Privacy providerName={providerName} heading />
        {actions}
      </div>
    </div>
  );
}

/** The sample briefing as a window inside the guide card's stage. */
function BriefWindow({ icons, stage }: { readonly icons: AppIconLookup; readonly stage: boolean }) {
  return (
    <div className="mbg-window" data-stage={stage || undefined}>
      <SampleBriefing icons={icons} header size={[820, 640]} scale={0.46} />
    </div>
  );
}

/** Where the briefing is made: records and threads go to the person's own account and the briefing comes back; Drifty's servers are left out. */
function RoundTrip({ providerName, icons }: { readonly providerName: string; readonly icons: AppIconLookup }) {
  const w = useWords();
  const agent = providerName === "Claude Code" ? "Claude" : icons.Codex ? "Codex" : "ChatGPT";
  return (
    <div className="mbg-trip" aria-hidden="true">
      <div className="mbg-trip__row">
        <span className="mbg-trip__node">
          <span className="mbg-trip__tile"><img src={driftyMark} alt="" /></span>
          <strong>{w.computer}</strong>
          <em>{w.kept}</em>
        </span>
        <span className="mbg-trip__lanes">
          <span className="mbg-trip__lane" data-dir="out"><em>{w.sent}</em></span>
          <span className="mbg-trip__lane" data-dir="in"><em>{w.back2}</em></span>
        </span>
        <span className="mbg-trip__node">
          <span className="mbg-trip__tile"><AppGlyph appName={agent} iconSrc={icons[agent] ?? null} size="md" /></span>
          <strong>{w.account(providerName)}</strong>
          <em>{w.made}</em>
        </span>
      </div>
      <div className="mbg-trip__off">
        <svg className="mbg-trip__never" viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" strokeWidth="1.4" />
          <path d="M3.6 12.4 12.4 3.6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
        <em>{w.notServer}</em>
      </div>
    </div>
  );
}

/**
 * The introduction in the onboarding guide's card: the same shell, progress dots, type and button pair
 * as the intro after onboarding, with the briefing itself on the stage. guide: two cards (what it gives,
 * then where it is made); guideOne: one card; guideStage: two cards on the sign-up screen's green stage.
 */
function GuideIntro({ look, on, available, route, providerName, icons, onEnable, onLater, onSeen }: {
  readonly look: IntroLook;
  readonly on: boolean;
  readonly available: boolean;
  readonly route: IntroRoute;
  readonly providerName: string;
  readonly icons: AppIconLookup;
  readonly onEnable: () => void;
  readonly onLater: () => void;
  readonly onSeen: () => void;
}) {
  const w = useWords();
  const { effectiveLanguage } = useLocalization();
  const language = effectiveLanguage === "ko" ? "ko" : "en";
  const single = look === "guideOne";
  const stage = look === "guideStage";
  const big = BIG_LOOKS.includes(look);
  // Design review: how the second card draws where the briefing is made (?briefTrip=).
  const tripValue = useBriefReviewValue("briefTrip");
  const trip: TripStyle = TRIP_STYLES.find((candidate) => candidate === tripValue) ?? "tile";
  // Design review: a whole scene for both cards, designed from scratch (?briefScene=).
  const sceneValue = useBriefReviewValue("briefScene");
  const scene: IntroScene | null = big ? INTRO_SCENES.find((candidate) => candidate === sceneValue) ?? null : null;
  const darkTheme = useDarkTheme();
  const photo = photoFor(scene, darkTheme);
  const [step, setStep] = useState<0 | 1>(0);
  const [direction, setDirection] = useState<"initial" | "forward" | "backward">("initial");
  // Like the guide, the first button's focus ring shows only once the person uses the keyboard.
  const [keyboard, setKeyboard] = useState(false);
  useEffect(() => {
    if (keyboard) return undefined;
    const mark = (event: KeyboardEvent) => { if (!event.metaKey && !event.ctrlKey) setKeyboard(true); };
    window.addEventListener("keydown", mark, true);
    return () => window.removeEventListener("keydown", mark, true);
  }, [keyboard]);
  const go = (next: 0 | 1) => { setDirection(next > step ? "forward" : "backward"); setStep(next); };
  const last = single || step === 1;
  const primary = !last
    ? { label: w.nextStep, run: () => go(1) }
    : on ? { label: w.seen, run: onSeen } : available ? { label: w.enable, run: onEnable } : null;
  // Already on, a single card has nothing to skip to but the briefing itself: one button.
  const secondary = !single && step === 1
    ? { label: w.back, run: () => go(0) }
    : on ? (single ? null : { label: w.skip, run: onSeen }) : { label: w.later, run: onLater };
  const mood = scene !== null && MOOD_SCENES.includes(scene);
  // The second card names the route: the person's own CLI, Drifty Cloud, or neither yet.
  const title = single || step === 0 ? w.gTitle : route === "cloud" ? w.gCloudTitle : route === "none" ? w.gNoneTitle : mood ? w.moodCliTitle(providerName) : w.gSendTitle(providerName);
  const body = mood
    ? (step === 0 ? w.moodBody : route === "cloud" ? w.moodCloudBody : route === "none" ? w.moodNoneBody : w.moodCliBody)
    : single
    ? (route === "cli" ? w.gOneBody(providerName) : w.gOneBodyCloud)
    : step === 0 ? (route === "cli" ? w.gBody : w.gBodyCloud)
    : route === "cloud" ? w.gCloudBody : route === "none" ? w.gNoneBody : w.gSendBody;
  return (
    <div
      className="mbg"
      data-look={look}
      data-big={big || undefined}
      data-mood={mood || undefined}
      data-step={step}
      data-direction={direction}
      data-keyboard={keyboard || undefined}
      onKeyDown={(event) => {
        if (single || event.altKey || event.metaKey || event.ctrlKey) return;
        if (event.key === "ArrowRight" && step === 0) { event.preventDefault(); go(1); }
        else if (event.key === "ArrowLeft" && step === 1) { event.preventDefault(); go(0); }
      }}
    >
      <div className="post-onboarding-sidebar-guide__left">
        <div className="post-onboarding-sidebar-guide__header">
          {single ? (
            <span className="mbg-kicker">{w.kicker}</span>
          ) : (
            <div className="post-onboarding-sidebar-guide__dots" aria-label={w.progress(step + 1, 2)}>
              <i aria-hidden="true" data-active={step === 0 || undefined} />
              <i aria-hidden="true" data-active={step === 1 || undefined} />
            </div>
          )}
        </div>
        <div className="post-onboarding-sidebar-guide__copy" role="status" aria-live="polite" aria-atomic="true">
          <div className="mbg-page" key={step}>
            <h2><GuidePhrases text={title} language={language} /></h2>
            <p><GuidePhrases text={body} language={language} /></p>
            {last && !on && !available && route !== "none" ? <p className="mbg-fine">{w.needsCli}</p> : null}
          </div>
        </div>
        <div className="post-onboarding-sidebar-guide__actions">
          {secondary ? <button type="button" className="app-btn app-btn--quiet" onClick={secondary.run}>{secondary.label}</button> : <span />}
          {primary ? (
            <button type="button" className="app-btn app-btn--primary morning-brief__initial" onClick={primary.run}>
              {primary.label}
              {last ? null : (
                <svg className="post-onboarding-sidebar-guide__next-arrow" viewBox="0 0 16 16" aria-hidden="true">
                  <path d="M6 3.5 10.5 8 6 12.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              )}
            </button>
          ) : null}
        </div>
      </div>
      <div className="post-onboarding-sidebar-guide__visual mbg-visual" data-stage={stage || look === "guideReal" || undefined} data-tone={big && !scene ? look : undefined} data-scene={scene ?? undefined} data-photo={photo ? true : undefined} style={photo ? { backgroundImage: 'url("' + photo + '")' } : undefined}>
        <div className="mbg-page mbg-page--visual" key={step}>
          {scene ? <SceneVisual scene={scene} step={step} route={route} providerName={providerName} />
            : !big
            ? (step === 0 ? <BriefWindow icons={icons} stage={stage} /> : <RoundTrip providerName={providerName} icons={icons} />)
            : step === 1 ? (trip === "tile" ? <BigTrip providerName={providerName} route={route} /> : <TripVisual style={trip} route={route} providerName={providerName} />)
            : look === "guideReal" ? <BigReal icons={icons} />
            : look.startsWith("guideNet") ? <NetVisual conversations={route === "cli"} clawd={trip === "clawd" || trip === "cardClawd"} />
            : <JoinVisual icons={icons} ribbon={look === "guideTint"} sources={look === "guideChips"} />}
        </div>
      </div>
    </div>
  );
}


function useSampleBrief() {
  const { effectiveLanguage } = useLocalization();
  return useMemo(() => {
    const today = new Date();
    const day = today.getFullYear() + "-" + String(today.getMonth() + 1).padStart(2, "0") + "-" + String(today.getDate()).padStart(2, "0");
    return previewBriefDay(day, shiftIsoDate(day, -1), effectiveLanguage);
  }, [effectiveLanguage]);
}

function useClock() {
  const { effectiveLanguage } = useLocalization();
  return (iso: string | undefined) => iso ? new Intl.DateTimeFormat(effectiveLanguage === "ko" ? "ko-KR" : "en-US", { hour: "numeric", minute: "2-digit" }).format(new Date(iso)) : "";
}

const CHECK = <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 8.4 6.8 11 12 5.4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>;

function dateLabel(day: string, language: string): string {
  return new Intl.DateTimeFormat(language === "ko" ? "ko-KR" : "en-US", { month: "long", day: "numeric", weekday: "short" }).format(new Date(day + "T12:00:00"));
}

function agentIcon(app: string | undefined): string {
  return app === "claude" ? claudeIcon : codexIcon;
}

/**
 * Yesterday's finished work as three chips joining into the first thing to pick up today, drawn at
 * reading size from the sample briefing. ribbon adds yesterday's strip in the category colours.
 */
function JoinVisual({ icons, ribbon, sources = false }: { readonly icons: AppIconLookup; readonly ribbon: boolean; readonly sources?: boolean }) {
  const w = useWords();
  const { effectiveLanguage } = useLocalization();
  const clock = useClock();
  const brief = useSampleBrief();
  const done = (brief.done ?? []).slice(0, 3);
  const first = brief.items[0];
  const thread = first?.threads[0];
  const appIcon = first?.apps?.map((app) => icons[app]).find(Boolean) ?? null;
  const runs = brief.dayRuns ?? [];
  const start = runs[0]?.from ?? 0;
  const span = Math.max(1, (runs[runs.length - 1]?.to ?? 1440) - start);
  return (
    <div className="mbh-join" aria-hidden="true">
      <p className="mbh-join__label"><span>{w.done}</span><em>{dateLabel(brief.sourceDay, effectiveLanguage)}</em></p>
      {ribbon ? (
        <div className="mbh-ribbon">
          {runs.map((run) => <i key={run.from} style={{ left: ((run.from - start) / span) * 100 + "%", width: ((run.to - run.from) / span) * 100 + "%", background: "var(--category-" + run.category.replace(/_/g, "-") + ")" }} />)}
        </div>
      ) : null}
      <ul className="mbh-chips">
        {done.map((entry) => (
          <li key={entry.title}>
            {sources
              ? <span className="mbh-chips__source"><img src={agentIcon(entry.threads[0]?.app)} alt="" data-agent={entry.threads[0]?.app} /></span>
              : <span className="mbh-chips__check">{CHECK}</span>}
            <span className="mbh-chips__title">{entry.title}</span>
            <time>{clock(entry.threads[0]?.lastAt)}</time>
          </li>
        ))}
      </ul>
      <svg className="mbh-lines" viewBox="0 0 300 40" preserveAspectRatio="none" aria-hidden="true">
        <path d="M70 0 C70 24 150 16 150 40" vectorEffect="non-scaling-stroke" />
        <path d="M150 0 L150 40" vectorEffect="non-scaling-stroke" />
        <path d="M230 0 C230 24 150 16 150 40" vectorEffect="non-scaling-stroke" />
      </svg>
      {first ? (
        <div className="mbh-today">
          <span className="mbh-today__icon">{appIcon ? <img src={appIcon} alt="" /> : <img src={agentIcon(thread?.app)} alt="" data-agent={thread?.app} />}</span>
          <span className="mbh-today__body">
            <span className="mbh-today__kicker">{w.firstToday}</span>
            <strong>{first.title}</strong>
            <span className="mbh-today__left">{first.openSignal}</span>
            <span className="mbh-today__source"><img src={agentIcon(thread?.app)} alt="" data-agent={thread?.app} />{thread?.folder} · {clock(thread?.lastAt)}</span>
          </span>
        </div>
      ) : null}
    </div>
  );
}

/** The real sample briefing at reading size, opened on today's list and running off the stage's edges. */
function BigReal({ icons }: { readonly icons: AppIconLookup }) {
  return (
    <div className="mbh-real">
      <SampleBriefing icons={icons} header size={[1000, 640]} scale={0.74} />
    </div>
  );
}

/** Where it is made, in the apps' own icons at full size. */
function BigTrip({ providerName, route = "cli" }: { readonly providerName: string; readonly route?: IntroRoute }) {
  const w = useWords();
  const cloud = route === "cloud";
  const none = route === "none";
  return (
    <div className="mbh-trip" aria-hidden="true">
      <div className="mbh-trip__row">
        <span className="mbh-trip__node">
          <img className="mbh-trip__app" src={driftyIcon} alt="" />
          <strong>{w.computer}</strong>
          <em>{w.kept}</em>
        </span>
        <span className="mbg-trip__lanes mbh-trip__lanes" data-off={none || undefined}>
          <span className="mbg-trip__lane" data-dir="out"><em>{cloud ? w.sentCloud : w.sent}</em></span>
          <span className="mbg-trip__lane" data-dir="in"><em>{w.back2}</em></span>
        </span>
        {cloud ? (
          // Drifty Cloud: made by Claude on Drifty's account, charged to the person's credits.
          <span className="mbh-trip__node">
            <span className="mbh-trip__pair">
              <span className="mbh-trip__tile"><img src={claudeIcon} alt="" /></span>
              <span className="mbh-trip__tile mbh-trip__tile--alt mbh-trip__tile--mark"><img src={driftyMark} alt="" /></span>
            </span>
            <strong>Drifty Cloud</strong>
            <em>{w.cloudMade}</em>
          </span>
        ) : (
          <span className="mbh-trip__node" data-off={none || undefined}>
            <span className="mbh-trip__pair">
              <span className="mbh-trip__tile"><img src={providerName === "Claude Code" ? claudeIcon : codexIcon} alt="" /></span>
              {providerName === "Claude Code" ? null : <span className="mbh-trip__tile mbh-trip__tile--alt"><img src={claudeIcon} alt="" /></span>}
            </span>
            <strong>{none ? w.noneAccount : w.account(providerName)}</strong>
            <em>{none ? w.noneMade : providerName === "Claude Code" ? w.made : w.orClaude}</em>
          </span>
        )}
      </div>
      <p className="mbh-trip__never">
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" strokeWidth="1.4" />
          <path d="M3.6 12.4 12.4 3.6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
        {cloud ? w.neverCloud : none ? w.noneNever : w.notServer}
      </p>
    </div>
  );
}


/* Where the briefing reads from, as Dayflow draws its sources: the conversations (Codex, Claude) and the
   apps and sites in yesterday's records, joining at Drifty on this computer and running into the briefing.
   Fixed coordinates in a 440 x 410 box. On the dev server the apps are review icons; the app itself would
   use the person's own most-used apps from yesterday. */
const NET_APPS = [
  { key: "Google Chrome", x: 56, y: 44 },
  { key: "site:github.com", x: 92, y: 138 },
  { key: "site:docs.google.com", x: 220, y: 150 },
  { key: "Notion", x: 348, y: 138 },
  { key: "Slack", x: 384, y: 44 },
] as const;
const NET_AGENTS = [{ app: "codex", x: 156, y: 64 }, { app: "claude", x: 284, y: 64 }] as const;
/** Drifty Cloud reads no conversations: two more of yesterday's apps take the agents' places. */
const NET_MORE_APPS = [{ key: "KakaoTalk", x: 156, y: 64 }, { key: "Microsoft PowerPoint", x: 284, y: 64 }] as const;
const NET_NODE = { x: 220, y: 228 };

function NetVisual({ conversations = true, clawd = false }: { readonly conversations?: boolean; readonly clawd?: boolean }) {
  const w = useWords();
  const { effectiveLanguage } = useLocalization();
  const brief = useSampleBrief();
  const icons = useMemo(() => previewAppIcons(["Google Chrome", "Slack", "Notion", "KakaoTalk", "Microsoft PowerPoint"], ["github.com", "docs.google.com"]), []);
  const first = brief.items[0];
  const apps = [...NET_APPS, ...(conversations ? [] : NET_MORE_APPS)].filter((app) => icons[app.key]);
  const agents = conversations ? NET_AGENTS : [];
  const curve = (x: number, y: number) => "M" + x + " " + y + " C" + x + " " + (y + NET_NODE.y) / 2 + " " + NET_NODE.x + " " + (NET_NODE.y - 60) + " " + NET_NODE.x + " " + NET_NODE.y;
  return (
    <div className="mbn" aria-hidden="true">
      <svg className="mbn__lines" viewBox="0 0 440 410">
        {[...apps, ...agents].map((point) => <path key={point.x + "-" + point.y} d={curve(point.x, point.y)} />)}
        <path d={"M" + NET_NODE.x + " " + NET_NODE.y + " L" + NET_NODE.x + " 268"} />
      </svg>
      {apps.map((app) => <span key={app.key} className="mbn__dot mbn__dot--app" style={{ left: app.x, top: app.y }}><img src={icons[app.key]} alt="" /></span>)}
      {agents.map((agent) => clawd && agent.app === "claude"
        ? <span key={agent.app} className="mbn__clawd" style={{ left: agent.x, top: agent.y }}><PixelClawd size={58} /></span>
        : <span key={agent.app} className="mbn__dot mbn__dot--agent" style={{ left: agent.x, top: agent.y }}><img src={agentIcon(agent.app)} alt="" data-agent={agent.app} /></span>)}
      <span className="mbn__dot mbn__dot--node" style={{ left: NET_NODE.x, top: NET_NODE.y }}><img src={driftyMark} alt="" /></span>
      {first ? (
        <div className="mbn__card">
          <span className="mbn__done"><span className="mbh-chips__check">{CHECK}</span>{w.doneCount((brief.done ?? []).length)}<em>{dateLabel(brief.sourceDay, effectiveLanguage)}</em></span>
          <span className="mbh-today__kicker">{w.firstToday}</span>
          <strong>{first.title}</strong>
          <span className="mbh-today__left">{first.openSignal}</span>
        </div>
      ) : null}
    </div>
  );
}


/* ---- Where it is made, without tiles (owner review 2026-12-11) ----
   circle: the same frosted circles as the first card; bare: the marks alone; clawd: Claude as a pixel
   creature, after the one Dayflow draws for Claude Code; cardClawd and cardCat: the made briefing as a
   card with a character beside it, as Dayflow's second card does, Claude's creature or Drifty's own cat. */
export const TRIP_STYLES = ["tile", "circle", "bare", "clawd", "cardClawd", "cardCat"] as const;
export type TripStyle = (typeof TRIP_STYLES)[number];

const CLAWD_ROWS = [
  ".XXXXXXXXXX.",
  ".XXEXXXXEXX.",
  ".XXEXXXXEXX.",
  "XXXXXXXXXXXX",
  "XXXXXXXXXXXX",
  ".XXXXXXXXXX.",
  ".XXXXXXXXXX.",
  ".X.X....X.X.",
  ".X.X....X.X.",
];

/** A pixel creature in Claude's orange: a body, two eyes, arms and four legs on a 12 x 9 grid. */
function PixelClawd({ size = 56 }: { readonly size?: number }) {
  return (
    <svg className="mb-clawd" viewBox="0 0 12 9" width={size} height={(size * 9) / 12} shapeRendering="crispEdges" aria-hidden="true">
      {CLAWD_ROWS.flatMap((row, y) => [...row].map((cell, x) => cell === "." ? null : (
        <rect key={x + "-" + y} x={x} y={y} width={1.02} height={1.02} fill={cell === "E" ? "#2b1f19" : "#d97757"} />
      )))}
    </svg>
  );
}

/** Drifty's own cat, sitting: the desktop pet's ivory coat. */
function SittingCat({ scale = 0.6, facing = "right", coat = "ivory" }: { readonly scale?: number; readonly facing?: "left" | "right"; readonly coat?: "ivory" | "charcoal" }) {
  return (
    <span className="mb-cat" style={{ ["--mb-cat-k" as string]: String(scale) }} aria-hidden="true">
      <span className="mb-cat__floor" />
      <span className="mb-cat__body" style={coat === "ivory" ? IVORY_CAT_STYLE : getPetModeCoatStyle(coat)}>
        <PetModeCat phase="idle" facing={facing} coat={coat} pawFrame={0} publishHitRegion={false} decorative />
      </span>
    </span>
  );
}

function NeverLine({ route }: { readonly route: IntroRoute }) {
  const w = useWords();
  return (
    <p className="mbh-trip__never">
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" strokeWidth="1.4" />
        <path d="M3.6 12.4 12.4 3.6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
      </svg>
      {route === "cloud" ? w.neverCloud : route === "none" ? w.noneNever : w.notServer}
    </p>
  );
}

function TripVisual({ style, route, providerName }: { readonly style: TripStyle; readonly route: IntroRoute; readonly providerName: string }) {
  const w = useWords();
  const brief = useSampleBrief();
  const cloud = route === "cloud";
  const claude = cloud || providerName === "Claude Code";
  const makerMark = claude ? claudeIcon : codexIcon;
  const makerName = cloud ? "Drifty Cloud" : route === "none" ? w.noneAccount : w.account(providerName);
  const makerSub = cloud ? w.cloudMade : route === "none" ? w.noneMade : providerName === "Claude Code" ? w.made : w.orClaude;
  if (style === "cardClawd" || style === "cardCat") {
    const first = brief.items[0];
    const character = style === "cardCat" ? <SittingCat scale={0.56} facing="left" /> : claude ? <PixelClawd size={54} /> : null;
    return (
      <div className="mbt-card-wrap" data-style={style} aria-hidden="true">
        <div className="mbt-card">
          <span className="mbh-today__kicker">{w.firstToday}</span>
          <strong>{first?.title}</strong>
          <span className="mbh-today__left">{first?.openSignal}</span>
          <span className="mbt-card__foot">
            <img src={makerMark} alt="" data-agent={claude ? "claude" : "codex"} />
            {cloud ? w.madeCloud : w.madeWith(providerName)}
            <em>· {w.keptHere}</em>
          </span>
          {character ? <span className="mbt-card__character">{character}</span> : null}
        </div>
        <NeverLine route={route} />
      </div>
    );
  }
  const left = style === "bare"
    ? <img className="mbt-mark mbt-mark--drifty" src={driftyMark} alt="" />
    : <span className="mbt-dot"><img src={driftyMark} alt="" className="mbt-dot__drifty" /></span>;
  const right = style === "clawd" && claude
    ? <span className="mbt-clawd"><PixelClawd size={66} /></span>
    : style === "bare"
      ? <img className="mbt-mark" src={makerMark} alt="" data-agent={claude ? "claude" : "codex"} />
      : <span className="mbt-dot mbt-dot--maker"><img src={makerMark} alt="" data-agent={claude ? "claude" : "codex"} /></span>;
  return (
    <div className="mbh-trip mbt" data-style={style} aria-hidden="true">
      <div className="mbh-trip__row">
        <span className="mbh-trip__node">
          <span className="mbt-visual">{left}</span>
          <strong>{w.computer}</strong>
          <em>{w.kept}</em>
        </span>
        <span className="mbg-trip__lanes mbh-trip__lanes" data-off={route === "none" || undefined}>
          <span className="mbg-trip__lane" data-dir="out"><em>{cloud ? w.sentCloud : w.sent}</em></span>
          <span className="mbg-trip__lane" data-dir="in"><em>{w.back2}</em></span>
        </span>
        <span className="mbh-trip__node" data-off={route === "none" || undefined}>
          <span className="mbt-visual">{right}</span>
          <strong>{makerName}</strong>
          <em className="mbt-sub">{style === "clawd" && !claude && route === "cli" ? <PixelClawd size={14} /> : null}{makerSub}</em>
        </span>
      </div>
      <NeverLine route={route} />
    </div>
  );
}


/* ---- Scenes (owner review 2026-12-11: score the look, design again from scratch, loop) ----
   Quiet stage, one rich thing on it. stack: yesterday's finished work and today's first card as two
   sheets, the cat on top; ribbon: yesterday as Drifty's own day strip in category colours with the
   finished work pinned on it; orbit: the sources in one even arc joining at today's card; sheet: the
   briefing as one sheet of paper with the cat beside it. Both cards keep the same composition; the second
   adds who made it and what is never sent. */
export const INTRO_SCENES = ["stack", "ribbon", "orbit", "sheet", "ribbon2", "sheet2", "ribbon3", "sheet3", "dawn", "yarn", "nap", "dawn2", "yarn2", "window", "photoCard", "photoRibbon", "photoDawn", "photoGlass", "pair", "flip", "steps", "carry", "notebook", "columns", "resume", "sticky", "cursor", "week", "strip", "dusk", "recall", "stack2", "ring", "notify"] as const;
/** Scenes felt rather than read: no words on the stage, and one short line beside it. */
const MOOD_SCENES: readonly IntroScene[] = ["dawn", "yarn", "nap", "dawn2", "yarn2", "window", "photoCard", "photoRibbon", "photoDawn", "photoGlass", "pair", "flip", "steps", "carry", "notebook", "columns", "resume", "sticky", "cursor", "week", "strip", "dusk", "recall", "stack2", "ring", "notify"];
/** Dayflow's grammar in Drifty's things: a soft photograph, one piece of the product on it, the cat on one card only. */
const PHOTO_SCENES: readonly IntroScene[] = ["photoCard", "photoRibbon", "photoDawn", "photoGlass", "pair", "flip", "steps", "carry", "notebook", "columns", "resume", "sticky", "cursor", "week", "strip", "dusk", "recall", "stack2", "ring", "notify"];
/** Each scene keeps its own textured gradient, light and dark (owner review 2026-12-13: the drifty.so pack, not generated light). */
const GRADIENTS: Partial<Record<IntroScene, readonly [string, string]>> = {
  dusk: [texIndigo, texIndigo],
  recall: [texFuji, texHarbor],
  stack2: [texMoss, texKelp],
  ring: [texPersimmon, texLantern],
  notify: [texTottori, texSage],
};
function photoFor(scene: IntroScene | null, dark: boolean): string | null {
  if (!scene || !PHOTO_SCENES.includes(scene)) return null;
  const gradient = GRADIENTS[scene];
  if (gradient) return dark ? gradient[1] : gradient[0];
  return dark ? meadowDark : scene === "photoDawn" || scene === "photoGlass" ? meadowDawn : meadowGreen;
}
export type IntroScene = (typeof INTRO_SCENES)[number];
type Words = ReturnType<typeof useWords>;

function sceneMaker(route: IntroRoute, providerName: string, w: Words) {
  const claude = route === "cloud" || providerName === "Claude Code";
  return { mark: claude ? claudeIcon : codexIcon, agent: claude ? "claude" : "codex", line: route === "cloud" ? w.madeCloud : w.madeWith(providerName) };
}

function SceneMade({ route, providerName }: { readonly route: IntroRoute; readonly providerName: string }) {
  const w = useWords();
  const m = sceneMaker(route, providerName, w);
  return <span className="mbs-made"><img src={m.mark} alt="" data-agent={m.agent} />{m.line}<em>· {w.keptHere}</em></span>;
}

function SceneToday({ className = "", made, route, providerName, kicker = true }: { readonly className?: string; readonly made: boolean; readonly route: IntroRoute; readonly providerName: string; readonly kicker?: boolean }) {
  const w = useWords();
  const first = useSampleBrief().items[0];
  return (
    <div className={"mbs-today " + className}>
      {kicker ? <span className="mbs-kicker">{w.firstToday}</span> : null}
      <strong>{first?.title}</strong>
      <span className="mbs-left">{first?.openSignal}</span>
      {made ? <SceneMade route={route} providerName={providerName} /> : null}
    </div>
  );
}

function SceneDone({ times = true, limit = 3 }: { readonly times?: boolean; readonly limit?: number }) {
  const brief = useSampleBrief();
  const clock = useClock();
  return (
    <ul className="mbs-done">
      {(brief.done ?? []).slice(0, limit).map((entry) => (
        <li key={entry.title}>
          <span className="mbs-check">{CHECK}</span>
          <span className="mbs-done__title">{entry.title}</span>
          {times ? <time>{clock(entry.threads[0]?.lastAt)}</time> : null}
        </li>
      ))}
    </ul>
  );
}

function useDayHead() {
  const { effectiveLanguage } = useLocalization();
  const brief = useSampleBrief();
  const ko = effectiveLanguage === "ko";
  const long = new Intl.DateTimeFormat(ko ? "ko-KR" : "en-US", { month: "long", day: "numeric", weekday: "long" }).format(new Date(brief.day + "T12:00:00"));
  return { yesterday: dateLabel(brief.sourceDay, effectiveLanguage), today: long, title: ko ? long + " 브리핑" : "Briefing, " + long, hour: (h: number) => ko ? h + "시" : (h % 12 || 12) + (h < 12 ? "am" : "pm") };
}

/** Yesterday as Drifty's day strip: category colours along the hours, the finished work pinned where it ended. */
function DayStrip({ from = 9, to = 22, pins = true, callouts = false }: { readonly from?: number; readonly to?: number; readonly pins?: boolean; readonly callouts?: boolean }) {
  const clock = useClock();
  const brief = useSampleBrief();
  const head = useDayHead();
  const start = from * 60;
  const span = (to - from) * 60;
  const at = (minutes: number) => Math.max(0, Math.min(100, ((minutes - start) / span) * 100));
  const ends = (brief.done ?? []).map((entry) => { const d = new Date(entry.threads[0]?.lastAt ?? ""); return d.getHours() * 60 + d.getMinutes(); }).filter((m) => Number.isFinite(m));
  return (
    <div className="mbs-strip">
      <div className="mbs-strip__bar">
        {(brief.dayRuns ?? []).map((run) => <i key={run.from} style={{ left: at(run.from) + "%", width: at(run.to) - at(run.from) + "%", background: "var(--category-" + run.category.replace(/_/g, "-") + ")" }} />)}
      </div>
      {pins ? ends.map((minutes) => <span key={minutes} className="mbs-strip__pin" style={{ left: at(minutes) + "%" }}>{CHECK}</span>) : null}
      {callouts ? (brief.done ?? []).map((entry, index) => {
        const d = new Date(entry.threads[0]?.lastAt ?? "");
        const left = at(d.getHours() * 60 + d.getMinutes());
        return (
          <span key={entry.title} className="mbs-callout" data-row={index % 2} data-side={left > 60 ? "end" : left < 30 ? "start" : "mid"} style={{ left: left + "%" }}>
            <b>{entry.title}</b><time>{clock(entry.threads[0]?.lastAt)}</time>
          </span>
        );
      }) : null}
      <div className="mbs-strip__hours">
        {[9, 12, 15, 18, 21].filter((h) => h >= from && h <= to).map((h) => <span key={h} style={{ left: at(h * 60) + "%" }}>{head.hour(h)}</span>)}
      </div>
    </div>
  );
}

const ORBIT_CLI = ["Google Chrome", "codex", "claude", "Slack", "Notion"] as const;
const ORBIT_CLOUD = ["Google Chrome", "Notion", "Slack", "KakaoTalk", "Microsoft PowerPoint"] as const;
const ORBIT_AT = [[44, 92], [122, 46], [200, 28], [278, 46], [356, 92]] as const;

function SceneVisual({ scene, step, route, providerName }: { readonly scene: IntroScene; readonly step: 0 | 1; readonly route: IntroRoute; readonly providerName: string }) {
  const w = useWords();
  const head = useDayHead();
  const made = step === 1;
  const apps = useMemo(() => previewAppIcons(["Google Chrome", "Slack", "Notion", "KakaoTalk", "Microsoft PowerPoint"], []), []);
  const brief = useSampleBrief();
  const never = made ? <NeverLine route={route} /> : null;
  if (scene === "dawn" || scene === "yarn" || scene === "nap") return <MoodScene scene={scene} step={step} />;
  if (scene === "dawn2" || scene === "yarn2" || scene === "window") return <MoodScene2 scene={scene} step={step} />;
  if (GRAD_SCENES.includes(scene as GradSceneName)) return <GradScene scene={scene as GradSceneName} step={step} route={route} providerName={providerName} />;
  if (PLAIN_SCENES.includes(scene as PlainSceneName)) return <PlainScene scene={scene as PlainSceneName} step={step} route={route} providerName={providerName} />;
  if (scene === "pair") return <PlainScene scene={scene} step={step} route={route} providerName={providerName} />;
  if (scene === "photoGlass") return <HourglassScene step={step} route={route} providerName={providerName} />;
  if (scene === "photoCard" || scene === "photoRibbon" || scene === "photoDawn") return <PhotoScene scene={scene} step={step} route={route} providerName={providerName} />;
  if (scene === "stack") {
    return (
      <div className="mbs mbs--stack" aria-hidden="true">
        <div className="mbs-stack">
          <div className="mbs-paper mbs-paper--done">
            <p className="mbs-head"><span>{w.done}</span><em>{head.yesterday}</em></p>
            <SceneDone />
            <span className="mbs-stack__cat"><SittingCat scale={0.5} facing="left" /></span>
          </div>
          <SceneToday className="mbs-paper mbs-paper--today" made={made} route={route} providerName={providerName} />
        </div>
        {never}
      </div>
    );
  }
  if (scene === "ribbon" || scene === "ribbon2" || scene === "ribbon3") {
    const doneCount = (brief.done ?? []).length;
    return (
      <div className={"mbs mbs--ribbon mbs--" + scene} aria-hidden="true">
        <div className="mbs-paper mbs-paper--day">
          <p className="mbs-head"><span>{scene === "ribbon" ? w.done : w.doneCount(doneCount)}</span><em>{head.yesterday}</em></p>
          <DayStrip callouts={scene === "ribbon3"} pins={scene !== "ribbon3"} />
          {scene === "ribbon" ? <SceneDone /> : null}
        </div>
        <SceneToday className="mbs-paper mbs-paper--today" made={made} route={route} providerName={providerName} />
        {never}
      </div>
    );
  }
  if (scene === "orbit") {
    const keys = route === "cloud" ? ORBIT_CLOUD : ORBIT_CLI;
    const makerKey = route === "cli" ? (providerName === "Claude Code" ? "claude" : "codex") : null;
    return (
      <div className="mbs mbs--orbit" aria-hidden="true">
        <svg className="mbs-orbit__lines" viewBox="0 0 400 380">
          {ORBIT_AT.map(([x, y]) => <path key={x} d={"M" + x + " " + (y + 26) + " C" + x + " " + (y + 90) + " 200 120 200 176"} />)}
        </svg>
        {keys.map((key, index) => {
          const src = key === "codex" ? codexIcon : key === "claude" ? claudeIcon : apps[key];
          if (!src) return null;
          return (
            <span key={key} className="mbs-orbit__dot" style={{ left: ORBIT_AT[index][0], top: ORBIT_AT[index][1] }} data-dim={made && key !== makerKey ? true : undefined} data-maker={made && key === makerKey ? true : undefined}>
              <img src={src} alt="" data-agent={key === "codex" ? "codex" : undefined} />
            </span>
          );
        })}
        <span className="mbs-orbit__join"><img src={driftyMark} alt="" /></span>
        <SceneToday className="mbs-paper mbs-paper--today" made={made} route={route} providerName={providerName} />
        {made ? <span className="mbs-orbit__never">{never}</span> : null}
      </div>
    );
  }
  return (
    <div className={"mbs mbs--sheet mbs--" + scene} aria-hidden="true">
      <div className="mbs-sheet">
        <p className="mbs-sheet__date">{head.title}</p>
        {scene === "sheet3" ? <DayStrip pins={false} /> : null}
        <p className="mbs-sheet__label">{w.done}</p>
        <SceneDone times={false} limit={scene === "sheet3" ? 2 : 3} />
        <p className="mbs-sheet__label">{w.next}</p>
        <SceneToday className="mbs-sheet__first" made={false} kicker={false} route={route} providerName={providerName} />
        {made ? <SceneMade route={route} providerName={providerName} /> : null}
        {scene === "sheet"
          ? <span className="mbs-sheet__cat"><SittingCat scale={0.5} facing="left" /></span>
          : (
            // The charcoal cat on light, the ivory one on dark, so it always stands out from the stage.
            <>
              <span className="mbs-sheet__cat" data-for="light"><SittingCat scale={0.58} facing="left" coat="charcoal" /></span>
              <span className="mbs-sheet__cat" data-for="dark"><SittingCat scale={0.58} facing="left" /></span>
            </>
          )}
      </div>
      {scene === "sheet" ? never : null}
    </div>
  );
}


/* ---- Mood scenes (owner review 2026-12-11: too many words; it has to be felt) ----
   No words on the stage. The cat carries the feeling: it wakes as the sun clears yesterday's
   horizon, plays with the thread yesterday left, or wakes in the morning light beside the note.
   The second card is the same place a little later. */
type CatStep = readonly [PetModeCatPhaseName, number];
type PetModeCatPhaseName = "sleep" | "drowsy" | "stretch" | "happy" | "idle" | "sit" | "paw" | "tail" | "blink";
const PAW_FRAMES = 17;

function prefersStill(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function useDarkTheme(): boolean {
  const [dark, setDark] = useState(() => typeof document !== "undefined" && document.documentElement.dataset.theme === "dark");
  useEffect(() => {
    const root = document.documentElement;
    const observer = new MutationObserver(() => setDark(root.dataset.theme === "dark"));
    observer.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);
  return dark;
}

/** The desktop cat playing a short sequence of its own motions, holding the last one. */
function MoodCat({ steps, facing, scale, coat }: { readonly steps: readonly CatStep[]; readonly facing: "left" | "right"; readonly scale: number; readonly coat?: "ivory" | "charcoal" }) {
  const dark = useDarkTheme();
  const shownCoat = coat ?? (dark ? "ivory" : "charcoal");
  const [index, setIndex] = useState(() => (prefersStill() ? steps.length - 1 : 0));
  const [pawFrame, setPawFrame] = useState(0);
  const phase = steps[Math.min(index, steps.length - 1)][0];
  useEffect(() => {
    if (index >= steps.length - 1) return undefined;
    const timer = window.setTimeout(() => setIndex((value) => value + 1), steps[index][1]);
    return () => window.clearTimeout(timer);
  }, [index, steps]);
  useEffect(() => {
    if (phase !== "paw") return undefined;
    let frame = 0;
    const timer = window.setInterval(() => {
      frame = (frame + 1) % (PAW_FRAMES + 10);
      setPawFrame(Math.min(frame, PAW_FRAMES - 1));
    }, 70);
    return () => window.clearInterval(timer);
  }, [phase]);
  return (
    <span className="mb-cat" style={{ ["--mb-cat-k" as string]: String(scale) }} aria-hidden="true">
      <span className="mb-cat__floor" />
      <span className="mb-cat__body" style={shownCoat === "ivory" ? IVORY_CAT_STYLE : getPetModeCoatStyle(shownCoat)}>
        <PetModeCat phase={phase} facing={facing} coat={shownCoat} pawFrame={pawFrame} publishHitRegion={false} decorative />
      </span>
    </span>
  );
}

const WAKE: readonly CatStep[] = [["sleep", 1500], ["drowsy", 900], ["stretch", 3000], ["idle", 0]];
const AWAKE: readonly CatStep[] = [["idle", 0]];
const PLAY: readonly CatStep[] = [["idle", 500], ["paw", 0]];

/** Yesterday's runs as hard colour stops along a horizontal span, for a thread or a horizon. */
function DayStops({ id, gap = "unknown" }: { readonly id: string; readonly gap?: string }) {
  const brief = useSampleBrief();
  const runs = brief.dayRuns ?? [];
  const start = runs[0]?.from ?? 0;
  const end = runs[runs.length - 1]?.to ?? 1440;
  const at = (minutes: number) => ((minutes - start) / Math.max(1, end - start)) * 100;
  const stops: { offset: number; category: string }[] = [];
  let cursor = start;
  for (const run of runs) {
    if (run.from > cursor) stops.push({ offset: at(cursor), category: gap }, { offset: at(run.from), category: gap });
    stops.push({ offset: at(run.from), category: run.category }, { offset: at(run.to), category: run.category });
    cursor = run.to;
  }
  return (
    <linearGradient id={id} x1="0" x2="1" y1="0" y2="0">
      {stops.map((stop, index) => <stop key={index} offset={stop.offset + "%"} className={"mbm-cat-" + stop.category.replace(/_/g, "-")} />)}
    </linearGradient>
  );
}

function MoodScene({ scene, step }: { readonly scene: "dawn" | "yarn" | "nap"; readonly step: 0 | 1 }) {
  const later = step === 1;
  if (scene === "dawn") {
    return (
      <div className="mbm mbm--dawn" data-later={later || undefined} aria-hidden="true">
        <svg className="mbm__art" viewBox="0 0 480 440" preserveAspectRatio="xMidYMax slice">
          <defs><DayStops id="mbm-dawn-day" /></defs>
          <rect className="mbm-sky" width="480" height="440" />
          <g className="mbm-sun">
            <circle className="mbm-sun__halo" cx="318" cy="300" r="112" />
            <circle className="mbm-sun__disc" cx="318" cy="300" r="64" />
          </g>
          <path className="mbm-hill mbm-hill--far" d="M0 292 C 110 250 210 266 300 282 S 430 252 480 262 V440 H0 Z" />
          <path className="mbm-hill mbm-hill--mid" d="M0 330 C 96 296 196 318 280 326 S 410 300 480 314 V440 H0 Z" />
          <path className="mbm-hill mbm-hill--near" d="M0 372 C 120 344 250 350 336 360 S 446 346 480 352 V440 H0 Z" />
          <path className="mbm-horizon" d="M0 372 C 120 344 250 350 336 360 S 446 346 480 352" stroke="url(#mbm-dawn-day)" />
        </svg>
        <span className="mbm__cat" style={{ left: 150, top: 352 }}><MoodCat steps={later ? AWAKE : WAKE} facing="right" scale={0.62} /></span>
      </div>
    );
  }
  if (scene === "yarn") {
    return (
      <div className="mbm mbm--yarn" data-later={later || undefined} aria-hidden="true">
        <svg className="mbm__art" viewBox="0 0 480 440" preserveAspectRatio="xMidYMid slice">
          <defs><DayStops id="mbm-yarn-day" /></defs>
          <rect className="mbm-floor" width="480" height="440" />
          <path className="mbm-thread" pathLength={1} d="M-10 250 C 40 170 110 330 170 262 S 250 168 300 250 S 330 318 318 312" stroke="url(#mbm-yarn-day)" />
          {later ? <path className="mbm-thread mbm-thread--on" pathLength={1} d="M352 330 C 400 360 430 300 490 318" /> : null}
          <g className="mbm-ball">
            <circle className="mbm-ball__body" cx="330" cy="314" r="30" />
            <path className="mbm-ball__wrap" d="M306 300 C 322 290 344 292 356 304 M302 318 C 320 304 346 306 360 322 M310 334 C 326 322 344 324 354 338 M322 286 C 314 302 314 324 324 342" />
          </g>
        </svg>
        <span className="mbm__cat" style={{ left: later ? 360 : 352, top: 340 }}><MoodCat steps={later ? AWAKE : PLAY} facing="left" scale={0.6} /></span>
      </div>
    );
  }
  return (
    <div className="mbm mbm--nap" data-later={later || undefined} aria-hidden="true">
      <svg className="mbm__art" viewBox="0 0 480 440" preserveAspectRatio="xMidYMid slice">
        <rect className="mbm-floor" width="480" height="440" />
        <g className="mbm-light">
          <path className="mbm-light__patch" d="M150 96 L 352 96 L 430 384 L 104 384 Z" />
          <path className="mbm-light__frame" d="M251 96 L 267 384 M127 240 L 391 240" />
        </g>
        <g className="mbm-note" transform="rotate(-7 292 292)">
          <rect className="mbm-note__paper" x="248" y="236" width="92" height="112" rx="4" />
          <path className="mbm-note__fold" d="M248 278 H 340" />
          <path className="mbm-note__line" d="M262 300 H 320 M262 316 H 306" />
          <circle className="mbm-note__check" cx="322" cy="254" r="9" />
          <path className="mbm-note__tick" d="M317.5 254.5 L 320.8 257.6 L 326.6 251" />
        </g>
      </svg>
      <span className="mbm__cat" style={{ left: 176, top: 326 }}><MoodCat steps={later ? AWAKE : WAKE} facing="right" scale={0.62} /></span>
    </div>
  );
}


const SETTLE: readonly CatStep[] = [["idle", 900], ["tail", 0]];
const SIT_UP: readonly CatStep[] = [["sleep", 1700], ["drowsy", 800], ["sit", 0]];
const SIT_TAIL: readonly CatStep[] = [["sit", 0]];

/**
 * Second loop. dawn2: a bigger cat on the ridge, a warm sun clearing it, yesterday's day along the ridge
 * with its quiet hours in the hill's own colour. yarn2: the cat beside the ball, batting it; card two
 * unrolls a green thread on. window: the cat waking on a sill before a dawn window.
 */
function MoodScene2({ scene, step }: { readonly scene: "dawn2" | "yarn2" | "window"; readonly step: 0 | 1 }) {
  const later = step === 1;
  if (scene === "dawn2") {
    return (
      <div className="mbm mbm--dawn mbm--dawn2" data-later={later || undefined} aria-hidden="true">
        <svg className="mbm__art" viewBox="0 0 480 440" preserveAspectRatio="xMidYMax slice">
          <defs><DayStops id="mbm-dawn2-day" gap="ridge" /></defs>
          <rect className="mbm-sky" width="480" height="440" />
          <g className="mbm-sun">
            <circle className="mbm-sun__halo" cx="300" cy="300" r="128" />
            <circle className="mbm-sun__disc" cx="300" cy="300" r="70" />
          </g>
          <path className="mbm-hill mbm-hill--far" d="M0 300 C 120 262 220 278 310 290 S 440 262 480 270 V440 H0 Z" />
          <path className="mbm-hill mbm-hill--near" d="M0 352 C 90 330 170 318 240 322 S 400 346 480 336 V440 H0 Z" />
          <path className="mbm-horizon" d="M0 352 C 90 330 170 318 240 322 S 400 346 480 336" stroke="url(#mbm-dawn2-day)" />
        </svg>
        <span className="mbm__cat mbm__cat--ridge"><MoodCat steps={later ? SETTLE : WAKE} facing="right" scale={0.9} /></span>
      </div>
    );
  }
  if (scene === "yarn2") {
    return (
      <div className="mbm mbm--yarn mbm--yarn2" data-later={later || undefined} aria-hidden="true">
        <svg className="mbm__art" viewBox="0 0 480 440" preserveAspectRatio="xMidYMid slice">
          <defs><DayStops id="mbm-yarn2-day" gap="floorline" /></defs>
          <rect className="mbm-floor" width="480" height="440" />
          <path className="mbm-thread" pathLength={1} d="M-10 196 C 60 132 120 262 190 214 S 270 118 318 196 S 318 300 300 318" stroke="url(#mbm-yarn2-day)" />
          {later ? <path className="mbm-thread mbm-thread--on" pathLength={1} d="M326 338 C 370 372 420 318 492 330" /> : null}
          <g className="mbm-ball">
            <circle className="mbm-ball__body" cx="310" cy="330" r="34" />
            <path className="mbm-ball__wrap" d="M284 314 C 302 302 326 304 340 318 M280 334 C 300 318 328 320 344 338 M290 352 C 306 340 326 342 338 358 M302 298 C 292 316 292 342 304 362" />
          </g>
        </svg>
        <span className="mbm__cat mbm__cat--yarn"><MoodCat steps={later ? SETTLE : PLAY} facing="right" scale={0.82} /></span>
      </div>
    );
  }
  return (
    <div className="mbm mbm--window" data-later={later || undefined} aria-hidden="true">
      <svg className="mbm__art" viewBox="0 0 480 440" preserveAspectRatio="xMidYMid slice">
        <defs>
          <clipPath id="mbm-window-glass"><path d="M128 312 V 196 A 112 112 0 0 1 352 196 V 312 Z" /></clipPath>
          <DayStops id="mbm-window-day" gap="ridge" />
        </defs>
        <rect className="mbm-wall" width="480" height="440" />
        <g clipPath="url(#mbm-window-glass)">
          <rect className="mbm-sky" x="128" y="84" width="224" height="228" />
          <g className="mbm-sun">
            <circle className="mbm-sun__halo" cx="282" cy="300" r="80" />
            <circle className="mbm-sun__disc" cx="282" cy="300" r="40" />
          </g>
          <path className="mbm-hill mbm-hill--far" d="M128 272 C 180 252 240 260 290 268 S 340 254 352 256 V312 H128 Z" />
          <path className="mbm-hill mbm-hill--near" d="M128 294 C 180 282 240 284 292 290 S 340 282 352 284 V312 H128 Z" />
          <path className="mbm-horizon mbm-horizon--thin" d="M128 294 C 180 282 240 284 292 290 S 340 282 352 284" stroke="url(#mbm-window-day)" />
        </g>
        <path className="mbm-window__frame" d="M128 312 V 196 A 112 112 0 0 1 352 196 V 312 Z" />
        <path className="mbm-window__bar" d="M240 84 V 312 M128 222 H 352" />
        <rect className="mbm-sill" x="96" y="306" width="288" height="14" rx="5" />
        <rect className="mbm-sill__shade" x="104" y="320" width="272" height="8" rx="4" />
      </svg>
      <span className="mbm__cat mbm__cat--sill"><MoodCat steps={later ? SIT_TAIL : SIT_UP} facing="right" scale={0.92} /></span>
    </div>
  );
}


/* ---- Photo scenes (owner review 2026-12-11: the cat alone says nothing; Dayflow's grammar, our things) ----
   photoCard: today's first piece of work as one frosted card; card two, the cat sits on it.
   photoRibbon: yesterday's day strip drawn along the grass into that card; card two, a sealed note
   with Drifty's mark and the maker beside it, the cat next to it. photoDawn: warm light; a sealed note
   arrives; card two, it opens and today's card slides out, the cat beside it. */
function GlassToday({ className = "" }: { readonly className?: string }) {
  const first = useSampleBrief().items[0];
  return (
    <div className={"mbp-card " + className}>
      <span className="mbp-card__arrow" aria-hidden="true">
        <svg viewBox="0 0 16 16"><path d="M3.5 8h8.5M8.5 4.5 12 8l-3.5 3.5" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" /></svg>
      </span>
      <strong>{first?.title}</strong>
    </div>
  );
}

function makerIcon(route: IntroRoute, providerName: string): { readonly src: string; readonly agent: string } {
  return route === "cloud" || providerName === "Claude Code" ? { src: claudeIcon, agent: "claude" } : { src: codexIcon, agent: "codex" };
}

/** A sealed note: paper, a fold, Drifty's mark on a green seal; open, today's card rises out of it. */
function SealedNote({ open = false, route, providerName }: { readonly open?: boolean; readonly route: IntroRoute; readonly providerName: string }) {
  const maker = makerIcon(route, providerName);
  return (
    <div className="mbp-note" data-open={open || undefined}>
      {open ? <GlassToday className="mbp-note__out" /> : null}
      <svg className="mbp-note__paper" viewBox="0 0 220 150" aria-hidden="true">
        <rect className="mbp-note__body" x="1" y="1" width="218" height="148" rx="12" />
        {open
          ? <path className="mbp-note__flap mbp-note__flap--open" d="M6 6 L110 -64 L214 6" />
          : <path className="mbp-note__flap" d="M6 6 L110 86 L214 6" />}
      </svg>
      {open ? null : <span className="mbp-note__seal"><img src={driftyMark} alt="" /></span>}
      <span className="mbp-note__maker"><img src={maker.src} alt="" data-agent={maker.agent} /></span>
    </div>
  );
}

function PhotoScene({ scene, step, route, providerName }: { readonly scene: "photoCard" | "photoRibbon" | "photoDawn"; readonly step: 0 | 1; readonly route: IntroRoute; readonly providerName: string }) {
  const later = step === 1;
  const maker = makerIcon(route, providerName);
  if (scene === "photoCard") {
    return (
      <div className="mbp mbp--card" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbp__float">
            <GlassToday />
            {later ? (
              <>
                <span className="mbp__perch"><MoodCat steps={SETTLE} facing="left" scale={0.56} /></span>
                <span className="mbp__badge"><img src={maker.src} alt="" data-agent={maker.agent} /></span>
              </>
            ) : null}
          </div>
        </div>
      </div>
    );
  }
  if (scene === "photoRibbon") {
    return (
      <div className="mbp mbp--ribbon" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <svg className="mbp-ribbon" viewBox="0 0 480 440" aria-hidden="true">
            <defs><DayStops id={"mbp-ribbon-day-" + step} gap="glass" /></defs>
            <path className="mbp-ribbon__tube" pathLength={1} d="M-20 430 C 40 390 60 330 120 300 S 200 262 238 236" />
            <path className="mbp-ribbon__day" pathLength={1} d="M-20 430 C 40 390 60 330 120 300 S 200 262 238 236" stroke={"url(#mbp-ribbon-day-" + step + ")"} />
          </svg>
          <div className="mbp__center mbp__center--after">
            <div className="mbp__float-card">
              <GlassToday />
              {later ? (
                <>
                  <span className="mbp__perch"><MoodCat steps={SETTLE} facing="left" scale={0.56} /></span>
                  <span className="mbp__badge"><img src={maker.src} alt="" data-agent={maker.agent} /></span>
                </>
              ) : null}
            </div>
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className="mbp mbp--dawn" data-later={later || undefined} aria-hidden="true">
      <div className="mbp__box">
        <div className="mbp__center">
          {later ? <span className="mbp__beside"><MoodCat steps={SETTLE} facing="right" scale={0.56} /></span> : null}
          <SealedNote open={later} route={route} providerName={providerName} />
        </div>
      </div>
    </div>
  );
}


/**
 * Drifty's own mark as the picture: an hourglass whose sand is yesterday, layer on layer in the day's
 * category colours. It turns over and today starts to run, in the brand green. Card two is the same
 * glass a moment later, with today's first piece of work beside it and the maker's mark.
 */
const GLASS_PATH = "M168 92 C168 152 230 178 230 200 C230 222 168 248 168 308 H312 C312 248 250 222 250 200 C250 178 312 152 312 92 Z";

function SandBands({ top, bottom }: { readonly top: number; readonly bottom: number }) {
  const brief = useSampleBrief();
  const runs = brief.dayRuns ?? [];
  const total = runs.reduce((sum, run) => sum + (run.to - run.from), 0) || 1;
  const height = bottom - top;
  let y = bottom;
  return (
    <>
      {runs.map((run) => {
        const h = ((run.to - run.from) / total) * height;
        y -= h;
        return <rect key={run.from} x="150" y={y} width="180" height={h + 0.6} className={"mbh-sand mbh-sand--" + run.category.replace(/_/g, "-")} />;
      })}
    </>
  );
}

function Hourglass({ turned, clipId }: { readonly turned: boolean; readonly clipId: string }) {
  return (
    <svg className="mbh-glass" viewBox="140 60 200 280" aria-hidden="true" data-turned={turned || undefined}>
      <defs><clipPath id={clipId}><path d={GLASS_PATH} /></clipPath></defs>
      <g className="mbh-glass__turn">
        <path className="mbh-glass__bulb" d={GLASS_PATH} />
        <g clipPath={"url(#" + clipId + ")"}>
          {/* Yesterday settled at the foot. */}
          <g className="mbh-glass__pile"><SandBands top={236} bottom={308} /></g>
          {/* After the turn, the same sand rests against the neck, upside down in this frame. */}
          <g className="mbh-glass__funnel"><SandBands top={200} bottom={262} /></g>
          {/* Today, running into the other bulb. */}
          <path className="mbh-glass__stream" d="M240 202 V 100" />
          <path className="mbh-glass__today" d="M196 92 H 284 V 101 C 268 112 252 116 240 116 C 228 116 212 112 196 101 Z" />
        </g>
        <path className="mbh-glass__shine" d="M184 104 C 186 140 206 166 222 182" />
        <rect className="mbh-glass__cap" x="152" y="78" width="176" height="14" rx="5" />
        <rect className="mbh-glass__cap" x="152" y="308" width="176" height="14" rx="5" />
      </g>
    </svg>
  );
}

function HourglassScene({ step, route, providerName }: { readonly step: 0 | 1; readonly route: IntroRoute; readonly providerName: string }) {
  const later = step === 1;
  const maker = makerIcon(route, providerName);
  return (
    <div className="mbp mbp--glass" data-later={later || undefined} aria-hidden="true">
      <div className="mbp__box">
        <span className="mbp-glass__stand"><Hourglass turned={later} clipId={"mbh-clip-" + step} /></span>
        {later ? (
          <div className="mbp-glass__card">
            <GlassToday />
            <span className="mbp__badge mbp__badge--glass"><img src={maker.src} alt="" data-agent={maker.agent} /></span>
          </div>
        ) : (
          <span className="mbp-glass__cat"><MoodCat steps={[["idle", 2600], ["sit", 0]]} facing="right" scale={0.56} /></span>
        )}
      </div>
    </div>
  );
}


/* ---- Plain scenes (owner review 2026-12-11: say the title as a picture) ----
   The title, drawn: yesterday's finished work and the piece of today that continues it, from the sample's
   own thread (reminder model added yesterday, reminder copy and a real-calendar test today). pair: two
   cards joined by a line; flip: a tear-off calendar turns from yesterday to today; steps: one thread
   of work, yesterday's steps ticked and today's next step lit. No cat. */
function DayTag({ today = false }: { readonly today?: boolean }) {
  const w = useWords();
  return <span className="mbq-tag" data-today={today || undefined}>{today ? w.todayTag : w.yesterdayTag}</span>;
}

/** The maker's own mark, bare (owner review 2026-12-11: no white disc behind it). */
function MakerBadge({ route, providerName }: { readonly route: IntroRoute; readonly providerName: string }) {
  const maker = makerIcon(route, providerName);
  return <img className="mbq-maker" src={maker.src} alt="" data-agent={maker.agent} />;
}

const PLAIN_SCENES = ["pair", "flip", "steps", "carry", "notebook", "columns", "resume", "sticky", "cursor", "week", "strip"] as const;
type PlainSceneName = (typeof PLAIN_SCENES)[number];

function PlainScene({ scene, step, route, providerName }: { readonly scene: PlainSceneName; readonly step: 0 | 1; readonly route: IntroRoute; readonly providerName: string }) {
  const w = useWords();
  const { effectiveLanguage } = useLocalization();
  const brief = useSampleBrief();
  const later = step === 1;
  const done = brief.done?.[0];
  const next = brief.items[0];
  const arrow = <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8h8.5M8.5 4.5 12 8l-3.5 3.5" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" /></svg>;
  if (scene === "pair") {
    return (
      <div className="mbq mbq--pair" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbq-card mbq-card--yesterday">
            <DayTag />
            <p className="mbq-row"><span className="mbq-check">{CHECK}</span><span>{done?.title}</span></p>
          </div>
          <svg className="mbq-link" viewBox="0 0 480 440"><path pathLength={1} d="M150 168 C 150 230 230 214 262 262" /></svg>
          <div className="mbq-card mbq-card--today">
            <DayTag today />
            <p className="mbq-row"><span className="mbq-next">{arrow}</span><strong>{next?.title}</strong></p>
            {later ? <MakerBadge route={route} providerName={providerName} /> : null}
          </div>
        </div>
      </div>
    );
  }
  const maker = later ? <MakerBadge route={route} providerName={providerName} /> : null;
  const thread = next?.threads[0]?.title ?? "";
  const yesterdayLabel = dateLabel(brief.sourceDay, effectiveLanguage);
  const todayLabel = dateLabel(brief.day, effectiveLanguage);
  if (scene === "resume") {
    // "Continue watching": the work's progress bar stops where yesterday did, and one button picks it up.
    return (
      <div className="mbq mbq--resume" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbq-card mbq-card--resume">
            <p className="mbq-resume__title">{thread}</p>
            <div className="mbq-resume__bar">
              <span className="mbq-resume__fill" />
              <span className="mbq-resume__mark"><em>{w.resumeHere}</em></span>
            </div>
            <ul className="mbq-list mbq-resume__done">
              {w.stepsDone.map((label) => <li key={label} data-state="done"><span className="mbq-check">{CHECK}</span><span>{label}</span></li>)}
            </ul>
            <div className="mbq-resume__go">
              <span className="mbq-next">{arrow}</span>
              <span><em>{w.resumeGo}</em><strong>{w.stepsNext[0]}</strong></span>
            </div>
            {maker}
          </div>
        </div>
      </div>
    );
  }
  if (scene === "sticky") {
    // Yesterday's page with a sticky note; the note is peeled off and stuck on today's page.
    return (
      <div className="mbq mbq--sticky" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbq-sheet mbq-sheet--yesterday">
            <p className="mbq-sheet__date">{yesterdayLabel}</p>
            <ul className="mbq-list">
              {w.stepsDone.map((label) => <li key={label} data-state="done"><span className="mbq-check">{CHECK}</span><span>{label}</span></li>)}
            </ul>
          </div>
          <div className="mbq-sheet mbq-sheet--today">
            <p className="mbq-sheet__date" data-today>{todayLabel}</p>
            <div className="mbq-note"><strong>{w.stepsNext[0]}</strong></div>
            {maker}
          </div>
        </div>
      </div>
    );
  }
  if (scene === "cursor") {
    // One running note: yesterday's lines, the caret where they stopped, and today typed on after it.
    return (
      <div className="mbq mbq--cursor" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbq-card mbq-card--doc">
            <p className="mbq-doc__date">{yesterdayLabel}</p>
            <p className="mbq-doc__line">{w.stepsDone[0]}</p>
            <p className="mbq-doc__line mbq-doc__line--last">{w.stepsDone[1]}<i className="mbq-caret mbq-caret--yesterday" /></p>
            <p className="mbq-doc__date mbq-doc__date--today">{todayLabel}</p>
            <p className="mbq-doc__line mbq-doc__line--today"><span className="mbq-type">{w.stepsNext[0]}</span><i className="mbq-caret mbq-caret--today" /></p>
            {maker}
          </div>
        </div>
      </div>
    );
  }
  if (scene === "week") {
    // Drifty's own calendar, two days: yesterday's coloured blocks, and today's first block placed at the morning.
    const runs = (brief.dayRuns ?? []).filter((run) => run.to - run.from >= 40);
    const top = 9 * 60, span = 13 * 60, height = 248;
    const y = (minutes: number) => ((minutes - top) / span) * height;
    return (
      <div className="mbq mbq--week" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbq-cal2">
            <div className="mbq-cal2__head"><span>{yesterdayLabel}</span><span data-today>{todayLabel}</span></div>
            <div className="mbq-cal2__grid">
              <div className="mbq-cal2__col">
                {runs.map((run) => <i key={run.from} className={"mbq-block mbm-fill-" + run.category.replace(/_/g, "-")} style={{ top: y(run.from), height: Math.max(8, y(run.to) - y(run.from) - 3) }} />)}
                <span className="mbq-cal2__end" style={{ top: y(runs[runs.length - 1]?.to ?? top) }}><span className="mbq-check">{CHECK}</span></span>
              </div>
              <div className="mbq-cal2__col">
                <span className="mbq-cal2__now" style={{ top: y(9 * 60 + 30) }}><em>{w.now}</em></span>
                <div className="mbq-cal2__first" style={{ top: y(9 * 60 + 40) }}><strong>{w.stepsNext[0]}</strong></div>
              </div>
            </div>
            {maker}
          </div>
        </div>
      </div>
    );
  }
  if (scene === "strip") {
    // Yesterday's day strip runs to where it stopped; after the night, today's strip starts with the first piece of work.
    const runs = brief.dayRuns ?? [];
    const start = runs[0]?.from ?? 0, end = runs[runs.length - 1]?.to ?? 1440;
    const at = (minutes: number) => ((minutes - start) / Math.max(1, end - start)) * 100;
    return (
      <div className="mbq mbq--strip" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbq-card mbq-card--strip">
            <div className="mbq-strip__row">
              <DayTag />
              <div className="mbq-strip__bar">
                {runs.map((run) => <i key={run.from} className={"mbm-fill-" + run.category.replace(/_/g, "-")} style={{ left: at(run.from) + "%", width: at(run.to) - at(run.from) + "%" }} />)}
                <span className="mbq-strip__stop"><span className="mbq-check">{CHECK}</span></span>
              </div>
            </div>
            <p className="mbq-strip__night"><span>{w.night}</span></p>
            <div className="mbq-strip__row">
              <DayTag today />
              <div className="mbq-strip__bar mbq-strip__bar--today">
                <i className="mbq-strip__first" />
              </div>
            </div>
            <div className="mbq-strip__card"><span className="mbq-next">{arrow}</span><strong>{w.stepsNext[0]}</strong></div>
            {maker}
          </div>
        </div>
      </div>
    );
  }
  if (scene === "carry") {
    // A to-do list carried over: yesterday's unfinished line moves down into today.
    return (
      <div className="mbq mbq--carry" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbq-card mbq-card--carry">
            <DayTag />
            <ul className="mbq-list">
              {w.stepsDone.map((label) => <li key={label} data-state="done"><span className="mbq-check">{CHECK}</span><span>{label}</span></li>)}
              <li data-state="left"><span className="mbq-open" /><span>{w.stepsNext[0]}</span></li>
            </ul>
            <i className="mbq-divide" />
            <DayTag today />
            <ul className="mbq-list">
              <li data-state="now" className="mbq-carried"><span className="mbq-next">{arrow}</span><strong>{w.stepsNext[0]}</strong></li>
              <li data-state="later"><span className="mbq-open" /><span>{w.stepsNext[1]}</span></li>
            </ul>
            {maker}
          </div>
        </div>
      </div>
    );
  }
  if (scene === "notebook") {
    // A diary spread: yesterday's page ticked, today's page with what continues it, the ribbon on today.
    const fmt = (iso: string) => new Intl.DateTimeFormat(effectiveLanguage === "ko" ? "ko-KR" : "en-US", { month: "long", day: "numeric", weekday: "short" }).format(new Date(iso + "T12:00:00"));
    return (
      <div className="mbq mbq--notebook" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbq-book">
            <div className="mbq-book__page" data-side="left">
              <p className="mbq-book__date">{fmt(brief.sourceDay)}</p>
              <ul className="mbq-list">
                {w.stepsDone.map((label) => <li key={label} data-state="done"><span className="mbq-check">{CHECK}</span><span>{label}</span></li>)}
              </ul>
            </div>
            <div className="mbq-book__page" data-side="right">
              <p className="mbq-book__date" data-today>{fmt(brief.day)}</p>
              <ul className="mbq-list">
                <li data-state="now"><span className="mbq-next">{arrow}</span><strong>{w.stepsNext[0]}</strong></li>
                <li data-state="later"><span className="mbq-open" /><span>{w.stepsNext[1]}</span></li>
              </ul>
            </div>
            <span className="mbq-book__ribbon" />
            {maker}
          </div>
        </div>
      </div>
    );
  }
  if (scene === "columns") {
    // Two columns, yesterday and today: the unfinished card moves across.
    return (
      <div className="mbq mbq--columns" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbq-board">
            <div className="mbq-col">
              <DayTag />
              {w.stepsDone.map((label) => <div key={label} className="mbq-tile" data-state="done"><span className="mbq-check">{CHECK}</span><span>{label}</span></div>)}
              <div className="mbq-tile mbq-tile--gap" />
            </div>
            <div className="mbq-col">
              <DayTag today />
              <div className="mbq-tile mbq-tile--moved" data-state="now"><span className="mbq-next">{arrow}</span><strong>{w.stepsNext[0]}</strong></div>
              <div className="mbq-tile" data-state="later"><span className="mbq-open" /><span>{w.stepsNext[1]}</span></div>
            </div>
            {maker}
          </div>
        </div>
      </div>
    );
  }
  if (scene === "flip") {
    const locale = effectiveLanguage === "ko" ? "ko-KR" : "en-US";
    const dayNum = (iso: string) => String(Number(iso.slice(8, 10)));
    const month = (iso: string) => new Intl.DateTimeFormat(locale, { month: "long" }).format(new Date(iso + "T12:00:00"));
    const weekday = (iso: string) => new Intl.DateTimeFormat(locale, { weekday: "long" }).format(new Date(iso + "T12:00:00"));
    const page = (iso: string, today: boolean) => (
      <div className="mbq-page" data-today={today || undefined}>
        <p className="mbq-page__head"><span>{month(iso)}</span><span>{weekday(iso)}</span></p>
        <p className="mbq-page__day">{dayNum(iso)}</p>
        {today
          ? <p className="mbq-row"><span className="mbq-next">{arrow}</span><strong>{next?.title}</strong></p>
          : <p className="mbq-row"><span className="mbq-check">{CHECK}</span><span>{done?.title}</span></p>}
      </div>
    );
    return (
      <div className="mbq mbq--flip" data-later={later || undefined} aria-hidden="true">
        <div className="mbp__box">
          <div className="mbq-cal">
            {/* Yesterday's torn page stays on the desk behind today's. */}
            <div className="mbq-cal__torn">{page(brief.sourceDay, false)}</div>
            <span className="mbq-cal__rings"><i /><i /></span>
            <div className="mbq-cal__under">{page(brief.day, true)}</div>
            {later ? null : <div className="mbq-cal__over">{page(brief.sourceDay, false)}</div>}
            {later ? <MakerBadge route={route} providerName={providerName} /> : null}
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className="mbq mbq--steps" data-later={later || undefined} aria-hidden="true">
      <div className="mbp__box">
        <div className="mbq-card mbq-card--steps">
          <ol className="mbq-steps">
            {w.stepsDone.map((label) => <li key={label} data-state="done"><span className="mbq-dot">{CHECK}</span><span>{label}</span></li>)}
            <li className="mbq-steps__divide"><DayTag /><i /><DayTag today /></li>
            {w.stepsNext.map((label, index) => <li key={label} data-state={index === 0 ? "now" : "later"}><span className="mbq-dot" /><span>{label}</span></li>)}
          </ol>
          {later ? <MakerBadge route={route} providerName={providerName} /> : null}
        </div>
      </div>
    </div>
  );
}


/* ---- Gradient scenes (owner review 2026-12-11: reuse the feeling gradient, liquid glass over colour) ----
   Every option has its own light and its own composition. dusk: yesterday on the dusk side, today on the
   dawn side, one line between; recall: one glass window greeting the morning, yesterday and today as two
   tiles; ring: one piece of work as a ring; notify: a morning screen with one note;    two steps climb a fold of light to today's card; stack2: yesterday's page behind, today's in front. */
const GRAD_SCENES = ["dusk", "recall", "stack2", "ring", "notify"] as const;
type GradSceneName = (typeof GRAD_SCENES)[number];

function GradScene({ scene, step, route, providerName }: { readonly scene: GradSceneName; readonly step: 0 | 1; readonly route: IntroRoute; readonly providerName: string }) {
  const w = useWords();
  const { effectiveLanguage } = useLocalization();
  const brief = useSampleBrief();
  const head = useDayHead();
  const later = step === 1;
  const maker = later ? <MakerBadge route={route} providerName={providerName} /> : null;
  const yesterday = dateLabel(brief.sourceDay, effectiveLanguage);
  const today = dateLabel(brief.day, effectiveLanguage);
  const arrow = <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8h8.5M8.5 4.5 12 8l-3.5 3.5" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" /></svg>;
  const done = (
    <ul className="mbq-list">
      {w.stepsDone.map((label) => <li key={label} data-state="done"><span className="mbq-check">{CHECK}</span><span>{label}</span></li>)}
    </ul>
  );
  const first = <p className="mbq-row"><span className="mbq-next">{arrow}</span><strong>{w.stepsNext[0]}</strong></p>;
  const frame = (body: ReactNode) => (
    <div className={"mbv mbv--" + scene} data-later={later || undefined} aria-hidden="true">
      <div className="mbp__box">{body}</div>
    </div>
  );
  if (scene === "dusk") {
    return frame(<>
      <div className="mbv-glass mbv-yesterday"><span className="mbv-date">{yesterday}</span>{done}</div>
      <svg className="mbv-link" viewBox="0 0 480 440"><path pathLength={1} d="M150 218 C 150 262 176 300 220 306" /></svg>
      <div className="mbv-glass mbv-today mbv-today--dusk"><span className="mbv-date" data-today>{today}</span>{first}{maker}</div>
    </>);
  }
  if (scene === "recall") {
    const runs = brief.dayRuns ?? [];
    const start = runs[0]?.from ?? 0, end = runs[runs.length - 1]?.to ?? 1440;
    const at = (minutes: number) => ((minutes - start) / Math.max(1, end - start)) * 100;
    return frame(
      <div className="mbv-glass mbv-window">
        <p className="mbv-hello">{w.goodMorning}</p>
        <p className="mbv-sub">{w.pickUp}</p>
        <div className="mbv-tiles">
          <div className="mbv-tile">
            <span className="mbv-date">{yesterday}</span>
            <div className="mbv-strip">{runs.map((run) => <i key={run.from} className={"mbm-fill-" + run.category.replace(/_/g, "-")} style={{ left: at(run.from) + "%", width: at(run.to) - at(run.from) + "%" }} />)}</div>
            {done}
          </div>
          <div className="mbv-tile mbv-tile--today">
            <span className="mbv-date" data-today>{today}</span>
            {first}
            <ul className="mbq-list"><li data-state="later"><span className="mbq-open" /><span>{w.stepsNext[1]}</span></li></ul>
            {maker}
          </div>
        </div>
      </div>
    );
  }
  if (scene === "ring") {
    // One piece of work as a ring: yesterday's two arcs closed, today's arc lighting up, the last one still ahead.
    const cx = 240, cy = 212, r = 150;
    const at = (deg: number) => { const a = (deg * Math.PI) / 180; return (cx + r * Math.cos(a)).toFixed(1) + " " + (cy + r * Math.sin(a)).toFixed(1); };
    const arc = (from: number, to: number) => "M" + at(from) + " A" + r + " " + r + " 0 0 1 " + at(to);
    const dot = (deg: number) => { const a = (deg * Math.PI) / 180; return { left: cx + r * Math.cos(a), top: cy + r * Math.sin(a) }; };
    return frame(<>
      <svg className="mbv-ring" viewBox="0 0 480 440">
        <path className="mbv-ring__arc" data-state="later" d={arc(184, 266)} />
        <path className="mbv-ring__arc" data-state="done" pathLength={1} d={arc(-86, -4)} />
        <path className="mbv-ring__arc" data-state="done" data-second pathLength={1} d={arc(4, 86)} />
        <path className="mbv-ring__arc" data-state="now" pathLength={1} d={arc(94, 176)} />
      </svg>
      {[-45, 45].map((deg, index) => <span key={deg} className="mbv-ring__check" data-index={index} style={dot(deg)}>{CHECK}</span>)}
      <span className="mbv-ring__tag" style={{ left: 432, top: cy }}><DayTag /></span>
      <span className="mbv-ring__tag mbv-ring__tag--today" style={dot(135)}><DayTag today /></span>
      <div className="mbv-glass mbv-disc">
        <span className="mbv-date" data-today>{today}</span>
        <strong>{w.stepsNext[0]}</strong>
        {maker}
      </div>
    </>);
  }
  if (scene === "notify") {
    // A morning screen: the clock, and one note from Drifty saying where yesterday stopped and what comes next.
    return frame(<>
      <div className="mbv-clock"><span>{head.today}</span><strong>9:00</strong></div>
      <div className="mbv-glass mbv-peek" />
      <div className="mbv-glass mbv-note">
        <img className="mbv-note__icon" src={driftyIcon} alt="" />
        <div className="mbv-note__body">
          <p className="mbv-note__head"><b>Drifty</b>{later ? null : <time>{w.now}</time>}</p>
          <strong>{w.stepsNext[0]}</strong>
          <span>{w.upTo(w.stepsDone[1] ?? "")}</span>
        </div>
        {maker}
      </div>
    </>);
  }
  return frame(<>
    <div className="mbv-glass mbv-back"><span className="mbv-date">{yesterday}</span>{done}</div>
    <div className="mbv-glass mbv-today mbv-today--stack">
      <span className="mbv-date" data-today>{today}</span>
      {first}
      <ul className="mbq-list"><li data-state="later"><span className="mbq-open" /><span>{w.stepsNext[1]}</span></li></ul>
      {maker}
    </div>
  </>);
}
