"""Streamlit dashboard for a Shopify store's sales, margins, campaigns and inventory.

Run:  streamlit run app.py
"""
from __future__ import annotations

import io
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from src import queries as q
from src.etl import SchemaError, build_database, load_products, load_shopify_orders
from src.report import generate_report

DATA = Path(__file__).parent / "data"
ACCENT = "#1F3A5F"
st.set_page_config(page_title="E-commerce Sales Dashboard", page_icon="📈", layout="wide")


@st.cache_resource(show_spinner="Loading orders into SQLite...")
def get_connection(orders_bytes: bytes, products_bytes: bytes | None):
    orders, items = load_shopify_orders(io.BytesIO(orders_bytes))
    products = load_products(io.BytesIO(products_bytes) if products_bytes else None, items)
    return build_database(orders, items, products)


def money(x) -> str:
    return "n/a" if x is None or pd.isna(x) else f"${x:,.0f}"


def pct(x) -> str:
    return "n/a" if x is None or pd.isna(x) else f"{x:.1%}"


def delta(cur, prev):
    if cur is None or prev in (None, 0) or pd.isna(cur) or pd.isna(prev):
        return None
    return f"{(cur - prev) / prev:+.1%}"


# ---------------- Sidebar: data source + filters ----------------
st.sidebar.title("📈 Sales Dashboard")
st.sidebar.caption("Upload your Shopify order export, or explore the sample store.")
orders_file = st.sidebar.file_uploader("Shopify orders CSV", type="csv")
products_file = st.sidebar.file_uploader("Product costs & stock CSV (optional)", type="csv",
                                         help="Columns: sku, unit_cost, stock_on_hand, lead_time_days, category")

if orders_file is not None:
    orders_bytes = orders_file.getvalue()
    products_bytes = products_file.getvalue() if products_file else None
    st.sidebar.success("Using your uploaded data")
else:
    orders_bytes = (DATA / "sample_orders.csv").read_bytes()
    products_bytes = (DATA / "products.csv").read_bytes()
    st.sidebar.info("Showing sample data for a demo streetwear store")

try:
    con = get_connection(orders_bytes, products_bytes)
except SchemaError as e:
    st.error(str(e))
    st.stop()

lo, hi = (date.fromisoformat(d) for d in q.data_range(con))
preset = st.sidebar.selectbox("Date range", ["Last 30 days", "Last 90 days", "Year to date", "All time", "Custom"])
if preset == "Custom":
    picked = st.sidebar.date_input("From / to", (max(lo, hi - timedelta(days=89)), hi), min_value=lo, max_value=hi)
    start, end_incl = (picked if len(picked) == 2 else (picked[0], picked[0]))
else:
    end_incl = hi
    start = {
        "Last 30 days": hi - timedelta(days=29),
        "Last 90 days": hi - timedelta(days=89),
        "Year to date": date(hi.year, 1, 1),
        "All time": lo,
    }[preset]
start = max(start, lo)
end = end_incl + timedelta(days=1)
span = end - start
prev_start, prev_end = start - span, start
s, e = start.isoformat(), end.isoformat()
freq = st.sidebar.radio("Group sales by", ["day", "week", "month"], index=1, horizontal=True)

# ---------------- Header + KPIs ----------------
st.title("E-commerce Sales Dashboard")
st.caption(f"{start:%b %d, %Y} – {end_incl:%b %d, %Y}  ·  compared with the previous {span.days} days")

k = q.kpis(con, s, e)
kp = q.kpis(con, prev_start.isoformat(), prev_end.isoformat())
c = st.columns(6)
c[0].metric("Net sales", money(k["net_sales"]), delta(k["net_sales"], kp["net_sales"]))
c[1].metric("Orders", f"{k['orders']:,}", delta(k["orders"], kp["orders"]))
c[2].metric("Avg order value", f"${k['aov']:,.2f}", delta(k["aov"], kp["aov"]))
c[3].metric("Gross profit", money(k["gross_profit"]), delta(k["gross_profit"], kp["gross_profit"]))
c[4].metric("Gross margin", pct(k["gross_margin"]), delta(k["gross_margin"], kp["gross_margin"]))
c[5].metric("Discounts given", money(k["discounts"]), delta(k["discounts"], kp["discounts"]), delta_color="inverse")
if k["lines_missing_cost"]:
    st.warning(f"{k['lines_missing_cost']} line items have no unit cost, so profit figures are incomplete. "
               "Upload a product cost file to fix this.")
if k["orders"] == 0:
    st.info("No orders in this date range.")
    st.stop()

tab_sales, tab_products, tab_marketing, tab_inventory, tab_report = st.tabs(
    ["Sales trend", "Products", "Marketing", "Inventory", "Weekly report"])

with tab_sales:
    ts = q.sales_over_time(con, s, e, freq)
    fig = px.bar(ts, x="period", y="net_sales", labels={"period": "", "net_sales": "Net sales ($)"},
                 color_discrete_sequence=[ACCENT])
    fig.add_scatter(x=ts["period"], y=ts["gross_profit"], name="Gross profit", mode="lines+markers",
                    line=dict(color="#E07A1F"))
    fig.update_layout(height=380, legend=dict(orientation="h", y=1.1), margin=dict(t=30, b=10))
    st.plotly_chart(fig, use_container_width=True)
    a, b = st.columns(2)
    cat = q.category_performance(con, s, e)
    a.plotly_chart(px.pie(cat, names="category", values="net_sales", hole=0.55, title="Sales by category")
                   .update_layout(height=340, margin=dict(t=50, b=0)), use_container_width=True)
    prov = q.province_performance(con, s, e)
    b.plotly_chart(px.bar(prov, x="province", y="net_sales", title="Sales by province",
                          color_discrete_sequence=[ACCENT], labels={"net_sales": "Net sales ($)", "province": ""})
                   .update_layout(height=340, margin=dict(t=50, b=0)), use_container_width=True)

with tab_products:
    prod = q.product_performance(con, s, e)
    top = prod.head(10).iloc[::-1]
    fig = px.bar(top, x="net_sales", y="product_name", orientation="h", color="margin",
                 color_continuous_scale="Blues", labels={"net_sales": "Net sales ($)", "product_name": "", "margin": "Margin"},
                 title="Top 10 products by sales (colour = gross margin)")
    fig.update_layout(height=420, margin=dict(t=50, b=10))
    st.plotly_chart(fig, use_container_width=True)
    st.dataframe(prod, use_container_width=True, hide_index=True, column_config={
        "net_sales": st.column_config.NumberColumn("Net sales", format="$%.2f"),
        "cogs": st.column_config.NumberColumn("COGS", format="$%.2f"),
        "gross_profit": st.column_config.NumberColumn("Gross profit", format="$%.2f"),
        "margin": st.column_config.ProgressColumn("Margin", format="%.2f", min_value=0, max_value=1),
    })

with tab_marketing:
    camp = q.campaign_performance(con, s, e)
    st.subheader("Discount codes / campaigns")
    st.caption("What each code brought in, what it cost in discounts, and the margin left over.")
    a, b = st.columns([3, 2])
    fig = px.bar(camp, x="discount_code", y=["net_sales", "discount_cost"], barmode="group",
                 labels={"value": "$", "discount_code": "", "variable": ""},
                 color_discrete_sequence=[ACCENT, "#E07A1F"])
    fig.update_layout(height=360, legend=dict(orientation="h", y=1.1), margin=dict(t=30))
    a.plotly_chart(fig, use_container_width=True)
    b.dataframe(camp, hide_index=True, use_container_width=True, column_config={
        "net_sales": st.column_config.NumberColumn("Net sales", format="$%.0f"),
        "discount_cost": st.column_config.NumberColumn("Discount cost", format="$%.0f"),
        "aov": st.column_config.NumberColumn("AOV", format="$%.2f"),
        "margin": st.column_config.NumberColumn("Margin", format="%.3f"),
    })
    ch = q.channel_performance(con, s, e)
    st.plotly_chart(px.bar(ch, x="source", y="net_sales", title="Sales by traffic source",
                           color_discrete_sequence=[ACCENT], labels={"net_sales": "Net sales ($)", "source": ""})
                    .update_layout(height=320, margin=dict(t=50)), use_container_width=True)

with tab_inventory:
    window = st.slider("Sales pace based on the last N days", 7, 90, 30, step=7)
    inv = q.inventory_status(con, e, window_days=window)
    flagged = inv[inv["reorder_now"]]
    if inv["stock_on_hand"].isna().all():
        st.info("Upload a product file with a stock_on_hand column to see inventory alerts.")
    elif len(flagged):
        st.error(f"⚠️ {len(flagged)} SKU(s) will sell out before a reorder arrives: "
                 + ", ".join(flagged["product_name"].fillna(flagged["sku"])))
    else:
        st.success("All SKUs have enough stock to cover their lead time.")
    st.dataframe(inv, hide_index=True, use_container_width=True, column_config={
        "days_of_cover": st.column_config.NumberColumn("Days of stock left", format="%.1f"),
        "reorder_now": st.column_config.CheckboxColumn("Reorder now?"),
    })

with tab_report:
    st.subheader("Automated weekly report")
    st.write("Builds a formatted Excel workbook (summary vs last week, daily sales, products, "
             "campaigns, reorder list) for the most recent full week. Same as `python -m src.report`.")
    if st.button("Generate Excel report", type="primary"):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            op, pp = Path(tmp, "orders.csv"), Path(tmp, "products.csv")
            op.write_bytes(orders_bytes)
            if products_bytes:
                pp.write_bytes(products_bytes)
            path = generate_report(op, pp if products_bytes else None, tmp)
            st.download_button("Download " + path.name, path.read_bytes(), file_name=path.name,
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
