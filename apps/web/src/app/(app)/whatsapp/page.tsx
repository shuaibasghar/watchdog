import { WhatsAppLive } from "@/features/dashboard/whatsapp-live";
import { WhatsAppPreview } from "@/features/dashboard/whatsapp-preview";

export default function WhatsAppPage() {
  return (
    <div className="space-y-8">
      <WhatsAppLive />
      <WhatsAppPreview />
    </div>
  );
}
