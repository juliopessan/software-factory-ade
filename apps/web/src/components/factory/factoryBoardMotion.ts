import type { FactoryCard } from "@t3tools/contracts";

import { columnMoves, LINE_COLUMNS } from "./factoryBoard.logic";

/** Above this many moves in one reading, cards are only placed; the notice sums them up. */
const MAX_ANIMATED_MOVES = 12;
const BELT_MS = 1000;
const DIRECT_MS = 600;
const SLIDE_MS = 320;
const BELT_SCALE = 0.3;

interface Box {
  readonly x: number;
  readonly y: number;
  readonly width: number;
}

const transform = (x: number, y: number, scale: number) =>
  `translate(${x}px, ${y}px) scale(${scale})`;

const lineIndex = (column: FactoryCard["column"]) =>
  column === "blocked" ? -1 : LINE_COLUMNS.indexOf(column);

const cardElements = (root: HTMLElement) =>
  Array.from(root.querySelectorAll<HTMLElement>("[data-card]"));

// Centers relative to the board: offsets ignore page scroll, sideways scroll and transforms.
function readBoxes(root: HTMLElement) {
  return new Map(
    cardElements(root).map((element): [string, Box] => [
      element.dataset.card!,
      {
        x: element.offsetLeft + element.offsetWidth / 2,
        y: element.offsetTop + element.offsetHeight / 2,
        width: element.offsetWidth,
      },
    ]),
  );
}

/** Moves the cards of one board between readings. Nothing runs or repaints at rest. */
export function createBoardMotion() {
  let previous: ReadonlyArray<FactoryCard> | null = null;
  let boxes = new Map<string, Box>();
  const running = new Map<string, Animation>();
  const scenery = new Map<Element, Animation>();

  const cancel = () => {
    for (const animation of [...running.values(), ...scenery.values()]) animation.cancel();
    running.clear();
    scenery.clear();
  };

  const decorate = (element: Element, frames: Keyframe[]) => {
    scenery.get(element)?.cancel();
    scenery.set(element, element.animate(frames, { duration: BELT_MS, easing: "ease-in-out" }));
  };

  return {
    cancel,
    measure(root: HTMLElement) {
      boxes = readBoxes(root);
    },
    sync(root: HTMLElement, cards: ReadonlyArray<FactoryCard>, animate: boolean) {
      const before = boxes;
      const moves = new Map(columnMoves(previous ?? [], cards).map((move) => [move.id, move]));
      boxes = readBoxes(root);
      previous = cards;
      if (!animate || moves.size > MAX_ANIMATED_MOVES) {
        cancel();
        return;
      }
      const area = root.querySelector<HTMLElement>("[data-belt-area]")!;
      const belt = area.querySelector<HTMLElement>("[data-belt]")!;
      const beltY = area.offsetTop + belt.offsetTop + belt.offsetHeight / 2;

      for (const element of cardElements(root)) {
        const id = element.dataset.card!;
        const from = before.get(id);
        const to = boxes.get(id)!;
        if (!from || (from.x === to.x && from.y === to.y && from.width === to.width)) continue;
        const move = moves.get(id);
        const current = running.get(id);
        const moving = current !== undefined && current.playState !== "finished";
        if (!moving && moves.size === 0) continue;
        // Read before cancelling: this is where the card is on screen right now.
        const offset = new DOMMatrixReadOnly(moving ? getComputedStyle(element).transform : "none");
        current?.cancel();

        const dx = from.x + offset.e - to.x;
        const dy = from.y + offset.f - to.y;
        const start = transform(dx, dy, (from.width * offset.a) / to.width);
        const fromStage = move ? lineIndex(move.from) : -1;
        const toStage = move ? lineIndex(move.to) : -1;

        if (fromStage < 0 || toStage < 0) {
          running.set(
            id,
            element.animate(
              [
                { transform: start, zIndex: 4 },
                { transform: transform(0, 0, 1), zIndex: 4 },
              ],
              { duration: move || moving ? DIRECT_MS : SLIDE_MS, easing: "ease-in-out" },
            ),
          );
          continue;
        }

        running.set(
          id,
          element.animate(
            [
              { transform: start, zIndex: 5, easing: "ease-in-out" },
              {
                transform: transform(dx, beltY - to.y, BELT_SCALE),
                zIndex: 5,
                offset: 0.3,
                easing: "ease-in-out",
              },
              {
                transform: transform(0, beltY - to.y, BELT_SCALE),
                zIndex: 5,
                offset: 0.7,
                easing: "ease-out",
              },
              { transform: transform(0, 0, 1), zIndex: 5 },
            ],
            { duration: BELT_MS },
          ),
        );
        // Gate n sits between stage n and stage n + 1.
        for (let n = Math.min(fromStage, toStage); n < Math.max(fromStage, toStage); n++) {
          decorate(area.querySelector(`[data-gate="${n}"]`)!, [
            { transform: "none" },
            { transform: "scaleY(0.12)", offset: 0.25 },
            { transform: "scaleY(0.12)", offset: 0.75 },
            { transform: "none" },
          ]);
        }
        decorate(belt, [
          { backgroundPositionX: "0px" },
          { backgroundPositionX: toStage > fromStage ? "192px" : "-192px" },
        ]);
      }
    },
  };
}
