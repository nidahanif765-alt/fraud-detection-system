"""Machine Learning page: a 'second opinion' beside the rule engine. It never approves or rejects."""
import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_score, recall_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import config, engine, services, ui
from database import rows, settings

# column -> readable name. All are numbers a student can explain.
FEATURES = {"amount_ratio": "Amount compared with average", "new_merchant": "New merchant",
            "new_location": "New location", "night": "Night time", "recent_count": "Payments in last minutes"}
MODELS = ["Logistic Regression", "Random Forest"]


@st.cache_data
def sample_data(n=5000):
    """SYNTHETIC practice data. Fraud is made more likely by unusual behaviour, with random noise."""
    r = np.random.default_rng(42)
    fraud = (r.random(n) < 0.08).astype(int)
    pick = lambda normal, bad: (r.random(n) < np.where(fraud == 1, bad, normal)).astype(int)
    return pd.DataFrame({
        "amount_ratio": np.round(r.lognormal(np.where(fraud == 1, 1.0, 0.0), 0.6), 2),
        "new_merchant": pick(0.12, 0.75), "new_location": pick(0.07, 0.60), "night": pick(0.05, 0.45),
        "recent_count": 1 + r.poisson(np.where(fraud == 1, 1.2, 0.2)), "is_fraud": fraud})


def train(df, label, model_name):
    """Train on 75% of the rows and test on the other 25%, which the model has not seen."""
    y = pd.to_numeric(df[label], errors="coerce")
    X = df.drop(columns=[label]).select_dtypes("number")
    good = y.isin([0, 1]) & X.notna().all(axis=1)
    X, y = X[good], y[good].astype(int)
    if X.shape[1] == 0 or y.nunique() != 2 or y.value_counts().min() < 10:
        raise ValueError("Need numeric columns and at least 10 rows each of 0 (genuine) and 1 (fraud).")
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.25, random_state=42, stratify=y)
    if model_name == MODELS[0]:
        model = make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=1000))
        weights = lambda m: np.abs(m[-1].coef_[0])
    else:
        model = RandomForestClassifier(n_estimators=100, max_depth=8, class_weight="balanced", random_state=42)
        weights = lambda m: m.feature_importances_
    model.fit(X_train, y_train)
    pred = model.predict(X_test)
    scores = {"Accuracy": accuracy_score(y_test, pred), "Precision": precision_score(y_test, pred, zero_division=0),
              "Recall": recall_score(y_test, pred), "F1 score": f1_score(y_test, pred)}
    return {"model": model, "columns": list(X.columns), "scores": scores, "rows": len(X), "fraud": int(y.sum()),
            "matrix": confusion_matrix(y_test, pred),
            "importance": pd.DataFrame({"feature": [FEATURES.get(c, c) for c in X.columns],
                                        "importance": weights(model)})}


def features_of(conn, t):
    """Turn one saved transaction into the same columns the model learned from."""
    card = services.get_card(conn, t["card_id"])
    when, s = config.parse(t["txn_time"]), settings(conn)
    past = [p for p in engine.history(conn, t["card_id"], when)
            if p["txn_id"] != t["txn_id"] and p["txn_time"] < t["txn_time"]]
    merchants = set(engine.known_list(card)) | {p["merchant"].lower() for p in past}
    places = {card["city"]} | {p["location"] for p in past}
    start = config.fmt(when - pd.Timedelta(minutes=s["velocity_minutes"]))
    recent = rows(conn, """SELECT COUNT(*) n FROM transactions WHERE card_id=? AND source!='IMPORTED'
        AND txn_time BETWEEN ? AND ?""", (t["card_id"], start, t["txn_time"]))[0]["n"]
    return {"amount_ratio": round(t["amount"] / max(card["avg_amount"], 1), 2),
            "new_merchant": int(t["merchant"].lower() not in merchants),
            "new_location": int(t["location"] not in places),
            "night": int(s["night_start"] <= when.hour < s["night_end"]), "recent_count": max(recent, 1)}


def page(conn, actor):
    services.require_admin(actor)
    st.header("Machine Learning Analysis")
    st.info("The model learns from labelled examples (1 = fraud, 0 = genuine). It only gives a second "
            "opinion: approval still follows the rules and the admin.")
    source = st.radio("Training data", ["Built-in practice data", "Upload my dataset"], horizontal=True)
    if source == "Built-in practice data":
        df, label = sample_data(), "is_fraud"
        st.caption("This data is synthetic (computer-generated), so the scores do not show real-world accuracy.")
        st.download_button("Download practice dataset", df.to_csv(index=False), "practice_dataset.csv", "text/csv")
    else:
        up = st.file_uploader("CSV with a column named is_fraud or Class (0/1)", type="csv", key="ml_file")
        if not up:
            return
        try:
            df = pd.read_csv(up)
        except (ValueError, UnicodeDecodeError) as e:
            st.error(f"Could not read the file: {e}")
            return
        label = next((c for c in df.columns if c.lower() in ("is_fraud", "class")), None)
        if not label:
            st.error("The dataset needs a column named is_fraud or Class.")
            return
    st.dataframe(df.head(), hide_index=True, width="stretch")
    name = st.selectbox("Model", MODELS)
    key = (source, name, len(df), tuple(df.columns))
    if st.button("Train model", type="primary"):
        try:
            with st.spinner("Training..."):
                st.session_state["ml"] = (key, train(df, label, name))
        except ValueError as e:
            st.error(str(e))
    saved = st.session_state.get("ml")
    if not saved or saved[0] != key:
        return
    result = saved[1]
    st.subheader("Results on unseen test data")
    st.write(f"{result['rows']:,} rows used, {result['fraud']:,} of them fraud.")
    ui.metrics([(k, f"{v:.1%}") for k, v in result["scores"].items()], 4)
    st.caption("Precision: of the payments called fraud, how many really were. "
               "Recall: of the real frauds, how many were caught.")
    ui.chart(px.imshow(result["matrix"], text_auto=True, x=["Genuine", "Fraud"], y=["Genuine", "Fraud"],
                       labels={"x": "Model says", "y": "Actual"}, title="Confusion matrix",
                       color_continuous_scale="Blues"), "ml_matrix")
    ui.chart(px.bar(result["importance"].sort_values("importance").tail(10), x="importance", y="feature",
                    orientation="h", title="What the model looks at most"), "ml_importance")

    if result["columns"] != list(FEATURES):
        st.caption("Checking app transactions works with the built-in practice columns only.")
        return
    st.subheader("Rules vs Machine Learning")
    txns = rows(conn, """SELECT * FROM transactions WHERE risk_score IS NOT NULL
        ORDER BY suspicious DESC, txn_time DESC""")
    if not txns:
        return
    t = st.selectbox("Transaction", txns, format_func=ui.txn_label)
    values = features_of(conn, t)
    prob = result["model"].predict_proba(pd.DataFrame([values]))[0][1]
    ui.metrics([("Rule score", f"{t['risk_score']}/100"), ("Rule level", t["risk_level"]),
                ("ML fraud estimate", f"{prob:.0%}")], 3)
    st.dataframe([{"Feature": FEATURES[k], "Value": float(v)} for k, v in values.items()], hide_index=True)
    st.caption("The ML number comes from a model trained on synthetic data with balanced classes. "
               "It is not a real probability of fraud.")
