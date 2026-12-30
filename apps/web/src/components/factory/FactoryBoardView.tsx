import type { FactoryCard } from "@t3tools/contracts";
import { useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";

import { useCopyToClipboard } from "../../hooks/useCopyToClipboard";
import { useMediaQuery } from "../../hooks/useMediaQuery";
import { useNowMinute } from "../../hooks/useNowMinute";
import { getDocumentActivity, subscribeDocumentActivity } from "../../lib/documentActivity";
import { observeResize } from "../../lib/observeResize";
import { FactoryMascot } from "../chat/FactoryMascot";
import { Button } from "../ui/button";
import {
  type AttentionItem,
  budgetLabel,
  buildAttention,
  columnMoves,
  type FactoryReadyBoard,
  formatAge,
  LINE_COLUMNS,
  movesNotice,
} from "./factoryBoard.logic";
import { COLUMN_LABELS, GateBadges } from "./factoryBadges";
import { createBoardMotion } from "./factoryBoardMotion";
import { FactoryCardDetail } from "./FactoryCardDetail";

export function FactoryBoardView({
  board,
  offline = false,
}: {
  board: FactoryReadyBoard;
  offline?: boolean;
}) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const now = Date.parse(`${useNowMinute()}:00Z`);
  const attention = buildAttention(board);
  const selected = board.cards.find((card) => card.id === selectedId) ?? null;
  // Forget a card that left the board, so the detail does not reopen by itself when it returns.
  if (selectedId !== null && selected === null) setSelectedId(null);

  return (
    <>
      {board.omitted > 0 ? (
        <p role="status" className="rounded-lg border p-3 text-sm">
          {board.omitted === 1
            ? "1 arquivo de card ficou"
            : `${board.omitted} arquivos de card ficaram`}{" "}
          fora da leitura por causa do limite. O quadro e a lista podem estar incompletos.
        </p>
      ) : null}
      <section aria-labelledby="factory-attention" className="flex flex-col gap-3">
        <h2 id="factory-attention" className="font-semibold text-base">
          Precisa de você
        </h2>
        {attention.length === 0 ? (
          <p className="text-muted-foreground text-sm">
            {board.omitted > 0
              ? "Nada depende de você nos cards lidos"
              : "Nada depende de você agora"}
          </p>
        ) : (
          <ul className="flex flex-col gap-2">
            {attention.map((item) => (
              <AttentionRow key={item.key} item={item} />
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="factory-board" className="flex min-w-0 flex-col gap-3">
        <h2 id="factory-board" className="font-semibold text-base">
          Quadro
        </h2>
        {board.cards.length === 0 ? (
          <p className="text-muted-foreground text-sm">Nenhum card no quadro.</p>
        ) : null}
        <LiveBoard cards={board.cards} now={now} offline={offline} onSelect={setSelectedId} />
      </section>

      <FactoryCardDetail card={selected} onClose={() => setSelectedId(null)} />
    </>
  );
}

// Line stages take one grid column each, so blocked cards wrap at the same width.
const LANES = LINE_COLUMNS.length;
const GATE_NAMES = ["triagem", "implementação", "escopo", "verificação e docs", "merge e release"];
// Every card has this height (h-44), so no card can open a hole beside another one.
const CARD_TRACK = "11rem";
// Sections span the card rows too, so an "auto" header track would collapse under the first card.
const HEADER_TRACK = "minmax(1.75rem, auto)";

const isPageVisible = () => getDocumentActivity().visible;

function LiveBoard({
  cards,
  now,
  offline,
  onSelect,
}: {
  cards: FactoryReadyBoard["cards"];
  now: number;
  offline: boolean;
  onSelect: (id: string) => void;
}) {
  const [seen, setSeen] = useState({ cards, notice: "" });
  if (seen.cards !== cards) {
    const moves = columnMoves(seen.cards, cards);
    setSeen({
      cards,
      notice: moves.length > 0 ? movesNotice(moves, COLUMN_LABELS) : seen.notice,
    });
  }
  const reducedMotion = useMediaQuery("(prefers-reduced-motion: reduce)");
  const visible = useSyncExternalStore(subscribeDocumentActivity, isPageVisible, isPageVisible);
  const animate = !reducedMotion && visible;
  const boardRef = useRef<HTMLDivElement>(null);
  const [motion] = useState(createBoardMotion);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- Web Animations start once the DOM has moved
  useLayoutEffect(() => {
    motion.sync(boardRef.current!, cards, animate);
  }, [motion, cards, animate]);
  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- a resize moves cards without a reading
  useLayoutEffect(() => {
    const root = boardRef.current!;
    const stop = observeResize(root, () => motion.measure(root));
    return () => {
      stop();
      motion.cancel();
    };
  }, [motion]);

  // Newest on top, so an arrival stays in view. Stable DOM order: a card that changes column keeps its node, focus and animation.
  const ordered = cards.toSorted((a, b) => b.id.localeCompare(a.id, "en", { numeric: true }));
  const counts = new Map<FactoryCard["column"], number>();
  const placed = ordered.map((card) => {
    const index = counts.get(card.column) ?? 0;
    counts.set(card.column, index + 1);
    return { card, index };
  });
  const lineRows = Math.max(1, ...LINE_COLUMNS.map((column) => counts.get(column) ?? 0));
  const blocked = counts.get("blocked") ?? 0;
  const blockedRows = Math.ceil(blocked / LANES);
  // Tracks: headers, line cards, two empty ones for padding, blocked header, blocked cards, padding.
  const blockedStart = lineRows + 4;
  const rows = [
    HEADER_TRACK,
    ...Array<string>(lineRows).fill(CARD_TRACK),
    "0px",
    "0px",
    HEADER_TRACK,
    ...Array<string>(blockedRows).fill(CARD_TRACK),
    "0px",
  ].join(" ");

  return (
    <>
      <div className="flex items-center gap-4">
        <div className="shrink-0">
          <FactoryMascot connectionLost={offline} />
        </div>
        <div className="min-w-0 flex-1 text-base text-pretty">
          <p role="status" className="font-medium">
            {seen.notice}
          </p>
          {seen.notice === "" ? (
            <p className="text-muted-foreground">
              Quando um card mudar de etapa, ele passa por aqui.
            </p>
          ) : null}
        </div>
      </div>
      <div data-board-scroll className="min-w-0 overflow-x-auto">
        <div ref={boardRef} className="relative flex min-w-7xl flex-col gap-2 sm:min-w-5xl">
          <div data-belt-area aria-hidden="true" className="relative h-20">
            <div
              data-belt
              className="absolute inset-x-0 top-7 h-11 rounded-lg border bg-muted"
              style={{
                backgroundImage:
                  "repeating-linear-gradient(90deg, var(--border) 0 2px, transparent 2px 24px)",
              }}
            />
            {GATE_NAMES.map((name, index) => (
              <div
                key={name}
                className="absolute inset-y-0 w-0"
                style={{ left: `${((index + 1) * 100) / LANES}%` }}
              >
                <span className="absolute top-0 -translate-x-1/2 whitespace-nowrap font-medium text-muted-foreground text-xs">
                  {name}
                </span>
                <span
                  data-gate={index}
                  className={
                    index === GATE_NAMES.length - 1
                      ? "absolute top-6 -left-0.5 h-14 w-1.5 origin-top rounded-full bg-warning"
                      : "absolute top-6 -left-0.5 h-14 w-1.5 origin-top rounded-full bg-muted-foreground"
                  }
                />
              </div>
            ))}
          </div>
          <div className="grid grid-cols-6 gap-2" style={{ gridTemplateRows: rows }}>
            {LINE_COLUMNS.map((column, index) => (
              <section
                key={column}
                aria-label={`${COLUMN_LABELS[column]} (${counts.get(column) ?? 0})`}
                className="min-w-0 rounded-lg border p-2"
                style={{ gridColumn: index + 1, gridRow: `1 / span ${lineRows + 2}` }}
              >
                <h3 className="flex justify-between gap-2 font-medium text-sm">
                  {COLUMN_LABELS[column]}{" "}
                  <span className="text-muted-foreground">{counts.get(column) ?? 0}</span>
                </h3>
              </section>
            ))}
            <section
              aria-label={`${COLUMN_LABELS.blocked} (${blocked})`}
              className="min-w-0 rounded-lg border border-dashed p-2"
              style={{ gridColumn: "1 / -1", gridRow: `${blockedStart} / span ${blockedRows + 2}` }}
            >
              <h3 className="font-medium text-sm">
                {COLUMN_LABELS.blocked} <span className="text-muted-foreground">{blocked}</span>
              </h3>
              {blocked === 0 ? (
                <p className="text-muted-foreground text-sm">Nenhum card parado.</p>
              ) : null}
            </section>
            {placed.map(({ card, index }) => (
              <CardButton
                key={card.id}
                card={card}
                now={now}
                column={
                  card.column === "blocked"
                    ? (index % LANES) + 1
                    : LINE_COLUMNS.indexOf(card.column) + 1
                }
                row={
                  card.column === "blocked"
                    ? blockedStart + 1 + Math.floor(index / LANES)
                    : index + 2
                }
                onSelect={() => onSelect(card.id)}
              />
            ))}
          </div>
        </div>
      </div>
    </>
  );
}

function CardButton({
  card,
  now,
  column,
  row,
  onSelect,
}: {
  card: FactoryCard;
  now: number;
  column: number;
  row: number;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      data-card={card.id}
      onClick={onSelect}
      style={{ gridColumn: column, gridRow: row }}
      className="relative mx-0.5 flex h-44 min-w-0 cursor-pointer flex-col gap-1 overflow-hidden rounded-md border bg-card p-1.5 text-left text-sm outline-none wrap-anywhere hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
    >
      <span className="flex justify-between gap-1 text-muted-foreground text-xs">
        <span className="truncate">{card.id}</span>
        <span className="shrink-0">{formatAge(card.createdAt, now)}</span>
      </span>
      <span className="line-clamp-2 h-10 shrink-0 font-medium leading-5">{card.title}</span>
      <GateBadges gates={card.gates} />
      <span className="mt-auto truncate text-muted-foreground text-xs">
        tentativas {card.attempts} de 2
      </span>
      <span className="truncate text-muted-foreground text-xs">{budgetLabel(card.budget)}</span>
      <span className="sr-only">Etapa: {COLUMN_LABELS[card.column]}</span>
    </button>
  );
}

function AttentionRow({ item }: { item: AttentionItem }) {
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-sm">
      <div className="min-w-0 flex-1 basis-60 wrap-anywhere">
        {item.kind === "unreadable" ? (
          <>
            <p className="font-medium">Arquivo de card ilegível: {item.fileName}</p>
            <p className="text-muted-foreground">Motivo: {item.message}.</p>
          </>
        ) : (
          <>
            <p className="font-medium">
              {item.cardId} · {item.title}
            </p>
            <p className="text-muted-foreground">
              {item.kind === "merge"
                ? item.url
                  ? "Aguardando sua revisão e merge do PR."
                  : `Aguardando sua revisão, mas o endereço não é de um PR do GitHub: ${item.address}`
                : item.kind === "blocked"
                  ? `Bloqueado: ${item.reason}`
                  : item.kind === "budget"
                    ? `Limite de agentes atingido (${item.used} de ${item.limit}). Nenhum agente novo começa até você liberar mais.`
                    : `Pendência: ${item.text}`}
            </p>
          </>
        )}
      </div>
      {item.kind === "merge" && item.url ? (
        <Button
          size="sm"
          variant="outline"
          render={<a href={item.url} target="_blank" rel="noopener noreferrer" />}
        >
          Abrir PR no GitHub
        </Button>
      ) : item.kind === "blocked" && item.prompt ? (
        <CopyButton label="Copiar pedido de desbloqueio" value={item.prompt} />
      ) : item.kind === "budget" && item.prompt ? (
        <CopyButton label="Copiar liberação de mais 4" value={item.prompt} />
      ) : item.kind === "followup" && item.command ? (
        <CopyButton label="Copiar comando que fecha" value={item.command} />
      ) : null}
    </li>
  );
}

function CopyButton({ label, value }: { label: string; value: string }) {
  const [failed, setFailed] = useState(false);
  const { copyToClipboard, isCopied } = useCopyToClipboard({
    target: "factory",
    onCopy: () => setFailed(false),
    onError: () => setFailed(true),
  });
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => copyToClipboard(value)}>
        {isCopied ? "Copiado" : label}
      </Button>
      {failed ? (
        <p role="alert" className="w-full select-all wrap-anywhere">
          Não foi possível copiar. Copie manualmente: {value}
        </p>
      ) : null}
    </>
  );
}
