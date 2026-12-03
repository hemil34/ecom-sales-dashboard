import io
from datetime import date

import pandas as pd
import pytest

from src import queries as q
from src.etl import SchemaError, build_database, load_products, load_shopify_orders
from src.report import last_full_week

# Two orders in Shopify's layout: #1001 has two line items and a $10 discount,
# #1002 is refunded and must be excluded from sales.
CSV = """Name,Email,Financial Status,Subtotal,Shipping,Taxes,Total,Discount Code,Discount Amount,Created at,Lineitem quantity,Lineitem name,Lineitem price,Lineitem sku,Billing Province,Source
#1001,a@x.com,paid,90.0,0,4.5,94.5,save10,10.0,2026-11-02 10:00:00 -0700,1,Hoodie,60.0,HD,AB,instagram
#1001,,,,,,,,,2026-11-02 10:00:00 -0700,1,Tee,40.0,TS,,
#1002,b@x.com,refunded,40.0,12,2,54,,0,2026-11-03 10:00:00 -0700,1,Tee,40.0,TS,ON,direct
"""
PRODUCTS = "sku,product_name,category,unit_cost,stock_on_hand,lead_time_days\nHD,Hoodie,Hoodies,20,5,21\nTS,Tee,T-Shirts,10,100,21\n"


@pytest.fixture
def con():
    orders, items = load_shopify_orders(io.StringIO(CSV))
    products = load_products(io.StringIO(PRODUCTS), items)
    return build_database(orders, items, products)


def test_split_orders_and_items():
    orders, items = load_shopify_orders(io.StringIO(CSV))
    assert list(orders["order_id"]) == ["#1001", "#1002"]
    assert len(items) == 3
    assert orders.loc[0, "discount_code"] == "SAVE10"


def test_kpis_exclude_refunds_and_apply_discount(con):
    k = q.kpis(con, "2026-11-01", "2026-12-01")
    assert k["orders"] == 1
    assert k["gross_sales"] == pytest.approx(100.0)
    assert k["net_sales"] == pytest.approx(90.0)
    assert k["gross_profit"] == pytest.approx(60.0)  # 90 - (20 + 10)
    assert k["refunded_orders"] == 1


def test_discount_allocated_to_products(con):
    p = q.product_performance(con, "2026-11-01", "2026-12-01").set_index("sku")
    assert p.loc["HD", "net_sales"] == pytest.approx(54.0)  # 60 - 10 * 0.6
    assert p.loc["TS", "net_sales"] == pytest.approx(36.0)
    assert p["net_sales"].sum() == pytest.approx(90.0)


def test_inventory_flags_low_stock(con):
    inv = q.inventory_status(con, "2026-11-10", window_days=7).set_index("sku")
    # 1 hoodie in 7 days -> 0.14/day, 5 in stock -> ~35 days, more than 21 + 7
    assert not inv.loc["HD", "reorder_now"]
    inv = q.inventory_status(con, "2026-11-03", window_days=1).set_index("sku")
    assert inv.loc["HD", "reorder_now"]  # 1/day pace, 5 left


def test_rejects_non_shopify_file():
    with pytest.raises(SchemaError):
        load_shopify_orders(io.StringIO("a,b\n1,2\n"))


def test_missing_costs_reported():
    orders, items = load_shopify_orders(io.StringIO(CSV))
    con = build_database(orders, items, load_products(None, items))
    k = q.kpis(con, "2026-11-01", "2026-12-01")
    assert k["gross_profit"] is None and k["lines_missing_cost"] == 2


def test_last_full_week():
    assert last_full_week(date(2026, 11, 30)) == (date(2026, 11, 23), date(2026, 11, 30))  # Monday
    assert last_full_week(date(2026, 11, 29)) == (date(2026, 11, 23), date(2026, 11, 30))  # Sunday
