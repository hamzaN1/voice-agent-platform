import { WorkspaceReady } from "@/components/workspace/context";
import { SettingsView } from "@/components/workspace/settings";

export const metadata = { title: "Settings" };

export default function SettingsPage() {
  return (
    <WorkspaceReady>
      <SettingsView />
    </WorkspaceReady>
  );
}
