"""Five demo cards with about 70 days of history. Runs only once, on an empty database."""
import random
from datetime import timedelta

import config, services
from database import hash_password, one, set_setting, tx

# id, name, user, city, balance, min, max, avg, daily, limit, merchants, hours, types, product
CARDS = [
    ("DEMO-1001", "Ali Raza", "ali", "Karachi", 400000, 500, 8000, 2800, 5000, 25000,
     ["Imtiaz Store", "PSO Fuel", "Daraz", "KFC"], (10, 21), [1, 2], "Daily shopping"),
    ("DEMO-1002", "Sara Khan", "sara", "Lahore", 900000, 2000, 25000, 9000, 15000, 80000,
     ["Al-Fatah", "Khaadi", "Foodpanda", "Sapphire"], (12, 23), [1, 2], "Fashion and food"),
    ("DEMO-1003", "Usman Tariq", "usman", "Islamabad", 600000, 1000, 15000, 5000, 8000, 50000,
     ["Centaurus Mall", "Shell", "Amazon", "Meezan ATM"], (8, 19), [0, 1, 2], "Office expenses"),
    ("DEMO-1004", "Ayesha Malik", "ayesha", "Multan", 200000, 200, 4000, 1500, 2500, 12000,
     ["Metro Cash and Carry", "Jazz Load", "Daraz"], (9, 18), [1, 2], "Household items"),
    ("DEMO-1005", "Bilal Ahmed", "bilal", "Peshawar", 1500000, 5000, 60000, 22000, 30000, 150000,
     ["Hayat Traders", "HBL Transfer", "Total Parco"], (9, 20), [0, 1, 3], "Business supplies"),
]


# Public test numbers for the five demo cards
TEST_NUMBERS = {"DEMO-1001": "4111111111111111", "DEMO-1002": "5555555555554444",
                "DEMO-1003": "4012888888881881", "DEMO-1004": "5105105105105100",
                "DEMO-1005": "4000056655665556"}


def link_test_numbers(conn):
    with tx(conn):
        for card_id, number in TEST_NUMBERS.items():
            if one(conn, "SELECT 1 x FROM cards WHERE card_id=?", (card_id,)):
                conn.execute("INSERT OR IGNORE INTO card_numbers VALUES(?,?,?)",
                             (card_id, services.number_hash(number), number[-4:]))


def seed(conn):
    if one(conn, "SELECT 1 x FROM settings WHERE key='seeded'"):
        return
    rng = random.Random(42)
    admin = {"username": "admin", "role": "admin", "card_id": None}
    today = config.now().replace(hour=0, minute=0, second=0)
    with tx(conn):
        conn.execute("INSERT OR IGNORE INTO users(username,salt,password_hash,role) VALUES('admin',?,?,'admin')",
                     hash_password("admin123"))
        for cid, name, user, city, bal, lo, hi, avg, daily, limit, merch, *_ in CARDS:
            conn.execute("INSERT OR IGNORE INTO cards VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (cid, name, city, bal, bal, lo, hi, avg, daily, limit, ", ".join(merch),
                          f"{today - timedelta(days=80):%Y-%m-%d}", config.ACTIVE))
            conn.execute("""INSERT OR IGNORE INTO users(username,salt,password_hash,role,card_id)
                            VALUES(?,?,?,'customer',?)""", (user, *hash_password(user + "123"), cid))
    if one(conn, "SELECT 1 x FROM transactions"):
        return
    # Normal history goes through the same payment function as the app
    for cid, *_, city, bal, lo, hi, avg, daily, limit, merch, hours, types, product in CARDS:
        for n, days_ago in enumerate(range(70, 0, -3)):
            when = today - timedelta(days=days_ago) + timedelta(
                hours=rng.randint(*hours), minutes=rng.randint(0, 59))
            amount = round(max(lo, min(hi, rng.gauss(avg, avg * 0.3))), -1)
            services.submit_payment(conn, admin, cid, amount, config.TXN_TYPES[types[n % len(types)]],
                                    city, rng.choice(merch), product, when, f"seed-{cid}-{n}")
    # Three unusual payments for investigation examples
    unusual = [("DEMO-1001", 24000, "Online Payment", "Dubai", "Gold Bazaar", 6),
               ("DEMO-1002", 70000, "Bank Transfer", "Istanbul", "Unknown Exchange", 4),
               ("DEMO-1004", 9500, "Online Payment", "London", "Web Electronics", 2)]
    made = []
    for i, (cid, amt, typ, city, merchant, days) in enumerate(unusual):
        when = today - timedelta(days=days) + timedelta(hours=2, minutes=15)
        made.append(services.submit_payment(conn, admin, cid, amt, typ, city, merchant, "Demo item",
                                            when, f"seed-unusual-{i}"))
    for txn_id, approve, decision in [(made[0], True, config.DECISIONS[0]),
                                      (made[1], False, config.DECISIONS[1])]:
        services.review_transaction(conn, admin, txn_id, approve, "Demo review")
        case = services.open_case(conn, admin, txn_id)
        services.add_evidence(conn, admin, case, "NOTE", "Demo note: customer was contacted.")
        services.save_case(conn, admin, case, "RESOLVED", decision, {})
    with tx(conn):
        set_setting(conn, "seeded", True)
