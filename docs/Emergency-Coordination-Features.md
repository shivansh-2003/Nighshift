# Emergency Coordination: features and user interactions

**What this covers:** trusted-contact consent and verification, SMS notifications, and location sharing.
**What this is:** a non-technical description of what people see, do and receive. How to build it comes later.
**Status:** draft for review, 27 December 2026. It builds on sections 4.4, 5, 11 and 13 of the Product Ideation document. Rules marked **(proposed)** are new here and need your approval.

---

## 1. The idea in short

When a traveller may need help, NightShift tells someone they trust what happened, when, and where the traveller was last known to be.

That only works if three things are true:

1. **The contact agreed to it.** Nobody is alerted, called or shown a location until they have said yes.
2. **The message is clear and honest.** It says what NightShift knows and what it doesn't. A missed call is never described as proof of danger.
3. **Location stays private until it is needed.** Contacts see it only during an alert, and only if the traveller allowed it.

> **Adding someone makes them a nominated contact. Accepting makes them a trusted contact.**

### The two people in this document

| Person | Who they are | What they use |
|---|---|---|
| **Ananya**, the traveller | Going home late from the office | The NightShift web app and phone calls |
| **Priya**, the contact | Ananya's sister | Text messages, a web link and phone calls. She doesn't need an account or an app |

### How the three features fit together

| Stage | What happens | Feature |
|---|---|---|
| Before any journey | Ananya nominates Priya, and Priya accepts | Consent and verification |
| During a normal journey | Priya hears nothing, and Ananya's location stays private | Location sharing |
| When something is wrong | Priya gets a text with the facts and location, then a call | SMS and location sharing |
| When it is over | Priya gets a closing text, and location access ends | SMS and location sharing |

---

## 2. Feature 1: Mutual consent and trusted-contact verification

### 2.1 What it does

It makes sure a contact knows they were nominated, understands what they are agreeing to, and is really the person who owns that phone number. Either side can end the arrangement at any time.

### 2.2 The full interaction

**Step 1. Ananya adds Priya.**
Ananya enters Priya's name, phone number and, optionally, their relationship. NightShift asks what Priya may receive during an alert (see 2.4). Before sending, Ananya sees a preview of the invitation.

Ananya's own phone number must be verified first **(proposed)**. The invitation carries Ananya's name, so NightShift must know that it really comes from Ananya's phone.

**Step 2. Priya gets a text.**

> Ananya Sharma has asked you to be their emergency contact on NightShift, a travel safety service. See what this means and choose yes or no: [link]. The link works for 7 days.

The text gives no journey or location details.

**Step 3. Priya reads the invitation page.**
The page shows Ananya's name and the last four digits of Ananya's number, so Priya can check with Ananya directly. In plain language it explains:

- **Why you:** Ananya chose you as someone to tell if a journey goes wrong.
- **When you'll hear from us:** if Ananya misses check-in calls or asks for help. You won't hear about ordinary journeys.
- **What you may get:** a text, an automated call, journey details and a last known location.
- **What we ask of you:** try to reach Ananya, and call emergency services if you think there is danger.
- **What this is not:** you can't track Ananya, and you aren't promising to be available at all times.
- **How to stop:** use the same link. Every text to a contact includes it **(proposed)**.

**Step 4. Priya chooses.**

| Choice | What happens |
|---|---|
| **Accept** | Priya confirms the phone number (step 5) |
| **Decline** | Ananya sees "Declined". Priya isn't asked for a reason |
| **I don't know this person** | Ananya is told the number may be wrong, and this number gets no more invitations from Ananya **(proposed)** |
| **Closes the page** | Nothing changes. Opening the link is never treated as a yes |

**Step 5. Priya proves the phone is hers.**
NightShift texts a short code to the number Ananya entered, and Priya types it on the page. This stops someone with a forwarded link from accepting on Priya's behalf.

**Step 6. Both sides get confirmation.**
Ananya sees Priya marked **Accepted**. Priya gets a text:

> You're now an emergency contact for Ananya Sharma. We'll only message you if Ananya misses check-ins or asks for help. Change your mind any time: [link].

### 2.3 Contact statuses

| Status | What Ananya sees | Can Priya be alerted? | What Ananya can do |
|---|---|---|---|
| **Not invited** | "Send an invitation" | No | Invite |
| **Pending** | "Waiting for Priya, 5 days left" | No | Remind once, or cancel |
| **Accepted** | "Priya is your trusted contact" | **Yes** | Change permissions, or remove |
| **Declined** | "Priya said no" | No | Choose someone else, or ask once more |
| **Expired** | "Priya didn't answer in time" | No | Invite again |
| **Revoked** | "This arrangement has ended" | No | Invite again, if both want to |
| **Suspended** | "Priya's number needs checking" | No | Send a new invitation |

"Not invited" is an addition to the six statuses in the ideation document. It covers contacts saved before this feature existed.

**Limits on asking (proposed).** One reminder per invitation, and one new invitation after a decline. After a second decline, NightShift stops, so invitations can't be used to pester someone.

### 2.4 What each contact is allowed to receive

Accepting doesn't open everything. Ananya decides what to share, and Priya decides what to receive. Something is shared only when both agree.

| Permission | What it means for Priya | Starting choice (proposed) |
|---|---|---|
| **Alerts by text** | Told when something is wrong | Always on. Without it, Priya isn't an emergency contact |
| **Alert calls** | Also gets an automated call | On |
| **Journey information** | Start, destination, expected arrival and last safe check-in | On |
| **Location** | Last known location, during an alert only | Off until Ananya turns it on |
| **Ask the assistant** | Can ask NightShift questions about the alert | On |
| **Ask for actions** | Can request another check-in call | Off until that feature is built |

### 2.5 Changing or ending the arrangement

- **Ananya removes Priya.** It takes effect immediately. NightShift does not text Priya about it. Ananya is told this and can choose to let Priya know **(proposed)**. Some travellers may need to remove a person without drawing attention to it.
- **Priya withdraws.** This works from the link. Replying to a text doesn't work, because Twilio doesn't support two-way texting in India. Ananya is told straight away.
- **Priya withdraws while Ananya is travelling.** Ananya gets a text and an in-app warning: "Priya can no longer be alerted for this journey. Choose another contact." Check-in calls continue.
- **Priya's number changes.** The contact is suspended until the new number accepts.
- **The terms change.** If NightShift wants to share more, or ask more of contacts, Priya must agree again. Until then, the old, narrower permissions apply.

### 2.6 Starting a journey

Only accepted contacts can be chosen. If Priya is still pending, Ananya sees:

> Priya hasn't accepted yet, so we can't alert Priya if something goes wrong. Choose another contact, or send Priya a reminder.

The voice assistant says the same when Ananya creates a journey by speaking.

---

## 3. Feature 2: SMS notifications

### 3.1 What it does

A text is the first thing a contact receives, because it can be read at any time, reread and shown to others. The call that follows makes sure it is noticed.

### 3.2 When something goes wrong

| | Missed check-ins | SOS |
|---|---|---|
| **What starts it** | Ananya doesn't answer, and the retries set for the journey run out | Ananya presses SOS or asks for help |
| **How soon Priya is told** | After the last retry | Immediately, with no retries first |
| **What Priya gets** | A text, then a call | A text, then a call |
| **What Ananya sees** | "We couldn't reach you, so we've told Priya" | "We're alerting Priya. If you're in danger, call 112" |

If Ananya chose **Text my contact only**, or Priya turned off calls, there is a text and no call.

### 3.3 The messages

**Missed check-ins, with location allowed**

> NightShift alert about Ananya. Ananya hasn't answered our check-in calls since 10:30 PM. This doesn't prove Ananya is in danger. Travelling from Office to Home, expected 10:45 PM. Last confirmed safe: 10:15 PM. Last known location: near MG Road at 10:24 PM. Map: [link]. Please try calling Ananya. We have not contacted the police.

**SOS**

> URGENT NightShift alert. Ananya asked for help at 10:32 PM. Travelling from Office to Home. Last known location: near MG Road at 10:31 PM. Map: [link]. Call Ananya now. If you think there is danger, call 112. We have not contacted the police.

**No location available.** The location line becomes: "We don't have a location for Ananya."

**Location not shared.** The location line becomes: "Location isn't shared for this journey."

**Ananya is back in touch**

> Update from NightShift: Ananya told us at 10:52 PM that they are safe. You may still want to call Ananya. Location sharing for this alert has ended.

The closing text reports what Ananya said. It doesn't say NightShift knows Ananya is safe.

### 3.4 Every text NightShift sends

| Text | Goes to | Sent when |
|---|---|---|
| Invitation | Contact | The traveller sends it |
| Invitation reminder | Contact | The traveller asks, once at most |
| Verification code | Contact | They tap Accept |
| Welcome confirmation | Contact | Acceptance is complete |
| Missed check-in alert | Accepted contact | Retries run out |
| SOS alert | Accepted contact | Immediately |
| Closing update | Contact who was alerted | The traveller confirms they are safe or ends the journey |
| Contact unavailable | Traveller | A contact withdraws during a journey |

Contacts get **no** texts about ordinary journeys: not when one starts, not after a safe check-in, and not on arrival. If routine texts are common, the one that matters is easier to miss.

### 3.5 Rules for every message

- Start with who it is about and what happened.
- Give a time for every fact.
- Say plainly when something is unknown.
- Never claim that help, police or an ambulance is on the way.
- Never ask for passwords or payment.
- Name NightShift inside the text. In India the sender shows as a random number, so contacts can't recognise or reply to it.

### 3.6 When a text doesn't get through

| Situation | What happens |
|---|---|
| An invitation can't be delivered | Ananya sees "We couldn't text this number. Check it and try again" |
| An alert text fails | NightShift still calls, if calls are allowed, and Ananya's timeline shows the failure |
| Priya doesn't pick up the call | NightShift tries again, up to three calls in total. The text stays as the written record |
| Neither the text nor the calls work | The timeline says Priya was not reached. It never says "contact alerted" |
| Ananya presses SOS twice in a row | Priya gets one alert, not two |

---

## 4. Feature 3: Location sharing

### 4.1 What it does

During a journey, NightShift remembers where the traveller was last seen. If there is an alert, the contact gets that location and its time. If there isn't, no contact ever sees it.

### 4.2 Ananya's experience

1. **Choosing.** When creating a journey, Ananya sees: "If we need to alert Priya, share my last known location?" The choice can differ for each journey.
2. **Permission.** The phone asks whether NightShift may use its location. If Ananya says no, the journey still works, and the screen says "Location is off. Priya won't see where you are."
3. **During the journey.** A visible label shows the state: "Location on, updated 2 minutes ago. Only you can see it." Ananya's map shows the last known position and the destination.
4. **Stopping.** One tap turns it off without ending the journey.
5. **During an alert.** The label changes to "Priya can see your last known location."
6. **Finishing.** When the journey is completed or cancelled, collection stops and Priya's map link stops working.

### 4.3 Priya's experience

The alert names the place and time, and links to a simple private page showing:

- the last known location on a map, with its time
- where Ananya was going and the expected arrival
- when Ananya last confirmed being safe
- buttons to call Ananya and to call 112

If a newer location arrives during the alert, the page updates. Priya can't see the route travelled, past journeys or anything outside this alert. Once the alert is over, the link says "This alert has ended."

### 4.4 Honest wording about location

| What NightShift knows | What it says |
|---|---|
| Updated in the last 15 minutes | "Last known location: near MG Road at 10:24 PM" |
| Older than 15 minutes | "Last known location, **40 minutes ago**: near MG Road" |
| Only a rough area | "**Approximate** area: MG Road" |
| No location | "We don't have a location for Ananya" |
| Turned off by the traveller | "Location isn't shared for this journey" |

NightShift never says "Ananya **is at**". Leaving the usual route, or staying in one place, never triggers an alert by itself.

### 4.5 An important limit

NightShift is a website today. It can only update location **while the journey page is open on the screen**. Once the phone is locked or Ananya switches apps, updates may stop. Reliable tracking in the background needs a mobile app.

So the journey screen must say: "Keep this page open to keep your location up to date." Alerts must always show how old the location is.

### 4.6 How long location is kept (proposed)

- Only the latest location is kept, not a trail.
- It is deleted 24 hours after the journey ends.
- A place name already sent in a text can't be taken back. The location choice tells Ananya this.

---

## 5. A complete example

| Time | What happens | What Ananya sees | What Priya sees |
|---|---|---|---|
| Monday | Ananya invites Priya | "Waiting for Priya" | An invitation text |
| Monday, later | Priya reads the page, accepts and enters the code | "Priya is your trusted contact" | A welcome text |
| Friday 10:00 PM | Ananya starts a journey home with location on | "Location on. Only you can see it" | Nothing |
| 10:15 PM | Ananya answers a check-in and says "I'm safe" | "Confirmed safe" | Nothing |
| 10:30 PM | The next check-in and its retries go unanswered | "We couldn't reach you" | Nothing yet |
| 10:36 PM | NightShift alerts Priya | "We've told Priya. Priya can see your last known location" | A text with a map link, then a call |
| 10:40 PM | Priya opens the link and calls Ananya | No change | Location, its time and call buttons |
| 10:52 PM | Ananya sees the messages and taps "I'm safe" | "We've updated Priya" | A closing text. The map link stops working |

---

## 6. Who can do what

| Action | Traveller | Accepted contact | Pending or declined contact |
|---|---|---|---|
| Invite or remove a contact | Yes | No | No |
| Withdraw from being a contact | Not applicable | Yes | Can decline |
| Receive an alert | Not applicable | Yes | **Never** |
| See journey details | Always | During an alert, if allowed | **Never** |
| See location | Always | During an alert, if allowed | **Never** |
| Turn location on or off | Yes | No | No |
| Change a journey | Yes | No | No |

The traveller can also see a history of what was sent to whom, and when.

---

## 7. What changes from today

From the current web and voice services:

| Area | Today | After this work |
|---|---|---|
| Consent | Every saved contact can be alerted without having agreed | Only accepted contacts can be alerted |
| Existing contacts | Usable immediately | Marked "Not invited". Travellers are asked to invite them |
| Alert text and call | Built, not yet tested with real phones | Adds location, permissions and a closing text |
| "Text my contact only" | Can be selected, but the contact is still called | Respected |
| Location setting | Can be selected, but no location is collected | Works, within the limit in 4.5 |

### Which service owns what (decided 27 December 2026)

**The web service owns everything about SMS, confirmation and location sharing.** This covers invitations, codes, accept, decline and withdrawal, welcome, alert and closing texts, delivery results, location collection and the contact's alert page.

**The voice service handles phone calls only.** For an alert, the web service sends the text and tells the voice service whether it was sent and what location may be spoken, so the call and the text agree.

This changes the current design:

- The alert text is sent by the voice service today. It needs to move to the web service.
- The web service needs its own access to Twilio messaging, with the same limit on which numbers can be texted during testing.
- Earlier technical documents say the web app never sends a text. This decision replaces that.

### Suggested build order

1. **Consent and verification.** Everything else depends on it.
2. **SMS improvements.** Respect "text only", then add the closing text and delivery results.
3. **Location sharing.** Last, because it needs permissions and the alert page.

### Not included here

- Contacts phoning NightShift to ask questions.
- Contacts asking for another check-in call.
- Handover to a human.
- Alerting a second contact if the first can't be reached. This matters most of the four, because today the alert ends with one person.
- Tracking with the screen off, which needs a mobile app.

---

## 8. Decisions for you

| # | Question | Recommendation | Why |
|---|---|---|---|
| 1 | Can a journey start without an accepted contact? | **No**, for the first version | Otherwise the traveller may believe someone will be told when nobody will |
| 2 | Is location sharing on or off at first? | **Off**, and asked clearly at the first journey. New journeys have it on today | Sharing a location should be a choice someone remembers making |
| 3 | Is a contact told when the traveller removes them? | **Not automatically.** The traveller chooses | Telling them could put some travellers at risk |
| 4 | How long does an invitation last? | **7 days**, with one reminder | Long enough to answer, short enough to stay relevant |
| 5 | How long is location kept after a journey? | **24 hours** | Covers a late question without building a location history |

---

## 9. How we'll know it works

- A pending, declined or removed contact receives no alert, journey detail or location.
- Opening an invitation link without tapping Accept changes nothing.
- Someone with a forwarded link can't accept without the code sent to the contact's phone.
- A contact set to "text only" gets a text and no call.
- Every location shown to a contact has a time beside it.
- After the journey ends, the contact's map link shows no location.
- If a contact couldn't be reached, the traveller's timeline says so.
- No message says help is coming.
