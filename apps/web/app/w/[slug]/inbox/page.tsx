import { WorkspaceReady } from "@/components/workspace/context";
import { InboxView } from "@/components/conversations/views";

export const metadata = { title: "Inbox" };

export default function Page() {
  return (
    <WorkspaceReady>
      <InboxView />
    </WorkspaceReady>
  );
}
