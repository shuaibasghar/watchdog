import { Activity, ClipboardCheck, LayoutGrid, MessageCircle, ScrollText, Settings, Sparkles, TriangleAlert, Workflow, type LucideIcon } from "lucide-react";
import { WatchDogLoader } from "@/components/ui/loader";

/** The icons of the side menu (lucide). Decoration only: the words next to them carry the meaning. */
const ICONS = {
  sites: LayoutGrid,
  incidents: TriangleAlert,
  approvals: ClipboardCheck,
  audit: ScrollText,
  runs: Workflow,
  usage: Sparkles,
  whatsapp: MessageCircle,
  live: Activity,
  settings: Settings,
} satisfies Record<string, LucideIcon>;

export type NavIconName = keyof typeof ICONS;

export function NavIcon({ name, className = "size-[18px]" }: { name: NavIconName; className?: string }) {
  const Icon = ICONS[name];
  return <Icon aria-hidden strokeWidth={2.1} className={`shrink-0 ${className}`} />;
}

/** The logo: the same little watchdog as the loader, calmer (the ring turns slowly, the ears wag now and then). */
export function LogoMark({ size = 40 }: { size?: number }) {
  return <WatchDogLoader size={size} calm />;
}
