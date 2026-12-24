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

  it("grows impatient, falls asleep and wakes on any interaction", async () => {
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(composer(), { router: false });
    const svg = mascot(screen);

    await advance(45_000);
    expect(svg.dataset.mood).toBe("impatient");
    await advance(75_000);
    expect(svg.dataset.mood).toBe("asleep");
    await dispatch(document.body, new PointerEvent("pointerdown", { bubbles: true }));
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
