"use client";

import { useState, type FormEvent } from "react";
import { Button, Card, ErrorText, Field, inputClass, PageTitle } from "@/components/ui";
import { ApiError, del, patch, post, type Contact } from "@/lib/api";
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

export default function Contacts() {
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

  async function remove(contact: Contact) {
    if (!confirm(`Remove ${contact.name}?`)) return;
    try {
      await del(`/contacts/${contact.id}`);
      await reload();
    } catch (e) {
      // Still the emergency contact for a journey in progress: ask who takes over.
      const others = contacts?.filter((c) => c.id !== contact.id) ?? [];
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
                <ContactForm contact={c} submitText="Save" onSubmit={(f) => run(() => patch(`/contacts/${c.id}`, contactBody(f)))} onCancel={() => setEditing(null)} />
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
                </div>
                <div className="flex gap-2">
                  <Button variant="secondary" onClick={() => setEditing(c.id)}>Edit</Button>
                  <Button variant="secondary" onClick={() => remove(c)}>Remove</Button>
                </div>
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
