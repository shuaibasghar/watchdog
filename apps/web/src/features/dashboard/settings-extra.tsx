"use client";

import { useState, type FormEvent } from "react";
import { Card, buttonClass, outlineButtonClass } from "@/components/ui/card";
import { LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { useToast } from "@/components/ui/toast";
import type { AlertSettings, Person, SiteDetail } from "@/types/dashboard";
import {
  useAddPerson,
  useRemovePerson,
  useSaveSettings,
  useSetAllowedTargets,
  useSetPersonRole,
  useSettings,
  usePeople,
  useSite,
} from "./hooks";
import { VerifyPhone } from "./verify-phone";

const inputClass =
  "w-full rounded-lg border border-foreground/25 bg-transparent px-3 py-2 text-sm outline-none focus:border-foreground";

/** WhatsApp numbers that get alerts, and who may approve actions. */
export function PeopleCard() {
  const toast = useToast();
  const people = usePeople();
  const add = useAddPerson();
  const remove = useRemovePerson();
  const setRole = useSetPersonRole();
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [role, setRoleValue] = useState<Person["role"]>("viewer");

  function submit(event: FormEvent) {
    event.preventDefault();
    add.mutate(
      { name, phone, role },
      {
        onSuccess: () => {
          setName("");
          setPhone("");
          toast.success("Person added.");
        },
        onError: (error) => toast.error(error.message),
      },
    );
  }

  const fail = (error: Error) => toast.error(error.message);

  return (
    <Card>
      <h2 className="mb-1 font-semibold">People and roles</h2>
      <p className="mb-4 text-xs opacity-60">
        <strong>Owners</strong> get alerts and can approve actions. <strong>Viewers</strong> only get alerts.
      </p>

      {people.isPending && <Loading />}
      {people.isError && <LoadError onRetry={() => people.refetch()} />}
      {people.isSuccess && (
        <ul className="divide-y divide-foreground/10">
          {people.data.map((person) => (
            <li key={person.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <div className="min-w-0">
                <p className="font-medium">{person.name}</p>
                <p className="flex flex-wrap items-center gap-2 text-xs opacity-60">
                  {person.phone || "Your number from your profile"}
                  <Badge tone={person.verified ? "green" : "amber"}>{person.verified ? "Verified" : "Not verified"}</Badge>
                </p>
                {!person.verified && !person.isSelf && (
                  <div className="mt-2">
                    <VerifyPhone personId={person.id} label="Verify" />
                  </div>
                )}
              </div>
              <div className="flex items-center gap-2">
                <label className="sr-only" htmlFor={`role-${person.id}`}>
                  Role of {person.name}
                </label>
                <select
                  id={`role-${person.id}`}
                  value={person.role}
                  disabled={setRole.isPending}
                  onChange={(e) => setRole.mutate({ id: person.id, role: e.target.value as Person["role"] }, { onError: fail })}
                  className="rounded-lg border border-foreground/25 bg-background px-2 py-1 text-sm"
                >
                  <option value="owner">Owner</option>
                  <option value="viewer">Viewer</option>
                </select>
                <button
                  type="button"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(person.id, { onError: fail })}
                  className="text-xs underline opacity-70 hover:opacity-100"
                >
                  Remove
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={submit} className="mt-4 grid gap-2 border-t border-foreground/10 pt-4 sm:grid-cols-[1fr_1fr_auto_auto]">
        <label className="sr-only" htmlFor="person-name">
          Name
        </label>
        <input id="person-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" maxLength={80} required className={inputClass} />
        <label className="sr-only" htmlFor="person-phone">
          WhatsApp number
        </label>
        <input id="person-phone" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+923001234567" inputMode="tel" required className={inputClass} />
        <label className="sr-only" htmlFor="person-role">
          Role
        </label>
        <select id="person-role" value={role} onChange={(e) => setRoleValue(e.target.value as Person["role"])} className="rounded-lg border border-foreground/25 bg-background px-2 py-2 text-sm">
          <option value="viewer">Viewer</option>
          <option value="owner">Owner</option>
        </select>
        <button type="submit" disabled={add.isPending} className={buttonClass}>
          {add.isPending ? "Adding..." : "Add"}
        </button>
      </form>
    </Card>
  );
}

type NumberKey = "approvalTimeoutMinutes" | "cpuPercent" | "ramPercent" | "diskPercent" | "slowResponseMs";
// The ranges are the ones the server accepts (apps/api/app/alert_settings.py).
const FIELDS: { key: NumberKey; label: string; unit: string; hint: string; min: number; max: number }[] = [
  { key: "approvalTimeoutMinutes", label: "Approval timeout", unit: "minutes", hint: "A request nobody answers expires after this long (1 to 120).", min: 1, max: 120 },
  { key: "cpuPercent", label: "CPU alert at", unit: "%", hint: "Alert when CPU stays above this (50 to 100).", min: 50, max: 100 },
  { key: "ramPercent", label: "Memory alert at", unit: "%", hint: "Alert when memory stays above this (50 to 100).", min: 50, max: 100 },
  { key: "diskPercent", label: "Disk alert at", unit: "%", hint: "Alert when the disk is fuller than this (50 to 100).", min: 50, max: 100 },
  { key: "slowResponseMs", label: "Slow response", unit: "ms", hint: "A site slower than this is marked Degraded (200 to 60000).", min: 200, max: 60_000 },
];

/** Alert limits, approval timeout and quiet hours. */
export function AlertSettingsCard() {
  const settings = useSettings();
  return (
    <Card>
      <h2 className="mb-1 font-semibold">Alerts and approvals</h2>
      <p className="mb-4 text-xs opacity-60">When WatchDog tells you something, and how long a request waits for you.</p>
      {settings.isPending && <Loading />}
      {settings.isError && <LoadError onRetry={() => settings.refetch()} />}
      {settings.isSuccess && <AlertForm initial={settings.data} />}
    </Card>
  );
}

function AlertForm({ initial }: { initial: AlertSettings }) {
  const toast = useToast();
  const save = useSaveSettings();
  const [draft, setDraft] = useState<AlertSettings>(initial);

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate(draft, {
      onSuccess: () => toast.success("Settings saved."),
      onError: (error) => toast.error(error.message),
    });
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2">
        {FIELDS.map((f) => (
          <div key={f.key} className="space-y-1">
            <label htmlFor={f.key} className="text-sm font-medium">
              {f.label} <span className="font-normal opacity-60">({f.unit})</span>
            </label>
            <input
              id={f.key}
              type="number"
              inputMode="numeric"
              min={f.min}
              max={f.max}
              value={Number.isNaN(draft[f.key]) ? "" : draft[f.key]}
              onChange={(e) => setDraft({ ...draft, [f.key]: e.target.valueAsNumber })}
              className={inputClass}
            />
            <p className="text-xs opacity-60">{f.hint}</p>
          </div>
        ))}
      </div>

      <fieldset className="space-y-2 border-t border-foreground/10 pt-4">
        <legend className="text-sm font-medium">Quiet hours</legend>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={draft.quietHours.enabled}
            onChange={(e) => setDraft({ ...draft, quietHours: { ...draft.quietHours, enabled: e.target.checked } })}
            className="size-4"
          />
          Do not send WhatsApp warnings at night
        </label>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <label htmlFor="quiet-from">From</label>
          <input
            id="quiet-from"
            type="time"
            disabled={!draft.quietHours.enabled}
            value={draft.quietHours.from}
            onChange={(e) => setDraft({ ...draft, quietHours: { ...draft.quietHours, from: e.target.value } })}
            className="rounded-lg border border-foreground/25 bg-transparent px-2 py-1 disabled:opacity-50"
          />
          <label htmlFor="quiet-to">to</label>
          <input
            id="quiet-to"
            type="time"
            disabled={!draft.quietHours.enabled}
            value={draft.quietHours.to}
            onChange={(e) => setDraft({ ...draft, quietHours: { ...draft.quietHours, to: e.target.value } })}
            className="rounded-lg border border-foreground/25 bg-transparent px-2 py-1 disabled:opacity-50"
          />
        </div>
        <p className="text-xs opacity-60">A site that goes down is still reported during quiet hours. Only warnings wait.</p>
      </fieldset>

      <button type="submit" disabled={save.isPending} className={buttonClass}>
        {save.isPending ? "Saving..." : "Save"}
      </button>
    </form>
  );
}

/** Which containers or processes an action may touch, for one verified site. */
export function AllowlistEditor({ siteId }: { siteId: string }) {
  const toast = useToast();
  const site = useSite(siteId);
  const save = useSetAllowedTargets();

  if (site.isPending) return <Loading label="Loading..." />;
  if (site.isError) return <LoadError onRetry={() => site.refetch()} />;
  return <AllowlistChecks site={site.data} onSave={(targets) => save.mutate({ siteId, targets }, {
    onSuccess: () => toast.success("Allowed list saved."),
    onError: (error) => toast.error(error.message),
  })} saving={save.isPending} />;
}

function AllowlistChecks({ site, onSave, saving }: { site: SiteDetail; onSave: (targets: string[]) => void; saving: boolean }) {
  const [selected, setSelected] = useState<string[]>(site.allowedTargets);
  const changed = selected.length !== site.allowedTargets.length || selected.some((t) => !site.allowedTargets.includes(t));

  // The collector does not report containers or processes yet, so the owner types the names an action may touch.
  if (site.services.length === 0) {
    return <NamesEditor site={site} onSave={onSave} saving={saving} />;
  }

  return (
    <div className="space-y-2">
      <p className="text-sm font-medium">Actions may touch only</p>
      <ul className="space-y-1">
        {site.services.map((s) => (
          <li key={s.name}>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={selected.includes(s.name)}
                onChange={(e) => setSelected(e.target.checked ? [...selected, s.name] : selected.filter((n) => n !== s.name))}
                className="size-4"
              />
              {s.name} <Badge tone="gray">{s.kind === "container" ? "container" : "pm2"}</Badge>
            </label>
          </li>
        ))}
      </ul>
      <button type="button" disabled={!changed || saving} onClick={() => onSave(selected)} className={outlineButtonClass}>
        {saving ? "Saving..." : "Save allowed list"}
      </button>
    </div>
  );
}

/** Same rule as the API and the policy check: letters, digits, _ . - and a letter or digit first. */
const NAME_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$/;
const MAX_NAMES = 20;

function NamesEditor({ site, onSave, saving }: { site: SiteDetail; onSave: (targets: string[]) => void; saving: boolean }) {
  const [names, setNames] = useState<string[]>(site.allowedTargets);
  const [draft, setDraft] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const changed = names.length !== site.allowedTargets.length || names.some((n, i) => n !== site.allowedTargets[i]);
  const kind = site.runtime === "docker" ? "container" : "PM2 process";

  function add(event: FormEvent) {
    event.preventDefault();
    const name = draft.trim();
    if (!NAME_PATTERN.test(name)) {
      setProblem("Use only letters, digits, _ . and -, and start with a letter or digit.");
      return;
    }
    if (names.includes(name)) {
      setProblem("That name is already in the list.");
      return;
    }
    if (names.length >= MAX_NAMES) {
      setProblem(`At most ${MAX_NAMES} names.`);
      return;
    }
    setProblem(null);
    setNames([...names, name]);
    setDraft("");
  }

  return (
    <div className="space-y-2">
      <p className="text-sm font-medium">Actions may touch only these {kind}s</p>
      {names.length === 0 ? (
        <p className="text-xs opacity-60">None yet. Until you add one, no action can be asked for.</p>
      ) : (
        <ul className="flex flex-wrap gap-2">
          {names.map((name) => (
            <li key={name} className="inline-flex items-center gap-1 rounded-full border border-foreground/25 py-0.5 pr-1 pl-3 text-sm">
              {name}
              <button type="button" aria-label={`Remove ${name}`} onClick={() => setNames(names.filter((n) => n !== name))} className="rounded-full px-1.5 text-base leading-none opacity-70 hover:opacity-100">
                &times;
              </button>
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={add} className="flex flex-wrap gap-2">
        <label className="sr-only" htmlFor={`name-${site.id}`}>
          {kind} name
        </label>
        <input id={`name-${site.id}`} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={`${kind} name, exactly as it is`} maxLength={63} className={`${inputClass} max-w-xs`} />
        <button type="submit" className={outlineButtonClass}>
          Add
        </button>
      </form>
      {problem && (
        <p role="alert" className="text-xs text-red-600 dark:text-red-400">
          {problem}
        </p>
      )}
      <button type="button" disabled={!changed || saving} onClick={() => onSave(names)} className={outlineButtonClass}>
        {saving ? "Saving..." : "Save allowed list"}
      </button>
    </div>
  );
}
