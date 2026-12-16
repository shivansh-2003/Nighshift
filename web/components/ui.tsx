// Small UI primitives shared by every page. Semantic tokens only.
import { AlertTriangle, CalendarClock, Check, CircleDashed, Radio, X } from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { label } from "@/lib/format";

const BUTTON = {
  primary: "bg-accent text-on-accent hover:brightness-110",
  secondary: "bg-card text-text ring-1 ring-inset ring-line hover:ring-subtle",
  ghost: "text-muted hover:text-text hover:bg-card",
  confirm: "bg-confirmed text-bg hover:brightness-110",
  danger: "bg-sos text-white hover:brightness-110",
};
export type ButtonVariant = keyof typeof BUTTON;

export function buttonClass(variant: ButtonVariant = "primary", size: "md" | "lg" = "md") {
  const height = size === "lg" ? "min-h-14 px-6 text-base" : "min-h-12 px-4 text-sm";
  return `inline-flex items-center justify-center gap-2 rounded-md font-medium transition duration-150 active:scale-[0.97] disabled:opacity-40 disabled:active:scale-100 ${height} ${BUTTON[variant]}`;
}

export function Button({
  variant = "primary",
  size = "md",
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant; size?: "md" | "lg" }) {
  return <button className={`${buttonClass(variant, size)} ${className}`} {...props} />;
}

const CARD = {
  default: "ring-1 ring-line",
  active: "shadow-glow",
  confirmed: "shadow-glow-confirmed",
  escalated: "ring-1 ring-line border-l-4 border-danger",
  muted: "ring-1 ring-line opacity-80",
};

export function Card({
  title,
  actions,
  variant = "default",
  className = "",
  children,
}: {
  title?: ReactNode;
  actions?: ReactNode;
  variant?: keyof typeof CARD;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={`elevated rounded-lg bg-surface p-5 ${CARD[variant]} ${className}`}>
      {(title || actions) && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          {title && <h2 className="text-xl font-semibold">{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export function PageTitle({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div>
      <h1 className="text-[28px] font-semibold leading-tight tracking-tight">{title}</h1>
      {children && <p className="mt-1 text-muted">{children}</p>}
    </div>
  );
}

export function Field({ label: text, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-muted">{text}</span>
      <div className="mt-1.5">{children}</div>
      {hint && <span className="mt-1 block text-[13px] text-subtle">{hint}</span>}
    </label>
  );
}

export const inputClass =
  "w-full min-h-12 rounded-sm bg-bg px-3 py-2 text-base text-text ring-1 ring-inset ring-line placeholder:text-subtle focus:ring-2 focus:ring-focus focus:outline-none aria-[invalid=true]:ring-danger";

export function ErrorText({ error }: { error?: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="flex gap-2 rounded-sm bg-danger/10 px-3 py-2 text-sm text-danger">
      <AlertTriangle size={18} className="shrink-0" aria-hidden="true" />
      {error instanceof Error ? error.message : String(error)}
    </p>
  );
}

// Colour is never the only signal: every status has an icon and its name.
const STATUS = {
  draft: ["text-subtle ring-line", CircleDashed],
  scheduled: ["text-info ring-info/40", CalendarClock],
  active: ["text-accent ring-accent/50 bg-accent/10", Radio],
  escalated: ["text-danger ring-danger/60 bg-danger/10", AlertTriangle],
  completed: ["text-confirmed ring-confirmed/40", Check],
  cancelled: ["text-subtle ring-line line-through", X],
} as const;

export function StatusBadge({ status }: { status: string }) {
  const [style, Icon] = STATUS[status as keyof typeof STATUS] ?? STATUS.draft;
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ring-1 ring-inset ${style}`}>
      <Icon size={13} aria-hidden="true" />
      <span className="capitalize">{label(status)}</span>
    </span>
  );
}

export function Skeleton({ className = "h-24" }: { className?: string }) {
  return <div role="status" aria-label="Loading" className={`animate-pulse rounded-lg bg-card ${className}`} />;
}
