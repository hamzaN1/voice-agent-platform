import { WorkspaceReady } from "@/components/workspace/context";
import { NewEmployeeWizard } from "@/components/employees/new";

export const metadata = { title: "New employee" };

export default function Page() {
  return (
    <WorkspaceReady>
      <NewEmployeeWizard />
    </WorkspaceReady>
  );
}
