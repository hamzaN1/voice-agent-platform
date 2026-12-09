import { WorkspaceReady } from "@/components/workspace/context";
import { EmployeesView } from "@/components/employees/list";

export const metadata = { title: "Employees" };

export default function Page() {
  return (
    <WorkspaceReady>
      <EmployeesView />
    </WorkspaceReady>
  );
}
