"""
Loads editable agent files from agent/ and assembles the Gemini system instruction.

Edit these files without touching Python code:
  - clinic_profile.json
  - services_catalog.json
  - knowledge_base.md
  - system_prompt.md
  - rules.md
  - instructions.md
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent


def _read_text(name: str) -> str:
    path = AGENT_DIR / name
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()


def _read_json(name: str) -> dict:
    path = AGENT_DIR / name
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def reload_agent_config() -> None:
    """Clear caches after you edit agent files (optional call from dev)."""
    get_clinic_profile.cache_clear()
    get_services_catalog.cache_clear()
    get_knowledge_base.cache_clear()
    build_system_instruction.cache_clear()


@lru_cache(maxsize=1)
def get_clinic_profile() -> dict:
    return _read_json("clinic_profile.json")


@lru_cache(maxsize=1)
def get_services_catalog() -> dict:
    return _read_json("services_catalog.json")


@lru_cache(maxsize=1)
def get_knowledge_base() -> str:
    return _read_text("knowledge_base.md")


def _apply_profile_placeholders(text: str, profile: dict) -> str:
    """Replace {key} placeholders from clinic_profile.json."""
    flat = {
        "clinic_name": profile.get("clinic_name", "Clinic"),
        "tagline": profile.get("tagline", ""),
        "agent_name": profile.get("agent_name", "Receptionist"),
        "agent_role": profile.get("agent_role", "Clinic Receptionist"),
        "phone": profile.get("phone", ""),
        "address": profile.get("address", ""),
        "email": profile.get("email", ""),
        "currency": profile.get("currency", "Rs"),
        "currency_symbol": profile.get("currency_symbol", "₹"),
    }
    for key, value in flat.items():
        text = text.replace("{" + key + "}", str(value))
    return text


def search_knowledge_text(query: str, max_chars: int = 2500) -> str:
    """
    Simple keyword search over knowledge_base.md for tool responses.
    Returns the most relevant sections (by heading match).
    """
    kb = get_knowledge_base()
    if not kb:
        return "Knowledge base is empty. Please update agent/knowledge_base.md"

    query_lower = query.lower().strip()
    if not query_lower:
        return kb[:max_chars]

    keywords = [w for w in re.split(r"\W+", query_lower) if len(w) > 2]
    if not keywords:
        return kb[:max_chars]

    sections = re.split(r"(?=^## )", kb, flags=re.MULTILINE)
    scored: list[tuple[int, str]] = []

    for section in sections:
        section_lower = section.lower()
        score = sum(1 for kw in keywords if kw in section_lower)
        if score > 0:
            scored.append((score, section.strip()))

    if not scored:
        # Fallback: return intro + FAQs chunk
        for marker in ("## FAQs", "## About Us", "## Opening Hours"):
            idx = kb.find(marker)
            if idx >= 0:
                return kb[idx : idx + max_chars]
        return kb[:max_chars]

    scored.sort(key=lambda x: -x[0])
    combined = "\n\n---\n\n".join(s[1] for s in scored[:3])
    return combined[:max_chars]


def format_catalog_for_prompt(catalog: dict | None = None) -> str:
    """Flatten services_catalog.json for prompts and fallback menu."""
    catalog = catalog or get_services_catalog()
    lines = []
    symbol = get_clinic_profile().get("currency_symbol", "₹")

    for cat in catalog.get("categories", []):
        cat_name = cat.get("name", "Services")
        lines.append(f"\n### {cat_name}")
        for svc in cat.get("services", []):
            name = svc.get("name", "")
            price = svc.get("price", 0)
            dur = svc.get("duration_minutes", 0)
            desc = svc.get("description", "")
            lines.append(f"- **{name}** — {symbol}{price} ({dur} min): {desc}")

    return "\n".join(lines).strip()


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rstrip() + "\n\n[…truncated for API limits — use tools for full details]"


@lru_cache(maxsize=2)
def build_system_instruction(compact: bool = True) -> str:
    """
    Assemble system instruction from editable agent files.

    compact=True (default): small prompt to stay within free-tier token limits.
      Full knowledge_base.md and menu are loaded via tools only.
    compact=False: includes full KB + catalog (high token use — not recommended).
    """
    profile = get_clinic_profile()
    prompt = _apply_profile_placeholders(_read_text("system_prompt.md"), profile)
    rules = _apply_profile_placeholders(_read_text("rules.md"), profile)
    instructions = _apply_profile_placeholders(_read_text("instructions.md"), profile)

    hours_lines = [
        f"- {day.capitalize()}: {hours}"
        for day, hours in profile.get("opening_hours", {}).items()
    ]

    profile_block = "\n".join([
        f"Name: {profile.get('clinic_name')}",
        f"Address: {profile.get('address')}",
        f"Phone: {profile.get('phone')}",
        f"Tagline: {profile.get('tagline', '')}",
        f"Languages: {', '.join(profile.get('languages', []))}",
        f"Payment: {', '.join(profile.get('payment_methods', []))}",
        "### Opening hours",
        "\n".join(hours_lines) if hours_lines else "See search_knowledge tool.",
    ])

    if compact:
        compact_prompt = _read_text("system_prompt_compact.md")
        if compact_prompt:
            prompt = _apply_profile_placeholders(compact_prompt, profile)

        # Rules inlined — LLM knows policies (cancel window, home fee, medical safety, etc.)
        rules_text = _apply_profile_placeholders(_read_text("rules.md"), profile)

        sym = profile.get("currency_symbol", "AED")
        hours_str = "; ".join(
            f"{d[:3]}: {h}" for d, h in list(profile.get("opening_hours", {}).items())[:7]
        )

        # Key clinic facts inlined — avoids a search_knowledge call for common FAQs
        key_facts = (
            "## INLINED CLINIC FACTS (use directly — no tool call needed for these)\n"
            f"- Home/hotel visit fee: {sym}150 per visit. 2h advance notice required.\n"
            f"- Cancellation policy: free with 3+ hours notice. Same-day home cancellations: {sym}150 fee may apply.\n"
            f"- First visit discount: 10% off. Birthday month: free add-on. Referral: {sym}50 credit each.\n"
            "- Walk-ins welcome at clinic; booking strongly recommended for home visits and NAD+ drips.\n"
            f"- Payment: Cash, Card (Visa/MC/Amex), Apple Pay, Google Pay. No crypto.\n"
            f"- Opening hours: {hours_str}\n"
            "- After booking/cancellation: send ONE confirmation and STOP. Never say 'Anything else?'."
        )

        # Explicit tool sequencing — prevents the LLM from skipping steps
        tool_guide = (
            "## TOOL USAGE RULES\n"
            "Available tools: search_knowledge | get_services | get_available_slots(date YYYY-MM-DD) | "
            "get_my_appointments | book_appointment(service_name, date, time, customer_name, location) | "
            "cancel_appointment(appointment_id) | reschedule_appointment(appointment_id, date, time)\n\n"
            "MANDATORY SEQUENCE FOR BOOKING:\n"
            "  1. get_available_slots(date) → show LIST of slots → customer picks one\n"
            "  2. Get customer name if not known\n"
            "  3. Show full summary → wait for 'yes' / 'confirm' / 'book it'\n"
            "  4. book_appointment(service_name, date, time, customer_name, location)\n\n"
            "MANDATORY SEQUENCE FOR CANCEL/RESCHEDULE:\n"
            "  1. get_my_appointments → identify correct booking\n"
            "  2. cancel_appointment(appointment_id) OR get_available_slots → reschedule_appointment\n\n"
            "NEVER: invent slots, guess IDs, call book_appointment without explicit customer confirmation."
        )

        parts = [
            prompt,
            "---",
            "## RULES (follow strictly — these override everything)",
            rules_text,
            "---",
            key_facts,
            "---",
            tool_guide,
        ]
        return "\n".join(parts).strip()

    kb = get_knowledge_base()
    catalog_text = format_catalog_for_prompt()
    parts = [
        prompt,
        "",
        "---",
        "## RULES (always follow)",
        rules,
        "",
        "---",
        "## OPERATIONAL INSTRUCTIONS",
        instructions,
        "",
        "---",
        "## SALON PROFILE (structured)",
        profile_block,
        "",
        "---",
        "## SERVICE MENU (reference — live prices from get_services tool)",
        catalog_text,
        "",
        "---",
        "## FULL KNOWLEDGE BASE",
        kb,
    ]
    return "\n".join(parts).strip()
