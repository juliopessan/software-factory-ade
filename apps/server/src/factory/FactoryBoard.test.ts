import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import { type FactoryBoard as Board, type Project, ProjectId } from "@t3tools/contracts";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import * as ProjectService from "../project/ProjectService.ts";
import * as FactoryBoard from "./FactoryBoard.ts";

const PROJECT_ID = ProjectId.make("project-1");

const encodeJson = Schema.encodeSync(Schema.fromJsonString(Schema.Unknown));

const card = (id: string, extra: Record<string, unknown> = {}) =>
  encodeJson({ id, title: `Card ${id}`, column: "backlog", ...extra });

const withBoard = <A, E, R>(
  body: (root: string) => Effect.Effect<A, E, R | FactoryBoard.FactoryBoard>,
) =>
  Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const root = yield* fs.makeTempDirectoryScoped({ prefix: "factory-board-" });
    const projects = Layer.mock(ProjectService.ProjectService)({
      getById: (projectId) =>
        Effect.succeed(
          projectId === PROJECT_ID
            ? Option.some({ workspaceRoot: root } as Project)
            : Option.none(),
        ),
    });
    return yield* body(root).pipe(Effect.provide(FactoryBoard.layer.pipe(Layer.provide(projects))));
  }).pipe(Effect.scoped, Effect.provide(NodeServices.layer));

const writeCards = Effect.fn("test.writeCards")(function* (
  root: string,
  files: Record<string, string>,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const directory = path.join(root, "factory", "cards");
  yield* fs.makeDirectory(directory, { recursive: true });
  for (const [name, contents] of Object.entries(files)) {
    yield* fs.writeFileString(path.join(directory, name), contents);
  }
  return directory;
});

const currentBoard = Effect.gen(function* () {
  const service = yield* FactoryBoard.FactoryBoard;
  return Option.getOrThrow(yield* Stream.runHead(service.stream(PROJECT_ID)));
});

const ready = (board: Board) => {
  if (board.state !== "ready") throw new Error(`expected a ready board, got ${board.state}`);
  return board;
};

const watchBoard = Effect.gen(function* () {
  const service = yield* FactoryBoard.FactoryBoard;
  const seen = yield* Queue.unbounded<Board>();
  yield* Stream.runForEach(service.stream(PROJECT_ID), (board) => Queue.offer(seen, board)).pipe(
    Effect.forkScoped,
  );
  return seen;
});

it.effect("translates the card file into the board shape", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      yield* writeCards(root, {
        "FF-002.json": card("FF-002", { column: "done" }),
        "FF-001.json": card("FF-001", {
          column: "blocked",
          request: "do it",
          criteria: ["works"],
          slices: [{ owner: "backend", paths: ["a"] }],
          gates: { implementation: "approved", merge: "suspended", release: "pending" },
          followups: [
            { text: "first", status: "done" },
            { text: "second", status: "open" },
          ],
          attempts: 2,
          blocked_reason: "why",
          outcome: null,
          created: "2026-01-01T00:00:00+00:00",
          issues: [],
        }),
        "notes.txt": "ignored",
      });
      const board = ready(yield* currentBoard);
      assert.deepEqual(
        board.cards.map((entry) => [entry.id, entry.column]),
        [
          ["FF-001", "blocked"],
          ["FF-002", "done"],
        ],
      );
      assert.deepEqual(board.cards[0], {
        id: "FF-001",
        title: "Card FF-001",
        request: "do it",
        criteria: ["works"],
        column: "blocked",
        slices: [{ owner: "backend", paths: ["a"] }],
        gates: { implementation: "approved", merge: "suspended", release: "pending" },
        evidence: [],
        deliveries: [],
        followups: [
          { n: 1, text: "first", status: "done" },
          { n: 2, text: "second", status: "open" },
        ],
        attempts: 2,
        blockedReason: "why",
        outcome: null,
        createdAt: "2026-01-01T00:00:00+00:00",
      });
      assert.deepEqual(board.unreadable, []);
    }),
  ),
);

it.effect("reports a bad card without losing the others", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const directory = yield* writeCards(root, {
        "a.json": "{ not json",
        "b.json": card("FF-002", { column: "shipped" }),
        "c.json": card("FF-003"),
        "d.json": " ".repeat(1024 * 1024 + 1),
      });
      yield* fs.makeDirectory(path.join(directory, "e.json"));
      const board = ready(yield* currentBoard);
      assert.deepEqual(
        board.cards.map((entry) => entry.id),
        ["FF-003"],
      );
      assert.deepEqual(board.unreadable, [
        { fileName: "a.json", reason: "invalid-json" },
        { fileName: "b.json", reason: "invalid-card" },
        { fileName: "d.json", reason: "not-allowed" },
        { fileName: "e.json", reason: "not-allowed" },
      ]);
    }),
  ),
);

it.effect("refuses symlinked card files and folders", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const outside = path.join(root, "outside");
      yield* fs.makeDirectory(outside);
      yield* fs.writeFileString(path.join(outside, "x.json"), card("FF-009"));
      const directory = yield* writeCards(root, {});
      yield* fs.symlink(path.join(outside, "x.json"), path.join(directory, "x.json"));
      assert.deepEqual(ready(yield* currentBoard), {
        state: "ready",
        cards: [],
        unreadable: [{ fileName: "x.json", reason: "not-allowed" }],
      });

      yield* fs.remove(directory, { recursive: true });
      yield* fs.symlink(outside, directory);
      const error = yield* Effect.flip(currentBoard);
      assert.equal(error.reason, "path-refused");
    }),
  ),
);

it.effect("does not create a missing folder", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      assert.deepEqual(yield* currentBoard, { state: "absent" });
      assert.deepEqual(yield* fs.readDirectory(root), []);
    }),
  ),
);

it.effect("marks passes that no longer prove the current code", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const entry = (check: string, by: string, status = "PASS") => ({ check, by, status });
      yield* writeCards(root, {
        "FF-001.json": card("FF-001", {
          evidence_since: 4,
          qa_since: 7,
          delivery_since: 1,
          evidence: [
            entry("lint", "builder"),
            entry("open-pr", "integrations"),
            entry("Product Tests", "integrations"),
            entry("lint", "builder", "FAIL"),
            entry("review", "qa"),
            entry("build", "builder"),
            entry("product-tests", "chief-of-staff"),
            entry("review", "qa"),
          ],
          delivery: [
            { kind: "pr", url: "https://example.test/1", ts: "t1" },
            { kind: "pr", url: "https://example.test/2", ts: "t2" },
          ],
        }),
      });
      const [only] = ready(yield* currentBoard).cards;
      assert.deepEqual(
        only?.evidence.map((evidence) => evidence.stale),
        [true, false, true, false, true, false, true, false],
      );
      assert.equal(only?.evidence[0]?.status, "PASS");
      assert.deepEqual(
        only?.deliveries.map((delivery) => delivery.current),
        [false, true],
      );
    }),
  ),
);

it.effect("fails for an unknown project", () =>
  withBoard(() =>
    Effect.gen(function* () {
      const service = yield* FactoryBoard.FactoryBoard;
      const error = yield* Effect.flip(Stream.runHead(service.stream(ProjectId.make("missing"))));
      assert.equal(error.reason, "project-not-found");
    }),
  ),
);

// Live: the watcher and its debounce run on real time.
it.live("emits again when the folder appears and when a card changes", () =>
  withBoard((root) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const seen = yield* watchBoard;
      assert.deepEqual(yield* Queue.take(seen), { state: "absent" });

      const directory = yield* writeCards(root, {});
      assert.equal(ready(yield* Queue.take(seen)).cards.length, 0);

      const file = path.join(directory, "FF-001.json");
      yield* fs.writeFileString(`${file}.tmp`, card("FF-001"));
      yield* fs.rename(`${file}.tmp`, file);
      assert.equal(ready(yield* Queue.take(seen)).cards[0]?.column, "backlog");

      yield* fs.writeFileString(file, card("FF-001", { column: "build" }));
      assert.equal(ready(yield* Queue.take(seen)).cards[0]?.column, "build");
    }),
  ),
);
