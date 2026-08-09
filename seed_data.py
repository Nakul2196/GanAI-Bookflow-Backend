"""
Seed Supabase with clinic, nurses, services (from agent/services_catalog.json), and time slots.
"""

import json
import os
import sys
from datetime import date, time, timedelta
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client, Client

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY")
CATALOG_PATH = Path(__file__).resolve().parent / "agent" / "services_catalog.json"
PROFILE_PATH = Path(__file__).resolve().parent / "agent" / "clinic_profile.json"

if not SUPABASE_URL or not SUPABASE_SERVICE_KEY:
    print("--- Missing SUPABASE_URL or SUPABASE_SERVICE_KEY in .env ---")
    sys.exit(1)

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)


def load_catalog_services() -> list[dict]:
    """Build services insert rows from agent/services_catalog.json."""
    if not CATALOG_PATH.exists():
        print(f"   [WARN] Catalog not found: {CATALOG_PATH}")
        return []

    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    rows = []
    order = 1
    for cat in catalog.get("categories", []):
        category = cat.get("name", "General")
        for svc in cat.get("services", []):
            rows.append({
                "name": svc["name"],
                "duration_minutes": svc["duration_minutes"],
                "price": svc["price"],
                "display_order": order,
                "is_active": True,
            })
            order += 1
    return rows


def load_profile() -> dict:
    if PROFILE_PATH.exists():
        return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    return {"clinic_name": "Sharma's Clinic", "phone": "+919876543210"}


def seed():
    profile = load_profile()
    print("--- Seeding ClinicFlow database ---")
    print("=" * 50)

    print("\n[1] Creating clinic...")
    clinic_result = supabase.table("clinics").insert({
        "name": profile.get("clinic_name", "Sharma's Clinic"),
        "phone": profile.get("phone", "+919876543210"),
        "address": profile.get("address", "12, MG Road, Nagpur"),
        "owner_phone": profile.get("phone", "+919876543210"),
        "booking_url": profile.get("website", ""),
        "google_calendar_id": "primary",
        "timezone": profile.get("timezone", "Asia/Dubai"),
    }).execute()

    clinic = clinic_result.data[0]
    clinic_id = clinic["id"]
    print(f"   [OK] Clinic: {clinic['name']} (ID: {clinic_id})")

    print("\n[2] Creating services from agent/services_catalog.json...")
    services_rows = load_catalog_services()
    if not services_rows:
        services_rows = [
            {"name": "Classic Haircut", "duration_minutes": 30, "price": 250, "display_order": 1, "is_active": True},
            {"name": "Haircut + Beard Combo", "duration_minutes": 50, "price": 450, "display_order": 2, "is_active": True},
        ]

    for row in services_rows:
        row["clinic_id"] = clinic_id

    supabase.table("services").insert(services_rows).execute()
    for row in services_rows:
        print(f"   [OK] {row['name']} — Rs {row['price']} ({row['duration_minutes']} min)")

    print("\n[3] Creating nurses...")
    nurses_data = [
        {"clinic_id": clinic_id, "name": "Nurse Sarah", "is_active": True},
        {"clinic_id": clinic_id, "name": "Nurse Jessica", "is_active": True},
        {"clinic_id": clinic_id, "name": "Nurse Fatima", "is_active": True},
    ]
    nurses_result = supabase.table("nurses").insert(nurses_data).execute()
    nurses = nurses_result.data
    for s in nurses:
        print(f"   [OK] {s['name']}")

    print("\n[4] Creating time slots (14 days, Mon–Sat)...")
    today = date.today()
    slots_to_insert = []
    total_slots = 0

    for day_offset in range(14):
        current_date = today + timedelta(days=day_offset)
        if current_date.weekday() == 6:
            continue

        for nurse in nurses:
            hour, minute = 10, 0
            while hour < 19:
                if hour == 13:
                    hour, minute = 14, 0
                    continue

                slots_to_insert.append({
                    "clinic_id": clinic_id,
                    "nurse_id": nurse["id"],
                    "slot_date": current_date.isoformat(),
                    "slot_time": time(hour, minute).strftime("%H:%M:%S"),
                    "is_booked": False,
                })
                total_slots += 1
                minute += 30
                if minute >= 60:
                    hour += 1
                    minute = 0

    batch_size = 500
    for i in range(0, len(slots_to_insert), batch_size):
        batch = slots_to_insert[i : i + batch_size]
        supabase.table("time_slots").insert(batch).execute()

    print(f"   [OK] Total slots: {total_slots}")

    print("\n" + "=" * 50)
    print("SUCCESS: Database seeded!")
    print("=" * 50)
    print(f"\nAdd to .env:\n\n   CLINIC_ID={clinic_id}\n")
    print("Start bot: python main.py")


if __name__ == "__main__":
    seed()
