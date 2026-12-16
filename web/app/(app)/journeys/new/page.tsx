"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { JourneyForm } from "@/components/JourneyForm";
import { useMe } from "@/components/me";
import { Keyboard, Mic } from "lucide-react";
import { Button, ErrorText, PageTitle, Skeleton } from "@/components/ui";
import { DraftJourneyCard } from "@/components/voice/DraftJourneyCard";
import { VoicePanel, type VoiceMessage } from "@/components/voice/VoicePanel";
import { patch, post, type Contact, type Defaults, type Draft, type JourneyDraft } from "@/lib/api";
import { useResource } from "@/lib/hooks";

export default function NewJourney() {
  const { me } = useMe();
  const router = useRouter();
  const defaults = useResource<Defaults>("/me/journey-defaults");
  const contacts = useResource<Contact[]>("/contacts");
  const [mode, setMode] = useState<"form" | "review" | "voice">("form");
  const [draft, setDraft] = useState<Draft>();
  const [pulse, setPulse] = useState(false);
  const [confirmed, setConfirmed] = useState<string | null>(null);
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);

  async function review(body: JourneyDraft) {
    setError(undefined);
    try {
      const id = draft?.journey.id;
      setDraft(
        id
          ? await patch<Draft>(`/journeys/${id}/draft`, { ...body, base_version: draft.journey.version })
          : await post<Draft>("/journeys/drafts", body),
      );
      setMode("review");
    } catch (e) {
      setError(e);
    }
  }

  async function start() {
    if (!draft) return;
    setBusy(true);
    setError(undefined);
    try {
      await post(`/journeys/${draft.journey.id}/confirm`, { base_version: draft.journey.version });
      if (mode === "voice") setConfirmed(draft.journey.id);  // the bot announces it, then we move on
      else router.push(`/journeys/${draft.journey.id}`);
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  }

  function onVoice(message: VoiceMessage) {
    if (message.type === "draft_updated") setDraft(message as unknown as Draft);
    if (message.type === "confirm_requested") setPulse(true);
  }

  if (!defaults.data || !contacts.data) return <Skeleton className="h-96" />;
  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <PageTitle title="New journey">Say it in one sentence, or type it.</PageTitle>
        {mode === "voice" ? (
          <Button variant="secondary" onClick={() => setMode(draft ? "review" : "form")}>
            <Keyboard size={18} aria-hidden="true" />Type instead
          </Button>
        ) : (
          <Button variant="secondary" onClick={() => setMode("voice")}>
            <Mic size={18} aria-hidden="true" />Speak instead
          </Button>
        )}
      </div>

      {mode === "form" && (
        <>
          <ErrorText error={error} />
          <JourneyForm
            draft={draft?.journey}
            defaults={defaults.data}
            contacts={contacts.data}
            missing={draft?.missing_fields}
            onSubmit={review}
          />
        </>
      )}
      {mode === "voice" && (
        <VoicePanel
          purpose="create_journey"
          journeyId={draft?.journey.id}
          confirmedJourneyId={confirmed}
          onMessage={onVoice}
          onEnded={() => confirmed && router.push(`/journeys/${confirmed}`)}
        />
      )}
      {draft && mode !== "form" && (
        <DraftJourneyCard
          draft={draft}
          tz={me.timezone}
          contacts={contacts.data}
          pulse={pulse}
          busy={busy || Boolean(confirmed)}
          error={error}
          onStart={start}
          onEdit={() => setMode("form")}
        />
      )}
    </>
  );
}
