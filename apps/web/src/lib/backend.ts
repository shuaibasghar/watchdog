/**
 * The one place the dashboard picks its data source (see `data-source.ts`).
 *
 * Live mode starts from the demo backend and replaces what has a real implementation, so a
 * screen whose backend is not built yet keeps working instead of breaking.
 */
import { isLive } from "./data-source";
import * as live from "./live/api";
import * as mock from "./mock/db";

export const backend: typeof mock = isLive ? { ...mock, ...live } : mock;
