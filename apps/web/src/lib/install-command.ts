/**
 * The one command that installs the collector on a server. Pure, so it can be checked without a browser.
 *
 * Every value is put inside single quotes. The token and the site address come from WatchDog itself, but nothing is ever left to chance in
 * a command that is pasted into a root shell.
 */
export type InstallOptions = {
  apiUrl: string;
  token: string;
  siteUrl: string;
  /** Let the collector run restarts, redeploys and rollbacks that the owner approves (WD_ACTIONS=1). Off unless chosen. */
  allowActions?: boolean;
  /** Learn once how the app is deployed and write the runbooks (WD_RUNBOOKS=1). Off unless chosen. */
  learnDeployment?: boolean;
  /** Let the assistant read the website's code (WD_CODE=1). Off unless chosen. */
  allowCodeRead?: boolean;
};

const quote = (value: string): string => `'${value.replace(/'/g, `'\\''`)}'`;

export function buildInstallCommand(o: InstallOptions): string {
  const settings = [`WD_API_URL=${quote(o.apiUrl)}`, `WD_TOKEN=${quote(o.token)}`, `WD_SITE_URL=${quote(o.siteUrl)}`];
  if (o.allowActions) settings.push("WD_ACTIONS=1");
  if (o.learnDeployment) settings.push("WD_RUNBOOKS=1");
  if (o.allowCodeRead) settings.push("WD_CODE=1");
  return `curl -fsSL ${o.apiUrl}/collector/install.sh | sudo ${settings.join(" ")} sh`;
}
