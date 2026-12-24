import type { FactoryCard } from "@t3tools/contracts";
import { useState } from "react";

import { useCopyToClipboard } from "../../hooks/useCopyToClipboard";
import { useNowMinute } from "../../hooks/useNowMinute";
import { Button } from "../ui/button";
import {
  type AttentionItem,
  buildAttention,
  type FactoryReadyBoard,
  formatAge,
  groupByColumn,
} from "./factoryBoard.logic";
import { COLUMN_LABELS, GateBadges } from "./factoryBadges";
import { FactoryCardDetail } from "./FactoryCardDetail";

export function FactoryBoardView({ board }: { board: FactoryReadyBoard }) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showEmpty, setShowEmpty] = useState(false);
  const now = Date.parse(`${useNowMinute()}:00Z`);
  const attention = buildAttention(board);
  const columns = groupByColumn(board.cards);
  const emptyCount = columns.filter((column) => column.cards.length === 0).length;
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

      <section aria-labelledby="factory-board" className="flex flex-col gap-3">
        <h2 id="factory-board" className="font-semibold text-base">
          Quadro
        </h2>
        {board.cards.length === 0 ? (
          <p className="text-muted-foreground text-sm">Nenhum card no quadro.</p>
        ) : null}
        <div
          id="factory-columns"
          className="grid grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] items-start gap-3"
        >
          {columns
            .filter((column) => showEmpty || column.cards.length > 0)
            .map(({ column, cards }) => (
              <section
                key={column}
                aria-label={`${COLUMN_LABELS[column]} (${cards.length})`}
                className="flex min-w-0 flex-col gap-2 rounded-lg border p-2"
              >
                <h3 className="font-medium text-sm">
                  {COLUMN_LABELS[column]}{" "}
                  <span className="text-muted-foreground">{cards.length}</span>
                </h3>
                {cards.map((card) => (
                  <CardButton
                    key={card.id}
                    card={card}
                    now={now}
                    onSelect={() => setSelectedId(card.id)}
                  />
                ))}
              </section>
            ))}
        </div>
        {emptyCount > 0 ? (
          <div>
            <Button
              size="sm"
              variant="outline"
              aria-expanded={showEmpty}
              aria-controls="factory-columns"
              onClick={() => setShowEmpty((value) => !value)}
            >
              {showEmpty ? "Recolher" : "Mostrar"} colunas vazias ({emptyCount})
            </Button>
          </div>
        ) : null}
      </section>

      <FactoryCardDetail card={selected} onClose={() => setSelectedId(null)} />
    </>
  );
}

function CardButton({
  card,
  now,
  onSelect,
}: {
  card: FactoryCard;
  now: number;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className="flex min-w-0 cursor-pointer flex-col gap-1.5 rounded-md border bg-card p-2 text-left text-sm outline-none wrap-anywhere hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
    >
      <span className="text-muted-foreground text-xs">{card.id}</span>
      <span className="font-medium">{card.title}</span>
      <GateBadges gates={card.gates} />
      <span className="text-muted-foreground text-xs">
        tentativas {card.attempts} de 2 · {formatAge(card.createdAt, now)}
      </span>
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
