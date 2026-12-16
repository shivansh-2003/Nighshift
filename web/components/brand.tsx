/** Moon whose crescent holds a small sun: night turning into arrival. */
export function Mark({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <path d="M21 3.5A13 13 0 1 0 28.5 22 11 11 0 0 1 21 3.5Z" fill="var(--accent)" />
      <circle cx="21" cy="15" r="4.5" fill="var(--confirmed)" />
    </svg>
  );
}

export function Wordmark() {
  return (
    <span className="inline-flex items-center gap-2 text-lg font-semibold tracking-tight">
      <Mark /> NightShift
    </span>
  );
}
