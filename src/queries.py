"""Business analytics written in SQL against the tables built by etl.py.

Every function takes an open SQLite connection and a date range
(inclusive start, exclusive end, 'YYYY-MM-DD') and returns a DataFrame.
Refunded / voided orders are excluded from sales figures.
"""
from __future__ import annotations

import sqlite3

import pandas as pd

VALID = "o.financial_status NOT IN ('refunded', 'voided') AND o.created_at >= :start AND o.created_at < :end"

# Line items with their share of the order-level discount, so product-level
# revenue matches order-level net sales.
LINES_CTE = f"""
WITH lines AS (
    SELECT o.order_id, o.created_at, o.discount_code, o.source, o.province,
           i.sku, i.quantity, i.unit_price,
           i.quantity * i.unit_price AS gross,
           i.quantity * i.unit_price
             - o.discount_amount * (i.quantity * i.unit_price)
               / NULLIF(SUM(i.quantity * i.unit_price) OVER (PARTITION BY o.order_id), 0) AS net,
           i.quantity * p.unit_cost AS cogs
    FROM orders o
    JOIN order_items i ON i.order_id = o.order_id
    LEFT JOIN products p ON p.sku = i.sku
    WHERE {VALID}
)
"""


def _q(con: sqlite3.Connection, sql: str, start: str, end: str, **extra) -> pd.DataFrame:
    return pd.read_sql_query(sql, con, params={"start": start, "end": end, **extra})


def kpis(con, start: str, end: str) -> dict:
    df = _q(con, LINES_CTE + """
        SELECT COUNT(DISTINCT order_id)              AS orders,
               COALESCE(SUM(quantity), 0)            AS units,
               COALESCE(SUM(gross), 0)               AS gross_sales,
               COALESCE(SUM(gross) - SUM(net), 0)    AS discounts,
               COALESCE(SUM(net), 0)                 AS net_sales,
               SUM(cogs)                             AS cogs,
               COUNT(*) - COUNT(cogs)                AS lines_missing_cost
        FROM lines
    """, start, end)
    r = df.iloc[0].to_dict()
    customers = _q(con, f"SELECT COUNT(DISTINCT customer_email) AS n FROM orders o WHERE {VALID} AND customer_email != ''",
                   start, end).iloc[0]["n"]
    refunds = _q(con, """SELECT COUNT(*) AS n FROM orders o WHERE financial_status IN ('refunded','voided')
                        AND created_at >= :start AND created_at < :end""", start, end).iloc[0]["n"]
    orders = int(r["orders"])
    net = float(r["net_sales"])
    cogs = r["cogs"]
    has_cost = cogs is not None and not pd.isna(cogs)
    gross_profit = net - float(cogs) if has_cost else None
    return {
        "orders": orders,
        "units": int(r["units"]),
        "customers": int(customers),
        "gross_sales": float(r["gross_sales"]),
        "discounts": float(r["discounts"]),
        "net_sales": net,
        "aov": net / orders if orders else 0.0,
        "gross_profit": gross_profit,
        "gross_margin": (gross_profit / net) if (has_cost and net) else None,
        "refunded_orders": int(refunds),
        "lines_missing_cost": int(r["lines_missing_cost"]),
    }


def sales_over_time(con, start: str, end: str, freq: str = "week") -> pd.DataFrame:
    """freq: 'day', 'week' (Monday start) or 'month'."""
    bucket = {
        "day": "date(created_at)",
        "week": "date(created_at, '-' || ((CAST(strftime('%w', created_at) AS INTEGER) + 6) % 7) || ' days')",
        "month": "strftime('%Y-%m-01', created_at)",
    }[freq]
    return _q(con, LINES_CTE + f"""
        SELECT {bucket} AS period,
               COUNT(DISTINCT order_id) AS orders,
               SUM(quantity)            AS units,
               ROUND(SUM(net), 2)       AS net_sales,
               ROUND(SUM(net) - SUM(cogs), 2) AS gross_profit
        FROM lines GROUP BY period ORDER BY period
    """, start, end)


def product_performance(con, start: str, end: str) -> pd.DataFrame:
    return _q(con, LINES_CTE + """
        SELECT l.sku, p.product_name, p.category,
               SUM(l.quantity)                       AS units,
               ROUND(SUM(l.net), 2)                  AS net_sales,
               ROUND(SUM(l.cogs), 2)                 AS cogs,
               ROUND(SUM(l.net) - SUM(l.cogs), 2)    AS gross_profit,
               ROUND((SUM(l.net) - SUM(l.cogs)) / NULLIF(SUM(l.net), 0), 3) AS margin
        FROM lines l LEFT JOIN products p ON p.sku = l.sku
        GROUP BY l.sku ORDER BY net_sales DESC
    """, start, end)


def category_performance(con, start: str, end: str) -> pd.DataFrame:
    return _q(con, LINES_CTE + """
        SELECT COALESCE(p.category, 'Uncategorized') AS category,
               SUM(l.quantity) AS units, ROUND(SUM(l.net), 2) AS net_sales,
               ROUND(SUM(l.net) - SUM(l.cogs), 2) AS gross_profit
        FROM lines l LEFT JOIN products p ON p.sku = l.sku
        GROUP BY category ORDER BY net_sales DESC
    """, start, end)


def campaign_performance(con, start: str, end: str) -> pd.DataFrame:
    """Discount codes as a proxy for campaigns: what did each one cost and bring in?"""
    return _q(con, LINES_CTE + """
        SELECT discount_code,
               COUNT(DISTINCT order_id)                          AS orders,
               ROUND(SUM(net), 2)                                AS net_sales,
               ROUND(SUM(gross) - SUM(net), 2)                   AS discount_cost,
               ROUND(SUM(net) / COUNT(DISTINCT order_id), 2)     AS aov,
               ROUND((SUM(net) - SUM(cogs)) / NULLIF(SUM(net), 0), 3) AS margin
        FROM lines GROUP BY discount_code ORDER BY net_sales DESC
    """, start, end)


def channel_performance(con, start: str, end: str) -> pd.DataFrame:
    return _q(con, LINES_CTE + """
        SELECT source, COUNT(DISTINCT order_id) AS orders, ROUND(SUM(net), 2) AS net_sales
        FROM lines GROUP BY source ORDER BY net_sales DESC
    """, start, end)


def province_performance(con, start: str, end: str) -> pd.DataFrame:
    return _q(con, LINES_CTE + """
        SELECT province, COUNT(DISTINCT order_id) AS orders, ROUND(SUM(net), 2) AS net_sales
        FROM lines GROUP BY province ORDER BY net_sales DESC
    """, start, end)


def inventory_status(con, as_of: str, window_days: int = 30, safety_days: int = 7) -> pd.DataFrame:
    """Days of stock left at the recent sales pace, and which SKUs to reorder now.

    A SKU is flagged when its stock will run out before a new order could
    arrive (lead time + safety buffer).
    """
    df = pd.read_sql_query(f"""
        SELECT p.sku, p.product_name, p.category, p.stock_on_hand, p.lead_time_days,
               COALESCE(SUM(CASE WHEN o.order_id IS NOT NULL THEN i.quantity END), 0) AS units_last_window
        FROM products p
        LEFT JOIN order_items i ON i.sku = p.sku
        LEFT JOIN orders o ON o.order_id = i.order_id
             AND o.financial_status NOT IN ('refunded', 'voided')
             AND o.created_at >= date(:as_of, '-{int(window_days)} days')
             AND o.created_at < :as_of
        GROUP BY p.sku
    """, con, params={"as_of": as_of})
    df["daily_velocity"] = (df["units_last_window"] / window_days).round(2)
    df["days_of_cover"] = (df["stock_on_hand"] / df["daily_velocity"].where(df["daily_velocity"] > 0)).round(1)
    threshold = df["lead_time_days"] + safety_days
    df["reorder_now"] = df["days_of_cover"] < threshold
    # Suggest enough units to cover lead time + 30 days of demand
    df["suggested_reorder_qty"] = (
        (df["daily_velocity"] * (df["lead_time_days"] + safety_days + 30) - df["stock_on_hand"])
        .clip(lower=0).round().where(df["reorder_now"], 0)
    )
    return df.sort_values(["reorder_now", "days_of_cover"], ascending=[False, True]).reset_index(drop=True)


def data_range(con) -> tuple[str, str]:
    r = pd.read_sql_query("SELECT MIN(date(created_at)) AS lo, MAX(date(created_at)) AS hi FROM orders", con).iloc[0]
    return r["lo"], r["hi"]
