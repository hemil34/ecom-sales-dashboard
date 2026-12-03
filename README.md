# E-commerce Sales & Inventory Dashboard

An analytics dashboard for small Shopify stores. Upload Shopify's standard **order export CSV**
and get sales, profit margins, campaign ROI and inventory reorder alerts. A one-click
**automated weekly Excel report** is included.

I built this for my streetwear brand. Before, tracking sales meant exporting orders and building
pivot tables in Excel by hand every week. Now it takes one upload.

![Dashboard](docs/dashboard.png)

## Features

| Area | What it answers |
|---|---|
| **KPIs** | Net sales, orders, AOV, gross profit, margin and discounts, compared with the previous period |
| **Sales trend** | Daily, weekly or monthly sales and profit; sales by category and province |
| **Products** | Top sellers, cost of goods sold, gross profit and margin per SKU |
| **Marketing** | What each discount code / influencer campaign brought in vs. what it cost |
| **Inventory** | Days of stock left at the current sales pace, which SKUs to reorder now, and how many |
| **Weekly report** | Formatted 5-sheet Excel workbook (week over week summary, daily sales, products, campaigns, reorder list) |

![Inventory alerts](docs/inventory.png)

## How it works

```
Shopify orders CSV ──► ETL (pandas) ──► SQLite (orders, order_items, products) ──► SQL analytics ──► Streamlit + Plotly
                                                                                        └──────────► Excel report (openpyxl)
```

- **`src/etl.py`** cleans the Shopify export. Shopify puts one row per line item and fills
  order-level fields only on the first row, so the ETL splits it into proper `orders` and
  `order_items` tables, handles missing SKUs and refunds, and loads everything into SQLite.
- **`src/queries.py`** has all the business logic in **SQL**: window functions spread
  order-level discounts across line items, so product revenue adds up exactly to net sales.
  It also covers week bucketing, campaign margin and inventory velocity.
- **`src/report.py`** builds the weekly Excel report in under a second.
- **`app.py`** is the interactive Streamlit dashboard.
- **`tests/`** has pytest unit tests for the ETL, discount allocation, refunds and reorder logic.

## Run it

```bash
git clone https://github.com/<your-username>/ecom-sales-dashboard.git
cd ecom-sales-dashboard
pip install -r requirements.txt
streamlit run app.py
```

The app opens with a sample store: 1,800+ simulated orders for a demo streetwear brand,
made by `data/generate_sample_data.py`. To use your own store, go to Shopify admin → **Orders → Export → CSV**
and upload the file in the sidebar. You can also upload a product file
(`sku, unit_cost, stock_on_hand, lead_time_days, category`) to unlock profit and inventory views.

Weekly report from the command line:

```bash
python -m src.report --orders data/sample_orders.csv --products data/products.csv
```

Tests:

```bash
pytest
```

## Tech stack

Python · pandas · SQL (SQLite) · Streamlit · Plotly · openpyxl · pytest
