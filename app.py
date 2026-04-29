from flask import Flask, render_template, request, session, redirect
import sqlite3
import random
import qrcode
import os
import webbrowser
import time
from tensorflow.keras.models import load_model
import joblib
import pandas as pd
import re

# ✅ UPI format validation
def validate_upi(upi):
    pattern = r'^[a-zA-Z0-9.\-_]{2,}@[a-zA-Z]{2,}$'
    return re.match(pattern, upi)


model = load_model("fraud_model.h5")
scaler = joblib.load("scaler.pkl")
columns = joblib.load("columns.pkl")

app = Flask(__name__)
app.secret_key = "supersecretkey"

DATABASE = "transactions.db"


# ---------------------------
# Initialize Database
# ---------------------------
def init_db():

    conn = sqlite3.connect(DATABASE)
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender TEXT,
        channel TEXT,
        transaction_type TEXT,
        amount REAL,
        risk_score REAL,
        status TEXT
    )
    """)

    conn.commit()
    conn.close()


init_db()


# ---------------------------
# Save Transaction
# ---------------------------
def save_transaction(sender, channel, transaction_type, amount, risk_score, status):

    conn = sqlite3.connect(DATABASE)
    cursor = conn.cursor()

    cursor.execute("""
    INSERT INTO transactions 
    (sender, channel, transaction_type, amount, risk_score, status)
    VALUES (?, ?, ?, ?, ?, ?)
    """, (sender, channel, transaction_type, amount, risk_score, status))

    conn.commit()
    conn.close()


# ---------------------------
# Fraud Model
# ---------------------------
def run_model(channel, transaction_type, amount):

    data = pd.DataFrame([{
        "amount": amount,
        "channel": channel,
        "transaction_type": transaction_type
    }])

    data = pd.get_dummies(data)
    data = data.reindex(columns=columns, fill_value=0)

    data_scaled = scaler.transform(data)

    # FIX HERE 👇
    prob = float(model.predict(data_scaled)[0][0])

    if prob < 0.3:
        level = "Low"
    elif prob < 0.7:
        level = "Medium"
    else:
        level = "High"

    return prob, level

# ---------------------------
# Generate QR
# ---------------------------
def generate_qr_code(amount):

    data = f"upi://pay?pa=merchant@upi&pn=Merchant&am={amount}&cu=INR"
    qr = qrcode.make(data)

    if not os.path.exists("static"):
        os.makedirs("static")

    qr.save("static/qr_code.png")


# ---------------------------
# Generate OTP
# ---------------------------
def generate_otp():

    otp = str(random.randint(100000, 999999))

    session["otp"] = otp
    session["otp_attempts"] = 0
    session["otp_expiry"] = time.time() + 120

    print("Generated OTP:", otp)

    return render_template("otp.html", expiry=120)


# ---------------------------
# Home
# ---------------------------
@app.route("/")
def home():
    return render_template("index.html")


# ---------------------------
# Predict Transaction
# ---------------------------
@app.route("/predict", methods=["POST"])
def predict():

    sender_upi = request.form.get("sender_upi")
    channel = request.form.get("channel")
    transaction_type = request.form.get("transaction_type")
    amount = float(request.form.get("amount"))

    session["sender_upi"] = sender_upi
    session["channel"] = channel
    session["transaction_type"] = transaction_type
    session["amount"] = amount

    if channel == "QR Code":
        generate_qr_code(amount)
        return render_template("qr.html", amount=amount)

    elif channel == "Mobile App":
        return render_template("mobile_payment.html", sender=sender_upi, amount=amount)

    elif channel == "Web":
        return render_template("web_payment.html", sender=sender_upi, amount=amount)

    elif channel == "API":
        return render_template("api_payment.html", sender=sender_upi, amount=amount)

    return process_transaction()


# ---------------------------
# Process Transaction
# ---------------------------
def process_transaction():

    channel = session.get("channel")
    transaction_type = session.get("transaction_type")
    amount = session.get("amount")

    fraud_prob, risk_level = run_model(channel, transaction_type, amount)

    session["fraud_prob"] = fraud_prob
    session["risk_level"] = risk_level

    if risk_level == "High":
        return block_transaction()

    elif risk_level == "Medium" or amount > 1000:
        return generate_otp()

    else:
        return finalize_transaction()

# ---------------------------
# Confirm Routes
# ---------------------------
@app.route("/confirm_qr_payment", methods=["POST"])
def confirm_qr_payment():
    return process_transaction()


@app.route("/confirm_mobile_payment", methods=["POST"])
def confirm_mobile_payment():
    return process_transaction()


@app.route("/confirm_web_payment", methods=["POST"])
def confirm_web_payment():
    return process_transaction()


@app.route("/confirm_api_payment", methods=["POST"])
def confirm_api_payment():
    return process_transaction()


# ---------------------------
# Verify OTP
# ---------------------------
@app.route("/verify_otp", methods=["POST"])
def verify_otp():

    entered_otp = request.form.get("otp")
    generated_otp = session.get("otp")
    expiry_time = session.get("otp_expiry")

    if time.time() > expiry_time:
        return render_template("otp.html", error="OTP expired. Please resend OTP.", expired=True)

    session["otp_attempts"] += 1

    if entered_otp != generated_otp:

        if session["otp_attempts"] >= 2:
            return block_transaction()

        remaining = int(expiry_time - time.time())

        return render_template(
            "otp.html",
            error="Invalid OTP. One attempt left.",
            expiry=remaining
        )

    session.pop("otp", None)

    return finalize_transaction()


# ---------------------------
# Resend OTP
# ---------------------------
@app.route("/resend_otp", methods=["POST"])
def resend_otp():
    return generate_otp()


# ---------------------------
# Block Transaction
# ---------------------------
def block_transaction():

    sender = session.get("sender_upi")
    channel = session.get("channel")
    transaction_type = session.get("transaction_type")
    amount = session.get("amount")

    risk_score = 1.0
    status = "Fraud"

    save_transaction(sender, channel, transaction_type, amount, risk_score, status)

    session.pop("otp", None)
    session.pop("otp_attempts", None)
    session.pop("otp_expiry", None)

    return render_template(
        "result.html",
        sender=sender,
        channel=channel,
        transaction_type=transaction_type,
        amount=amount,
        fraud_prob=100,
        status=status
    )


# ---------------------------
# Finalize Transaction
# ---------------------------
def finalize_transaction():

    sender = session.get("sender_upi")
    channel = session.get("channel")
    transaction_type = session.get("transaction_type")
    amount = session.get("amount")
    fraud_prob = session.get("fraud_prob")

    status = "Approved"

    save_transaction(sender, channel, transaction_type, amount, fraud_prob, status)

    session.pop("otp", None)
    session.pop("otp_attempts", None)
    session.pop("otp_expiry", None)

    return render_template(
        "result.html",
        sender=sender,
        channel=channel,
        transaction_type=transaction_type,
        amount=amount,
        fraud_prob=round(fraud_prob * 100, 2),
        status=status
    )


# ---------------------------
# Dashboard
# ---------------------------
@app.route("/dashboard")
def dashboard():

    conn = sqlite3.connect(DATABASE)
    cursor = conn.cursor()

    # Pagination
    page = request.args.get("page", 1, type=int)
    per_page = 5
    offset = (page - 1) * per_page

    # Total transactions
    cursor.execute("SELECT COUNT(*) FROM transactions")
    total_transactions = cursor.fetchone()[0]

    # Fraud transactions
    cursor.execute("SELECT COUNT(*) FROM transactions WHERE risk_score > 0.7")
    fraud_transactions = cursor.fetchone()[0]

    # Approved transactions
    approved_transactions = total_transactions - fraud_transactions

    # High risk transactions
    cursor.execute("SELECT COUNT(*) FROM transactions WHERE risk_score > 0.4")
    high_risk = cursor.fetchone()[0]

    # Channel counts
    cursor.execute("SELECT COUNT(*) FROM transactions WHERE channel='Mobile App'")
    mobile_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM transactions WHERE channel='Web'")
    web_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM transactions WHERE channel='QR Code'")
    qr_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM transactions WHERE channel='API'")
    api_count = cursor.fetchone()[0]

    # Transactions for table
    cursor.execute("""
        SELECT * FROM transactions
        ORDER BY id DESC
        LIMIT ? OFFSET ?
    """, (per_page, offset))

    transactions = cursor.fetchall()

    total_pages = (total_transactions + per_page - 1) // per_page

    conn.close()

    return render_template(
        "dashboard.html",
        transactions=transactions,
        total_transactions=total_transactions,
        fraud_transactions=fraud_transactions,
        approved_transactions=approved_transactions,
        high_risk=high_risk,
        mobile_count=mobile_count,
        web_count=web_count,
        qr_count=qr_count,
        api_count=api_count,
        page=page,
        total_pages=total_pages
    )
from flask import send_file
from reportlab.pdfgen import canvas
from datetime import datetime
import random

@app.route("/download_receipt")
def download_receipt():

    sender = session.get("sender_upi", "N/A")
    amount = session.get("amount", 0)
    channel = session.get("channel", "N/A")
    txn_type = session.get("transaction_type", "N/A")

    txn_id = "TXN" + str(random.randint(100000, 999999))

    file_path = f"receipt_{txn_id}.pdf"

    c = canvas.Canvas(file_path)

    c.setFont("Helvetica-Bold", 16)
    c.drawString(180, 800, "UPI PAYMENT RECEIPT")

    c.setFont("Helvetica", 12)
    c.drawString(100, 750, f"Transaction ID: {txn_id}")
    c.drawString(100, 720, f"Sender: {sender}")
    c.drawString(100, 690, f"Amount: ₹{amount}")
    c.drawString(100, 660, f"Channel: {channel}")
    c.drawString(100, 630, f"Type: {txn_type}")
    c.drawString(100, 600, f"Date: {datetime.now()}")
    c.drawString(100, 570, "Status: SUCCESS")

    c.save()

    return send_file(file_path, as_attachment=True)
# ---------------------------
# Run App
# ---------------------------
if __name__ == "__main__":
    webbrowser.open("http://127.0.0.1:5000/")
    app.run(debug=True, use_reloader=False)       