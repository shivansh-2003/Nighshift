import type { Ref } from "react";

export type OrbState = "idle" | "connecting" | "listening" | "thinking" | "speaking" | "error";

/** The face of the voice agent. `--level` (0–1) is written straight to the DOM from audio levels, so
 *  nothing re-renders at audio rate. The state is always also written out as text by the caller. */
export function CompanionOrb({ state, ref, size = 160 }: { state: OrbState; ref?: Ref<HTMLDivElement>; size?: number }) {
  const off = state === "error";
  return (
    <div ref={ref} aria-hidden="true" className="relative shrink-0" style={{ width: size, height: size, ["--level" as string]: 0 }}>
      <div
        className="absolute inset-0 rounded-full blur-2xl transition-transform duration-150"
        style={{ background: off ? "transparent" : "color-mix(in srgb, var(--accent) 35%, #8f7aa8)", opacity: 0.5, transform: "scale(calc(0.85 + var(--level) * 0.6))" }}
      />
      {state === "connecting" && <div className="absolute inset-1 rounded-full border-2 border-transparent border-t-accent [animation:spin-slow_1.2s_linear_infinite]" />}
      <div
        className={`absolute inset-[14%] rounded-full transition duration-150 ${state === "idle" ? "animate-breathe" : ""} ${state === "thinking" ? "brightness-90" : ""} ${state === "speaking" ? "brightness-110" : ""}`}
        style={{
          background: off ? "transparent" : "radial-gradient(circle at 35% 30%, #ffd9e0, #ff8fa3 42%, #8f7aa8 78%, #3e2a45)",
          border: off ? "2px solid var(--subtle)" : undefined,
          scale: "calc(1 + var(--level) * 0.12)",
        }}
      />
      {state === "thinking" && (
        <div className="absolute inset-0 [animation:spin-slow_2s_linear_infinite]">
          {[0, 120, 240].map((deg) => (
            <span key={deg} className="absolute top-1/2 left-1/2 size-2 rounded-full bg-confirmed" style={{ transform: `rotate(${deg}deg) translateY(-${size * 0.46}px)` }} />
          ))}
        </div>
      )}
    </div>
  );
}
