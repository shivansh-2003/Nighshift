# NightShift
## Product Ideation & Brainstorming Document

**Concept:** Voice-first AI Personal Safety Companion  
**Hackathon:** Twilio Voice AI Hackathon — Track 1: Voice AI Agent  
**Purpose:** Consolidate product vision, brainstorming, features, requirements, differentiation, MVP scope and proposed user experiences.

---

# 1. Product Overview

### What is NightShift?

NightShift is a voice-first personal safety companion that helps people stay connected with trusted contacts while travelling alone.

Users configure their emergency contacts, start a journey, define their expected arrival time, and choose how frequently NightShift should call them.

NightShift proactively initiates outbound voice calls to check on the user's safety. If the user misses check-ins or explicitly requests assistance, the system follows the configured escalation procedure and notifies designated emergency contacts with relevant journey information and the latest available location.

Users can manage their journeys through voice and text. Trusted contacts can also interact with NightShift through voice to understand an incident and request assistance.

### Core product proposition

**"Set your destination. Set your safety preferences. Let NightShift check that you arrive safely."**

NightShift aims to make personal safety proactive rather than dependent on someone remembering to share their location or manually send updates.

---

# 2. Problem Statement

People frequently travel alone for different reasons:

- Women travelling alone, particularly at night.
- Students returning from college or coaching.
- Employees commuting home after late working hours.
- People travelling through unfamiliar locations.
- Individuals travelling alone in unfamiliar cities.

Existing personal safety applications commonly offer location sharing, emergency contacts, SOS alerts and journey tracking.

However, users may still need to manually initiate these actions, remember to share their location, or communicate with their contacts.

NightShift explores a different experience:

**What if an AI agent proactively checked on someone during their journey, understood changes to their plans through natural conversation, and helped coordinate a response if they did not respond or explicitly needed help?**

---

# 3. Target Audience

The proposed positioning is a broad personal safety platform.

### Primary initial audience

Women travelling alone, particularly during evening and night journeys.

### Other potential users

- College students.
- Working professionals.
- Night-shift employees.
- Solo travellers.
- People travelling in unfamiliar areas.

The product should support different audiences without restricting its underlying functionality to one demographic.

---

# 4. Product Modules

NightShift can be organized into six major product modules.

## 4.1 Safety Profile

Users configure their safety preferences once.

Potential features:

- User profile.
- Emergency contact management.
- Contact names and phone numbers.
- Emergency contact verification and consent.
- Location-sharing permissions.
- Default safety preferences.
- Preferred notification channels.
- General escalation preferences.

Emergency contacts should be reusable across multiple journeys.

## 4.2 Journey Manager

Users create and manage individual journeys.

A journey can contain:

| Attribute | Description |
|---|---|
| Starting location | Where the user begins |
| Destination | Where the user intends to go |
| Expected arrival | Expected arrival time |
| Journey duration | Estimated travel duration |
| Route | Journey displayed on a map |
| Check-in configuration | Number of outbound calls |
| Call interval | Time between consecutive calls |
| Emergency contact | Accepted contact selected for escalation |
| Journey status | Scheduled, active, completed or escalated |

The map should display the journey and the user's location while monitoring is active.

## 4.3 Voice Safety Agent

This is the central product experience.

The AI agent should:

- Initiate scheduled outbound calls.
- Conduct conversational safety check-ins.
- Understand natural-language responses.
- Accept journey modifications through voice.
- Recognize explicit requests for assistance.
- Initiate configured escalation workflows.
- Provide journey-related updates.

Voice should be the primary interaction mechanism, with text and the application providing supporting functionality.

## 4.4 Emergency Coordination

This module handles communication with trusted contacts.

Potential features:

- SMS notifications.
- Location sharing.
- Outbound calls to emergency contacts.
- Journey status notifications.
- Missed-check-in notifications.
- Incident summaries.
- Trusted-contact conversational assistant.
- Human handover when needed.

## 4.5 Trusted Contact Intelligence

This module makes emergency contacts active participants in the safety workflow rather than passive recipients of alerts.

Trusted contacts should be able to call NightShift, ask questions about an incident, receive authorized journey information and request appropriate assistance.

The module should provide a conversational understanding of what happened and what actions are available.

## 4.6 Mutual Consent & Trusted Contact Verification

This module establishes a trusted relationship between a NightShift user and their nominated emergency contacts.

Adding someone's name and phone number should not automatically make them an active emergency contact.

The nominated person must explicitly accept the invitation before NightShift can treat them as an accepted emergency contact.

This creates a mutual-consent layer in which both parties acknowledge their participation in the safety relationship.

---

# 5. Mutual Consent & Trusted Contact Verification Layer

**Proposed feature name: Mutual Consent & Trusted Contact Verification**

This is a core trust and privacy feature of NightShift.

### The problem it addresses

A user might enter someone's phone number as an emergency contact without that person knowing they have been nominated.

That person may subsequently receive automated calls, emergency notifications and sensitive location information without having knowingly agreed to participate.

NightShift should prevent this.

### Proposed user journey

**Step 1: User adds an emergency contact**

The NightShift user enters:

- Contact's name.
- Phone number.
- Relationship with the user (optional).

**Step 2: NightShift sends an invitation**

The nominated contact receives an SMS containing a secure invitation link.

Example:

"Someone has invited you to become their emergency contact on NightShift. Review the invitation to understand what this means and decide whether to accept."

The invitation should identify the person who nominated them.

**Step 3: Contact reviews the invitation**

The invitation page explains:

- Why they have been nominated.
- What being an emergency contact involves.
- What notifications they may receive.
- When they may receive automated calls.
- Whether and when location information may be shared.
- How they can interact with the NightShift conversational assistant.
- How they can withdraw their consent.

**Step 4: Contact makes a decision**

The nominated contact can:

- Accept invitation.
- Decline invitation.

Acceptance should be an explicit action rather than an automatic consequence of opening the link.

**Step 5: NightShift updates the relationship**

If accepted, the contact becomes an active, accepted emergency contact.

If declined or unanswered, the contact must not be treated as an accepted emergency contact.

### Illustrative invitation experience

**NightShift Emergency Contact Invitation**

A user has invited you to become one of their emergency contacts.

By accepting, you agree to:

- Receive emergency notifications when configured escalation conditions are met.
- Receive relevant journey information.
- Receive the user's latest available location when sharing is authorized.
- Receive automated voice calls from NightShift when escalation requires it.
- Interact with NightShift's conversational incident assistant.

You can withdraw your acceptance at any time.

**Actions:**
- Accept invitation.
- Decline invitation.

This is an illustrative invitation experience, not a live invitation.

## 5.1 Emergency Contact Lifecycle

NightShift should maintain explicit relationship statuses.

| Status | Meaning |
|---|---|
| Pending | Invitation sent and awaiting response |
| Accepted | Contact explicitly consented |
| Declined | Contact rejected the invitation |
| Expired | Invitation was not accepted within its validity period |
| Revoked | Either party ended the relationship |
| Suspended | Contact details or invitation require re-verification |

The application should clearly distinguish accepted contacts from pending or declined contacts.

Only accepted contacts should be eligible for routine emergency-contact escalation.

## 5.2 Ongoing Consent and Revocation

Consent should not be treated as permanent or irreversible.

**User can revoke the relationship**

The NightShift user can remove an emergency contact at any time.

**Emergency contact can withdraw consent**

The nominated person can revoke their acceptance through the invitation link or their account.

**Invitation expiry**

Unanswered invitations should expire after a defined validity period. The user can send a new invitation if needed.

**Material changes require renewed consent**

If NightShift significantly changes what information is shared or what responsibilities the emergency contact accepts, the contact should be informed and asked for renewed consent.

## 5.3 Separate Permission Categories

Accepting an emergency-contact invitation should not automatically mean accepting unrestricted access to all user information.

NightShift should distinguish the following permissions:

| Permission | What it allows |
|---|---|
| Emergency notifications | Receive configured escalation alerts |
| Journey information | Receive relevant information about an active incident |
| Location sharing | Receive the latest available location during authorized incidents |
| Conversational assistance | Ask NightShift about authorized incident information |
| Assistance requests | Request permitted actions, such as another check-in call or human handover |

These permissions should be clearly explained during the invitation process.

The traveller's consent to location sharing remains necessary. The emergency contact's acceptance does not grant unrestricted or continuous tracking access.

## 5.4 Mutual Trust Principles

- Do not activate a contact before explicit acceptance.
- Do not disclose journey or location information to pending or declined contacts.
- Allow both parties to revoke the relationship.
- Keep a record of invitation and consent status.
- Verify that the invitation is being accepted by the intended phone-number owner.
- Use secure, time-limited invitation links.
- Do not allow unauthorized people to change another user's journey.
- Make the active trusted-contact relationship visible to the user.

### Core principle

**Adding someone makes them a nominated contact. Accepting the invitation makes them a trusted emergency contact.**

---

# 6. Journey-Specific Check-in Configuration

An important confirmed requirement:

**The number of outbound check-in calls and the time intervals between calls must be configured separately for each journey.**

These are not permanent settings in the user's safety profile.

### Example

A user creates a journey from the office to home.

| Configuration | Example |
|---|---|
| Starting location | Office |
| Destination | Home |
| Expected journey duration | 60 minutes |
| Number of outbound calls | 3 |
| Interval between calls | Every 15 minutes |
| Emergency contact | Accepted sister contact |

NightShift schedules three check-in calls according to this journey's configuration.

When the journey is completed, these settings no longer apply to the next journey.

### Important distinction

**Safety Profile**
- Emergency contacts.
- Contact details and verification.
- Consent status.
- Permissions.
- Default preferences.
- General escalation preferences.

**Journey Configuration**
- Starting point.
- Destination.
- Expected arrival time.
- Journey duration.
- Number of outbound check-in calls.
- Time intervals between calls.
- Accepted emergency contact selection.
- Additional journey instructions.

Users can optionally save default preferences to speed up journey creation, but every journey should allow individual configuration and overrides.

### Scheduled calls versus retry attempts

These must be separate settings.

- Scheduled check-in calls determine how many proactive calls NightShift makes during a journey.
- Retry attempts determine how many times NightShift tries again after an unanswered check-in.

This distinction is important when interpreting user instructions and designing escalation policies.

---

# 7. Natural-Language Journey Creation

Users should be able to create journeys conversationally rather than manually filling out several fields.

### Example

User:

"I'm going from my office to home. It usually takes 45 minutes. Call me every 15 minutes. If I don't respond after two attempts, notify my sister and share my last known location."

NightShift understands the request and prepares the configuration:

| Extracted information | Value |
|---|---|
| Starting location | Office |
| Destination | Home |
| Expected duration | 45 minutes |
| Check-in interval | 15 minutes |
| Scheduled call count | To be confirmed |
| Retry attempts | 2 |
| Emergency contact | Sister, if invitation accepted |
| Location sharing | During active journey |
| Escalation | Notify sister and share last known location |

The user should review and confirm the configuration before the journey becomes active.

If the nominated sister has not accepted the emergency-contact invitation, NightShift should inform the user and ask them to select another accepted contact or invite the sister.

---

# 8. Hero Feature 1: One-Sentence Journey Control

**Proposed feature name: Conversational Journey Replanning**

This is one of NightShift's defining product experiences.

The user should be able to change multiple aspects of an active journey through a single natural-language voice instruction.

### The magic moment

User:

"My cab is taking a different road. Give me 20 more minutes, and if I don't answer, call my sister."

NightShift:

"Understood. I'll extend your expected arrival by 20 minutes. I'll continue monitoring your journey. If you miss your next check-in and don't respond after the configured retries, I'll call your sister and share your latest available location."

NightShift updates the active journey after confirming the changes with the user.

### What NightShift needs to understand

| User instruction | Journey modification |
|---|---|
| "My cab is taking a different road." | Record a user-reported route change |
| "Give me 20 more minutes." | Extend expected arrival time |
| "If I don't answer..." | Update or confirm escalation condition |
| "Call my sister." | Select sister as escalation contact, provided she has accepted the invitation |

### Additional example interactions

| User says | NightShift understands |
|---|---|
| "I'm running 20 minutes late." | Extend expected arrival |
| "I'm changing my destination to my friend's house." | Update destination |
| "Don't call me for the next 15 minutes." | Temporarily adjust check-in schedule |
| "I'm taking a different cab." | Update journey context |
| "If I don't answer, call my sister first." | Update escalation contact |
| "I'm home. You can stop tracking." | Complete journey and stop location sharing |

### Context-aware journey management

NightShift should maintain the context of the active journey.

For example:

- Initial journey: Office to home.
- User changes destination to a friend's house.
- User extends expected arrival by 20 minutes.
- User changes the first escalation contact.

All modifications should apply to the same active journey.

### Safety and confirmation rules

- Changes to ETA can be confirmed conversationally.
- Changes to emergency contacts should require confirmation.
- Changes to location-sharing permissions should require confirmation.
- The user should be able to cancel or reverse a change.
- A reported route deviation must not automatically be treated as proof of danger.

---

# 9. Hero Feature 2: Conversational Trusted-Contact Assistant

**Proposed feature name: Trusted Contact Intelligence**

This feature makes NightShift useful to both the traveller and the people who care about them.

Trusted contacts can call NightShift and ask questions about an incident.

### Example scenario

The sister receives a notification because the user has missed a check-in.

She calls NightShift.

**Sister:** "I'm calling about my sister. What's happening?"

**NightShift:** "She was travelling home. Her last confirmed safety check-in was at 10:15 PM. She has not responded to the subsequent check-in."

**Sister:** "Where was she last located?"

**NightShift:** "Her last available location was near the reported route deviation. The location was last updated at 10:24 PM."

**Sister:** "Can you connect me to someone who can help?"

**NightShift:** "I can help you contact another designated trusted contact or local emergency services. Which would you prefer?"

This transforms NightShift from a notification system into a conversational incident information assistant.

## 9.1 Journey Information

The trusted contact can ask:

- "Where was she last located?"
- "When did she last confirm she was safe?"
- "What was her expected arrival time?"
- "Was she travelling home or somewhere else?"
- "Did she report any changes to her journey?"
- "When was the last successful check-in?"

NightShift answers using the authorized journey information.

## 9.2 Incident Timeline

One of the most valuable capabilities is a conversational incident timeline.

| Time | Event |
|---|---|
| 10:00 PM | Journey started |
| 10:15 PM | User confirmed safety |
| 10:20 PM | User reported a different route and extended arrival |
| 10:30 PM | Scheduled check-in unanswered |
| 10:35 PM | Configured retry policy completed |
| 10:36 PM | Sister notified |

The timeline should distinguish between user-confirmed events, system-generated events, user-reported information and estimated or unavailable information.

## 9.3 Guided Assistance

The sister can ask:

- "What should I do now?"
- "Can you call her again?"
- "Can you share her latest location with me?"
- "Can you connect me to her other emergency contact?"
- "How can I contact emergency services?"

NightShift can guide the sister through available options.

For urgent danger, it should direct the sister to local emergency services without delaying action.

## 9.4 Requesting Actions

The trusted contact should be able to request certain actions, subject to permissions.

Examples:

- Request another check-in call to the traveller.
- Request an updated location.
- Request a notification to another authorized contact.
- Ask NightShift to attempt another contact call.
- Request a human handover.

The sister should not automatically receive unrestricted control over the user's journey.

## 9.5 Human Handover

NightShift should support an appropriate handover when an AI conversation is insufficient.

Potential destinations:

1. Another designated trusted contact.
2. A nominated human support person, if available.
3. Local emergency services, where appropriate.

NightShift should never imply that a human responder or emergency service is available unless an actual connection has been established.

---

# 10. Combined Concept: Two-Sided Safety Coordination

NightShift supports two different user experiences through the same journey context.

### Traveller experience

The traveller can:

- Create a journey using voice.
- Configure journey-specific check-ins.
- Receive proactive outbound calls.
- Update the journey through one sentence.
- Change their ETA and destination.
- Update escalation instructions.
- Request emergency assistance.

### Trusted-contact experience

The trusted contact can:

- Accept or decline an emergency-contact invitation.
- Receive escalation notifications after acceptance.
- Call NightShift to understand an incident.
- Ask when the user last confirmed safety.
- Ask for the latest available location.
- Understand the incident timeline.
- Request another check-in.
- Coordinate with other authorized contacts.
- Request human handover.

### Shared journey context

Both experiences use the same journey information, but have different permissions.

| Information or action | Traveller | Accepted trusted contact |
|---|---|---|
| Create journey | Yes | No |
| Modify journey | Yes | No, unless explicitly authorized |
| View journey status | Yes | Authorized information only |
| Access last available location | Yes | When authorized |
| Ask about incident timeline | Yes | When authorized |
| Request another check-in | Yes | Subject to policy |
| Change emergency contacts | Yes | No |
| Request human handover | Yes | Yes, subject to availability |

### Product principle

**The traveller controls the journey. The trusted contact receives the information and assistance necessary to respond.**

The mutual-consent relationship is a prerequisite for trusted-contact access.

---

# 11. Location Tracking and Map Experience

Location awareness is an important supporting feature.

### Proposed functionality

- User grants location permissions.
- Location monitoring begins when a journey is activated.
- The map displays the user's current or latest available location.
- The destination and journey route are displayed.
- Accepted, authorized emergency contacts can receive location information when escalation conditions are met.
- Location sharing ends when the journey is completed or cancelled.

### Privacy principles

- Do not track users continuously by default.
- Make active location sharing visible.
- Share location only with authorized contacts.
- Provide an option to cancel a journey.
- Define a location retention policy.
- Distinguish unavailable location from last known location.

A website can support profile management and journey configuration, but dependable background location monitoring will require a mobile application with appropriate permissions.

---

# 12. Outbound Voice Check-ins

Outbound calling is central to NightShift's identity.

The agent proactively calls the user according to the configuration of the active journey.

### Example interaction

**NightShift:**

"Hello! This is NightShift. I'm checking in on your journey home. Are you safe?"

**User:**

"Yes, I'm safe. I'm approximately halfway home."

**NightShift:**

"Great. Your journey is still active. I'll check in with you again according to your schedule. Have a safe journey."

The agent records the user's confirmation and updates the journey status.

### Possible check-in outcomes

- User confirmed safe.
- User requested assistance.
- User did not answer.
- Phone was unreachable.
- Call failed.
- User provided an uncertain response.

These outcomes must remain distinct.

A failed call should not automatically be interpreted as an emergency.

---

# 13. Escalation and Emergency Handling

NightShift needs a clearly defined escalation process.

### Proposed routine escalation

1. NightShift initiates the scheduled check-in.
2. If the user does not answer, it follows the configured retry policy.
3. If the user remains unreachable after the configured attempts, NightShift notifies the selected accepted emergency contact.
4. The notification includes relevant journey information and the latest available location, where authorized.
5. Depending on the escalation preference, NightShift can also call the emergency contact.

If no accepted emergency contact is available, NightShift should inform the user before activating a journey that depends on that contact for escalation.

### Separate emergency SOS functionality

Journey monitoring and explicit emergency SOS must be treated differently.

**Journey monitoring:** The user has not responded to a scheduled check-in.

**Emergency SOS:** The user explicitly says they are in danger or requests immediate assistance.

SOS should bypass the normal missed-check-in sequence and initiate the configured emergency response immediately.

### Important safety rules

- A missed call does not prove the user is in danger.
- GPS deviation does not prove the user is in danger.
- A stationary phone does not prove an emergency.
- Unavailable location must not be represented as a confirmed location.
- NightShift must never claim that emergency responders have been dispatched unless an actual integration confirms it.

---

# 14. Competitive Positioning and Differentiation

We discussed several existing products and services, including:

- bSafe.
- Life360.
- Noonlight.
- ORBII Teams.
- AssureOkay.
- OK Alone.

These products already cover several capabilities associated with personal safety, including location tracking, SOS alerts, emergency contacts, journey tracking and missed check-ins.

Therefore, NightShift should not claim that these individual features are new.

### Proposed differentiation

NightShift should focus on **voice-first safety orchestration**.

Its differentiation comes from combining:

1. Natural-language journey creation.
2. Journey-specific outbound call scheduling.
3. Proactive conversational check-ins.
4. One-sentence journey modification.
5. Context-aware escalation.
6. Conversational trusted-contact assistance.
7. Incident timeline and information retrieval.
8. Mutual consent and trusted-contact verification.
9. Human handover and trusted-contact coordination.

The product should demonstrate that the voice agent actively manages a multi-step workflow rather than merely answering questions.

---

# 15. MVP Scope

The MVP should focus on delivering one complete and convincing safety journey.

### Essential features

- User profile.
- Emergency contact management.
- Emergency contact invitation link.
- Explicit acceptance or decline.
- Emergency-contact lifecycle statuses.
- Consent revocation.
- Text-based journey creation.
- Voice-based journey creation.
- Destination and expected arrival configuration.
- Journey-specific outbound call count.
- Journey-specific call intervals.
- Map and active location display.
- Scheduled outbound check-in calls.
- Conversational safety confirmation.
- One-sentence active journey modification.
- Missed-check-in retry and escalation.
- Emergency contact SMS notifications.
- Outbound calls to emergency contacts.
- Trusted-contact conversational assistant.
- Incident timeline.
- Request another check-in.
- Human handover pathway.
- Manual SOS.
- Journey completion and cancellation.

### Useful additions

- Journey history.
- Detailed incident summaries.
- Multiple trusted contacts.
- Voice-based journey modification for more complex instructions.
- Contact-specific escalation preferences.

### Future possibilities

- Advanced route deviation detection.
- Fall or accident detection.
- More sophisticated risk assessment.
- Emergency service integrations.
- Additional contextual safety signals.

These future capabilities should not become dependencies for the initial MVP.

---

# 16. Twilio Voice AI Hackathon Relevance

**Track:** Track 1 — Voice AI Agent.

NightShift is a strong fit because it demonstrates an AI agent that performs real-world work through telephone interactions.

### Why it fits

- It initiates outbound voice calls.
- It conducts interactive conversations.
- It understands user responses.
- It modifies journey-related workflows.
- It triggers actions based on conversational outcomes.
- It communicates with trusted contacts.
- It supports two-sided conversational interaction.

### Potential judging strengths

| Judging category | Opportunity |
|---|---|
| Technological implementation | Real-time voice, outbound calling and multi-step workflows |
| Design | Voice-first journey creation and intuitive safety experience |
| Potential impact | Personal safety and assistance for people travelling alone |
| Innovation | Proactive conversational safety orchestration |
| Presentation | Compelling traveller and trusted-contact live demonstrations |

Our initial subjective assessment placed NightShift at approximately 9.2/10 for hackathon relevance and 8.6/10 for potential judging performance.

These are brainstorming estimates, not official scores or predictions.

### Submission requirements discussed

- Working voice AI agent.
- Public source-code repository.
- Visible open-source license.
- YouTube demonstration under three minutes.
- Phone number or call trigger for judges to test.
- Free testing access until judging concludes.

---

# 17. Proposed Hackathon Demonstration

The demonstration should communicate the product's value immediately.

### Suggested demo sequence

**0:00–0:20 — Create a journey**

The user tells NightShift:

"I'm travelling home. It will take around 40 minutes. Call me every 10 minutes."

NightShift understands the request and confirms the journey configuration.

**0:20–0:45 — Demonstrate mutual consent**

Show the user inviting their sister as an emergency contact. The sister receives the invitation, reviews the permissions and accepts.

**0:45–1:15 — Demonstrate the magic moment**

The user says:

"My cab is taking a different road. Give me 20 more minutes, and if I don't answer, call my sister."

NightShift updates the journey after confirmation.

**1:15–1:45 — Demonstrate outbound voice calling**

NightShift calls the user and conducts a natural safety check-in.

**1:45–2:10 — Demonstrate escalation**

The user misses a scheduled check-in. NightShift follows the configured retry policy and notifies the sister.

**2:10–2:40 — Demonstrate the sister's experience**

The sister calls NightShift and asks:

- "When did she last answer?"
- "Where was she last located?"
- "What happened after the route change?"

NightShift provides the incident timeline and offers an appropriate assistance pathway.

**2:40–2:55 — Closing statement**

"Getting home safely shouldn't be something you have to do alone."

The demo should use a clearly staged scenario and should not imply that AI can independently determine whether someone is in danger.

---

# 18. Product Decisions and Open Questions

| Area | Current direction | Status |
|---|---|---|
| Product positioning | Voice-first personal safety companion | Proposed |
| Initial audience | Broad platform, women travelling alone as initial audience | Recommended, not confirmed |
| User profile | Emergency contacts and preferences | Proposed |
| Emergency-contact invitation | Secure invitation link | Proposed |
| Mutual acceptance | Mandatory before activation | Confirmed product direction |
| Contact lifecycle | Pending, accepted, declined, expired, revoked, suspended | Proposed |
| Consent revocation | Both parties can withdraw | Proposed |
| Permission separation | Notifications, location, journey information and assistant access | Proposed |
| Journey creation | Voice and text | Proposed |
| Location | Active journey-based location monitoring | Proposed |
| Journey-specific call count | Configurable per journey | Confirmed |
| Journey-specific call interval | Configurable per journey | Confirmed |
| Retry policy | Separate from scheduled calls | Proposed |
| One-sentence journey modification | Natural-language active journey updates | Proposed hero feature |
| Trusted-contact assistant | Conversational incident information | Proposed hero feature |
| Trusted-contact actions | Request check-ins and assistance | Proposed |
| Human handover | Designated human or emergency service pathway | Proposed |
| Map | Display active journey and location | Proposed |
| Mobile application | Required for dependable background location | Proposed |
| Website | Profile and journey management | Proposed |
| SOS | Separate from routine journey monitoring | Recommended |

---

# 19. Final Product Vision

NightShift should become more than a location-sharing application.

It should act as a personal safety companion that:

- Understands where the user is going.
- Knows when the user expects to arrive.
- Proactively checks on the user through voice calls.
- Allows users to change their plans through one sentence.
- Coordinates with trusted contacts when required.
- Gives trusted contacts a conversational understanding of incidents.
- Ensures emergency contacts have explicitly accepted their responsibilities.
- Protects both parties through transparent consent and permission management.
- Helps coordinate appropriate assistance.
- Provides transparent information about journey and safety status.

The three defining product experiences are:

**1. One-sentence journey control:** The user can explain a change in their situation, and NightShift adapts the active journey.

**2. Conversational trusted-contact assistant:** A family member can call NightShift, understand what happened, ask questions and request assistance.

**3. Mutual consent and verification:** Emergency contacts must knowingly accept the invitation before becoming part of the user's trusted safety network.

Together, these features create a two-sided, consent-based voice safety coordination platform.

### Product tagline

**NightShift — A safer journey starts with a check-in.**
