import { WorkspaceReady } from "@/components/workspace/context";
import { EmployeeDetail } from "@/components/employees/detail";

export const metadata = { title: "Employee" };

export default function Page() {
  return (
    <WorkspaceReady>
      <EmployeeDetail />
    </WorkspaceReady>
  );
}
