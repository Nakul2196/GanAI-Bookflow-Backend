# Clinic AI Receptionist — Editable Files

Change how your WhatsApp bot behaves **without editing Python code**.

## Files

| File | Purpose |
|------|---------|
| `clinic_profile.json` | Name, address, hours, phone, payment methods |
| `services_catalog.json` | Full menu with prices (also used if DB is empty) |
| `knowledge_base.md` | FAQs, policies, offers, directions |
| `system_prompt.md` | Personality and role (`{agent_name}`, `{clinic_name}`, etc.) |
| `rules.md` | Hard must/must-not rules |
| `instructions.md` | Step-by-step flows (booking, cancel, complaints) |

## Placeholders (system_prompt.md & rules.md)

Use `{clinic_name}`, `{agent_name}`, `{phone}`, `{address}`, `{tagline}` — filled from `clinic_profile.json`.

## Business agent features

- **Book / cancel / reschedule** via WhatsApp tools (DB + single Google Calendar)
- **Nurse preference:** pass name to `get_available_slots(nurse_name="Ravi")`
- **Token savings:** tiny `system_prompt_compact.md`, FAQs without Gemini (`bot/intent_router.py`), max 6 history turns, 256 output tokens
- **Short replies:** auto-trimmed to ~480 chars

Edit `agent/system_prompt_compact.md` for tone. Full playbooks stay in `instructions.md` (not sent to API every message).

## Google Calendar (single business)

Set in `.env`:

```env
GOOGLE_SERVICE_ACCOUNT_KEY_PATH=./google-credentials.json
GOOGLE_CALENDAR_ID=your-calendar-id@group.calendar.google.com
```

Share that calendar with the service account email. All bookings land on this one calendar until per-nurse calendars are added.

## Gemini API quota

If you see `429 RESOURCE_EXHAUSTED` for `gemini-2.0-flash`, add to `.env`:

```env
GEMINI_MODEL=gemini-1.5-flash
GEMINI_MODEL_FALLBACKS=gemini-2.0-flash-lite,gemini-1.5-flash-8b
```

The bot uses a **compact** system prompt (KB/menu via tools only) to save tokens.
When quota is hit, common questions (services, hours, location) still get instant replies.

## After editing

Restart the backend so changes load:

```bash
python main.py
```

Optional: call `reload_agent_config()` from a dev shell if you add a reload endpoint later.

## Sync menu to database

Edit `services_catalog.json`, then run:

```bash
python seed_data.py
```

Copy the printed `CLINIC_ID` into `.env` if it's a fresh database.

## Tips

- Keep WhatsApp replies short in `instructions.md` — the model follows those patterns.
- Add new FAQ sections under `##` headings in `knowledge_base.md` for better search.
- Don't remove `rules.md` safety items unless you accept the risk.
