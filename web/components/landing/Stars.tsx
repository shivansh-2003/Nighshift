// Fixed positions (not random) so server and client render the same sky.
export function Stars() {
  return (
    <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
      {Array.from({ length: 36 }, (_, i) => (
        <span
          key={i}
          className="animate-twinkle absolute size-0.5 rounded-full bg-[#fbf6fc]"
          style={{ left: `${(i * 61) % 100}%`, top: `${(i * 37) % 70}%`, animationDelay: `${(i % 9) * 0.45}s`, animationDuration: `${2 + (i % 5)}s` }}
        />
      ))}
    </div>
  );
}
