"use client";

import { useState } from "react";
import { CopyButton } from "@/components/ui/copy-button";
import { buildInstallCommand } from "@/lib/install-command";
import { Checkbox } from "@/components/ui/checkbox";

/**
 * The install command for a server, with two choices that are OFF until the owner turns them on: letting the collector run approved
 * restarts and redeploys, and learning once how the app is deployed (so "redeploy the whole app" and "rollback" can be asked for).
 */
export function InstallCommand({ token, siteUrl, heading = "Install on your server (one command)" }: { token: string; siteUrl: string; heading?: string }) {
  const apiUrl = process.env.NEXT_PUBLIC_API_URL ?? "https://your-watchdog-api";
  const [allowActions, setAllowActions] = useState(false);
  const [learnDeployment, setLearnDeployment] = useState(false);
  const [allowCodeRead, setAllowCodeRead] = useState(false);
  const command = buildInstallCommand({ apiUrl, token, siteUrl, allowActions, learnDeployment, allowCodeRead });

  return (
    <div className="space-y-3">
      <div>
        <p className="mb-1 text-xs font-medium uppercase tracking-wide opacity-60">{heading}</p>
        <div className="flex items-start gap-2">
          <pre className="min-w-0 flex-1 overflow-x-auto rounded-lg bg-foreground/10 px-3 py-2 text-xs whitespace-pre-wrap break-all">{command}</pre>
          <CopyButton value={command} label="Copy" />
        </div>
      </div>

      <fieldset className="space-y-2 text-xs">
        <legend className="mb-1 font-medium opacity-70">Optional, off until you choose</legend>
        <Checkbox align="start" checked={learnDeployment} onChange={setLearnDeployment}>
          <span className="text-xs"><strong>Learn how my app is deployed</strong> (Docker Compose). It reads your project folder once and writes runbooks to redeploy the whole app and roll it back to the earlier
            version. They run only after you approve, as the owner of the project folder, never as root.</span>
        </Checkbox>
        <Checkbox align="start" checked={allowActions} onChange={setAllowActions}>
          <span className="text-xs"><strong>Let the collector run actions I approve</strong> (restart, redeploy, rollback). Nothing runs without your approval, and the switches in Settings still apply.</span>
        </Checkbox>
        <Checkbox align="start" checked={allowCodeRead} onChange={setAllowCodeRead}>
          <span className="text-xs"><strong>Let the assistant read my code</strong> (read only). It can list, read and search files inside your project folders to explain an error. It never shows .env files, keys or certificates, and
            hides passwords and tokens. You also switch it on for the site in Settings.</span>
        </Checkbox>
      </fieldset>
    </div>
  );
}
