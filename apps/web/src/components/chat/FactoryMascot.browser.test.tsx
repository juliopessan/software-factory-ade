import { describe, expect, it, vi } from "vite-plus/test";

import "~/index.css";
import { act, fakeTimers, render, type Screen } from "../../../test/render";
import { FactoryMascot } from "./FactoryMascot";

const LONGEST_IDLE_MS = 9_000;

function mascot(screen: Screen) {
  const svg = screen.container.querySelector("svg");
  if (!svg) throw new Error("mascot not rendered");
  return svg;
}

// Ends the running CSS animations and resolves after React has handled animationend.
async function finishGesture(svg: SVGSVGElement) {
  // The entrance may already be over on a slow machine, leaving nothing to finish.
  for (const animation of svg.getAnimations({ subtree: true })) animation.finish();
  await vi.waitFor(() => expect(svg.dataset.gesture).toBeUndefined());
  // Lets React run the effect that arms the next idle timer.
  await act(async () => {});
}

const advanceIdle = () => act(() => void vi.advanceTimersByTime(LONGEST_IDLE_MS));

describe("FactoryMascot", () => {
  it("rests without animation after the entrance, then starts a gesture", async () => {
    // Installed before the mount so the first idle timer can never be a real one.
    using _timers = fakeTimers();
    // No router: the mascot has no links or navigation hooks.
    await using screen = await render(<FactoryMascot />, { router: false });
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
    await using screen = await render(<FactoryMascot />, { router: false });
    const svg = mascot(screen);
    expect(svg.dataset.gesture).toBeUndefined();
    expect(svg.getAnimations({ subtree: true })).toHaveLength(0);

    await advanceIdle();
    expect(svg.dataset.gesture).toBeUndefined();
    expect(svg.getAnimations({ subtree: true })).toHaveLength(0);

    visibility = "visible";
    await act(() => void document.dispatchEvent(new Event("visibilitychange")));
    expect(svg.dataset.gesture).toBe("arrive");
    expect(svg.getAnimations({ subtree: true }).length).toBeGreaterThan(0);

    await finishGesture(svg);
    await advanceIdle();
    expect(svg.dataset.gesture).toBe("blink");
  });

  it("drops the running gesture and stays still under reduced motion", async () => {
    const reducedMotion = Object.assign(new EventTarget(), { matches: false });
    using _media = vi
      .spyOn(window, "matchMedia")
      .mockReturnValue(reducedMotion as unknown as MediaQueryList);
    await using screen = await render(<FactoryMascot />);
    using _timers = fakeTimers();
    const svg = mascot(screen);

    reducedMotion.matches = true;
    await act(() => void reducedMotion.dispatchEvent(new Event("change")));
    await advanceIdle();
    expect(svg.dataset.gesture).toBeUndefined();
  });
});
