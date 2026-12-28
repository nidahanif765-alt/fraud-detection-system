"""Pages used by both panels. Each takes (conn, actor); customers only see their own card."""

import streamlit as st

import config, engine, reports, services, ui
from database import rows, settings


def is_admin(actor):
    return actor["role"] == "admin"


def goto(page, **state):
    """Ask app.py to switch page on the next run."""
    st.session_state.update(state, goto=page)
    st.rerun()


def act(fn, *args, success="Done."):
    """Run an action and show a friendly message."""
    try:
        fn(*args)
    except (ValueError, PermissionError) as e:
        st.error(str(e))
    else:
        st.session_state["flash"] = success
        st.rerun()


def pick_card(conn, actor, key):
    if not is_admin(actor):
        return services.get_card(conn, actor["card_id"])
    cards = rows(conn, "SELECT * FROM cards ORDER BY card_id")
    return st.selectbox("Card", cards, format_func=lambda c: f"{c['card_id']} - {c['name']}", key=key)


def card_txns(conn, actor, card_id=None):
    if not is_admin(actor):
        card_id = actor["card_id"]
    sql = """SELECT t.*, i.decision, i.case_id FROM transactions t
             LEFT JOIN investigations i ON i.txn_id=t.txn_id"""
    if card_id:
        return rows(conn, sql + " WHERE t.card_id=? ORDER BY t.txn_time DESC", (card_id,))
    return rows(conn, sql + " ORDER BY t.txn_time DESC")


def pick_txn(conn, actor, key, only_flagged=False):
    txns = [t for t in card_txns(conn, actor) if not only_flagged or t["suspicious"] or t["duplicate"]]
    if not txns:
        st.info("No transactions to show.")
        return None
    ids = [t["txn_id"] for t in txns]
    wanted = st.session_state.get("focus_txn")
    if wanted not in ids and key == "why":  # start on a flagged payment if there is one
        wanted = next((t["txn_id"] for t in txns if t["suspicious"]), None)
    by_id = {t["txn_id"]: t for t in txns}
    choice = st.selectbox("Transaction", ids, index=ids.index(wanted) if wanted in ids else 0,
                          format_func=lambda i: ui.txn_label(by_id[i]), key=f"{key}_{wanted}")
    return by_id[choice]


# ---------- payment simulator ----------


def _pdf(actor, txn_id):
    """Created only when the download button is clicked."""
    import database
    conn = database.connect(st.session_state.get("db_name", database.MAIN_DB))
    try:
        return reports.receipt_pdf(conn, actor, txn_id)
    finally:
        conn.close()


# ---------- customer only ----------
def my_card(conn, actor):
    card = services.get_card(conn, actor["card_id"])
    cur = settings(conn)["currency"]
    st.header(f"Welcome, {card['name']}")
    if card["status"] == config.BLOCKED:
        st.error("Your card is temporarily blocked. Payments will be rejected.")
    ui.metrics([("Card ID", card["card_id"]), ("Status", card["status"]), ("City", card["city"]),
                (f"Remaining ({cur})", f"{card['remaining_balance']:,.0f}"),
                ("Spent today", f"{engine.day_total(conn, card['card_id'], config.now()):,.0f}"),
                ("Daily limit", f"{card['daily_limit']:,.0f}"), ("Registered", card["registered_on"]),
                ("Normal range", f"{card['normal_min']:,.0f}-{card['normal_max']:,.0f}")], 4)
    st.write("**Known merchants:** " + card["known_merchants"])
    alerts = rows(conn, """SELECT message FROM notifications WHERE audience='CUSTOMER' AND card_id=?
        AND is_read=0 AND priority!='Low' ORDER BY id DESC LIMIT 3""", (card["card_id"],))
    for n in alerts:
        st.warning(n["message"])
    st.subheader("My transactions and receipts")
    txns = card_txns(conn, actor)
    cols = ["txn_time", "txn_id", "amount", "merchant", "location", "txn_type", "status"]
    ui.table([{k: t[k] for k in cols} for t in txns], "mine")
    t = pick_txn(conn, actor, "receipt")
    if t:
        st.download_button("Download receipt (PDF)", lambda: _pdf(actor, t["txn_id"]),
                           f"receipt_{t['txn_id']}.pdf", "application/pdf")
