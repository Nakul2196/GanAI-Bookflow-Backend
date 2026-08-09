"""
Template replies — no LLM tokens used.
Services and slots use WhatsApp native interactive list format: [LIST: Button | item1 | item2 | ...]
"""

from agent.loader import get_clinic_profile, get_services_catalog
from services import gemini_service


async def quick_reply(intent: str, phone: str, customer_name: str = "") -> str | None:
    profile = get_clinic_profile()
    agent = profile.get("agent_name", "Sarah")
    clinic = profile.get("clinic_name", "Drip Dubai")
    clinic_phone = profile.get("phone", "+971 50 123 4567")
    name_bit = f" {customer_name}!" if customer_name else "!"

    # ── Greeting / Welcome menu ───────────────────────────────
    if intent == "greeting":
        return (
            f"Hey{name_bit} 👋 Welcome to {clinic} — I'm {agent}.\n\n"
            "What can I help you with?\n"
            "1️⃣ Book an Appointment\n"
            "2️⃣ Pricing & Services\n"
            "3️⃣ FAQs\n\n"
            "Just tap a number or type your question!"
        )

    # ── Hours ─────────────────────────────────────────────────
    if intent == "hours":
        hours = profile.get("opening_hours", {})
        lines = "\n".join(f"• {d.capitalize()}: {h}" for d, h in hours.items())
        return (
            f"🕐 *{clinic} Hours:*\n{lines}\n\n"
            "Want to book a session? Just let me know 😊"
        )

    # ── Location ──────────────────────────────────────────────
    if intent == "location":
        return (
            f"📍 *{profile.get('address', 'Downtown Dubai')}*\n"
            f"{profile.get('landmark', 'Near Burj Khalifa')}\n"
            f"🅿️ Free valet parking available\n"
            f"📞 {clinic_phone}"
        )

    # ── Services — native WhatsApp list picker ─────────────────
    if intent == "services":
        catalog = get_services_catalog()
        sym = profile.get("currency_symbol", "AED ")
        items = []
        for cat in catalog.get("categories", []):
            for svc in cat.get("services", []):
                price = svc.get("price", 0)
                dur = svc.get("duration_minutes", 0)
                # Row title max 24 chars for WhatsApp list
                name_short = svc["name"][:22]
                # We embed full details as description in the row_id so handler can extract
                items.append(f"{name_short} - {sym}{price} · {dur}min")

        if not items:
            return f"Contact us at {clinic_phone} for our menu. 😊"

        # Format: [LIST: button_title | item1 | item2 | ...]
        # body text before [LIST:...] becomes the message body
        options_str = " | ".join(items[:10])  # WhatsApp allows max 10 rows
        return (
            f"💉 *{clinic} — Our IV Drip Menu*\n"
            f"Select a treatment to proceed with booking:\n\n"
            f"[LIST: View Services | {options_str}]"
        )

    # ── My Bookings ───────────────────────────────────────────
    if intent == "my_bookings":
        gemini_service.set_request_context(phone, customer_name)
        appts = await gemini_service.get_my_appointments()
        return f"{appts}\n\nReply *reschedule* or *cancel* to change."

    return None


def build_slots_list_message(slots: list[dict], header: str = "") -> str:
    """
    Build a [LIST: ...] string from available slot dicts.
    Each slot dict must have slot_date and slot_time.
    Called by the LLM post-processing or directly from handlers.
    """
    if not slots:
        return "No slots available for that date. Try another day?"

    items = []
    for s in slots[:10]:  # WhatsApp max 10 rows
        date = s.get("slot_date", "")
        time = s.get("slot_time", "")
        # Format nicely
        try:
            from datetime import datetime
            dt = datetime.strptime(date, "%Y-%m-%d")
            nice_date = dt.strftime("%a, %d %b")  # e.g. Mon, 02 Jun
        except Exception:
            nice_date = date
        try:
            h, m = time.split(":")[:2]
            hr = int(h)
            period = "AM" if hr < 12 else "PM"
            hr12 = hr if hr <= 12 else hr - 12
            if hr12 == 0:
                hr12 = 12
            nice_time = f"{hr12}:{m} {period}"
        except Exception:
            nice_time = time

        items.append(f"{nice_date} at {nice_time}")

    header_text = header or "📅 *Available Slots*\nPick a time that works for you:"
    options_str = " | ".join(items)
    return f"{header_text}\n[LIST: Pick a Slot | {options_str}]"
