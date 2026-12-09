import { WorkspaceReady } from "@/components/workspace/context";
import { ConversationsView } from "@/components/conversations/views";

export const metadata = { title: "Conversations" };

export default function Page() {
  return (
    <WorkspaceReady>
      <ConversationsView />
    </WorkspaceReady>
  );
}
