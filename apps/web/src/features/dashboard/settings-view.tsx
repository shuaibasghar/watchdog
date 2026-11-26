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
import { usePeople, useRemoveSite, useRotateToken, useSetActions, useSetDeploys, useSites } from "./hooks";
import { LiveNotice } from "./live-notice";
import { useRole } from "./role";
import { VerifyPhone } from "./verify-phone";
import { AlertSettingsCard, AllowlistEditor, PeopleCard } from "./settings-extra";

export function SettingsView() {
  const { session } = useSession();
  const { tenant, profile } = useOnboarding();
  const sites = useSites();
  const people = usePeople();
  const { isOwner } = useRole();
  const self = people.data?.find((p) => p.isSelf);
  const phoneVerified = Boolean(self?.verified || profile?.phoneVerified);

  return (
    // A disabled fieldset switches off every button and field inside it, which is how viewers get a read-only page.
    <fieldset disabled={!isOwner} className="contents">
    <div className="max-w-3xl space-y-8">
      <PageHeader title="Settings" subtitle={isOwner ? undefined : "Read only: only owners can change settings."} />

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
          <dd className="flex flex-wrap items-center gap-2">
            {profile?.phone ?? <span className="text-dim">No number added</span>}
            {profile?.phone && <Badge tone={phoneVerified ? "green" : "amber"}>{phoneVerified ? "Verified" : "Not verified"}</Badge>}
          </dd>
        </dl>
        {!phoneVerified && self && profile?.phone && (
          <div className="mt-4 space-y-2 border-t border-foreground/10 pt-4">
            <p className="text-sm">
              Confirm your number with a code. Until then you cannot approve actions on WhatsApp.
            </p>
            <VerifyPhone personId={self.id} label="Send me a code" />
          </div>
        )}
      </Card>

      <LiveNotice>A phone code cannot be sent by WhatsApp yet, because WhatsApp sending is not built. Everything else on this page is real.</LiveNotice>

      <PeopleCard />

      <AlertSettingsCard />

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
    </div>
    </fieldset>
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
        {!verified && <Badge tone="gray">Not verified</Badge>}
      </div>

      {verified && <DetectedNote site={site} />}

      <div className="mt-4 flex items-center justify-between gap-4 border-t border-foreground/10 pt-4">
        <div className="text-sm">
          <p className="font-medium">Allow actions</p>
          <p className="text-xs opacity-60">{verified ? "Let WatchDog ask you to approve a restart. Redeploy and rollback have their own switch below." : "Verify the domain first."}</p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={site.actionsEnabled}
          aria-label={`Allow actions on ${site.name}`}
          disabled={!verified || setActions.isPending}
          onClick={toggleActions}
          className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-40 ${
            site.actionsEnabled ? "bg-green-600" : "bg-foreground/30"
          }`}
        >
          <span
            aria-hidden
            className={`absolute top-0.5 left-0.5 size-5 rounded-full bg-white transition-transform ${
              site.actionsEnabled ? "translate-x-5" : ""
            }`}
          />
        </button>
      </div>

      {verified && site.actionsEnabled && (
        <div className="mt-4 flex items-center justify-between gap-4 border-t border-foreground/10 pt-4">
          <div className="text-sm">
            <p className="font-medium">Allow redeploy and rollback</p>
            <p className="text-xs opacity-60">
              Runs the commands you wrote in the collector&apos;s deploy file on your server. Off until you turn it on, and each one still needs your approval.
            </p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={site.deploysEnabled}
            aria-label={`Allow redeploy and rollback on ${site.name}`}
            disabled={setDeploys.isPending}
            onClick={toggleDeploys}
            className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-40 ${
              site.deploysEnabled ? "bg-green-600" : "bg-foreground/30"
            }`}
          >
            <span
              aria-hidden
              className={`absolute top-0.5 left-0.5 size-5 rounded-full bg-white transition-transform ${
                site.deploysEnabled ? "translate-x-5" : ""
              }`}
            />
          </button>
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
            Collector: run <code className="rounded bg-foreground/10 px-1">python -m collector</code> on the server with the
            token below in its .env file.
          </p>
          {token && (
            <div className="rounded-lg border border-amber-500/50 bg-amber-500/10 p-3 text-sm">
              <p className="mb-2">
                New collector token. It is shown only once, and the old one has stopped working. Put it in the .env file on
                your server.
              </p>
              <div className="flex items-center gap-2">
                <code className="min-w-0 flex-1 rounded bg-foreground/10 px-2 py-1 text-xs break-all">{token}</code>
                <CopyButton value={token} />
                <button type="button" onClick={() => setToken(null)} className="text-xs underline">
                  Hide
                </button>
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
