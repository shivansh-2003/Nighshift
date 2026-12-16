"use client";

import { useState, type FormEvent } from "react";
import { useMe } from "@/components/me";
import { Button, Card, ErrorText, Field, inputClass, PageTitle } from "@/components/ui";
import { patch, put, type Contact, type Defaults } from "@/lib/api";
import { useResource } from "@/lib/hooks";
import { usePrefs, type Prefs } from "@/lib/prefs";

const TIMEZONES = Intl.supportedValuesOf("timeZone");

export default function Settings() {
  return (
    <>
      <PageTitle title="Settings" />
      <ProfileForm />
      <DefaultsForm />
      <DeviceSettings />
    </>
  );
}

const CHOICES: [keyof Prefs, string, [string, string][]][] = [
  ["theme", "Appearance", [["night", "Night"], ["daybreak", "Daybreak (light)"]]],
  ["motion", "Motion", [["system", "Follow my device"], ["reduced", "Reduced"], ["full", "Full"]]],
  ["sos", "SOS button", [["hold", "Hold to trigger"], ["tap", "Single tap"]]],
];

function DeviceSettings() {
  const [prefs, setPrefs] = usePrefs();
  return (
    <Card title="On this device">
      <div className="grid gap-4 sm:grid-cols-3">
        {CHOICES.map(([key, name, options]) => (
          <Field key={key} label={name}>
            <select value={prefs[key]} onChange={(e) => setPrefs({ [key]: e.target.value } as Partial<Prefs>)} className={inputClass}>
              {options.map(([value, text]) => (
                <option key={value} value={value}>{text}</option>
              ))}
            </select>
          </Field>
        ))}
      </div>
    </Card>
  );
}

function useSave<T>(save: (form: FormData) => Promise<T>) {
  const [state, setState] = useState<{ error?: unknown; saved?: boolean }>({});
  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      await save(new FormData(event.currentTarget));
      setState({ saved: true });
    } catch (error) {
      setState({ error });
    }
  }
  return { ...state, onSubmit };
}

function ProfileForm() {
  const { me, reload } = useMe();
  const { error, saved, onSubmit } = useSave(async (f) => {
    await patch("/me/profile", {
      display_name: f.get("display_name"),
      phone_e164: f.get("phone_e164") || null,
      timezone: f.get("timezone"),
      preferred_language: "en",
      location_sharing_default: f.get("location_sharing_default"),
      notification_channels: f.getAll("notification_channels"),
      escalation_preference: f.get("escalation_preference"),
    });
    await reload();
  });
  return (
    <Card title="Profile">
      <form onSubmit={onSubmit} className="grid gap-4 sm:grid-cols-2">
        <Field label="Name">
          <input name="display_name" defaultValue={me.display_name} required className={inputClass} />
        </Field>
        <Field label="Phone" hint="With country code, e.g. +91 98765 43210">
          <input name="phone_e164" type="tel" defaultValue={me.phone_e164 ?? ""} className={inputClass} />
        </Field>
        <Field label="Timezone">
          <select name="timezone" defaultValue={me.timezone} className={inputClass}>
            {TIMEZONES.map((tz) => (
              <option key={tz}>{tz}</option>
            ))}
          </select>
        </Field>
        <Field label="Location sharing">
          <select name="location_sharing_default" defaultValue={me.location_sharing_default} className={inputClass}>
            <option value="during_active_journey">During an active journey</option>
            <option value="off">Off</option>
          </select>
        </Field>
        <Field label="If I miss check-ins">
          <select name="escalation_preference" defaultValue={me.escalation_preference} className={inputClass}>
            <option value="sms_then_call">Text my contact, then call them</option>
            <option value="sms_only">Text my contact only</option>
          </select>
        </Field>
        <fieldset className="text-sm sm:col-span-2">
          <legend className="font-medium text-muted">Notify me by</legend>
          {(["sms", "voice_call"] as const).map((channel) => (
            <label key={channel} className="mr-4 mt-1 inline-flex items-center gap-2">
              <input
                type="checkbox"
                name="notification_channels"
                value={channel}
                defaultChecked={me.notification_channels.includes(channel)}
              />
              {channel === "sms" ? "SMS" : "Voice call"}
            </label>
          ))}
        </fieldset>
        <div className="space-y-2 sm:col-span-2">
          <ErrorText error={error} />
          {saved && <p className="text-sm text-safe">Saved.</p>}
          <Button type="submit">Save profile</Button>
        </div>
      </form>
    </Card>
  );
}

function DefaultsForm() {
  const defaults = useResource<Defaults>("/me/journey-defaults");
  const contacts = useResource<Contact[]>("/contacts");
  const { error, saved, onSubmit } = useSave((f) =>
    put("/me/journey-defaults", {
      checkin_interval_min: Number(f.get("checkin_interval_min")),
      checkin_count: Number(f.get("checkin_count")),
      retry_attempts: Number(f.get("retry_attempts")),
      retry_gap_min: Number(f.get("retry_gap_min")),
      default_contact_id: f.get("default_contact_id") || null,
      share_location: f.get("share_location") === "on",
    }),
  );
  const d = defaults.data;
  if (!d || !contacts.data) return null;
  return (
    <Card title="Usual journey settings">
      <p className="-mt-2 mb-4 text-sm text-muted">New journeys start with these. Changing them never changes a journey already set up.</p>
      <form onSubmit={onSubmit} className="grid gap-4 sm:grid-cols-2">
        <Field label="Check-in every (minutes)">
          <input name="checkin_interval_min" type="number" min={5} max={120} defaultValue={d.checkin_interval_min} className={inputClass} />
        </Field>
        <Field label="Number of check-in calls" hint="Scheduled calls, not retries.">
          <input name="checkin_count" type="number" min={1} max={12} defaultValue={d.checkin_count} className={inputClass} />
        </Field>
        <Field label="Retries after a missed call">
          <input name="retry_attempts" type="number" min={0} max={5} defaultValue={d.retry_attempts} className={inputClass} />
        </Field>
        <Field label="Minutes between retries">
          <input name="retry_gap_min" type="number" min={1} max={30} defaultValue={d.retry_gap_min} className={inputClass} />
        </Field>
        <Field label="Usual emergency contact">
          <select name="default_contact_id" defaultValue={d.default_contact_id ?? ""} className={inputClass}>
            <option value="">None</option>
            {contacts.data.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </Field>
        <label className="mt-6 inline-flex items-center gap-2 text-sm">
          <input type="checkbox" name="share_location" defaultChecked={d.share_location} />
          Share my last known location if I miss check-ins
        </label>
        <div className="space-y-2 sm:col-span-2">
          <ErrorText error={error} />
          {saved && <p className="text-sm text-safe">Saved.</p>}
          <Button type="submit">Save settings</Button>
        </div>
      </form>
    </Card>
  );
}
