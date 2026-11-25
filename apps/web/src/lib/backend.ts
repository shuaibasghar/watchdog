/**
 * The one place the dashboard picks its data source (see `data-source.ts`).
 *
 * Live mode uses ONLY the real backend. It used to start from the demo backend and replace what had a real version, so a
 * function that had no live version quietly kept showing demo data. Now every function the screens call has a live version
 * (a test checks that), and the one that is only a pure helper, `normalizeHostname`, is taken from the demo module
 * because it holds no data.
 */
import { isLive } from "./data-source";
import * as live from "./live/api";
import * as mock from "./mock/db";

export const backend: typeof mock = isLive ? ({ ...live, normalizeHostname: mock.normalizeHostname } as typeof mock) : mock;
