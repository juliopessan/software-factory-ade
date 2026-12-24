import { useEffect, useRef, useState, useSyncExternalStore, type AnimationEvent } from "react";

import { useMediaQuery } from "~/hooks/useMediaQuery";
import { getDocumentActivity, subscribeDocumentActivity } from "~/lib/documentActivity";

const IDLE_GESTURES = ["blink", "look", "wave", "blink", "puff"] as const;

type Gesture = "arrive" | (typeof IDLE_GESTURES)[number];

const isPageVisible = () => getDocumentActivity().visible;

export function FactoryMascot() {
  const [gesture, setGesture] = useState<Gesture | null>("arrive");
  const idleCountRef = useRef(0);
  const reducedMotion = useMediaQuery("(prefers-reduced-motion: reduce)");
  const visible = useSyncExternalStore(subscribeDocumentActivity, isPageVisible, isPageVisible);

  // No animation runs under reduced motion, so no animationend would ever clear it.
  if (reducedMotion && gesture !== null) setGesture(null);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- a timer starts the next idle gesture
  useEffect(() => {
    if (gesture !== null || reducedMotion || !visible) return;
    const timer = setTimeout(
      () => {
        setGesture(IDLE_GESTURES[idleCountRef.current % IDLE_GESTURES.length]!);
        idleCountRef.current += 1;
      },
      5000 + Math.random() * 4000,
    );
    return () => clearTimeout(timer);
  }, [gesture, reducedMotion, visible]);

  // A gesture can run several animations; it ends with the last one.
  const handleAnimationEnd = (event: AnimationEvent<SVGSVGElement>) => {
    const animations = event.currentTarget.getAnimations({ subtree: true });
    if (animations.every((animation) => animation.playState === "finished")) setGesture(null);
  };

  return (
    <svg
      aria-hidden="true"
      className="block h-[90px] w-24 overflow-visible **:[transform-box:fill-box]"
      viewBox="0 0 16 15"
      shapeRendering="crispEdges"
      data-gesture={visible ? (gesture ?? undefined) : undefined}
      onAnimationEnd={handleAnimationEnd}
      onPointerEnter={() => {
        if (gesture === null && !reducedMotion && visible) setGesture("puff");
      }}
    >
      <g fill="var(--color-mascot-smoke)">
        <rect className="mascot-puff opacity-0 [--n:0]" x="3" y="0" width="1" height="1" />
        <rect className="mascot-puff opacity-0 [--n:1]" x="3" y="0" width="1" height="1" />
        <rect className="mascot-puff opacity-0 [--n:2]" x="3" y="0" width="1" height="1" />
      </g>
      <g className="mascot-body origin-bottom">
        <path fill="var(--color-mascot-chimney)" d="M3 1h2v4H3z" />
        <path fill="var(--color-mascot-smoke)" d="M3 1h2v1H3z" />
        <path fill="var(--color-mascot-shade)" d="M6 2h1v1h1v1h1v1H6zM10 2h1v1h1v1h1v1h-3z" />
        <path fill="var(--color-mascot-body)" d="M2 5h12v8H2z" />
        <path fill="var(--color-mascot-shade)" d="M2 12h12v1H2z" />
        <path fill="var(--color-mascot-body)" d="M0 8h2v2H0z" />
        <path
          className="mascot-arm origin-bottom-left"
          fill="var(--color-mascot-body)"
          d="M14 8h2v2h-2z"
        />
        <path fill="var(--color-mascot-boot)" d="M3 13h3v1H3zM10 13h3v1h-3z" />
        <path fill="var(--color-mascot-visor)" d="M4 6h8v4H4z" />
        <path
          className="mascot-eyes origin-center"
          fill="var(--color-mascot-eye)"
          d="M6 7h1v2H6zM9 7h1v2H9z"
        />
      </g>
    </svg>
  );
}
