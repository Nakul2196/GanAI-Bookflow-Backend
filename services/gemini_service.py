"""
ClinicFlow — GPT-4o-mini AI Receptionist (Primary).
Cascade: GPT-4o-mini → offline keyword fallback.
Token usage is tightly controlled — max 700 output tokens per reply.
"""

from __future__ import annotations

import asyncio
import json
import re
from contextvars import ContextVar
from typing import List

from google import genai
from google.genai import types as genai_types

from agent.loader import (
    build_system_instruction,
    format_catalog_for_prompt,
    get_clinic_profile,
    get_services_catalog,
    search_knowledge_text,
)
from bot import messages as msg_format
from config import settings
from repositories import (
    booking_repository,
    customer_repository,
    service_repository,
    slot_repository,
    nurse_repository,
)
from services import booking_service, calendar_service
import structlog

logger = structlog.get_logger(__name__)

# ── Gemini client (kept for template message generation only) ─
gemini_client = None
try:
    if settings.gemini_api_key:
        gemini_client = genai.Client(api_key=settings.gemini_api_key)
except Exception:
    pass

# ── OpenAI GPT-4o-mini (PRIMARY) ──────────────────────────────
openai_client = None
try:
    if settings.openai_api_key:
        from openai import AsyncOpenAI
        openai_client = AsyncOpenAI(api_key=settings.openai_api_key)
    else:
        raise RuntimeError("OPENAI_API_KEY is required — GPT-4o-mini is the primary model")
except Exception as e:
    logger.error("openai_init_failed", error=str(e))
    raise

_current_phone: ContextVar[str] = ContextVar("current_phone", default="")
_current_customer_name: ContextVar[str] = ContextVar("current_customer_name", default="")

# ── Model configuration ─────────────────────────────────────
OPENAI_PRIMARY = "gpt-4o-mini"          # PRIMARY — ~$0.00012/conv
GEMINI_FALLBACK = "gemini-2.0-flash"   # Only for template messages
MAX_OUTPUT_TOKENS = 700                 # Enough for slot list + confirmation + follow-up


def _is_quota_error(error: Exception) -> bool:
    s = str(error)
    sl = s.lower()
    return (
        "429" in s
        or "402" in s                        # DeepSeek: Insufficient Balance
        or "quota" in sl
        or "rate_limit" in sl
        or "resource_exhausted" in sl
        or "insufficient balance" in sl      # DeepSeek no credits
        or "insufficient_quota" in sl        # OpenAI-style
    )


def _is_loop_error(error: Exception) -> bool:
    s = str(error).lower()
    return "looping content" in s or "loop detection" in s

def set_request_context(phone: str, customer_name: str = "") -> None:
    _current_phone.set(phone)
    _current_customer_name.set(customer_name or "")


def _phone() -> str:
    return _current_phone.get() or ""


def _symbol() -> str:
    return get_clinic_profile().get("currency_symbol", "AED")


async def _resolve_service(service_name: str) -> dict | None:
    name_lower = service_name.strip().lower()
    services = await service_repository.get_active(settings.clinic_id)
    for s in services:
        if s["name"].lower() == name_lower:
            return {
                "id": s["id"],
                "name": s["name"],
                "duration_minutes": s["duration_minutes"],
                "price": float(s["price"]),
            }
    for s in services:
        if name_lower in s["name"].lower() or s["name"].lower() in name_lower:
            return {
                "id": s["id"],
                "name": s["name"],
                "duration_minutes": s["duration_minutes"],
                "price": float(s["price"]),
            }

    catalog = get_services_catalog()
    for cat in catalog.get("categories", []):
        for svc in cat.get("services", []):
            if svc["name"].lower() == name_lower or name_lower in svc["name"].lower():
                return {
                    "id": svc["name"].replace(" ", "_").lower(),
                    "name": svc["name"],
                    "duration_minutes": svc["duration_minutes"],
                    "price": float(svc["price"]),
                }
    return None


# ═══════════════════════════════════════════════════════════════
# TOOLS (same business logic, exposed as Groq function-calling)
# ═══════════════════════════════════════════════════════════════


async def search_knowledge(query: str) -> str:
    """Search clinic FAQs, policies, hours, offers, and general info."""
    return search_knowledge_text(query)


async def get_services() -> str:
    """Get the full service menu with prices and durations."""
    services = await service_repository.get_active(settings.clinic_id)
    if services:
        return msg_format.format_services_for_prompt(services)
    return "Menu:\n" + format_catalog_for_prompt()


async def get_nurses() -> str:
    """List active nurses."""
    nurses = await nurse_repository.get_active_by_clinic(settings.clinic_id)
    if not nurses:
        return "Ravi Kumar, Priya Singh, Arjun Mehta — or say 'no preference' for earliest slot."
    return "Nurses:\n" + "\n".join(f"- {s['name']}" for s in nurses)


async def get_available_slots(
    date: str = "",
    days_ahead: int = 7,
    nurse_name: str = "",
    limit: int = 8,
    time: str = "",  # Added to prevent crashes when the AI hallucinates a time argument
) -> str:
    """Get real available slots directly from Google Calendar."""
    from bot.date_utils import resolve_booking_date

    resolved = resolve_booking_date(date)
    if not resolved:
        return (
            "ERROR: Could not understand the date. Use YYYY-MM-DD (e.g. 2026-06-23) "
            "or relative terms like today/tomorrow."
        )

    logger.info("get_available_slots_resolved", raw=date, resolved=resolved)
    slots = await calendar_service.get_available_slots(target_date=resolved)

    if not slots:
        return f"No open slots found for {resolved}. Try another day."

    lines = [
        f"{i}. Date: {s['slot_date']} | Time: {s['slot_time']}"
        for i, s in enumerate(slots[:limit], 1)
    ]
    return "Available slots:\n" + "\n".join(lines)


async def get_my_appointments() -> str:
    """Get upcoming appointments for this WhatsApp number."""
    phone = _phone()
    customer = await customer_repository.get_by_phone(phone, settings.clinic_id)
    if not customer:
        return "No bookings on file yet."
    bookings = await booking_repository.get_upcoming(customer["id"])
    if not bookings:
        return "No upcoming appointments."
    return "Upcoming:\n" + msg_format.format_bookings_for_prompt(bookings)


async def book_appointment(
    service_name: str,
    date: str,
    time: str,
    customer_name: str = "",
    location: str = "Clinic",
) -> str:
    """Book using exact date (YYYY-MM-DD) and time (HH:MM) from get_available_slots."""
    phone = _phone()
    name = (customer_name or _current_customer_name.get() or "").strip()
    if len(name) < 2:
        return "ERROR: Ask customer for their name first."

    import re
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date.strip()):
        return "ERROR: Invalid date format. You MUST call get_available_slots first and use the exact YYYY-MM-DD date provided there."
    if not re.match(r"^\d{1,2}:\d{2}$", time.strip()):
        return "ERROR: Invalid time format. You MUST call get_available_slots first and use the exact HH:MM time provided there."

    service = await _resolve_service(service_name)
    if not service:
        return f"ERROR: Unknown service '{service_name}'. Use get_services."

    if len(str(service["id"])) < 20:
        matched = next(
            (
                s
                for s in await service_repository.get_active(settings.clinic_id)
                if s["name"].lower() == service["name"].lower()
            ),
            None,
        )
        if not matched:
            return f"ERROR: '{service['name']}' not in booking DB — run seed_data.py"
        service["id"] = matched["id"]

    result = await booking_service.create_booking(
        {
            "selected_service": service,
            "selected_slot": {"slot_date": date.strip(), "slot_time": time.strip()},
            "customer_name": name,
            "location": location,
        },
        phone,
        settings.clinic_id,
    )
    if not result.get("success"):
        if result.get("error") == "slot_taken":
            return "ERROR: Slot taken — show other slots."
        if result.get("error") == "slot_in_past":
            return "ERROR: That slot is in the past — show future slots."
        return f"ERROR: {result.get('error', 'booking_failed')}"

    apt = result["appointment"]
    sym = _symbol()
    cal = " Calendar event created." if apt.get("google_calendar_event_id") else ""
    return (
        f"SUCCESS: {service['name']} {apt['slot_date']} {str(apt['slot_time'])[:5]} "
        f"{name} {sym}{service['price']}.{cal} Send a clean confirmation (e.g. 'Done! You are booked.'). DO NOT ask anything else."
    )


async def cancel_appointment(appointment_id: str) -> str:
    """Cancel by appointment_id from get_my_appointments. Removes Google Calendar event."""
    result = await booking_service.cancel_booking(
        appointment_id.strip(), _phone(), settings.clinic_id
    )
    if not result.get("success"):
        err = result.get("error", "failed")
        if err == "not_found":
            return "ERROR: Appointment not found. Use get_my_appointments."
        if err == "past_appointment":
            return "ERROR: You cannot cancel a past appointment."
        return f"ERROR: Cancel failed ({err})."
    apt = result["appointment"]
    return (
        f"SUCCESS: Cancelled {apt.get('service_names', ['visit'])[0]} on "
        f"{apt['slot_date']} {str(apt['slot_time'])[:5]}. Send a clean confirmation (e.g. 'Done! Cancelled.'). DO NOT ask anything else."
    )


async def reschedule_appointment(appointment_id: str, date: str, time: str) -> str:
    """
    Move booking to new date and time from get_available_slots.
    """
    result = await booking_service.reschedule_booking(
        appointment_id.strip(), {"slot_date": date.strip(), "slot_time": time.strip()}, _phone(), settings.clinic_id
    )
    if not result.get("success"):
        err = result.get("error", "failed")
        if err == "slot_taken":
            return "ERROR: New slot taken — show other slots."
        if err == "not_found":
            return "ERROR: Booking not found."
        if err == "past_appointment":
            return "ERROR: You cannot reschedule a past appointment."
        return f"ERROR: Reschedule failed ({err})."
    apt = result["appointment"]
    return (
        f"SUCCESS: Rescheduled to {apt['slot_date']} {str(apt['slot_time'])[:5]}. "
        f"Send a clean confirmation (e.g. 'Done! Moved to 11am.'). DO NOT ask anything else."
    )


def trim_whatsapp_reply(text: str, max_len: int = 480) -> str:
    """Keep replies short for WhatsApp and lower output tokens."""
    text = text.strip()
    if len(text) <= max_len:
        return text
    cut = text[:max_len].rsplit(" ", 1)[0]
    return cut + "…"


def _sanitize_response(text: str) -> str:
    """Strip any error traces, stack traces, or technical jargon from responses."""
    # Never send raw errors/tracebacks to WhatsApp
    error_indicators = [
        "Traceback", "File \"", "Exception", "Error:", "error:",
        "TypeError", "KeyError", "ValueError", "AttributeError",
        "ImportError", "ModuleNotFoundError", "RuntimeError",
        "httpx.", "google.", "pydantic",
        "status_code", "422", "500", "502", "503",
    ]
    for indicator in error_indicators:
        if indicator in text:
            logger.warning("sanitized_error_from_response", snippet=text[:200])
            profile = get_clinic_profile()
            return (
                f"Oops, something went a bit sideways on my end! 😅\n"
                f"I can help with bookings, pricing, or clinic info.\n"
                f"Or feel free to call us at {profile.get('phone', 'us')} 🙏"
            )
    return text


# ═══════════════════════════════════════════════════════════════
# TOOL REGISTRY — map Python functions to Groq tool-calling schema
# ═══════════════════════════════════════════════════════════════

TOOL_FUNCTIONS = {
    "search_knowledge": search_knowledge,
    "get_services": get_services,
    "get_nurses": get_nurses,
    "get_available_slots": get_available_slots,
    "get_my_appointments": get_my_appointments,
    "book_appointment": book_appointment,
    "cancel_appointment": cancel_appointment,
    "reschedule_appointment": reschedule_appointment,
}

# ═══════════════════════════════════════════════════════════════
# GEMINI NATIVE TOOL CALLING
# ═══════════════════════════════════════════════════════════════

# Tools defined as plain dicts — new SDK accepts these directly
GEMINI_TOOLS = genai_types.Tool(
    function_declarations=[
        genai_types.FunctionDeclaration(
            name="search_knowledge",
            description=(
                "Search the clinic knowledge base for FAQs, policies, hours, offers, "
                "medical safety, and general info. Use this before saying 'I don't know'."
            ),
            parameters=genai_types.Schema(
                type=genai_types.Type.OBJECT,
                properties={
                    "query": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="The customer's question or topic to search for.",
                    )
                },
                required=["query"],
            ),
        ),
        genai_types.FunctionDeclaration(
            name="get_services",
            description=(
                "Get the full service menu with names, prices, and durations. "
                "Call this when customer asks for pricing, services, or the menu."
            ),
            parameters=genai_types.Schema(type=genai_types.Type.OBJECT, properties={}),
        ),
        genai_types.FunctionDeclaration(
            name="get_available_slots",
            description=(
                "Get real available appointment slots from the calendar. "
                "MUST be called before book_appointment — never invent or assume slot availability. "
                "Call with the customer's preferred date. Returns a list of available date+time slots."
            ),
            parameters=genai_types.Schema(
                type=genai_types.Type.OBJECT,
                properties={
                    "date": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="Date in YYYY-MM-DD format (e.g. 2025-06-16). Required.",
                    ),
                    "days_ahead": genai_types.Schema(
                        type=genai_types.Type.INTEGER,
                        description="Number of days ahead to search if date is not specified. Default 1.",
                    ),
                },
            ),
        ),
        genai_types.FunctionDeclaration(
            name="get_my_appointments",
            description=(
                "Get upcoming appointments for this WhatsApp customer. "
                "Call this when customer asks to view, cancel, or reschedule their booking."
            ),
            parameters=genai_types.Schema(type=genai_types.Type.OBJECT, properties={}),
        ),
        genai_types.FunctionDeclaration(
            name="book_appointment",
            description=(
                "Book an appointment. ONLY call this after: "
                "(1) customer has chosen a service, "
                "(2) you called get_available_slots and the customer selected a specific slot, "
                "(3) you have the customer's name, "
                "(4) customer gave explicit confirmation ('yes', 'confirm', 'book it'). "
                "Never call this without all 4 conditions met."
            ),
            parameters=genai_types.Schema(
                type=genai_types.Type.OBJECT,
                properties={
                    "service_name": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="Exact service name as shown in get_services.",
                    ),
                    "date": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="Exact date from get_available_slots in YYYY-MM-DD format.",
                    ),
                    "time": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="Exact time from get_available_slots in HH:MM format.",
                    ),
                    "customer_name": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="Customer's full name as provided by them.",
                    ),
                    "location": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="'Clinic' (default) or 'Home' / hotel name for home visits.",
                    ),
                },
                required=["service_name", "date", "time", "customer_name"],
            ),
        ),
        genai_types.FunctionDeclaration(
            name="cancel_appointment",
            description=(
                "Cancel an existing appointment by its appointment_id. "
                "Always call get_my_appointments first to get the correct appointment_id."
            ),
            parameters=genai_types.Schema(
                type=genai_types.Type.OBJECT,
                properties={
                    "appointment_id": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="The UUID of the appointment to cancel, from get_my_appointments.",
                    )
                },
                required=["appointment_id"],
            ),
        ),
        genai_types.FunctionDeclaration(
            name="reschedule_appointment",
            description=(
                "Move an existing appointment to a new date and time. "
                "Always call get_my_appointments first to get the appointment_id, "
                "then call get_available_slots to get valid new slot options."
            ),
            parameters=genai_types.Schema(
                type=genai_types.Type.OBJECT,
                properties={
                    "appointment_id": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="UUID of the existing appointment from get_my_appointments.",
                    ),
                    "date": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="New date in YYYY-MM-DD format from get_available_slots.",
                    ),
                    "time": genai_types.Schema(
                        type=genai_types.Type.STRING,
                        description="New time in HH:MM format from get_available_slots.",
                    ),
                },
                required=["appointment_id", "date", "time"],
            ),
        ),
    ]
)

# OpenAI-compatible tool schema — used by GPT-4o-mini fallback
OPENAI_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": "Search clinic FAQs, policies, hours, offers, and general info.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_services",
            "description": "Get the full service menu with prices and durations.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_nurses",
            "description": "List active nurses.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_available_slots",
            "description": "Get real available appointment slots. Returns slot IDs needed for booking.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Date in YYYY-MM-DD format. Optional."},
                    "days_ahead": {"type": "integer", "description": "Number of days to look ahead. Default 7."},
                    "nurse_name": {"type": "string", "description": "Filter by nurse name. Optional."},
                    "limit": {"type": "integer", "description": "Max slots to return. Default 8."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_my_appointments",
            "description": "Get upcoming appointments for this WhatsApp customer.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "book_appointment",
            "description": "DO NOT CALL THIS TOOL UNTIL YOU HAVE ALL 4 DETAILS: service_name, date, time, customer_name. Location defaults to Clinic unless they ask for home. If any are missing, reply to the user and ask for them.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_name": {"type": "string", "description": "Name of the service to book"},
                    "date": {"type": "string", "description": "Exact date from get_available_slots (YYYY-MM-DD)"},
                    "time": {"type": "string", "description": "Exact time from get_available_slots (HH:MM)"},
                    "customer_name": {"type": "string", "description": "Customer's name"},
                    "location": {"type": "string", "description": "Location (e.g. 'Clinic' or 'Home' or hotel)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_appointment",
            "description": "Cancel an appointment by appointment_id from get_my_appointments.",
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_id": {"type": "string", "description": "Appointment UUID to cancel"},
                },
                "required": ["appointment_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reschedule_appointment",
            "description": "Reschedule an existing appointment to a new slot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_id": {"type": "string", "description": "Existing appointment UUID"},
                    "date": {"type": "string", "description": "New date (YYYY-MM-DD)"},
                    "time": {"type": "string", "description": "New time (HH:MM)"},
                },
                "required": ["appointment_id", "date", "time"],
            },
        },
    },
]


# ═══════════════════════════════════════════════════════════════
# OFFLINE FALLBACK (when all models fail)
# ═══════════════════════════════════════════════════════════════


async def _offline_fallback(message: str) -> str | None:
    """
    Answer common questions without LLM when quota is exhausted.
    """
    t = message.lower()
    profile = get_clinic_profile()
    agent = profile.get("agent_name", "Priya")
    clinic = profile.get("clinic_name", "Clinic")
    phone = profile.get("phone", "")

    if any(w in t for w in ["service", "price", "menu", "cost", "drip", "iv", "package", "shot"]):
        menu = await get_services()
        return (
            f"Here's our menu:\n{menu}\n\n"
            "Would you like to book any of these? Just say the name! 😊"
        )[:4000]

    if any(w in t for w in ["hour", "open", "timing", "close", "time"]):
        hours = profile.get("opening_hours", {})
        lines = "\n".join(f"• {d.capitalize()}: {h}" for d, h in hours.items())
        return f"{clinic} hours:\n{lines}\n\nBook anytime here or call {phone}."

    if any(w in t for w in ["where", "location", "address", "direction", "map"]):
        return (
            f"📍 {profile.get('address', '')}\n"
            f"Landmark: {profile.get('landmark', 'MG Road area')}\n"
            f"Call: {phone}"
        )

    if any(w in t for w in ["cancel", "reschedule", "my booking", "appointment"]):
        appts = await get_my_appointments()
        return (
            f"{appts}\n\n"
            "To cancel, reply with *cancel* and we'll help. "
            f"Or call {phone}."
        )

    if any(w in t for w in ["hi", "hello", "hey", "start"]):
        return (
            f"Hi! 👋 Welcome to {clinic}. I'm {agent}.\n\n"
            "How can I help you today?\n"
            "1️⃣ Book an Appointment\n"
            "2️⃣ Pricing & Services\n"
            "3️⃣ FAQs (Hours, Location, etc.)\n\n"
            "Just reply with 1, 2, or 3 — or type your question!"
        )

    return None


# ═══════════════════════════════════════════════════════════════
# GROQ CHAT WITH TOOL CALLING
# ═══════════════════════════════════════════════════════════════

# ═══════════════════════════════════════════════════════════════
# GEMINI CHAT WITH NATIVE TOOL CALLING
# ═══════════════════════════════════════════════════════════════


def _build_gemini_history(history: List[dict]) -> list:
    """Convert stored history to Gemini Content format (new SDK)."""
    msgs = []
    for h in history[-16:]:  # Keep last 16 turns (8 exchanges) for full context
        role = h.get("role", "user")
        if role == "assistant":
            role = "model"
        content = h.get("content", "")
        if content.strip() and role in ("user", "model"):
            msgs.append(genai_types.Content(role=role, parts=[genai_types.Part.from_text(text=content)]))
    return msgs


async def _call_gemini(
    message: str,
    history: List[dict],
    model_name: str,
    system: str,
) -> str:
    """Call Gemini with native tool calling using new google-genai SDK."""
    config = genai_types.GenerateContentConfig(
        system_instruction=system,
        tools=[GEMINI_TOOLS],
        temperature=0.3,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )

    # Build message list: history + new message
    contents = _build_gemini_history(history)
    contents.append(genai_types.Content(role="user", parts=[genai_types.Part.from_text(text=message)]))

    # Up to 5 tool-calling rounds (e.g. get_appointments → cancel → confirm)
    for _round in range(5):
        response = await asyncio.to_thread(
            gemini_client.models.generate_content,
            model=model_name,
            contents=contents,
            config=config,
        )

        # Check for function calls
        fn_call = None
        for part in response.candidates[0].content.parts:
            if part.function_call and part.function_call.name:
                fn_call = part.function_call
                break

        if not fn_call:
            break  # Pure text response — done

        fn_name = fn_call.name
        fn_args = dict(fn_call.args) if fn_call.args else {}
        logger.info("gemini_tool_call", tool=fn_name, args=fn_args)
        result = await _execute_tool_call(fn_name, fn_args)

        # Append assistant tool call + tool result to contents
        contents.append(genai_types.Content(
            role="model",
            parts=[genai_types.Part(function_call=fn_call)],
        ))
        contents.append(genai_types.Content(
            role="user",
            parts=[genai_types.Part.from_function_response(
                name=fn_name,
                response={"result": result},
            )],
        ))

    # Extract final text
    text = ""
    for part in response.candidates[0].content.parts:
        if hasattr(part, "text") and part.text:
            text += part.text
    return text.strip()



async def _execute_tool_call(tool_name: str, arguments: dict | None) -> str:
    """Execute a tool function and return its result as a string."""
    func = TOOL_FUNCTIONS.get(tool_name)
    if not func:
        return f"ERROR: Unknown tool '{tool_name}'"
    try:
        args = arguments or {}
        result = await func(**args)
        return str(result)
    except Exception as e:
        logger.error("tool_execution_error", tool=tool_name, error=str(e))
        return f"ERROR: Tool '{tool_name}' failed: {str(e)[:200]}"



async def _call_openai(
    message: str,
    history: List[dict],
    system: str,
) -> str:
    """GPT-4o-mini emergency fallback — full OpenAI tool calling."""
    if not openai_client:
        raise RuntimeError("No OpenAI client available")

    messages = [{"role": "system", "content": system}]
    for h in history[-8:]:  # Max 8 history messages per cursor rules
        role = h.get("role", "user")
        if role == "model":
            role = "assistant"
        content = h.get("content", "")
        if content.strip() and role in ("user", "assistant"):
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": message})

    for _round in range(5):
        response = await openai_client.chat.completions.create(
            model=OPENAI_PRIMARY,
            messages=messages,
            tools=OPENAI_TOOLS,
            tool_choice="auto",
            temperature=0.3,
            max_tokens=MAX_OUTPUT_TOKENS,
        )
        choice = response.choices[0]
        msg = choice.message

        if choice.finish_reason == "tool_calls" and msg.tool_calls:
            messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                    }
                    for tc in msg.tool_calls
                ],
            })
            for tc in msg.tool_calls:
                fn_name = tc.function.name
                try:
                    fn_args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    fn_args = {}
                logger.info("openai_tool_call", tool=fn_name, args=fn_args)
                result = await _execute_tool_call(fn_name, fn_args)
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": str(result),
                })
            continue

        return (msg.content or "").strip()

    return (response.choices[0].message.content or "").strip()



async def generate_agent_response(
    message: str,
    history: List[dict] | None = None,
    customer_name: str = "",
    customer_preferences: dict | None = None,
) -> str:
    """Generate AI response. NEVER returns raw errors — always user-friendly text."""
    try:
        return await _generate_agent_response_inner(message, history, customer_name, customer_preferences)
    except Exception as e:
        # Ultimate safety net — no error EVER reaches WhatsApp
        logger.error("agent_outer_error", error=str(e)[:300])
        profile = get_clinic_profile()
        return (
            f"Oops, small hiccup on my end! 😅\n"
            f"Try saying what you need again — or call us at {profile.get('phone', 'us')} 🙏"
        )


async def _generate_agent_response_inner(
    message: str,
    history: List[dict] | None = None,
    customer_name: str = "",
    customer_preferences: dict | None = None,
) -> str:
    if customer_name:
        _current_customer_name.set(customer_name)

    history = history or []
    system = build_system_instruction(compact=True)

    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    now = datetime.now(ZoneInfo(settings.timezone))
    today = now.date()
    tomorrow = today + timedelta(days=1)
    system += (
        f"\n\n## CURRENT DATE ({settings.timezone})\n"
        f"Today: {today.strftime('%A, %d %B %Y')} ({today.isoformat()})\n"
        f"Tomorrow: {tomorrow.isoformat()}\n"
        "When the customer says today/tomorrow, use these exact dates.\n"
        "When calling get_available_slots, ALWAYS pass YYYY-MM-DD from this reference — never guess or use old dates."
    )

    if customer_preferences:
        last_service = customer_preferences.get("last_service_name")
        if last_service and not history:
            system += f"\n\nCUSTOMER CONTEXT: Returning customer. Usually books {last_service}. Greet them and ask if they want to book {last_service} again."

    system += (
        "\n\n## CRITICAL BEHAVIOUR RULES (enforced every reply)\n"
        "- Reply in English ONLY — regardless of customer's language.\n"
        "- Max 2 sentences per reply unless listing slots or services.\n"
        "- Never mention tool names (get_available_slots, book_appointment, etc.) to the customer.\n"
        "- Never expose internal errors, stack traces, or technical details.\n"
        "- Never say 'Anything else?' or 'How else can I help?' after a completed task.\n"
        "- After booking or cancellation: send ONE clean confirmation and stop responding."
    )

    # ── 1. GPT-4o-mini PRIMARY ─────────────────────────────────
    if openai_client:
        try:
            text = await _call_openai(message, history, system)
            if text:
                text = trim_whatsapp_reply(text)
                text = _sanitize_response(text)
                logger.info("agent_reply_openai", model=OPENAI_PRIMARY, chars=len(text))
                return text
        except Exception as e:
            logger.warning("openai_failed", model=OPENAI_PRIMARY, error=str(e)[:200])

    # ── 2. Offline fallback (no LLM needed) ───────────────────
    offline = await _offline_fallback(message)
    if offline:
        return offline

    profile = get_clinic_profile()
    return (
        f"Oops, small hiccup on my end! 😅\n"
        f"Try saying what you need again — or call us at {profile.get('phone', 'us')} 🙏"
    )


# ═══════════════════════════════════════════════════════════════
# SIMPLE MESSAGE GENERATION (for reminders, birthday offers, etc.)
# ═══════════════════════════════════════════════════════════════

_MESSAGE_TEMPLATES = {
    "reminder_24h": (
        "Hi! 👋 Reminder: your {service_names} appointment at {clinic_name} "
        "is tomorrow at {time}. 📍 {address}\n\n"
        "Reply *reschedule* or *cancel* if plans changed. See you! 😊"
    ),
    "reminder_1h": (
        "⏰ Almost time! Your appointment at {clinic_name} is in about 1 hour "
        "at {time}. We're excited to see you! 💇"
    ),
    "birthday_offer": (
        "🎂 Happy Birthday, {customer_name}! 🎉\n\n"
        "{clinic_name} has a special gift for you — enjoy 20% OFF any "
        "service this week! 🎁\n\nBook now by replying here. 💇✨"
    ),
}


async def generate_message(template_key: str, context: dict) -> str:
    """
    Generate a message from template. Falls back to Gemini for creative messages.
    Used by scheduler_service for reminders and birthday offers.
    """
    template = _MESSAGE_TEMPLATES.get(template_key)
    if template:
        try:
            return template.format(**context)
        except KeyError:
            pass

    # Fallback: use GPT-4o-mini for creative generation, then Gemini if available
    prompt = f"Write a short, friendly WhatsApp message for: {template_key}. Context: {json.dumps(context)}. Keep under 200 chars."

    # Try OpenAI first (primary)
    if openai_client:
        try:
            response = await openai_client.chat.completions.create(
                model=OPENAI_PRIMARY,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=100,
                temperature=0.7,
            )
            text = (response.choices[0].message.content or "").strip()
            if text:
                return text
        except Exception as e:
            logger.warning("generate_message_openai_failed", error=str(e)[:100])

    # Try Gemini if available
    if gemini_client:
        try:
            response = await asyncio.to_thread(
                gemini_client.models.generate_content,
                model=GEMINI_FALLBACK,
                contents=prompt,
                config=genai_types.GenerateContentConfig(max_output_tokens=100, temperature=0.7),
            )
            text = ""
            for part in response.candidates[0].content.parts:
                if hasattr(part, "text") and part.text:
                    text += part.text
            return text.strip() or f"Reminder from {get_clinic_profile().get('clinic_name', 'your clinic')}. 🙏"
        except Exception as e:
            logger.warning("generate_message_gemini_failed", error=str(e)[:100])

    return f"Reminder from your clinic. Reply for details or call us. 🙏"
