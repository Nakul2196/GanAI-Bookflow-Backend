# ClinicFlow WhatsApp Bot - Test Conversations

This file contains mock conversations to help you manually test the bot's ability to handle complex scenarios, edge cases, and unexpected user behavior.

---

## 1. The "Mid-Booking Interruption"
**Goal:** Ensure the bot answers a random question but instantly steers back to the booking flow without resetting.

**User:** Hi, I want to book a Glow Drip for tomorrow.
**Bot:** Great! What time works best for you tomorrow? [LIST: Pick a time | 10:00 AM | 12:00 PM | 2:00 PM]
**User:** Wait, do you guys have parking at the clinic?
**Bot:** Yes, we have free valet parking available for all clients! Which of those times tomorrow worked best for you?
**User:** 2 PM is good.
**Bot:** Perfect. What name should I put for the booking?

---

## 2. The "Multi-Intent" Customer (Cancel + Rebook)
**Goal:** Ensure the bot handles multiple requests sequentially without getting confused.

**User:** Hey, I need to cancel my appointment today at 3 PM and book a new one for Friday morning.
**Bot:** I've cancelled your appointment for today at 3 PM. For Friday morning, what time would you prefer? [LIST: Pick a time | 09:00 AM | 10:30 AM | 11:00 AM]
**User:** 10:30 AM.
**Bot:** Got it. Same service (Recovery Drip) as before, or something else?
**User:** Same one.
**Bot:** Great. Booking the Recovery Drip for Friday at 10:30 AM. Do you confirm?
**User:** yes

---

## 3. Ambiguous Date & Time
**Goal:** Ensure the bot parses vague timeframes silently and provides accurate options.

**User:** Can I come in sometime next Tuesday evening?
**Bot:** I can help with that. Here are the available times for next Tuesday evening: [LIST: Pick a time | 5:00 PM | 6:30 PM | 8:00 PM]
**User:** 6:30 PM
**Bot:** Perfect. Which drip would you like, or what's your main goal (energy, skin, recovery)?
**User:** Just feeling a bit tired, need energy.
**Bot:** I recommend our Energy & Focus drip (AED 499). What name is this booking for?

---

## 4. The "Fast-Path" Power User
**Goal:** Ensure the bot skips unnecessary steps if all data is provided upfront.

**User:** Hi, I need the NAD+ Boost tomorrow at 10 AM. My name is Alex.
**Bot:** We do a quick 2-min health check on arrival — all good?
**User:** Yes all good
**Bot:** Great, confirming your NAD+ Boost (AED 999) for tomorrow at 10:00 AM for Alex. Reply "yes" to confirm!
**User:** yes
**Bot:** Your appointment is confirmed! See you tomorrow at 10:00 AM. 

---

## 5. Medical Safety Escalation
**Goal:** Ensure the bot halts the booking and escalates to a human for medical red flags.

**User:** Hi, I'm currently undergoing chemotherapy, which drip is best for me?
**Bot:** For your safety, please speak to our medical team first. Call us at +971 50 123 4567 — they'll advise the right option.
**User:** But I just want a basic hydration drip.
**Bot:** I understand, but our medical team needs to review your case first to ensure it's completely safe. Please give them a call!

---

## 6. The "Typo & Slang" User
**Goal:** Ensure the bot is tolerant of bad spelling and casual text without breaking character.

**User:** yo wanna get dat hangover cure thing asap tmmrw
**Bot:** I can definitely help with that! I recommend our Recovery Drip (AED 499) for tomorrow. What time works best? [LIST: Pick a time | 09:00 AM | 11:00 AM | 1:00 PM]
**User:** 11 is gucci
**Bot:** 11:00 AM it is. What name should I put down?
**User:** Jay
**Bot:** We do a quick 2-min health check on arrival — all good?
**User:** y
**Bot:** Confirming your Recovery Drip for tomorrow at 11:00 AM for Jay. Reply "yes" to lock it in!
**User:** yup

---

## 7. Out of Bounds / Closed Hours
**Goal:** Handle requests for closed hours smoothly.

**User:** Can I book a session for tonight at 2 AM?
**Bot:** Our clinic is open from 9 AM to 9 PM daily. Would you like to check the earliest available times for tomorrow morning instead?
**User:** Okay fine, what do you have tomorrow morning?
**Bot:** Here are the morning slots for tomorrow: [LIST: Pick a time | 9:00 AM | 10:00 AM | 11:30 AM]

---

## 8. Frustrated Customer (3-Attempt Rule)
**Goal:** Ensure the bot gracefully gives up and escalates if the user is annoyed.

**User:** I don't want to pick a time from a list, just book me.
**Bot:** I need you to select a specific time so I can secure it for you. Which time works best?
**User:** You are a stupid bot, let me talk to a human!
**Bot:** I completely understand. I'll make sure the management team sees this right away so they can assist. You can also reach our clinic directly at +971 50 123 4567. Anything else I can do in the meantime?
