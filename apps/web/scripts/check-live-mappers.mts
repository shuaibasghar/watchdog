// Checks the functions that turn database rows into dashboard data (no browser, no database).
// Run from apps/web:  npm run check:live
// The web app has no test runner yet; this uses Node's built-in type stripping (Node 22.18+).
import assert from "node:assert/strict";
import {
  deriveSiteStatus,
  describeEvidence,
  mapAgentAnswer,
  mapDiagnosis,
  mapErrorLog,
  mapIncident,
  mapSeries,
  mapSite,
  mapSiteDetail,
  pickIncident,
  tokenFromVerify,
  uptimePercent,
} from "../src/lib/live/mappers.ts";

let failures = 0;
function check(name: string, fn: () => void) {
  try {
    fn();
    console.log("ok   " + name);
  } catch (error) {
    failures++;
    console.log("FAIL " + name + "\n     " + (error as Error).message.split("\n")[0]);
  }
}

const NOW = Date.parse("2026-11-05T12:00:00Z");
const ago = (seconds: number) => new Date(NOW - seconds * 1000).toISOString();

const site = { id: "s1", name: "Shop", url: "https://shop.example.com", hostname: "shop.example.com", status: "active", settings: null };
const status = (over = {}) => ({
  site_id: "s1", is_up: true, cpu_percent: 30, ram_percent: 50, disk_percent: 40, response_time_ms: 120, http_status: 200, updated_at: ago(20), ...over,
});
const incident = (type: string, over = {}) => ({
  id: "i-" + type, site_id: "s1", type, severity: "warning", status: "open", title: type + " title", diagnosis: null, evidence: {}, opened_at: ago(600), resolved_at: null, ...over,
});

// ---- status
check("not verified -> unverified", () => assert.equal(deriveSiteStatus({ ...site, status: "pending_verification" }, status(), [], NOW), "unverified"));
check("suspended -> unverified", () => assert.equal(deriveSiteStatus({ ...site, status: "suspended" }, status(), [], NOW), "unverified"));
check("never reported -> unknown", () => assert.equal(deriveSiteStatus(site, undefined, [], NOW), "unknown"));
check("quiet collector -> unknown", () => assert.equal(deriveSiteStatus(site, status({ updated_at: ago(300) }), [], NOW), "unknown"));
check("quiet collector beats an old down incident (never Down)", () =>
  assert.equal(deriveSiteStatus(site, status({ updated_at: ago(300) }), [incident("site_down")], NOW), "unknown"));
check("exactly 120 s is still online", () => assert.equal(deriveSiteStatus(site, status({ updated_at: ago(120) }), [], NOW), "up"));
check("site_down incident -> down", () => assert.equal(deriveSiteStatus(site, status({ is_up: false }), [incident("site_down", { severity: "critical" })], NOW), "down"));
check("slow_response incident -> degraded", () => assert.equal(deriveSiteStatus(site, status(), [incident("slow_response")], NOW), "degraded"));
check("down wins over slow", () => assert.equal(deriveSiteStatus(site, status(), [incident("slow_response"), incident("site_down")], NOW), "down"));
check("one failed check is not down yet", () => assert.equal(deriveSiteStatus(site, status({ is_up: false }), [], NOW), "up"));
check("unmeasured -> unknown", () => assert.equal(deriveSiteStatus(site, status({ is_up: null }), [], NOW), "unknown"));
check("high cpu alone keeps the site up", () => assert.equal(deriveSiteStatus(site, status(), [incident("high_cpu")], NOW), "up"));
check("healthy -> up", () => assert.equal(deriveSiteStatus(site, status(), [], NOW), "up"));

// ---- incident pick
check("critical incident is picked first", () =>
  assert.equal(pickIncident([incident("high_cpu", { opened_at: ago(900) }), incident("site_down", { severity: "critical", opened_at: ago(60) })])?.type, "site_down"));
check("otherwise the oldest", () =>
  assert.equal(pickIncident([incident("high_cpu", { opened_at: ago(60) }), incident("high_memory", { opened_at: ago(900) })])?.type, "high_memory"));
check("none -> undefined", () => assert.equal(pickIncident([]), undefined));

// ---- site mapping
check("collector online and last report", () => {
  const mapped = mapSite(site, status(), [], NOW);
  assert.deepEqual(mapped.collector, { online: true, lastReportAt: ago(20) });
  assert.equal(mapped.ownership, "active");
});
check("collector offline when quiet", () => assert.equal(mapSite(site, status({ updated_at: ago(500) }), [], NOW).collector.online, false));
check("no status row -> no latest, waiting for first report", () => {
  const mapped = mapSite(site, undefined, [], NOW);
  assert.equal(mapped.latest, null);
  assert.deepEqual(mapped.collector, { online: false, lastReportAt: null });
});
check("settings: defaults are safe (actions off, docker, no proxy, no targets)", () => {
  const mapped = mapSite(site, status(), [], NOW);
  assert.deepEqual([mapped.actionsEnabled, mapped.runtime, mapped.proxy, mapped.allowedTargets], [false, "docker", "none", []]);
});
check("settings: read from the jsonb", () => {
  const mapped = mapSite({ ...site, settings: { runtime: "pm2", proxy: "nginx", actions_enabled: true, processes: ["api"], containers: ["web", 5, null] } }, status(), [], NOW);
  assert.deepEqual([mapped.actionsEnabled, mapped.runtime, mapped.proxy, mapped.allowedTargets], [true, "pm2", "nginx", ["web", "api"]]);
});
check("settings: actions_enabled must be literally true", () =>
  assert.equal(mapSite({ ...site, settings: { actions_enabled: "yes" } }, status(), [], NOW).actionsEnabled, false));
check("settings: garbage jsonb does not crash", () => {
  assert.equal(mapSite({ ...site, settings: [] as never }, status(), [], NOW).runtime, "docker");
  assert.equal(mapSite({ ...site, settings: "x" as never }, status(), [], NOW).runtime, "docker");
});
check("null response time stays null", () => assert.equal(mapSite(site, status({ response_time_ms: null, http_status: null }), [], NOW).latest?.responseMs, null));
check("open incident count and rule-only incident has no diagnosis", () => {
  const mapped = mapSite(site, status(), [incident("site_down", { severity: "critical" }), incident("high_cpu")], NOW);
  assert.equal(mapped.openIncidents, 2);
  assert.equal(mapped.incident?.type, "site_down");
  assert.equal(mapped.incident?.diagnosis, null);
  assert.equal(mapped.incident?.severity, "critical");
  assert.equal(mapped.incident?.title, "site_down title");
});

// ---- diagnosis
check("diagnosis: valid object", () =>
  assert.deepEqual(mapDiagnosis({ likelyCause: "oom", confidence: "high", evidenceCount: 3 }), { likelyCause: "oom", confidence: "high", evidenceCount: 3 }));
check("diagnosis: unsure has a null cause", () =>
  assert.deepEqual(mapDiagnosis({ likelyCause: null, confidence: "unsure", evidenceCount: 4 }), { likelyCause: null, confidence: "unsure", evidenceCount: 4 }));
check("diagnosis: wrong shapes become null", () => {
  for (const bad of [null, undefined, "x", 5, [], {}, { confidence: "certain" }, { confidence: 3 }]) assert.equal(mapDiagnosis(bad), null);
});

// ---- detail
check("detail: verification record for a pending site", () => {
  const d = mapSiteDetail({ ...site, status: "pending_verification" }, undefined, [], [], { token: "abc" }, null, NOW);
  assert.deepEqual(d.verification, { recordName: "_watchdog.shop.example.com", recordValue: "watchdog-verify=abc" });
  assert.equal(d.ownership, "pending");
  assert.deepEqual(d.services, []);
});
check("detail: no challenge -> no verification, uptime passed through", () => {
  const d = mapSiteDetail(site, status(), [], [], null, 99.5, NOW);
  assert.equal(d.verification, null);
  assert.equal(d.uptime24h, 99.5);
});

// ---- error logs
const log = (over = {}) => ({ id: 1, occurred_at: ago(10), source: "caddy", container_name: null, level: null, http_status: null, message: "boom", ...over });
check("log: error level", () => assert.equal(mapErrorLog(log({ level: "ERROR" })).level, "error"));
check("log: a 5xx is an error even without a level", () => assert.equal(mapErrorLog(log({ http_status: 502 })).level, "error"));
check("log: a 404 is a warning", () => assert.equal(mapErrorLog(log({ http_status: 404 })).level, "warning"));
check("log: source prefers the container name", () => assert.equal(mapErrorLog(log({ container_name: "web" })).source, "web"));
check("log: message is kept as plain text", () => assert.equal(mapErrorLog(log({ message: "<script>alert(1)</script>" })).message, "<script>alert(1)</script>"));

// ---- series
check("series: values and gaps carry over", () => {
  const points = mapSeries([{ bucket: "2026-11-05T11:00:00Z", cpu: 10, cpu_steal: null, cpu_iowait: 1, ram: 50, disk: 40, response_ms: null, up_ratio: 0, samples: 4 }]);
  assert.equal(points[0].at, Date.parse("2026-11-05T11:00:00Z"));
  assert.deepEqual([points[0].cpu, points[0].cpuSteal, points[0].responseMs, points[0].rps], [10, null, null, null]);
});
check("uptime: weighted by checks", () =>
  assert.equal(uptimePercent([{ bucket: "a", cpu: 0, cpu_steal: 0, cpu_iowait: 0, ram: 0, disk: 0, response_ms: 0, up_ratio: 1, samples: 90 }, { bucket: "b", cpu: 0, cpu_steal: 0, cpu_iowait: 0, ram: 0, disk: 0, response_ms: 0, up_ratio: 0, samples: 10 }]), 90));
check("uptime: nothing measured -> null", () => {
  assert.equal(uptimePercent([]), null);
  assert.equal(uptimePercent([{ bucket: "a", cpu: 0, cpu_steal: 0, cpu_iowait: 0, ram: 0, disk: 0, response_ms: 0, up_ratio: null, samples: 5 }]), null);
});

// ---- incidents
check("evidence: readable text", () =>
  assert.equal(describeEvidence({ limit_percent: 90, values_percent: [95, 96] }), "limit percent: 90; values percent: 95, 96"));
check("evidence: missing or odd values", () => {
  for (const odd of [null, undefined, {}, "x", []]) assert.equal(describeEvidence(odd), "No details were saved.");
});
check("evidence: very long text is cut", () => assert.ok(describeEvidence({ values: Array(500).fill(12345) }).length <= 400));
check("incident: in-progress statuses are all 'open'", () => {
  for (const s of ["open", "diagnosing", "awaiting_approval"]) assert.equal(mapIncident(incident("site_down", { status: s }), "Shop").status, "open");
  assert.equal(mapIncident(incident("site_down", { status: "resolved", resolved_at: ago(5) }), "Shop").status, "resolved");
});
check("incident: severity defaults to warning; one rule step with the evidence", () => {
  const mapped = mapIncident(incident("high_cpu", { severity: null, evidence: { limit_percent: 90 } }), "Shop");
  assert.equal(mapped.severity, "warning");
  assert.equal(mapped.steps.length, 1);
  assert.equal(mapped.steps[0].detail, "limit percent: 90");
  assert.equal(mapped.siteName, "Shop");
  assert.equal(mapped.diagnosis, null);
});

// ---- verify answers
check("verify: success gives the collector token", () => assert.equal(tokenFromVerify({ verified: true, collector_token: "wd_abc" }), "wd_abc"));
check("verify: missing record says where to add it", () =>
  assert.throws(() => tokenFromVerify({ verified: false, reason: "txt_record_not_found", txt_record_name: "_watchdog.shop.example.com" }), /_watchdog\.shop\.example\.com/));
check("verify: a failed lookup is not blamed on the record", () => {
  assert.throws(() => tokenFromVerify({ verified: false, reason: "dns_lookup_failed", txt_record_name: "x" }), /lookup failed/);
});
check("verify: an unknown reason falls back to the missing-record message", () =>
  assert.throws(() => tokenFromVerify({ verified: false, reason: "something_new", txt_record_name: "n" }), /No TXT record found at n/));
check("verify: already verified has no token and says so", () => {
  assert.throws(() => tokenFromVerify({ verified: true }), /already verified/);
  assert.throws(() => tokenFromVerify({ verified: true, collector_token: "" }), /already verified/);
});

// ---- the agent's answer
const AT = "2026-11-05T12:00:00.000Z";
const ask = (over = {}) => ({
  outcome: "answered", reply: "The app crashed [E1].", confidence: "high",
  steps: [
    { index: 1, type: "intent", summary: "diagnose: asks why", tool: null, duration_ms: 3 },
    { index: 2, type: "tool", summary: "Acme: down", tool: "get_status", duration_ms: 20 },
    { index: 3, type: "rank", summary: "container_crash 0.90", tool: null, duration_ms: 400 },
    { index: 4, type: "gate", summary: "answered: backed by 2 pieces of evidence", tool: null, duration_ms: 0 },
    { index: 5, type: "reply", summary: "The app crashed", tool: null, duration_ms: 300 },
  ], ...over,
});
check("agent answer: reply, outcome and confidence carry over", () => {
  const mapped = mapAgentAnswer(ask(), AT);
  assert.deepEqual([mapped.answer, mapped.outcome, mapped.confidence], ["The app crashed [E1].", "answered", "high"]);
});
check("agent answer: the reply step is left out and the others are labelled for a person", () => {
  const trace = mapAgentAnswer(ask(), AT).trace;
  assert.deepEqual(trace.map((t) => t.kind), ["decision", "tool", "decision", "decision"]);
  assert.deepEqual(trace.map((t) => t.title), ["Understood the question", "Checked the site status", "Ranked the possible causes", "Checked how sure it is"]);
  assert.equal(trace[1].detail, "Acme: down");
  assert.ok(trace.every((t) => t.at === AT));
});
check("agent answer: an unknown tool shows its own name", () =>
  assert.equal(mapAgentAnswer(ask({ steps: [{ index: 1, type: "tool", summary: "x", tool: "get_new_thing", duration_ms: 0 }] }), AT).trace[0].title, "get_new_thing"));
check("agent answer: unsure has no confidence", () => {
  const mapped = mapAgentAnswer(ask({ outcome: "unsure", confidence: null }), AT);
  assert.deepEqual([mapped.outcome, mapped.confidence], ["unsure", null]);
});
check("agent answer: an unexpected outcome or confidence word is not trusted", () => {
  const mapped = mapAgentAnswer(ask({ outcome: "pwned", confidence: "certain" }), AT);
  assert.deepEqual([mapped.outcome, mapped.confidence], ["error", null]);
});
check("agent answer: every outcome the API can send is understood", () => {
  for (const outcome of ["answered", "unsure", "refused", "clarify", "report_limit", "action_proposed", "step_limit", "budget", "error"])
    assert.equal(mapAgentAnswer(ask({ outcome }), AT).outcome, outcome);
});
check("agent answer: no steps is fine", () => assert.deepEqual(mapAgentAnswer(ask({ steps: [] }), AT).trace, []));

console.log(failures === 0 ? "\nall passed" : `\n${failures} FAILED`);
process.exit(failures === 0 ? 0 : 1);
