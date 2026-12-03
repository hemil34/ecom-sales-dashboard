"""Generate a realistic sample Shopify order export for a small streetwear brand.

The output matches the column layout of Shopify's "Export orders" CSV
(one row per line item, order-level fields only on the first row), so the
dashboard works the same on sample data and on a real store export.

Usage:
    python data/generate_sample_data.py
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

SEED = 42
OUT_DIR = Path(__file__).resolve().parent

PRODUCTS = [
    # sku, name, category, price, unit_cost, stock_on_hand, popularity
    ("RT-HD-BLK", "Roots Heavyweight Hoodie - Black", "Hoodies", 75.0, 28.0, 34, 1.6),
    ("RT-HD-GRY", "Roots Heavyweight Hoodie - Heather Grey", "Hoodies", 75.0, 28.0, 52, 1.1),
    ("RT-HD-OLV", "Roots Heavyweight Hoodie - Olive", "Hoodies", 75.0, 28.0, 9, 0.8),
    ("RT-TS-BLK", "Logo Tee - Black", "T-Shirts", 35.0, 11.5, 61, 2.0),
    ("RT-TS-WHT", "Logo Tee - White", "T-Shirts", 35.0, 11.5, 18, 1.7),
    ("RT-TS-SND", "Graphic Tee - Sand", "T-Shirts", 40.0, 13.0, 44, 0.9),
    ("RT-CR-BLK", "Crewneck Sweatshirt - Black", "Crewnecks", 65.0, 24.0, 27, 0.9),
    ("RT-CR-NVY", "Crewneck Sweatshirt - Navy", "Crewnecks", 65.0, 24.0, 40, 0.6),
    ("RT-SP-BLK", "Fleece Sweatpants - Black", "Bottoms", 60.0, 22.0, 15, 1.0),
    ("RT-SP-GRY", "Fleece Sweatpants - Grey", "Bottoms", 60.0, 22.0, 33, 0.7),
    ("RT-CP-BLK", "Embroidered Dad Cap - Black", "Accessories", 30.0, 8.0, 70, 0.8),
    ("RT-BN-BLK", "Ribbed Beanie - Black", "Accessories", 25.0, 6.5, 12, 0.6),
]

# Discount codes stand in for marketing campaigns.
CAMPAIGNS = {
    "": 0.0,  # no code
    "WELCOME10": 0.10,
    "DROP15": 0.15,
    "INFLUENCER20": 0.20,
    "BFCM25": 0.25,
}

PROVINCES = ["AB", "BC", "ON", "SK", "MB", "QC", "NS"]
PROVINCE_WEIGHTS = [0.42, 0.18, 0.22, 0.07, 0.05, 0.04, 0.02]
SOURCES = ["instagram", "tiktok", "direct", "google", "influencer"]

# Product "drops" create sales spikes, like a real limited-run brand.
DROP_DATES = ["2025-08-15", "2025-10-10", "2025-11-28", "2026-03-06", "2026-06-12", "2026-09-18"]


def daily_order_rate(day: datetime, drops: list[datetime]) -> float:
    base = 3.0
    # seasonality: busier in fall/winter (hoodie season)
    season = 1.0 + 0.45 * np.cos((day.timetuple().tm_yday - 330) / 365 * 2 * np.pi)
    weekend = 1.25 if day.weekday() >= 4 else 1.0
    spike = 0.0
    for d in drops:
        delta = (day - d).days
        if 0 <= delta <= 6:
            spike += 9.0 * np.exp(-delta / 1.6)
    return base * season * weekend + spike


def pick_campaign(day: datetime, drops: list[datetime], rng: np.random.Generator) -> str:
    if day.month == 11 and day.day >= 24:
        return rng.choice(["BFCM25", ""], p=[0.65, 0.35])
    if any(0 <= (day - d).days <= 3 for d in drops):
        return rng.choice(["DROP15", "INFLUENCER20", ""], p=[0.45, 0.2, 0.35])
    return rng.choice(["", "WELCOME10", "INFLUENCER20"], p=[0.72, 0.18, 0.10])


def main(start: str = "2025-07-01", end: str = "2026-11-30") -> None:
    rng = np.random.default_rng(SEED)
    start_dt, end_dt = datetime.fromisoformat(start), datetime.fromisoformat(end)
    drops = [datetime.fromisoformat(d) for d in DROP_DATES]
    popularity = np.array([p[6] for p in PRODUCTS])
    popularity = popularity / popularity.sum()

    header = [
        "Name", "Email", "Financial Status", "Paid at", "Fulfillment Status", "Currency",
        "Subtotal", "Shipping", "Taxes", "Total", "Discount Code", "Discount Amount",
        "Created at", "Lineitem quantity", "Lineitem name", "Lineitem price", "Lineitem sku",
        "Billing Province", "Source",
    ]
    rows = []
    order_no = 1001
    customers = [f"customer{i}@example.com" for i in range(1, 900)]
    day = start_dt
    while day <= end_dt:
        n_orders = rng.poisson(daily_order_rate(day, drops))
        for _ in range(n_orders):
            created = day + timedelta(minutes=int(rng.integers(8 * 60, 23 * 60)))
            n_items = int(rng.choice([1, 2, 3, 4], p=[0.55, 0.28, 0.12, 0.05]))
            idx = rng.choice(len(PRODUCTS), size=n_items, replace=False, p=popularity)
            lines = [(PRODUCTS[i], int(rng.choice([1, 1, 1, 2]))) for i in idx]
            gross = sum(p[3] * q for p, q in lines)
            code = str(pick_campaign(day, drops, rng))
            discount = round(gross * CAMPAIGNS[code], 2)
            subtotal = round(gross - discount, 2)
            shipping = 0.0 if subtotal >= 100 else 12.0
            province = str(rng.choice(PROVINCES, p=PROVINCE_WEIGHTS))
            tax_rate = 0.05 if province in {"AB", "SK", "MB", "BC", "QC"} else 0.13
            taxes = round(subtotal * tax_rate, 2)
            total = round(subtotal + shipping + taxes, 2)
            status = "refunded" if rng.random() < 0.03 else "paid"
            source = "influencer" if code == "INFLUENCER20" else str(
                rng.choice(SOURCES[:4], p=[0.42, 0.23, 0.2, 0.15]))
            ts = created.strftime("%Y-%m-%d %H:%M:%S -0700")
            for j, (p, q) in enumerate(lines):
                first = j == 0
                rows.append([
                    f"#{order_no}",
                    str(rng.choice(customers)) if first else "",
                    status if first else "",
                    ts if first else "",
                    "fulfilled" if first else "",
                    "CAD" if first else "",
                    subtotal if first else "",
                    shipping if first else "",
                    taxes if first else "",
                    total if first else "",
                    code if first else "",
                    discount if first else "",
                    ts,
                    q, p[1], p[3], p[0],
                    province if first else "",
                    source if first else "",
                ])
            order_no += 1
        day += timedelta(days=1)

    # Shopify exports newest first
    rows.sort(key=lambda r: int(r[0][1:]), reverse=True)
    with open(OUT_DIR / "sample_orders.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)

    with open(OUT_DIR / "products.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sku", "product_name", "category", "unit_cost", "stock_on_hand", "lead_time_days"])
        for p in PRODUCTS:
            w.writerow([p[0], p[1], p[2], p[4], p[5], 21])

    print(f"Wrote {order_no - 1001} orders ({len(rows)} line items) to {OUT_DIR}")


if __name__ == "__main__":
    main()
