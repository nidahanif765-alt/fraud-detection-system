"""PDF receipt and investigation report (ReportLab)."""
import io, json
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import config, services
from database import audit, one, rows, settings, tx

STYLES = getSampleStyleSheet()
NAVY = colors.HexColor("#12355B")


def _p(text, style="BodyText"):
    return Paragraph(escape(str(text)), STYLES[style])


def _table(data, widths, header=False):
    t = Table([[_p(c) for c in row] for row in data], colWidths=widths, repeatRows=1 if header else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C9D3DD")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("BACKGROUND", (0, 0), (-1, 0) if header else (0, -1), colors.HexColor("#E8EFF6"))]
    t.setStyle(TableStyle(style))
    return t


def _build(story):
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40).build(
        [_p(config.TITLE, "Title"), *story, Spacer(1, 16),
         _p("Academic simulation only. No real payment was processed.", "Italic")])
    return buf.getvalue()


def receipt_pdf(conn, actor, txn_id):
    t = services.get_txn(conn, txn_id)
    services.require_card(actor, t["card_id"])
    cur = settings(conn)["currency"]
    data = [["Transaction ID", t["txn_id"]], ["Card ID", t["card_id"]],
            ["Amount", f"{cur} {t['amount']:,.2f}"], ["Type", t["txn_type"]], ["Merchant", t["merchant"]],
            ["Location", t["location"]], ["Product / Service", t["product"] or "-"],
            ["Date and Time", t["txn_time"]], ["Status", t["status"]], ["Record Source", t["source"]]]
    with tx(conn):
        audit(conn, actor["username"], "REPORT GENERATION", txn_id, "Receipt")
    return _build([_p("Transaction Receipt", "Heading2"), _table(data, [140, 370])])


def investigation_pdf(conn, actor, case_id):
    services.require_admin(actor)
    case = one(conn, "SELECT * FROM investigations WHERE case_id=?", (case_id,))
    t = services.get_txn(conn, case["txn_id"])
    card = services.get_card(conn, case["card_id"])
    checks = json.loads(case["rules_json"] or "{}").get("checks", [])
    answers = rows(conn, "SELECT question, answer FROM investigation_answers WHERE case_id=?", (case_id,))
    items = rows(conn, "SELECT * FROM case_evidence WHERE case_id=? ORDER BY id", (case_id,))
    feedback = rows(conn, "SELECT * FROM customer_reports WHERE txn_id=?", (t["txn_id"],))
    cur = settings(conn)["currency"]

    def section(title, data, widths, header=False, empty="None recorded."):
        return [Spacer(1, 8), _p(title, "Heading2"),
                _table(data, widths, header) if len(data) > int(header) else _p(empty)]

    story = [_p("Investigation Report", "Heading2"), _table([
        ["Case ID", case_id], ["Case Status", case["status"]], ["Final Decision", case["decision"] or "Not decided"],
        ["Opened", case["opened_at"]], ["Report Generated", config.fmt(config.now())]], [140, 370])]
    story += section("Cardholder", [["Name", card["name"]], ["Card ID", card["card_id"]],
                                    ["City", card["city"]], ["Card Status", card["status"]]], [140, 370])
    story += section("Transaction", [["Transaction ID", t["txn_id"]], ["Amount", f"{cur} {t['amount']:,.2f}"],
                                     ["Type", t["txn_type"]], ["Merchant", t["merchant"]],
                                     ["Location", t["location"]], ["Date and Time", t["txn_time"]],
                                     ["Status", t["status"]], ["Risk Score", f"{case['risk_score']} / 100 (heuristic)"],
                                     ["Risk Level", t["risk_level"] or "Not assessed"]], [140, 370])
    story += section("Triggered Rules", [["Rule", "Points", "Evidence"]] +
                     [[c["rule"], c["points"], c["evidence"]] for c in checks if c["triggered"]],
                     [140, 45, 325], True)
    story += section("Investigation Questions", [["Question", "Answer"]] +
                     [[a["question"], a["answer"]] for a in answers], [400, 110], True)
    story += section("Supporting Evidence and Notes", [["Type", "Content", "By / Date"]] +
                     [[i["kind"], i["content"] + (f" (file: {i['file_name']})" if i["file_name"] else ""),
                       f"{i['username']} {i['created_at']}"] for i in items], [70, 320, 120], True)
    story += section("Customer Feedback", [["Type", "Explanation", "Status"]] +
                     [[f["kind"], f["explanation"], f["status"]] for f in feedback], [110, 300, 100], True)
    with tx(conn):
        audit(conn, actor["username"], "REPORT GENERATION", case_id, "Investigation report")
    return _build(story)
