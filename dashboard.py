"""Dashboard screen."""
import pandas as pd
import plotly.express as px
import streamlit as st

import config, ui
from database import rows, settings
from views import card_txns


def _frames(conn, actor):
    txns = pd.DataFrame(card_txns(conn, actor))
    cases = pd.DataFrame(rows(conn, "SELECT * FROM investigations"))
    cards = pd.DataFrame(rows(conn, "SELECT card_id, name, status FROM cards"))
    if not txns.empty:
        txns["day"] = txns["txn_time"].str[:10]
        txns["month"] = txns["txn_time"].str[:7]
        txns["risk_level"] = txns["risk_level"].fillna("NOT ASSESSED")
        verified = txns["decision"] == config.DECISIONS[0]
        fraud = txns["decision"] == config.DECISIONS[1]
        txns["class"] = "Other (rejected / pending / imported)"
        txns.loc[(txns["status"] == "APPROVED") & ((txns["suspicious"] == 0) | verified), "class"] = "Genuine"
        txns.loc[(txns["suspicious"] == 1) & ~verified, "class"] = "Suspicious"
        txns.loc[fraud, "class"] = "Potential Fraud"
    return txns, cases, cards


def dashboard(conn, actor):
    st.header("Dashboard")
    txns, cases, cards = _frames(conn, actor)
    cur = settings(conn)["currency"]
    count = lambda c: int((txns["class"] == c).sum()) if len(txns) else 0
    resolved = int((cases["status"] == "RESOLVED").sum()) if len(cases) else 0
    ui.metrics([("Registered Cards", len(cards)), ("Total Transactions", len(txns)),
                ("Genuine Transactions", count("Genuine")),
                ("Suspicious Transactions", count("Suspicious") + count("Potential Fraud")),
                ("Potential Fraud Cases", count("Potential Fraud")),
                ("Pending Investigations", len(cases) - resolved), ("Resolved Investigations", resolved),
                ("Blocked Cards", int((cards["status"] == config.BLOCKED).sum()) if len(cards) else 0),
                ("Active Cards", int((cards["status"] == config.ACTIVE).sum()) if len(cards) else 0),
                (f"Approved Amount ({cur})",
                 f"{txns[txns['status'] == 'APPROVED']['amount'].sum():,.0f}" if len(txns) else 0)])
    st.caption("Genuine = approved and not flagged (or verified genuine). Suspicious includes potential fraud. "
               "The amount counts approved simulated payments only.")
    if txns.empty:
        st.info("No transactions yet. Use the Payment Simulator.")
        return
    st.subheader("Recent transactions")
    ui.table(txns[["txn_time", "txn_id", "card_id", "amount", "merchant", "location", "risk_level", "status"]]
             .head(50), "recent")
    a, b = st.columns(2)
    with a:
        ui.chart(px.histogram(txns, x="day", color="txn_type", title="Transaction activity"), "d_activity")
        ui.bar(txns.groupby("day", as_index=False)["amount"].sum().tail(30), "day", "amount",
               "Daily amount trend (last 30 active days)", "d_daily")
        ui.bar(txns.groupby("card_id", as_index=False)["amount"].sum(), "card_id", "amount",
               "Card-wise amounts", "d_card")
        ui.chart(px.box(txns, x="class", y="amount", title="Normal vs unusual amounts", log_y=True), "d_box")
    with b:
        ui.chart(px.pie(txns, names="risk_level", title="Risk distribution", color="risk_level",
                        color_discrete_map=ui.COLORS, hole=.5), "d_risk")
        ui.bar(txns.groupby("month", as_index=False)["amount"].sum(), "month", "amount",
               "Monthly amount trend", "d_month")
        ui.bar(txns["merchant"].value_counts().head(10).reset_index(), "merchant", "count",
               "Merchant activity (top 10)", "d_merchant")
        ui.bar(txns["location"].value_counts().reset_index(), "location", "count", "Location activity", "d_loc")
    st.subheader("Investigation performance")
    ui.metrics([("Total cases", len(cases)), ("Resolved", resolved),
                ("Resolution rate", f"{resolved / len(cases):.0%}" if len(cases) else "-")], 3)
