"""Mess Management System - Boys Hostel, North Campus."""
import csv
import io
from contextlib import closing
from datetime import date, timedelta
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, Response, abort, g, session
from werkzeug.security import check_password_hash, generate_password_hash

import calc, charts
from db import connect, ensure_auth_schema, get_secret_key, init_db

app = Flask(__name__)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)
with closing(connect()) as _boot_conn:
    ensure_auth_schema(_boot_conn)
    app.secret_key = get_secret_key(_boot_conn)

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MEALS = ["breakfast", "lunch", "dinner"]


def get_db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def close_db(_):
    db = g.pop("db", None)
    if db:
        db.close()


def manager_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        role = session.get("role")
        if role == "manager":
            return fn(*args, **kwargs)
        if role == "student":
            abort(403)
        if request.method != "GET" or request.path.startswith(("/export/", "/chart/")):
            abort(403)
        flash("Please sign in as the mess manager to access this page.")
        return redirect(url_for("manager_login", next=request.full_path.rstrip("?")))
    return wrapper


def student_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if session.get("role") == "student" and session.get("student_id"):
            return fn(*args, **kwargs)
        flash("Please sign in with your Roll No and password.")
        return redirect(url_for("student_portal"))
    return wrapper


@app.errorhandler(403)
def forbidden(_err):
    return render_template("error.html", code=403, title="Access Denied",
                           message="You do not have permission to view this page."), 403


@app.template_filter("inr")
def inr(v):
    return f"\u20b9{v:,.0f}"


@app.template_filter("inr2")
def inr2(v):
    return f"\u20b9{v:,.2f}"


def current_month():
    db = get_db()
    months = calc.months_available(db)
    wanted = request.args.get("month")
    if wanted:
        return wanted
    active_m = db.execute(
        "SELECT MAX(m) FROM (SELECT substr(date,1,7) m FROM purchases UNION SELECT month m FROM month_rates)"
    ).fetchone()[0]
    if active_m:
        return active_m
    return months[-1] if months else date.today().strftime("%Y-%m")


def default_day(db):
    wanted = request.values.get("date")
    if wanted:
        return wanted
    today_iso = date.today().isoformat()
    has_today = db.execute("SELECT 1 FROM attendance WHERE date=? LIMIT 1", (today_iso,)).fetchone()
    if has_today:
        return today_iso
    latest = db.execute("SELECT MAX(date) FROM attendance").fetchone()[0]
    return latest or today_iso


@app.context_processor
def inject():
    return dict(
        month=current_month(),
        months=calc.months_available(get_db()),
        role=session.get("role"),
        session_roll=session.get("roll_no"),
        session_user=session.get("student_name") or session.get("manager_user"),
    )


def num(name):
    try:
        return float(request.form[name])
    except (KeyError, ValueError):
        abort(400, f"'{name}' must be a number")


@app.route("/")
def home():
    if session.get("role") == "student" and session.get("roll_no"):
        return redirect(url_for("student", roll_no=session["roll_no"], month=current_month()))
    return redirect(url_for("student_portal", month=current_month()))


@app.route("/manager")
@manager_required
def dashboard():
    m = current_month()
    return render_template("dashboard.html", d=calc.dashboard(get_db(), m))


@app.route("/manager/login", methods=["GET", "POST"])
def manager_login():
    if session.get("role") == "manager":
        return redirect(url_for("dashboard", month=current_month()))
    if request.method == "POST":
        raw_name = request.form.get("manager_name") or request.form.get("username", "")
        ident = " ".join(raw_name.split()).lower()
        password = request.form.get("password", "")
        db = get_db()
        mgr = db.execute(
            "SELECT id, username, display_name, password_hash FROM managers "
            "WHERE LOWER(username)=? OR LOWER(COALESCE(display_name, ''))=?",
            (ident, ident),
        ).fetchone()
        if mgr and check_password_hash(mgr["password_hash"], password):
            session.clear()
            session["role"] = "manager"
            session["manager_id"] = mgr["id"]
            session["manager_user"] = mgr["display_name"] or mgr["username"]
            next_url = request.form.get("next") or request.args.get("next") or ""
            if next_url.startswith("/") and not next_url.startswith("//"):
                return redirect(next_url)
            return redirect(url_for("dashboard"))
        flash("Invalid manager name or password.")
    return render_template("manager_login.html", next_url=request.args.get("next", ""))


@app.route("/manager/change-password", methods=["POST"])
@manager_required
def manager_change_password():
    db = get_db()
    current_pw = request.form.get("current_password", "")
    new_pw = request.form.get("new_password", "")
    confirm_pw = request.form.get("confirm_password", "")
    mgr = db.execute(
        "SELECT id, password_hash FROM managers WHERE id=? OR LOWER(username)=LOWER(?) LIMIT 1",
        (session.get("manager_id"), session.get("manager_user", "")),
    ).fetchone()
    if not mgr or not check_password_hash(mgr["password_hash"], current_pw):
        flash("Current manager password is incorrect.")
    elif len(new_pw) < 6:
        flash("New manager password must be at least 6 characters.")
    elif new_pw != confirm_pw:
        flash("New passwords do not match.")
    else:
        db.execute("UPDATE managers SET password_hash=? WHERE id=?", (generate_password_hash(new_pw), mgr["id"]))
        db.commit()
        flash("Manager password updated.")
    return redirect(url_for("dashboard", month=current_month()))


@app.route("/manager/reset-student-password", methods=["POST"])
@manager_required
def reset_student_password():
    db = get_db()
    roll = request.form.get("roll_no", "").strip().upper()
    st = db.execute("SELECT id, roll_no FROM students WHERE UPPER(roll_no)=?", (roll,)).fetchone()
    if not st:
        flash("Student roll number not found.")
    else:
        db.execute("UPDATE students SET password_hash=NULL WHERE id=?", (st["id"],))
        db.commit()
        flash(f"Password cleared for {st['roll_no']}. The student can set a new password on next login.")
    return redirect(url_for("ledger", month=request.form.get("month") or current_month()))


@app.route("/logout", methods=["GET", "POST"])
def logout():
    was_manager = session.get("role") == "manager"
    session.clear()
    flash("You have been signed out.")
    return redirect(url_for("manager_login") if was_manager else url_for("student_portal"))


@app.route("/daily")
@manager_required
def daily():
    db = get_db()
    day = default_day(db)
    d_obj = date.fromisoformat(day)
    prev_day = (d_obj - timedelta(days=1)).isoformat()
    next_day = (d_obj + timedelta(days=1)).isoformat()
    att_rows = db.execute("""
        SELECT s.id, s.roll_no, s.name, s.batch, s.dept, COALESCE(a.present,0) present
        FROM students s LEFT JOIN attendance a ON a.student_id=s.id AND a.date=?
        WHERE s.active=1 ORDER BY s.roll_no""", (day,)).fetchall()
    batches = sorted({r["batch"] for r in att_rows if r["batch"]})
    vendors = calc.vendor_unpaid(db)
    all_items = db.execute("SELECT name, unit, category, is_stock FROM items ORDER BY name").fetchall()
    stock_items = [it for it in all_items if it["is_stock"]]
    students = calc.student_rows(db, day[:7])
    all_active = db.execute("SELECT roll_no, name FROM students WHERE active=1 ORDER BY roll_no").fetchall()
    due_map = {s["roll_no"]: s["due"] for s in students}
    return render_template(
        "daily.html",
        day=day, prev_day=prev_day, next_day=next_day,
        summary=calc.daily_summary(db, day),
        att_rows=att_rows, batches=batches,
        vendors=vendors, all_items=all_items, stock_items=stock_items,
        students_select=[dict(roll_no=s["roll_no"], name=s["name"], due=due_map.get(s["roll_no"], 0))
                         for s in all_active],
    )


@app.route("/month-end")
@manager_required
def month_end_report():
    db = get_db()
    m = current_month()
    d = calc.dashboard(db, m)
    rows = calc.student_rows(db, m)
    vendors = [v for v in calc.vendor_unpaid(db) if v["billed"] > 0 or v["paid"] > 0]
    daily_rows = calc.daily_ledger(db, m)
    return render_template("month_end.html", d=d, rows=rows, vendors=vendors, daily_rows=daily_rows)


@app.route("/month-end/rate", methods=["POST"])
@manager_required
def set_month_rate():
    db = get_db()
    m = request.form.get("month") or current_month()
    rate = num("rate")
    db.execute("INSERT OR REPLACE INTO month_rates(month,rate) VALUES(?,?)", (m, rate))
    db.commit()
    flash(f"Daily rate for {m} set to \u20b9{rate:.2f}/day.")
    return redirect(url_for("month_end_report", month=m))


@app.route("/month-end/recalc", methods=["POST"])
@manager_required
def recalc_month_billing():
    db = get_db()
    m = request.form.get("month") or current_month()
    mode = request.form.get("mode", "exact")
    n = calc.recalc_billing(db, m, mode=mode)
    label = "rounded up to 5s" if mode == "round5" else "exact present days"
    flash(f"Recalculated billable days ({label}) for {n} students in {m}.")
    return redirect(url_for("month_end_report", month=m))


@app.route("/export/bills.csv")
@manager_required
def export_bills_csv():
    db = get_db()
    m = current_month()
    rows = calc.student_rows(db, m)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Month", "Roll No", "Student Name", "Batch", "Department",
                "Days Present", "Billable Days", "Monthly Bill", "Advance + Paid",
                "Balance Due", "Advance Left", "Status", "Overdue"])
    for r in rows:
        w.writerow([m, r["roll_no"], r["name"], r["batch"] or "", r["dept"] or "",
                    r["days_present"], r["days"], r["bill"], r["paid"],
                    r["due"], r["advance_left"], r["status"], "Yes" if r["overdue"] else "No"])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=mess_bills_{m}.csv"})


@app.route("/export/purchases.csv")
@manager_required
def export_purchases_csv():
    db = get_db()
    m = current_month()
    rows = db.execute("""SELECT p.date, p.purchase_id, p.invoice_no, v.name vendor, i.name item,
                                i.category, p.qty, i.unit, p.rate, p.amount
                         FROM purchases p JOIN vendors v ON v.id=p.vendor_id JOIN items i ON i.id=p.item_id
                         WHERE substr(p.date,1,7)=? ORDER BY p.date, p.id""", (m,)).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Purchase ID", "Invoice No", "Vendor", "Item", "Category",
                "Quantity", "Unit", "Unit Rate", "Amount"])
    for r in rows:
        w.writerow([r["date"], r["purchase_id"] or "", r["invoice_no"] or "", r["vendor"],
                    r["item"], r["category"] or "", r["qty"], r["unit"], r["rate"], r["amount"]])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=mess_purchases_{m}.csv"})


@app.route("/ledger")
@manager_required
def ledger():
    db = get_db()
    m = current_month()
    q = request.args.get("q", "").strip().lower()
    flt = request.args.get("filter", "all")
    rows = calc.student_rows(db, m)
    if q:
        rows = [r for r in rows if q in r["roll_no"].lower() or q in r["name"].lower()]
    if flt == "due":
        rows = [r for r in rows if r["due"] >= 0.5]
    elif flt == "paid":
        rows = [r for r in rows if r["due"] < 0.5]
    all_students = db.execute("SELECT roll_no, name FROM students WHERE active=1 ORDER BY roll_no").fetchall()
    return render_template("ledger.html", rows=rows, all_students=all_students,
                           q=q, flt=flt, today=date.today().isoformat())


@app.route("/students", methods=["POST"])
@manager_required
def add_student():
    db = get_db()
    try:
        db.execute("INSERT INTO students(roll_no,name,batch,dept) VALUES(?,?,?,?)",
                   (request.form["roll_no"].strip().upper(), request.form["name"].strip(),
                    request.form.get("batch", ""), request.form.get("dept", "")))
        db.commit()
        flash("Student added.")
    except Exception:
        flash("That roll number already exists.")
    return redirect(url_for("ledger"))


@app.route("/payments", methods=["POST"])
@manager_required
def add_payment():
    db = get_db()
    roll = request.form["roll_no"].strip().upper()
    s = db.execute("SELECT id FROM students WHERE UPPER(roll_no)=?", (roll,)).fetchone()
    if not s:
        flash("Roll number not found.")
    else:
        for_month = request.form.get("for_month") or request.form["date"][:7]
        db.execute("INSERT INTO payments(student_id,date,amount,kind,for_month,mode,reference) VALUES(?,?,?,?,?,?,?)",
                   (s["id"], request.form["date"], num("amount"), request.form.get("kind", "advance"),
                    for_month, request.form.get("mode", ""), request.form.get("reference", "").strip()))
        db.commit()
        flash("Payment saved.")
    if request.form.get("next") == "daily":
        return redirect(url_for("daily", date=request.form["date"]))
    return redirect(url_for("ledger", month=for_month if s else current_month()))


@app.route("/student", methods=["GET", "POST"])
def student_portal():
    db = get_db()
    m = current_month()
    if session.get("role") == "student" and session.get("roll_no"):
        return redirect(url_for("student", roll_no=session["roll_no"], month=m))
    if request.method == "POST":
        roll_u = request.form.get("roll_no", "").strip().upper()
        password = request.form.get("password", "")
        st = db.execute(
            "SELECT id, roll_no, name, password_hash FROM students WHERE UPPER(roll_no)=? AND active=1",
            (roll_u,),
        ).fetchone()
        if not st:
            flash("Invalid Roll No or password.")
            return redirect(url_for("student_portal", month=m))
        if st["password_hash"] is None:
            flash("First-time login: please set a password for your account.")
            return redirect(url_for("student_setup", roll_no=st["roll_no"], month=m))
        if not check_password_hash(st["password_hash"], password):
            flash("Invalid Roll No or password.")
            return redirect(url_for("student_portal", month=m))
        session.clear()
        session["role"] = "student"
        session["student_id"] = st["id"]
        session["roll_no"] = st["roll_no"]
        session["student_name"] = st["name"]
        return redirect(url_for("student", roll_no=st["roll_no"], month=m))
    menu_grid = {(r["day"], r["meal"]): r["items"] for r in db.execute("SELECT * FROM menu")}
    return render_template("student_portal.html", grid=menu_grid, days=DAYS, meals=MEALS)


@app.route("/student/setup", methods=["GET", "POST"])
def student_setup():
    db = get_db()
    m = current_month()
    if session.get("role") == "student" and session.get("roll_no"):
        return redirect(url_for("student", roll_no=session["roll_no"], month=m))
    prefill = request.values.get("roll_no", "").strip().upper()
    if request.method == "POST":
        roll_u = request.form.get("roll_no", "").strip().upper()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        st = db.execute(
            "SELECT id, roll_no, name, password_hash FROM students WHERE UPPER(roll_no)=? AND active=1",
            (roll_u,),
        ).fetchone()
        if not st:
            flash("Roll No not found. Please check your Roll No or contact the mess manager.")
            return render_template("student_setup.html", roll_no=roll_u)
        if st["password_hash"] is not None:
            flash("A password is already set for this Roll No. Please sign in or ask the mess manager to reset it.")
            return redirect(url_for("student_portal", month=m))
        if len(password) < 4:
            flash("Password must be at least 4 characters.")
            return render_template("student_setup.html", roll_no=roll_u)
        if password != confirm:
            flash("Passwords do not match.")
            return render_template("student_setup.html", roll_no=roll_u)
        db.execute("UPDATE students SET password_hash=? WHERE id=?", (generate_password_hash(password), st["id"]))
        db.commit()
        session.clear()
        session["role"] = "student"
        session["student_id"] = st["id"]
        session["roll_no"] = st["roll_no"]
        session["student_name"] = st["name"]
        flash("Password set! Welcome to your student portal.")
        return redirect(url_for("student", roll_no=st["roll_no"], month=m))
    return render_template("student_setup.html", roll_no=prefill)


@app.route("/student/change-password", methods=["POST"])
@student_required
def student_change_password():
    db = get_db()
    m = request.form.get("month") or current_month()
    current_pw = request.form.get("current_password", "")
    new_pw = request.form.get("new_password", "")
    confirm_pw = request.form.get("confirm_password", "")
    st = db.execute("SELECT id, roll_no, password_hash FROM students WHERE id=?", (session["student_id"],)).fetchone()
    if not st or not st["password_hash"] or not check_password_hash(st["password_hash"], current_pw):
        flash("Current password is incorrect.")
    elif len(new_pw) < 4:
        flash("New password must be at least 4 characters.")
    elif new_pw != confirm_pw:
        flash("New passwords do not match.")
    else:
        db.execute("UPDATE students SET password_hash=? WHERE id=?", (generate_password_hash(new_pw), st["id"]))
        db.commit()
        flash("Your password has been updated.")
    return redirect(url_for("student", roll_no=session["roll_no"], month=m))


@app.route("/student/<roll_no>")
def student(roll_no):
    role = session.get("role")
    roll_u = roll_no.strip().upper()
    if role == "student":
        if session.get("roll_no", "").upper() != roll_u:
            abort(403)
    elif role != "manager":
        flash("Please sign in to view your student account.")
        return redirect(url_for("student_portal", month=current_month()))
    db = get_db()
    m = current_month()
    row = next((r for r in calc.student_rows(db, m) if r["roll_no"].upper() == roll_u), None)
    if not row:
        st = db.execute("SELECT id, roll_no, name, batch, dept FROM students WHERE UPPER(roll_no)=?", (roll_u,)).fetchone()
        if not st:
            abort(404)
        row = dict(
            id=st["id"], roll_no=st["roll_no"], name=st["name"], batch=st["batch"],
            dept=st["dept"], days_present=0, days=0, bill=0.0, paid=0.0,
            due=0.0, advance_left=0.0, status="Paid", overdue=False,
        )
    pays = db.execute("SELECT date, amount, kind, mode, reference FROM payments WHERE student_id=? "
                      "AND COALESCE(for_month, substr(date,1,7))=? ORDER BY date DESC",
                      (row["id"], m)).fetchall()
    att_days = calc.student_attendance_days(db, row["id"], m)
    rate = calc.month_rate(db, m)[2]
    total_in = row["paid"]
    used_pct = min(100, round(row["bill"] / total_in * 100)) if total_in else 0
    menu_grid = {(r["day"], r["meal"]): r["items"] for r in db.execute("SELECT * FROM menu")}
    return render_template(
        "student.html", s=row, pays=pays, att_days=att_days, rate=rate,
        used_pct=used_pct, grid=menu_grid, days=DAYS, meals=MEALS,
    )


@app.route("/attendance", methods=["GET", "POST"])
@manager_required
def attendance():
    db = get_db()
    day = default_day(db)
    if request.method == "POST":
        for s in db.execute("SELECT id FROM students WHERE active=1"):
            present = 1 if f"p_{s['id']}" in request.form else 0
            db.execute("""INSERT INTO attendance(student_id,date,present) VALUES(?,?,?)
                          ON CONFLICT(student_id,date) DO UPDATE SET present=excluded.present""",
                       (s["id"], day, present))
        db.commit()
        flash(f"Attendance saved for {day}.")
        if request.form.get("next") == "daily":
            return redirect(url_for("daily", date=day))
        return redirect(url_for("attendance", date=day))
    rows = db.execute("""SELECT s.id, s.roll_no, s.name, s.batch, s.dept, COALESCE(a.present,0) present
                         FROM students s LEFT JOIN attendance a ON a.student_id=s.id AND a.date=?
                         WHERE s.active=1 ORDER BY s.roll_no""", (day,)).fetchall()
    batches = sorted({r["batch"] for r in rows if r["batch"]})
    return render_template("attendance.html", rows=rows, day=day, batches=batches)


@app.route("/menu", methods=["GET", "POST"])
@manager_required
def menu():
    db = get_db()
    if request.method == "POST":
        db.execute("INSERT INTO menu(day,meal,items) VALUES(?,?,?) ON CONFLICT(day,meal) "
                   "DO UPDATE SET items=excluded.items",
                   (request.form["day"], request.form["meal"], request.form["items"].strip()))
        db.commit()
        flash("Menu updated.")
        return redirect(url_for("menu"))
    grid = {(r["day"], r["meal"]): r["items"] for r in db.execute("SELECT * FROM menu")}
    return render_template("menu.html", grid=grid, days=DAYS, meals=MEALS)


@app.route("/purchases", methods=["GET", "POST"])
@manager_required
def purchases():
    db = get_db()
    if request.method == "POST":
        f = request.form
        vname = f["vendor"].strip()
        iname = f["item"].strip()
        vendor = db.execute("SELECT id FROM vendors WHERE LOWER(name)=LOWER(?)", (vname,)).fetchone()
        item = db.execute("SELECT id FROM items WHERE LOWER(name)=LOWER(?)", (iname,)).fetchone()
        if not vendor:
            cur = db.execute("INSERT INTO vendors(name) VALUES(?)", (vname,))
            vendor = {"id": cur.lastrowid}
        if not item:
            is_stock = 1 if f.get("is_stock") == "1" else 0
            cur = db.execute("INSERT INTO items(name,unit,is_stock,category) VALUES(?,?,?,?)",
                             (iname, f.get("unit", "kg").strip() or "kg", is_stock, f.get("category", "").strip()))
            item = {"id": cur.lastrowid}
        qty, rate = num("qty"), num("rate")
        db.execute("INSERT INTO purchases(date,vendor_id,item_id,qty,rate,amount,invoice_no) VALUES(?,?,?,?,?,?,?)",
                   (f["date"], vendor["id"], item["id"], qty, rate, round(qty * rate, 2),
                    f.get("invoice_no", "").strip()))
        db.commit()
        flash("Purchase saved.")
        if f.get("next") == "daily":
            return redirect(url_for("daily", date=f["date"]))
        return redirect(url_for("purchases", month=f["date"][:7]))
    m = current_month()
    rows = db.execute("""SELECT p.date, v.name vendor, i.name item, i.category, i.unit, p.qty, p.rate, p.amount, p.invoice_no
                         FROM purchases p JOIN vendors v ON v.id=p.vendor_id JOIN items i ON i.id=p.item_id
                         WHERE substr(p.date,1,7)=? ORDER BY p.date DESC, p.id DESC""", (m,)).fetchall()
    items = db.execute("SELECT name, unit, category FROM items ORDER BY name").fetchall()
    return render_template("purchases.html", rows=rows, vendors=calc.vendor_unpaid(db),
                           items=items, daily_rows=calc.daily_ledger(db, m),
                           today=date.today().isoformat())


@app.route("/vendor-payments", methods=["POST"])
@manager_required
def vendor_payment():
    db = get_db()
    d = request.form["date"]
    db.execute("INSERT INTO vendor_payments(vendor_id,date,amount,mode,reference) VALUES(?,?,?,?,?)",
               (int(request.form["vendor_id"]), d, num("amount"),
                request.form.get("mode", ""), request.form.get("reference", "").strip()))
    db.commit()
    flash("Vendor payment saved.")
    if request.form.get("next") == "daily":
        return redirect(url_for("daily", date=d))
    return redirect(url_for("purchases", month=d[:7]))


@app.route("/stock", methods=["GET", "POST"])
@manager_required
def stock():
    db = get_db()
    if request.method == "POST":
        item = db.execute("SELECT id FROM items WHERE name=?", (request.form["item"],)).fetchone()
        if item:
            db.execute("INSERT INTO usage(date,item_id,qty) VALUES(?,?,?)",
                       (request.form["date"], item["id"], num("qty")))
            db.commit()
            flash("Usage saved.")
        if request.form.get("next") == "daily":
            return redirect(url_for("daily", date=request.form["date"]))
        return redirect(url_for("stock", month=request.form["date"][:7]))
    all_items = db.execute("SELECT id, name, unit, min_stock, opening_stock, is_stock FROM items ORDER BY name").fetchall()
    return render_template("stock.html", rows=calc.stock_summary(db, current_month()),
                           all_items=all_items, today=date.today().isoformat())


@app.route("/stock/config", methods=["POST"])
@manager_required
def stock_config():
    db = get_db()
    item_id = int(request.form["item_id"])
    is_stock = 1 if request.form.get("is_stock") == "1" else 0
    opening = num("opening_stock")
    min_stock = num("min_stock")
    db.execute("UPDATE items SET is_stock=?, opening_stock=?, min_stock=? WHERE id=?",
               (is_stock, opening, min_stock, item_id))
    db.commit()
    flash("Stock settings updated.")
    return redirect(url_for("stock", month=request.form.get("month") or current_month()))


@app.route("/chart/<name>.png")
@manager_required
def chart(name):
    fn = {
        "monthly": charts.monthly_expenses,
        "category": charts.spend_by_category,
        "spend": charts.spend_by_item,
        "meals": charts.meals_per_day,
    }.get(name)
    if not fn:
        abort(404)
    return Response(fn(get_db(), current_month()), mimetype="image/png")


if __name__ == "__main__":
    init_db()
    app.run(debug=True)
