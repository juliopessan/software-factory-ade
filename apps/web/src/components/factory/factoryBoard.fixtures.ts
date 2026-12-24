import type { FactoryCard } from "@t3tools/contracts";

export function factoryCard(overrides: Partial<FactoryCard> = {}): FactoryCard {
  return {
    id: "FF-001",
    title: "Card",
    request: "Pedido",
    criteria: [],
    column: "build",
    slices: [],
    gates: { implementation: "approved", merge: "pending", release: "pending" },
    evidence: [],
    deliveries: [],
    followups: [],
    attempts: 0,
    blockedReason: null,
    outcome: null,
    createdAt: "2026-01-01T00:00:00+00:00",
    ...overrides,
  };
}
