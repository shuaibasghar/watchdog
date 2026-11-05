import { IncidentDetail } from "@/features/dashboard/incident-detail";

export default async function IncidentPage(props: PageProps<"/incidents/[id]">) {
  const { id } = await props.params;
  return <IncidentDetail id={id} />;
}
