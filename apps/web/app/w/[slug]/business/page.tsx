import { WorkspaceReady } from "@/components/workspace/context";
import { ProfileView } from "@/components/business/profile-editor";

export const metadata = { title: "Business profile" };

export default function Page() {
  return (
    <WorkspaceReady>
      <ProfileView />
    </WorkspaceReady>
  );
}
