# NightShift: Web App Strategy and Design System

**Version:** v1, 16 Dec 2026
**Owner:** shivansh
**Applies to:** the Next.js frontend in `NightShift-WebApp-Build-Spec.md` (iteration 2), plus the marketing landing page.
**Related docs:** `NightShift-WebApp-Build-Spec.md`, `NightShift-Tech-Stack.md`, `NightShift-Product-Ideation.md`, `nightshift-requirements/index.html` (this doc keeps its plum / rose / gold palette and Inter Tight type and turns them into a real system).

> **How to use this file with Claude Code:** put it in `docs/design.md` next to the build spec and say: *"Follow `docs/design.md` for every screen, token and animation. Build the design tokens and motion primitives (§5 and §7) before any page."*

---

## 0. The one-paragraph brief

NightShift is a companion that stays awake so you don't have to. The interface should feel like **a calm, warm light in a dark car at night**: low-glare, quiet, confident, never alarmist. Motion exists to show that something is *alive and listening* (the voice orb, the next check-in ticking closer) and to explain changes (a field filling in from your voice, a journey extending by 20 minutes). It never decorates a safety action, and it never slows one down. The SOS button, "I'm home" and "Cancel" respond instantly, every time, with or without animation.

---

## 1. Strategy

### 1.1 Who we design for

| Person | Moment they open NightShift | What they need from the UI |
|---|---|---|
| **The traveller** (primary: women travelling alone at night) | Leaving the office at 10 PM, phone in one hand, bag in the other | Start a journey in under 30 seconds, mostly by voice. Big targets, one-handed reach, dark UI that doesn't light up the face |
| **The traveller, mid-journey** | In a cab, plans change | One tap or one sentence to change the journey, clear confirmation of what changed, easy undo |
| **The trusted contact** (iteration 4) | Gets an SMS invitation or alert | Plain language, what's being asked of them, what they'll see, how to say no |
| **The first-time visitor** | Arrives from a hackathon demo, a share, or search | Understand the idea in 5 seconds, believe it's trustworthy in 30, sign up in 2 minutes |

### 1.2 Design principles

1. **Calm over alarm.** Default states are quiet. Colour intensity rises only with real urgency. Red is reserved for SOS and escalation, nothing else.
2. **Voice first, screen confirms.** The voice agent fills in the draft; the screen is where the traveller sees and confirms. Everything voice changes is visible on screen within a beat (§7.5).
3. **Honest status.** Never show a confirmed state that isn't confirmed. Location, escalation and "help is coming" copy follow the build spec's safety rules (§9 there). Unknown is shown as unknown, with a dashed or hollow treatment, never as a guess.
4. **One thumb, one glance.** Primary actions sit in the bottom third on mobile. The active journey's next check-in is readable at arm's length.
5. **Every change is reversible and says so.** Undo is a first-class pattern, not a toast afterthought.
6. **Motion explains, never performs.** Each animation answers "what just changed?" or "is it listening?". If it answers neither, cut it.
7. **Night-first, day-ready.** Dark theme is the default and the brand. A light theme ("Daybreak") exists for daytime use and accessibility.

### 1.3 Experience goals and how we'll know

| Goal | Measure | Target |
|---|---|---|
| Landing page explains the product | 5-second test: "what does this do?" | 4 of 5 testers say "it calls you to check you're safe" or similar |
| Fast to a first journey | Sign-up → active journey (build spec M4) | ≤ 2 min, ≤ 45 s for a returning user by voice |
| Changes feel trustworthy | After a mid-journey voice change, tester can say what changed | 5 of 5 |
| Fast on a mid-range Android | Lighthouse mobile, Moto G-class throttling | LCP < 2.0 s on landing, INP < 150 ms in app, CLS < 0.05 |
| Accessible | axe + manual keyboard and screen reader pass | 0 critical issues, WCAG 2.2 AA |

### 1.4 Information architecture

```
Public (marketing, statically rendered)
  /                      Landing page
  /how-it-works          Deeper walkthrough (optional, can be a landing section first)
  /safety                Safety and privacy promises, consent model, what we never do
  /sign-in  /sign-up
  /invite/[token]        Trusted-contact invitation (iteration 4)

App (signed in, client-heavy)
  /dashboard             Active journey hero · Upcoming · History
  /journeys/new          Speak or type → Review → Start
  /journeys/[id]         Live journey: timeline, check-ins, event log, change by voice or form
  /contacts              Emergency contacts (consent status chips from iteration 4)
  /settings              Profile · Journey defaults · Notifications · Appearance (theme, reduce motion)
```

**Navigation.** Mobile: bottom tab bar with four items (Home, New, Contacts, Settings) where **New** is a raised centre button. While a journey is active, the bar shows a slim **live strip** above it (destination, next check-in countdown, tap to open). Desktop (≥ 1024 px): left rail with the same items, the live strip pinned top-right.

### 1.5 Key flows (target screen counts)

1. **First run:** Sign up → Add your first contact (required before a journey can start, per build spec §9.3) → Set your usual check-ins (prefilled, one screen) → Dashboard empty state with "Start your first journey". 4 screens.
2. **New journey by voice:** Tap New → mic permission (first time only, with a pre-prompt explaining why) → speak → DraftJourneyCard fills live → review → hold-free **Start journey** tap. 1 screen plus a sheet.
3. **New journey by form:** New → "Type instead" → single-column form, defaults prefilled → Review (computed check-in times) → Start. 2 screens.
4. **Mid-journey change:** Live strip or dashboard card → quick chips (+10 min, +20 min, I'm home) or "Speak a change" → applied changes animate in, proposals show Confirm / Reject → Undo available for 10 s in a snackbar and always from the event log.
5. **SOS:** Always reachable on the live journey page and the dashboard card. Press-and-hold 1.0 s (with an instant-tap fallback for screen reader users and a setting to make it single-tap). Result copy is the honest copy from build spec §6.

---

## 2. Landing page

### 2.1 Goal and narrative

Turn a curious visitor into a sign-up by showing the **one magic moment**: you speak one sentence, and NightShift understands it and changes your journey. The page tells a single night-time journey from start to "I'm home", scrolling from dusk to night to the warm light of arriving.

### 2.2 Section plan

| # | Section | Content | Motion (see §7) |
|---|---|---|---|
| 1 | **Hero** | Headline: *"A safer journey starts with a check-in."* Sub: *"Tell NightShift where you're going. It calls to check on you, and lets your people know if you don't answer."* Primary CTA **Start a journey**, secondary **Hear a check-in** (plays a 12 s audio sample with live captions). Right side: the **Companion Orb** above a phone mock showing a live journey | Orb breathes (idle state). Headline words fade-and-rise in sequence (stagger 60 ms). Sky gradient drifts very slowly. Stars twinkle, ≤ 40 of them, CSS only |
| 2 | **The problem, in one line** | *"Sharing your location only helps if someone's watching. NightShift checks in, so nobody has to."* | Text reveal on scroll, once |
| 3 | **How it works (3 steps)** | 1 Say where you're going. 2 NightShift calls to check on you. 3 Miss a check-in, and your trusted contact is told. | Sticky scroll scene: phone mock stays pinned while three steps scroll past; the mock's content cross-fades per step (`useScroll` + `useTransform`) |
| 4 | **One-sentence control (hero feature)** | An animated transcript: *"Give me 20 more minutes, and if I don't answer, call my sister."* Two changes animate onto a journey card: ETA +20 min (applied), contact → Sister (awaiting confirmation) | Words appear as if spoken (typewriter at speech pace, ~170 wpm); each recognised phrase highlights and "flies" into its field on the card via shared layout (`layoutId`) |
| 5 | **Your journey, live** | Journey Thread visual: origin → destination line with check-in beads that turn gold as they're confirmed | Beads fill in sequence as the section enters; the traveller dot moves along the path |
| 6 | **Consent-first contacts** | *"Adding someone makes them nominated. Accepting makes them trusted."* Two cards: invitation, accepted | Card flips from Pending to Accepted chip with a soft check |
| 7 | **What we never do** (trust) | Never claim help is coming unless it is. Never treat a route change as danger. Never share location without your say-so. You can undo any change. | Static; trust copy stays still on purpose |
| 8 | **Voices and languages** | English, Hindi, Hinglish. Play buttons for each voice sample | Waveform reacts to audio playback (Web Audio analyser) |
| 9 | **FAQ** | Is it free? Does it work without the app open? What if I'm in danger right now? (Answer: call 112 first.) | Accordion height animation |
| 10 | **Final CTA + footer** | *"Get home. We'll check in."* CTA. Footer: Safety, Privacy, Terms, GitHub, Twilio hackathon credit | The sky resolves into warm dawn gold behind the CTA |

**Emergency line rule:** the hero and footer both carry a small, always-visible line: *"In immediate danger? Call 112."* (India; swap by locale later.)

### 2.3 Landing page technical notes

- Render as a static route (React Server Components). Only the hero orb, sticky scroll scene and sentence demo are client components, each lazy-hydrated when near the viewport.
- Use `LazyMotion` + `m` components with `domAnimation` on the landing page, and only load `domMax` inside the sentence-demo island that needs layout animations (§7.2).
- Smooth scrolling with **Lenis** on the landing page only (never inside the app, where native scroll is more predictable). Disable Lenis when reduced motion is on.
- Hero LCP element is the headline text, not the orb. The orb renders after first paint.
- Phone mocks are real components with fixture data, not screenshots, so they stay in sync with the app.
- OG image generated with `next/og` using the same tokens.

---

## 3. App screens

### 3.1 Dashboard

- **No active journey:** big **Start a journey** card with mic button (tap to speak) and "Type instead" link. Below: Upcoming, then History.
- **Active journey:** the **Live Journey Card** is the hero.
  - Destination (Display S), ETA, and a **check-in ring**: a circular countdown to the next check-in with the time in the centre ("10:15 PM · in 7 min").
  - Journey Thread (origin → destination with check-in beads).
  - Escalation contact chip.
  - Quick actions row: `+10 min`, `+20 min`, `I'm home`, `Speak a change`. SOS is a separate, visually distinct control, never in the same row as routine actions.
- **Statuses** render distinctly (build spec M4): scheduled (dusk outline), active (rose glow), completed (gold check, muted), escalated (danger edge + label), cancelled (struck-through muted). Colour is never the only signal: each has an icon and a label.

### 3.2 New journey (voice)

Layout from top to bottom on mobile: DraftJourneyCard, live transcript (last two turns), Companion Orb + mic button, **Start journey** button. On desktop: two columns, card left, orb and transcript right.

- Fields that are still missing show as hollow dashed rows with the question the bot is asking ("How many check-in calls?").
- Fields filled from defaults show a small "usual" tag, so the traveller sees what they didn't say.
- When the bot calls `request_on_screen_confirmation`, the **Start journey** button pulses (§7.5). A spoken "yes" never confirms by itself.

### 3.3 Live journey page

Timeline-first: a vertical event log with provenance shown by icon and line style:

| Provenance (build spec §4.1) | Treatment |
|---|---|
| `user_confirmed` | Solid dot, ink text |
| `system_generated` | Small square dot, mist text |
| `user_reported` | Speech-bubble icon, ink text, quote style |
| `estimated_or_unavailable` | Hollow dashed dot, italic, "estimated" label |

Open proposal sits pinned above the timeline with Confirm / Reject. Undo for the last applied change is available from its timeline row.

### 3.4 Contacts and settings

Simple list views. Contact rows: avatar initial, name, relationship, masked phone (`+91 ••••• •4321`), consent chip (iteration 4; hidden while `consent_status` is null). Settings includes **Appearance → Motion: System / Reduced / Full** and **SOS: hold to trigger / single tap**.

---

## 4. Tech choices for the frontend

| Concern | Choice | Version checked 16 Dec 2026 | Notes |
|---|---|---|---|
| Framework | Next.js App Router, TypeScript | `next` 16.5.2 | As in build spec |
| Styling | Tailwind CSS v4 (CSS-first `@theme`) | `tailwindcss` 4.3.5 | Tokens defined once in CSS (§5) |
| Components | shadcn/ui (Radix primitives), restyled with our tokens | `@radix-ui/react-dialog` 1.3.4 | Copy-in components, owned by us |
| Animation | **Motion for React** (formerly Framer Motion), import from `motion/react` | `motion` 15.0.3 | `framer-motion` is the old package name; don't install both |
| Smooth scroll (landing only) | Lenis | `lenis` 1.3.30 | Off in app and under reduced motion |
| Complex timelines (optional) | GSAP + `@gsap/react` | `gsap` 3.15.1 | Only if the sticky scroll scene outgrows Motion's `useScroll`. Default: don't add it |
| Icons | Lucide | `lucide-react` 1.92.0 | 1.75 px stroke, rounded |
| Toasts / undo | Sonner | `sonner` 2.0.8 | Restyled as the Undo snackbar |
| Mobile sheets | Vaul (drawer) | `vaul` 1.1.2 | For "Speak a change" and proposal sheets |
| Fonts | Inter Tight (UI), Fraunces (display accents), JetBrains Mono (times, codes) | `@fontsource-variable/*` or `next/font/google` | Prefer `next/font` for zero layout shift |
| Audio-reactive orb | Web Audio `AnalyserNode` on the Pipecat client's remote and local tracks | built-in | No extra library |

Verify each library's API against the installed version before building; note differences in `docs/DECISIONS.md` (same rule as the build spec).

---

## 5. Design tokens

All tokens live in `web/app/globals.css` under Tailwind v4's `@theme`. Components use **semantic** tokens only (`bg-surface`, `text-muted`), never raw palette names. Contrast ratios below were computed for this doc.

### 5.1 Palette (raw)

| Token | Hex | Role |
|---|---|---|
| `night-950` | `#120A16` | Deepest background, landing sky top |
| `night-900` | `#1A0F1F` | App background (from the requirements page) |
| `night-800` | `#22152A` | Raised surface |
| `night-700` | `#2C1B32` | Card |
| `night-600` | `#3E2A45` | Lines, dividers |
| `night-500` | `#5A4463` | Disabled, inactive beads |
| `dusk-400` | `#8F7AA8` | Icons, borders, decorative strokes. Not for text (4.9:1 on bg, below 4.5:1 on cards) |
| `dusk-300` | `#A795BF` | Tertiary text (6.8:1 on bg, 5.9:1 on card) |
| `mist-200` | `#CBBCD3` | Secondary text (10.3:1 on bg) |
| `ink-50` | `#FBF6FC` | Primary text (17.4:1 on bg) |
| `rose-400` | `#FF8FA3` | Brand accent, primary button, active state (8.6:1 on bg) |
| `rose-950` | `#2A0F18` | Text on rose (8.2:1) |
| `gold-300` | `#F4D58D` | Confirmed check-ins, "safe" warmth, arrival (13.0:1 on bg) |
| `safe-400` | `#7FD6A8` | Success text and icons (10.7:1) |
| `warn-400` | `#FFB86B` | Missed check-in, attention (10.9:1) |
| `danger-400` | `#FF6B70` | Danger text on dark (6.7:1) |
| `danger-600` | `#C42B36` | SOS button fill, white text on it |
| `info-400` | `#8FB8FF` | Informational, links on dark (9.3:1) |

**Daybreak (light theme)** raw additions: `dawn-50 #FBF7F2` (bg), `dawn-100 #F3ECF0` (card), `plum-900 #2A1630` (text, 15.7:1), `plum-600 #5E4A66` (secondary text, 7.4:1), `rose-700 #B8325A` (accent, 5.4:1 as text; white on it 5.8:1), `safe-700 #1F7A52`, `warn-700 #A35A00`, `danger-700 #C42B36`.

### 5.2 Semantic tokens

| Semantic | Night (default) | Daybreak |
|---|---|---|
| `--color-bg` | night-900 | dawn-50 |
| `--color-surface` | night-800 | `#FFFFFF` |
| `--color-card` | night-700 | dawn-100 |
| `--color-line` | night-600 | `#E4D9E2` |
| `--color-text` | ink-50 | plum-900 |
| `--color-muted` | mist-200 | plum-600 |
| `--color-subtle` | dusk-300 | plum-600 |
| `--color-accent` | rose-400 | rose-700 |
| `--color-on-accent` | rose-950 | `#FFFFFF` |
| `--color-confirmed` | gold-300 | `#8A6512` |
| `--color-safe` | safe-400 | safe-700 |
| `--color-warn` | warn-400 | warn-700 |
| `--color-danger` | danger-400 | danger-700 |
| `--color-sos` | danger-600 | danger-700 |
| `--color-focus` | gold-300 | rose-700 |

Rule: **red means SOS or escalated, gold means confirmed safe, rose means "you / active".** Don't reuse these colours for anything else.

### 5.3 Gradients and glow

- `--sky-night`: `linear-gradient(180deg, #120A16 0%, #1A0F1F 55%, #2C1B32 100%)` app and hero background.
- `--sky-dawn` (landing final CTA): `linear-gradient(180deg, #2C1B32 0%, #6B3A55 55%, #F4D58D 130%)`.
- `--glow-accent`: `0 0 0 1px rgb(255 143 163 / .35), 0 8px 32px -8px rgb(255 143 163 / .45)` for the active journey card.
- `--glow-confirmed`: same shape with gold at .35 / .40.
- Glow is a state signal, not decoration. Only the active card, the listening orb and a confirming button glow.

### 5.4 Typography

| Role | Font | Size / line height | Weight | Use |
|---|---|---|---|---|
| Display XL | Fraunces (opsz auto, soft 50) | clamp(44px, 7vw, 88px) / 1.0, tracking -0.02em | 500 | Landing hero only |
| Display L | Fraunces | clamp(32px, 4.5vw, 56px) / 1.05 | 500 | Landing section titles |
| Display S | Inter Tight | 28 / 34 | 600 | Destination on the live card |
| Title | Inter Tight | 20 / 28 | 600 | Card and page titles |
| Body L | Inter Tight | 18 / 28 | 400 | Landing body |
| Body | Inter Tight | 16 / 24 | 400 | App default (never smaller for primary content) |
| Label | Inter Tight | 14 / 20 | 500 | Buttons, chips, field labels |
| Caption | Inter Tight | 13 / 18 | 400 | Meta, timestamps |
| Numeric | JetBrains Mono, `tabular-nums` | inherits | 500 | Times, countdowns, phone numbers |

Fraunces adds warmth and character to marketing; it never appears in app UI. Countdown digits always use tabular figures so they don't jitter.

### 5.5 Spacing, radius, elevation, layout

- **Spacing scale (4 px base):** 0, 2, 4, 8, 12, 16, 20, 24, 32, 40, 48, 64, 80, 120.
- **Radius:** `sm 8` (chips, inputs), `md 12` (buttons), `lg 20` (cards), `xl 28` (sheets, hero card), `full` (orb, avatars, beads).
- **Elevation (dark):** expressed by lighter surface + 1 px inner top highlight `inset 0 1px 0 rgb(255 255 255 / .04)`, not big drop shadows. Levels: bg → surface → card → overlay (`night-700` + 8 % white overlay + backdrop blur 16 px).
- **Breakpoints:** `sm 640`, `md 768`, `lg 1024`, `xl 1280`. App max content width 720 px (single column feels calmer); landing max 1200 px.
- **Touch targets:** ≥ 48 × 48 px for all app controls; SOS ≥ 64 px tall.
- **Safe areas:** respect `env(safe-area-inset-*)` for the bottom bar and SOS.

### 5.6 Iconography and illustration

- Lucide icons at 20 px (UI) and 24 px (primary actions), stroke 1.75.
- Custom marks: Companion Orb, Journey Thread, check-in bead, moon-to-sun brand mark. Drawn as SVG components, coloured by tokens.
- Illustration style: flat night scenes with soft gradients and small warm lights (windows, streetlamps). No faces, no fear imagery, no shadowy figures.

### 5.7 Token implementation sketch

```css
/* web/app/globals.css */
@import "tailwindcss";

@theme {
  --color-night-950: #120A16;  --color-night-900: #1A0F1F;
  --color-night-800: #22152A;  --color-night-700: #2C1B32;
  --color-night-600: #3E2A45;  --color-night-500: #5A4463;
  --color-dusk-300:  #A795BF;  --color-mist-200:  #CBBCD3;
  --color-ink-50:    #FBF6FC;  --color-rose-400:  #FF8FA3;
  --color-rose-950:  #2A0F18;  --color-gold-300:  #F4D58D;
  --color-safe-400:  #7FD6A8;  --color-warn-400:  #FFB86B;
  --color-danger-400:#FF6B70;  --color-danger-600:#C42B36;

  --font-sans: "Inter Tight", ui-sans-serif, system-ui, sans-serif;
  --font-display: "Fraunces", ui-serif, Georgia, serif;
  --font-mono: "JetBrains Mono", ui-monospace, monospace;

  --radius-sm: 8px; --radius-md: 12px; --radius-lg: 20px; --radius-xl: 28px;

  --ease-calm: cubic-bezier(0.22, 1, 0.36, 1);   /* standard enter */
  --ease-exit: cubic-bezier(0.4, 0, 1, 1);       /* exits */
}

:root, [data-theme="night"] {
  --color-bg: var(--color-night-900);   --color-surface: var(--color-night-800);
  --color-card: var(--color-night-700); --color-line: var(--color-night-600);
  --color-text: var(--color-ink-50);    --color-muted: var(--color-mist-200);
  --color-accent: var(--color-rose-400);--color-on-accent: var(--color-rose-950);
  --color-confirmed: var(--color-gold-300); --color-sos: var(--color-danger-600);
}
[data-theme="daybreak"] { /* values from §5.2 */ }
```

Mirror the motion tokens (§7.1) in `web/lib/motion.ts` so CSS and Motion share one source of numbers.

---

## 6. Components

Each component lists variants, states and a11y notes. Build them in `web/components/ui` (primitives) and `web/components/journey`, `web/components/voice` (product).

### 6.1 Primitives

| Component | Variants | Notes |
|---|---|---|
| **Button** | `primary` (rose fill), `secondary` (card fill + line), `ghost`, `confirm` (gold), `danger` (only for SOS and destructive) ; sizes `md 48`, `lg 56` | Press: scale 0.97 over 90 ms. Loading: label stays, spinner replaces icon, width locked (no layout shift). Disabled: 40 % opacity + `aria-disabled` |
| **Chip** | `status`, `filter`, `quick-action` (+10 min) | Quick-action chips are 40 px tall with 48 px hit area |
| **Input / Select / Time** | default, filled-from-default ("usual" tag), filled-from-voice (rose left bar for 1.2 s), error, disabled | Labels always visible, never placeholder-only. Times use the user's timezone and show it |
| **Stepper** (interval, count, retries) | numeric with − / + | Separate controls for check-in count, interval and retries, with plain-language helpers ("3 calls, every 15 min" / "If I miss one, try 2 more times") |
| **Card** | `default`, `active` (accent glow), `confirmed`, `escalated` (danger left edge 4 px), `muted` | |
| **Sheet** (Vaul) | bottom sheet on mobile, dialog on desktop | Focus trapped, drag-to-dismiss only when nothing unsaved |
| **Undo snackbar** (Sonner) | `info`, `undo` | 10 s with a thin progress line; pauses on hover and focus; announced via `aria-live="polite"` |
| **Skeleton** | text, card, row | Shimmer disabled under reduced motion (static tint instead) |

### 6.2 Product components

**Companion Orb** (`components/voice/CompanionOrb.tsx`). The visual identity of the voice agent. A soft radial gradient sphere (rose core, dusk halo) with five states:

| State | Visual | Driven by |
|---|---|---|
| `idle` | Slow breathe: scale 1 → 1.03, 4 s loop | — |
| `connecting` | Halo rotates, 1.2 s loop | Pipecat client connecting |
| `listening` | Halo radius follows mic level (smoothed) | Local track analyser |
| `thinking` | Three dots orbit slowly; core dims 10 % | Between user turn end and bot speech start (RTVI events) |
| `speaking` | Core brightens; surface ripples follow bot audio level | Remote track analyser |
| `error` / `ended` | Halo collapses to a ring, mist colour | Disconnect / timeout |

Always paired with a text label for the state ("Listening…", "NightShift is speaking") in an `aria-live="polite"` region. Under reduced motion: no scale or ripple; state is shown by colour, a static ring and the label.

**Mic button.** 72 px circle under the orb. Tap to start, tap to stop. Shows a mic-level ring. Has a visible "Type instead" link beside it at all times.

**DraftJourneyCard** (`components/voice/DraftJourneyCard.tsx`). Rows: From, To, Leaving, Arrive by / Duration, Check-in calls, Every, If I miss one, Tell, Share location, Travel mode. Row states: `missing` (dashed, question text), `from-default` ("usual" tag), `just-filled` (highlight animation §7.5), `filled`, `needs-confirmation` (gold outline). Each row is tappable to edit by hand.

**Live Journey Card** (§3.1) with **Check-in Ring**: SVG circle, stroke-dashoffset animated from interval start to next due time; updates once per second with tabular-number text. Becomes warn-coloured when a check-in is in progress or missed.

**Journey Thread.** Horizontal (cards) or vertical (journey page) path: origin node → check-in beads → destination node. Bead states map one-to-one to `check_ins.status`: `pending` (hollow), `in_progress` (pulsing rose), `confirmed_safe` (gold fill + tick), `no_answer` / `unreachable` / `failed` / `uncertain` (warn, each with its own icon and label, never merged, per build spec §4.1), `skipped` / `superseded` (faint, dashed). The traveller marker shows elapsed time, not GPS position, until iteration 4 adds location; label it "estimated" when it's time-based.

**Proposal Banner.** "NightShift heard: *call my sister if I don't answer*. Make Sister your contact for this journey?" Confirm (gold) / Reject (ghost). Shows a 5-minute expiry hint (proposals expire per build spec §5.3).

**Event Timeline row.** Icon by provenance (§3.3), summary sentence, relative time with absolute time on hover/focus, actor tag (Web, Voice, Call, System).

**SOS control.** Full-width danger button, 64 px. Hold-to-confirm with a fill progress (1.0 s); release early cancels. Accessible alternative: activating via keyboard or screen reader opens a one-step confirm dialog instead of requiring a hold. After trigger: shows exactly the honest copy from the build spec and the "Call 112" button (`tel:112`). No celebratory or "help is on the way" motion.

**Live strip.** 44 px bar above the bottom nav during an active journey: destination, countdown, status dot. Tap expands to the journey page with a shared-layout transition.

### 6.3 Content and voice of the UI

- Second person, short sentences, no jargon. "Your next check-in is at 10:15 PM" not "Next scheduled outbound call: 22:15".
- Say what will happen, then the action: "We'll call you every 15 minutes. Start journey".
- Never: "You're safe", "Help is on the way" (unless a real integration confirms), "Don't worry".
- Empty states are warm and point to the next action: "No journeys yet. Heading somewhere tonight?"
- Times always in the user's timezone with AM/PM for `en`, and Devanagari numerals optional for `hi` later.

---

## 7. Motion system

### 7.1 Motion tokens

```ts
// web/lib/motion.ts
import type { Transition } from "motion/react";

export const duration = {
  instant: 0.09,   // press feedback
  fast: 0.16,      // hovers, chips, small fades
  base: 0.24,      // most UI transitions
  slow: 0.4,       // sheets, page transitions
  story: 0.8,      // landing reveals only
} as const;

export const ease = {
  calm: [0.22, 1, 0.36, 1],   // enter
  exit: [0.4, 0, 1, 1],       // leave
  inOut: [0.65, 0, 0.35, 1],  // move between two resting points
} as const;

export const spring = {
  snappy: { type: "spring", stiffness: 500, damping: 34, mass: 0.8 } satisfies Transition, // buttons, toggles
  calm:   { type: "spring", stiffness: 260, damping: 30 } satisfies Transition,            // cards, layout
  soft:   { type: "spring", stiffness: 120, damping: 20 } satisfies Transition,            // orb, landing
} as const;

export const stagger = { list: 0.04, words: 0.06, steps: 0.12 } as const;
```

Rules of thumb:
- App UI transitions stay ≤ 240 ms. Only sheets and route changes reach 400 ms. Only the landing page uses `story`.
- Enter with `ease.calm`, exit faster than enter (about 70 % of the duration) with `ease.exit`.
- Animate only `transform` and `opacity` (and `filter`/`clip-path` sparingly on the landing page). Never animate `width`, `height`, `top` or `left` directly; use Motion's `layout` for size and position changes.
- Distance: things move 8–16 px in the app, up to 40 px on the landing page.

### 7.2 Setup with Motion for React

```tsx
// web/app/providers.tsx
"use client";
import { LazyMotion, MotionConfig, domAnimation } from "motion/react";

export function MotionProviders({ children, userPref }: { children: React.ReactNode; userPref: "system" | "reduced" | "full" }) {
  const reducedMotion = userPref === "system" ? "user" : userPref === "reduced" ? "always" : "never";
  return (
    <LazyMotion features={domAnimation} strict>
      <MotionConfig reducedMotion={reducedMotion} transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}>
        {children}
      </MotionConfig>
    </LazyMotion>
  );
}
```

- Use `m.div` (not `motion.div`) inside `LazyMotion` with `strict` so the full bundle is never pulled in by accident.
- Load `domMax` (layout animations, drag) with a dynamic import only in islands that need `layout`/`layoutId`: DraftJourneyCard, Live strip → journey page, landing sentence demo.
- `MotionConfig reducedMotion="user"` turns off transform and layout animations when the OS asks for reduced motion; opacity fades stay. The in-app **Motion** setting (§3.4) overrides it.
- Keep animation variants in one place per component (`variants` objects), named by state (`missing`, `justFilled`, `filled`) so they read like the design.

### 7.3 Choreography patterns

| Pattern | Where | Spec |
|---|---|---|
| **Fade-rise** | Cards and sections entering | `opacity 0→1`, `y 8→0`, `duration.base`, `ease.calm` |
| **List stagger** | Dashboard lists, timeline | children `stagger.list`, max 8 staggered items, the rest appear together |
| **Shared element** | Live strip ↔ journey page header; dashboard card → journey page | `layoutId="journey-<id>"`, `spring.calm` |
| **Presence swap** | Orb label, status chips, proposal banner | `AnimatePresence mode="popLayout"`, fade + 4 px y |
| **Number roll** | ETA change (+20 min), countdowns | Old digits slide up and out, new slide in (each digit a span), `duration.fast` |
| **Highlight sweep** | Voice-filled fields | Rose left bar grows 0→100 % height, background tint fades from 12 % to 0 over 1.2 s |
| **Press** | All buttons and chips | `whileTap={{ scale: 0.97 }}`, `spring.snappy` |
| **Route transition** | App pages | Cross-fade 160 ms with 6 px y on the incoming page; no slide-over animations |
| **Scroll reveal** | Landing only | `whileInView` with `viewport={{ once: true, amount: 0.4 }}`, `duration.story` |
| **Scroll-linked scene** | Landing "How it works" | `useScroll({ target })` + `useTransform` to cross-fade the phone mock states; `useSpring` to smooth progress |

### 7.4 Landing page motion details

- **Sky:** CSS gradient with a 60 s background-position drift and ≤ 40 CSS stars with staggered `opacity` twinkle (2–6 s). Paused when the tab is hidden and under reduced motion.
- **Hero headline:** split by word, `stagger.words`, fade-rise 16 px. Finishes within 700 ms so it never delays reading.
- **Orb:** `spring.soft` breathe; reacts to the cursor with a gentle 6 px parallax on desktop pointer devices only.
- **"Hear a check-in":** plays audio; orb switches to `speaking` and follows the real audio level; captions appear word-by-word in sync (timestamps from a JSON file).
- **One-sentence demo:** transcript types at speech pace; each phrase underlines, then a chip flies from the phrase into its field on the card (`layoutId`), the ETA rolls +20, the contact row turns gold-outlined "needs confirmation". Loops after a 3 s rest; has a visible pause control (WCAG 2.2.2).
- **Journey Thread:** beads fill one by one (`stagger.steps`) as the section enters; the final destination node blooms gold.
- **Final CTA:** scroll-linked gradient from `--sky-night` to `--sky-dawn` across the last 60 % of the page.

### 7.5 App motion tied to real events

These animations are driven by real state, not timers. They're how the traveller sees the voice agent working.

| Event (build spec §8.3) | Animation |
|---|---|
| RTVI `draft_updated` | Changed rows get the highlight sweep, in the order the fields appear on the card; new values fade-rise; missing → filled rows morph via `layout` |
| `defaults_applied` | "usual" tag pops in with a 90 ms scale from 0.9 |
| `confirm_requested` | **Start journey** button: gold glow ring pulses (scale 1 → 1.04, 1.4 s loop) until tapped or the draft changes. Under reduced motion: static gold ring + "Tap to start" label |
| Journey confirmed | Button morphs into the Live Journey Card header (`layoutId`), first check-in bead lights up, the countdown ring draws on (600 ms) |
| `proposal_created` | Proposal banner slides down 12 px + fade; the affected row on the card gets a gold dashed outline |
| Change applied | ETA digits roll; thread re-lays out with `spring.calm`; superseded beads fade to dashed; Undo snackbar enters |
| Undo | Reverse of the applied animation, same duration |
| SSE journey update from another tab or a phone call | Same as the matching change, plus a 1-line "Updated by phone call" caption for 4 s |
| Check-in confirmed (iteration 3) | Bead fills gold with a single soft ring (no confetti) |
| Check-in missed | Bead turns warn colour, one gentle shake (x ±3 px, 2 cycles), never repeating |
| Escalated | Card gains the danger edge with a fade (no flashing, no shaking, no looping) |

### 7.6 Motion rules for safety moments

1. **Never gate a safety action on an animation.** SOS, I'm home, Cancel and Confirm fire their request on press; animation runs alongside.
2. **No looping animation in danger states.** Escalated and SOS states are still. Looping red reads as panic and can harm people with vestibular or anxiety conditions.
3. **Nothing flashes more than 3 times per second** (WCAG 2.3.1). No strobe, no fast blink.
4. **No celebratory motion** around safety events (no confetti on arrival). Arrival gets a calm gold bloom and the words "Journey complete".
5. **Reduced motion is a full experience,** not a broken one: every state stays readable through colour, icon and text.

### 7.7 Performance budget for motion

- Landing JS for motion islands ≤ 45 KB gzip total (LazyMotion `domAnimation` is the baseline; measure with `next build` output).
- No animation runs on more than ~20 elements at once in the app.
- Orb uses one `<canvas>` or a single SVG with CSS variables updated via `requestAnimationFrame`, not React state, for audio levels (avoid re-rendering at 60 fps).
- Pause all decorative loops when `document.hidden` is true.
- Test on a throttled mid-range Android profile before merging any new animation.

---

## 8. Accessibility

- WCAG 2.2 AA minimum. All text pairs in §5.1 meet ≥ 4.5:1; large text and icons ≥ 3:1.
- Focus ring: 2 px `--color-focus` with 2 px offset, always visible on keyboard focus.
- Every voice action has a typed equivalent; voice is never the only way.
- Live regions: orb state and transcript (`polite`), SOS result and escalation (`assertive`).
- Countdown: don't announce every second. Announce the next check-in time on page load and when it changes.
- Hold-to-trigger SOS has a single-action alternative (WCAG 2.5.1 / 2.5.7 spirit).
- Respect `prefers-reduced-motion`, `prefers-contrast: more` (raise line and muted text one step), and `forced-colors` (rely on borders, not glows).
- Language attribute switches to `hi` for Hindi content so screen readers pronounce it correctly.

---

## 9. Build plan (fits the build spec milestones)

| Step | When | Deliverable |
|---|---|---|
| D0 | Before M1 | Tokens in `globals.css`, `lib/motion.ts`, `MotionProviders`, fonts, theme switch, Button / Input / Card / Chip / Sheet / Snackbar primitives, a `/styleguide` dev-only page showing every token and component state |
| D1 | With M1–M2 | Auth screens, settings (incl. Motion and SOS preferences), contacts list |
| D2 | With M3 | Journey form with Steppers, Review screen, Journey Thread, Event Timeline |
| D3 | With M4 | Dashboard, Live Journey Card, Check-in Ring, live strip, status treatments, SSE-driven animations, Undo |
| D4 | With M6 | Companion Orb (audio-reactive), DraftJourneyCard live-fill animations, Proposal Banner, voice change sheet |
| D5 | After M6 (or in parallel by a second person) | Landing page sections 1–10, OG image, `/safety` page |
| D6 | Before demo | Accessibility pass, reduced-motion pass, performance budget check, Playwright visual snapshots of key states |

**Done when (design acceptance):**
- `/styleguide` shows every token and every component state in both themes.
- Turning on OS reduced motion leaves every screen fully usable with no transform animations.
- A voice-created journey visibly fills the card field by field, and the Start journey pulse appears only after `confirm_requested`.
- Lighthouse mobile on the landing page: Performance ≥ 90, Accessibility 100.
- A tester who's never seen the app can say what changed after a voice change, and find Undo.

---

## 10. Open design decisions

| Decision | Recommendation | Why |
|---|---|---|
| Display font | Fraunces for landing only | Warm, distinctive, free; keeps app UI clean with Inter Tight |
| Light theme in v1? | Yes, but polish dark first | Night is the main use; light helps daytime and some low-vision users |
| GSAP | Don't add unless the sticky scene needs pinning Motion can't do cleanly | One animation library is easier to keep consistent |
| Map in iteration 4 | Mapbox with a custom dark style from these tokens | Matches the night palette; Leaflet + OSM if cost matters |
| PWA / install prompt | Add a manifest and icons now; push notifications later | Makes "open NightShift" one tap on Android |
| Brand mark | Moon whose crescent fills into a sun (night → arrival) | Echoes the product story; animates nicely on load |
