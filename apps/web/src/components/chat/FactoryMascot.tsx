import { useEffect, useRef, useState, useSyncExternalStore, type AnimationEvent } from "react";

import { useMediaQuery } from "~/hooks/useMediaQuery";
import { getDocumentActivity, subscribeDocumentActivity } from "~/lib/documentActivity";
import {
  mascotMoodAt,
  nextMascotMoodChangeAt,
  pokeMascot,
  type MascotFacts,
  type MascotMood,
} from "./factoryMascotMood";

type Gesture = "arrive" | "blink" | "look" | "wave" | "puff" | "tap" | "shiver" | "fume" | "snooze";

const MOOD_GESTURE: Record<MascotMood, Gesture | null> = {
  calm: null,
  attentive: null,
  happy: "puff",
  impatient: null,
  nervous: "shiver",
  irritated: "fume",
  asleep: "snooze",
};
// Their animated parts or motive belong to one mood, so they do not outlive it.
const MOOD_BOUND: readonly Gesture[] = ["tap", "shiver", "fume", "snooze"];
const CALM_EXTRAS = ["look", "wave", "puff"] as const;
const TYPING_EVENTS = ["input", "keydown", "paste"];
const PRESENCE_EVENTS = ["keydown", "wheel", "pointermove"];

const EYES: Record<MascotMood, string> = {
  calm: "M5 7h1v2h-1zM10 7h1v2h-1z",
  attentive: "M5 8h1v2h-1zM10 8h1v2h-1z",
  happy: "M4 8h1v1h-1zM5 7h1v1h-1zM6 8h1v1h-1zM9 8h1v1h-1zM10 7h1v1h-1zM11 8h1v1h-1zM7 10h2v1h-2z",
  impatient: "M5 7h2v1h-2zM10 7h2v1h-2zM6 8h1v1h-1zM11 8h1v1h-1zM7 10h2v1h-2z",
  nervous: "M5 7h1v1h-1zM10 7h1v1h-1zM6 10h1v1h-1zM7 9h1v1h-1zM8 10h1v1h-1zM9 9h1v1h-1z",
  irritated:
    "M4 6h1v1h-1zM5 7h1v2h-1zM11 6h1v1h-1zM10 7h1v2h-1zM7 9h2v1h-2zM6 10h1v1h-1zM9 10h1v1h-1z",
  asleep: "M4 8h3v1h-3zM9 8h3v1h-3z",
};

type FactsChange = (facts: MascotFacts, now: number) => MascotFacts;

const isPageVisible = () => getDocumentActivity().visible;

export function FactoryMascot({ connectionLost }: { readonly connectionLost: boolean }) {
  const [gesture, setGesture] = useState<Gesture | null>("arrive");
  const [mood, setMood] = useState<MascotMood>("calm");
  const [enteredMood, setEnteredMood] = useState<MascotMood>("calm");
  const svgRef = useRef<SVGSVGElement>(null);
  const factsRef = useRef<MascotFacts | null>(null);
  const moodRef = useRef<MascotMood>("calm");
  const wasHiddenRef = useRef(false);
  const applyRef = useRef<((change: FactsChange) => void) | null>(null);
  const idleStartedRef = useRef<number | null>(null);
  const calmCountRef = useRef(0);
  const impatientCountRef = useRef(0);
  const reducedMotion = useMediaQuery("(prefers-reduced-motion: reduce)");
  const visible = useSyncExternalStore(subscribeDocumentActivity, isPageVisible, isPageVisible);

  if (mood !== enteredMood) {
    setEnteredMood(mood);
    const interrupts = mood === "irritated" || mood === "nervous" || mood === "happy";
    if (gesture === null || interrupts || MOOD_BOUND.includes(gesture)) {
      setGesture(MOOD_GESTURE[mood]);
    }
  }
  // No animation runs under reduced motion, so no animationend would ever clear it.
  // A hidden page drops the gesture too, except the entrance, which still has to be seen.
  if (gesture !== null && (reducedMotion || (!visible && gesture !== "arrive"))) setGesture(null);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- composer events and one timer drive the mood
  useEffect(() => {
    const now = Date.now();
    const known = factsRef.current ?? {
      lastActivityAt: now,
      lastTypedAt: null,
      happyUntil: 0,
      irritatedUntil: 0,
      pokes: [],
      disconnectedSince: null,
    };
    factsRef.current = {
      ...known,
      disconnectedSince: connectionLost ? (known.disconnectedSince ?? now) : null,
    };
    if (!visible) {
      wasHiddenRef.current = true;
      return;
    }
    // Time spent hidden never counts as waiting.
    if (wasHiddenRef.current) {
      wasHiddenRef.current = false;
      factsRef.current = { ...factsRef.current, lastActivityAt: now };
    }

    let timer: ReturnType<typeof setTimeout> | undefined;
    let armedAt = Number.POSITIVE_INFINITY;
    const arm = (at: number) => {
      clearTimeout(timer);
      armedAt = at;
      timer = setTimeout(
        () => {
          armedAt = Number.POSITIVE_INFINITY;
          evaluate();
        },
        Math.max(0, at - Date.now()),
      );
    };
    const evaluate = () => {
      const time = Date.now();
      const facts = factsRef.current!;
      const nextMood = mascotMoodAt(facts, time);
      if (nextMood !== moodRef.current) {
        moodRef.current = nextMood;
        setMood(nextMood);
      }
      // A later instant keeps the running timer, so typing never recreates it.
      const at = nextMascotMoodChangeAt(facts, time);
      if (at !== null && at < armedAt) arm(at);
    };
    const apply = (change: FactsChange) => {
      const time = Date.now();
      factsRef.current = change({ ...factsRef.current!, lastActivityAt: time }, time);
      evaluate();
    };
    const handlePointerDown = () => apply((facts) => facts);
    // Only that something happened counts; the event itself is never read.
    const handlePresence = () => {
      if (moodRef.current === "impatient" || moodRef.current === "asleep") handlePointerDown();
      else factsRef.current = { ...factsRef.current!, lastActivityAt: Date.now() };
    };
    const passiveCapture = { capture: true, passive: true };
    const handleTyping = (event: Event) => {
      const { target } = event;
      if (target instanceof Element && target.closest('[data-testid="composer-editor"]')) {
        apply((facts, time) => ({ ...facts, lastTypedAt: time }));
      }
    };
    const composer = svgRef.current?.closest('[data-chat-composer-stack="true"]');

    applyRef.current = apply;
    document.addEventListener("pointerdown", handlePointerDown, true);
    for (const type of PRESENCE_EVENTS) {
      document.addEventListener(type, handlePresence, passiveCapture);
    }
    for (const type of TYPING_EVENTS) composer?.addEventListener(type, handleTyping, true);
    arm(now);
    return () => {
      clearTimeout(timer);
      applyRef.current = null;
      document.removeEventListener("pointerdown", handlePointerDown, true);
      for (const type of PRESENCE_EVENTS) {
        document.removeEventListener(type, handlePresence, passiveCapture);
      }
      for (const type of TYPING_EVENTS) composer?.removeEventListener(type, handleTyping, true);
    };
  }, [connectionLost, visible]);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- a timer starts the next idle gesture
  useEffect(() => {
    // The next gesture counts from the return to the page.
    if (!visible) idleStartedRef.current = null;
    if (gesture !== null || reducedMotion || !visible) return;
    if (mood === "happy" || mood === "irritated") return;
    // Counted from the last start, so mood changes cannot keep postponing the blink.
    const startedAt = idleStartedRef.current ?? Date.now();
    idleStartedRef.current = startedAt;
    const timer = setTimeout(
      () => {
        idleStartedRef.current = Date.now();
        if (mood === "nervous") setGesture("shiver");
        else if (mood === "asleep") setGesture("snooze");
        else if (mood === "attentive") setGesture("blink");
        else if (mood === "impatient") {
          // Read, then add: a postfix ++ on ref.current yields the new value under React Compiler.
          const count = impatientCountRef.current;
          impatientCountRef.current = count + 1;
          setGesture(count % 2 === 0 ? "tap" : "blink");
        } else {
          const count = calmCountRef.current;
          calmCountRef.current = count + 1;
          setGesture(
            count % 4 === 3 ? CALM_EXTRAS[Math.floor(count / 4) % CALM_EXTRAS.length]! : "blink",
          );
        }
      },
      Math.max(0, startedAt + 3000 + Math.random() * 3000 - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [gesture, mood, reducedMotion, visible]);

  // A gesture can run several animations; it ends with the last one.
  const handleAnimationEnd = (event: AnimationEvent<SVGSVGElement>) => {
    const animations = event.currentTarget.getAnimations({ subtree: true });
    if (animations.every((animation) => animation.playState === "finished")) setGesture(null);
  };

  const irritated = mood === "irritated";
  const bodyFill = irritated ? "var(--color-mascot-body-hot)" : "var(--color-mascot-body)";
  const shadeFill = irritated ? "var(--color-mascot-shade-hot)" : "var(--color-mascot-shade)";

  return (
    <svg
      ref={svgRef}
      aria-hidden="true"
      className="block h-[90px] w-24 overflow-visible **:[transform-box:fill-box]"
      viewBox="0 0 16 15"
      shapeRendering="crispEdges"
      data-mood={mood}
      data-gesture={visible ? (gesture ?? undefined) : undefined}
      onAnimationEnd={handleAnimationEnd}
      onPointerEnter={() =>
        applyRef.current?.((facts, now) => ({ ...facts, happyUntil: now + 2500 }))
      }
      onPointerDown={() => applyRef.current?.(pokeMascot)}
      // Poking must not take the focus away from the message field.
      onMouseDown={(event) => event.preventDefault()}
    >
      <g fill="var(--color-mascot-smoke)">
        <rect className="mascot-puff opacity-0 [--n:0]" x="3" y="0" width="1" height="1" />
        <rect className="mascot-puff opacity-0 [--n:1]" x="3" y="0" width="1" height="1" />
        <rect className="mascot-puff opacity-0 [--n:2]" x="3" y="0" width="1" height="1" />
      </g>
      <g className="mascot-body origin-bottom">
        <path fill="var(--color-mascot-chimney)" d="M3 1h2v4H3z" />
        <path fill="var(--color-mascot-smoke)" d="M3 1h2v1H3z" />
        <path fill={shadeFill} d="M6 2h1v1h1v1h1v1H6zM10 2h1v1h1v1h1v1h-3z" />
        <path fill={bodyFill} d="M2 5h12v8H2z" />
        <path fill={shadeFill} d="M2 12h12v1H2z" />
        <path fill={bodyFill} d="M0 8h2v2H0z" />
        <path className="mascot-arm origin-bottom-left" fill={bodyFill} d="M14 8h2v2h-2z" />
        <path fill="var(--color-mascot-boot)" d="M3 13h3v1H3z" />
        <path className="mascot-foot" fill="var(--color-mascot-boot)" d="M10 13h3v1h-3z" />
        <path fill="var(--color-mascot-visor)" d="M3 6h10v5H3z" />
        <path className="mascot-eyes origin-center" fill="var(--color-mascot-eye)" d={EYES[mood]} />
        {mood === "nervous" ? (
          <path fill="var(--color-mascot-sweat)" d="M14 4h1v2h-1zM1 5h1v1H1z" />
        ) : null}
      </g>
      {mood === "asleep" ? (
        <path
          className="mascot-zz"
          fill="var(--color-mascot-smoke)"
          d="M14 0h2v1h-2zM15 1h1v1h-1zM14 2h1v1h-1zM14 3h2v1h-2z"
        />
      ) : null}
    </svg>
  );
}
