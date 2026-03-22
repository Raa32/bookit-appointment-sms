import os
import sqlite3
from datetime import datetime, timedelta
from flask import Flask, request, jsonify, render_template, redirect, url_for
from twilio.rest import Client
from twilio.twiml.messaging_response import MessagingResponse
from apscheduler.schedulers.background import BackgroundScheduler
import atexit

app = Flask(__name__)

# -------------------------------------------------------------------
# Twilio config — replace with your actual credentials from twilio.com
# -------------------------------------------------------------------
TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN  = os.environ.get("TWILIO_AUTH_TOKEN",  "")
TWILIO_PHONE       = os.environ.get("TWILIO_PHONE",        "")
# -------------------------------------------------------------------
# Database setup
# -------------------------------------------------------------------
DB = "appointments.db"

def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS appointments (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                name        TEXT    NOT NULL,
                phone       TEXT    NOT NULL,
                service     TEXT    NOT NULL,
                date        TEXT    NOT NULL,
                time        TEXT    NOT NULL,
                status      TEXT    DEFAULT 'confirmed',
                reminder_sent INTEGER DEFAULT 0,
                created_at  TEXT    DEFAULT (datetime('now'))
            )
        """)
        conn.commit()

init_db()

# -------------------------------------------------------------------
# SMS helpers
# -------------------------------------------------------------------
def send_sms(to, message):
    try:
        client.messages.create(body=message, from_=TWILIO_PHONE, to=to)
        return True
    except Exception as e:
        print(f"SMS error: {e}")
        return False

def send_confirmation(appointment):
    msg = (
        f"Hi {appointment['name']}! Your appointment is confirmed.\n"
        f"Service: {appointment['service']}\n"
        f"Date: {appointment['date']} at {appointment['time']}\n"
        f"Reply CANCEL to cancel. See you soon!"
    )
    send_sms(appointment['phone'], msg)

def send_reminder(appointment):
    msg = (
        f"Hi {appointment['name']}, reminder: you have an appointment tomorrow!\n"
        f"Service: {appointment['service']} at {appointment['time']}\n"
        f"Reply CANCEL if you need to cancel."
    )
    send_sms(appointment['phone'], msg)

def send_cancellation(appointment):
    msg = (
        f"Hi {appointment['name']}, your appointment on {appointment['date']} "
        f"at {appointment['time']} has been cancelled.\n"
        f"Visit our site to rebook anytime."
    )
    send_sms(appointment['phone'], msg)

def send_status_update(appointment, update_message):
    msg = (
        f"Hi {appointment['name']}, update on your appointment "
        f"({appointment['date']} at {appointment['time']}):\n"
        f"{update_message}"
    )
    send_sms(appointment['phone'], msg)

# -------------------------------------------------------------------
# Scheduler — checks every hour for appointments needing reminders
# -------------------------------------------------------------------
def check_reminders():
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM appointments WHERE date=? AND status='confirmed' AND reminder_sent=0",
            (tomorrow,)
        ).fetchall()
        for row in rows:
            send_reminder(dict(row))
            conn.execute("UPDATE appointments SET reminder_sent=1 WHERE id=?", (row['id'],))
        conn.commit()

scheduler = BackgroundScheduler()
scheduler.add_job(check_reminders, 'interval', hours=1)
scheduler.start()
atexit.register(lambda: scheduler.shutdown())

# -------------------------------------------------------------------
# Routes
# -------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/appointments")
def appointments():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM appointments ORDER BY date, time"
        ).fetchall()
    return render_template("appointments.html", appointments=[dict(r) for r in rows])

@app.route("/book", methods=["POST"])
def book():
    data = request.form
    name    = data.get("name", "").strip()
    phone   = data.get("phone", "").strip()
    service = data.get("service", "").strip()
    date    = data.get("date", "").strip()
    time    = data.get("time", "").strip()

    if not all([name, phone, service, date, time]):
        return jsonify({"error": "All fields are required"}), 400

    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO appointments (name, phone, service, date, time) VALUES (?,?,?,?,?)",
            (name, phone, service, date, time)
        )
        appt_id = cur.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM appointments WHERE id=?", (appt_id,)).fetchone()

    send_confirmation(dict(row))
    return redirect(url_for("appointments"))

@app.route("/cancel/<int:appt_id>", methods=["POST"])
def cancel(appt_id):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM appointments WHERE id=?", (appt_id,)).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        conn.execute("UPDATE appointments SET status='cancelled' WHERE id=?", (appt_id,))
        conn.commit()

    send_cancellation(dict(row))
    return redirect(url_for("appointments"))

@app.route("/update/<int:appt_id>", methods=["POST"])
def update_status(appt_id):
    message = request.form.get("message", "").strip()
    with get_db() as conn:
        row = conn.execute("SELECT * FROM appointments WHERE id=?", (appt_id,)).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404

    send_status_update(dict(row), message)
    return redirect(url_for("appointments"))

@app.route("/sms/inbound", methods=["POST"])
def inbound_sms():
    from_number = request.form.get("From", "")
    body        = request.form.get("Body", "").strip().upper()
    resp        = MessagingResponse()

    if body == "CANCEL":
        with get_db() as conn:
            row = conn.execute(
                "SELECT * FROM appointments WHERE phone=? AND status='confirmed' ORDER BY date LIMIT 1",
                (from_number,)
            ).fetchone()
            if row:
                conn.execute("UPDATE appointments SET status='cancelled' WHERE id=?", (row['id'],))
                conn.commit()
                resp.message(
                    f"Your appointment on {row['date']} at {row['time']} has been cancelled. "
                    f"Visit our site to rebook."
                )
            else:
                resp.message("We couldn't find an active appointment for your number.")
    else:
        resp.message(
            "Thanks for your message! Reply CANCEL to cancel your appointment, "
            "or visit our site to manage your booking."
        )

    return str(resp), 200, {"Content-Type": "text/xml"}

if __name__ == "__main__":
    app.run(debug=True, port=5000)