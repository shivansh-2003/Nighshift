"use client";

import { PipecatClient } from "@pipecat-ai/client-js";
import { ProtobufFrameSerializer, WebSocketTransport } from "@pipecat-ai/websocket-transport";
import { Mic, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { post, type VoiceSession } from "@/lib/api";
import { ErrorText } from "../ui";
import { CompanionOrb, type OrbState } from "./CompanionOrb";

/** Messages the server's voice tools push (§8.3). They are hints: REST stays the source of truth. */
export type VoiceMessage = { type: string; [key: string]: unknown };

type Line = { who: "you" | "NightShift"; text: string };

const STATE_TEXT: Record<OrbState, string> = {
  idle: "Tap the mic to talk",
  connecting: "Connecting…",
  listening: "Listening…",
  thinking: "Thinking…",
  speaking: "NightShift is speaking",
  error: "The conversation ended",
};

/**
 * Talks to the voice agent over a websocket (Pipecat RTVI). The agent only fills in or proposes;
 * the page's own buttons confirm. Set `confirmedJourneyId` after the traveller taps Start journey:
 * the bot is told, says the first check-in time, and the session ends.
 */
export function VoicePanel({
  purpose,
  journeyId,
  confirmedJourneyId,
  onMessage,
  onEnded,
}: {
  purpose: "create_journey" | "modify_journey";
  journeyId?: string | null;
  confirmedJourneyId?: string | null;
  onMessage: (message: VoiceMessage) => void;
  onEnded?: () => void;
}) {
  const client = useRef<PipecatClient | null>(null);
  const orb = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<OrbState>("idle");
  const [lines, setLines] = useState<Line[]>([]);
  const [error, setError] = useState<unknown>();
  const endAfterReply = useRef(false);
  const handlers = useRef({ onMessage, onEnded });
  useEffect(() => {
    handlers.current = { onMessage, onEnded };
  });

  const active = state !== "idle" && state !== "error";
  const say = (who: Line["who"], text: string) => setLines((all) => [...all.slice(-30), { who, text }]);
  const level = (value: number) => orb.current?.style.setProperty("--level", String(Math.min(1, value * 2)));

  async function start() {
    setError(undefined);
    setState("connecting");
    try {
      const session = await post<VoiceSession>("/voice/sessions", { purpose, journey_id: journeyId ?? null });
      const pc = new PipecatClient({
        transport: new WebSocketTransport({ serializer: new ProtobufFrameSerializer(), recorderSampleRate: 16000 }),
        enableMic: true,
        enableCam: false,
        callbacks: {
          onBotReady: () => setState("listening"),
          onServerMessage: (data: VoiceMessage) => handlers.current.onMessage(data),
          onUserTranscript: (t) => t.final && say("you", t.text),
          onBotTranscript: (t) => say("NightShift", t.text),
          onUserStartedSpeaking: () => setState("listening"),
          onUserStoppedSpeaking: () => setState("thinking"),
          onBotStartedSpeaking: () => setState("speaking"),
          onLocalAudioLevel: level,
          onRemoteAudioLevel: level,
          onBotStoppedSpeaking: () => {
            level(0);
            setState("listening");
            if (endAfterReply.current) void stop();
          },
          onDisconnected: () => {
            level(0);
            setState("idle");
            client.current = null;
            handlers.current.onEnded?.();
          },
        },
      });
      client.current = pc;
      await pc.connect({ wsUrl: session.ws_url });
    } catch (e) {
      setError(e);
      setState("error");
      client.current = null;
    }
  }

  async function stop() {
    endAfterReply.current = false;
    await client.current?.disconnect();
  }

  // After the on-screen confirm, let the bot announce it, then hang up.
  useEffect(() => {
    if (!confirmedJourneyId) return;
    if (!client.current) return handlers.current.onEnded?.();
    endAfterReply.current = true;
    client.current.sendClientMessage("journey_confirmed", { journey_id: confirmedJourneyId });
  }, [confirmedJourneyId]);

  useEffect(() => () => void client.current?.disconnect(), []);

  return (
    <section className="elevated flex flex-col items-center rounded-xl bg-surface p-6 text-center ring-1 ring-line">
      <h2 className="text-xl font-semibold">{purpose === "create_journey" ? "Tell NightShift about your journey" : "Tell NightShift what changed"}</h2>
      <div className="my-4"><CompanionOrb ref={orb} state={state} /></div>
      <p aria-live="polite" className="text-muted">{STATE_TEXT[state]}</p>
      <button
        type="button"
        onClick={active ? stop : start}
        aria-label={active ? "Stop" : "Start talking"}
        className={`mt-4 flex size-[72px] items-center justify-center rounded-full transition active:scale-95 ${active ? "bg-card ring-2 ring-accent" : "bg-accent text-on-accent shadow-glow"}`}
      >
        {active ? <Square size={24} aria-hidden="true" /> : <Mic size={30} aria-hidden="true" />}
      </button>
      {!active && <p className="mt-2 text-[13px] text-subtle">Your browser will ask to use the microphone so NightShift can hear you.</p>}
      <div className="mt-4 w-full"><ErrorText error={error} /></div>
      <ul className="mt-4 max-h-48 w-full space-y-2 overflow-y-auto text-left" aria-live="polite">
        {lines.map((line, i) => (
          <li key={i} className={`w-fit max-w-[85%] rounded-lg px-3 py-2 ${line.who === "you" ? "ml-auto bg-accent/15" : "bg-card"}`}>
            <span className="sr-only">{line.who}: </span>
            {line.text}
          </li>
        ))}
        {!lines.length && (
          <li className="text-center text-subtle">
            {purpose === "create_journey"
              ? "Try: “I'm going from my office to home. It takes about 45 minutes. Call me every 15 minutes.”"
              : "Try: “Give me 20 more minutes” or “If I don't answer, call my sister.”"}
          </li>
        )}
      </ul>
    </section>
  );
}
