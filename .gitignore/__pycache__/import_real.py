"""Import the REAL hostel registers (the two workbooks) into the database.

    python import_real.py --register "<link or .xlsx>" --attendance "<link or .xlsx>" --reset

  --register    "Boys Hostel North Campus Mess Audit Register"
                (Student Master, Student Advances, Monthly Bill, Purchase Register,
                 Vendor Payments, Dashboard)
  --attendance  "MESS ATTENDANCE 2026"  (one tab per month, P/A per day)

A Google link works if the sheet is shared as "Anyone with the link can view".
Otherwise use File > Download > Microsoft Excel (.xlsx) and pass the file path.
"""
import argparse, difflib, io, os, re, sys, urllib.request, urllib.error
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date, datetime

import openpyxl

import calc
from db import init_db, DB_PATH

YEAR = 2026
MONTH_NUM = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
             "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
LOG = []

# Normalize obvious item spelling duplicates from manual registers so charts & price spikes stay accurate.
ITEM_ALIASES = {
    "tamato": ("Tomato", "kg"),
    "tamator": ("Tomato", "kg"),
    "patato": ("Potato", "kg"),
    "potato": ("Potato", "kg"),
    "shalgum": ("Shalgam", "kg"),
    "shalgam": ("Shalgam", "kg"),
    "shumla": ("Shimla", "kg"),
    "shimla": ("Shimla", "kg"),
    "lessan": ("Lessan", "kg"),
    "monng green": ("Moong Green", "kg"),
    "refinied oil 15l can": ("Refined Oil 15L Can", "can"),
    "fortien oil 5l can": ("Fortune Oil 5L Can", "can"),
    "salt 1 bag": ("Salt 1 Bag", "bag"),
    "channa 1 bag": ("Channa 1 Bag", "kg"),
    "rajma 1 bag": ("Rajma 1 Bag", "kg"),
    "chola 1 bag": ("Chola 1 Bag", "kg"),
    "tea red lebel - 500g": ("Tea Red Label 500g", "pkt"),
    "gas cylinder": ("Gas Cylinder", "cyl"),
    "gas": ("Gas Cylinder", "cyl"),
    "eggs - try": ("Eggs Tray", "tray"),
    "eggs try": ("Eggs Tray", "tray"),
    "egg try": ("Eggs Tray", "tray"),
    "nutri - box": ("Nutri Box", "box"),
    "nutri-box": ("Nutri Box", "box"),
    "nutry - box": ("Nutri Box", "box"),
    "nutri box": ("Nutri Box", "box"),
    "soap": ("Soap", "pcs"),
}

# Pantry / dry-store items tracked in inventory with default minimum stock alerts.
STOCK_DEFAULTS = {
    "rice": ("bag", 3.0),
    "refined oil 15l can": ("can", 2.0),
    "fortune oil 5l can": ("can", 2.0),
    "channa 1 bag": ("kg", 10.0),
    "rajma 1 bag": ("kg", 10.0),
    "chola 1 bag": ("kg", 10.0),
    "moong green": ("kg", 5.0),
    "sugar": ("kg", 10.0),
    "tea red label 500g": ("pkt", 2.0),
    "haldi": ("kg", 2.0),
    "mirchi": ("kg", 2.0),
    "salt 1 bag": ("bag", 1.0),
    "garam masala": ("kg", 1.0),
    "zeera": ("kg", 1.0),
    "nutri box": ("box", 2.0),
    "gas cylinder": ("cyl", 2.0),
}

REAL_MENU = [
    ("Mon", "lunch", "Tomato + Shimla"),
    ("Mon", "dinner", "Chicken + Onion"),
    ("Tue", "lunch", "Potato + Onion"),
    ("Tue", "dinner", "Rajma + Gogji"),
    ("Wed", "lunch", "Mixed Veg"),
    ("Wed", "dinner", "Palak + Aaloo"),
    ("Thu", "lunch", "Tomato + Nutri"),
    ("Thu", "dinner", "Moong + Masoor"),
    ("Fri", "lunch", "Potato + Onion"),
    ("Fri", "dinner", "Chhola + Egg"),
    ("Sat", "lunch", "Moong + Masoor"),
    ("Sat", "dinner", "Chicken + Palak / Seasonal Vegetable"),
    ("Sun", "lunch", "Tomato + Nutri"),
    ("Sun", "dinner", "Rajma + Gogji"),
]


def warn(msg):
    LOG.append(msg)


def open_workbook(src):
    m = re.search(r"/d/([\w-]+)", src) or (re.fullmatch(r"([\w-]{25,})", src) and re.match(r"(.*)", src))
    if not os.path.exists(src) and m:
        url = f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=xlsx"
        try:
            data = urllib.request.urlopen(url, timeout=60).read()
        except urllib.error.HTTPError as e:
            sys.exit(f"Google refused the download ({e.code}). Share the sheet as 'Anyone with the link "
                     f"can view', or download it as .xlsx and pass the file path instead.")
        if data[:2] != b"PK":
            sys.exit("Google returned a sign-in page, not a spreadsheet. Share the sheet with "
                     "'Anyone with the link', or download it as .xlsx and pass the file path.")
        return openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    if not os.path.exists(src):
        sys.exit(f"File not found: {src}")
    return openpyxl.load_workbook(src, data_only=True)


def sheet(wb, name):
    for ws in wb.worksheets:
        if ws.title.strip().lower() == name.lower():
            return ws
    return None


def txt(v):
    return "" if v is None else str(v).strip()


def num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if s in ("", "-", "\u2013"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[^\d.\-]", "", s)
    try:
        x = float(s)
    except ValueError:
        return None
    return -abs(x) if neg else x


def day_in(month, v):
    """Register dates are bare day numbers; real dates are kept as they are."""
    if isinstance(v, (datetime, date)):
        return v.date().isoformat() if isinstance(v, datetime) else v.isoformat()
    d = num(v)
    if d is None:
        return None
    y, m = map(int, month.split("-"))
    d = int(d)
    return f"{month}-{d:02d}" if 1 <= d <= monthrange(y, m)[1] else None


def read_table(ws, key):
    """Rows below the header row that contains `key`, as {lower header: value}."""
    rows = list(ws.iter_rows(values_only=True))
    for i, row in enumerate(rows[:15]):
        if any(txt(c).lower() == key for c in row):
            heads = [txt(c).lower() for c in row]
            for r in rows[i + 1:]:
                if any(c not in (None, "") for c in r):
                    yield {h: v for h, v in zip(heads, r) if h}
            return
    warn(f"Sheet '{ws.title}': header '{key}' not found")


def norm(name):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", name.lower())).strip()


def same_person(a, b):
    """Strict spelling match: avoid merging different people who share a surname."""
    ta, tb = a.split(), b.split()
    if not ta or not tb:
        return False
    if a == b:
        return True
    # One is a clean token-subset of the other (e.g. 'Showkat Ahmad' vs 'Showkat Ahmad Pal')
    if set(ta) <= set(tb) or set(tb) <= set(ta):
        return True
    # Otherwise require same word count (or >=2) AND high similarity on BOTH first and last token
    if difflib.SequenceMatcher(None, ta[0], tb[0]).ratio() < 0.78:
        return False
    if len(ta) > 1 and len(tb) > 1 and difflib.SequenceMatcher(None, ta[-1], tb[-1]).ratio() < 0.78:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


class Students:
    def __init__(self, db):
        self.db = db
        self.by_code, self.by_name = {}, {}

    def add(self, code, name, batch="", dept="", active=1):
        cur = self.db.execute("INSERT INTO students(roll_no,name,batch,dept,active) VALUES(?,?,?,?,?)",
                              (code, name, batch, dept, active))
        self.by_code[code] = cur.lastrowid
        self.by_name.setdefault(norm(name), cur.lastrowid)
        return cur.lastrowid

    def find(self, name, code=None, create=None):
        if code and code in self.by_code:
            return self.by_code[code]
        n = norm(name)
        if n in self.by_name:
            return self.by_name[n]
        toks = set(n.split())
        subset = [i for k, i in self.by_name.items() if toks and (toks <= set(k.split()) or set(k.split()) <= toks)]
        if len(set(subset)) == 1:
            return subset[0]
        matches = [(k, i) for k, i in self.by_name.items() if same_person(n, k)]
        if len({i for _, i in matches}) == 1:
            best_k, best_i = matches[0]
            warn(f"Matched '{name}' to '{best_k}' by similar spelling")
            return best_i
        return create(name, code) if create else None


def load_students(db, reg):
    st = Students(db)
    ws = sheet(reg, "Student Master")
    pairs = defaultdict(set)                # id -> set of names seen in other tabs, to repair duplicate IDs
    for tab, idk, nk in (("Student Advances", "student id", "student name"),
                         ("Monthly Bill", "student id", "student name")):
        w = sheet(reg, tab)
        if w:
            for r in read_table(w, "transaction id" if tab == "Student Advances" else "student id"):
                if txt(r.get(idk)) and txt(r.get(nk)):
                    pairs[txt(r[idk]).upper()].add(txt(r.get(nk)))
    master = list(read_table(ws, "student id"))
    master_codes = {txt(r["student id"]).upper() for r in master if txt(r.get("student id"))}
    for r in master:
        code, name = txt(r.get("student id")).upper(), txt(r.get("student name"))
        if not code or not name:
            continue
        if code in st.by_code:
            fix = next((c for c, names in pairs.items() if c not in master_codes
                        and any(same_person(norm(nm), norm(name)) for nm in names)), None)
            new = fix or f"{code}-2"
            warn(f"Student ID {code} is used twice in Student Master ({name}); imported as {new}")
            master_codes.add(new)
            code = new
        b = r.get("batch")
        st.add(code, name, txt(int(b)) if isinstance(b, float) and b == int(b) else txt(b),
               txt(r.get("department")), 0 if txt(r.get("active?")).lower() == "no" else 1)
    return st


def load_register(db, st, reg):
    bill_month, default_rate = "2026-11", None
    ws = sheet(reg, "Monthly Bill")
    if ws:
        for row in ws.iter_rows(min_row=1, max_row=8, values_only=True):
            cells = [txt(c) for c in row]
            for i, c in enumerate(cells):
                if c.lower().startswith("billing month"):
                    nxt = next((x for x in cells[i + 1:] if x), "")
                    try:
                        bill_month = datetime.strptime(nxt, "%B %Y").strftime("%Y-%m")
                    except ValueError:
                        warn(f"Could not read billing month '{nxt}', using {bill_month}")
                if c.lower().startswith("default rate"):
                    default_rate = next((num(x) for x in row[i + 1:] if num(x) is not None), None)
        if default_rate:
            db.execute("INSERT OR REPLACE INTO month_rates VALUES(?,?)", (bill_month, default_rate))
        for r in read_table(ws, "student id"):
            code = txt(r.get("student id")).upper()
            sid = st.by_code.get(code) or st.find(txt(r.get("student name")))
            days = num(r.get("days present"))
            if not sid or days is None:
                continue
            rate = num(r.get("rate / day (\u20b9)"))
            if rate and default_rate and abs(rate - default_rate) > 0.01:
                warn(f"{code}: rate {rate} differs from default {default_rate} (default used)")
            db.execute("INSERT OR REPLACE INTO billing VALUES(?,?,?,?)", (sid, bill_month, 0, days))

    ws = sheet(reg, "Student Advances")
    if ws:
        for r in read_table(ws, "transaction id"):
            amt = num(r.get("amount received"))
            if amt is None:
                continue
            name, code = txt(r.get("student name")), txt(r.get("student id")).upper()
            sid = st.find(name, code, create=lambda n, c: st.add(c or f"NEW-{len(st.by_code)+1}", n))
            if code and code not in st.by_code:
                warn(f"{txt(r.get('transaction id'))}: ID {code} not in Student Master; matched by name to {name}")
            d = day_in(bill_month, r.get("date"))
            if not (sid and d):
                warn(f"Skipped advance {txt(r.get('transaction id'))} ({name}): no student/date")
                continue
            db.execute("""INSERT INTO payments(student_id,date,amount,kind,for_month,txn_id,mode,reference,remarks)
                          VALUES(?,?,?,?,?,?,?,?,?)""",
                       (sid, d, amt, "advance", bill_month, txt(r.get("transaction id")),
                        txt(r.get("payment mode")), txt(r.get("reference / utr")), txt(r.get("remarks"))))

    vendors = {}

    def vendor(name):
        key = name.strip().lower()
        if key not in vendors:
            nice = name.strip() if name.strip() != name.strip().lower() else name.strip().title()
            vendors[key] = db.execute("INSERT INTO vendors(name) VALUES(?)", (nice,)).lastrowid
        return vendors[key]

    items = {}

    def item(raw_name, raw_unit, cat):
        key_raw = raw_name.strip().lower()
        canonical, alias_unit = ITEM_ALIASES.get(key_raw, (raw_name.strip(), None))
        key = canonical.lower()
        if key not in items:
            stock_info = STOCK_DEFAULTS.get(key)
            if stock_info:
                unit, min_stock, is_stock = stock_info[0], stock_info[1], 1
            else:
                unit = alias_unit or ("" if raw_unit in ("", "1") else raw_unit)
                min_stock, is_stock = 0.0, 0
            items[key] = db.execute(
                "INSERT INTO items(name,unit,min_stock,opening_stock,is_stock,category) VALUES(?,?,?,?,?,?)",
                (canonical, unit or "kg", min_stock, 0.0, is_stock, cat)).lastrowid
        return items[key]

    ws = sheet(reg, "Purchase Register")
    if ws:
        for r in read_table(ws, "purchase id"):
            name = txt(r.get("item / description"))
            qty, rate, amt = num(r.get("quantity")), num(r.get("unit rate (\u20b9)")), num(r.get("line amount (\u20b9)"))
            if not name or (amt is None and (qty is None or rate is None)):
                continue
            if amt is None:
                amt = round(qty * rate, 2)
            if qty is None:
                qty, rate = 1.0, amt
            if rate is None:
                rate = amt / qty if qty else amt
            d = day_in(bill_month, r.get("purchase date"))
            v = txt(r.get("vendor / shop")) or txt(r.get("vendor bill id")) or "Unknown"
            if not d:
                warn(f"Skipped purchase {txt(r.get('purchase id'))}: bad date")
                continue
            u = txt(r.get("unit"))
            db.execute("""INSERT INTO purchases(date,vendor_id,item_id,qty,rate,amount,purchase_id,invoice_no)
                          VALUES(?,?,?,?,?,?,?,?)""",
                       (d, vendor(v), item(name, "" if u in ("", "1") else u, txt(r.get("category"))),
                        qty, rate, amt, txt(r.get("purchase id")), txt(r.get("invoice no."))))

    ws = sheet(reg, "Vendor Payments")
    if ws:
        for r in read_table(ws, "transaction id"):
            amt, v = num(r.get("amount paid (\u20b9)")), txt(r.get("vendor bill id"))
            d = day_in(bill_month, r.get("payment date"))
            if amt is None or not v or not d:
                continue
            db.execute("""INSERT INTO vendor_payments(vendor_id,date,amount,txn_id,mode,reference,remarks)
                          VALUES(?,?,?,?,?,?,?)""",
                       (vendor(v), d, amt, txt(r.get("transaction id")), txt(r.get("payment mode")),
                        txt(r.get("utr / cheque / receipt no.")), txt(r.get("remarks"))))
    return bill_month


def load_attendance(db, st, att, bill_month):
    n_old = [0]

    def make_old(name, code):
        n_old[0] += 1
        return st.add(f"ATT-{len(st.by_code)+1:03d}", name, "", "", 0)

    for ws in att.worksheets:
        mnum = MONTH_NUM.get(ws.title.strip().lower()[:3])
        if not mnum:
            warn(f"Attendance tab '{ws.title}' is not a month; skipped")
            continue
        month = f"{YEAR}-{mnum:02d}"
        rows = list(ws.iter_rows(values_only=True))
        hi = next((i for i, r in enumerate(rows[:10]) if len(r) > 1 and txt(r[1]).lower() == "name"), None)
        if hi is None:
            warn(f"Attendance tab '{ws.title}': no 'Name' header found")
            continue
        daycols, named = {}, {}
        for ci, c in enumerate(rows[hi]):
            h = txt(c).lower()
            if ci >= 4 and re.fullmatch(r"\d{1,2}", h if not isinstance(c, (int, float)) else str(int(c))):
                daycols[ci] = int(h if not isinstance(c, (int, float)) else int(c))
            elif h:
                named[h] = ci
        col = lambda r, *keys: next((r[named[k]] for k in keys if k in named and named[k] < len(r)), None)
        rates, n_students, n_marks, n_adv = [], 0, 0, 0
        for r in rows[hi + 1:]:
            name = txt(r[1]) if len(r) > 1 else ""
            if not name or name.lower().startswith("total"):
                continue
            sid = st.find(name, create=make_old)
            for ci, d in daycols.items():
                v = txt(r[ci]).upper() if ci < len(r) else ""
                iso = day_in(month, d)
                if v in ("P", "A") and iso:
                    db.execute("INSERT OR REPLACE INTO attendance(student_id,date,present) VALUES(?,?,?)",
                               (sid, iso, 1 if v == "P" else 0))
                    n_marks += 1
            n_students += 1
            if month != bill_month:
                billable = num(col(r, "round off"))
                if billable is None:
                    billable = num(col(r, "days present"))
                if billable is not None:
                    db.execute("INSERT OR REPLACE INTO billing VALUES(?,?,?,?)", (sid, month, 0, billable))
                adv = num(col(r, "advance"))
                if adv and adv > 0:
                    db.execute("""INSERT INTO payments(student_id,date,amount,kind,for_month,mode,remarks)
                                  VALUES(?,?,?,?,?,?,?)""",
                               (sid, f"{month}-05", adv, "advance", month, "Sheet",
                                f"Imported from {ws.title.strip()} attendance sheet"))
                    n_adv += 1
            rt = num(col(r, "per day"))
            if rt:
                rates.append(rt)
        if rates and month != bill_month:
            db.execute("INSERT OR REPLACE INTO month_rates VALUES(?,?)", (month, Counter(rates).most_common(1)[0][0]))
        print(f"  {ws.title.strip():<10} {n_students:>3} students, {n_marks:>5} daily marks"
              + (f", {n_adv} advances" if n_adv else "")
              + (f", rate Rs {Counter(rates).most_common(1)[0][0]:g}/day" if rates else ""))
    if n_old[0]:
        warn(f"{n_old[0]} names in the attendance tabs are not in Student Master; added as inactive "
             f"(past students) so earlier months stay complete")
    db.execute("""UPDATE billing SET days_present = COALESCE((SELECT SUM(present) FROM attendance a
                  WHERE a.student_id=billing.student_id AND substr(a.date,1,7)=billing.month),0)""")


def reconcile(db, reg, bill_month):
    ws = sheet(reg, "Dashboard")
    if not ws:
        return
    rows = list(ws.iter_rows(values_only=True))
    theirs = {}
    for i, row in enumerate(rows[:20]):
        for j, c in enumerate(row):
            if txt(c) and i + 1 < len(rows) and j < len(rows[i + 1]) and num(rows[i + 1][j]) is not None:
                theirs[txt(c).lower()] = num(rows[i + 1][j])
    d = calc.dashboard(db, bill_month)
    spend = db.execute("SELECT COALESCE(SUM(amount),0) FROM purchases").fetchone()[0]
    paid = db.execute("SELECT COALESCE(SUM(amount),0) FROM vendor_payments").fetchone()[0]
    checks = [("active students", db.execute("SELECT COUNT(*) FROM students WHERE active=1").fetchone()[0]),
              ("student advances received", d["advance_collected"]),
              ("student balance due", d["net_balance_due"]),
              ("total purchases", spend), ("paid to vendors", paid),
              ("vendor outstanding", spend - paid)]
    print("\nCheck against your Dashboard tab:")
    for label, mine in checks:
        t = theirs.get(label)
        if t is None:
            print(f"  ?  {label}: app {mine:,.2f} (no matching figure on Dashboard)")
        else:
            ok = abs(mine - t) < 1
            print(f"  {'OK' if ok else 'DIFF'} {label}: app {mine:,.2f} | sheet {t:,.2f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--register", required=True)
    ap.add_argument("--attendance", required=True)
    ap.add_argument("--reset", action="store_true", help="rebuild the database from scratch")
    a = ap.parse_args()
    if os.path.exists(DB_PATH) and not a.reset:
        sys.exit(f"{DB_PATH} already exists. Add --reset to rebuild it from these workbooks.")
    print("Reading workbooks ...")
    reg, att = open_workbook(a.register), open_workbook(a.attendance)
    db = init_db(reset=True)
    st = load_students(db, reg)
    bill_month = load_register(db, st, reg)
    print(f"Register loaded for billing month {bill_month}. Attendance tabs:")
    load_attendance(db, st, att, bill_month)
    for day, meal, items in REAL_MENU:
        db.execute("INSERT OR IGNORE INTO menu(day,meal,items) VALUES(?,?,?)", (day, meal, items))
    db.commit()
    reconcile(db, reg, bill_month)
    if LOG:
        print("\nThings to check:")
        for m in dict.fromkeys(LOG):
            print("  -", m)
    print("\nDone. Start the app with:  python app.py")


if __name__ == "__main__":
    main()
