// Checks the functions that turn database rows into dashboard data (no browser, no database).
// Run from apps/web:  npm run check:live
// The web app has no test runner yet; this uses Node's built-in type stripping (Node 22.18+).
import assert from "node:assert/strict";
import { explainRecovery } from "../src/lib/incident-recovery.ts";
import {
  deriveSiteStatus,
  describeEvidence,
  mapAgentAnswer,
  mapAgentStep,
  mapAudit,
  mapCommand,
  alertSettingsBody,
  mapAiSettings,
  mapAlertSettings,
  mapDetected,
  mapPendingRequest,
  mapPerson,
  mapScan,
  mapDiagnosis,
  mapService,
  mapErrorLog,
  mapIncident,
  mapSeries,
  mapSite,
  commandDetail,
  mapRunAction,
  mapSiteDetail,
  pickIncident,
  sslExpiresAt,
  tokenFromVerify,
  uptimePercent,
} from "../src/lib/live/mappers.ts";
import { describeDetected } from "../src/lib/detected.ts";
import { signupOutcome, validateSignup } from "../src/features/auth/signup-rules.ts";
import { buildInstallCommand } from "../src/lib/install-command.ts";
import { MAX_PENDING_CHARS, SseParser } from "../src/lib/sse.ts";
import { compactNumber, formatUsd, priceOf, providerOf, summarizeUsage } from "../src/lib/ai-usage.ts";
import { nextStepAfter, roleOf } from "../src/lib/agent-roles.ts";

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
check("a suspended site is suspended, not pending, and shows as unverified", () => {
  const mapped = mapSite({ ...site, status: "suspended" }, status(), [], NOW);
  assert.deepEqual([mapped.ownership, mapped.status], ["suspended", "unverified"]);
});
check("a site waiting for its first proof is pending", () => assert.equal(mapSite({ ...site, status: "pending_verification" }, undefined, [], NOW).ownership, "pending"));
check("collector offline when quiet", () => assert.equal(mapSite(site, status({ updated_at: ago(500) }), [], NOW).collector.online, false));
check("no status row -> no latest, waiting for first report", () => {
  const mapped = mapSite(site, undefined, [], NOW);
  assert.equal(mapped.latest, null);
  assert.deepEqual(mapped.collector, { online: false, lastReportAt: null });
});
check("deploys are on by default and only a real false turns them off, whatever actions say", () => {
  assert.equal(mapSite(site, status(), [], NOW).deploysEnabled, true);
  for (const value of ["true", "yes", 1, [true], null]) {
    assert.equal(mapSite({ ...site, settings: { actions_enabled: true, deploys_enabled: value } }, status(), [], NOW).deploysEnabled, true);
  }
  const off = mapSite({ ...site, settings: { actions_enabled: true, deploys_enabled: false } }, status(), [], NOW);
  assert.deepEqual([off.actionsEnabled, off.deploysEnabled], [true, false]);
});
check("settings: defaults are full control (actions on, code reading on, docker, no proxy, no targets)", () => {
  const mapped = mapSite(site, status(), [], NOW);
  assert.deepEqual([mapped.actionsEnabled, mapped.codeAccess, mapped.runtime, mapped.proxy, mapped.allowedTargets], [true, true, "docker", "none", []]);
});
check("settings: read from the jsonb", () => {
  const mapped = mapSite({ ...site, settings: { runtime: "pm2", proxy: "nginx", actions_enabled: true, processes: ["api"], containers: ["web", 5, null] } }, status(), [], NOW);
  assert.deepEqual([mapped.actionsEnabled, mapped.runtime, mapped.proxy, mapped.allowedTargets], [true, "pm2", "nginx", ["web", "api"]]);
});
check("settings: only a literal false turns actions off", () => {
  assert.equal(mapSite({ ...site, settings: { actions_enabled: "no" } }, status(), [], NOW).actionsEnabled, true);
  assert.equal(mapSite({ ...site, settings: { actions_enabled: false } }, status(), [], NOW).actionsEnabled, false);
});
check("a command or a file change is shown word for word", () => {
  assert.equal(commandDetail("run_command", { command: "df -h" }), "$ df -h");
  assert.match(commandDetail("write_file", { path: "/srv/a.py", old: "x = 1", new: "x = 2" }) ?? "", /\/srv\/a\.py[\s\S]*x = 1[\s\S]*x = 2/);
  assert.equal(commandDetail("restart_container", {}), null);
});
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
check("diagnosis: the diagnose button's details carry over", () => {
  const d = mapDiagnosis({ likelyCause: "runaway_process", confidence: "medium", evidenceCount: 3, explanation: "one worker", otherCauses: ["traffic_spike", 4], toolCalls: 3, reply: "r", runId: "run-1", diagnosedAt: "2026-12-06T12:00:00Z" });
  assert.deepEqual(d, { likelyCause: "runaway_process", confidence: "medium", evidenceCount: 3, explanation: "one worker", otherCauses: ["traffic_spike"], toolCalls: 3, reply: "r", runId: "run-1", diagnosedAt: "2026-12-06T12:00:00Z" });
});
check("recovery: an approved action that ran explains the end", () => {
  const r = explainRecovery({ type: "high_cpu", evidence: { limit_percent: 90 }, resolvedAt: "2026-12-06T12:00:00Z" }, [], [{ action: "restart_container", target: "api", finishedAt: null, message: "restarted" }]);
  assert.equal(r?.how, "action");
  assert.match(r!.summary, /restart container on api/);
});
check("recovery: CPU back under the limit, averaged before and after the end", () => {
  const at = (min: number, cpu: number) => ({ at: new Date(Date.parse("2026-12-06T12:00:00Z") + min * 60_000).toISOString(), cpu, ram: null, disk: null, responseMs: null, up: true });
  const r = explainRecovery({ type: "high_cpu", evidence: { limit_percent: 90 }, resolvedAt: "2026-12-06T12:00:00Z" }, [at(-2, 99), at(-1, 95), at(1, 30), at(2, 20)], []);
  assert.equal(r?.how, "recovered");
  assert.deepEqual(r!.readings, [{ label: "CPU", before: "97.0%", after: "25.0%", limit: "90.0%" }]);
});
check("recovery: an open incident has none, and missing readings say so", () => {
  assert.equal(explainRecovery({ type: "high_cpu", evidence: {}, resolvedAt: null }, [], []), null);
  assert.equal(explainRecovery({ type: "high_cpu", evidence: {}, resolvedAt: "2026-12-06T12:00:00Z" }, [], [])?.how, "unknown");
  assert.equal(explainRecovery({ type: "collector_offline", evidence: {}, resolvedAt: "2026-12-06T12:00:00Z" }, [], [])?.how, "recovered");
});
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
  const points = mapSeries([{ bucket: "2026-11-05T11:00:00Z", cpu: 10, cpu_steal: null, cpu_iowait: 1, ram: 50, disk: 40, response_ms: null, up_ratio: 0, samples: 4, requests_per_min: null, top_path_per_min: null }]);
  assert.equal(points[0].at, Date.parse("2026-11-05T11:00:00Z"));
  assert.deepEqual([points[0].cpu, points[0].cpuSteal, points[0].responseMs, points[0].requestsPerMin], [10, null, null, null]);
});
check("series: request rates carry over, and a missing value stays null", () => {
  const row = { bucket: "2026-11-05T11:00:00Z", cpu: 1, cpu_steal: 0, cpu_iowait: 0, ram: 1, disk: 1, response_ms: 1, up_ratio: 1, samples: 2 };
  const [busy, quiet] = mapSeries([{ ...row, requests_per_min: 240, top_path_per_min: 200 }, { ...row, requests_per_min: null, top_path_per_min: null }]);
  assert.deepEqual([busy.requestsPerMin, busy.topPathPerMin], [240, 200]);
  assert.deepEqual([quiet.requestsPerMin, quiet.topPathPerMin], [null, null]);
});
check("series: an older database without the columns gives null, not undefined", () => {
  const [point] = mapSeries([{ bucket: "2026-11-05T11:00:00Z", cpu: 1, cpu_steal: 0, cpu_iowait: 0, ram: 1, disk: 1, response_ms: 1, up_ratio: 1, samples: 1 } as never]);
  assert.deepEqual([point.requestsPerMin, point.topPathPerMin], [null, null]);
});
check("uptime: weighted by checks", () =>
  assert.equal(uptimePercent([{ bucket: "a", cpu: 0, cpu_steal: 0, cpu_iowait: 0, ram: 0, disk: 0, response_ms: 0, up_ratio: 1, samples: 90, requests_per_min: null, top_path_per_min: null }, { bucket: "b", cpu: 0, cpu_steal: 0, cpu_iowait: 0, ram: 0, disk: 0, response_ms: 0, up_ratio: 0, samples: 10, requests_per_min: null, top_path_per_min: null }]), 90));
check("uptime: nothing measured -> null", () => {
  assert.equal(uptimePercent([]), null);
  assert.equal(uptimePercent([{ bucket: "a", cpu: 0, cpu_steal: 0, cpu_iowait: 0, ram: 0, disk: 0, response_ms: 0, up_ratio: null, samples: 5, requests_per_min: null, top_path_per_min: null }]), null);
});

// ---- incidents
check("evidence: readable text", () =>
  assert.equal(describeEvidence({ limit_percent: 90, values_percent: [95, 96] }), "limit percent: 90; values percent: 95, 96"));
check("evidence: missing or odd values", () => {
  for (const odd of [null, undefined, {}, "x", []]) assert.equal(describeEvidence(odd), "No details were saved.");
});
check("evidence: containers that are down are named, never shown as [object Object]", () => {
  const text = describeEvidence({ services: [{ name: "staging-redis-1", kind: "container", state: "stopped", for_seconds: 720, restarts: 2 }, { name: "staging-nginx-1", state: "restarting" }] });
  assert.equal(text, "services: staging-redis-1 (stopped for 12 min, 2 restarts), staging-nginx-1 (restarting)");
  assert.ok(!text.includes("[object Object]"));
  assert.ok(!describeEvidence({ nested: { a: { b: 1 } }, list: [{ x: 1 }] }).includes("[object Object]"));
});
check("install command: the base one, and the two choices only when they are chosen", () => {
  const base = { apiUrl: "https://wd.example.com/api", token: "wd_abc-123", siteUrl: "https://dsgro.tech/" };
  assert.equal(buildInstallCommand(base), "curl -fsSL https://wd.example.com/api/collector/install.sh | sudo WD_API_URL='https://wd.example.com/api' WD_TOKEN='wd_abc-123' WD_SITE_URL='https://dsgro.tech/' sh");
  assert.ok(!buildInstallCommand(base).includes("WD_ACTIONS") && !buildInstallCommand(base).includes("WD_RUNBOOKS"));
  assert.match(buildInstallCommand({ ...base, allowActions: true }), /WD_SITE_URL='https:\/\/dsgro.tech\/' WD_ACTIONS=1 sh$/);
  assert.match(buildInstallCommand({ ...base, learnDeployment: true }), / WD_RUNBOOKS=1 sh$/);
  const both = buildInstallCommand({ ...base, allowActions: true, learnDeployment: true });
  assert.ok(both.includes("WD_ACTIONS=1 WD_RUNBOOKS=1 sh"));
});
check("install command: reading the code is only added when chosen", () => {
  const base = { apiUrl: "https://wd.example.com/api", token: "wd_x", siteUrl: "https://s/" };
  assert.ok(!buildInstallCommand(base).includes("WD_CODE"));
  assert.match(buildInstallCommand({ ...base, allowCodeRead: true }), / WD_CODE=1 sh$/);
  assert.ok(buildInstallCommand({ ...base, allowActions: true, learnDeployment: true, allowCodeRead: true }).includes("WD_ACTIONS=1 WD_RUNBOOKS=1 WD_CODE=1 sh"));
});
check("install command: a quote inside a value cannot end the quoting", () => {
  const text = buildInstallCommand({ apiUrl: "https://x/api", token: "a'; rm -rf / #", siteUrl: "https://s/" });
  assert.ok(text.includes("WD_TOKEN='a'\\''; rm -rf / #'"));
});
check("ai settings: the provider, the model and which providers have a key on the server; no key ever", () => {
  const ai = mapAiSettings({
    provider: "anthropic",
    model: "claude-sonnet-5-5",
    providers: [
      { id: "openai", label: "OpenAI", models: ["gpt-4o-mini"], configured: true, key_env: "OPENAI_API_KEY" },
      { id: "anthropic", label: "Anthropic (Claude)", models: ["claude-sonnet-5-5"], configured: false, key_env: "ANTHROPIC_API_KEY" },
    ],
  });
  assert.equal(ai.provider, "anthropic");
  assert.equal(ai.model, "claude-sonnet-5-5");
  assert.deepEqual(ai.providers.map((p) => [p.id, p.configured, p.keyEnv]), [["openai", true, "OPENAI_API_KEY"], ["anthropic", false, "ANTHROPIC_API_KEY"]]);
  assert.equal(mapAiSettings({ provider: "openai", model: "m", providers: undefined as never }).providers.length, 0);
  assert.ok(!JSON.stringify(ai).includes("sk-"));
});

check("expiry: the certificate is the reading plus the days left, the domain comes from the site row", () => {
  const reading = { ssl_days_left: 41, collected_at: "2026-12-01T12:00:00.000Z" };
  assert.equal(sslExpiresAt(reading), "2027-01-11T12:00:00.000Z");
  assert.equal(sslExpiresAt({ ssl_days_left: -3, collected_at: "2026-12-01T12:00:00.000Z" }), "2026-11-28T12:00:00.000Z");
  for (const odd of [undefined, { ssl_days_left: null, collected_at: "2026-12-01T12:00:00Z" }, { ssl_days_left: 5, collected_at: "not a time" }]) assert.equal(sslExpiresAt(odd as never), null);
  const known = mapSite({ ...site, domain_expires_at: "2027-06-01T00:00:00+00:00" }, undefined, [], NOW, sslExpiresAt(reading));
  assert.equal(known.sslExpiresAt, "2027-01-11T12:00:00.000Z");
  assert.equal(known.domainExpiresAt, "2027-06-01T00:00:00+00:00");
  const unknown = mapSite(site, undefined, [], NOW);
  assert.equal(unknown.sslExpiresAt, null);
  assert.equal(unknown.domainExpiresAt, null);
});
check("evidence: very long text is cut", () => assert.ok(describeEvidence({ values: Array(500).fill(12345) }).length <= 400));
check("incident: in-progress statuses are all 'open'", () => {
  for (const s of ["open", "diagnosing", "awaiting_approval"]) assert.equal(mapIncident(incident("site_down", { status: s }), "Shop").status, "open");
  assert.equal(mapIncident(incident("site_down", { status: "resolved", resolved_at: ago(5) }), "Shop").status, "resolved");
});

check("incident: an attack gets advice for each kind seen, other incidents get none", () => {
  const attack = mapIncident(incident("security_probe", { evidence: { kinds: { xss: 40, brute_force: 2, unknown_kind: 1 } } }), "Shop");
  assert.equal(attack.advice?.length, 2);
  assert.match(attack.advice![0], /XSS/);
  assert.match(attack.advice![1], /Password guessing/);
  assert.equal("advice" in mapIncident(incident("high_cpu", { evidence: { kinds: { xss: 1 } } }), "Shop"), false);
  assert.equal("advice" in mapIncident(incident("security_probe", { evidence: {} }), "Shop"), false);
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

// ---- action requests
const cmd = (over = {}) => ({
  id: "c1", site_id: "s1", incident_id: "i1", action: "restart_container", target: "web", status: "pending", reason: "The app crashed.",
  requested_at: ago(60), expires_at: ago(-840), decided_at: null, decided_via: null, decided_by: null, ...over,
});
check("command: a pending request waits for the owner", () => {
  const c = mapCommand(cmd(), "Acme");
  assert.deepEqual([c.status, c.siteName, c.incidentId, c.decidedVia, c.decidedBy], ["pending_approval", "Acme", "i1", null, null]);
});
check("command: every database status has a dashboard status", () => {
  const expected: Record<string, string> = { pending: "pending_approval", approved: "approved", running: "running", done: "succeeded", failed: "failed", rejected: "rejected", expired: "expired" };
  for (const [db, ui] of Object.entries(expected)) assert.equal(mapCommand(cmd({ status: db }), "A").status, ui);
});
check("command: a status nobody knows is never shown as waiting for an answer", () => assert.equal(mapCommand(cmd({ status: "weird" }), "A").status, "failed"));
check("command: who decided and where", () => {
  const c = mapCommand(cmd({ status: "approved", decided_via: "whatsapp", decided_by: "u1", decided_at: ago(30) }), "A");
  assert.deepEqual([c.decidedVia, c.decidedBy, c.decidedAt], ["whatsapp", "Owner", ago(30)]);
  assert.equal(mapCommand(cmd({ decided_via: "carrier pigeon" }), "A").decidedVia, null);
});
check("command: a missing reason is an empty text, and the optional fields may be absent (the API's view)", () => {
  const c = mapCommand({ id: "c", site_id: "s", action: "rollback", target: "x", status: "done", reason: null, requested_at: ago(1), expires_at: ago(0) }, "A");
  assert.deepEqual([c.reason, c.incidentId, c.action, c.status], ["", null, "rollback", "succeeded"]);
});

// ---- the audit log
const row = (event: string, details: unknown = {}, actor = "agent") => ({ id: 7, site_id: "s", created_at: ago(5), event, actor, details });
check("audit: who did it is a plain word", () => {
  assert.equal(mapAudit(row("proposed", {}, "agent"), "A").actor, "Agent");
  assert.equal(mapAudit(row("approved", {}, "owner:1f2e-uuid"), "A").actor, "Owner");
  assert.equal(mapAudit(row("started", {}, "collector"), "A").actor, "Collector");
  assert.equal(mapAudit(row("expired", {}, "system"), "A").actor, "System");
  assert.equal(mapAudit(row("expired", {}, "somebody"), "A").actor, "System");
});
check("audit: a proposal says what was asked, where and why", () => {
  const e = mapAudit(row("proposed", { action: "restart_container", target: "web", reason: "It crashed." }), "Acme");
  assert.deepEqual([e.event, e.detail, e.id, e.at], ["Asked for approval", "restart container web on Acme. It crashed.", "7", ago(5)]);
});
check("audit: approval via WhatsApp is named as such", () => {
  assert.equal(mapAudit(row("approved", { via: "whatsapp", action: "redeploy", target: "web" }), "A").event, "Approved via WhatsApp");
  assert.equal(mapAudit(row("approved", { via: "dashboard", action: "redeploy", target: "web" }), "A").event, "Approved");
});
check("audit: a refusal gives the reason in words", () => {
  assert.match(mapAudit(row("refused", { action: "restart_container", target: "db", message: "db is not on this site's allowed list." }), "A").detail, /allowed list/);
  assert.match(mapAudit(row("refused", { code: "actions_off" }), "A").detail, /actions off/);
});
check("audit: results, failures, expiry and settings", () => {
  assert.equal(mapAudit(row("succeeded", { action: "restart_container", target: "web", output: "web restarted" }, "collector"), "A").detail, "restart container web on A. web restarted");
  assert.match(mapAudit(row("failed", { action: "rollback", target: "web", error: "no such container" }, "collector"), "A").detail, /no such container/);
  assert.match(mapAudit(row("expired", { action: "rollback", target: "web" }, "system"), "A").detail, /Nobody answered/);
  assert.equal(mapAudit(row("settings_changed", { actions_enabled: true, allowed_targets: ["web", "w2"] }, "owner:u"), "Acme").detail, "Acme: actions on, allowed: web, w2.");
  assert.equal(mapAudit(row("settings_changed", { actions_enabled: false, allowed_targets: [] }, "owner:u"), "Acme").detail, "Acme: actions off, allowed: nothing.");
});
check("audit: odd details and unknown events do not crash", () => {
  for (const details of [null, undefined, "text", 5, [], { action: 5 }]) assert.ok(mapAudit(row("proposed", details), "A").event);
  assert.equal(mapAudit(row("new_kind_of_event"), "A").event, "New kind of event");
});

// ---- containers and processes
const svcRow = (over = {}) => ({ name: "web", kind: "container", state: "running", health: "healthy", uptime_seconds: 120, restarts: 2, ...over });
check("service: a running container keeps its uptime, restarts and health", () =>
  assert.deepEqual(mapService(svcRow()), { name: "web", kind: "container", state: "running", uptimeSeconds: 120, restarts: 2, health: "healthy", image: null }));
check("service: the image is shown only when it is a text", () => {
  assert.equal(mapService(svcRow({ image: "nginx:1.27" })).image, "nginx:1.27");
  assert.equal(mapService(svcRow({ image: "" })).image, null);
  assert.equal(mapService(svcRow({ image: 5 as never })).image, null);
});
check("service: a stopped one has no uptime and a pm2 process is told apart", () => {
  const s = mapService(svcRow({ kind: "pm2", state: "stopped", uptime_seconds: null, restarts: null, health: null }));
  assert.deepEqual([s.kind, s.state, s.uptimeSeconds, s.restarts, s.health], ["pm2", "stopped", 0, 0, null]);
});
check("service: an unknown state or health word is never shown as running or healthy", () => {
  const s = mapService(svcRow({ state: "on fire", health: "great", kind: "vm" }));
  assert.deepEqual([s.state, s.health, s.kind], ["stopped", null, "container"]);
  assert.equal(mapService(svcRow({ state: "restarting" })).state, "restarting");
});
check("service: the site detail carries them in order and defaults to none", () => {
  const withServices = mapSiteDetail(site, status(), [], [], null, null, NOW, [svcRow({ name: "a" }), svcRow({ name: "b", state: "stopped" })]);
  assert.deepEqual(withServices.services.map((s) => [s.name, s.state]), [["a", "running"], ["b", "stopped"]]);
  assert.deepEqual(mapSiteDetail(site, status(), [], [], null, null, NOW).services, []);
});

// ---- server-sent events (the streamed chat)
const feed = (...chunks: string[]) => {
  const parser = new SseParser();
  return chunks.flatMap((c) => parser.push(c));
};
check("sse: a whole event", () => assert.deepEqual(feed('event: step\ndata: {"a":1}\n\n'), [{ event: "step", data: '{"a":1}' }]));
check("sse: an event cut in the middle of a line arrives when it is complete", () => {
  const parser = new SseParser();
  assert.deepEqual(parser.push("event: st"), []);
  assert.deepEqual(parser.push("ep\ndata: {\"a\""), []);
  assert.deepEqual(parser.push(":1}\n"), []);
  assert.deepEqual(parser.push("\n"), [{ event: "step", data: '{"a":1}' }]);
});
check("sse: every way of ending a line, also split between two pieces", () => {
  assert.deepEqual(feed("event: a\r\ndata: 1\r\n\r\n"), [{ event: "a", data: "1" }]);
  assert.deepEqual(feed("event: a\rdata: 1\r\r"), [{ event: "a", data: "1" }]);
  assert.deepEqual(feed("event: a\r", "\ndata: 1\r", "\n\r", "\n"), [{ event: "a", data: "1" }]);
});
check("sse: several events in one piece keep their order", () =>
  assert.deepEqual(feed("event: step\ndata: 1\n\nevent: step\ndata: 2\n\nevent: done\ndata: 3\n\n").map((e) => e.event + e.data), ["step1", "step2", "done3"]));
check("sse: an event without a name is a message, and several data lines are joined by a newline", () => {
  assert.deepEqual(feed("data: one\ndata: two\n\n"), [{ event: "message", data: "one\ntwo" }]);
  assert.deepEqual(feed("event:   padded\ndata:  x\n\n"), [{ event: "  padded", data: " x" }]);
});
check("sse: comments and keep-alives are skipped", () => {
  assert.deepEqual(feed(": ping\n\n"), []);
  assert.deepEqual(feed(": ping\nevent: step\ndata: 1\n\n"), [{ event: "step", data: "1" }]);
});
check("sse: fields it does not use and lines it does not understand never throw", () => {
  assert.deepEqual(feed("id: 7\nretry: 100\nnonsense\n\n"), []);
  assert.deepEqual(feed("id: 7\nevent: step\nfoo: bar\ndata: 1\n\n"), [{ event: "step", data: "1" }]);
});
check("sse: a name does not leak into the next event", () =>
  assert.deepEqual(feed("event: step\ndata: 1\n\ndata: 2\n\n"), [{ event: "step", data: "1" }, { event: "message", data: "2" }]));
check("sse: an event that was never closed is dropped at the end, not delivered half done", () => {
  const parser = new SseParser();
  assert.deepEqual(parser.push('event: done\ndata: {"half":'), []);
  parser.end();
  assert.deepEqual(parser.push("\n\n"), []);
});
check("sse: a server that never ends an event cannot fill the memory", () => {
  const parser = new SseParser();
  assert.throws(() => parser.push("data: " + "x".repeat(MAX_PENDING_CHARS + 10)), /too big/);
});
check("sse: data that holds text which looks like a field stays data", () =>
  assert.deepEqual(feed('event: done\ndata: {"reply":"event: x\\ndata: y"}\n\n'), [{ event: "done", data: '{"reply":"event: x\\ndata: y"}' }]));

// ---- one streamed step
check("step: a tool step gets its readable name, also for the newer tools", () => {
  const step = (tool: string) => mapAgentStep({ index: 2, type: "tool", summary: "s", tool, duration_ms: 5 }, "t");
  assert.equal(step("get_traffic")?.title, "Read the traffic");
  assert.equal(step("get_expiry")?.title, "Checked the certificate and domain expiry");
  assert.equal(step("get_container_status")?.title, "Checked the containers");
  assert.equal(step("get_new_thing")?.title, "get_new_thing");
});
check("step: the reply is not a step, because it is the answer", () => assert.equal(mapAgentStep({ index: 9, type: "reply", summary: "x", tool: null, duration_ms: 0 }, "t"), null));
check("step: a streamed step looks exactly like the same step in the final answer", () => {
  const steps = [
    { index: 1, type: "intent", summary: "diagnose", tool: null, duration_ms: 1 },
    { index: 2, type: "tool", summary: "status", tool: "get_status", duration_ms: 1 },
    { index: 3, type: "gate", summary: "answered", tool: null, duration_ms: 1 },
    { index: 4, type: "reply", summary: "text", tool: null, duration_ms: 1 },
  ];
  const streamed = steps.map((s) => mapAgentStep(s, "t")).filter((s) => s !== null);
  assert.deepEqual(streamed, mapAgentAnswer({ outcome: "answered", reply: "text", confidence: null, steps }, "t").trace);
});

// ---- what the collector found on the server
const report = { docker: true, pm2: false, monitored_containers: 2, pm2_processes: 0, proxy: "caddy", hints: ["A hint."], seen_at: "2026-11-05T12:00:00Z" };
check("detected: a good report is read, anything else is not reported", () => {
  assert.deepEqual(mapDetected(report), { docker: true, pm2: false, monitoredContainers: 2, pm2Processes: 0, proxy: "caddy", hints: ["A hint."], seenAt: "2026-11-05T12:00:00Z" });
  for (const bad of [null, undefined, "x", 5, [], {}, { ...report, docker: "yes" }, { ...report, proxy: "apache" }, { ...report, monitored_containers: -1 }, { ...report, pm2_processes: 1.5 }]) {
    assert.equal(mapDetected(bad), null);
  }
  assert.deepEqual(mapDetected({ ...report, hints: ["a", 5, null, "b"] })?.hints, ["a", "b"]);
  assert.equal(mapDetected({ ...report, seen_at: 5 })?.seenAt, null);
});
check("detected: a site carries it, and a site the collector never described has none", () => {
  assert.equal(mapSite({ ...site, environment: report } as typeof site, status(), [], NOW).detected?.proxy, "caddy");
  assert.equal(mapSite(site, status(), [], NOW).detected, null);
});
check("detected: it says what was found and nothing when the collector has not reported", () => {
  const found = describeDetected(mapDetected(report), { runtime: "docker", proxy: "caddy" });
  assert.equal(found.found, "Found on the server: Docker (2 containers reported), Caddy.");
  assert.deepEqual(found.warnings, ["A hint."]);
  assert.deepEqual(describeDetected(null, { runtime: "docker", proxy: "caddy" }), { found: "The collector has not described the server yet.", warnings: [] });
});
check("detected: a choice that does not match what was found is a warning, in both directions", () => {
  const d = mapDetected({ ...report, docker: false, pm2: true, pm2_processes: 1, hints: [], proxy: "nginx" });
  const w = describeDetected(d, { runtime: "docker", proxy: "caddy" }).warnings;
  assert.deepEqual(w, ["You set this site to Docker, but the collector found PM2 instead.", "You set this site to Caddy, but the collector found Nginx."]);
  assert.deepEqual(describeDetected(d, { runtime: "pm2", proxy: "nginx" }).warnings, []);
  const none = mapDetected({ ...report, docker: false, hints: [], proxy: "none" });
  assert.deepEqual(describeDetected(none, { runtime: "docker", proxy: "caddy" }).warnings, ["You set this site to Docker, but the collector could not find Docker on the server. Run the install command from the dashboard again on that server: it looks for Docker by itself.", "You set this site to Caddy, but the collector found no log of it."]);
});
check("detected: an unknown web server and a site with no proxy chosen never warn about the proxy", () => {
  assert.deepEqual(describeDetected(mapDetected({ ...report, proxy: "unknown", hints: [] }), { runtime: "docker", proxy: "caddy" }).warnings, []);
  assert.deepEqual(describeDetected(mapDetected({ ...report, proxy: "nginx", hints: [] }), { runtime: "docker", proxy: "none" }).warnings, []);
});
check("detected: singular and plural", () => {
  assert.match(describeDetected(mapDetected({ ...report, monitored_containers: 1, hints: [] }), { runtime: "docker", proxy: "caddy" }).found, /Docker \(1 container reported\)/);
  assert.match(describeDetected(mapDetected({ ...report, docker: true, pm2: true, pm2_processes: 1, hints: [] }), { runtime: "docker", proxy: "caddy" }).found, /Docker .* and PM2 \(1 process\)/);
  assert.match(describeDetected(mapDetected({ ...report, docker: false, hints: [] }), { runtime: "pm2", proxy: "none" }).found, /neither Docker nor PM2/);
});

// ---- requests waiting for the owner (the buttons in the chat)
const requestRow = { id: "a1b2c3d4-0000-0000-0000-000000000001", code: "a1b2c3", site_id: "s1", site_name: "Acme", action: "restart_container", target: "web", reason: "It crashed.", minutes_left: 9.6, expires_at: "2026-11-05T12:10:00Z" };
check("request: a good row is read, minutes are whole numbers", () => {
  assert.deepEqual(mapPendingRequest(requestRow), { id: requestRow.id, code: "a1b2c3", siteId: "s1", siteName: "Acme", action: "restart_container", target: "web", reason: "It crashed.", minutesLeft: 10, expiresAt: "2026-11-05T12:10:00Z" });
});
check("request: an action this dashboard does not know is never shown half understood", () => {
  for (const action of ["delete_server", "", "RESTART_CONTAINER", "restart"]) assert.equal(mapPendingRequest({ ...requestRow, action }), null);
  assert.equal(mapPendingRequest(null as never), null);
  assert.equal(mapPendingRequest({ ...requestRow, id: 5 as never }), null);
});
check("request: missing or odd parts get safe values, never undefined", () => {
  const odd = mapPendingRequest({ ...requestRow, code: undefined as never, site_name: undefined as never, reason: 7 as never, minutes_left: -3 })!;
  assert.deepEqual([odd.code, odd.siteName, odd.reason, odd.minutesLeft], ["a1b2c3", "Unknown site", null, 0]);
});
check("answer: the requests of an answer are carried and the unknown ones dropped", () => {
  const answer = mapAgentAnswer({ outcome: "command", reply: "Waiting for you", confidence: null, steps: [], requests: [requestRow, { ...requestRow, action: "nope" }] }, "t");
  assert.equal(answer.outcome, "command");
  assert.deepEqual(answer.requests?.map((r) => r.code), ["a1b2c3"]);
  assert.deepEqual(mapAgentAnswer({ outcome: "answered", reply: "x", confidence: null, steps: [] }, "t").requests, []);
  assert.deepEqual(mapAgentAnswer({ outcome: "answered", reply: "x", confidence: null, steps: [], requests: "nope" as never }, "t").requests, []);
});

// ---- people
check("person: roles and the verified flag are read strictly", () => {
  const row = { id: "p1", name: "Ali", phone: "+923001234567", role: "owner", verified: true, is_self: true, is_member: true };
  assert.deepEqual(mapPerson(row), { id: "p1", name: "Ali", phone: "+923001234567", role: "owner", verified: true, isSelf: true, isMember: true });
  assert.deepEqual(mapPerson({ ...row, role: "root", verified: "yes" as never, is_self: false, is_member: false }), { id: "p1", name: "Ali", phone: "+923001234567", role: "viewer", verified: false });
});

// ---- alert settings
const settingsRow = { approval_timeout_minutes: 30, cpu_percent: 80, ram_percent: 85, disk_percent: 70, slow_response_ms: 800, quiet_hours: { enabled: true, from: "23:00", to: "06:30" } };
check("settings: the server's names become the screen's and back", () => {
  const read = mapAlertSettings(settingsRow);
  assert.deepEqual(read, { approvalTimeoutMinutes: 30, cpuPercent: 80, ramPercent: 85, diskPercent: 70, slowResponseMs: 800, quietHours: { enabled: true, from: "23:00", to: "06:30" } });
  assert.deepEqual(alertSettingsBody(read), settingsRow);
});
check("settings: a half filled number is refused before it is sent, never sent as null", () => {
  const read = mapAlertSettings(settingsRow);
  for (const key of ["approvalTimeoutMinutes", "cpuPercent", "ramPercent", "diskPercent", "slowResponseMs"] as const) {
    assert.throws(() => alertSettingsBody({ ...read, [key]: Number.NaN }), /whole number/);
    assert.throws(() => alertSettingsBody({ ...read, [key]: 12.5 }), /whole number/);
  }
});

// ---- a scan
check("scan: the status is one of the four words, anything else is unknown", () => {
  assert.deepEqual(mapScan({ site_id: "s", site_name: "A", status: "degraded", response_ms: 1800 }), { siteId: "s", siteName: "A", status: "degraded", responseMs: 1800 });
  assert.equal(mapScan({ site_id: "s", site_name: "A", status: "on fire", response_ms: null }).status, "unknown");
  assert.equal(mapScan({ site_id: "s", site_name: "A", status: "down", response_ms: "fast" as never }).responseMs, null);
});

// ---- signing up
check("signup: what is checked before the form is sent", () => {
  assert.equal(validateSignup("ali@example.com", "correct horse", "correct horse"), null);
  for (const email of ["", "ali", "ali@", "ali@example", "a b@example.com", "x".repeat(250) + "@example.com"]) assert.match(validateSignup(email, "correct horse", "correct horse") ?? "", /valid email/);
  assert.match(validateSignup("ali@example.com", "short", "short") ?? "", /at least 8/);
  assert.match(validateSignup("ali@example.com", "x".repeat(73), "x".repeat(73)) ?? "", /at most 72/);
  assert.match(validateSignup("ali@example.com", "        ", "        ") ?? "", /only spaces/);
  assert.match(validateSignup("ali@example.com", "ALI@example.com", "ALI@example.com") ?? "", /same as the email/);
  assert.match(validateSignup("ali@example.com", "correct horse", "correct horsE") ?? "", /not the same/);
});
check("signup: the words after sign-up do not say whether the address was already used", () => {
  assert.equal(signupOutcome(true).kind, "in");
  assert.equal(signupOutcome(false).kind, "check_email");
  assert.doesNotMatch(signupOutcome(false).message, /already|exists|taken/i);
});

// ---- the AI usage page
check("usage: the provider comes from the column, or else from the model's name", () => {
  assert.equal(providerOf("anthropic", "gpt-4o"), "anthropic");
  assert.equal(providerOf(null, "claude-haiku-5-5"), "anthropic");
  assert.equal(providerOf(undefined, "gpt-4o-mini"), "openai");
  assert.equal(providerOf(null, "o3-mini"), "openai");
  assert.equal(providerOf("someone", "llama"), null);
  assert.equal(providerOf(null, null), null);
});
check("usage: totals, groups and one bar per day (quiet days included), only inside the period", () => {
  const now = Date.parse("2026-12-06T12:00:00Z");
  const row = (hoursAgo: number, provider: "openai" | "anthropic" | null, model: string | null, channel: "web" | "whatsapp" | "incident", p: number, c: number, cost = 0, failed = false) => ({
    at: new Date(now - hoursAgo * 3_600_000).toISOString(), provider, model, channel, failed, promptTokens: p, completionTokens: c, costUsd: cost,
  });
  const s = summarizeUsage(
    [row(1, "openai", "gpt-4o-mini", "web", 1000, 100, 0.0002), row(30, "anthropic", "claude-haiku-5-5", "whatsapp", 3000, 300, 0, true), row(50, null, null, "incident", 500, 50), row(24 * 9, "openai", "gpt-4o", "web", 9999, 9)],
    7,
    now,
  );
  // gpt-4o-mini 1000 in, 100 out: 0.00015 + 0.00006; claude-haiku-5-5 3000 in, 300 out: 0.0003 + 0.00015; the unrecorded model has no price.
  assert.equal(s.totals.runs, 3);
  assert.equal(s.totals.tokens, 4950);
  assert.ok(Math.abs(s.totals.inputCostUsd - 0.00045) < 1e-12 && Math.abs(s.totals.outputCostUsd - 0.00021) < 1e-12);
  assert.ok(Math.abs(s.totals.costUsd - 0.00066) < 1e-12);
  assert.equal(s.totals.unpricedRuns, 1);
  assert.deepEqual(s.byProvider.map((g) => [g.key, g.tokens]), [["anthropic", 3300], ["openai", 1100], ["unknown", 550]]);
  assert.deepEqual(s.byModel.map((g) => [g.label, g.provider]), [["claude-haiku-5-5", "anthropic"], ["gpt-4o-mini", "openai"], ["Not recorded", "unknown"]]);
  assert.deepEqual(s.byChannel.map((g) => g.label), ["WhatsApp", "Dashboard chat", "Incident diagnosis"]);
  assert.equal(s.byDay.length, 7);
  assert.equal(s.byDay.reduce((n, d) => n + d.runs, 0), 3);
});
check("usage: cost per provider and model from the price table, the saved cost for a model without a price", () => {
  const now = Date.parse("2026-12-06T12:00:00Z");
  const row = (provider: "openai" | "anthropic", model: string, p: number, c: number, cost = 0) => ({
    at: new Date(now - 3_600_000).toISOString(), provider, model, channel: "web" as const, failed: false, promptTokens: p, completionTokens: c, costUsd: cost,
  });
  const s = summarizeUsage([
    row("anthropic", "claude-opus-5-5", 1_000_000, 100_000), row("anthropic", "claude-sonnet-5-5", 500_000, 50_000),
    row("openai", "gpt-4o", 200_000, 10_000), row("openai", "some-new-model", 1000, 10, 0.5),
  ], 1, now);
  const byKey = Object.fromEntries(s.byModel.map((m) => [m.key, m]));
  assert.equal(byKey["claude-opus-5-5"].inputCostUsd, 4);
  assert.equal(byKey["claude-opus-5-5"].outputCostUsd, 2);
  assert.equal(byKey["claude-sonnet-5-5"].costUsd, 1.5);
  assert.equal(byKey["gpt-4o"].costUsd, 0.6);
  assert.equal(byKey["some-new-model"].costUsd, 0.5); // the saved cost, not split
  const claude = s.byProvider.find((g) => g.key === "anthropic")!;
  const openai = s.byProvider.find((g) => g.key === "openai")!;
  assert.equal(claude.costUsd, 7.5);
  assert.ok(Math.abs(openai.costUsd - 1.1) < 1e-9);
  assert.ok(Math.abs(s.totals.costUsd - 8.6) < 1e-9);
  assert.deepEqual(priceOf("claude-haiku-5-5"), { input: 0.1, output: 0.5 });
  assert.equal(priceOf("llama"), null);
});
check("usage: numbers are short and costs keep small amounts readable", () => {
  assert.equal(compactNumber(1234), "1.2K");
  assert.equal(compactNumber(2_500_000), "2.5M");
  assert.equal(formatUsd(0), "$0");
  assert.equal(formatUsd(0.0041), "$0.0041");
  assert.equal(formatUsd(1.5), "$1.50");
});

// ---- the Agent runs page
check("runs: an action is followed from the request to the result, with a short code and the output", () => {
  const a = mapRunAction({
    id: "3fa9c1d2-aaaa-4bbb-8ccc-000000000001", run_id: "r1", action: "run_command", target: "cmd-1", params: { command: "systemctl reload nginx" }, status: "done", reason: "asked",
    requested_at: "2026-12-06T10:00:00Z", decided_at: "2026-12-06T10:01:00Z", decided_via: "whatsapp", started_at: "2026-12-06T10:01:05Z", finished_at: "2026-12-06T10:01:07Z",
    error: null, result: { output: "exit code 0" },
  });
  assert.equal(a.code, "3fa9c1");
  assert.equal(a.status, "succeeded");
  assert.equal(a.detail, "$ systemctl reload nginx");
  assert.equal(a.decidedVia, "whatsapp");
  assert.equal(a.output, "exit code 0");
  const odd = mapRunAction({ ...({} as never), id: "x", run_id: null, action: "restart_container", target: "web", params: null, status: "pending", reason: null, requested_at: "t", decided_at: null, decided_via: "sms", started_at: null, finished_at: null, error: null, result: null });
  assert.equal(odd.status, "pending_approval");
  assert.equal(odd.decidedVia, null);
  assert.equal(odd.output, null);
});
check("runs: a typed command is handled by code or by the owner, and the part working now follows the last step", () => {
  assert.deepEqual([roleOf("reply", "owner_command:status").agent, roleOf("reply", "owner_command:status").by], ["Command handler", "code"]);
  assert.deepEqual([roleOf("approval", "owner_command:approve").agent, roleOf("approval", "owner_command:approve").by], ["Owner approval", "owner"]);
  assert.equal(roleOf("reply", null).agent, "Reply writer");
  assert.equal(nextStepAfter(undefined), "intent");
  assert.equal(nextStepAfter("intent"), "tool");
  assert.equal(nextStepAfter("rank"), "gate");
  assert.equal(nextStepAfter("critic"), "reply");
});

console.log(failures === 0 ? "\nall passed" : `\n${failures} FAILED`);
process.exit(failures === 0 ? 0 : 1);
