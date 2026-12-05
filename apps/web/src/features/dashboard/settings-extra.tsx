"use client";

import { useState, type FormEvent } from "react";
import { Card, buttonClass, outlineButtonClass } from "@/components/ui/card";
import { LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { useToast } from "@/components/ui/toast";
import type { AiProviderId, AiSettings, AlertSettings, SiteDetail } from "@/types/dashboard";
import {
  useAddPerson,
  useAiSettings,
  useRemovePerson,
  useSaveAiSettings,
  useSaveSettings,
  useSetAllowedTargets,
  useSettings,
  usePeople,
  useSite,
  useUpdatePerson,
} from "./hooks";

const inputClass =
  "w-full rounded-lg border border-slate-400 bg-white shadow-sm transition px-3 py-2 text-sm outline-none focus:border-indigo-500 focus:ring-4 focus:ring-indigo-100";

/** Change a WhatsApp number in place: one field, Save and Cancel. Used for your own number and for the people you added. */
export function ChangeNumber({ personId, current, label = "Change number", onDone }: { personId: string; current: string; label?: string; onDone?: () => void }) {
  const toast = useToast();
  const update = useUpdatePerson();
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(current);

  function save(event: FormEvent) {
    event.preventDefault();
    if (update.isPending || !value.trim()) return;
    update.mutate(
      { id: personId, phone: value },
      {
        onSuccess: () => {
          setEditing(false);
          toast.success("Number saved.");
          onDone?.();
        },
        onError: (error) => toast.error(error.message),
      },
    );
  }

  if (!editing) {
    return (
      <button
        type="button"
        onClick={() => {
          setValue(current);
          setEditing(true);
        }}
        className="text-xs underline opacity-70 hover:opacity-100"
      >
        {label}
      </button>
    );
  }
  return (
    <form onSubmit={save} className="flex flex-wrap items-center gap-2">
      <label className="sr-only" htmlFor={`number-${personId}`}>
        WhatsApp number
      </label>
      <input
        id={`number-${personId}`}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder="+923001234567"
        inputMode="tel"
        autoFocus
        required
        className="w-44 rounded-lg border border-slate-400 bg-white shadow-sm transition px-2 py-1 text-sm outline-none focus:border-indigo-500 focus:ring-4 focus:ring-indigo-100"
      />
      <button type="submit" disabled={update.isPending} className={buttonClass}>
        {update.isPending ? "Saving..." : "Save"}
      </button>
      <button type="button" disabled={update.isPending} onClick={() => setEditing(false)} className={outlineButtonClass}>
        Cancel
      </button>
    </form>
  );
}

/** WhatsApp numbers that get alerts. Everyone listed is confirmed as soon as the number is saved. */
export function PeopleCard() {
  const toast = useToast();
  const people = usePeople();
  const add = useAddPerson();
  const remove = useRemovePerson();
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");

  function submit(event: FormEvent) {
    event.preventDefault();
    add.mutate(
      { name, phone },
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
      <h2 className="mb-1 font-semibold">People</h2>
      <p className="mb-4 text-xs opacity-60">Everyone here gets WhatsApp alerts. You can change a number or remove a person at any time.</p>

      {people.isPending && <Loading />}
      {people.isError && <LoadError onRetry={() => people.refetch()} />}
      {people.isSuccess && (
        <ul className="divide-y divide-foreground/10">
          {people.data.map((person) => (
            <li key={person.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <div className="min-w-0">
                <p className="font-medium">
                  {person.name}
                  {person.isSelf && <span className="ml-2 text-xs font-normal text-dim">you</span>}
                </p>
                <p className="text-xs opacity-60">{person.phone || "No number added"}</p>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                {(person.isSelf || !person.isMember) && (
                  <ChangeNumber personId={person.id} current={person.phone} label={person.phone ? "Change number" : "Add number"} />
                )}
                {!person.isSelf && !person.isMember && (
                  <button
                    type="button"
                    disabled={remove.isPending}
                    onClick={() => remove.mutate(person.id, { onError: fail })}
                    className="text-xs underline opacity-70 hover:opacity-100"
                  >
                    Remove
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={submit} className="mt-4 grid gap-2 border-t border-foreground/10 pt-4 sm:grid-cols-[1fr_1fr_auto]">
        <label className="sr-only" htmlFor="person-name">
          Name
        </label>
        <input id="person-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" maxLength={80} required className={inputClass} />
        <label className="sr-only" htmlFor="person-phone">
          WhatsApp number
        </label>
        <input id="person-phone" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+923001234567" inputMode="tel" required className={inputClass} />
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
const OTHER_MODEL = "__other__";

/** The assistant's language model: the provider and the model are chosen here, the API keys live in the server's .env and are never shown. */
export function AiModelCard() {
  const ai = useAiSettings();
  return (
    <Card>
      <h2 className="mb-1 font-semibold">Assistant model</h2>
      <p className="mb-4 text-xs opacity-60">
        Which AI answers your questions in the chat and on WhatsApp. The API keys are read from the server&apos;s .env file (OPENAI_API_KEY, ANTHROPIC_API_KEY); they are never shown or typed here.
      </p>
      {ai.isPending && <Loading />}
      {ai.isError && <LoadError onRetry={() => ai.refetch()} />}
      {ai.isSuccess && <AiForm key={`${ai.data.provider}/${ai.data.model}`} initial={ai.data} />}
    </Card>
  );
}

function AiForm({ initial }: { initial: AiSettings }) {
  const toast = useToast();
  const save = useSaveAiSettings();
  const [provider, setProvider] = useState<AiProviderId>(initial.provider);
  const known = (id: AiProviderId) => initial.providers.find((p) => p.id === id)?.models ?? [];
  const [choice, setChoice] = useState(known(initial.provider).includes(initial.model) ? initial.model : OTHER_MODEL);
  const [custom, setCustom] = useState(known(initial.provider).includes(initial.model) ? "" : initial.model);
  const current = initial.providers.find((p) => p.id === provider);
  const model = choice === OTHER_MODEL ? custom.trim() : choice;
  const changed = provider !== initial.provider || model !== initial.model;

  function pickProvider(next: AiProviderId) {
    setProvider(next);
    setChoice(known(next)[0] ?? OTHER_MODEL);
    setCustom("");
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate(
      { provider, model },
      { onSuccess: () => toast.success("Assistant model saved."), onError: (error) => toast.error(error.message) },
    );
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1">
          <label htmlFor="ai-provider" className="text-sm font-medium">Provider</label>
          <select id="ai-provider" value={provider} onChange={(e) => pickProvider(e.target.value as AiProviderId)} className={inputClass}>
            {initial.providers.map((p) => (
              <option key={p.id} value={p.id}>{p.label}{p.configured ? "" : " (no key on the server)"}</option>
            ))}
          </select>
          {current && !current.configured && <p className="text-xs text-amber-600">Add {current.keyEnv} to the server&apos;s .env and restart the API, then it can be used.</p>}
        </div>
        <div className="space-y-1">
          <label htmlFor="ai-model" className="text-sm font-medium">Model</label>
          <select id="ai-model" value={choice} onChange={(e) => setChoice(e.target.value)} className={inputClass}>
            {known(provider).map((m) => (
              <option key={m} value={m}>{m}</option>
            ))}
            <option value={OTHER_MODEL}>Other (type the model name)</option>
          </select>
        </div>
      </div>
      {choice === OTHER_MODEL && (
        <div className="space-y-1">
          <label htmlFor="ai-custom" className="text-sm font-medium">Model name</label>
          <input id="ai-custom" value={custom} onChange={(e) => setCustom(e.target.value)} placeholder="the exact name from the provider" maxLength={80} className={inputClass} />
          <p className="text-xs opacity-60">Any name the provider accepts. If it is wrong, the assistant will say it could not answer.</p>
        </div>
      )}
      <button type="submit" disabled={save.isPending || !changed || !model || !current?.configured} className={buttonClass}>
        {save.isPending ? "Saving..." : "Save model"}
      </button>
    </form>
  );
}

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
            className="rounded-lg border border-slate-400 bg-white shadow-sm transition px-2 py-1 disabled:opacity-50"
          />
          <label htmlFor="quiet-to">to</label>
          <input
            id="quiet-to"
            type="time"
            disabled={!draft.quietHours.enabled}
            value={draft.quietHours.to}
            onChange={(e) => setDraft({ ...draft, quietHours: { ...draft.quietHours, to: e.target.value } })}
            className="rounded-lg border border-slate-400 bg-white shadow-sm transition px-2 py-1 disabled:opacity-50"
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
