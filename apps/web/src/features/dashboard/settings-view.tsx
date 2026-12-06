"use client";

import { useState } from "react";
import { Card, PageHeader, buttonClass, outlineButtonClass } from "@/components/ui/card";
import { CopyButton } from "@/components/ui/copy-button";
import { LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { useToast } from "@/components/ui/toast";
import { useSession } from "@/features/auth/use-session";
import { useOnboarding } from "@/features/onboarding/use-onboarding";
import type { Site } from "@/types/dashboard";
import { describeDetected } from "@/lib/detected";
import { usePeople, useRemoveSite, useRotateToken, useSetActions, useSetCodeAccess, useSetCollectorPaused, useSetDeploys, useSites } from "./hooks";
import { CleanDatabaseCard } from "./clean-database";
import { InstallCommand } from "./install-command";
import { AiModelCard, AlertSettingsCard, AllowlistEditor, ChangeNumber, PeopleCard } from "./settings-extra";
import { Switch } from "@/components/ui/checkbox";

export function SettingsView() {
  const { session } = useSession();
  const { tenant, profile } = useOnboarding();
  const sites = useSites();
  const people = usePeople();
  const self = people.data?.find((p) => p.isSelf);
  const number = self?.phone || profile?.phone || "";

  return (
    <div className="max-w-3xl space-y-8">
      <PageHeader title="Settings" />

      <Card>
        <h2 className="mb-3 font-semibold">Your account</h2>
        <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[10rem_1fr]">
          <dt className="opacity-60">Name</dt>
          <dd>{profile?.fullName}</dd>
          <dt className="opacity-60">Email</dt>
          <dd>{session?.user.email}</dd>
          <dt className="opacity-60">Organization</dt>
          <dd>{tenant?.name}</dd>
          <dt className="opacity-60">WhatsApp</dt>
          <dd className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {number || <span className="text-dim">No number added</span>}
            {self && <ChangeNumber personId={self.id} current={number} label={number ? "Change number" : "Add number"} />}
          </dd>
        </dl>
      </Card>

      <PeopleCard />

      <AlertSettingsCard />

      <AiModelCard />

      <section>
        <h2 className="mb-1 text-lg font-semibold">Sites</h2>
        <p className="mb-3 text-sm opacity-70">
          Restart, redeploy and rollback are <strong>off</strong> for every site until you turn them on. Even when on,
          each action still needs your approval.
        </p>
        {sites.isPending && <Loading />}
        {sites.isError && <LoadError onRetry={() => sites.refetch()} />}
        {sites.isSuccess && (
          <ul className="space-y-3">
            {sites.data.map((site) => (
              <li key={site.id}>
                <SiteSettings site={site} />
              </li>
            ))}
          </ul>
        )}
      </section>

      <CleanDatabaseCard />
    </div>
  );
}

/** What the collector found on the server, and where that differs from what was chosen when the site was added. */
function DetectedNote({ site }: { site: Site }) {
  const { found, warnings } = describeDetected(site.detected, { runtime: site.runtime, proxy: site.proxy });
  return (
    <div className="mt-3 text-xs">
      <p className="opacity-70">{found}</p>
      {warnings.length > 0 && (
        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-amber-700 dark:text-amber-400">
          {warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function SiteSettings({ site }: { site: Site }) {
  const toast = useToast();
  const setActions = useSetActions();
  const setDeploys = useSetDeploys();
  const setCode = useSetCodeAccess();
  const setPaused = useSetCollectorPaused();
  const rotate = useRotateToken();
  const remove = useRemoveSite();
  const [token, setToken] = useState<string | null>(null);
  const [asking, setAsking] = useState<"rotate" | "remove" | null>(null);
  const verified = site.ownership === "active";

  function toggleActions() {
    setActions.mutate(
      { siteId: site.id, enabled: !site.actionsEnabled },
      {
        onSuccess: (updated) => toast.success(updated.actionsEnabled ? "Actions turned on." : "Actions turned off."),
        onError: (error) => toast.error(error.message),
      },
    );
  }

  function toggleCode() {
    setCode.mutate(
      { siteId: site.id, enabled: !site.codeAccess },
      {
        onSuccess: (updated) => toast.success(updated.codeAccess ? "The assistant may read your code now." : "The assistant can no longer read your code."),
        onError: (error) => toast.error(error.message),
      },
    );
  }

  function togglePaused() {
    setPaused.mutate(
      { siteId: site.id, paused: !site.collectorPaused },
      {
        onSuccess: (updated) =>
          toast.success(
            updated.collectorPaused
              ? "Collector paused. Nothing it sends is stored now, and no offline alarm opens."
              : "Collector resumed. New data arrives within a minute.",
          ),
        onError: (error) => toast.error(error.message),
      },
    );
  }

  function toggleDeploys() {
    setDeploys.mutate(
      { siteId: site.id, enabled: !site.deploysEnabled },
      {
        onSuccess: (updated) => toast.success(updated.deploysEnabled ? "Redeploy and rollback turned on." : "Redeploy and rollback turned off."),
        onError: (error) => toast.error(error.message),
      },
    );
  }

  function rotateToken() {
    rotate.mutate(site.id, {
      onSuccess: (result) => {
        setToken(result.token);
        setAsking(null);
      },
      onError: (error) => {
        setAsking(null);
        toast.error(error.message);
      },
    });
  }

  function removeSite() {
    remove.mutate(site.id, {
      onSuccess: () => toast.success(`${site.hostname} was removed.`),
      onError: (error) => {
        setAsking(null);
        toast.error(error.message);
      },
    });
  }

  return (
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-semibold">{site.name}</p>
          <p className="text-xs opacity-60">{site.hostname}</p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {!verified && <Badge tone="gray">Not verified</Badge>}
          {site.collectorPaused && <Badge tone="amber">⏸ Collector paused</Badge>}
        </div>
      </div>

      {verified && <DetectedNote site={site} />}

      {verified && (
        <div className="mt-4 flex items-center justify-between gap-4 border-t border-foreground/10 pt-4">
          <div className="text-sm">
            <p className="font-medium">
              Collector {site.collectorPaused ? <span className="text-amber-800">paused</span> : <span className="text-emerald-800">running</span>}
            </p>
            <p className="text-xs opacity-60">
              On: the collector sends data and it is stored. Off: paused to save database space, so nothing it sends is stored (no new samples, logs
              or alarms) and the site shows its last known state. Turn it on again to resume; data comes back within a minute.
            </p>
          </div>
          <Switch checked={!site.collectorPaused} label={`Collector of ${site.name} running`} busy={setPaused.isPending} onChange={() => togglePaused()} />
        </div>
      )}

      <div className="mt-4 flex items-center justify-between gap-4 border-t border-foreground/10 pt-4">
        <div className="text-sm">
          <p className="font-medium">Allow actions</p>
          <p className="text-xs opacity-60">{verified ? "Let WatchDog ask you to approve a restart. Redeploy and rollback have their own switch below." : "Verify the domain first."}</p>
        </div>
        <Switch checked={site.actionsEnabled} label={`Allow actions on ${site.name}`} disabled={!verified} busy={setActions.isPending} onChange={() => toggleActions()} />
      </div>

      {verified && site.actionsEnabled && (
        <div className="mt-4 flex items-center justify-between gap-4 border-t border-foreground/10 pt-4">
          <div className="text-sm">
            <p className="font-medium">Allow redeploy and rollback</p>
            <p className="text-xs opacity-60">
              Runs the commands you wrote in the collector&apos;s deploy file on your server. Off until you turn it on, and each one still needs your approval.
            </p>
          </div>
          <Switch checked={site.deploysEnabled} label={`Allow redeploy and rollback on ${site.name}`} busy={setDeploys.isPending} onChange={() => toggleDeploys()} />
        </div>
      )}

      {verified && (
        <div className="mt-4 flex items-center justify-between gap-4 border-t border-foreground/10 pt-4">
          <div className="text-sm">
            <p className="font-medium">Let the assistant read my code</p>
            <p className="text-xs opacity-60">
              Read only, inside your project folders. It never shows .env files, keys or certificates, and hides passwords and tokens. What it reads is sent to the AI model to answer you.
              The collector also has to allow it (install command: &quot;Let the assistant read my code&quot;).
            </p>
          </div>
          <Switch checked={site.codeAccess} label={`Let the assistant read the code of ${site.name}`} busy={setCode.isPending} onChange={() => toggleCode()} />
        </div>
      )}

      {verified && site.actionsEnabled && (
        <div className="mt-4 border-t border-foreground/10 pt-4">
          <AllowlistEditor siteId={site.id} />
        </div>
      )}

      {verified && (
        <div className="mt-4 space-y-3 border-t border-foreground/10 pt-4">
          <p className="text-xs opacity-60">
            The collector is installed on the server with one command. Create a new token below to get that command again (for a new server, or to
            update the collector).
          </p>
          {token && (
            <div className="rounded-lg border border-amber-500/50 bg-amber-500/10 p-3 text-sm">
              <p className="mb-2">
                New collector token. It is shown only once, and the old one has stopped working. Run the command below on your server.
              </p>
              <div className="flex items-center gap-2">
                <code className="min-w-0 flex-1 rounded bg-foreground/10 px-2 py-1 text-xs break-all">{token}</code>
                <CopyButton value={token} />
                <button type="button" onClick={() => setToken(null)} className="text-xs underline">
                  Hide
                </button>
              </div>
              <div className="mt-3">
                <InstallCommand token={token} siteUrl={site.url} />
              </div>
            </div>
          )}

          {asking === "rotate" ? (
            <Confirm
              text="Create a new token? The collector stops sending data until you update its .env file."
              yes="Create new token"
              busy={rotate.isPending}
              onYes={rotateToken}
              onNo={() => setAsking(null)}
            />
          ) : asking === "remove" ? (
            <Confirm
              text={`Remove ${site.hostname} and all its data? This cannot be undone.`}
              yes="Remove site"
              busy={remove.isPending}
              onYes={removeSite}
              onNo={() => setAsking(null)}
            />
          ) : (
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => setAsking("rotate")} className={outlineButtonClass}>
                Rotate collector token
              </button>
              <button type="button" onClick={() => setAsking("remove")} className={`${outlineButtonClass} text-red-600 dark:text-red-400`}>
                Remove site
              </button>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function Confirm({
  text,
  yes,
  busy,
  onYes,
  onNo,
}: {
  text: string;
  yes: string;
  busy: boolean;
  onYes: () => void;
  onNo: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <span>{text}</span>
      <button type="button" disabled={busy} onClick={onYes} className={buttonClass}>
        {busy ? "Please wait..." : yes}
      </button>
      <button type="button" disabled={busy} onClick={onNo} className={outlineButtonClass}>
        Cancel
      </button>
    </div>
  );
}
