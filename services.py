"""Business actions. Every change is validated, atomic and written to the audit log."""
import json, re, secrets
from datetime import datetime, timedelta

import pandas as pd

import config, engine
from database import audit, hash_password, notify, one, rows, settings, set_setting, tx


def require_admin(actor):
    if not actor or actor.get("role") != "admin":
        raise PermissionError("Only an admin can do this.")


def require_card(actor, card_id):
    """Customers may only touch their own card."""
    if not actor or (actor["role"] != "admin" and actor.get("card_id") != card_id):
        raise PermissionError("You cannot access another customer's records.")


def get_card(conn, card_id):
    card = one(conn, "SELECT * FROM cards WHERE card_id=?", (card_id,))
    if not card:
        raise ValueError("Card not found.")
    return card


def get_txn(conn, txn_id):
    t = one(conn, "SELECT * FROM transactions WHERE txn_id=?", (txn_id,))
    if not t:
        raise ValueError("Transaction not found.")
    return t


# ---------- card numbers: only a hash and the last 4 digits are kept ----------
def clean_number(text):
    return re.sub(r"[ -]", "", text)


def luhn_ok(number):
    """Double every second digit from the right; the digit sum must divide by 10."""
    if not re.fullmatch(r"[0-9]{13,19}", number) or set(number) == {"0"}:
        return False
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def number_hash(number):
    return hash_password(number, "ab" * 16)[1]


def find_card_by_number(conn, number):
    return one(conn, """SELECT c.* FROM cards c JOIN card_numbers n ON n.card_id=c.card_id
        WHERE n.number_hash=?""", (number_hash(clean_number(number)),))


# ---------- cards ----------
def validate_card(d):
    if not re.fullmatch(r"[^\W\d_][\w .'-]{1,59}", d["name"].strip()):
        raise ValueError("Enter a valid cardholder name (2 to 60 characters, starting with a letter).")
    if re.search(r"\d{12,}", d["name"] + d["known_merchants"].replace(" ", "")):
        raise ValueError("Do not enter card or account numbers.")
    if d["city"] not in config.CITIES:
        raise ValueError("Choose a city from the list.")
    if not 0 <= d["normal_min"] <= d["avg_amount"] <= d["normal_max"] or d["normal_max"] <= 0:
        raise ValueError("Amounts must satisfy: minimum <= average <= maximum.")
    if d["normal_daily"] <= 0 or d["daily_limit"] <= 0 or d["total_balance"] <= 0:
        raise ValueError("Balance, daily spending and daily limit must be above zero.")


def register_card(conn, actor, d, username, password):
    require_admin(actor)
    validate_card(d)
    if not 0 <= d["remaining_balance"] <= d["total_balance"]:
        raise ValueError("Remaining balance must be between 0 and total balance.")
    username = username.strip().lower()
    number = clean_number(d.get("card_number", ""))
    if number and not luhn_ok(number):
        raise ValueError("Card number format is not valid. Use a test number.")
    if not re.fullmatch(r"[a-z0-9_]{3,20}", username) or len(password) < 6:
        raise ValueError("Username: 3-20 letters/digits. Password: at least 6 characters.")
    with tx(conn):
        if one(conn, "SELECT 1 x FROM users WHERE username=?", (username,)):
            raise ValueError("That username is already taken.")
        last = one(conn, "SELECT MAX(CAST(substr(card_id,6) AS INTEGER)) n FROM cards")["n"] or 1000
        card_id = f"DEMO-{last + 1}"
        conn.execute("INSERT INTO cards VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (card_id, d["name"].strip(), d["city"], d["total_balance"], d["remaining_balance"],
                      d["normal_min"], d["normal_max"], d["avg_amount"], d["normal_daily"],
                      d["daily_limit"], d["known_merchants"], config.fmt(config.now())[:10], config.ACTIVE))
        conn.execute("INSERT INTO users(username,salt,password_hash,role,card_id) VALUES(?,?,?,'customer',?)",
                     (username, *hash_password(password), card_id))
        if number:
            if find_card_by_number(conn, number):
                raise ValueError("This card number is already registered.")
            conn.execute("INSERT INTO card_numbers VALUES(?,?,?)", (card_id, number_hash(number), number[-4:]))
        audit(conn, actor["username"], "CARD REGISTRATION", card_id)
    return card_id


def update_card(conn, actor, card_id, d):
    require_admin(actor)
    validate_card(d)
    with tx(conn):
        old = get_card(conn, card_id)
        remaining = old["remaining_balance"] + d["total_balance"] - old["total_balance"]
        if remaining < 0:
            raise ValueError("Total balance cannot be lower than the amount already spent.")
        conn.execute("""UPDATE cards SET name=?,city=?,total_balance=?,remaining_balance=?,normal_min=?,
            normal_max=?,avg_amount=?,normal_daily=?,daily_limit=?,known_merchants=? WHERE card_id=?""",
                     (d["name"].strip(), d["city"], d["total_balance"], remaining, d["normal_min"],
                      d["normal_max"], d["avg_amount"], d["normal_daily"], d["daily_limit"],
                      d["known_merchants"], card_id))
        audit(conn, actor["username"], "CARD UPDATE", card_id)


def set_card_status(conn, actor, card_id, status, reason):
    require_admin(actor)
    if status not in (config.ACTIVE, config.BLOCKED):
        raise ValueError("Unknown status.")
    if not reason.strip():
        raise ValueError("Please enter a reason.")
    with tx(conn):
        if get_card(conn, card_id)["status"] == status:
            raise ValueError(f"Card is already {status}.")
        conn.execute("UPDATE cards SET status=? WHERE card_id=?", (status, card_id))
        conn.execute("INSERT INTO card_status_history(card_id,status,reason,username,changed_at) VALUES(?,?,?,?,?)",
                     (card_id, status, reason.strip(), actor["username"], config.fmt(config.now())))
        action = "CARD BLOCKING" if status == config.BLOCKED else "CARD UNBLOCKING"
        audit(conn, actor["username"], action, card_id, reason.strip())
        notify(conn, card_id, "Blocked Card", "High" if status == config.BLOCKED else "Low",
               f"Card {card_id} is now {status}.")


# ---------- payments ----------
def validate_payment(amount, txn_type, location, merchant, when):
    if not 0 < amount <= 100_000_000:
        raise ValueError("Amount must be above zero and realistic.")
    if txn_type not in config.TXN_TYPES or location not in config.CITIES:
        raise ValueError("Choose a valid type and location.")
    if not 2 <= len(merchant.strip()) <= 60 or re.search(r"\d{12,}", merchant.replace(" ", "")):
        raise ValueError("Enter a merchant name (2-60 characters, no account numbers).")
    if when > config.now() + timedelta(minutes=5):
        raise ValueError("Transaction time cannot be in the future.")


def preview(conn, actor, card_id, amount, txn_type, location, merchant, when):
    """'Assess Transaction': calculates only, writes nothing."""
    require_card(actor, card_id)
    validate_payment(amount, txn_type, location, merchant, when)
    return engine.assess(conn, get_card(conn, card_id), amount, txn_type, location,
                         merchant, when, settings(conn))


def _set_status(conn, txn_id, status, reason, user):
    conn.execute("UPDATE transactions SET status=?, status_reason=? WHERE txn_id=?", (status, reason, txn_id))
    conn.execute("INSERT INTO txn_status_history(txn_id,status,reason,username,changed_at) VALUES(?,?,?,?,?)",
                 (txn_id, status, reason, user, config.fmt(config.now())))


def _deduct(conn, card_id, amount):
    done = conn.execute("""UPDATE cards SET remaining_balance=ROUND(remaining_balance-?,2)
        WHERE card_id=? AND status='ACTIVE' AND remaining_balance>=?""", (amount, card_id, amount))
    if done.rowcount != 1:
        raise ValueError("Balance could not be deducted.")


def _open_case(conn, txn, user):
    existing = one(conn, "SELECT case_id FROM investigations WHERE txn_id=?", (txn["txn_id"],))
    if existing:
        return existing["case_id"]
    n = one(conn, "SELECT COUNT(*) n FROM investigations")["n"] + 1
    case_id = f"CASE-{n:04d}"
    conn.execute("INSERT INTO investigations VALUES(?,?,?,?,?,?,'OPEN',NULL,NULL)",
                 (case_id, txn["txn_id"], txn["card_id"], config.fmt(config.now()),
                  txn["risk_score"], txn["rules_json"]))
    conn.executemany("INSERT INTO investigation_answers VALUES(?,?,'Not answered')",
                     [(case_id, q) for q in config.QUESTIONS])
    audit(conn, user, "INVESTIGATION CREATION", case_id, f"For {txn['txn_id']}")
    notify(conn, txn["card_id"], "Investigation Update", "Medium",
           f"Investigation {case_id} opened for {txn['txn_id']}.", txn["txn_id"], case_id)
    return case_id


def submit_payment(conn, actor, card_id, amount, txn_type, location, merchant, product, when, token):
    """'Confirm' / 'Pay Now'. The unique token makes a repeated click or rerun harmless."""
    require_card(actor, card_id)
    validate_payment(amount, txn_type, location, merchant, when)
    amount, user = round(float(amount), 2), actor["username"]
    with tx(conn):
        old = one(conn, "SELECT txn_id FROM transactions WHERE request_token=?", (token,))
        if old:
            return old["txn_id"]
        s = settings(conn)
        card = get_card(conn, card_id)
        r = engine.assess(conn, card, amount, txn_type, location, merchant, when, s)
        if r["financial"]:
            status, reason = "REJECTED", ", ".join(r["financial"])
        elif r["suspicious"]:
            status, reason = "PENDING REVIEW", f"{r['level']}: waiting for admin review"
        elif r["duplicate"] and s["hold_duplicates"]:
            status, reason = "PENDING REVIEW", "Possible duplicate: waiting for admin review"
        else:
            status, reason = "APPROVED", "Passed all checks"
        txn_id = "TXN-" + secrets.token_hex(5).upper()
        conn.execute("""INSERT INTO transactions(txn_id,card_id,amount,txn_type,location,merchant,product,
            txn_time,created_at,risk_score,risk_level,rules_json,suspicious,duplicate,limit_violation,
            status,status_reason,request_token) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (txn_id, card_id, amount, txn_type, location, merchant.strip(), product.strip(),
                      config.fmt(when), config.fmt(config.now()), r["score"], r["level"],
                      json.dumps({"checks": r["checks"], "missing": r["missing"]}),
                      int(r["suspicious"]), int(r["duplicate"]),
                      int("DAILY LIMIT EXCEEDED" in r["financial"]), status, reason, token))
        if status == "APPROVED":
            _deduct(conn, card_id, amount)
        _set_status(conn, txn_id, status, reason, user)
        audit(conn, user, "PAYMENT SIMULATION", txn_id, f"{card_id} {amount:,.2f}")
        if status == "APPROVED":
            audit(conn, user, "TRANSACTION APPROVAL", txn_id, "Automatic")
        elif status == "REJECTED":
            audit(conn, user, "TRANSACTION REJECTION", txn_id, reason)

        case_id = None
        if status == "PENDING REVIEW" and s["auto_open_case"]:
            case_id = _open_case(conn, get_txn(conn, txn_id), user)
        hit = ", ".join(c["rule"] for c in r["checks"] if c["triggered"]) or "none"
        if r["suspicious"] and (s["alert_min_level"] == "MEDIUM" or r["level"] == "HIGH RISK"):
            high = r["level"] == "HIGH RISK"
            notify(conn, card_id, "High-Risk Transaction" if high else "Suspicious Activity",
                   "High" if high else "Medium",
                   f"UNUSUAL TRANSACTION DETECTED: {txn_id}, score {r['score']}. Rules: {hit}. "
                   "Investigation is recommended; this is not confirmed fraud.", txn_id, case_id)
        if r["duplicate"] and s["alert_duplicates"]:
            notify(conn, card_id, "Duplicate Warning", "Medium", f"{txn_id} looks like a repeat payment.",
                   txn_id, case_id)
        if s["alert_limits"] and set(r["financial"]) - {"CARD BLOCKED"}:
            notify(conn, card_id, "Spending Limit", "Medium", f"{txn_id} rejected: {reason}.", txn_id)
        if "CARD BLOCKED" in r["financial"]:
            notify(conn, card_id, "Blocked Card", "High", f"Payment {txn_id} rejected: card is blocked.", txn_id)
    return txn_id


def review_transaction(conn, actor, txn_id, approve, note=""):
    """Approve/reject a held payment. This is separate from the final fraud decision."""
    require_admin(actor)
    user = actor["username"]
    with tx(conn):
        t = get_txn(conn, txn_id)
        if t["status"] != "PENDING REVIEW":
            raise ValueError("This transaction is no longer pending.")
        if approve:
            card = get_card(conn, t["card_id"])
            case = one(conn, "SELECT decision FROM investigations WHERE txn_id=?", (txn_id,))
            if case and (case["decision"] or "").startswith("POTENTIAL"):
                raise ValueError("The case says potential fraud; reject this payment.")
            if card["status"] == config.BLOCKED:
                raise ValueError("Card is blocked, so the payment cannot be approved.")
            if t["amount"] > card["remaining_balance"]:
                raise ValueError("Insufficient balance.")
            if engine.day_total(conn, t["card_id"], config.parse(t["txn_time"])) + t["amount"] > card["daily_limit"]:
                raise ValueError("Approval would exceed the daily limit.")
            _deduct(conn, t["card_id"], t["amount"])
        status = "APPROVED" if approve else "REJECTED"
        _set_status(conn, txn_id, status, note.strip() or f"{status.title()} by admin", user)
        audit(conn, user, "TRANSACTION APPROVAL" if approve else "TRANSACTION REJECTION", txn_id, note)
        notify(conn, t["card_id"], "Investigation Update", "Low", f"{txn_id} was {status.lower()}.", txn_id)


# ---------- investigations ----------
def open_case(conn, actor, txn_id):
    require_admin(actor)
    with tx(conn):
        return _open_case(conn, get_txn(conn, txn_id), actor["username"])


def save_case(conn, actor, case_id, status, decision, answers):
    require_admin(actor)
    if status not in config.CASE_STATUSES or decision not in [None, *config.DECISIONS]:
        raise ValueError("Invalid status or decision.")
    with tx(conn):
        case = one(conn, "SELECT * FROM investigations WHERE case_id=?", (case_id,))
        if status == "RESOLVED":
            if decision not in config.DECISIONS[:2]:
                raise ValueError("To resolve, choose VERIFIED GENUINE or POTENTIAL FRAUD.")
            if get_txn(conn, case["txn_id"])["status"] == "PENDING REVIEW":
                raise ValueError("First approve or reject the pending transaction.")
        for q, a in answers.items():
            if q in config.QUESTIONS and a in config.ANSWER_CHOICES:
                conn.execute("UPDATE investigation_answers SET answer=? WHERE case_id=? AND question=?",
                             (a, case_id, q))
        resolved = config.fmt(config.now()) if status == "RESOLVED" else None
        conn.execute("UPDATE investigations SET status=?, decision=?, resolved_at=? WHERE case_id=?",
                     (status, decision, resolved, case_id))
        audit(conn, actor["username"], "INVESTIGATION DECISION UPDATE", case_id, f"{status} / {decision}")
        if (status, decision) != (case["status"], case["decision"]):
            notify(conn, case["card_id"], "Investigation Update", "Medium",
                   f"{case_id}: {status}" + (f", {decision}" if decision else ""), case["txn_id"], case_id)


def add_evidence(conn, actor, case_id, kind, content, file_name=None, file_data=None):
    require_admin(actor)
    if not content.strip() and not file_data:
        raise ValueError("Write something or attach a file.")
    if file_data and len(file_data) > 2_000_000:
        raise ValueError("Attachment must be smaller than 2 MB.")
    with tx(conn):
        conn.execute("""INSERT INTO case_evidence(case_id,kind,content,file_name,file_data,username,created_at)
            VALUES(?,?,?,?,?,?,?)""", (case_id, kind, content.strip() or file_name, file_name,
                                       file_data, actor["username"], config.fmt(config.now())))
        conn.execute("UPDATE investigations SET status='UNDER INVESTIGATION' WHERE case_id=? AND status='OPEN'",
                     (case_id,))
        audit(conn, actor["username"], f"CASE {kind} ADDED", case_id)


# ---------- customer reports ----------
def submit_report(conn, actor, card_id, txn_id, kind, explanation):
    require_card(actor, card_id)
    if not 5 <= len(explanation.strip()) <= 500:
        raise ValueError("Write a short explanation (5 to 500 characters).")
    if re.search(r"\d{12,}", explanation.replace(" ", "")):
        raise ValueError("Never type card numbers or other secrets.")
    with tx(conn):
        if txn_id:
            if get_txn(conn, txn_id)["card_id"] != card_id:
                raise PermissionError("That transaction is not on your card.")
            if one(conn, "SELECT 1 x FROM customer_reports WHERE txn_id=? AND status!='CLOSED'", (txn_id,)):
                raise ValueError("An open report already exists for this transaction.")
        cur = conn.execute("""INSERT INTO customer_reports(card_id,txn_id,kind,explanation,status,created_at)
            VALUES(?,?,?,?,'SUBMITTED',?)""", (card_id, txn_id, kind, explanation.strip(), config.fmt(config.now())))
        audit(conn, actor["username"], "CUSTOMER FEEDBACK", str(cur.lastrowid))
        notify(conn, card_id, "Customer Feedback", "Medium",
               f"Report #{cur.lastrowid} ({kind}) submitted.", txn_id)


def update_report(conn, actor, report_id, status, note, txn_id):
    require_admin(actor)
    if status not in config.REPORT_STATUSES:
        raise ValueError("Invalid status.")
    with tx(conn):
        rep = one(conn, "SELECT * FROM customer_reports WHERE report_id=?", (report_id,))
        if txn_id and get_txn(conn, txn_id)["card_id"] != rep["card_id"]:
            raise ValueError("Transaction belongs to a different card.")
        conn.execute("UPDATE customer_reports SET status=?, admin_note=?, txn_id=? WHERE report_id=?",
                     (status, note.strip(), txn_id, report_id))
        audit(conn, actor["username"], "CUSTOMER REPORT UPDATE", str(report_id), status)
        notify(conn, rep["card_id"], "Customer Feedback", "Low", f"Report #{report_id} is {status}.",
               txn_id, audiences=("CUSTOMER",))


# ---------- settings ----------
def save_settings(conn, actor, new):
    require_admin(actor)
    s = {**settings(conn), **new}
    if not 0 < s["medium_threshold"] < s["high_threshold"] <= 100:
        raise ValueError("Thresholds must satisfy 0 < medium < high <= 100.")
    for code, (label, _) in config.RULES.items():
        if not 0 <= s[f"weight_{code}"] < s["medium_threshold"]:
            raise ValueError(f"'{label}' points must be below the medium threshold, "
                             "so one factor alone can never flag a payment.")
    if s["velocity_count"] < 2 or s["velocity_minutes"] < 1 or s["duplicate_minutes"] < 1:
        raise ValueError("Count must be at least 2 and minute windows at least 1.")
    if not 0 <= s["night_start"] < s["night_end"] <= 23 or s["avg_multiplier"] <= 1:
        raise ValueError("Check night hours (start < end) and multiplier (above 1).")
    with tx(conn):
        for k, v in new.items():
            set_setting(conn, k, v)
        audit(conn, actor["username"], "SYSTEM SETTING CHANGE", "", ", ".join(sorted(new))[:200])


def set_daily_limit(conn, actor, card_id, limit):
    require_admin(actor)
    if limit <= 0:
        raise ValueError("Limit must be above zero.")
    with tx(conn):
        conn.execute("UPDATE cards SET daily_limit=? WHERE card_id=?", (limit, card_id))
        audit(conn, actor["username"], "CARD UPDATE", card_id, f"Daily limit {limit:,.0f}")


# ---------- CSV ----------
CSV_COLUMNS = ["transaction_id", "card_id", "amount", "transaction_type", "merchant",
               "location", "product", "date", "time"]


def sample_csv():
    base = config.now() - timedelta(days=90)
    data = [[f"HIST-{i:03d}", f"DEMO-100{(i % 5) + 1}", 500 + i * 135, config.TXN_TYPES[i % 4],
             "Imtiaz Store", "Karachi", "Groceries", f"{base + timedelta(days=i):%Y-%m-%d}", "14:30"]
            for i in range(1, 11)]
    return pd.DataFrame(data, columns=CSV_COLUMNS).to_csv(index=False)


def validate_csv(conn, df):
    """Returns (good_rows, errors). Nothing is written here."""
    df = df.rename(columns=lambda c: str(c).strip().lower())
    absent = [c for c in CSV_COLUMNS if c not in df.columns]
    if absent:
        return [], [{"row": "-", "error": "Missing columns: " + ", ".join(absent)}]
    if len(df) > 5000:
        return [], [{"row": "-", "error": "Maximum 5000 rows per file."}]
    cards = {r["card_id"] for r in rows(conn, "SELECT card_id FROM cards")}
    seen_ids, seen_rows, good, errors = set(), set(), [], []
    for number, raw in enumerate(df.fillna("").astype(str).to_dict("records"), start=2):
        r = {k: raw[k].strip() for k in CSV_COLUMNS}
        problems = [f"missing {k}" for k in CSV_COLUMNS if k != "product" and not r[k]]
        if not problems:
            if r["card_id"] not in cards:
                problems.append("unknown card ID")
            try:
                r["amount"] = float(r["amount"])
                if not 0 < r["amount"] <= 100_000_000:
                    problems.append("amount out of range")
            except ValueError:
                problems.append("invalid amount")
            try:
                when = datetime.strptime(f"{r['date']} {r['time'][:5]}", "%Y-%m-%d %H:%M")
                r["txn_time"] = config.fmt(when)
                if when > config.now():
                    problems.append("date is in the future")
            except ValueError:
                problems.append("date must be YYYY-MM-DD and time HH:MM")
            if r["transaction_type"] not in config.TXN_TYPES:
                problems.append("unknown transaction type")
            if r["location"] not in config.CITIES:
                problems.append("unknown location")
        if not problems:
            key = (r["card_id"], r["amount"], r["transaction_type"], r["merchant"].lower(), r["txn_time"])
            exists = one(conn, """SELECT 1 x FROM transactions WHERE txn_id=? OR (card_id=? AND amount=?
                AND txn_type=? AND lower(merchant)=? AND txn_time=?)""", (r["transaction_id"], *key))
            if exists or r["transaction_id"] in seen_ids or key in seen_rows:
                problems.append("duplicate record")
            else:
                seen_ids.add(r["transaction_id"])
                seen_rows.add(key)
        if problems:
            errors.append({"row": number, "error": "; ".join(problems)})
        else:
            good.append(r)
    return good, errors


def import_csv(conn, actor, df):
    require_admin(actor)
    with tx(conn):
        good, errors = validate_csv(conn, df)
        for r in good:
            conn.execute("""INSERT INTO transactions(txn_id,card_id,amount,txn_type,location,merchant,product,
                txn_time,created_at,status,status_reason,source)
                VALUES(?,?,?,?,?,?,?,?,?,'IMPORTED','Historical import, not verified','IMPORTED')""",
                         (r["transaction_id"], r["card_id"], r["amount"], r["transaction_type"], r["location"],
                          r["merchant"], r["product"], r["txn_time"], config.fmt(config.now())))
        summary = f"{len(good)} imported, {len(errors)} rejected"
        set_setting(conn, "last_import", f"{config.fmt(config.now())}: {summary}")
        audit(conn, actor["username"], "CSV IMPORT", "", summary)
    return good, errors


def safe_csv(df):
    """Stop spreadsheet programs from running text that looks like a formula."""
    clean = df.copy()
    for col in clean.columns:
        clean[col] = clean[col].map(
            lambda v: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t")) else v)
    return clean.to_csv(index=False)
