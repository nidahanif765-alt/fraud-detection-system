"""Why Flagged screen: explanation and comparison."""
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import config, engine, services, ui
from views import pick_txn


def flagged(conn, actor):
    st.header("Risk Explanation and Comparison")
    t = pick_txn(conn, actor, "why")
    if not t:
        return
    card = services.get_card(conn, t["card_id"])
    when = config.parse(t["txn_time"])
    past = [p for p in engine.history(conn, card["card_id"], when) if p["txn_id"] != t["txn_id"]
            and p["txn_time"] < t["txn_time"]]
    known = set(engine.known_list(card)) | {p["merchant"].lower() for p in past}
    places = {card["city"]} | {p["location"] for p in past}
    hours = sorted(config.parse(p["txn_time"]).hour for p in past)
    usual_time = any(abs(h - when.hour) <= 1 for h in hours)
    st.subheader("Normal vs this transaction")
    ui.metrics([("Normal range", f"{card['normal_min']:,.0f} - {card['normal_max']:,.0f}"),
                ("This amount", f"{t['amount']:,.0f}"), ("Average spending", f"{card['avg_amount']:,.0f}"),
                ("Merchant", "Known" if t["merchant"].lower() in known else "Unknown"),
                ("Location", "Normal" if t["location"] in places else "Unusual"),
                ("Time", "Normal" if usual_time else "Unusual"),
                ("Earlier payments", len(past)),
                ("Largest earlier", f"{max((p['amount'] for p in past), default=0):,.0f}")], 4)
    fig = go.Figure(go.Bar(x=["Normal min", "Average", "Normal max", "This transaction"],
                           y=[card["normal_min"], card["avg_amount"], card["normal_max"], t["amount"]],
                           marker_color=["#8AA9C4", "#1F6FB2", "#12355B", ui.COLORS.get(t["risk_level"], "#777")]))
    fig.update_layout(title="Amount comparison")
    ui.chart(fig, "cmp_bar")
    if past:
        last = pd.DataFrame(past).sort_values("txn_time").tail(20)
        fig = px.line(last, x="txn_time", y="amount", markers=True, title="Previous behaviour vs this payment")
        fig.add_scatter(x=[t["txn_time"]], y=[t["amount"]], mode="markers", name="This transaction",
                        marker=dict(size=15, color="#C0392B", symbol="star"))
        ui.chart(fig, "cmp_line")
    ui.explain_txn(t, "flagged")
