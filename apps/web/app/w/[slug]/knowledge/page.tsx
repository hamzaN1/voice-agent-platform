import { KnowledgeView } from "@/components/knowledge/view";
import { WorkspaceReady } from "@/components/workspace/context";

export const metadata = { title: "Knowledge" };

export default function Page() {
  return (
    <WorkspaceReady>
      <KnowledgeView />
    </WorkspaceReady>
  );
}
