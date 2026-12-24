import { describe, expect, it, vi } from "vite-plus/test";

import "~/index.css";
import { act, fakeTimers, render, type Screen } from "../../../test/render";
import { FactoryMascot } from "./FactoryMascot";

const LONGEST_IDLE_MS = 6_000;

function mascot(screen: Screen) {
  const svg = screen.container.querySelector("svg");
  if (!svg) throw new Error("mascot not rendered");
  return svg;
}

function editor(screen: Screen) {
  const field = screen.container.querySelector<HTMLElement>('[data-testid="composer-editor"]');
  if (!field) throw new Error("editor not rendered");
  return field;
}

const composer = (connectionLost = false) => (
  <div data-chat-composer-stack="true">
    <FactoryMascot connectionLost={connectionLost} />
    <div data-testid="composer-editor" contentEditable suppressContentEditableWarning />
  </div>
);

// Ends the running CSS animations and resolves after React has handled animationend.
async function finishGesture(svg: SVGSVGElement) {
  // The entrance may already be over on a slow machine, leaving nothing to finish.
  for (const animation of svg.getAnimations({ subtree: true })) animation.finish();
  await vi.waitFor(() => expect(svg.dataset.gesture).toBeUndefined());
  // Lets React run the effect that arms the next idle timer.
  await act(async () => {});
}

const advance = (ms: number) => act(() => void vi.advanceTimersByTime(ms));
const advanceIdle = () => advance(LONGEST_IDLE_MS);
const fakeNow = () => vi.getMockedSystemTime()!.getTime();
const dispatch = (target: EventTarget, event: Event) => act(() => void target.dispatchEvent(event));

describe("FactoryMascot", () => {
  it("rests without animation after the entrance, then starts a gesture", async () => {
    // Installed before the mount so the first idle timer can never be a real one.
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(<FactoryMascot connectionLost={false} />, { router: false });
    const svg = mascot(screen);

    await finishGesture(svg);
    expect(svg.dataset.gesture).toBeUndefined();
    expect(svg.getAnimations({ subtree: true })).toHaveLength(0);

    await advanceIdle();
    expect(svg.dataset.gesture).toBe("blink");
  });

  it("holds the entrance and every gesture while the page is hidden", async () => {
    let visibility: DocumentVisibilityState = "hidden";
    using _visibility = vi
      .spyOn(document, "visibilityState", "get")
      .mockImplementation(() => visibility);
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(<FactoryMascot connectionLost={false} />, { router: false });
    const svg = mascot(screen);
    expect(svg.dataset.gesture).toBeUndefined();
    expect(svg.getAnimations({ subtree: true })).toHaveLength(0);

    await advance(200_000);
    expect(svg.dataset.mood).toBe("calm");
    expect(svg.dataset.gesture).toBeUndefined();
    expect(svg.getAnimations({ subtree: true })).toHaveLength(0);

    visibility = "visible";
    await dispatch(document, new Event("visibilitychange"));
    expect(svg.dataset.gesture).toBe("arrive");
    expect(svg.getAnimations({ subtree: true }).length).toBeGreaterThan(0);

    await finishGesture(svg);
    await advanceIdle();
    expect(svg.dataset.mood).toBe("calm");
    expect(svg.dataset.gesture).toBe("blink");

    // Left in the middle of a gesture, the next one counts from the return.
    visibility = "hidden";
    await dispatch(document, new Event("visibilitychange"));
    await advance(200_000);
    visibility = "visible";
    await dispatch(document, new Event("visibilitychange"));
    expect(svg.dataset.gesture).toBeUndefined();
    await advance(2_999);
    expect(svg.dataset.gesture).toBeUndefined();
    await advance(LONGEST_IDLE_MS - 2_999);
    expect(svg.dataset.gesture).toBe("blink");
  });

  it("changes expression without movement under reduced motion", async () => {
    const reducedMotion = Object.assign(new EventTarget(), { matches: false });
    using _media = vi
      .spyOn(window, "matchMedia")
      .mockReturnValue(reducedMotion as unknown as MediaQueryList);
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(<FactoryMascot connectionLost={false} />, { router: false });
    const svg = mascot(screen);

    reducedMotion.matches = true;
    await dispatch(reducedMotion, new Event("change"));
    await advance(45_000);
    expect(svg.dataset.mood).toBe("impatient");
    expect(svg.dataset.gesture).toBeUndefined();
  });

  it("pays attention while the message is typed", async () => {
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(composer(), { router: false });
    const svg = mascot(screen);

    await dispatch(editor(screen), new InputEvent("input", { bubbles: true }));
    expect(svg.dataset.mood).toBe("attentive");
    await advance(2_500);
    expect(svg.dataset.mood).toBe("calm");
  });

  it("gets irritated by repeated pokes without taking the focus, then calms down", async () => {
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(composer(), { router: false });
    const svg = mascot(screen);
    editor(screen).focus();

    for (let poke = 0; poke < 4; poke += 1) {
      await dispatch(svg, new PointerEvent("pointerdown", { bubbles: true }));
      const press = new MouseEvent("mousedown", { bubbles: true, cancelable: true });
      await dispatch(svg, press);
      expect(press.defaultPrevented).toBe(true);
    }
    expect(svg.dataset.mood).toBe("irritated");
    expect(svg.dataset.gesture).toBe("fume");
    expect(document.activeElement).toBe(editor(screen));

    await advance(6_000);
    expect(svg.dataset.mood).toBe("calm");
  });

  it("blinks at most every six seconds while calm, whatever the gesture", async () => {
    using _random = vi.spyOn(Math, "random").mockReturnValue(0.999_999);
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(composer(), { router: false });
    const svg = mascot(screen);
    const eyes = svg.querySelector(".mascot-eyes")!;
    await finishGesture(svg);

    const gestures = new Set<string | undefined>();
    let previousStart = fakeNow();
    // Twelve gestures reach each of look, wave and puff.
    for (let count = 0; count < 12; count += 1) {
      await dispatch(document.body, new PointerEvent("pointermove", { bubbles: true }));
      // Up to six seconds after the previous start, not after the previous end.
      await advance(previousStart + LONGEST_IDLE_MS - fakeNow());
      expect(svg.dataset.mood).toBe("calm");
      expect(getComputedStyle(eyes).animationName).toMatch(/^mascot-(blink|look)$/);
      previousStart = fakeNow();
      gestures.add(svg.dataset.gesture);
      await finishGesture(svg);
    }
    expect(gestures).toEqual(new Set(["blink", "look", "wave", "puff"]));
  });

  it("blinks at most every six seconds while impatient, also while tapping", async () => {
    using _random = vi.spyOn(Math, "random").mockReturnValue(0.999_999);
    using _timers = fakeTimers();
    const mountedAt = fakeNow();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(composer(), { router: false });
    const svg = mascot(screen);
    const eyes = svg.querySelector(".mascot-eyes")!;
    await finishGesture(svg);

    // A calm blink one second before the mood turns.
    await advance(mountedAt + 44_000 - fakeNow());
    await finishGesture(svg);
    await advance(1);
    let previousStart = fakeNow();
    await finishGesture(svg);
    await advance(mountedAt + 45_000 - fakeNow());
    expect(svg.dataset.mood).toBe("impatient");
    // Entering the mood does not blink right after the previous blink.
    expect(svg.dataset.gesture).toBeUndefined();

    const gestures: (string | undefined)[] = [];
    for (let count = 0; count < 4; count += 1) {
      await advance(previousStart + LONGEST_IDLE_MS - fakeNow());
      expect(svg.dataset.mood).toBe("impatient");
      expect(getComputedStyle(eyes).animationName).toBe("mascot-blink");
      previousStart = fakeNow();
      gestures.push(svg.dataset.gesture);
      await finishGesture(svg);
    }
    expect(gestures).toEqual(["tap", "blink", "tap", "blink"]);
  });

  it("is happy under the pointer, then calms down", async () => {
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(composer(), { router: false });
    const svg = mascot(screen);

    // React derives onPointerEnter from pointerover.
    await dispatch(svg, new PointerEvent("pointerover", { bubbles: true }));
    expect(svg.dataset.mood).toBe("happy");
    expect(svg.dataset.gesture).toBe("puff");
    await advance(2_500);
    expect(svg.dataset.mood).toBe("calm");
  });

  it.each([
    ["pointerdown", () => new PointerEvent("pointerdown", { bubbles: true })],
    ["keydown", () => new KeyboardEvent("keydown", { bubbles: true })],
    ["wheel", () => new WheelEvent("wheel", { bubbles: true })],
    ["pointermove", () => new PointerEvent("pointermove", { bubbles: true })],
  ])("grows impatient, falls asleep and wakes on %s", async (_type, interaction) => {
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(composer(), { router: false });
    const svg = mascot(screen);

    await advance(45_000);
    expect(svg.dataset.mood).toBe("impatient");
    await advance(75_000);
    expect(svg.dataset.mood).toBe("asleep");
    await dispatch(document.body, interaction());
    expect(svg.dataset.mood).toBe("calm");
  });

  it("is nervous while the connection is lost", async () => {
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(composer(), { router: false });
    const svg = mascot(screen);

    await screen.rerender(composer(true));
    await advance(1_500);
    expect(svg.dataset.mood).toBe("nervous");
    await screen.rerender(composer());
    await advance(1);
    expect(svg.dataset.mood).toBe("calm");
  });
});
