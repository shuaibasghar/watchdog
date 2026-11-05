import { AddSiteFlow } from "@/features/dashboard/add-site-flow";

export default async function ResumeSitePage(props: PageProps<"/sites/new/[id]">) {
  const { id } = await props.params;
  return <AddSiteFlow resumeSiteId={id} />;
}
