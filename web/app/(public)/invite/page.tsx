"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { PERMISSIONS, PermissionBoxes, readPermissions, type Permission } from "@/components/contacts";
import { Button, Card, ErrorText, Field, inputClass, PageTitle, Skeleton } from "@/components/ui";
import { post, type Invite } from "@/lib/api";
import { useLinkToken } from "@/lib/hooks";

const OVER = {
  declined: (name: string) => ["You said no", `NightShift won't alert you about ${name}. You don't need to do anything else.`],
  expired: (name: string) => ["This invitation has expired", `Ask ${name} to send a new one if you still want to help.`],
  ended: (name: string) => ["This arrangement has ended", `NightShift won't alert you about ${name} any more.`],
};

export default function InvitePage() {
  const token = useLinkToken();
  const [invite, setInvite] = useState<Invite>();
  const [codeSent, setCodeSent] = useState(false);
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);

  const run = useCallback(async (action: () => Promise<Invite | void>) => {
    setBusy(true);
    setError(undefined);
    try {
      const now = await action();
      if (now) setInvite(now);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }, []);
  useEffect(() => {
    // Opening the page only reads: it is never a yes.
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetching on mount is the point
    if (token) void run(() => post<Invite>("/invites/view", { token }));
  }, [token, run]);

  if (token === "") return <ErrorText error="This link is incomplete. Open it again from the text message." />;
  if (!invite) return error ? <ErrorText error={error} /> : <Skeleton className="h-96" />;
  const name = invite.traveller_name;

  const sendCode = () =>
    run(async () => {
      await post("/invites/code", { token });
      setCodeSent(true);
    });
  function accept(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const f = new FormData(event.currentTarget);
    if (!codeSent) return void sendCode();
    void run(() => post<Invite>("/invites/accept", { token, code: String(f.get("code")).trim(), permissions: readPermissions(f) }));
  }

  if (invite.state === "accepted") {
    const agreed = (Object.keys(PERMISSIONS) as Permission[]).filter((p) => invite.agreed?.[p]);
    return (
      <>
        <PageTitle title={`You're an emergency contact for ${name}`}>
          We&apos;ll only message you if {name} misses check-ins or asks for help.
        </PageTitle>
        <Card title="What you agreed to receive">
          <ul className="list-disc space-y-1 pl-5">
            <li>A text when something is wrong</li>
            {agreed.map((p) => <li key={p}>{PERMISSIONS[p]}</li>)}
          </ul>
        </Card>
        <Card title="Change your mind">
          <p className="mb-4 text-muted">You can stop at any time with this same link. {name} will be told.</p>
          <ErrorText error={error} />
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => confirm(`Stop being an emergency contact for ${name}? They will be told.`) && run(() => post<Invite>("/invites/withdraw", { token }))}
          >
            Stop being {name}&apos;s contact
          </Button>
        </Card>
      </>
    );
  }
  if (invite.state !== "open") {
    const [title, text] = OVER[invite.state](name);
    return <PageTitle title={title}>{text}</PageTitle>;
  }

  const decline = (unknown_person: boolean) => run(() => post<Invite>("/invites/decline", { token, unknown_person }));
  return (
    <>
      <PageTitle title={`${name} wants you as an emergency contact`}>
        {invite.traveller_phone_last4 && (
          <>Their number ends in <strong className="font-mono text-text">{invite.traveller_phone_last4}</strong>. Not sure it&apos;s them? Ask {name} before you answer.</>
        )}
      </PageTitle>
      <Card title="What this means">
        <dl className="space-y-3">
          <Point title="Why you">{name} chose you as someone to tell if a journey goes wrong. NightShift is a travel safety service.</Point>
          <Point title="When you'll hear from us">Only if {name} misses check-in calls or asks for help. Never about ordinary journeys.</Point>
          <Point title="What we ask of you">Try to reach {name}, and call 112 if you think there is danger.</Point>
          <Point title="What this is not">You can&apos;t track {name}, and you aren&apos;t promising to be available at all times.</Point>
          <Point title="How to stop">Open this same link at any time.</Point>
        </dl>
      </Card>
      <Card title="What you'll receive in an alert">
        <form onSubmit={accept} className="space-y-4">
          <PermissionBoxes
            value={{ calls: true, journey: true, location: true }}
            note={(p) => (invite.offered[p] ? null : `${name} hasn't turned this on, so you won't get it for now.`)}
          />
          {codeSent && (
            <Field label="Code" hint="We texted 6 digits to your phone, to check that it's yours.">
              <input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="\s*[0-9]{6}\s*" title="6 digits" required autoFocus className={`${inputClass} font-mono`} />
            </Field>
          )}
          <ErrorText error={error} />
          <div className="flex flex-wrap gap-2">
            <Button type="submit" size="lg" disabled={busy}>{codeSent ? "Confirm" : "Accept"}</Button>
            {codeSent && <Button type="button" variant="ghost" disabled={busy} onClick={sendCode}>Send a new code</Button>}
          </div>
        </form>
      </Card>
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" disabled={busy} onClick={() => decline(false)}>Decline</Button>
        <Button
          variant="ghost"
          disabled={busy}
          onClick={() => confirm("Tell NightShift you don't know this person? They won't be able to invite this number again.") && decline(true)}
        >
          I don&apos;t know this person
        </Button>
      </div>
    </>
  );
}

function Point({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="font-medium">{title}</dt>
      <dd className="text-muted">{children}</dd>
    </div>
  );
}
