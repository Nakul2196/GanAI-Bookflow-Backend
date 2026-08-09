"""Quick test for Google Calendar access."""
from services.calendar_service import get_calendar_service
from config import settings
import traceback

try:
    svc = get_calendar_service()
    print("Calendar service built OK")

    cal_id = settings.google_calendar_id
    print(f"Calendar ID: {cal_id}")

    # Test: list events
    events = svc.events().list(calendarId=cal_id, maxResults=3).execute()
    items = events.get("items", [])
    print(f"Calendar access OK. Events found: {len(items)}")
    for e in items[:3]:
        print(f"  - {e.get('summary', 'no title')} | {e.get('start', {})}")

    # Test: insert a test event
    from datetime import datetime, timedelta
    now = datetime.now()
    start = now + timedelta(hours=2)
    end = start + timedelta(minutes=30)

    test_event = {
        "summary": "TEST - ClinicFlow Calendar Check",
        "start": {"dateTime": start.isoformat(), "timeZone": "Asia/Kolkata"},
        "end": {"dateTime": end.isoformat(), "timeZone": "Asia/Kolkata"},
    }

    result = svc.events().insert(calendarId=cal_id, body=test_event).execute()
    eid = result.get("id")
    print(f"TEST EVENT CREATED: id={eid}")
    print(f"Link: {result.get('htmlLink')}")

    # Clean up test event
    svc.events().delete(calendarId=cal_id, eventId=eid).execute()
    print("TEST EVENT DELETED (cleanup)")

except Exception as e:
    print(f"CALENDAR ERROR: {e}")
    traceback.print_exc()
