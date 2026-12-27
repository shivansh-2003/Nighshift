"use client";

import { useState, type FormEvent } from "react";
import { toast } from "sonner";
import { PermissionBoxes, readPermissions } from "@/components/contacts";
import { useMe } from "@/components/me";
import { Button, Card, ErrorText, Field, inputClass, PageTitle } from "@/components/ui";
import { ApiError, del, patch, post, type Contact, type Message } from "@/lib/api";
import { dateTime, label } from "@/lib/format";
import { useResource } from "@/lib/hooks";

const masked = (phone: string) => `${phone.slice(0, 3)} ••••• •${phone.slice(-4)}`;

function contactBody(f: FormData) {
  return {
    name: f.get("name"),
    phone_e164: f.get("phone_e164"),
    relationship: f.get("relationship") || null,
    aliases: String(f.get("aliases") ?? "")
      .split(",")
      .map((a) => a.trim())
      .filter(Boolean),
  };
}

/** Where the contact's agreement stands, and what it means. */
function consent(c: Contact, tz: string): [text: string, style: string] {
  switch (c.consent_status) {
    case "accepted":
      return [`${c.name} is your trusted contact`, "text-safe"];
    case "pending":
      return [`Waiting for ${c.name}${c.invitation ? `, until ${dateTime(c.invitation.expires_at, tz)}` : ""}`, "text-warn"];
    case "declined":
      return [`${c.name} said no`, "text-danger"];
    case "expired":
      return [`${c.name} didn't answer in time`, "text-danger"];
    case "revoked":
      return ["This arrangement has ended", "text-danger"];
    case "suspended":
      return [`${c.name}'s number changed, so they must agree again`, "text-danger"];
    default:
      return ["Not invited", "text-warn"];
  }
}

export default function Contacts() {
  const { me } = useMe();
  const { data: contacts, reload } = useResource<Contact[]>("/contacts");
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState<unknown>();

  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setError(undefined);
    try {
      await action();
      setEditing(null);
      await reload();
      return true;
    } catch (e) {
      setError(e);
      return false;
    }
  }

  function invite(c: Contact) {
    const preview = `${me.display_name} has asked you to be their emergency contact on NightShift, a travel safety service. See what this means and choose yes or no: [link]`;
    if (!confirm(`Text this to ${c.name}?\n\n“${preview}”\n\nUntil they accept, ${c.name} can't be alerted.`)) return;
    void run(async () => {
      await post(`/contacts/${c.id}/invite`);
      toast(`Invitation on its way to ${c.name}.`);
    });
  }

  async function remove(contact: Contact) {
    if (!confirm(`Remove ${contact.name}? We won't text them about it.`)) return;
    try {
      await del(`/contacts/${contact.id}`);
      await reload();
    } catch (e) {
      // Still the emergency contact for a journey in progress: ask who takes over.
      const others = contacts?.filter((c) => c.id !== contact.id && c.eligible) ?? [];
      if (e instanceof ApiError && e.status === 409 && others.length) {
        const name = prompt(`${e.message}\n\nType the name of the contact who takes over: ${others.map((c) => c.name).join(", ")}`);
        const replacement = others.find((c) => c.name.toLowerCase() === name?.trim().toLowerCase());
        if (replacement) return void (await run(() => del(`/contacts/${contact.id}?reassign_to=${replacement.id}`)));
      }
      setError(e);
    }
  }

  return (
    <>
      <PageTitle title="Contacts">
        The people to tell if you miss your check-ins. Add a relationship or nickname so you can name them by voice.
      </PageTitle>
      <Card title="Emergency contacts">
        <ErrorText error={error} />
        <ul className="divide-y divide-line">
          {contacts?.map((c) =>
            editing === c.id ? (
              <li key={c.id} className="py-3">
                <ContactForm contact={c} submitText="Save" onSubmit={(f) => run(() => patch(`/contacts/${c.id}`, { ...contactBody(f), traveller_permissions: readPermissions(f) }))} onCancel={() => setEditing(null)} />
              </li>
            ) : (
              <li key={c.id} className="flex flex-wrap items-center gap-3 py-3">
                <span aria-hidden="true" className="flex size-11 shrink-0 items-center justify-center rounded-full bg-card font-semibold text-accent">
                  {c.name.charAt(0).toUpperCase()}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="font-medium">
                    {c.name} {c.relationship && <span className="font-normal text-subtle">· {c.relationship}</span>}
                  </p>
                  <p className="text-subtle">
                    <span className="font-mono">{masked(c.phone_e164)}</span>
                    {c.aliases.length > 0 && ` · also “${c.aliases.join("”, “")}”`}
                  </p>
                  <p className={`text-sm font-medium ${consent(c, me.timezone)[1]}`}>
                    {consent(c, me.timezone)[0]}
                    {!c.eligible && <span className="font-normal text-muted"> · can&apos;t be alerted</span>}
                  </p>
                </div>
                <div className="flex w-full flex-wrap gap-2 sm:w-auto">
                  {c.consent_status !== "accepted" && !c.invitation && <Button onClick={() => invite(c)}>Invite</Button>}
                  {c.invitation && !c.invitation.reminded_at && (
                    <Button variant="secondary" onClick={() => run(() => post(`/contacts/${c.id}/remind`))}>Remind</Button>
                  )}
                  <Button variant="secondary" onClick={() => setEditing(c.id)}>Edit</Button>
                  <Button variant="secondary" onClick={() => remove(c)}>Remove</Button>
                </div>
                <Texts contact={c} tz={me.timezone} />
              </li>
            ),
          )}
          {contacts?.length === 0 && <li className="py-3 text-sm text-subtle">No contacts yet.</li>}
        </ul>
      </Card>
      <Card title="Add a contact">
        <ContactForm submitText="Add contact" onSubmit={(f) => run(() => post("/contacts", contactBody(f)))} />
      </Card>
    </>
  );
}

const KINDS: Record<string, string> = {
  invitation: "Invitation",
  invitation_reminder: "Reminder",
  contact_code: "Verification code",
  welcome: "Welcome",
  missed_checkins_alert: "Missed check-in alert",
  help_alert: "SOS alert",
  closing: "Closing update",
};

/** What we sent this contact, and whether it arrived. Loaded when opened. */
function Texts({ contact, tz }: { contact: Contact; tz: string }) {
  const [open, setOpen] = useState(false);
  const { data: texts, error } = useResource<Message[]>(open ? `/contacts/${contact.id}/messages` : null);
  return (
    <details className="w-full text-sm" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="min-h-8 cursor-pointer text-muted">Texts we sent</summary>
      <ErrorText error={error} />
      <ul className="mt-1 space-y-1">
        {texts?.map((t, i) => (
          <li key={i} className="flex flex-wrap justify-between gap-x-4">
            <span>{KINDS[t.kind] ?? label(t.kind)}</span>
            <span className={t.status === "failed" ? "text-danger" : "text-subtle"}>
              {t.status === "failed" ? "couldn't be delivered: check the number" : label(t.status)} · {dateTime(t.sent_at ?? t.created_at, tz)}
            </span>
          </li>
        ))}
        {texts?.length === 0 && <li className="text-subtle">None yet.</li>}
      </ul>
    </details>
  );
}

function ContactForm({
  contact,
  submitText,
  onSubmit,
  onCancel,
}: {
  contact?: Contact;
  submitText: string;
  onSubmit: (form: FormData) => Promise<boolean>;
  onCancel?: () => void;
}) {
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    if ((await onSubmit(new FormData(form))) && !contact) form.reset();
  }
  return (
    <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
      <Field label="Name">
        <input name="name" required defaultValue={contact?.name} className={inputClass} />
      </Field>
      <Field label="Phone" hint="With country code">
        <input name="phone_e164" type="tel" required defaultValue={contact?.phone_e164} placeholder="+91 98765 43210" className={inputClass} />
      </Field>
      <Field label="Relationship">
        <input name="relationship" defaultValue={contact?.relationship ?? ""} placeholder="sister" className={inputClass} />
      </Field>
      <Field label="Other names" hint="Comma separated">
        <input name="aliases" defaultValue={contact?.aliases.join(", ")} placeholder="didi" className={inputClass} />
      </Field>
      {contact && (
        <div className="sm:col-span-2">
          <p className="mb-1 font-medium">What {contact.name} may get in an alert</p>
          <PermissionBoxes value={contact.traveller_permissions} />
        </div>
      )}
      <div className="flex gap-2 sm:col-span-2">
        <Button type="submit">{submitText}</Button>
        {onCancel && (
          <Button type="button" variant="secondary" onClick={onCancel}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}
