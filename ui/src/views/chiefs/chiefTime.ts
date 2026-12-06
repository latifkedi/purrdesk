// Şef terminali açık kalma eşiği (2 saat).
import { normalizeTsMs } from "../../lib/agents";

export const CHIEF_BLOAT_MS = 2 * 3_600_000;
export const openThresholdMs = CHIEF_BLOAT_MS;
export { normalizeTsMs };
