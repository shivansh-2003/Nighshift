"use client";

import { ChevronRight, Keyboard, Mic } from "lucide-react";
import Link from "next/link";
import { useCallback } from "react";
import { LiveJourneyCard } from "@/components/journey/LiveJourneyCard";
import { useMe } from "@/components/me";
import { buttonClass, Card, PageTitle, Skeleton, StatusBadge } from "@/components/ui";
import type { Contact, JourneySummary, Page } from "@/lib/api";
import { dateTime } from "@/lib/format";
import { useJourneyStream, useResource } from "@/lib/hooks";

export default function Dashboard() {
  const { me } = useMe();
  const tz = me.timezone;
  const active = useResource<JourneySummary | null>("/journeys/active");
  const upcoming = useResource<Page>("/journeys?status=scheduled");
  const history = useResource<Page>("/journeys?status=history");
  const contacts = useResource<Contact[]>("/contacts");
  const reloadAll = useCallback(() => {
    void active.reload();
    void upcoming.reload();
    void history.reload();
  }, [active.reload, upcoming.reload, history.reload]); // eslint-disable-line react-hooks/exhaustive-deps
  useJourneyStream(reloadAll);
  const j = active.data;

  return (
    <>
      <PageTitle title={`Hello, ${me.display_name.split(" ")[0]}`} />
      {contacts.data?.length === 0 && (
        <Link href="/contacts" className="flex min-h-14 items-center justify-between gap-3 rounded-lg border border-dashed border-confirmed px-4 py-3">
          <span><strong className="text-confirmed">Add your first contact.</strong> A journey can&apos;t start without one.</span>
          <ChevronRight aria-hidden="true" className="shrink-0" />
        </Link>
      )}
      {j ? (
        <LiveJourneyCard key={j.id} journey={j} contacts={contacts.data ?? []} tz={tz} onDone={reloadAll} />
      ) : j === null ? (
        <Card className="rounded-xl py-10 text-center">
          <Link href="/journeys/new" aria-label="Start a journey by voice or typing" className="mx-auto flex size-20 items-center justify-center rounded-full bg-accent text-on-accent shadow-glow">
            <Mic size={32} aria-hidden="true" />
          </Link>
          <p className="mt-5 text-xl font-semibold">Heading somewhere tonight?</p>
          <p className="mt-1 text-muted">No journey in progress.</p>
          <div className="mt-5 flex flex-wrap justify-center gap-2">
            <Link href="/journeys/new" className={buttonClass("primary", "lg")}>Start a journey</Link>
            <Link href="/journeys/new" className={buttonClass("ghost", "lg")}>
              <Keyboard size={18} aria-hidden="true" />Type instead
            </Link>
          </div>
        </Card>
      ) : (
        <Skeleton className="h-72" />
      )}
      <JourneyList title="Upcoming" empty="Nothing scheduled." items={upcoming.data?.items} when={(x) => `Starts ${dateTime(x.start_at, tz)}`} />
      <JourneyList title="History" empty="Your finished journeys will show here." items={history.data?.items.filter((x) => x.id !== j?.id)} when={(x) => dateTime(x.completed_at ?? x.cancelled_at ?? x.escalated_at ?? x.created_at, tz)} />
    </>
  );
}

function JourneyList({ title, items, when, empty }: { title: string; items?: JourneySummary[]; empty: string; when: (j: JourneySummary) => string }) {
  return (
    <Card title={title}>
      {items?.length ? (
        <ul className="divide-y divide-line">
          {items.map((j) => (
            <li key={j.id}>
              <Link href={`/journeys/${j.id}`} className="flex min-h-14 items-center justify-between gap-3 py-2 hover:text-accent">
                <span className="min-w-0">
                  <span className="block truncate font-medium">{j.origin_label} → {j.destination_label}</span>
                  <span className="block text-[13px] text-subtle">{when(j)}</span>
                </span>
                <StatusBadge status={j.status} />
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-subtle">{empty}</p>
      )}
    </Card>
  );
}
