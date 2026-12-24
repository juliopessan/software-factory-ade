import { PRODUCT_NAME, PRODUCT_WORDMARK } from "@t3tools/shared/productName";

import { cn } from "~/lib/utils";

export function AppWordmark({
  className,
  suffixClassName = "text-muted-foreground",
}: {
  readonly className?: string;
  readonly suffixClassName?: string;
}) {
  return (
    <span
      role="img"
      aria-label={PRODUCT_NAME}
      className={cn("min-w-0 truncate font-medium tracking-tight", className)}
    >
      {PRODUCT_WORDMARK.name} <span className={suffixClassName}>{PRODUCT_WORDMARK.suffix}</span>
    </span>
  );
}
