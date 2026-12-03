"""Automated weekly sales report -> formatted Excel workbook.

Replaces the manual routine of exporting orders, building pivot tables and
checking stock by hand. One command produces a 5-sheet workbook:

    python -m src.report --orders data/sample_orders.csv --products data/products.csv

By default the report covers the last full Monday-Sunday week in the data and
compares it with the week before.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from . import queries as q
from .etl import load_all

HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")


def last_full_week(latest: date) -> tuple[date, date]:
    """Monday..next Monday (exclusive) of the last complete week on or before `latest`."""
    end = latest - timedelta(days=(latest.weekday() + 1) % 7)  # most recent Sunday
    if end > latest:
        end -= timedelta(days=7)
    start = end - timedelta(days=6)
    return start, end + timedelta(days=1)


def _pct_change(new, old):
    if old in (None, 0) or new is None:
        return None
    return (new - old) / old


def build_summary(con, start: date, end: date) -> pd.DataFrame:
    prev_start, prev_end = start - timedelta(days=7), start
    cur = q.kpis(con, start.isoformat(), end.isoformat())
    prev = q.kpis(con, prev_start.isoformat(), prev_end.isoformat())
    rows = [
        ("Net sales ($)", "net_sales"), ("Orders", "orders"), ("Units sold", "units"),
        ("Average order value ($)", "aov"), ("Discounts given ($)", "discounts"),
        ("Gross profit ($)", "gross_profit"), ("Gross margin", "gross_margin"),
        ("Refunded orders", "refunded_orders"),
    ]
    return pd.DataFrame([
        {"Metric": label, "This week": cur[k], "Last week": prev[k], "Change": _pct_change(cur[k], prev[k])}
        for label, k in rows
    ])


def _style(ws, money_cols=(), pct_cols=()):
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
    for i, col in enumerate(ws.columns, start=1):
        width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 45)
        header = ws.cell(1, i).value
        for c in col[1:]:
            if header in money_cols:
                c.number_format = '"$"#,##0.00'
            elif header in pct_cols:
                c.number_format = "0.0%"
    ws.freeze_panes = "A2"


def generate_report(orders_csv, products_csv=None, out_dir="reports",
                    start: date | None = None, end: date | None = None) -> Path:
    con = load_all(orders_csv, products_csv)
    if start is None or end is None:
        _, hi = q.data_range(con)
        start, end = last_full_week(date.fromisoformat(hi))
    s, e = start.isoformat(), end.isoformat()

    summary = build_summary(con, start, end)
    daily = q.sales_over_time(con, s, e, freq="day")
    products = q.product_performance(con, s, e)
    campaigns = q.campaign_performance(con, s, e)
    inventory = q.inventory_status(con, e)
    reorder = inventory[inventory["reorder_now"]].drop(columns="reorder_now")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"weekly_report_{s}.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        summary.to_excel(xw, sheet_name="Summary", index=False)
        daily.to_excel(xw, sheet_name="Daily Sales", index=False)
        products.to_excel(xw, sheet_name="Products", index=False)
        campaigns.to_excel(xw, sheet_name="Campaigns", index=False)
        reorder.to_excel(xw, sheet_name="Reorder List", index=False)

        ws = xw.sheets["Summary"]
        _style(ws, pct_cols=("Change",))
        for row in ws.iter_rows(min_row=2):
            metric = row[0].value
            fmt = "0.0%" if metric == "Gross margin" else ('"$"#,##0.00' if "$" in metric else "#,##0")
            row[1].number_format = row[2].number_format = fmt
            change = row[3].value
            if isinstance(change, (int, float)):
                good = change >= 0 if metric not in ("Discounts given ($)", "Refunded orders") else change <= 0
                row[3].font = Font(color="1B7F3B" if good else "B42318", bold=True)
        ws.insert_rows(1)
        ws["A1"] = f"Weekly sales report: {s} to {(end - timedelta(days=1)).isoformat()}"
        ws["A1"].font = Font(bold=True, size=14)
        ws.freeze_panes = "A3"
        _style(xw.sheets["Daily Sales"], money_cols=("net_sales", "gross_profit"))
        _style(xw.sheets["Products"], money_cols=("net_sales", "cogs", "gross_profit"), pct_cols=("margin",))
        _style(xw.sheets["Campaigns"], money_cols=("net_sales", "discount_cost", "aov"), pct_cols=("margin",))
        _style(xw.sheets["Reorder List"])
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--orders", required=True, help="Shopify order export CSV")
    ap.add_argument("--products", help="CSV with sku, unit_cost, stock_on_hand, lead_time_days")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--start", type=date.fromisoformat, help="Week start (YYYY-MM-DD)")
    args = ap.parse_args()
    end = args.start + timedelta(days=7) if args.start else None
    path = generate_report(args.orders, args.products, args.out, args.start, end)
    print(f"Report written to {path}")


if __name__ == "__main__":
    main()
