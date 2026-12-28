"""Investigation case screen."""
import streamlit as st

import config, reports, services, ui
from database import rows
from views import act


def investigations(conn, actor):
    st.header("Investigation Case Management")
    with st.expander("Open a new case"):
        free = rows(conn, """SELECT * FROM transactions WHERE txn_id NOT IN (SELECT txn_id FROM investigations)
            ORDER BY suspicious DESC, txn_time DESC""")
        if free:
            t = st.selectbox("Transaction without a case", free, format_func=ui.txn_label)
            if st.button("Open investigation"):
                st.session_state["focus_case"] = services.open_case(conn, actor, t["txn_id"])
                st.rerun()
    cases = rows(conn, "SELECT * FROM investigations ORDER BY case_id DESC")
    if not cases:
        st.info("No cases yet.")
        return
    ui.table([{k: c[k] for k in ("case_id", "txn_id", "card_id", "opened_at", "risk_score", "status", "decision")}
              for c in cases], "cases")
    ids = [c["case_id"] for c in cases]
    focus = st.session_state.get("focus_case")
    cid = st.selectbox("Case", ids, index=ids.index(focus) if focus in ids else 0, key=f"case_pick_{focus}")
    case = next(c for c in cases if c["case_id"] == cid)
    t = services.get_txn(conn, case["txn_id"])
    ui.metrics([("Case", cid), ("Transaction", t["txn_id"]), ("Card", t["card_id"]), ("Amount", f"{t['amount']:,.0f}"),
                ("Merchant", t["merchant"]), ("Location", t["location"]), ("Risk score", case["risk_score"]),
                ("Payment status", t["status"])], 4)
    if t["status"] == "PENDING REVIEW":
        st.warning("The payment is still held. Approve or reject it before resolving the case.")
        a, b = st.columns(2)
        if a.button("Approve payment"):
            act(services.review_transaction, conn, actor, t["txn_id"], True, f"Reviewed in {cid}")
        if b.button("Reject payment"):
            act(services.review_transaction, conn, actor, t["txn_id"], False, f"Reviewed in {cid}")
    with st.expander("Why was it flagged?"):
        ui.explain_txn(t, "case")
    reports_ = rows(conn, "SELECT * FROM customer_reports WHERE txn_id=?", (t["txn_id"],))
    for r in reports_:
        st.info(f"Customer report #{r['report_id']} ({r['status']}): {r['explanation']}")

    saved = {r["question"]: r["answer"] for r in
             rows(conn, "SELECT * FROM investigation_answers WHERE case_id=?", (cid,))}
    with st.form(f"case_form_{cid}"):
        st.markdown("**Questions** (answers are supporting evidence, not proof)")
        answers = {q: st.selectbox(q, config.ANSWER_CHOICES, config.ANSWER_CHOICES.index(saved[q]), key=f"{cid}{q}")
                   for q in config.QUESTIONS}
        status = st.selectbox("Case status", config.CASE_STATUSES, config.CASE_STATUSES.index(case["status"]))
        options = [None, *config.DECISIONS]
        decision = st.selectbox("Final decision", options, options.index(case["decision"]),
                                format_func=lambda d: d or "Not decided")
        if st.form_submit_button("Save case", type="primary"):
            act(services.save_case, conn, actor, cid, status, decision, answers, success="Case saved.")

    with st.form(f"evidence_{cid}", clear_on_submit=True):
        kind = st.radio("Add", ["NOTE", "EVIDENCE"], horizontal=True)
        text = st.text_area("Text")
        upload = st.file_uploader("Attachment (optional, max 2 MB)", type=["png", "jpg", "pdf", "txt", "csv"])
        if st.form_submit_button("Add to case"):
            act(services.add_evidence, conn, actor, cid, kind, text, upload and upload.name,
                upload and upload.getvalue(), success="Added.")
    for item in rows(conn, "SELECT * FROM case_evidence WHERE case_id=? ORDER BY id", (cid,)):
        st.markdown(f"**{item['kind']}** by {item['username']} ({item['created_at']})")
        st.text(item["content"])
        if item["file_data"]:
            st.download_button(f"Download {item['file_name']}", item["file_data"], item["file_name"],
                               key=f"file{item['id']}")
    if st.button("Prepare investigation report"):
        st.session_state["report"] = (cid, reports.investigation_pdf(conn, actor, cid))
    ready = st.session_state.get("report")
    if ready and ready[0] == cid:
        st.download_button("Download investigation report (PDF)", ready[1], f"{cid}.pdf", "application/pdf")
        st.caption("Press Prepare again after changing the case.")
