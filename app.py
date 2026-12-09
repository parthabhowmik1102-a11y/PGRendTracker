"""Streamlit interface for the PG Rent and Deposit Tracker."""
from __future__ import annotations

import os
import smtplib
import sqlite3
from datetime import date, datetime
from email.message import EmailMessage
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import streamlit as st
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


APP_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("PG_TRACKER_DB", APP_DIR / "pg_tracker.db"))
RECEIPT_DIR = APP_DIR / "receipts"
RECEIPT_DIR.mkdir(exist_ok=True)


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def initialize() -> None:
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            phone TEXT DEFAULT '', email TEXT DEFAULT '', room TEXT DEFAULT '',
            monthly_rent REAL NOT NULL CHECK(monthly_rent >= 0),
            deposit REAL NOT NULL DEFAULT 0 CHECK(deposit >= 0),
            due_day INTEGER NOT NULL CHECK(due_day BETWEEN 1 AND 28),
            joined_on TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students(id),
            amount REAL NOT NULL CHECK(amount > 0),
            paid_on TEXT NOT NULL, rent_month TEXT NOT NULL,
            method TEXT NOT NULL, note TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS deductions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students(id),
            amount REAL NOT NULL CHECK(amount >= 0),
            reason TEXT NOT NULL, recorded_on TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_payments_month ON payments(rent_month);
        CREATE INDEX IF NOT EXISTS idx_payments_student ON payments(student_id);
        """)


def students(active_only: bool = False) -> list[sqlite3.Row]:
    with connect() as db:
        q = "SELECT * FROM students" + (" WHERE active=1" if active_only else "") + " ORDER BY name COLLATE NOCASE"
        return db.execute(q).fetchall()


def student_name(student_id: int) -> str:
    with connect() as db:
        row = db.execute("SELECT name FROM students WHERE id=?", (student_id,)).fetchone()
        return row["name"] if row else "Unknown student"


def add_student(name: str, phone: str, email: str, room: str, rent: float,
                deposit: float, due_day: int, joined: date) -> None:
    with connect() as db:
        db.execute("INSERT INTO students(name,phone,email,room,monthly_rent,deposit,due_day,joined_on) VALUES(?,?,?,?,?,?,?,?)",
                   (name.strip(), phone.strip(), email.strip(), room.strip(), rent, deposit, due_day, joined.isoformat()))


def update_student(student_id: int, name: str, phone: str, email: str, room: str,
                   rent: float, deposit: float, due_day: int, joined: date, active: bool) -> None:
    with connect() as db:
        db.execute("""UPDATE students SET name=?,phone=?,email=?,room=?,monthly_rent=?,deposit=?,
                     due_day=?,joined_on=?,active=? WHERE id=?""",
                   (name.strip(), phone.strip(), email.strip(), room.strip(), rent, deposit,
                    due_day, joined.isoformat(), int(active), student_id))


def load_showcase_samples() -> int:
    """Insert clearly labeled, fictional demo rows once; never overwrite user records."""
    demo_students = [
        ("DEMO — Asha Mehta", "", "", "A-01", 8500.0, 17000.0, 5),
        ("DEMO — Rohan Das", "", "", "B-03", 7500.0, 15000.0, 7),
        ("DEMO — Isha Nair", "", "", "C-02", 9000.0, 18000.0, 10),
    ]
    today = date.today()
    current_month = today.strftime("%Y-%m")
    previous = date(today.year - (today.month == 1), 12 if today.month == 1 else today.month - 1, 1)
    previous_month = previous.strftime("%Y-%m")
    inserted = 0
    with connect() as db:
        ids: dict[str, int] = {}
        for name, phone, email, room, rent, deposit, due in demo_students:
            row = db.execute("SELECT id FROM students WHERE name=?", (name,)).fetchone()
            if row:
                ids[name] = int(row["id"])
                continue
            cur = db.execute("INSERT INTO students(name,phone,email,room,monthly_rent,deposit,due_day,joined_on) VALUES(?,?,?,?,?,?,?,?)",
                             (name, phone, email, room, rent, deposit, due, today.isoformat()))
            ids[name] = int(cur.lastrowid)
            inserted += 1
        samples = [
            ("DEMO — Asha Mehta", 8500.0, current_month, "UPI", "DEMO SAMPLE — full rent payment"),
            ("DEMO — Rohan Das", 4000.0, current_month, "Cash", "DEMO SAMPLE — partial rent payment"),
            ("DEMO — Asha Mehta", 8500.0, previous_month, "Bank transfer", "DEMO SAMPLE — previous month"),
        ]
        for name, amount, rent_month, method, note in samples:
            exists = db.execute("SELECT 1 FROM payments WHERE student_id=? AND rent_month=? AND note=?",
                                (ids[name], rent_month, note)).fetchone()
            if not exists:
                db.execute("INSERT INTO payments(student_id,amount,paid_on,rent_month,method,note) VALUES(?,?,?,?,?,?)",
                           (ids[name], amount, today.isoformat(), rent_month, method, note))
                inserted += 1
        deduction = db.execute("SELECT 1 FROM deductions WHERE student_id=? AND reason=?",
                               (ids["DEMO — Isha Nair"], "DEMO SAMPLE — room cleaning" )).fetchone()
        if not deduction:
            db.execute("INSERT INTO deductions(student_id,amount,reason,recorded_on) VALUES(?,?,?,?)",
                       (ids["DEMO — Isha Nair"], 750.0, "DEMO SAMPLE — room cleaning", today.isoformat()))
            inserted += 1
    return inserted


def record_payment(student_id: int, amount: float, paid_on: date, rent_month: str,
                   method: str, note: str) -> int:
    with connect() as db:
        cur = db.execute("INSERT INTO payments(student_id,amount,paid_on,rent_month,method,note) VALUES(?,?,?,?,?,?)",
                         (student_id, amount, paid_on.isoformat(), rent_month, method, note.strip()))
        return int(cur.lastrowid)


def get_payment(payment_id: int) -> sqlite3.Row:
    with connect() as db:
        row = db.execute("""SELECT p.*,s.name,s.phone,s.email,s.room,s.monthly_rent,s.deposit
                            FROM payments p JOIN students s ON s.id=p.student_id WHERE p.id=?""", (payment_id,)).fetchone()
        if not row:
            raise ValueError("Payment not found")
        return row


def receipt_pdf(payment: sqlite3.Row) -> bytes:
    buff = BytesIO()
    doc = SimpleDocTemplate(buff, pagesize=A4, rightMargin=22*mm, leftMargin=22*mm, topMargin=22*mm, bottomMargin=22*mm)
    styles = getSampleStyleSheet()
    story = [Paragraph("PG RENT PAYMENT RECEIPT", styles["Title"]), Spacer(1, 8*mm)]
    data = [
        ["Receipt number", f"PG-{payment['id']:06d}"], ["Date paid", payment["paid_on"]],
        ["Student", payment["name"]], ["Room", payment["room"] or "—"],
        ["Rent month", payment["rent_month"]], ["Amount received", f"₹{payment['amount']:,.2f}"],
        ["Payment method", payment["method"]], ["Note", payment["note"] or "—"],
    ]
    table = Table(data, colWidths=[48*mm, 112*mm])
    table.setStyle(TableStyle([("BACKGROUND", (0,0),(0,-1), colors.HexColor("#eaf1ff")),
        ("TEXTCOLOR", (0,0),(-1,-1), colors.HexColor("#14213d")), ("GRID",(0,0),(-1,-1),0.4,colors.HexColor("#d8deea")),
        ("FONTNAME",(0,0),(0,-1),"Helvetica-Bold"),("FONTSIZE",(0,0),(-1,-1),10),
        ("LEFTPADDING",(0,0),(-1,-1),10),("RIGHTPADDING",(0,0),(-1,-1),10),
        ("TOPPADDING",(0,0),(-1,-1),9),("BOTTOMPADDING",(0,0),(-1,-1),9)]))
    story.extend([table, Spacer(1, 12*mm), Paragraph("Thank you. Please keep this receipt for your records.", styles["BodyText"])])
    doc.build(story)
    return buff.getvalue()


def save_receipt(payment_id: int) -> Path:
    path = RECEIPT_DIR / f"PG-{payment_id:06d}.pdf"
    path.write_bytes(receipt_pdf(get_payment(payment_id)))
    return path


def payments_frame() -> pd.DataFrame:
    with connect() as db:
        return pd.read_sql_query("""SELECT p.id AS receipt_id,s.name AS student,s.room,p.amount,p.paid_on,p.rent_month,p.method,p.note,s.email,s.phone
            FROM payments p JOIN students s ON s.id=p.student_id ORDER BY p.paid_on DESC,p.id DESC""", db)


def rent_due_date(month: str, due_day: int) -> date:
    first_day = datetime.strptime(month, "%Y-%m").date().replace(day=1)
    return first_day.replace(day=due_day)


def student_month_status(student_id: int, monthly_rent: float, due_day: int,
                         month: str, as_of: date | None = None) -> dict[str, object]:
    """Summarize a student's rent for one month using payment allocation and due day."""
    as_of = as_of or date.today()
    month_date = datetime.strptime(month, "%Y-%m").date().replace(day=1)
    due_date = rent_due_date(month, due_day)
    with connect() as db:
        row = db.execute("SELECT COALESCE(SUM(amount), 0) AS received FROM payments WHERE student_id=? AND rent_month=?",
                         (student_id, month)).fetchone()
    received = float(row["received"])
    pending = max(0.0, float(monthly_rent) - received)
    overdue = pending if pending > 0 and month_date <= as_of.replace(day=1) and as_of > due_date else 0.0
    if pending <= 0:
        status = "Paid"
    elif month_date > as_of.replace(day=1):
        status = "Not due yet"
    elif overdue > 0:
        status = "Overdue"
    else:
        status = "Pending"
    return {"rent": float(monthly_rent), "received": received, "pending": pending,
            "overdue": overdue, "due_date": due_date, "status": status}


def student_month_activity(student_id: int, month: str) -> pd.DataFrame:
    with connect() as db:
        return pd.read_sql_query("""SELECT id AS receipt_id,paid_on,amount,method,note
            FROM payments WHERE student_id=? AND rent_month=? ORDER BY paid_on DESC,id DESC""",
                                 db, params=(student_id, month))


def dashboard_data(month: str) -> tuple[pd.DataFrame, float, float, float]:
    roster = pd.DataFrame([dict(r) for r in students(active_only=True)])
    if roster.empty:
        return roster, 0.0, 0.0, 0.0
    with connect() as db:
        paid = pd.read_sql_query("SELECT student_id,SUM(amount) paid FROM payments WHERE rent_month=? GROUP BY student_id", db, params=(month,))
    roster = roster.merge(paid, how="left", left_on="id", right_on="student_id")
    roster["paid"] = roster["paid"].fillna(0)
    roster["balance"] = (roster["monthly_rent"] - roster["paid"]).clip(lower=0)
    today = date.today()
    roster["due_date"] = roster["due_day"].apply(lambda day: rent_due_date(month, int(day)))
    roster["overdue"] = roster.apply(lambda row: row["balance"] if row["balance"] > 0 and
        datetime.strptime(month, "%Y-%m").date().replace(day=1) <= today.replace(day=1) and today > row["due_date"] else 0.0, axis=1)
    roster["status"] = roster.apply(lambda row: "Paid" if row["balance"] <= 0 else
        ("Not due yet" if datetime.strptime(month, "%Y-%m").date().replace(day=1) > today.replace(day=1) else
         ("Overdue" if row["overdue"] > 0 else "Pending")), axis=1)
    return roster, float(roster["paid"].sum()), float(roster["balance"].sum()), float(roster["overdue"].sum())


class EmailNotConfiguredError(RuntimeError):
    """Raised when no SMTP sender configuration is available."""


def email_settings() -> dict[str, str]:
    keys = ["PG_SMTP_HOST", "PG_SMTP_PORT", "PG_SMTP_USER", "PG_SMTP_PASSWORD", "PG_SENDER_EMAIL"]
    try:
        secrets = {key: st.secrets.get(key, "") for key in keys}
    except Exception:
        secrets = {}
    return {key: str(secrets.get(key) or os.environ.get(key, "")).strip() for key in keys}


def email_setup_panel() -> None:
    with st.expander("Set up email delivery", icon=":material/mail:"):
        st.write("Email receipts are sent through the sender's email provider. The recipient address above is where the receipt goes; SMTP settings below connect the app to the sender's account.")
        st.caption("For Gmail, use an app password (not your regular account password). Other providers use their own SMTP host and port.")
        st.code('''PG_SMTP_HOST = "smtp.gmail.com"
PG_SMTP_PORT = "587"
PG_SMTP_USER = "your-sender@gmail.com"
PG_SMTP_PASSWORD = "your-app-password"
PG_SENDER_EMAIL = "your-sender@gmail.com"''', language="toml")
        st.caption("Save these values in .streamlit/secrets.toml, then restart the app. Keep that file private. You can still download the PDF and attach it to an email manually.")


def send_email(to: str, subject: str, body: str, attachment: bytes, filename: str) -> None:
    settings = email_settings()
    required = list(settings)
    missing = [key for key in required if not settings[key]]
    if missing:
        raise EmailNotConfiguredError("Email sending is not set up yet. Open 'Set up email delivery' below for the simple setup steps. You can download and email the PDF manually in the meantime.")
    msg = EmailMessage()
    msg["From"] = settings["PG_SENDER_EMAIL"]
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    msg.add_attachment(attachment, maintype="application", subtype="pdf", filename=filename)
    with smtplib.SMTP(settings["PG_SMTP_HOST"], int(settings["PG_SMTP_PORT"])) as smtp:
        smtp.starttls()
        smtp.login(settings["PG_SMTP_USER"], settings["PG_SMTP_PASSWORD"])
        smtp.send_message(msg)


st.set_page_config(page_title="PG Manager | Rent and deposits", page_icon=":material/apartment:", layout="wide")
initialize()
pages = ["Dashboard", "Students", "Record payment", "Payment history & receipts", "Move-out deposit"]
page_details = {
    "Dashboard": ("Overview", "A clear view of this month’s rent collection, outstanding balances and student accounts."),
    "Students": ("Student accounts", "Manage resident profiles, room assignments, rent terms and move-in details."),
    "Record payment": ("Record a payment", "Log a rent payment and immediately review the student’s balance for that month."),
    "Payment history & receipts": ("Payments and receipts", "Review payment records and download or share printable PDF receipts."),
    "Move-out deposit": ("Deposit settlement", "Record move-out deductions and review the estimated deposit refund."),
}
st.sidebar.markdown("### PG Manager")
st.sidebar.caption("PROPERTY OPERATIONS")
st.sidebar.divider()
page = st.sidebar.radio("Workspace", pages)
active_count = sum(1 for student in students() if student["active"])
with st.container(border=True):
    brand, context = st.columns([3, 1], vertical_alignment="center")
    with brand:
        st.caption("PG MANAGER  /  RENT & DEPOSIT CONTROL")
        st.title("PG Rent and Deposit Tracker", anchor=False)
        st.caption("A reliable workspace for student accounts, monthly rent and deposit settlements.")
    with context:
        st.metric("Active residents", active_count, border=True)
st.subheader(page_details[page][0])
st.caption(page_details[page][1])

if page == "Dashboard":
    selected_month = st.sidebar.date_input("Rent month", value=date.today().replace(day=1), key="dashboard_month")
    month = selected_month.strftime("%Y-%m")
    frame, collected, pending, overdue = dashboard_data(month)
    st.markdown(f"**Collection period**  ·  {selected_month.strftime('%B %Y')}")
    c1,c2,c3,c4 = st.columns(4)
    c1.metric("Active students", len(frame), border=True)
    c2.metric("Rent received", f"₹{collected:,.2f}", border=True)
    c3.metric("Rent pending", f"₹{pending:,.2f}", border=True)
    c4.metric("Rent overdue", f"₹{overdue:,.2f}", border=True)
    if frame.empty:
        st.info("Add students to start tracking rent and deposits.")
    else:
        st.subheader("Student-wise rent status")
        show = frame[["name","room","monthly_rent","paid","balance","overdue","due_date","status"]].rename(columns={"name":"Student","room":"Room","monthly_rent":"Rent due","paid":"Received","balance":"Pending","overdue":"Overdue","due_date":"Due date","status":"Status"})
        st.dataframe(show, width="stretch", hide_index=True, alt="Monthly rent received, pending and overdue for each active student")
        st.subheader("Monthly collections")
        with connect() as db:
            chart = pd.read_sql_query("SELECT rent_month,SUM(amount) AS collected FROM payments GROUP BY rent_month ORDER BY rent_month", db)
        if not chart.empty:
            st.bar_chart(chart.set_index("rent_month"), alt="Total rent collections by month")
        else:
            st.caption("Collection chart appears after the first payment.")
        st.download_button("Download current dues as CSV", show.to_csv(index=False).encode("utf-8-sig"), f"dues-{month}.csv", "text/csv")

elif page == "Students":
    saved_name = st.session_state.pop("student_saved_name", None)
    sample_count = st.session_state.pop("sample_records_added", None)
    if saved_name:
        st.success(f"Details saved for {saved_name}.")
    if sample_count is not None:
        st.success(f"Example records are ready. Added {sample_count} new records.")
    with st.container(border=True):
        st.markdown("#### Add a student")
        st.caption("Create a resident account with the agreed rent and deposit details.")
        with st.form("add_student", clear_on_submit=True):
            a,b = st.columns(2)
            name = a.text_input("Student full name *")
            phone = b.text_input("WhatsApp / phone number")
            email = a.text_input("Email address")
            room = b.text_input("Room / bed")
            rent = a.number_input("Monthly rent (₹)", min_value=0.0, step=500.0)
            deposit = b.number_input("Security deposit (₹)", min_value=0.0, step=500.0)
            due = a.number_input("Rent due day of month", min_value=1, max_value=28, value=5)
            joined = b.date_input("Move-in date", value=date.today())
            if st.form_submit_button("Add student", type="primary", icon=":material/person_add:"):
                if not name.strip() or rent <= 0:
                    st.error("Enter a name and a monthly rent greater than zero.")
                else:
                    add_student(name, phone, email, room, rent, deposit, int(due), joined)
                    st.success(f"Added {name}.")
                    st.rerun()
    st.markdown("#### Student register")
    roster_rows = [dict(r) for r in students()]
    if not roster_rows:
        st.info("No students registered yet.")
    else:
        display = pd.DataFrame(roster_rows)
        display["status"] = display["active"].map({1: "Active", 0: "Moved out"})
        display = display[["id","name","room","phone","email","monthly_rent","deposit","due_day","joined_on","status"]]
        display = display.rename(columns={"id":"ID","name":"Student","room":"Room","phone":"Phone / WhatsApp","email":"Email","monthly_rent":"Monthly rent ₹","deposit":"Deposit ₹","due_day":"Due day","joined_on":"Move-in date","status":"Status"})
        st.dataframe(display, width="stretch", hide_index=True, alt="Student register with room, rent, deposit and account status")

        with st.expander("Edit student details", icon=":material/edit:"):
            lookup = {r["id"]: r for r in roster_rows}
            selected_id = st.selectbox("Choose a student to edit", list(lookup),
                                       format_func=lambda sid: f"{lookup[sid]['name']} · Room {lookup[sid]['room'] or '—'} · ID {sid}")
            selected = lookup[selected_id]
            with st.form(f"edit_student_{selected_id}"):
                a,b = st.columns(2)
                edit_name = a.text_input("Student full name", value=selected["name"])
                edit_phone = b.text_input("WhatsApp / phone number", value=selected["phone"] or "")
                edit_email = a.text_input("Email address", value=selected["email"] or "")
                edit_room = b.text_input("Room / bed", value=selected["room"] or "")
                edit_rent = a.number_input("Monthly rent (₹)", min_value=0.0, step=500.0, value=float(selected["monthly_rent"]))
                edit_deposit = b.number_input("Security deposit (₹)", min_value=0.0, step=500.0, value=float(selected["deposit"]))
                edit_due = a.number_input("Rent due day", min_value=1, max_value=28, value=int(selected["due_day"]))
                edit_joined = b.date_input("Move-in date", value=date.fromisoformat(selected["joined_on"]))
                edit_active = st.checkbox("Student is currently active", value=bool(selected["active"]))
                save_edit = st.form_submit_button("Save student changes", type="primary", icon=":material/save:")
            if save_edit:
                if not edit_name.strip() or edit_rent <= 0:
                    st.error("Enter a student name and monthly rent greater than zero.")
                else:
                    update_student(selected_id, edit_name, edit_phone, edit_email, edit_room,
                                   edit_rent, edit_deposit, int(edit_due), edit_joined, edit_active)
                    st.session_state["student_saved_name"] = edit_name.strip()
                    st.rerun()

    with st.expander("Add example records", icon=":material/person_add:"):
        st.caption("Adds a few clearly marked fictional records to demonstrate collection, pending rent and deposits.")
        if st.button("Add example records", icon=":material/add:"):
            added = load_showcase_samples()
            st.session_state["sample_records_added"] = added
            st.rerun()

elif page == "Record payment":
    roster = [dict(r) for r in students()]
    st.subheader("Record rent payment")
    if not roster:
        st.info("Add an active student first.")
    else:
        lookup = {r["id"]: r for r in roster}
        selected_id = st.selectbox("Student", list(lookup), key="payment_student",
                                   format_func=lambda sid: f"{lookup[sid]['name']} · Room {lookup[sid]['room'] or '—'}")
        student = lookup[selected_id]
        selected_month = st.date_input("Rent month to track", value=date.today().replace(day=1), key="payment_rent_month",
                                       help="Choose a date in the month. The received, pending and overdue figures will update for this student and month.")
        rent_month = selected_month.strftime("%Y-%m")
        status = student_month_status(student["id"], student["monthly_rent"], student["due_day"], rent_month)
        st.markdown(f"**Rent status · {selected_month.strftime('%B %Y')}**")
        st.caption(f"{status['status']} · Due date: {status['due_date'].strftime('%d %b %Y')}")
        m1,m2,m3,m4 = st.columns(4)
        m1.metric("Rent due", f"₹{status['rent']:,.2f}", border=True)
        m2.metric("Received", f"₹{status['received']:,.2f}", border=True)
        m3.metric("Pending", f"₹{status['pending']:,.2f}", border=True)
        m4.metric("Overdue", f"₹{status['overdue']:,.2f}", border=True)
        if student["active"]:
            with st.form("payment"):
                st.caption(f"This payment will be applied to {selected_month.strftime('%B %Y')}.")
                a,b = st.columns(2)
                amount = a.number_input("Amount received (₹)", min_value=1.0, step=500.0,
                                        value=float(student["monthly_rent"]), key=f"payment_amount_{selected_id}_{rent_month}")
                paid_on = b.date_input("Payment received on", value=date.today(), key=f"payment_date_{selected_id}_{rent_month}")
                method = a.selectbox("Payment method", ["UPI", "Cash", "Bank transfer", "Card", "Other"], key=f"payment_method_{selected_id}_{rent_month}")
                note = b.text_input("Note (optional)", key=f"payment_note_{selected_id}_{rent_month}")
                submitted = st.form_submit_button("Save payment and create PDF receipt", type="primary")
            if submitted:
                if amount <= 0:
                    st.error("Amount must be greater than zero.")
                else:
                    pid = record_payment(student["id"], amount, paid_on, rent_month, method, note)
                    pdf = receipt_pdf(get_payment(pid))
                    (RECEIPT_DIR / f"PG-{pid:06d}.pdf").write_bytes(pdf)
                    st.session_state["last_receipt"] = pid
                    st.session_state["payment_saved"] = f"Payment saved for {selected_month.strftime('%B %Y')}. Receipt PG-{pid:06d} is ready."
                    st.rerun()
        else:
            st.info("This student is marked as moved out. Their rent history is available, but new payments are disabled.")

        saved_message = st.session_state.pop("payment_saved", None)
        if saved_message:
            st.success(saved_message)

        st.subheader(f"Recent activity · {selected_month.strftime('%B %Y')}")
        activity = student_month_activity(student["id"], rent_month)
        if activity.empty:
            st.caption("No payments have been recorded for this student and month yet.")
        else:
            activity = activity.rename(columns={"receipt_id":"Receipt #","paid_on":"Received on","amount":"Amount ₹","method":"Method","note":"Note"})
            st.dataframe(activity, width="stretch", hide_index=True, alt=f"Payments received from {student['name']} for {selected_month.strftime('%B %Y')}")

    pid = st.session_state.get("last_receipt")
    if pid:
        payment = get_payment(pid)
        pdf = receipt_pdf(payment)
        fname = f"PG-{pid:06d}.pdf"
        st.subheader("Receipt")
        st.download_button("Download printable PDF receipt", pdf, fname, "application/pdf")
        st.caption("Print the downloaded PDF, or attach it when sharing the receipt.")
        email_to = st.text_input("Send receipt by email", value=payment["email"] or "", key="payment_email_to")
        if st.button("Email PDF receipt"):
            try:
                send_email(email_to, f"PG rent receipt {fname}", f"Hello {payment['name']},\n\nAttached is your rent payment receipt for {payment['rent_month']}.\n\nThank you.", pdf, fname)
                st.success("Receipt email sent.")
            except EmailNotConfiguredError as e:
                st.error(str(e))
            except Exception:
                st.error("The email could not be sent. Check the SMTP host, port and sender credentials in your email settings.")
        phone = "".join(c for c in (payment["phone"] or "") if c.isdigit())
        wa_url = f"https://wa.me/{phone}?text={quote('Your PG rent receipt ' + fname + ' is ready. Please attach the downloaded PDF to this chat.') }" if phone else "https://wa.me/"
        st.link_button("Open WhatsApp chat", wa_url)
        email_setup_panel()

elif page == "Payment history & receipts":
    st.subheader("All recorded payments")
    data = payments_frame()
    if data.empty:
        st.info("No payments recorded yet.")
    else:
        st.dataframe(data.drop(columns=["email","phone"]).rename(columns={"receipt_id":"Receipt #","student":"Student","room":"Room","amount":"Amount ₹","paid_on":"Paid on","rent_month":"Rent month","method":"Method","note":"Note"}), width="stretch", hide_index=True, alt="Rent payment history and receipt references")
        opts = data.to_dict("records")
        choice = st.selectbox("Choose a receipt", opts, format_func=lambda x: f"PG-{int(x['receipt_id']):06d} · {x['student']} · ₹{x['amount']:,.2f}")
        pid = int(choice["receipt_id"])
        pdf = receipt_pdf(get_payment(pid))
        st.download_button("Download / print PDF receipt", pdf, f"PG-{pid:06d}.pdf", "application/pdf")
        email_to = st.text_input("Email receipt to", value=choice["email"] or "", key="history_email")
        if st.button("Send selected receipt by email"):
            try:
                send_email(email_to, f"PG rent receipt PG-{pid:06d}", f"Attached is the rent receipt for {choice['rent_month']}.", pdf, f"PG-{pid:06d}.pdf")
                st.success("Email sent.")
            except EmailNotConfiguredError as e:
                st.error(str(e))
            except Exception:
                st.error("The email could not be sent. Check the SMTP host, port and sender credentials in your email settings.")
        phone = "".join(c for c in (choice["phone"] or "") if c.isdigit())
        if phone:
            st.link_button("Open student WhatsApp", f"https://wa.me/{phone}?text={quote('Your PG receipt PG-' + str(pid).zfill(6) + ' is ready. Please attach the downloaded PDF.')}")
        st.download_button("Export all payment history as CSV", data.drop(columns=["email","phone"]).to_csv(index=False).encode("utf-8-sig"), "payment-history.csv", "text/csv")
        email_setup_panel()

else:
    st.subheader("Move-out deposit calculation")
    roster = [dict(r) for r in students()]
    if not roster:
        st.info("Add a student first.")
    else:
        lookup = {r["id"]: r for r in roster}
        selected_id = st.selectbox("Student", list(lookup), format_func=lambda sid: f"{lookup[sid]['name']} · Room {lookup[sid]['room'] or '—'}")
        student = lookup[selected_id]
        with connect() as db:
            deductions = db.execute("SELECT * FROM deductions WHERE student_id=? ORDER BY id DESC", (student["id"],)).fetchall()
        deducted = sum(r["amount"] for r in deductions)
        remaining = max(0.0, student["deposit"] - deducted)
        a,b,c = st.columns(3)
        a.metric("Original deposit", f"₹{student['deposit']:,.2f}")
        b.metric("Deductions recorded", f"₹{deducted:,.2f}")
        c.metric("Refund estimate", f"₹{remaining:,.2f}")
        st.caption("Add documented deductions below. This is a tracking estimate; confirm final charges with the student.")
        with st.form("deduction"):
            reason = st.text_input("Deduction reason")
            amount = st.number_input("Deduction amount (₹)", min_value=0.0, step=100.0)
            if st.form_submit_button("Add deduction"):
                if not reason.strip() or amount <= 0:
                    st.error("Enter a reason and an amount greater than zero.")
                elif amount > remaining:
                    st.error("Deduction exceeds the remaining deposit.")
                else:
                    with connect() as db:
                        db.execute("INSERT INTO deductions(student_id,amount,reason,recorded_on) VALUES(?,?,?,?)", (student["id"], amount, reason.strip(), date.today().isoformat()))
                    st.success("Deduction recorded.")
                    st.rerun()
        if deductions:
            st.dataframe(pd.DataFrame([dict(r) for r in deductions]).rename(columns={"amount":"Amount ₹","reason":"Reason","recorded_on":"Date","id":"ID","student_id":"Student ID"}), width="stretch", hide_index=True, alt="Move-out deductions recorded for the selected student")
