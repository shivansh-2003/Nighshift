"use client";

import Link from "next/link";
import type { Contact } from "@/lib/api";

/** What an alert may include besides the text. It is shared only if the traveller offers it and the contact agrees. */
export const PERMISSIONS = {
  calls: "An automated call after the text",
  journey: "Start, destination, expected arrival and last safe check-in",
  location: "Last known location, during an alert only",
};
export type Permission = keyof typeof PERMISSIONS;
const NAMES = Object.keys(PERMISSIONS) as Permission[];

export function PermissionBoxes({ value, note }: { value: Record<string, boolean>; note?: (p: Permission) => string | null }) {
  return (
    <fieldset className="space-y-2 text-sm">
      <legend className="mb-2 text-muted">A text is always sent. Also:</legend>
      {NAMES.map((p) => (
        <label key={p} className="flex items-start gap-2">
          <input type="checkbox" name={p} defaultChecked={value[p]} className="mt-0.5 shrink-0" />
          <span>
            {PERMISSIONS[p]}
            {note?.(p) && <span className="block text-[13px] text-subtle">{note(p)}</span>}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

export const readPermissions = (f: FormData) => ({ calls: f.has("calls"), journey: f.has("journey"), location: f.has("location") });

/** Choices for a contact picker. Those who can't be alerted are shown, but only `keep` can stay chosen. */
export function ContactOptions({ contacts, keep }: { contacts: Contact[]; keep?: string | null }) {
  return contacts.map((c) => (
    <option key={c.id} value={c.id} disabled={!c.eligible && c.id !== keep}>
      {c.name}
      {c.relationship ? ` (${c.relationship})` : ""}
      {c.eligible ? "" : ": can't be alerted yet"}
    </option>
  ));
}

/** During a journey: nobody would be told if something went wrong. */
export function CantBeAlerted({ contact }: { contact?: Contact | null }) {
  if (!contact || contact.eligible) return null;
  return (
    <p role="alert" className="mt-4 rounded-sm bg-danger/10 px-3 py-2 text-danger">
      {contact.name} can no longer be alerted for this journey. Choose another contact. Your check-in calls continue.{" "}
      <Link href="/contacts" className="font-medium underline">See contacts</Link>
    </p>
  );
}
