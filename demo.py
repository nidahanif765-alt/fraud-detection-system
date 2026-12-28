"""Demo Presentation Mode. Everything runs in a separate demo database."""
import secrets
from datetime import timedelta

import streamlit as st

import config, database, reports, services, ui
from database import one, rows

ADMIN = {"username": "demo-presenter", "role": "admin", "card_id": None}

# name -> (card, amount, type, location, merchant, what to say)
SCENARIOS = {
    "1. Normal Transaction": ("DEMO-1001", 2500, 1, "Karachi", "Imtiaz Store", "Fits the usual pattern."),
    "2. High-Value Unusual Transaction": ("DEMO-1001", 18000, 2, "Karachi", "New Gadget Hub", "Large amount AND new merchant together."),
    "3. Unknown Merchant Transaction": ("DEMO-1002", 9000, 1, "Lahore", "Random Kiosk", "One factor alone stays LOW."),
    "4. Unusual Location Transaction": ("DEMO-1003", 5000, 1, "London", "Shell", "One factor alone stays LOW."),
    "5. Frequent Transactions": ("DEMO-1004", 1400, 2, "Multan", "Quick Topup", "Third quick payment to a new merchant."),
    "6. Possible Duplicate Transaction": ("DEMO-1002", 8500, 1, "Lahore", "Khaadi", "Same payment twice."),
    "7. Blocked Card Transaction": ("DEMO-1005", 20000, 1, "Peshawar", "Hayat Traders", "Blocked card is always rejected."),
    "8. Transaction Requiring Further Investigation": ("DEMO-1003", 32000, 3, "Dubai", "Overseas Agent", "Several signals; more facts are needed."),
}


def reset():
    for suffix in ("", "-journal", "-wal", "-shm"):
        (database.DATA_DIR / (database.DEMO_DB + suffix)).unlink(missing_ok=True)
    database.init(database.DEMO_DB).close()


def run(conn, name):
    """Runs one scenario in the demo database and returns the transaction ID."""
    card_id, amount, type_no, city, merchant, _ = SCENARIOS[name]
    card = services.get_card(conn, card_id)
    wanted = config.BLOCKED if name.startswith("7") else config.ACTIVE
    if card["status"] != wanted:
        services.set_card_status(conn, ADMIN, card_id, wanted, "Demo scenario setup")
    # Each run uses an earlier day so that old runs do not fill up the daily limit
    n = one(conn, "SELECT COUNT(*) n FROM transactions WHERE request_token LIKE 'demo-%'")["n"]
    when = config.now().replace(hour=14, minute=0, second=0) - timedelta(days=1 + n % 30) + timedelta(minutes=17 * (n % 12))

    def pay(at, value=amount, shop=merchant):
        return services.submit_payment(conn, ADMIN, card_id, value, config.TXN_TYPES[type_no], city, shop,
                                       "Demo scenario", at, "demo-" + secrets.token_hex(8))

    if name.startswith("5"):
        pay(when, amount - 200, "Topup Point A")
        pay(when + timedelta(minutes=2), amount - 100, "Topup Point B")
        when += timedelta(minutes=4)
    if name.startswith("6"):
        pay(when)
        when += timedelta(minutes=1)
    return pay(when)


def page(conn, actor):
    services.require_admin(actor)
    st.header("Demo Presentation Mode")
    st.success("Runs in a separate demo database. Your real records are never changed.")
    database.init(database.DEMO_DB).close()
    demo = database.connect(database.DEMO_DB)
    try:
        name = st.selectbox("Scenario", list(SCENARIOS))
        st.caption(SCENARIOS[name][5])
        if st.button("Run scenario", type="primary"):
            st.session_state["demo"] = (name, run(demo, name))
        with st.expander("Reset demo data"):
            sure = st.checkbox("Yes, delete and recreate the demo database")
            if st.button("Reset demo data", disabled=not sure):
                reset()
                st.session_state.pop("demo", None)
                st.session_state["flash"] = "Demo data reset."
                st.rerun()
        if "demo" in st.session_state:
            workflow(demo, *st.session_state["demo"])
    finally:
        demo.close()


def workflow(conn, name, txn_id):
    t = one(conn, "SELECT * FROM transactions WHERE txn_id=?", (txn_id,))
    if not t:
        return
    card = services.get_card(conn, t["card_id"])
    st.subheader("Step 1: Card selection")
    st.write(f"{card['card_id']} - {card['name']}, {card['city']}, {card['status']}")
    st.subheader("Step 2: Transaction simulation")
    st.write(f"{t['txn_type']} of {t['amount']:,.0f} at {t['merchant']}, {t['location']} on {t['txn_time']}")
    st.write(f"Result: **{t['status']}** ({t['status_reason']})")
    st.subheader("Step 3: Risk assessment")
    ui.explain_txn(t, "demo")
    st.subheader("Step 4: Alert generation")
    alerts = rows(conn, "SELECT type, priority, message FROM notifications WHERE txn_id=? AND audience='ADMIN'", (txn_id,))
    for a in alerts:
        st.warning(f"{a['type']} ({a['priority']}): {a['message']}")
    if not alerts:
        st.info("No alert was needed.")
    st.subheader("Step 5: Investigation")
    case = one(conn, "SELECT * FROM investigations WHERE txn_id=?", (txn_id,))
    if not case:
        st.info("No case was opened automatically.")
        if st.button("Open a case anyway"):
            services.open_case(conn, ADMIN, txn_id)
            st.rerun()
        return
    st.write(f"{case['case_id']}: {case['status']}")
    st.subheader("Step 6: Final decision")
    st.write(f"Current decision: **{case['decision'] or 'Not decided'}**")
    for col, decision in zip(st.columns(3), config.DECISIONS):
        if col.button(decision.title(), key=f"demo_{decision}"):
            if t["status"] == "PENDING REVIEW" and decision != config.DECISIONS[2]:
                services.review_transaction(conn, ADMIN, txn_id, decision == config.DECISIONS[0], "Demo")
            status = "UNDER INVESTIGATION" if decision == config.DECISIONS[2] else "RESOLVED"
            try:
                services.save_case(conn, ADMIN, case["case_id"], status, decision, {})
                st.rerun()
            except ValueError as e:
                st.error(str(e))
    st.subheader("Step 7: PDF report")
    st.download_button("Download demo investigation report",
                       reports.investigation_pdf(conn, ADMIN, case["case_id"]),
                       f"demo_{case['case_id']}.pdf", "application/pdf")
