import type { FactoryCard } from "@t3tools/contracts";
import { CircleCheckIcon, CircleDashedIcon, CirclePauseIcon, CircleXIcon } from "lucide-react";

import { Badge } from "../ui/badge";

export const COLUMN_LABELS: Record<FactoryCard["column"], string> = {
  backlog: "Backlog",
  ready: "Pronto",
  build: "Construção",
  qa: "QA",
  review: "Revisão",
  blocked: "Bloqueado",
  done: "Concluído",
};

const GATE_LABELS: Record<keyof FactoryCard["gates"], string> = {
  implementation: "implementação",
  merge: "merge",
  release: "release",
};

const GATE_STATES = {
  pending: { label: "pendente", variant: "outline", Icon: CircleDashedIcon },
  suspended: { label: "suspenso", variant: "warning", Icon: CirclePauseIcon },
  approved: { label: "aprovado", variant: "success", Icon: CircleCheckIcon },
  refused: { label: "recusado", variant: "error", Icon: CircleXIcon },
} as const;

export function GateBadges({ gates }: { gates: FactoryCard["gates"] }) {
  return (
    <span className="flex flex-wrap gap-1">
      {(["implementation", "merge", "release"] as const).map((gate) => {
        const { label, variant, Icon } = GATE_STATES[gates[gate]];
        return (
          <Badge key={gate} variant={variant} size="sm">
            <Icon aria-hidden />
            {GATE_LABELS[gate]}: {label}
          </Badge>
        );
      })}
    </span>
  );
}

const EVIDENCE_STATES = {
  PASS: { variant: "success", Icon: CircleCheckIcon },
  FAIL: { variant: "error", Icon: CircleXIcon },
  NOT_RUN: { variant: "outline", Icon: CircleDashedIcon },
} as const;

/** History proves nothing about the delivery, so it gets neither color nor icon. */
export function EvidenceBadge({
  status,
  history = false,
}: {
  status: keyof typeof EVIDENCE_STATES;
  history?: boolean;
}) {
  const { variant, Icon } = EVIDENCE_STATES[status];
  return (
    <Badge variant={history ? "outline" : variant} size="sm">
      {history ? null : <Icon aria-hidden />}
      {status}
    </Badge>
  );
}
