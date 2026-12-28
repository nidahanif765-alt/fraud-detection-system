"""Check Card screen: card number format + fraud check of one transaction.
The check itself is not saved."""
from datetime import time

import pandas as pd
import streamlit as st

import config, ml, services, ui
from database import rows


def card_type(number):
    two, four = int(number[:2] or 0), int(number[:4] or 0)
    if number.startswith("4"):
        return "Visa"
    if 51 <= two <= 55 or 2221 <= four <= 2720:
        return "Mastercard"
    if two in (34, 37):
        return "American Express"
    if two == 62:
        return "UnionPay"
    return "Other / unknown"


def score(amount, average, maximum, new_location, new_merchant, night, count):
    """Returns (score, result, reasons). One factor alone stays below 30."""
    rules = [(amount > maximum, 20, "Amount is above the usual maximum"),
             (amount >= 3 * average, 9, "Amount is 3 times the average or more"),
             (new_location, 15, "City is different from the home city"),
             (new_merchant, 15, "Merchant is not in the usual list"),
             (night, 10, "Payment is between midnight and 6 AM"),
             (count >= 3, 15, "3 or more payments within 10 minutes")]
    reasons = [f"{text} (+{points})" for hit, points, text in rules if hit]
    total = sum(points for hit, points, _ in rules if hit)
    result = "High Risk" if total >= 60 else "Suspicious" if total >= 30 else "Genuine"
    return total, result, reasons


@st.cache_resource
def model():
    return ml.train(ml.sample_data(), "is_fraud", ml.MODELS[0])["model"]


def page(conn, actor):
    st.header("Check Card")
    mode = st.radio("Check by", ["Card ID", "Card number"], horizontal=True)
    card, number = None, ""
    if mode == "Card ID":
        card = st.selectbox("Registered card", rows(conn, "SELECT * FROM cards ORDER BY card_id"),
                            format_func=lambda c: f"{c['card_id']} - {c['name']}")
        st.info(f"Usual data of this card: home city {card['city']}, average {card['avg_amount']:,.0f}, "
                f"maximum {card['normal_max']:,.0f}, merchants: {card['known_merchants']}")
    else:
        st.info("Use test number 4111 1111 1111 1111. The number is not saved. Never type CVV, PIN or OTP. "
                "If the number is registered, its saved usual data is used.")
    with st.form("check_card"):
        if mode == "Card number":
            number = st.text_input("Card number", type="password", autocomplete="off", max_chars=23)
        a, b = st.columns(2)
        amount = a.number_input("This amount (PKR)", 1.0, value=2000.0, step=500.0)
        merchant = b.text_input("This merchant", "Imtiaz Store")
        city = a.selectbox("Payment city", list(config.CITIES))
        when = b.time_input("Payment time", time(14, 0))
        count = a.number_input("Payments in last 10 minutes (with this one)", 1, 50, 1)
        if mode == "Card number":
            st.caption("Usual data (used only if this number is not registered)")
            x, y = st.columns(2)
            home = x.selectbox("Cardholder home city", list(config.CITIES))
            average = y.number_input("Usual average amount", 1.0, value=2500.0, step=500.0)
            maximum = x.number_input("Usual maximum amount", 1.0, value=8000.0, step=500.0)
            usual = y.text_input("Usual merchants (comma separated)", "Imtiaz Store, Daraz, KFC")
        if not st.form_submit_button("Check transaction", type="primary"):
            return
    if mode == "Card number":
        number = services.clean_number(number)
        if not services.luhn_ok(number):
            st.error("Card number format is NOT valid (Luhn check failed).")
            return
        card = services.find_card_by_number(conn, number)
        label = f"{card_type(number)} ending {number[-4:]} (number format valid)"
        if card:
            label += f", registered as {card['card_id']} - {card['name']}"
    else:
        label = f"{card['card_id']} - {card['name']}"
    if card:
        home, average, maximum = card["city"], card["avg_amount"], card["normal_max"]
        usual = card["known_merchants"]
    if not merchant.strip() or (not card and maximum < average):
        st.error("Enter the merchant, and keep usual maximum at or above usual average.")
        return
    new_merchant = merchant.strip().lower() not in [m.strip().lower() for m in usual.split(",")]
    new_location, night = city != home, when.hour < 6
    total, result, reasons = score(amount, average, maximum, new_location, new_merchant, night, count)
    if card and card["status"] == config.BLOCKED:
        st.error("This card is TEMPORARILY BLOCKED. A payment would be rejected.")
    colour = {"Genuine": ui.COLORS["LOW RISK"], "Suspicious": ui.COLORS["MEDIUM RISK"],
              "High Risk": ui.COLORS["HIGH RISK"]}[result]
    st.markdown(f"<div style='background:{colour};color:white;padding:18px;border-radius:12px;font-size:1.6rem;"
                f"font-weight:700'>{result.upper()} &nbsp; {total}/100</div>", unsafe_allow_html=True)
    st.text(f"Card: {label}")
    st.subheader("Why?")
    for text in reasons or ["Nothing unusual compared with the usual data."]:
        st.write(f"- {text}")
    facts = {"amount_ratio": amount / max(average, 1), "new_merchant": int(new_merchant),
             "new_location": int(new_location), "night": int(night), "recent_count": int(count)}
    st.metric("Machine learning fraud estimate", f"{model().predict_proba(pd.DataFrame([facts]))[0][1]:.0%}")
    st.caption("The model is trained on synthetic data. A card number alone cannot prove fraud; "
               "only a bank knows if a card is active or stolen.")
