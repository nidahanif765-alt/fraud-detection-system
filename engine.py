"""Rule-based risk engine. No machine learning: every point is explainable.

score = sum of points of all triggered rules, capped at 100.
It is a heuristic ranking, NOT a probability of fraud.
Balance, daily limit and card status are NOT scored: they are financial checks.
"""
from datetime import timedelta

import config
from database import one, rows


def history(conn, card_id, before):
    """Accepted earlier payments = the cardholder's normal behaviour.
    Imported rows and cases marked as potential fraud are left out."""
    return rows(conn, """SELECT t.* FROM transactions t LEFT JOIN investigations i ON i.txn_id=t.txn_id
        WHERE t.card_id=? AND t.status='APPROVED' AND t.txn_time<=?
          AND COALESCE(i.decision,'') NOT LIKE 'POTENTIAL%'""", (card_id, config.fmt(before)))


def day_total(conn, card_id, when):
    return one(conn, """SELECT COALESCE(SUM(amount),0) s FROM transactions
        WHERE card_id=? AND status='APPROVED' AND substr(txn_time,1,10)=?""",
               (card_id, when.strftime("%Y-%m-%d")))["s"]


def known_list(card):
    return [m.strip().lower() for m in card["known_merchants"].split(",") if m.strip()]


def assess(conn, card, amount, txn_type, location, merchant, when, settings):
    s, merchant_key = settings, merchant.strip().lower()
    past = history(conn, card["card_id"], when)
    checks, missing = [], []

    def check(code, hit, unusual_text, normal_text):
        if not s.get(f"rule_{code}", True):
            return
        points = int(s[f"weight_{code}"]) if hit else 0
        checks.append({"code": code, "rule": config.RULES[code][0], "triggered": bool(hit),
                       "points": points, "evidence": unusual_text if hit else normal_text})

    lo, hi, avg = card["normal_min"], card["normal_max"], card["avg_amount"]
    check("AMOUNT_RANGE", amount > hi,
          f"{amount:,.0f} is above the normal range {lo:,.0f} to {hi:,.0f}.",
          f"{amount:,.0f} is not above the normal maximum {hi:,.0f}.")
    check("AMOUNT_AVERAGE", avg > 0 and amount >= s["avg_multiplier"] * avg,
          f"{amount:,.0f} is {amount / max(avg, 1):.1f} times the average {avg:,.0f}.",
          f"{amount:,.0f} is close enough to the average {avg:,.0f}.")

    places = {card["city"]} | {t["location"] for t in past}
    check("LOCATION", location not in places,
          f"No earlier payment from {location}; home city is {card['city']}.",
          f"{location} is the home city or was used before.")
    merchants = set(known_list(card)) | {t["merchant"].strip().lower() for t in past}
    check("MERCHANT", merchant_key not in merchants,
          f"'{merchant}' is not in known merchants or history.",
          f"'{merchant}' is a familiar merchant.")

    night = s["night_start"] <= when.hour < s["night_end"]
    used_at_hour = any(abs(config.parse(t["txn_time"]).hour - when.hour) <= 1 for t in past)
    check("TIME", night and not used_at_hour,
          f"{when:%H:%M} is in the night window and the card is not normally used then.",
          f"{when:%H:%M} is not an unusual time for this card.")

    window = when - timedelta(minutes=s["velocity_minutes"])
    recent = one(conn, """SELECT COUNT(*) n FROM transactions WHERE card_id=? AND source!='IMPORTED'
        AND txn_time BETWEEN ? AND ?""", (card["card_id"], config.fmt(window), config.fmt(when)))["n"] + 1
    check("VELOCITY", recent >= s["velocity_count"],
          f"{recent} transactions within {s['velocity_minutes']} minutes.",
          f"{recent} transaction(s) within {s['velocity_minutes']} minutes.")

    if len(past) >= 5:
        check("TYPE", txn_type not in {t["txn_type"] for t in past},
              f"{txn_type} has never been used on this card.", f"{txn_type} was used before.")
        biggest = max(t["amount"] for t in past)
        check("HISTORY", amount > 1.5 * biggest,
              f"More than 1.5 times the largest earlier payment ({biggest:,.0f}).",
              f"Within 1.5 times the largest earlier payment ({biggest:,.0f}).")
    else:
        missing.append("Less than 5 earlier payments, so type and history rules were skipped.")

    today = day_total(conn, card["card_id"], when)
    check("DAILY_PATTERN", today + amount > 2 * card["normal_daily"],
          f"Day total would be {today + amount:,.0f}; usual day is {card['normal_daily']:,.0f}.",
          f"Day total {today + amount:,.0f} is within twice the usual day.")

    gap = timedelta(minutes=s["duplicate_minutes"])
    dup = one(conn, """SELECT txn_id FROM transactions WHERE card_id=? AND amount=? AND txn_type=?
        AND lower(merchant)=? AND txn_time BETWEEN ? AND ? AND status!='REJECTED'""",
              (card["card_id"], amount, txn_type, merchant_key,
               config.fmt(when - gap), config.fmt(when + gap)))
    check("DUPLICATE", dup,
          f"Same amount, merchant and type as {dup['txn_id']}." if dup else "",
          "No matching recent payment.")

    score = min(100, sum(c["points"] for c in checks))
    level = ("HIGH RISK" if score >= s["high_threshold"]
             else "MEDIUM RISK" if score >= s["medium_threshold"] else "LOW RISK")

    if merchant_key not in merchants:
        missing.append("Cardholder confirmation that the merchant is expected.")
    if location not in places:
        missing.append("Travel confirmation for this location.")
    if level != "LOW RISK":
        missing.append("Customer's statement: was this payment authorised?")

    # Financial checks, kept separate from the fraud score
    financial = []
    if card["status"] == config.BLOCKED:
        financial.append("CARD BLOCKED")
    if amount > card["remaining_balance"]:
        financial.append("INSUFFICIENT BALANCE")
    if today + amount > card["daily_limit"]:
        financial.append("DAILY LIMIT EXCEEDED")

    suspicious = level == "HIGH RISK" or (level == "MEDIUM RISK" and s["review_level"] == "MEDIUM")
    return {"score": score, "level": level, "checks": checks, "missing": missing,
            "financial": financial, "duplicate": bool(dup), "suspicious": suspicious}
