"""從 UCI Online Retail II（CC BY 4.0）抽樣，產生示範資料用的購買行為檔。

只保留客戶代號、發票號、日期、商品代碼、數量五欄；客戶代號是原資料的匿名編號，
姓名、Email、地址等都是 seed 時用 Faker 另外生成的。

    uv run --with pandas --with openpyxl python scripts/build_uci_sample.py online_retail_II.xlsx \
        backoffice/integration/demo/fixtures/uci_sample.csv.gz

資料來源：Chen, D. (2012). Online Retail II [Dataset]. UCI Machine Learning Repository.
https://doi.org/10.24432/C5CG6D
"""

import gzip
import random
import sys

import pandas as pd

CUSTOMERS = 1500
MAX_INVOICES = 8  # 每位客戶最多保留幾張發票（避免少數批發客戶灌爆訂單量）
MAX_LINES = 3  # 每張發票最多保留幾行（免費主機記憶體只有 512 MB）
SEED = 42


def main(src: str, dst: str) -> None:
    sheets = pd.read_excel(src, sheet_name=None, dtype={"Invoice": str, "StockCode": str})
    df = pd.concat(sheets.values(), ignore_index=True)
    df = df.dropna(subset=["Customer ID"])
    df = df[df["Quantity"] != 0]
    df["customer"] = df["Customer ID"].astype(int).astype(str)
    rng = random.Random(SEED)
    chosen = sorted(rng.sample(sorted(df["customer"].unique()), CUSTOMERS))
    df = df[df["customer"].isin(set(chosen))].sort_values(["customer", "InvoiceDate", "Invoice"])
    rows = []
    for _, group in df.groupby("customer"):
        invoices = list(dict.fromkeys(group["Invoice"]))
        keep = set(invoices[-MAX_INVOICES:])
        for _, inv in group[group["Invoice"].isin(keep)].groupby("Invoice", sort=False):
            for r in inv.head(MAX_LINES).itertuples():
                rows.append(
                    (r.customer, r.Invoice, r.InvoiceDate.isoformat(), r.StockCode, abs(int(r.Quantity)))
                )
    with gzip.open(dst, "wt", encoding="utf-8", newline="") as fh:
        fh.write("customer,invoice,date,stock_code,quantity\n")
        for row in rows:
            fh.write(",".join(str(x).replace(",", " ") for x in row) + "\n")
    print(f"{len(chosen)} 位客戶、{len({(r[0], r[1]) for r in rows})} 張發票、{len(rows)} 行 → {dst}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
