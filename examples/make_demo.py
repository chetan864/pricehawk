"""Make demo files for a made-up store, so you can try PriceHawk in two minutes.
  python make_demo.py  ->  demo-orders.csv, demo-prices-today.csv, demo-planned-sale.csv"""
import csv
import datetime as dt
import random

random.seed(7)
today = dt.date.today()
items = [  # sku, name, usual price, MRP
    ("KUR-BLU-M", "Indigo cotton kurta - M", 1299, 1999),
    ("KUR-RED-L", "Rust linen kurta - L", 1499, 2499),
    ("DUP-SLK", "Silk dupatta", 899, 1299),
    ("MUG-TERRA", "Terracotta mug", 349, 499),
    ("BAG-JUTE", "Jute tote bag", 599, 799),
]
with open("demo-orders.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["Name", "Created at", "Lineitem name", "Lineitem sku", "Lineitem price"])
    n = 1001
    for back in range(40, 0, -1):
        d = today - dt.timedelta(days=back)
        for sku, name, usual, _ in items:
            price = usual
            if sku == "KUR-BLU-M" and 18 <= back <= 20:
                price = 1099  # a short sale 3 weeks ago: this becomes the 30-day low
            if random.random() < 0.8:
                w.writerow([f"#{n}", f"{d} 1{random.randint(0, 9)}:15:00 +0530", name, sku, f"{price}.00"])
                n += 1
with open("demo-prices-today.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["SKU", "Title", "Selling Price", "Was Price", "MRP"])
    w.writerow(["KUR-BLU-M", "Indigo cotton kurta - M", 999, 1299, 1999])  # inflated: the low was 1,099
    w.writerow(["KUR-RED-L", "Rust linen kurta - L", 1199, 1499, 2499])  # fine
    w.writerow(["DUP-SLK", "Silk dupatta", 799, 1299, 1299])  # MRP shown as 'was': inflated
    w.writerow(["MUG-TERRA", "Terracotta mug", 349, "", 499])  # no discount
    w.writerow(["BAG-JUTE", "Jute tote bag", 649, 799, 799])  # 'sale' price above the 30-day low
with open("demo-planned-sale.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["SKU", "Selling Price", "Was Price"])
    w.writerow(["MUG-TERRA", 299, 499])
    w.writerow(["BAG-JUTE", 499, 599])
print("wrote demo-orders.csv, demo-prices-today.csv, demo-planned-sale.csv")
