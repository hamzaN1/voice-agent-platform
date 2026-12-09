import { WorkspaceReady } from "@/components/workspace/context";
import { Overview } from "@/components/workspace/overview";

export default function WorkspaceHome() {
  return (
    <WorkspaceReady>
      <Overview />
    </WorkspaceReady>
  );
}
