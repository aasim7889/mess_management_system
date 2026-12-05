"""Matplotlib charts, returned as PNG bytes."""
import io
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import calc

INK, GREEN, ACCENT, MUTED = "#17211e", "#14564c", "#c84b26", "#6b7a74"


def _png(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=140, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def _style(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.yaxis.grid(True, color="#e3e7e4", linewidth=0.8)
    ax.set_axisbelow(True)


def monthly_expenses(db, month):
    """Multi-month mess expense / billing comparison bar chart (PPT Slide 05)."""
    rows = [r for r in calc.monthly_comparison(db) if r["expense"] > 0]
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    if rows:
        labels = [r["month"][2:] for r in rows]
        vals = [r["expense"] / 1000.0 for r in rows]
        colors = [ACCENT if r["month"] == month else GREEN for r in rows]
        bars = ax.bar(labels, vals, color=colors, width=0.55)
        for bar, v, r in zip(bars, vals, rows):
            tag = "" if r["spend"] > 0 else "*"
            ax.text(bar.get_x() + bar.get_width() / 2, v + max(vals) * 0.02,
                    f"\u20b9{v:.0f}k{tag}", ha="center", va="bottom", fontsize=7.5, color=INK)
        ax.set_ylabel("Thousand (\u20b9)", color=MUTED, fontsize=8)
        ax.set_ylim(0, max(vals) * 1.18)
        _style(ax)
        ax.set_title("Monthly Mess Expense Comparison (* = billed)", loc="left", fontsize=10, color=INK)
    else:
        ax.text(0.5, 0.5, "No monthly expense data yet", ha="center", color=MUTED)
        ax.axis("off")
        ax.set_title("Monthly Mess Expense Comparison", loc="left", fontsize=10, color=INK)
    return _png(fig)


def spend_by_category(db, month):
    rows = calc.category_spend(db, month)
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    if rows:
        names = [r["category"] for r in rows][::-1]
        vals = [r["total"] for r in rows][::-1]
        ax.barh(names, vals, color=GREEN)
        ax.set_xlabel("Spend (\u20b9)", color=MUTED, fontsize=8)
        ax.xaxis.grid(True, color="#e3e7e4")
        ax.yaxis.grid(False)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.tick_params(colors=MUTED, labelsize=8)
    else:
        ax.text(0.5, 0.5, "No category spend this month", ha="center", color=MUTED)
        ax.axis("off")
    ax.set_title(f"Spend by category, {month}", loc="left", fontsize=10, color=INK)
    return _png(fig)


def spend_by_item(db, month):
    rows = db.execute("""SELECT i.name, SUM(p.amount) t FROM purchases p JOIN items i ON i.id=p.item_id
                         WHERE substr(p.date,1,7)=? GROUP BY i.id ORDER BY t DESC LIMIT 12""",
                      (month,)).fetchall()
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    if rows:
        names = [r["name"] for r in rows][::-1]
        vals = [r["t"] for r in rows][::-1]
        ax.barh(names, vals, color=GREEN)
        ax.set_xlabel("Spend (\u20b9)", color=MUTED, fontsize=8)
        ax.xaxis.grid(True, color="#e3e7e4")
        ax.yaxis.grid(False)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.tick_params(colors=MUTED, labelsize=8)
    else:
        ax.text(0.5, 0.5, "No purchases this month", ha="center", color=MUTED)
        ax.axis("off")
    ax.set_title(f"Top items by spend, {month}", loc="left", fontsize=10, color=INK)
    return _png(fig)


def meals_per_day(db, month):
    rows = db.execute("""SELECT date, SUM(present) n FROM attendance
                         WHERE substr(date,1,7)=? GROUP BY date ORDER BY date""", (month,)).fetchall()
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    if rows:
        days = [int(r["date"][8:]) for r in rows]
        ax.plot(days, [r["n"] for r in rows], color=GREEN, linewidth=2, marker="o", markersize=3)
        ax.set_xlabel("Day of month", color=MUTED, fontsize=8)
        _style(ax)
    else:
        ax.text(0.5, 0.5, "No attendance this month", ha="center", color=MUTED)
        ax.axis("off")
    ax.set_title(f"Students present per day, {month}", loc="left", fontsize=10, color=INK)
    return _png(fig)
