"""Card Management screen."""
import streamlit as st

import config, services, ui
from database import rows
from views import act, card_txns, pick_card


def card_form(card, key, register=False):
    """Shared by registration and editing."""
    c = card or {"name": "", "city": "Karachi", "total_balance": 100000.0, "remaining_balance": 100000.0,
                 "normal_min": 500.0, "normal_max": 10000.0, "avg_amount": 3000.0, "normal_daily": 5000.0,
                 "daily_limit": 30000.0, "known_merchants": "Imtiaz Store, Daraz"}
    with st.form(key):
        a, b = st.columns(2)
        d = {"name": a.text_input("Cardholder name", c["name"]),
             "city": b.selectbox("City", list(config.CITIES), index=list(config.CITIES).index(c["city"]))}
        if register:
            d["card_number"] = st.text_input("Card number (16 digits, test numbers only)", max_chars=23,
                                             help="Example: 4242 4242 4242 4242. Never use a real card.")
        labels = [("total_balance", "Total balance"), ("normal_min", "Normal minimum amount"),
                  ("normal_max", "Normal maximum amount"), ("avg_amount", "Average amount"),
                  ("normal_daily", "Normal daily spending"), ("daily_limit", "Daily spending limit")]
        if register:
            labels.insert(1, ("remaining_balance", "Remaining balance"))
        for i, (field, label) in enumerate(labels):
            d[field] = (a if i % 2 == 0 else b).number_input(label, 0.0, value=float(c[field]), step=500.0)
        d["known_merchants"] = st.text_input("Known merchants (comma separated)", c["known_merchants"])
        user = password = ""
        if register:
            user = a.text_input("Customer login username")
            password = b.text_input("Customer login password", type="password")
            st.caption("Card ID and registration date are generated automatically.")
        done = st.form_submit_button("Register card" if register else "Save changes", type="primary")
    return done, d, user, password


def cards_page(conn, actor):
    st.header("Card Management")
    view, profile, new = st.tabs(["All cards", "Profile and actions", "Register new card"])
    with view:
        ui.table(rows(conn, """SELECT card_id, name, city, status, total_balance, remaining_balance,
            daily_limit, registered_on FROM cards ORDER BY card_id"""), "cards")
    with new:
        done, d, user, password = card_form(None, "register", register=True)
        if done:
            act(services.register_card, conn, actor, d, user, password, success="Card registered.")
    with profile:
        card = pick_card(conn, actor, "profile_card")
        if not card:
            return
        cid = card["card_id"]
        saved = rows(conn, "SELECT last4 FROM card_numbers WHERE card_id=?", (cid,))
        st.write("**Card number:** " + (f"**** **** **** {saved[0]['last4']}" if saved else "not added"))
        ui.metrics([("Status", card["status"]), ("Remaining", f"{card['remaining_balance']:,.0f}"),
                    ("Average", f"{card['avg_amount']:,.0f}"), ("Daily limit", f"{card['daily_limit']:,.0f}")], 4)
        blocked = card["status"] == config.BLOCKED
        with st.form(f"block_{cid}", clear_on_submit=True):
            reason = st.text_input("Reason (required)")
            if st.form_submit_button("Unblock card" if blocked else "Block card"):
                act(services.set_card_status, conn, actor, cid, config.ACTIVE if blocked else config.BLOCKED,
                    reason, success="Card status updated.")
        with st.expander("Edit card details"):
            done, d, _, _ = card_form(card, f"edit_{cid}")
            if done:
                act(services.update_card, conn, actor, cid, d, success="Card updated.")
        st.subheader("Block / unblock history")
        ui.table(rows(conn, """SELECT changed_at, status, reason, username FROM card_status_history
            WHERE card_id=? ORDER BY id DESC""", (cid,)), "blocks", search=False, empty="Never blocked.")
        st.subheader("Spending summary and history")
        txns = card_txns(conn, actor, cid)
        approved = [t["amount"] for t in txns if t["status"] == "APPROVED"]
        ui.metrics([("Approved payments", len(approved)), ("Total spent", f"{sum(approved):,.0f}"),
                    ("Largest", f"{max(approved, default=0):,.0f}")], 3)
        keys = ["txn_time", "txn_id", "amount", "merchant", "location", "status"]
        ui.table([{k: t[k] for k in keys} for t in txns], "card_history")
