"""Fill the database with SAMPLE (made-up) data to try the app.
For the real hostel data use:  python import_real.py --register ... --attendance ... --reset"""
import random
from datetime import date, timedelta
from db import init_db

random.seed(7)
db = init_db(reset=True)
names = ["Aman","Rahul","Sahil","Imran","Vikas","Bilal","Faizan","Owais","Danish","Tariq",
         "Adnan","Yasir","Irfan","Sajad","Umar","Hilal","Nasir","Shoaib","Zubair","Arif"]
for i, n in enumerate(names):
    db.execute("INSERT INTO students(roll_no,name,batch,dept) VALUES(?,?,?,?)",
               (f"STU-{101+i}", n, "2025", "B.Tech - CSE"))
for v in ("Khan Traders", "Ahmed Gas", "Fresh Veg Mart"):
    db.execute("INSERT INTO vendors(name) VALUES(?)", (v,))
items = [("Rice","kg",1,38,1),("Dal","kg",1,110,1),("Milk","litre",3,55,0),("Tomato","kg",3,28,0),("Gas cylinder","unit",2,1850,0)]
for n,u,_,_,st in items:
    db.execute("INSERT INTO items(name,unit,is_stock,min_stock) VALUES(?,?,?,?)", (n,u,0,0))
for month in ("2026-10", "2026-11"):
    y, m = map(int, month.split("-"))
    db.execute("INSERT INTO month_rates VALUES(?,?)", (month, 84))
    d = date(y, m, 1)
    while d.month == m:
        for sid in range(1, 21):
            db.execute("INSERT INTO attendance VALUES(NULL,?,?,?)", (sid, d.isoformat(), int(random.random() < .75)))
        d += timedelta(days=1)
    for sid in range(1, 21):
        n = db.execute("SELECT SUM(present) FROM attendance WHERE student_id=? AND substr(date,1,7)=?", (sid, month)).fetchone()[0]
        bd = max(10, -(-n // 5) * 5)
        db.execute("INSERT INTO billing VALUES(?,?,?,?)", (sid, month, n, bd))
        db.execute("INSERT INTO payments(student_id,date,amount,kind,for_month,mode) VALUES(?,?,?,?,?,?)",
                   (sid, f"{month}-04", random.choice([bd * 84, bd * 84, 1000, 1500, 500]), "advance", month, "UPI"))
    for k, (n,u,vid,price,_) in enumerate(items):
        rate = price * (1.45 if (n == "Tomato" and month == "2026-11") else 1)
        qty = {"Rice":150,"Dal":50,"Milk":300,"Tomato":60,"Gas cylinder":2}[n]
        db.execute("INSERT INTO purchases(date,vendor_id,item_id,qty,rate,amount) VALUES(?,?,?,?,?,?)",
                   (f"{month}-05", [1,1,3,3,2][k], k + 1, qty, rate, round(qty * rate, 2)))
    for vid in (1, 3):
        t = db.execute("SELECT SUM(amount) FROM purchases WHERE vendor_id=? AND substr(date,1,7)=?", (vid, month)).fetchone()[0]
        db.execute("INSERT INTO vendor_payments(vendor_id,date,amount) VALUES(?,?,?)", (vid, f"{month}-20", t))
db.commit()
print("Sample database created (made-up data).")
