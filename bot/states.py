# Conversation states — deterministic booking flow
IDLE             = "idle"
AWAITING_SERVICE  = "awaiting_service"   # User picking a drip from list
AWAITING_LOCATION = "awaiting_location"  # Clinic / Home / Hotel
AWAITING_DATE     = "awaiting_date"      # User types preferred date
AWAITING_SLOT     = "awaiting_slot"      # User picking a time slot from list
AWAITING_NAME     = "awaiting_name"      # User types their name
AWAITING_CONFIRM  = "awaiting_confirm"   # Final yes/no before booking
