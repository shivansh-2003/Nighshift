"use client";

import { Phone, Siren } from "lucide-react";
import { useRef, useState, type MouseEvent, type PointerEvent } from "react";
import { post } from "@/lib/api";
import { usePrefs } from "@/lib/prefs";
import { Button, buttonClass, ErrorText } from "../ui";

const HOLD_MS = 1000;

/** Press and hold for a second (or one tap, if chosen in Settings). Keyboard and screen reader users get a
 *  one-step confirm instead of a hold. The result shown is the server's honest copy, nothing more. */
export function SosButton({ journeyId, onDone }: { journeyId: string; onDone: () => void }) {
  const [{ sos }] = usePrefs();
  const [holding, setHolding] = useState(false);
  const [result, setResult] = useState<string>();
  const [error, setError] = useState<unknown>();
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const dialog = useRef<HTMLDialogElement>(null);

  async function send() {
    setHolding(false);
    setError(undefined);
    dialog.current?.close();
    try {
      setResult((await post<{ message: string }>(`/journeys/${journeyId}/sos`)).message);
      onDone();
    } catch (e) {
      setError(e);
    }
  }
  function down(e: PointerEvent) {
    if (sos !== "hold" || e.button !== 0) return;
    setHolding(true);
    timer.current = setTimeout(send, HOLD_MS);
  }
  function cancel() {
    clearTimeout(timer.current);
    setHolding(false);
  }
  function click(e: MouseEvent) {
    if (sos === "tap") void send();
    else if (e.detail === 0) dialog.current?.showModal(); // keyboard or assistive technology
  }

  return (
    <div className="space-y-2">
      <button
        type="button"
        onPointerDown={down}
        onPointerUp={cancel}
        onPointerLeave={cancel}
        onPointerCancel={cancel}
        onContextMenu={(e) => e.preventDefault()}
        onClick={click}
        className="relative flex min-h-16 w-full touch-none select-none items-center justify-center gap-2 overflow-hidden rounded-md bg-sos text-lg font-semibold text-white"
      >
        <span aria-hidden="true" className="absolute inset-y-0 left-0 bg-white/25" style={{ width: holding ? "100%" : 0, transition: holding ? `width ${HOLD_MS}ms linear` : "none" }} />
        <Siren size={22} aria-hidden="true" />
        <span className="relative">{sos === "tap" ? "SOS" : holding ? "Keep holding…" : "Hold for SOS"}</span>
      </button>
      <dialog ref={dialog} className="m-auto w-[min(92vw,22rem)] rounded-xl bg-card p-6 text-text ring-1 ring-line backdrop:bg-black/70">
        <p className="text-xl font-semibold">Send SOS?</p>
        <p className="mt-1 text-muted">This records that you need help on this journey.</p>
        <div className="mt-5 flex justify-end gap-2">
          <Button variant="ghost" onClick={() => dialog.current?.close()}>Not now</Button>
          <Button variant="danger" onClick={send}>Send SOS</Button>
        </div>
      </dialog>
      <ErrorText error={error} />
      {result && (
        <div role="alert" className="space-y-3 rounded-md border border-danger p-4">
          <p>{result}</p>
          <a href="tel:112" className={`${buttonClass("danger", "lg")} w-full`}>
            <Phone size={20} aria-hidden="true" /> Call 112
          </a>
        </div>
      )}
    </div>
  );
}
