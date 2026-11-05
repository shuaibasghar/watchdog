import { SiteDetailView } from "@/features/dashboard/site-detail";

export default async function SitePage(props: PageProps<"/sites/[id]">) {
  const { id } = await props.params;
  return <SiteDetailView id={id} />;
}
