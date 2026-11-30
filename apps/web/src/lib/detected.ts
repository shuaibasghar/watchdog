import type { Detected, Proxy, Runtime } from "../types/dashboard";

/** What the collector found and what the owner said, in words. Pure, so it can be checked without a browser. */
export function describeDetected(detected: Detected | null, chosen: { runtime: Runtime; proxy: Proxy }): { found: string; warnings: string[] } {
  if (!detected) return { found: "The collector has not described the server yet.", warnings: [] };

  const runtimes: string[] = [];
  if (detected.docker) runtimes.push(`Docker (${detected.monitoredContainers} container${detected.monitoredContainers === 1 ? "" : "s"} reported)`);
  if (detected.pm2) runtimes.push(`PM2 (${detected.pm2Processes} process${detected.pm2Processes === 1 ? "" : "es"})`);
  const proxy = { caddy: "Caddy", nginx: "Nginx", none: "no web server log", unknown: "a web server, but not which one" }[detected.proxy];
  const found = `Found on the server: ${runtimes.length ? runtimes.join(" and ") : "neither Docker nor PM2"}, ${proxy}.`;

  const warnings: string[] = [];
  const wanted = chosen.runtime === "docker" ? "Docker" : "PM2";
  const seen = chosen.runtime === "docker" ? detected.docker : detected.pm2;
  if (!seen) {
    const other = chosen.runtime === "docker" ? detected.pm2 : detected.docker;
    warnings.push(
      other
        ? `You set this site to ${wanted}, but the collector found ${chosen.runtime === "docker" ? "PM2" : "Docker"} instead.`
        : `You set this site to ${wanted}, but the collector could not find ${wanted} on the server. Run the install command from the dashboard again on that server: it looks for ${wanted} by itself.`,
    );
  }
  if (chosen.proxy !== "none" && detected.proxy !== "unknown" && detected.proxy !== chosen.proxy) {
    warnings.push(
      detected.proxy === "none"
        ? `You set this site to ${chosen.proxy === "caddy" ? "Caddy" : "Nginx"}, but the collector found no log of it.`
        : `You set this site to ${chosen.proxy === "caddy" ? "Caddy" : "Nginx"}, but the collector found ${detected.proxy === "caddy" ? "Caddy" : "Nginx"}.`,
    );
  }
  return { found, warnings: [...warnings, ...detected.hints] };
}
