"use client";

import { Home, LogOut, Plus, Settings, Users } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback } from "react";
import { post, type JourneySummary } from "@/lib/api";
import { useJourneyStream, useNow, useResource } from "@/lib/hooks";
import { Mark, Wordmark } from "../brand";

const NAV = [
  ["/dashboard", "Home", Home],
  ["/journeys/new", "New journey", Plus],
  ["/contacts", "Contacts", Users],
  ["/settings", "Settings", Settings],
] as const;

async function signOut() {
  await post("/auth/sign-out");
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- full reload drops all signed-in state
  window.location.assign("/sign-in");
}

/** A left rail on desktop; a bottom tab bar (New raised in the middle) on phones. */
export function AppNav() {
  const pathname = usePathname();
  const [home, create, contacts, settings] = NAV;
  return (
    <>
      <nav aria-label="Main" className="fixed inset-y-0 left-0 hidden w-60 flex-col gap-1 border-r border-line bg-surface/60 p-4 lg:flex">
        <Link href="/" aria-label="NightShift landing page" className="mb-6 px-3 pt-2"><Wordmark /></Link>
        {NAV.map(([href, text, Icon]) => (
          <Link
            key={href}
            href={href}
            aria-current={pathname === href ? "page" : undefined}
            className="flex min-h-12 items-center gap-3 rounded-md px-3 text-muted hover:bg-card hover:text-text aria-[current=page]:bg-card aria-[current=page]:font-medium aria-[current=page]:text-accent"
          >
            <Icon size={20} strokeWidth={1.75} aria-hidden="true" /> {text}
          </Link>
        ))}
        <button onClick={signOut} className="mt-auto flex min-h-12 items-center gap-3 rounded-md px-3 text-muted hover:text-text">
          <LogOut size={20} strokeWidth={1.75} aria-hidden="true" /> Sign out
        </button>
      </nav>

      <header className="flex items-center justify-between px-4 pt-4 lg:hidden">
        <Link href="/" aria-label="NightShift landing page"><Mark /></Link>
        <button onClick={signOut} aria-label="Sign out" className="flex size-12 items-center justify-center text-muted">
          <LogOut size={20} strokeWidth={1.75} aria-hidden="true" />
        </button>
      </header>

      <nav aria-label="Tabs" className="fixed inset-x-0 bottom-0 z-20 border-t border-line bg-surface/90 pb-[env(safe-area-inset-bottom)] backdrop-blur-lg lg:hidden">
        <div className="mx-auto grid max-w-md grid-cols-4">
          {[home, create, contacts, settings].map(([href, text, Icon]) => (
            <Link
              key={href}
              href={href}
              aria-current={pathname === href ? "page" : undefined}
              className="flex min-h-16 flex-col items-center justify-center gap-1 text-[13px] text-subtle aria-[current=page]:text-accent"
            >
              {href === create[0] ? (
                <span className="-mt-8 flex size-14 items-center justify-center rounded-full bg-accent text-on-accent shadow-glow">
                  <Icon size={26} aria-hidden="true" />
                </span>
              ) : (
                <Icon size={22} strokeWidth={1.75} aria-hidden="true" />
              )}
              {href === create[0] ? "New" : text}
            </Link>
          ))}
        </div>
      </nav>
      <LiveStrip />
    </>
  );
}

/** While a journey is being monitored, a slim strip links back to it from other screens. */
function LiveStrip() {
  const pathname = usePathname();
  const { data: j, reload } = useResource<JourneySummary | null>("/journeys/active");
  const refresh = useCallback(() => void reload(), [reload]);
  useJourneyStream(refresh);
  const now = useNow();
  if (!j || pathname === "/dashboard" || pathname === `/journeys/${j.id}`) return null;
  const minutes = j.next_checkin_at ? Math.max(0, Math.ceil((new Date(j.next_checkin_at).getTime() - now) / 60_000)) : null;
  return (
    <Link
      href={`/journeys/${j.id}`}
      className="fixed inset-x-3 bottom-[calc(5.5rem+env(safe-area-inset-bottom))] z-10 flex min-h-11 items-center gap-3 rounded-full bg-card px-4 text-sm shadow-glow lg:inset-x-auto lg:top-4 lg:right-4 lg:bottom-auto"
    >
      <span className={`size-2.5 rounded-full ${j.status === "escalated" ? "bg-danger" : "bg-accent"}`} aria-hidden="true" />
      <span className="truncate">To {j.destination_label}</span>
      <span className="ml-auto shrink-0 font-mono text-muted">{minutes === null ? "open" : `check-in ${minutes} min`}</span>
    </Link>
  );
}
