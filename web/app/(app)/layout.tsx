import type { ReactNode } from "react";
import { AppNav } from "@/components/journey/AppNav";
import { MeProvider } from "@/components/me";

export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <MeProvider>
      <AppNav />
      <main className="px-4 pt-4 pb-40 lg:pt-10 lg:pb-16 lg:pl-60">
        <div className="mx-auto max-w-[720px] space-y-6">{children}</div>
      </main>
    </MeProvider>
  );
}
