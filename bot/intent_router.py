"""
Lightweight intent detection — answers simple FAQs without calling Groq (saves quota).
Handles the 3-option menu: 1=Book, 2=Pricing, 3=FAQs.
"""

from __future__ import annotations

import re


def detect_intent(text: str) -> str:
    t = text.lower().strip()
    if not t:
        return "chat"

    # Quick-pick: user replies "1", "2", "3" from the welcome menu
    if t in ("1", "1️⃣", "book", "book appointment", "book an appointment"):
        return "book"
    if t in ("2", "2️⃣", "pricing", "pricing & services", "pricing and services"):
        return "services"
    if t in ("3", "3️⃣", "faq", "faqs", "help"):
        return "faq_menu"

    # Negative / decline — show menu again
    if re.match(r"^(no|nope|nah|not now|na|nahi|cancel it|never mind|nevermind)\.?$", t):
        return "greeting"

    # Cancel / Reschedule
    if re.search(r"\b(cancel|cancellation|call off)\b", t):
        return "cancel"
    if re.search(r"\b(reschedule|re-schedule|change (my )?(time|date|slot)|move (my )?appointment)\b", t):
        return "reschedule"

    # My bookings
    if re.search(r"\b(my )?(booking|appointment)s?\b", t) and not re.search(r"\b(book|new)\b", t):
        return "my_bookings"

    # Book
    if re.search(r"\b(book|slot|available|availability|appointment|schedule)\b", t):
        return "book"

    # Pricing / Services — check BEFORE location so "where are the services" hits this
    if re.search(r"\b(service|services|menu|price|prices|pricing|cost|rate|list|how much|charges?|offer|offers|what do you (have|offer|do)|what (can|do) you|drip|iv drip|treatment)\b", t):
        return "services"

    # Hours
    if re.search(r"\b(hour|hours|open|close|timing|timings|time)\b", t) and not re.search(r"\b(book|slot)\b", t):
        return "hours"

    # Location — only if no service-related words
    if re.search(r"\b(location|address|map|direction|parking|find you|valet)\b", t):
        return "location"
    # "where" alone (not "where are the services") → location
    if re.search(r"\bwhere\b", t) and not re.search(r"\b(service|price|drip|offer|menu)\b", t):
        return "location"

    # Greeting
    if re.search(r"\b(hi|hello|hey|start|namaste|hola|good morning|good afternoon|good evening|sup|yo)\b", t) and len(t.split()) <= 5:
        return "greeting"

    # FAQ keywords
    if re.search(r"\b(faq|question|help|info|payment|walk.?in|home.?visit|duration|how long)\b", t):
        return "faq_menu"

    # Default → let LLM handle it
    return "chat"


def needs_gemini(intent: str, text: str) -> bool:
    """Use LLM only for booking/cancel/reschedule or general chat."""
    if intent in ("book", "cancel", "reschedule", "chat", "faq_menu"):
        return True
    if len(text) > 120:
        return True
    return False
