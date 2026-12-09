import { Suspense } from "react";
import { Logo } from "@/components/logo";
import { CreateWorkspaceForm } from "./create-workspace-form";

export const metadata = { title: "Set up your business" };

export default function OnboardingPage() {
  return (
    <main className="flex flex-1 flex-col items-center gap-8 px-4 py-12">
      <Logo />
      <div className="w-full max-w-lg">
        <Suspense>
          <CreateWorkspaceForm />
        </Suspense>
      </div>
    </main>
  );
}
