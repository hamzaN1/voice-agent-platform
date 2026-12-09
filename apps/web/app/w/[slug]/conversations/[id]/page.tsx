import { WorkspaceReady } from "@/components/workspace/context";
import { ConversationDetailView } from "@/components/conversations/views";

export const metadata = { title: "Conversation" };

export default function Page() {
  return (
    <WorkspaceReady>
      <ConversationDetailView />
    </WorkspaceReady>
  );
}
