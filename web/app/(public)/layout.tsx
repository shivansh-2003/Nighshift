import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Wordmark } from "@/components/brand";

// For contacts, who have no account. The link in their text is their only key, so it must never leak in a Referer.
export const metadata: Metadata = { title: "NightShift", referrer: "no-referrer", robots: { index: false } };

export default function PublicLayout({ children }: { children: ReactNode }) {
  return (
    <main className="mx-auto max-w-[560px] space-y-6 px-4 py-8">
      <Wordmark />
      {children}
      <p className="text-center text-[13px] text-subtle">
        NightShift is not an emergency service. In immediate danger? <a href="tel:112" className="underline">Call 112</a>.
      </p>
    </main>
  );
}
