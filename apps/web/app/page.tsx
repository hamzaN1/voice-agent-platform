import { Suspense } from "react";
import { HomeRedirect } from "./home-redirect";

export default function Home() {
  return (
    <Suspense>
      <HomeRedirect />
    </Suspense>
  );
}
