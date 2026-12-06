"use client";

import { useSyncExternalStore } from "react";

/** True while the CSS media query matches. False on the server and before the first paint, so nothing heavy mounts too early. */
export function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    () => window.matchMedia(query).matches,
    () => false,
  );
}
