"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { Card, PageHeader, buttonClass, outlineButtonClass } from "@/components/ui/card";
import { CopyButton } from "@/components/ui/copy-button";
import { LoadError, Loading } from "@/components/ui/query-state";
import { useToast } from "@/components/ui/toast";
import type { Proxy, Runtime } from "@/types/dashboard";
import { useAddSite, useSite, useVerifySite } from "./hooks";
import { useRole } from "./role";

const RUNTIMES: { value: Runtime; label: string; hint: string }[] = [
  { value: "docker", label: "Docker", hint: "Your site runs in containers." },
  { value: "pm2", label: "PM2", hint: "Your site runs as a Node process under PM2." },
];
const PROXIES: { value: Proxy; label: string }[] = [
  { value: "caddy", label: "Caddy" },
  { value: "nginx", label: "Nginx" },
  { value: "none", label: "None" },
];

const inputClass =
  "w-full rounded-lg border border-foreground/25 bg-transparent px-3 py-2 outline-none focus:border-foreground";

/**
 * Add a website in three steps: enter the domain, publish a DNS TXT record to prove you own it,
 * then copy the collector token (shown once). `resumeSiteId` continues a site that was added
 * earlier but not verified yet.
 */
export function AddSiteFlow({ resumeSiteId }: { resumeSiteId?: string }) {
  const [siteId, setSiteId] = useState<string | null>(resumeSiteId ?? null);
  // Lives only in this component: it is never stored or fetched again once the page is left.
  const [token, setToken] = useState<string | null>(null);
  const { isOwner } = useRole();

  // This page keeps its state while you are away from it. If the site it was working on has been removed since, show an empty
  // form again instead of an error for a site that no longer exists.
  const current = useSite(siteId ?? "", siteId !== null);
  const gone = siteId !== null && current.isError && /not found/i.test(current.error.message);
  const shownSite = gone ? null : siteId;
  const shownToken = gone ? null : token;

  if (!isOwner) {
    return (
      <div className="mx-auto max-w-2xl">
        <PageHeader title="Add a site" />
        <Card>
          <p className="text-sm">Only owners can add sites. Ask an owner of your organization.</p>
        </Card>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-2xl">
      <p className="mb-2 text-sm">
        <Link href="/" className="opacity-70 hover:underline">
          &larr; All sites
        </Link>
      </p>
      <PageHeader title="Add a site" subtitle="You must prove you own the domain before WatchDog monitors it." />
      <Steps current={shownToken ? 3 : shownSite ? 2 : 1} />

      {shownToken && shownSite ? (
        <TokenStep siteId={shownSite} token={shownToken} />
      ) : shownSite ? (
        <VerifyStep siteId={shownSite} onVerified={setToken} />
      ) : (
        <DomainStep onAdded={setSiteId} />
      )}
    </div>
  );
}

function Steps({ current }: { current: number }) {
  const labels = ["Domain", "Verify ownership", "Install collector"];
  return (
    <ol className="mb-6 flex flex-wrap gap-2 text-sm">
      {labels.map((label, index) => {
        const number = index + 1;
        const state = number < current ? "done" : number === current ? "current" : "todo";
        return (
          <li
            key={label}
            aria-current={state === "current" ? "step" : undefined}
            className={`rounded-full border px-3 py-1 ${
              state === "current"
                ? "border-cyan bg-cyan/15 text-cyan"
                : state === "done"
                  ? "border-foreground/40"
                  : "border-foreground/15 opacity-60"
            }`}
          >
            {number}. {label}
            {state === "done" && " ✓"}
          </li>
        );
      })}
    </ol>
  );
}

function DomainStep({ onAdded }: { onAdded: (siteId: string) => void }) {
  const toast = useToast();
  const addSite = useAddSite();
  const [hostname, setHostname] = useState("");
  const [runtime, setRuntime] = useState<Runtime>("docker");
  const [proxy, setProxy] = useState<Proxy>("caddy");

  function submit(event: FormEvent) {
    event.preventDefault();
    if (addSite.isPending || !hostname.trim()) return;
    addSite.mutate(
      { hostname, runtime, proxy },
      {
        onSuccess: (site) => onAdded(site.id),
        onError: (error) => toast.error(error.message),
      },
    );
  }

  return (
    <Card>
      <form onSubmit={submit} className="space-y-4">
        <div className="space-y-1.5">
          <label htmlFor="hostname" className="text-sm font-medium">
            Website domain
          </label>
          <input
            id="hostname"
            type="text"
            inputMode="url"
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            required
            placeholder="shop.example.com"
            value={hostname}
            onChange={(e) => setHostname(e.target.value)}
            className={inputClass}
          />
          <p className="text-xs opacity-60">
            Only the domain, without https:// or a path. You will add a DNS record there in the next step.
          </p>
        </div>
        <fieldset className="space-y-2">
          <legend className="text-sm font-medium">How does your site run?</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {RUNTIMES.map((r) => (
              <label
                key={r.value}
                className={`cursor-pointer rounded-lg border p-3 text-sm ${runtime === r.value ? "border-foreground" : "border-foreground/25"}`}
              >
                <input type="radio" name="runtime" value={r.value} checked={runtime === r.value} onChange={() => setRuntime(r.value)} className="mr-2" />
                <span className="font-medium">{r.label}</span>
                <span className="mt-0.5 block text-xs opacity-60">{r.hint}</span>
              </label>
            ))}
          </div>
        </fieldset>

        <fieldset className="space-y-2">
          <legend className="text-sm font-medium">Web server in front</legend>
          <div className="flex flex-wrap gap-2">
            {PROXIES.map((p) => (
              <label
                key={p.value}
                className={`cursor-pointer rounded-lg border px-3 py-1.5 text-sm ${proxy === p.value ? "border-foreground" : "border-foreground/25"}`}
              >
                <input type="radio" name="proxy" value={p.value} checked={proxy === p.value} onChange={() => setProxy(p.value)} className="mr-2" />
                {p.label}
              </label>
            ))}
          </div>
          <p className="text-xs opacity-60">Used to know where to read access and error logs. You can pick None if you are not sure.</p>
        </fieldset>

        <button type="submit" disabled={addSite.isPending || !hostname.trim()} className={buttonClass}>
          {addSite.isPending ? "Adding..." : "Continue"}
        </button>
      </form>
    </Card>
  );
}

function VerifyStep({ siteId, onVerified }: { siteId: string; onVerified: (token: string) => void }) {
  const toast = useToast();
  const site = useSite(siteId);
  const verify = useVerifySite();

  if (site.isPending) return <Loading />;
  if (site.isError) return <LoadError message="This site could not be found." onRetry={() => site.refetch()} />;

  const { verification } = site.data;
  if (site.data.ownership === "active" || !verification) {
    return (
      <Card className="space-y-3">
        <p className="text-sm">{site.data.hostname} is already verified.</p>
        <Link href={`/sites/${siteId}`} className={buttonClass}>
          Open the site
        </Link>
      </Card>
    );
  }

  function check() {
    verify.mutate(siteId, {
      onSuccess: (result) => onVerified(result.token),
      onError: (error) => toast.error(error.message),
    });
  }

  return (
    <Card className="space-y-5">
      <p className="text-sm">
        Add this <strong>TXT record</strong> to the DNS settings of <strong>{site.data.hostname}</strong> (at your domain
        provider, such as Cloudflare, Namecheap or GoDaddy). It can take a few minutes to appear.
      </p>

      <RecordRow label="Type" value="TXT" />
      <RecordRow label="Name / Host" value={verification.recordName} />
      <RecordRow label="Value" value={verification.recordValue} />

      <p className="text-xs opacity-60">
        Some providers add your domain at the end of the name by themselves. If so, enter only{" "}
        <code className="rounded bg-foreground/10 px-1">_watchdog</code> plus the subdomain part.
      </p>

      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={check} disabled={verify.isPending} className={buttonClass}>
          {verify.isPending ? "Checking DNS..." : "Verify now"}
        </button>
        <Link href="/" className={outlineButtonClass}>
          Do it later
        </Link>
      </div>
    </Card>
  );
}

function RecordRow({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="mb-1 text-xs font-medium uppercase tracking-wide opacity-60">{label}</p>
      <div className="flex items-center gap-2">
        <code className="min-w-0 flex-1 rounded-lg bg-foreground/10 px-3 py-2 text-sm break-all">{value}</code>
        <CopyButton value={value} />
      </div>
    </div>
  );
}

function TokenStep({ siteId, token }: { siteId: string; token: string }) {
  const router = useRouter();
  const { data: site } = useSite(siteId);
  const [saved, setSaved] = useState(false);

  const apiUrl = process.env.NEXT_PUBLIC_API_URL ?? "https://your-watchdog-api";
  const envFile = [
    `API_URL=${apiUrl}`,
    `COLLECTOR_TOKEN=${token}`,
    `SITE_URL=${site?.url ?? "https://your-domain"}`,
    "COLLECT_INTERVAL_SEC=30",
  ].join("\n");
  const siteUrl = site?.url ?? "https://your-domain";
  const installCommand = `curl -fsSL ${apiUrl}/collector/install.sh | sudo WD_API_URL='${apiUrl}' WD_TOKEN='${token}' WD_SITE_URL='${siteUrl}' sh`;

  return (
    <Card className="space-y-5">
      <div className="rounded-lg border border-amber-500/50 bg-amber-500/10 p-3 text-sm">
        <strong>Domain verified.</strong> Copy the collector token now. For your safety it is shown only once; if you lose
        it you can create a new one in Settings.
      </div>

      <div>
        <p className="mb-1 text-xs font-medium uppercase tracking-wide opacity-60">Collector token</p>
        <div className="flex items-center gap-2">
          <code className="min-w-0 flex-1 rounded-lg bg-foreground/10 px-3 py-2 text-sm break-all">{token}</code>
          <CopyButton value={token} />
        </div>
      </div>

      <div>
        <p className="mb-1 text-xs font-medium uppercase tracking-wide opacity-60">Install on your server (one command)</p>
        <div className="flex items-start gap-2">
          <pre className="min-w-0 flex-1 overflow-x-auto rounded-lg bg-foreground/10 px-3 py-2 text-xs whitespace-pre-wrap break-all">{installCommand}</pre>
          <CopyButton value={installCommand} label="Copy" />
        </div>
        <p className="mt-2 text-xs opacity-60">
          Log in to your server (SSH), paste this and press Enter. It installs the collector, saves the settings privately and keeps it running, also
          after a reboot. The site turns green here within a minute. The command contains your token, so do not share it.
        </p>
      </div>

      <details className="text-xs">
        <summary className="cursor-pointer opacity-70">Install by hand instead</summary>
        <div className="mt-2 flex items-start gap-2">
          <pre className="min-w-0 flex-1 overflow-x-auto rounded-lg bg-foreground/10 px-3 py-2 text-xs">{envFile}</pre>
          <CopyButton value={envFile} label="Copy all" />
        </div>
        <p className="mt-2 opacity-60">
          Put this in a file named <code className="rounded bg-foreground/10 px-1">.env</code> next to the collector and start it with{" "}
          <code className="rounded bg-foreground/10 px-1">python -m collector</code>.
        </p>
      </details>

      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={saved} onChange={(e) => setSaved(e.target.checked)} className="size-4" />I have saved the token
      </label>

      <button type="button" disabled={!saved} onClick={() => router.replace(`/sites/${siteId}`)} className={buttonClass}>
        Go to the site
      </button>
    </Card>
  );
}
