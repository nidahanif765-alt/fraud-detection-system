"""Payment Simulator screen."""
import json, secrets

import streamlit as st

import config, engine, services, ui
from database import one, settings
from views import _pdf, goto, is_admin, pick_card


def payment(conn, actor):
    st.header("Payment Simulator")
    st.caption("Simulation only. No real money moves. Never enter real card numbers, CVV, PIN or OTP.")
    card = pick_card(conn, actor, "pay_card")
    cur = settings(conn)["currency"]
    ui.metrics([("Card status", card["status"]), ("Remaining balance", f"{cur} {card['remaining_balance']:,.0f}"),
                ("Daily limit", f"{card['daily_limit']:,.0f}"),
                ("Spent today", f"{engine.day_total(conn, card['card_id'], config.now()):,.0f}")], 4)
    st.session_state.setdefault("form_token", secrets.token_hex(12))
    # Keep the default time fixed, otherwise the time box resets when the minute changes
    now = st.session_state.setdefault("form_time", config.now())
    with st.form("payment_form"):
        a, b = st.columns(2)
        amount = a.number_input("Amount", min_value=0.0, value=float(card["avg_amount"]), step=100.0)
        txn_type = b.selectbox("Transaction type", config.TXN_TYPES, index=1)
        location = a.selectbox("Location", list(config.CITIES), index=list(config.CITIES).index(card["city"]))
        merchant = b.text_input("Merchant or recipient", value=card["known_merchants"].split(",")[0].strip())
        product = a.text_input("Product or service", value="General purchase")
        date = b.date_input("Date", value=now.date(), max_value=config.now().date())
        time = a.time_input("Time", value=now.time().replace(second=0), step=60)
        x, y = st.columns(2)
        assess = x.form_submit_button("Assess Transaction", width="stretch")
        pay = y.form_submit_button("Pay Now", type="primary", width="stretch")

    details = (card["card_id"], amount, txn_type, location, merchant)
    when = config.parse(f"{date} {time:%H:%M}:00")
    try:
        if assess:
            st.session_state.pop("last_txn", None)
            result = services.preview(conn, actor, *details, when)
            st.session_state["pending"] = {"args": (*details, product, when), "result": result,
                                           "token": secrets.token_hex(12)}
        if pay:
            st.session_state.pop("pending", None)
            st.session_state["last_txn"] = services.submit_payment(
                conn, actor, *details, product, when, st.session_state["form_token"])
            st.session_state["form_token"] = secrets.token_hex(12)
            st.rerun()  # form_time is kept so the other fields stay as typed
        pending = st.session_state.get("pending")
        if pending and pending["args"][0] == card["card_id"]:
            r, p = pending["result"], pending["args"]
            st.info(f"Assessment only (nothing saved): {p[1]:,.2f} at {p[4]}, {p[3]}, {p[6]}. "
                    f"Score {r['score']}/100, {r['level']}.")
            if r["financial"]:
                st.error("Financial check failed: " + ", ".join(r["financial"]))
            ui.explanation(r["score"], r["level"], r["checks"], r["missing"], "preview")
            if st.button("Confirm Transaction", type="primary"):
                st.session_state["last_txn"] = services.submit_payment(conn, actor, *p, pending["token"])
                del st.session_state["pending"]
                st.rerun()
    except (ValueError, PermissionError) as e:
        st.error(str(e))

    last = st.session_state.get("last_txn")
    if last:
        result_panel(conn, actor, services.get_txn(conn, last))


def result_panel(conn, actor, t):
    if not is_admin(actor) and t["card_id"] != actor["card_id"]:
        return
    case = one(conn, "SELECT case_id, status FROM investigations WHERE txn_id=?", (t["txn_id"],))
    st.divider()
    st.subheader("Result")
    message = {"APPROVED": st.success, "PENDING REVIEW": st.warning}.get(t["status"], st.error)
    message(f"{t['status']}: {t['status_reason']}")
    ui.metrics([("Transaction ID", t["txn_id"]), ("Card ID", t["card_id"]), ("Amount", f"{t['amount']:,.2f}"),
                ("Type", t["txn_type"]), ("Risk score", f"{t['risk_score']}/100"), ("Risk level", t["risk_level"]),
                ("Status", t["status"]),
                ("Investigation", f"{case['case_id']} {case['status']}" if case else "Not required / none")], 4)
    data = json.loads(t["rules_json"])
    if t["suspicious"]:
        ui.alert(t["txn_id"], t["risk_score"], t["risk_level"], data["checks"])
    elif t["duplicate"]:
        st.warning("Possible duplicate payment. Similar payments are not automatically fraud.")
    if case and is_admin(actor) and st.button("Open the investigation", type="primary"):
        goto("Investigations", focus_case=case["case_id"])
    ui.explain_txn(t, "result")
    st.download_button("Download receipt (PDF)", lambda: _pdf(actor, t["txn_id"]),
                       f"receipt_{t['txn_id']}.pdf", "application/pdf", key="result_receipt")
