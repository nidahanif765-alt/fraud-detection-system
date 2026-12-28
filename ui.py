"""Small display helpers and styling."""
import html, json

import pandas as pd
import plotly.express as px
import streamlit as st

import config

COLORS = {"LOW RISK": "#2E7D5B", "MEDIUM RISK": "#D98E04", "HIGH RISK": "#C0392B"}
CSS = """<style>
.card{border:1px solid rgba(128,128,128,.25);border-left:5px solid #1F6FB2;border-radius:10px;
      padding:10px 14px;margin-bottom:10px}
.card .l{font-size:.78rem;opacity:.7}.card .v{font-size:1.35rem;font-weight:700}
.banner{background:linear-gradient(90deg,#12355B,#1F6FB2);color:#fff;padding:14px 20px;border-radius:12px;
        font-size:1.25rem;font-weight:700;margin-bottom:14px}
.alert{border:2px solid #C0392B;border-radius:10px;padding:12px 16px;background:rgba(192,57,43,.09)}
</style>"""


def style():
    st.markdown(CSS, unsafe_allow_html=True)


def banner(subtitle):
    st.markdown(f"<div class='banner'>{config.TITLE}<div style='font-size:.85rem;font-weight:400'>"
                f"{html.escape(subtitle)}</div></div>", unsafe_allow_html=True)


def metrics(items, per_row=5):
    for start in range(0, len(items), per_row):
        for col, (label, value) in zip(st.columns(per_row), items[start:start + per_row]):
            col.markdown(f"<div class='card'><div class='l'>{label}</div><div class='v'>{value}</div></div>",
                         unsafe_allow_html=True)


def table(data, key, search=True, empty="No records found."):
    """Searchable table."""
    df = pd.DataFrame(data)
    if df.empty:
        st.info(empty)
        return df
    if search:
        q = st.text_input("Search", key=f"search_{key}", placeholder="Type to filter rows")
        if q:
            df = df[df.astype(str).apply(lambda r: q.lower() in " ".join(r).lower(), axis=1)]
    st.dataframe(df, width="stretch", hide_index=True, key=f"table_{key}")
    return df


def chart(fig, key):
    fig.update_layout(margin=dict(l=10, r=10, t=50, b=10), height=340)
    st.plotly_chart(fig, width="stretch", key=key)


def bar(df, x, y, title, key, **kw):
    chart(px.bar(df, x=x, y=y, title=title, **kw), key)


def pie(df, names, values, title, key, **kw):
    chart(px.pie(df, names=names, values=values, title=title, hole=.5, **kw), key)


def txn_label(t):
    return f"{t['txn_id']} | {t['card_id']} | {t['amount']:,.0f} | {t['merchant']} | {t['status']}"


def alert(txn_id, score, level, checks):
    reasons = "".join(f"<li><b>{html.escape(c['rule'])}</b>: {html.escape(c['evidence'])}</li>"
                      for c in checks if c["triggered"])
    priority = {"HIGH RISK": "High", "MEDIUM RISK": "Medium"}.get(level, "Low")
    st.markdown(f"<div class='alert'><b>UNUSUAL TRANSACTION DETECTED</b> ({priority} Priority)<br>"
                f"Transaction: {html.escape(txn_id)} &nbsp; Risk score: {score}/100 ({level})<ul>{reasons}</ul>"
                "This activity differs from the usual pattern. Further investigation is recommended. "
                "It is not confirmed fraud.</div>", unsafe_allow_html=True)


def explanation(score, level, checks, missing, key):
    """WHY WAS THIS TRANSACTION FLAGGED?"""
    st.subheader("Why was this transaction flagged?")
    st.markdown(f"**Score {score}/100, {level}.** The score is the sum of the points below "
                "(capped at 100). It is a heuristic, not a probability of fraud.")
    st.progress(min(score, 100) / 100)
    hit = [c for c in checks if c["triggered"]]
    if hit:
        fig = px.bar(pd.DataFrame(hit), x="points", y="rule", orientation="h", title="Points added by each rule",
                     color_discrete_sequence=[COLORS.get(level, "#1F6FB2")])
        chart(fig, f"why_{key}")
    left, right = st.columns(2)
    left.markdown("**Unusual (rules triggered)**")
    for c in hit:
        left.markdown(f"- {c['rule']} (+{c['points']}): {c['evidence']}")
    if not hit:
        left.write("Nothing unusual.")
    right.markdown("**Matched normal behaviour**")
    for c in checks:
        if not c["triggered"]:
            right.markdown(f"- {c['rule']}: {c['evidence']}")
    st.markdown("**Additional information needed**")
    for m in missing or ["Nothing more is needed."]:
        st.markdown(f"- {m}")


def explain_txn(t, key):
    if t["risk_score"] is None:
        st.info("Imported historical record: it was not risk-assessed.")
        return
    data = json.loads(t["rules_json"])
    explanation(t["risk_score"], t["risk_level"], data["checks"], data["missing"], key)
