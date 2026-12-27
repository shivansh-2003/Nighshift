"use client";

import { MapPin, MapPinOff } from "lucide-react";
import Link from "next/link";
import { useCallback, useState } from "react";
import { del, put, type Contact, type Journey } from "@/lib/api";
import { ago } from "@/lib/format";
import { useNow, usePolling } from "@/lib/hooks";
import { Button, Card, ErrorText } from "../ui";

const EVERY_MS = 30_000;

/** Sends the position while this page is open, and says plainly who can see it. */
export function LocationSharing({ journey, contact, alerted, onDone }: { journey: Journey; contact: Contact; alerted: boolean; onDone: () => void }) {
  const [sent, setSent] = useState<string>();
  const [problem, setProblem] = useState<"denied" | "failed">();
  const [error, setError] = useState<unknown>();
  const now = useNow();
  const path = `/journeys/${journey.id}/location`;

  // A fresh reading each time, not watchPosition: that stays silent while someone stands still, and the
  // contact would see an ever older time for a position that is still right.
  const send = useCallback(async () => {
    try {
      const { coords, timestamp } = await new Promise<GeolocationPosition>((resolve, reject) =>
        navigator.geolocation.getCurrentPosition(resolve, reject, { enableHighAccuracy: true, timeout: 20_000 }),
      );
      const captured_at = new Date(timestamp).toISOString();
      const { saved } = await put<{ saved: boolean }>(path, { lat: coords.latitude, lng: coords.longitude, accuracy_m: Math.min(coords.accuracy, 100_000), captured_at });
      if (saved) setSent(captured_at);
      setProblem(undefined);
    } catch (e) {
      setProblem((e as GeolocationPositionError).code === 1 ? "denied" : "failed");
    }
  }, [path]);
  usePolling(send, EVERY_MS, Boolean(journey.share_location));

  if (!journey.share_location) {
    return <p className="flex items-center gap-2 text-sm text-muted"><MapPinOff size={18} aria-hidden="true" />Location isn&apos;t shared for this journey.</p>;
  }

  async function stop() {
    setError(undefined);
    try {
      await del(path);
      onDone();
    } catch (e) {
      setError(e);
    }
  }

  const last = sent ?? journey.last_location?.recorded_at as string | undefined;
  const age = last && ago((now - Date.parse(last)) / 1000);
  const offered = contact.traveller_permissions.location;
  const agreed = contact.consent_status === null || contact.contact_permissions.location;
  return (
    <Card title="Your location" actions={<Button variant="secondary" onClick={stop}>Stop sharing</Button>}>
      <div className="space-y-2">
        <p className="flex items-center gap-2 font-medium">
          <MapPin size={18} aria-hidden="true" />
          {problem === "denied" ? "Location is off in your browser" : last ? `Location on, updated ${age}` : problem ? "We can't find your location right now" : "Finding your location…"}
        </p>
        {problem === "denied" && (
          <p className="text-warn">
            {last ? `${contact.name} would only see where you were ${age}.` : `${contact.name} won't see where you are.`} To share it, allow location for this site in your browser.
          </p>
        )}
        {problem === "failed" && last && <p className="text-warn">The last update didn&apos;t work. Trying again.</p>}
        {!contact.eligible ? (
          <p className="text-muted">{contact.name} can&apos;t be alerted, so they can&apos;t see it.</p>
        ) : !offered ? (
          <p className="text-muted">Only you can see it. It&apos;s turned off for {contact.name}, even in an alert. <Link href="/contacts" className="underline">Change this in Contacts</Link></p>
        ) : !agreed ? (
          <p className="text-muted">Only you can see it. {contact.name} chose not to receive locations.</p>
        ) : alerted ? (
          <p className="text-danger">{contact.name} can see your last known location.</p>
        ) : (
          <p className="text-muted"><span>Only you can see it</span>, unless we have to alert {contact.name}.</p>
        )}
        <p className="text-[13px] text-subtle">Keep this page open to keep your location up to date. It stops when your screen locks. Once you stop sharing, you can&apos;t turn it back on for this journey.</p>
        <ErrorText error={error} />
      </div>
    </Card>
  );
}
