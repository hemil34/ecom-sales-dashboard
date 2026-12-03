"""Extract-Transform-Load: Shopify order export (CSV) -> clean tables -> SQLite.

Shopify's order export has one row per line item, and order-level columns
(totals, discount code, province...) are only filled on the first row of each
order. This module splits that into two clean tables:

    orders       one row per order
    order_items  one row per line item

and loads them, plus a product cost / inventory table, into SQLite so the
analytics layer can be written in plain SQL.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import IO

import pandas as pd

ORDER_COLS = {
    "Name": "order_id",
    "Email": "customer_email",
    "Financial Status": "financial_status",
    "Subtotal": "subtotal",
    "Shipping": "shipping",
    "Taxes": "taxes",
    "Total": "total",
    "Discount Code": "discount_code",
    "Discount Amount": "discount_amount",
    "Created at": "created_at",
    "Billing Province": "province",
    "Source": "source",
}
ITEM_COLS = {
    "Name": "order_id",
    "Lineitem quantity": "quantity",
    "Lineitem name": "product_name",
    "Lineitem price": "unit_price",
    "Lineitem sku": "sku",
}
REQUIRED = ["Name", "Created at", "Subtotal", "Lineitem quantity", "Lineitem name", "Lineitem price"]


class SchemaError(ValueError):
    """Raised when an uploaded file is not a Shopify order export."""


def _parse_timestamp(s: pd.Series) -> pd.Series:
    # Shopify format: "2026-11-30 19:48:00 -0700". Keep the shop's local time.
    return pd.to_datetime(s.astype(str).str.slice(0, 19), errors="coerce")


def load_shopify_orders(source: str | Path | IO) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read a Shopify order export and return (orders, order_items) DataFrames."""
    raw = pd.read_csv(source, dtype=str, keep_default_na=False)
    missing = [c for c in REQUIRED if c not in raw.columns]
    if missing:
        raise SchemaError(f"Not a Shopify order export, missing columns: {', '.join(missing)}")

    # --- orders: first row of each order carries the order-level fields
    order_rows = raw[raw["Subtotal"].str.strip() != ""]
    orders = order_rows[[c for c in ORDER_COLS if c in raw.columns]].rename(columns=ORDER_COLS)
    for col in ORDER_COLS.values():
        if col not in orders.columns:
            orders[col] = ""
    for col in ["subtotal", "shipping", "taxes", "total", "discount_amount"]:
        orders[col] = pd.to_numeric(orders[col], errors="coerce").fillna(0.0)
    orders["created_at"] = _parse_timestamp(orders["created_at"])
    orders["discount_code"] = orders["discount_code"].str.upper().str.strip().replace("", "(none)")
    orders["source"] = orders["source"].str.lower().str.strip().replace("", "unknown")
    orders["province"] = orders["province"].str.upper().str.strip().replace("", "unknown")
    orders["financial_status"] = orders["financial_status"].str.lower().str.strip()
    orders = orders.dropna(subset=["created_at"]).drop_duplicates("order_id")

    # --- line items
    items = raw[[c for c in ITEM_COLS if c in raw.columns]].rename(columns=ITEM_COLS)
    if "sku" not in items.columns:
        items["sku"] = ""
    items["quantity"] = pd.to_numeric(items["quantity"], errors="coerce").fillna(0).astype(int)
    items["unit_price"] = pd.to_numeric(items["unit_price"], errors="coerce").fillna(0.0)
    # Fall back to product name when a line item has no SKU
    items["sku"] = items["sku"].where(items["sku"].str.strip() != "", items["product_name"])
    items = items[items["order_id"].isin(orders["order_id"])]
    items = items[items["quantity"] > 0].reset_index(drop=True)

    return orders.reset_index(drop=True), items


def load_products(source: str | Path | IO | None, items: pd.DataFrame) -> pd.DataFrame:
    """Product costs and stock. Products missing from the file get unknown cost/stock."""
    known = items.drop_duplicates("sku")[["sku", "product_name"]]
    if source is None:
        products = known.assign(category="Uncategorized", unit_cost=float("nan"),
                                stock_on_hand=float("nan"), lead_time_days=21)
        return products.reset_index(drop=True)
    products = pd.read_csv(source)
    expected = {"sku", "unit_cost"}
    if not expected.issubset(products.columns):
        raise SchemaError("Product file needs at least 'sku' and 'unit_cost' columns")
    products = products.merge(known, on="sku", how="outer", suffixes=("", "_from_orders"))
    if "product_name_from_orders" in products.columns:
        if "product_name" not in products.columns:
            products["product_name"] = products["product_name_from_orders"]
        products["product_name"] = products["product_name"].fillna(products["product_name_from_orders"])
        products = products.drop(columns="product_name_from_orders")
    products["category"] = products.get("category", "Uncategorized")
    products["category"] = products["category"].fillna("Uncategorized")
    products["stock_on_hand"] = products.get("stock_on_hand", float("nan"))
    products["lead_time_days"] = products.get("lead_time_days", 21)
    products["lead_time_days"] = products["lead_time_days"].fillna(21)
    return products[["sku", "product_name", "category", "unit_cost", "stock_on_hand", "lead_time_days"]]


def build_database(orders: pd.DataFrame, items: pd.DataFrame, products: pd.DataFrame,
                   db_path: str | Path = ":memory:") -> sqlite3.Connection:
    """Load the three tables into SQLite and return an open connection."""
    con = sqlite3.connect(db_path, check_same_thread=False)
    o = orders.copy()
    o["created_at"] = o["created_at"].dt.strftime("%Y-%m-%d %H:%M:%S")
    o.to_sql("orders", con, if_exists="replace", index=False)
    items.to_sql("order_items", con, if_exists="replace", index=False)
    products.to_sql("products", con, if_exists="replace", index=False)
    con.executescript("""
        CREATE INDEX IF NOT EXISTS ix_orders_created ON orders(created_at);
        CREATE INDEX IF NOT EXISTS ix_items_order ON order_items(order_id);
        CREATE INDEX IF NOT EXISTS ix_items_sku ON order_items(sku);
    """)
    return con


def load_all(orders_csv, products_csv=None, db_path: str | Path = ":memory:") -> sqlite3.Connection:
    orders, items = load_shopify_orders(orders_csv)
    products = load_products(products_csv, items)
    return build_database(orders, items, products, db_path)
