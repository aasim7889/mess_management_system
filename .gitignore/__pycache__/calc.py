"""Billing, stock, daily summary, and audit math matching the hostel's registers.

Student bill       = billable days x flat rate per day   (e.g. 15 days x Rs 84)
Balance due        = max(0, bill - (advance + paid for that month))
Advance left       = max(0, (advance + paid) - bill)
Vendor unpaid      = total vendor bill - payments made
Closing stock      = opening + purchased - used
Actual cost / day  = month's purchases / total student-days present
"""
import calendar
from datetime import date, datetime

DUE_DAY = 15            # a month's bill is overdue after the 15th of the following month
SPIKE_PCT = 20          # flag a price rise of this much or more
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def month_end(month):
    y, m = map(int, month.split("-"))
    return f"{month}-{calendar.monthrange(y, m)[1]:02d}"


def months_available(db):
    rows = db.execute(
        "SELECT substr(date,1,7) m FROM attendance UNION "
        "SELECT substr(date,1,7) FROM purchases UNION "
        "SELECT month FROM billing UNION "
        "SELECT COALESCE(for_month, substr(date,1,7)) FROM payments ORDER BY m"
    ).fetchall()
    return [r["m"] for r in rows if r["m"]]


def month_rate(db, month):
    """-> (spend, student_days, flat_rate, actual_cost_per_day)"""
    spend = db.execute("SELECT COALESCE(SUM(amount),0) FROM purchases "
                       "WHERE substr(date,1,7)=?", (month,)).fetchone()[0]
    days = db.execute("SELECT COALESCE(SUM(present),0) FROM attendance "
                      "WHERE substr(date,1,7)=?", (month,)).fetchone()[0]
    r = db.execute("SELECT rate FROM month_rates WHERE month=?", (month,)).fetchone()
    actual = spend / days if days else 0.0
    return spend, days, (r["rate"] if r else actual), actual


def overdue(month):
    y, m = map(int, month.split("-"))
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return date.today() > date(y, m, DUE_DAY)


def student_rows(db, month):
    """One dict per student who has attendance, a bill, or money for this month."""
    rate = month_rate(db, month)[2]
    rows = db.execute("""
        SELECT s.id, s.roll_no, s.name, s.batch, s.dept, s.active,
          (SELECT COALESCE(SUM(present),0) FROM attendance a
             WHERE a.student_id=s.id AND substr(a.date,1,7)=:m) AS days_present,
          (SELECT billable_days FROM billing b WHERE b.student_id=s.id AND b.month=:m) AS billable,
          (SELECT COALESCE(SUM(amount),0) FROM payments p
             WHERE p.student_id=s.id AND COALESCE(p.for_month, substr(p.date,1,7))=:m) AS paid
        FROM students s ORDER BY s.roll_no""", {"m": month}).fetchall()
    late = overdue(month)
    out = []
    for r in rows:
        days = r["billable"] if r["billable"] is not None else r["days_present"]
        if not (days or r["paid"] or r["days_present"]):
            continue
        bill = days * rate
        balance = r["paid"] - bill
        due = round(max(0.0, -balance), 2)
        if due < 0.5:
            status = "Paid"
        elif r["paid"] > 0:
            status = "Partial"
        else:
            status = "Unpaid"
        out.append(dict(
            id=r["id"], roll_no=r["roll_no"], name=r["name"], batch=r["batch"],
            dept=r["dept"], days_present=r["days_present"], days=days,
            bill=round(bill, 2), paid=round(r["paid"], 2),
            due=due, advance_left=round(max(0.0, balance), 2),
            status=status, overdue=due >= 0.5 and late,
        ))
    return out


def stock_summary(db, month):
    start, end = f"{month}-01", month_end(month)
    out = []
    for it in db.execute("SELECT * FROM items WHERE is_stock=1 ORDER BY name"):
        def total(table, where, params):
            return db.execute(f"SELECT COALESCE(SUM(qty),0) FROM {table} WHERE item_id=? AND {where}",
                              (it["id"], *params)).fetchone()[0]
        opening = (it["opening_stock"] + total("purchases", "date<?", (start,))
                   - total("usage", "date<?", (start,)))
        bought = total("purchases", "date BETWEEN ? AND ?", (start, end))
        used = total("usage", "date BETWEEN ? AND ?", (start, end))
        left = opening + bought - used
        out.append(dict(
            id=it["id"], name=it["name"], unit=it["unit"], opening=opening,
            bought=bought, used=used, left=left, min_stock=it["min_stock"],
            low=left < it["min_stock"],
        ))
    return out


def vendor_unpaid(db):
    rows = db.execute("""
        SELECT v.id, v.name,
          COALESCE((SELECT SUM(amount) FROM purchases WHERE vendor_id=v.id),0) AS billed,
          COALESCE((SELECT SUM(amount) FROM vendor_payments WHERE vendor_id=v.id),0) AS paid
        FROM vendors v ORDER BY v.name""").fetchall()
    return [dict(id=r["id"], name=r["name"], billed=round(r["billed"], 2),
                 paid=round(r["paid"], 2), unpaid=round(r["billed"] - r["paid"], 2))
            for r in rows]


def price_spikes(db, month):
    """Flag >= SPIKE_PCT item rate jumps vs prior month OR within the same month."""
    out = []
    for it in db.execute("SELECT id, name, unit FROM items"):
        rows = db.execute(
            "SELECT substr(date,1,7) m, SUM(amount)/SUM(qty) r FROM purchases "
            "WHERE item_id=? AND qty>0 AND substr(date,1,7)<=? GROUP BY m ORDER BY m",
            (it["id"], month)).fetchall()
        if len(rows) >= 2 and rows[-1]["m"] == month and rows[-2]["r"] > 0:
            old, new = rows[-2]["r"], rows[-1]["r"]
            if (new - old) / old * 100 >= SPIKE_PCT:
                out.append(dict(name=it["name"], unit=it["unit"], old=old, new=new))
                continue
        # Also detect intra-month price jumps (e.g. Tomato Rs 30 -> Rs 42.50 within the same month)
        mrows = db.execute(
            "SELECT date, rate FROM purchases WHERE item_id=? AND qty>0 AND rate>0 "
            "AND substr(date,1,7)=? ORDER BY date, id",
            (it["id"], month)).fetchall()
        if len(mrows) >= 2:
            first_rate = mrows[0]["rate"]
            later_max = max(r["rate"] for r in mrows[1:])
            if first_rate > 0 and (later_max - first_rate) / first_rate * 100 >= SPIKE_PCT:
                out.append(dict(name=it["name"], unit=it["unit"], old=first_rate, new=later_max))
    return out


def category_spend(db, month):
    rows = db.execute("""
        SELECT COALESCE(NULLIF(TRIM(i.category),''), 'Other') AS category,
               ROUND(SUM(p.amount), 2) AS total,
               COUNT(*) AS lines
        FROM purchases p JOIN items i ON i.id=p.item_id
        WHERE substr(p.date,1,7)=?
        GROUP BY category ORDER BY total DESC""", (month,)).fetchall()
    return [dict(r) for r in rows]


def monthly_comparison(db):
    """Per-month totals for multi-month expense & billing comparison."""
    out = []
    for m in months_available(db):
        spend, days, rate, _ = month_rate(db, m)
        students = student_rows(db, m)
        billed = round(sum(s["bill"] for s in students), 2)
        collected = round(sum(s["paid"] for s in students), 2)
        out.append(dict(
            month=m, spend=round(spend, 2), billed=billed,
            collected=collected, days=days, rate=rate,
            expense=round(spend if spend > 0 else billed, 2),
        ))
    return out


def daily_ledger(db, month):
    """Day-by-day purchases vs vendor payments for the month (matches Daily Summary sheet)."""
    rows = db.execute("""
        SELECT d,
          COALESCE((SELECT SUM(amount) FROM purchases WHERE date=d),0) AS purchases,
          COALESCE((SELECT SUM(amount) FROM vendor_payments WHERE date=d),0) AS paid
        FROM (
          SELECT date d FROM purchases WHERE substr(date,1,7)=:m
          UNION
          SELECT date d FROM vendor_payments WHERE substr(date,1,7)=:m
        ) ORDER BY d DESC""", {"m": month}).fetchall()
    return [dict(date=r["d"], purchases=round(r["purchases"], 2),
                 paid=round(r["paid"], 2), net=round(r["purchases"] - r["paid"], 2))
            for r in rows]


def daily_summary(db, day):
    """All daily operational data for a single YYYY-MM-DD date."""
    present_count = db.execute(
        "SELECT COUNT(*) FROM attendance WHERE date=? AND present=1", (day,)).fetchone()[0]
    active_count = db.execute("SELECT COUNT(*) FROM students WHERE active=1").fetchone()[0]
    purchases = db.execute("""
        SELECT p.id, v.name vendor, i.name item, i.unit, p.qty, p.rate, p.amount, p.invoice_no
        FROM purchases p JOIN vendors v ON v.id=p.vendor_id JOIN items i ON i.id=p.item_id
        WHERE p.date=? ORDER BY p.id DESC""", (day,)).fetchall()
    v_pays = db.execute("""
        SELECT vp.id, v.name vendor, vp.amount, vp.mode, vp.reference
        FROM vendor_payments vp JOIN vendors v ON v.id=vp.vendor_id
        WHERE vp.date=? ORDER BY vp.id DESC""", (day,)).fetchall()
    s_pays = db.execute("""
        SELECT p.id, s.roll_no, s.name, p.amount, p.mode, p.for_month
        FROM payments p JOIN students s ON s.id=p.student_id
        WHERE p.date=? ORDER BY p.id DESC""", (day,)).fetchall()
    usage = db.execute("""
        SELECT u.id, i.name item, i.unit, u.qty
        FROM usage u JOIN items i ON i.id=u.item_id
        WHERE u.date=? ORDER BY u.id DESC""", (day,)).fetchall()
    weekday = WEEKDAYS[datetime.strptime(day, "%Y-%m-%d").weekday()]
    menu_rows = db.execute("SELECT meal, items FROM menu WHERE day=?", (weekday,)).fetchall()
    menu_today = {r["meal"]: r["items"] for r in menu_rows}
    return dict(
        date=day, weekday=weekday, present_count=present_count, active_count=active_count,
        purchases=purchases, spend_today=sum(r["amount"] for r in purchases),
        vendor_payments=v_pays, vpaid_today=sum(r["amount"] for r in v_pays),
        student_payments=s_pays, spaid_today=sum(r["amount"] for r in s_pays),
        usage=usage, menu_today=menu_today,
    )


def recalc_billing(db, month, mode="exact"):
    """Populate/update billing.billable_days from daily attendance for `month`."""
    rows = db.execute("""
        SELECT s.id, COALESCE(SUM(a.present),0) AS dp
        FROM students s
        LEFT JOIN attendance a ON a.student_id=s.id AND substr(a.date,1,7)=?
        WHERE s.active=1 OR EXISTS(
            SELECT 1 FROM attendance a2 WHERE a2.student_id=s.id AND substr(a2.date,1,7)=?
        )
        GROUP BY s.id""", (month, month)).fetchall()
    updated = 0
    for r in rows:
        dp = int(r["dp"] or 0)
        if mode == "round5" and dp > 0:
            bd = ((dp + 4) // 5) * 5
        else:
            bd = dp
        db.execute(
            "INSERT INTO billing(student_id,month,days_present,billable_days) VALUES(?,?,?,?) "
            "ON CONFLICT(student_id,month) DO UPDATE SET days_present=excluded.days_present, "
            "billable_days=excluded.billable_days",
            (r["id"], month, dp, bd))
        updated += 1
    db.commit()
    return updated


def student_attendance_days(db, student_id, month):
    rows = db.execute(
        "SELECT date, present FROM attendance WHERE student_id=? AND substr(date,1,7)=? ORDER BY date",
        (student_id, month)).fetchall()
    return [dict(day=int(r["date"][8:]), date=r["date"], present=r["present"]) for r in rows]


def dashboard(db, month):
    students = student_rows(db, month)
    spend, days, rate, actual = month_rate(db, month)
    advance_collected = db.execute(
        "SELECT COALESCE(SUM(amount),0) FROM payments WHERE COALESCE(for_month, substr(date,1,7))=?",
        (month,)).fetchone()[0]
    unpaid = vendor_unpaid(db)
    stock = stock_summary(db, month)
    owing = [s for s in students if s["due"] >= 0.5]
    total_billed = round(sum(s["bill"] for s in students), 2)
    alerts = []
    for v in unpaid:
        if v["unpaid"] > 0.5:
            alerts.append(("Unpaid bill", f"{v['name']} has \u20b9{v['unpaid']:,.0f} pending."))
        elif v["unpaid"] < -0.5:
            alerts.append(("Payment without a bill", f"{v['name']} was paid \u20b9{-v['unpaid']:,.0f} "
                                                     f"more than the purchases recorded for them."))
    for p in price_spikes(db, month):
        alerts.append(("Price spike", f"{p['name']} rose from \u20b9{p['old']:.0f} to "
                                      f"\u20b9{p['new']:.0f}/{p['unit']}."))
    for s in stock:
        if s["low"]:
            alerts.append(("Low stock", f"{s['name']} at {s['left']:g} {s['unit']} "
                                        f"(min {s['min_stock']:g})."))
    if owing:
        late = overdue(month)
        alerts.append(("Overdue accounts" if late else "Dues pending",
                       f"{len(owing)} students owe \u20b9{sum(s['due'] for s in owing):,.0f}"
                       + (f", past the {DUE_DAY}th." if late else f"; due by the {DUE_DAY}th of next month.")))
    if days and rate and actual > rate:
        alerts.append(("Rate below cost", f"Actual cost is \u20b9{actual:.2f}/student-day "
                                          f"against a charge of \u20b9{rate:.2f}."))
    return dict(
        advance_collected=round(advance_collected, 2),
        advance_left=round(sum(s["advance_left"] for s in students), 2),
        balance_due=round(sum(s["due"] for s in students), 2),
        net_balance_due=round(total_billed - advance_collected, 2),
        total_billed=total_billed,
        unpaid_vendor=round(sum(v["unpaid"] for v in unpaid), 2),
        rate=rate, actual=actual, spend=round(spend, 2), days=days,
        defaulters=len(owing), total_students=len(students),
        alerts=alerts, stock=stock, categories=category_spend(db, month),
    )
