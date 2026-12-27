"use client";

import { MapPin, Phone } from "lucide-react";
import { useCallback, useState } from "react";
import { buttonClass, Card, ErrorText, PageTitle, Skeleton } from "@/components/ui";
import { post, type AlertPage } from "@/lib/api";
import { ago, dateTime } from "@/lib/format";
import { useLinkToken, useNow, usePolling } from "@/lib/hooks";

const ROUGH_M = 500; // the same limit the texts use (web-service/app/domain/location.py)

export default function AlertView() {
  const token = useLinkToken();
  const [seen, setSeen] = useState<{ alert: AlertPage; at: number }>();
  const [error, setError] = useState<unknown>();
  const now = useNow();
  const load = useCallback(async () => {
    if (!token) return;
    try {
      const alert = await post<AlertPage>("/alerts/view", { token });
      setSeen({ alert, at: Date.now() });
      setError(undefined);
    } catch (e) {
      setError(e);
    }
  }, [token]);
  usePolling(load, 30_000, !seen?.alert.ended);

  if (token === "") return <ErrorText error="This link is incomplete. Open it again from the text message." />;
  if (!seen) return error ? <ErrorText error={error} /> : <Skeleton className="h-96" />;
  const { alert: a, at } = seen;
  const name = a.traveller_name;
  if (a.ended) return <PageTitle title="This alert has ended">There is nothing more to see here. You may still want to call {name}.</PageTitle>;

  const when = (iso?: string | null) => dateTime(iso, a.timezone ?? "Asia/Kolkata");
  const place = a.location;
  return (
    <>
      <PageTitle title={a.kind === "help" ? `${name} asked for help` : `${name} hasn't confirmed being safe`}>
        {a.kind === "help" ? when(a.opened_at) : `Our check-in calls went unconfirmed. Alert sent ${when(a.opened_at)}. This doesn't prove ${name} is in danger.`}
      </PageTitle>
      {error != null && <ErrorText error={`Couldn't refresh. This is from ${ago((now - at) / 1000)}.`} />}

      <div className="grid gap-3 sm:grid-cols-2">
        {a.traveller_phone && (
          <a href={`tel:${a.traveller_phone}`} className={buttonClass("primary", "lg")}>
            <Phone size={20} aria-hidden="true" /> Call {name}
          </a>
        )}
        <a href="tel:112" className={buttonClass("danger", "lg")}>
          <Phone size={20} aria-hidden="true" /> Call 112
        </a>
      </div>
      <p className="text-muted">If you think there is danger, call 112. We have not contacted the police.</p>

      <Card title="Last known location">
        {place ? (
          <div className="space-y-3">
            <p>
              {place.label ? `${place.accuracy_m > ROUGH_M ? "Approximate area" : "Near"}: ${place.label}` : place.accuracy_m > ROUGH_M ? "The map shows only an approximate area." : "Open the map to see the place."}
            </p>
            {/* The server's age plus our wait, so a wrong clock on this phone doesn't matter. */}
            <p className="text-muted">Seen {ago(place.age_sec + (now - at) / 1000)}, {when(place.recorded_at)}. {name} may have moved since.</p>
            <a href={`https://www.google.com/maps/search/?api=1&query=${place.lat},${place.lng}`} target="_blank" rel="noreferrer" className={buttonClass("secondary")}>
              <MapPin size={18} aria-hidden="true" /> Open in Maps
            </a>
          </div>
        ) : (
          <p className="text-muted">{a.location_shared ? `We don't have a location for ${name}.` : "Location isn't shared for this journey."}</p>
        )}
      </Card>

      {a.destination && (
        <Card title="The journey">
          <dl className="grid grid-cols-2 gap-4">
            <Fact name="From">{a.origin}</Fact>
            <Fact name="To">{a.destination}</Fact>
            <Fact name="Expected arrival">{when(a.expected_arrival_at)}</Fact>
            <Fact name="Last confirmed safe">{a.last_confirmed_at ? when(a.last_confirmed_at) : "Not on this journey yet"}</Fact>
          </dl>
        </Card>
      )}
      <p className="text-[13px] text-subtle">This page updates every 30 seconds while it is open.</p>
    </>
  );
}

function Fact({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-[13px] text-subtle">{name}</dt>
      <dd className="font-medium">{children}</dd>
    </div>
  );
}
