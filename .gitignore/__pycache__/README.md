# Mess Management System (Boys Hostel, North Campus)

Python + Flask + SQLite + Matplotlib. Built around your real hostel registers: students are billed
**billable days x flat daily rate** (₹84/day in November 2026), from day-level P/A attendance.

## Install
```powershell
pip install -r requirements.txt
```

## Load your real data
```powershell
python import_real.py --reset ^
  --register   "path\to\prev_month.xlsx" ^
  --attendance "path\to\attendance_6m.xlsx"
```
Google Sheets links also work directly when shared as "Anyone with the link can view".

## Run
```powershell
python app.py
```
Then open `http://127.0.0.1:5000` in your browser.

## Daily & Month-End Workflow
- **Daily Entry (`/daily`)**: One-stop screen for marking daily attendance (with search, batch filter, and Mark All), logging vendor purchases, recording kitchen stock usage, and logging student/vendor payments.
- **Dashboard (`/`)**: Manager audit view with Advance Collected, Advance Left, Student Balance Due, Unpaid Vendor Bills, Cost/Day vs Actual Cost, Defaulters, Automated Audit Alerts (unpaid bills, price spikes, low stock, overdue accounts), Stock Position, and Matplotlib charts.
- **Month-End Report (`/month-end`)**: Set/update the monthly rate, recalculate billable days from daily attendance (exact or rounded up to 5s), print/save PDF, and download CSV statements (`/export/bills.csv`, `/export/purchases.csv`).
- **Dues Ledger (`/ledger`) & Student Portal (`/student/<roll_no>`)**: Filterable defaulter check plus per-student advance tracker and daily P/A attendance grid.
