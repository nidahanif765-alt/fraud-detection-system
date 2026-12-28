"""Constants shared by the whole project."""
from datetime import datetime, timedelta, timezone

TITLE = "Credit Card Fraud Detection and Transaction Investigation System"
PKT = timezone(timedelta(hours=5))  # Pakistan time (Colab servers use UTC)

TXN_TYPES = ["ATM Withdrawal", "POS Purchase", "Online Payment", "Bank Transfer"]
ACTIVE, BLOCKED = "ACTIVE", "TEMPORARILY BLOCKED"
DECISIONS = ["VERIFIED GENUINE", "POTENTIAL FRAUD / UNAUTHORIZED", "FURTHER INVESTIGATION REQUIRED"]
CASE_STATUSES = ["OPEN", "UNDER INVESTIGATION", "RESOLVED"]
REPORT_STATUSES = ["SUBMITTED", "UNDER REVIEW", "CLOSED"]
ANSWER_CHOICES = ["Not answered", "Yes", "No", "Unsure"]
QUESTIONS = [
    "Is this merchant familiar?",
    "Is this transaction location expected?",
    "Is this amount expected?",
    "Is the transaction type familiar?",
    "Does the activity match the cardholder's usual behavior?",
    "Has the customer reported this transaction?",
]
# Demo city coordinates (no real customer tracking)
CITIES = {
    "Karachi": (24.8607, 67.0011), "Lahore": (31.5204, 74.3587),
    "Islamabad": (33.6844, 73.0479), "Rawalpindi": (33.5651, 73.0169),
    "Faisalabad": (31.4504, 73.1350), "Multan": (30.1575, 71.5249),
    "Peshawar": (34.0151, 71.5249), "Quetta": (30.1798, 66.9750),
    "Hyderabad": (25.3960, 68.3578), "Sialkot": (32.4945, 74.5229),
    "Dubai": (25.2048, 55.2708), "Istanbul": (41.0082, 28.9784),
    "London": (51.5074, -0.1278),
}

# code -> (label, default points)
RULES = {
    "AMOUNT_RANGE": ("Amount above normal range", 20),
    "AMOUNT_AVERAGE": ("Amount far above average", 15),
    "LOCATION": ("Unusual location", 15),
    "MERCHANT": ("Unknown merchant", 15),
    "TIME": ("Unusual time", 10),
    "VELOCITY": ("Many transactions in a short time", 15),
    "TYPE": ("Unusual transaction type", 10),
    "HISTORY": ("Much larger than any earlier payment", 10),
    "DAILY_PATTERN": ("Day's spending above usual", 5),
    "DUPLICATE": ("Possible duplicate", 20),
}

DEFAULT_SETTINGS = {
    "medium_threshold": 30, "high_threshold": 60, "review_level": "MEDIUM",
    "avg_multiplier": 3.0, "velocity_count": 3, "velocity_minutes": 10,
    "duplicate_minutes": 5, "night_start": 0, "night_end": 6,
    "hold_duplicates": True, "auto_open_case": True,
    "alert_min_level": "MEDIUM", "alert_limits": True, "alert_duplicates": True,
    "currency": "PKR", "show_demo_logins": True,
    **{f"weight_{c}": w for c, (_, w) in RULES.items()},
}


def now():
    return datetime.now(PKT).replace(tzinfo=None, microsecond=0)


def fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def parse(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
