"""
ClinicFlow — State-machine WhatsApp handler.

Deterministic flows (NO LLM tokens):
  greeting → service list → location picker → date → slot list → name → confirm → book

LLM only for: open chat, FAQs, drip recommendations, cancel, reschedule.
"""
from __future__ import annotations
import re
from datetime import datetime, timezone, timedelta, date as date_cls

from pywa_async import WhatsApp
from pywa_async import types

from agent.loader import get_clinic_profile, get_services_catalog
from bot import states, messages as msg_format
from bot.states import (
    IDLE, AWAITING_SERVICE, AWAITING_LOCATION,
    AWAITING_DATE, AWAITING_SLOT, AWAITING_NAME, AWAITING_CONFIRM,
)
from bot.date_utils import parse_booking_date
from bot.intent_router import detect_intent
from bot.quick_replies import quick_reply
from config import settings
from repositories import session_repository, customer_repository, service_repository
from services import gemini_service, booking_service, calendar_service
import structlog

logger = structlog.get_logger(__name__)


# ─────────────────────────────────────────────────────────────
# LOW-LEVEL SEND HELPERS
# ─────────────────────────────────────────────────────────────

async def _send_text(msg, text: str):
    await msg.reply(text)


async def _send_list(msg, body: str, button_title: str, items: list[dict]):
    """
    Native WhatsApp list picker.
    items: [{"title": str, "description": str, "callback_data": str}]
    Falls back to numbered plain text if list fails.
    """
    rows = [
        types.SectionRow(
            title=it["title"][:24],
            callback_data=it["callback_data"][:200],
            description=it.get("description", "")[:72],
        )
        for it in items[:10]
    ]
    try:
        await msg.reply(
            text=body,
            buttons=types.SectionList(
                button_title=button_title[:20],
                sections=[types.Section(title=button_title[:24], rows=rows)],
            ),
        )
    except Exception as e:
        logger.warning("list_send_failed", error=str(e))
        lines = "\n".join(f"{i+1}. {it['title']}" for i, it in enumerate(items[:10]))
        await msg.reply(f"{body}\n\n{lines}")


async def send_response(msg, response: str):
    """Send LLM response — converts [LIST: btn | opt1 | opt2] into native list."""
    list_match = re.search(r'\[LIST:\s*([^\|\]]+?)\s*\|(.*?)\]', response, re.DOTALL)
    if list_match:
        button_title = list_match.group(1).strip()[:20]
        options = [o.strip() for o in list_match.group(2).split('|') if o.strip()][:10]
        body = re.sub(r'\[LIST:.*?\]', '', response, flags=re.DOTALL).strip() or "Please select:"
        if options:
            items = [{"title": o[:24], "description": "", "callback_data": o} for o in options]
            await _send_list(msg, body, button_title, items)
            return
    await msg.reply(response)


def _nice_date(d: str) -> str:
    try:
        return datetime.strptime(d, '%Y-%m-%d').strftime('%a, %d %b')
    except Exception:
        return d


def _nice_time(t: str) -> str:
    try:
        h, m = t.split(':')[:2]
        hr = int(h)
        period = 'AM' if hr < 12 else 'PM'
        hr12 = hr % 12 or 12
        return f"{hr12}:{m} {period}"
    except Exception:
        return t


# ─────────────────────────────────────────────────────────────
# SERVICE HELPERS
# ─────────────────────────────────────────────────────────────

async def _get_db_services() -> list[dict]:
    try:
        svcs = await service_repository.get_active(settings.clinic_id)
        if svcs:
            return svcs
    except Exception:
        pass
    catalog = get_services_catalog()
    result = []
    for cat in catalog.get('categories', []):
        for s in cat.get('services', []):
            result.append({
                'id': s['name'],
                'name': s['name'],
                'price': s['price'],
                'duration_minutes': s.get('duration_minutes', 45),
            })
    return result


def _build_service_items(services: list[dict]) -> list[dict]:
    profile = get_clinic_profile()
    sym = profile.get('currency_symbol', 'AED')
    items = []
    for s in services:
        name = s['name']
        price = s.get('price', 0)
        dur = s.get('duration_minutes', 45)
        items.append({
            'title': f"{name[:18]} {sym}{int(price)}",
            'description': f"{dur} min",
            'callback_data': f"svc:{name}",
        })
    return items


def _match_service_from_text(text: str, services: list[dict]) -> dict | None:
    t = text.lower()
    for s in services:
        if s['name'].lower() in t:
            return s
    return None


# ─────────────────────────────────────────────────────────────
# STATE HANDLERS
# ─────────────────────────────────────────────────────────────

async def _step_show_services(msg, context: dict, phone: str) -> tuple[str, dict]:
    """Show service list picker → AWAITING_SERVICE."""
    services = await _get_db_services()
    items = _build_service_items(services)
    context['_services_cache'] = services
    profile = get_clinic_profile()
    clinic = profile.get('clinic_name', 'Drip Dubai')
    body = f"💉 *{clinic} — Our Drip Menu*\nHave a look and tap the one you'd like:"
    await _send_list(msg, body, "View Drips", items)
    return AWAITING_SERVICE, context


async def _handle_service(msg, text: str, context: dict) -> tuple[str, dict]:
    """User picked a service (list id = 'svc:NAME')."""
    if text.startswith('svc:'):
        name = text[4:]
    else:
        name = text  # plain text fallback

    services = context.get('_services_cache') or await _get_db_services()
    service = next((s for s in services if s['name'].lower() == name.lower()), None)
    if not service:
        # fuzzy match (check if the service name is IN the returned text)
        service = next((s for s in services if s['name'].lower() in name.lower()), None)
    if not service:
        await _send_list(msg, "Hmm, I couldn't find that one — try picking from the list below 👇", "View Drips", _build_service_items(services))
        return AWAITING_SERVICE, context

    context['booking'] = {'service': service}
    profile = get_clinic_profile()
    sym = profile.get('currency_symbol', 'AED')

    # Ask location
    items = [
        {'title': '🏥 At the Clinic', 'description': 'Visit our Downtown Dubai location', 'callback_data': 'loc:clinic'},
        {'title': '🏠 Home Visit', 'description': f'+{sym}150 visit fee', 'callback_data': 'loc:home'},
        {'title': '🏨 Hotel / Short Stay', 'description': f'+{sym}150 visit fee', 'callback_data': 'loc:hotel'},
    ]
    body = (
        f"✅ *{service['name']}* — {sym}{int(service['price'])} ({service['duration_minutes']} min)\n\n"
        "📍 Where would you like the session?"
    )
    await _send_list(msg, body, "Choose Location", items)
    return AWAITING_LOCATION, context


async def _handle_location(msg, text: str, context: dict) -> tuple[str, dict]:
    """User picked location."""
    t = text.lower()
    if 'home' in t or t == 'loc:home':
        location = 'Home'
    elif 'hotel' in t or t == 'loc:hotel':
        location = 'Hotel'
    else:
        location = 'Clinic'

    context['booking']['location'] = location
    profile = get_clinic_profile()
    sym = profile.get('currency_symbol', 'AED')

    note = ''
    if location in ('Home', 'Hotel'):
        note = f"\n\n💡 Visit fee: {sym}150. We need 2+ hours notice."

    await _send_text(msg, f"📅 When works best for you?{note}\n\nJust say something like *today*, *tomorrow*, *Monday*, or a date like *June 5*")
    return AWAITING_DATE, context


async def _handle_date(msg, text: str, context: dict) -> tuple[str, dict]:
    """Parse date, fetch slots, show slot picker."""
    # Allow user to cancel mid-flow
    if text.lower().strip() in ('cancel', 'stop', 'quit', 'nevermind', 'never mind', 'exit'):
        context.pop('booking', None)
        await _send_text(msg, "No worries at all! I've scrapped that. Just say *book* whenever you want to try again 😊")
        return IDLE, context

    date_str = parse_booking_date(text)
    if not date_str:
        await _send_text(msg, "Hmm, I didn't quite get that date 😅 Try saying *tomorrow*, *Monday*, or something like *June 5*. Or type *cancel* if you've changed your mind.")
        return AWAITING_DATE, context

    context['booking']['date'] = date_str

    # Fetch slots (calendar call is now async via to_thread)
    try:
        slots = await calendar_service.get_available_slots(target_date=date_str)
    except Exception as e:
        logger.error("slot_fetch_error", error=str(e))
        slots = []

    if not slots:
        await _send_text(
            msg,
            f"Ah, we're fully booked on *{_nice_date(date_str)}* 😔\n\n"
            "Want to try a different day? Just say *tomorrow*, a day name, or type *cancel* if not."
        )
        return AWAITING_DATE, context

    items = [
        {
            'title': _nice_time(s['slot_time']),
            'description': _nice_date(s['slot_date']),
            'callback_data': f"slot:{s['slot_date']}|{s['slot_time']}",
        }
        for s in slots[:10]
    ]
    body = f"📅 *{_nice_date(date_str)} — here's what's open:*\nTap the time that suits you best:"
    await _send_list(msg, body, "Pick a Slot", items)
    return AWAITING_SLOT, context


async def _handle_slot(msg, text: str, context: dict, customer_name: str) -> tuple[str, dict]:
    """User picked a slot."""
    # Allow cancel
    if text.lower().strip() in ('cancel', 'stop', 'quit', 'nevermind', 'never mind', 'exit'):
        context.pop('booking', None)
        await _send_text(msg, "All good, I've cancelled that! Say *book* whenever you're ready 😊")
        return IDLE, context

    if text.startswith('slot:'):
        parts = text[5:].split('|')
        date_str = parts[0] if len(parts) > 0 else ''
        time_str = parts[1] if len(parts) > 1 else ''
    else:
        date_str = context['booking'].get('date', '')
        time_str = text.strip()

    if not date_str or not time_str:
        await _send_text(msg, "Just tap one of the times from the list above 👆 Or type *cancel* if you've changed your mind.")
        return AWAITING_SLOT, context

    context['booking']['date'] = date_str
    context['booking']['time'] = time_str

    if customer_name and len(customer_name) >= 2:
        context['booking']['name'] = customer_name
        return await _show_confirmation(msg, context)

    await _send_text(msg, "👤 And what name should I put the booking under?")
    return AWAITING_NAME, context


async def _handle_name(msg, text: str, context: dict) -> tuple[str, dict]:
    name = text.strip()
    if len(name) < 2:
        await _send_text(msg, "Could you give me your full name? 😊")
        return AWAITING_NAME, context
    context['booking']['name'] = name
    return await _show_confirmation(msg, context)


async def _show_confirmation(msg, context: dict) -> tuple[str, dict]:
    """Show booking summary and ask for confirmation."""
    b = context['booking']
    service = b['service']
    profile = get_clinic_profile()
    sym = profile.get('currency_symbol', 'AED')
    clinic = profile.get('clinic_name', 'Drip Dubai')
    address = profile.get('address', 'Downtown Dubai')
    loc = b.get('location', 'Clinic')
    price = float(service['price'])
    if loc in ('Home', 'Hotel'):
        price += 150

    loc_display = f"Home/Hotel Visit (nurse comes to you)" if loc != 'Clinic' else f"{clinic}\n📍 {address}"

    summary = (
        f"✅ *Booking Summary*\n\n"
        f"💉 {service['name']}\n"
        f"📅 {_nice_date(b['date'])} at {_nice_time(b['time'])}\n"
        f"📍 {loc_display}\n"
        f"👤 {b['name']}\n"
        f"💰 {sym}{int(price)}\n\n"
        f"Does that all look right? Reply *yes* to lock it in or *no* to cancel."
    )
    await _send_text(msg, summary)
    return AWAITING_CONFIRM, context


async def _handle_confirm(msg, text: str, context: dict, phone: str) -> tuple[str, dict]:
    """User says yes/no to booking confirmation."""
    t = text.lower().strip()
    yes_words = {'yes', 'ok', 'sure', 'confirm', 'book', 'book it', 'yep', 'yeah', 'yup', 'go ahead', 'do it', 'y'}
    no_words = {'no', 'nope', 'cancel', 'nevermind', 'never mind', 'stop', 'n', 'nah'}

    if t in yes_words or any(w in t for w in yes_words):
        return await _execute_booking(msg, context, phone)
    elif t in no_words or any(w in t for w in no_words):
        context.pop('booking', None)
        profile = get_clinic_profile()
        clinic = profile.get('clinic_name', 'Drip Dubai')
        await _send_text(msg, f"No problem at all — I've cancelled that for you 😊\nJust say *book* whenever you'd like to try again!")
        return IDLE, context
    else:
        await _send_text(msg, "Just reply *yes* to go ahead or *no* to cancel — easy! 😊")
        return AWAITING_CONFIRM, context


async def _execute_booking(msg, context: dict, phone: str) -> tuple[str, dict]:
    """Call booking_service and send confirmation."""
    b = context['booking']
    service = b['service']
    profile = get_clinic_profile()
    sym = profile.get('currency_symbol', 'AED')
    clinic = profile.get('clinic_name', 'Drip Dubai')
    address = profile.get('address', 'Downtown Dubai')

    # Resolve real DB service id if needed
    try:
        db_services = await service_repository.get_active(settings.clinic_id)
        matched = next((s for s in db_services if s['name'].lower() == service['name'].lower()), None)
        if matched:
            service = {
                'id': matched['id'],
                'name': matched['name'],
                'price': float(matched['price']),
                'duration_minutes': matched['duration_minutes'],
            }
    except Exception:
        pass

    result = await booking_service.create_booking(
        {
            'selected_service': service,
            'selected_slot': {'slot_date': b['date'], 'slot_time': b['time']},
            'customer_name': b['name'],
            'location': b.get('location', 'Clinic'),
        },
        phone,
        settings.clinic_id,
    )

    if not result.get('success'):
        err = result.get('error', 'booking_failed')
        if err == 'slot_taken':
            await _send_text(msg, "Oh no, someone just grabbed that slot! 😬 Let me find you another one.")
            context['booking'].pop('time', None)
            context['booking'].pop('date', None)
            await _send_text(msg, "What date works for you? I'll check what's free.")
            return AWAITING_DATE, context
        await _send_text(msg, f"Hmm, something went wrong with the booking 😔 Want to try again or give us a call? 🙏")
        context.pop('booking', None)
        return IDLE, context

    apt = result['appointment']
    price = float(service['price'])
    loc = b.get('location', 'Clinic')
    if loc in ('Home', 'Hotel'):
        price += 150

    loc_text = f"Our nurse will come to you 🏠" if loc != 'Clinic' else f"📍 {clinic}, {address}"
    cal_note = " Your event is in Google Calendar. 📆" if apt.get('google_calendar_event_id') else ""

    confirm_msg = (
        f"🎉 *You're all booked!*\n\n"
        f"💉 {service['name']}\n"
        f"📅 {_nice_date(apt['slot_date'])} at {_nice_time(str(apt['slot_time'])[:5])}\n"
        f"👤 {b['name']}\n"
        f"{loc_text}\n"
        f"💰 {sym}{int(price)}\n\n"
        f"If anything changes, just reply *cancel*. Can't wait to see you! 😊{cal_note}"
    )
    await _send_text(msg, confirm_msg)
    context.pop('booking', None)
    return IDLE, context


# ─────────────────────────────────────────────────────────────
# MAIN ROUTING
# ─────────────────────────────────────────────────────────────

async def route_message(
    msg,
    text: str,
    state: str,
    context: dict,
    phone: str,
    customer: dict = None,
) -> tuple[str, dict]:
    """Route incoming message through state machine or LLM."""
    customer_name = context.get('customer_name', '')
    gemini_service.set_request_context(phone, customer_name)

    # ── Active booking flow (deterministic, no LLM) ────────────
    if state == AWAITING_SERVICE:
        new_state, new_ctx = await _handle_service(msg, text, context)
        return None, new_state, new_ctx

    if state == AWAITING_LOCATION:
        new_state, new_ctx = await _handle_location(msg, text, context)
        return None, new_state, new_ctx

    if state == AWAITING_DATE:
        new_state, new_ctx = await _handle_date(msg, text, context)
        return None, new_state, new_ctx

    if state == AWAITING_SLOT:
        new_state, new_ctx = await _handle_slot(msg, text, context, customer_name)
        return None, new_state, new_ctx

    if state == AWAITING_NAME:
        new_state, new_ctx = await _handle_name(msg, text, context)
        return None, new_state, new_ctx

    if state == AWAITING_CONFIRM:
        new_state, new_ctx = await _handle_confirm(msg, text, context, phone)
        return None, new_state, new_ctx

    # ── IDLE — detect intent ───────────────────────────────────
    intent = detect_intent(text)

    # Fast path — no LLM
    if intent == 'greeting':
        reply = await quick_reply('greeting', phone, customer_name)
        return reply, IDLE, context

    if intent == 'hours':
        reply = await quick_reply('hours', phone, customer_name)
        return reply, IDLE, context

    if intent == 'location':
        reply = await quick_reply('location', phone, customer_name)
        return reply, IDLE, context

    if intent == 'my_bookings':
        reply = await quick_reply('my_bookings', phone, customer_name)
        return reply, IDLE, context

    if intent == 'book':
        services = await _get_db_services()
        service = _match_service_from_text(text, services)
        if service:
            context['booking'] = {'service': service}
            context['_services_cache'] = services
            items = [
                {'title': '🏥 At the Clinic', 'description': 'Downtown Dubai', 'callback_data': 'loc:clinic'},
                {'title': '🏠 Home Visit', 'description': '+AED 150 visit fee', 'callback_data': 'loc:home'},
                {'title': '🏨 Hotel / Short Stay', 'description': '+AED 150 visit fee', 'callback_data': 'loc:hotel'},
            ]
            profile = get_clinic_profile()
            sym = profile.get('currency_symbol', 'AED')
            body = (
                f"✅ *{service['name']}* — {sym}{int(service['price'])} ({service['duration_minutes']} min)\n\n"
                "📍 Where would you like the session?"
            )
            await _send_list(msg, body, "Choose Location", items)
            return None, AWAITING_LOCATION, context

        new_state, new_ctx = await _step_show_services(msg, context, phone)
        return None, new_state, new_ctx

    # ── LLM path — for chat, FAQ, recommendations, cancel, reschedule ──
    customer_prefs = (customer or {}).get('preferences', {})
    response = await gemini_service.generate_agent_response(
        text,
        context.get('history', []),
        customer_name=customer_name,
        customer_preferences=customer_prefs,
    )
    return response, IDLE, context


# ─────────────────────────────────────────────────────────────
# HANDLER REGISTRATION
# ─────────────────────────────────────────────────────────────

def register_handlers(wa: WhatsApp):

    @wa.on_message()
    async def handle_message(client: WhatsApp, msg: types.Message):
        if msg.type == types.MessageType.INTERACTIVE:
            await _handle_interactive(client, msg)
            return
        if msg.type != types.MessageType.TEXT:
            profile = get_clinic_profile()
            await msg.reply(f"I work best with text messages 😊 Just type what you need, or call us at {profile.get('phone', 'us')}!")
            return
        phone = msg.from_user.wa_id
        text = (msg.text or '').strip()
        if text:
            await _process(client, msg, phone, text)

    @wa.on_callback_button()
    async def handle_button(client: WhatsApp, call: types.CallbackButton):
        await _process(client, call, call.from_user.wa_id, call.data.strip())

    @wa.on_callback_selection()
    async def handle_selection(client: WhatsApp, sel: types.CallbackSelection):
        # sel.data = SectionRow callback_data (e.g. "svc:Glow Drip"); sel.id is the WhatsApp message id
        selected = str(sel.data or sel.title or '').strip()
        logger.info('list_selection', phone=sel.from_user.wa_id, selected=selected)
        await _process(client, sel, sel.from_user.wa_id, selected)


async def _handle_interactive(client: WhatsApp, msg: types.Message):
    phone = msg.from_user.wa_id
    text = ''
    try:
        if hasattr(msg, 'interactive') and msg.interactive:
            inter = msg.interactive
            if hasattr(inter, 'list_reply') and inter.list_reply:
                text = inter.list_reply.id or inter.list_reply.title or ''
            elif hasattr(inter, 'button_reply') and inter.button_reply:
                text = inter.button_reply.id or inter.button_reply.title or ''
        if not text:
            text = str(msg.text or '')
        if text:
            await _process(client, msg, phone, text)
    except Exception as e:
        logger.error('interactive_handler_error', error=str(e))


async def _process(client, msg, phone: str, text: str):
    """Load session → route → send reply → save session."""
    session = await session_repository.get_or_create(phone, settings.clinic_id)

    if _is_timed_out(session):
        session = await session_repository.reset(phone, settings.clinic_id)
        context = {'history': []}
    else:
        context = session.get('context') or {'history': []}

    customer = await customer_repository.get_by_phone(phone, settings.clinic_id)
    customer_name = (customer or {}).get('name', '') or context.get('customer_name', '')
    context['customer_name'] = customer_name

    try:
        response, new_state, new_ctx = await route_message(
            msg, text, session.get('state', IDLE), context, phone, customer
        )

        # response=None means the state handler sent the message itself
        if response is not None:
            await send_response(msg, response)

        # Save history only for LLM responses
        if response is not None:
            history = new_ctx.get('history', [])
            now = datetime.now(timezone.utc).isoformat()
            history.append({'role': 'user', 'content': text, 'timestamp': now})
            history.append({'role': 'assistant', 'content': response, 'timestamp': now})
            new_ctx['history'] = history[-16:]

        await session_repository.update(phone, settings.clinic_id, new_state, new_ctx)

    except Exception as e:
        logger.error('process_error', error=str(e))
        profile = get_clinic_profile()
        try:
            await msg.reply(f"Oops, something hiccuped on my end! 😅 Could you send that again? Or call us at {profile.get('phone', 'us')} 🙏")
        except Exception:
            pass


def _is_timed_out(session: dict) -> bool:
    last = session.get('last_active')
    if not last:
        return False
    try:
        t = datetime.fromisoformat(last.replace('Z', '+00:00'))
        return datetime.now(timezone.utc) - t > timedelta(minutes=30)
    except Exception:
        return False
