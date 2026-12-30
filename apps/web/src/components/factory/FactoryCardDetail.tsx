import type { FactoryCard } from "@t3tools/contracts";
import type { ReactNode } from "react";

import { Sheet, SheetHeader, SheetPopup, SheetTitle } from "../ui/sheet";
import { budgetLabel, evidenceView, httpsUrl, pullRequestUrl } from "./factoryBoard.logic";
import { COLUMN_LABELS, EvidenceBadge, GateBadges } from "./factoryBadges";

export function FactoryCardDetail({
  card,
  onClose,
}: {
  card: FactoryCard | null;
  onClose: () => void;
}) {
  return (
    <Sheet
      open={card !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <SheetPopup>{card ? <CardDetailBody card={card} /> : null}</SheetPopup>
    </Sheet>
  );
}

function CardDetailBody({ card }: { card: FactoryCard }) {
  return (
    <>
      <SheetHeader>
        <SheetTitle>
          <span className="wrap-anywhere">
            {card.id} · {card.title}
          </span>
        </SheetTitle>
        <p className="text-muted-foreground text-sm">
          {COLUMN_LABELS[card.column]} · tentativas {card.attempts} de 2 ·{" "}
          {budgetLabel(card.budget)}
        </p>
        <GateBadges gates={card.gates} />
      </SheetHeader>
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto px-6 pb-6 text-sm wrap-anywhere">
        <Section title="Pedido">
          <p className="whitespace-pre-wrap">{card.request}</p>
        </Section>
        {card.blockedReason ? (
          <Section title="Motivo do bloqueio">
            <p>{card.blockedReason}</p>
          </Section>
        ) : null}
        <Section title="Critérios">
          <List items={card.criteria}>
            {(criterion, index) => <li key={index}>{criterion}</li>}
          </List>
        </Section>
        <Section title="Fatias">
          <List items={card.slices}>
            {(slice, index) => (
              <li key={index}>
                <strong>{slice.owner}</strong>: {slice.paths.join(", ")}
              </li>
            )}
          </List>
        </Section>
        <Section title="Evidência vigente">
          <EvidenceList items={card.evidence.filter((evidence) => evidence.current)} />
        </Section>
        <Section title="Histórico">
          <EvidenceList items={card.evidence.filter((evidence) => !evidence.current)} history />
        </Section>
        <Section title="Entregas">
          <List items={card.deliveries}>
            {(delivery, index) => (
              <li key={index}>
                {delivery.kind} · {delivery.current ? "atual" : "anterior"} · {delivery.ts}
                <br />
                <Reference
                  value={delivery.url}
                  url={
                    delivery.kind === "pr" || delivery.kind === "draft-pr"
                      ? pullRequestUrl(delivery.url)
                      : httpsUrl(delivery.url)
                  }
                />
              </li>
            )}
          </List>
        </Section>
        <Section title="Pendências">
          <List items={card.followups}>
            {(followup) => (
              <li key={followup.n}>
                {followup.status === "open" ? "Aberta" : "Feita"}: {followup.text}
              </li>
            )}
          </List>
        </Section>
        <Section title="Desfecho">
          <p>{card.outcome ?? "Ainda sem desfecho."}</p>
        </Section>
      </div>
    </>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2">
      <h3 className="font-medium">{title}</h3>
      {children}
    </section>
  );
}

function List<T>({
  items,
  children,
}: {
  items: ReadonlyArray<T>;
  children: (item: T, index: number) => ReactNode;
}) {
  if (items.length === 0) return <p className="text-muted-foreground">Nada registrado.</p>;
  return <ul className="flex flex-col gap-2">{items.map(children)}</ul>;
}

function EvidenceList({
  items,
  history = false,
}: {
  items: FactoryCard["evidence"];
  history?: boolean;
}) {
  return (
    <List items={items}>
      {(evidence, index) => {
        const view = evidenceView(evidence, history);
        return (
          <li key={index} className="flex flex-col gap-1">
            <span className="flex flex-wrap items-center gap-2">
              <EvidenceBadge status={view.status} history={history} />
              {evidence.check}
            </span>
            <span className="text-muted-foreground">
              {[evidence.kind, evidence.by, evidence.ts].filter(Boolean).join(" · ")}
            </span>
            {view.note ? (
              <span className={evidence.stale ? "font-medium" : undefined}>{view.note}</span>
            ) : null}
            {evidence.ref ? <Reference value={evidence.ref} url={httpsUrl(evidence.ref)} /> : null}
          </li>
        );
      }}
    </List>
  );
}

function Reference({ value, url }: { value: string; url: string | null }) {
  return url ? (
    <a
      className="underline underline-offset-2"
      href={url}
      target="_blank"
      rel="noopener noreferrer"
    >
      {value}
    </a>
  ) : (
    <span>{value}</span>
  );
}
