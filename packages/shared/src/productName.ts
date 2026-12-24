export const PRODUCT_WORDMARK = { name: "Software Factory", suffix: "ADE" } as const;

/** Display name only. Paths, URL schemes, bundle ids, and the native app name keep their T3 values. */
export const PRODUCT_NAME = `${PRODUCT_WORDMARK.name} ${PRODUCT_WORDMARK.suffix}`;
