"""Run with:  streamlit run app.py"""
import sqlite3

import streamlit as st

import card_management, check_card, dashboard, database, demo, investigations, ml
import payment_simulator, ui, views, why_flagged

# Menu: add or remove a line here to show or hide a screen
ADMIN_PAGES = {
    "Dashboard": dashboard.dashboard,
    "Check Card": check_card.page,
    "Card Management": card_management.cards_page,
    "Payment Simulator": payment_simulator.payment,
    "Why Flagged": why_flagged.flagged,
    "Investigations": investigations.investigations,
    "ML Analysis": ml.page,
    "Demo Mode": demo.page,
}
CUSTOMER_PAGES = {
    "My Card": views.my_card,
    "Make Payment": payment_simulator.payment,
    "Why Flagged": why_flagged.flagged,
}


@st.cache_resource
def prepare():
    database.init().close()  # creates tables and demo data only when missing


def login(conn):
    ui.banner("Sign in (academic demo, not real banking security)")
    with st.form("login"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary"):
            user = database.check_login(conn, username, password)
            if user:
                st.session_state["user"] = user
                with database.tx(conn):
                    database.audit(conn, user["username"], "LOGIN")
                st.rerun()
            st.error("Wrong username or password.")
    if database.settings(conn)["show_demo_logins"]:
        st.info("Demo admin: admin / admin123\n\nDemo customers: ali / ali123, sara / sara123, "
                "usman / usman123, ayesha / ayesha123, bilal / bilal123")


def main():
    st.set_page_config(page_title="Fraud Detection System", page_icon="💳", layout="wide")
    ui.style()
    prepare()
    st.session_state["db_name"] = database.MAIN_DB
    conn = database.connect()
    try:
        if "flash" in st.session_state:
            st.success(st.session_state.pop("flash"))
        user = st.session_state.get("user")
        if not user:
            login(conn)
            return
        pages = ADMIN_PAGES if user["role"] == "admin" else CUSTOMER_PAGES
        jump = st.session_state.pop("goto", None)
        if jump in pages:
            st.session_state["page"] = jump
        with st.sidebar:
            st.title("Admin Panel" if user["role"] == "admin" else "Customer Panel")
            st.caption(f"Signed in as {user['username']}")
            name = st.radio("Navigation", list(pages), key="page")
            if st.button("Sign out", width="stretch"):
                st.session_state.clear()
                st.rerun()
        ui.banner(name)
        pages[name](conn, user)
    except (ValueError, PermissionError) as e:
        st.error(str(e))
    except sqlite3.Error:
        st.error("The database could not complete this action. Please try again.")
    finally:
        conn.close()


main()
