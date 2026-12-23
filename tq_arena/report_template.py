"""Build a reviewable sales report without executing uploaded data."""
import csv
import hashlib
import io
from decimal import Decimal, DecimalException

from fastapi import HTTPException


def sales_report(text):
    if not isinstance(text, str) or not text or len(text.encode()) > 90_000:
        raise HTTPException(422, "Choose a UTF-8 CSV up to 90,000 bytes")
    try:
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), strict=True)
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)) or not {"region", "units", "price"} <= set(fields):
            raise ValueError
        rows = 0
        for rows, row in enumerate(reader, 1):
            if None in row or not (row["region"] or "").strip() or len(row["region"]) > 80:
                raise ValueError
            for key in ("units", "price"):
                n = Decimal(row[key])
                if not n.is_finite() or n.copy_abs() > 10**12 or n.as_tuple().exponent < -6:
                    raise ValueError
        if not rows:
            raise ValueError
    except (TypeError, ValueError, DecimalException, csv.Error):
        raise HTTPException(422, "Expected region,units,price with a region and two finite numbers per row") from None
    # Never interpolate user data into executable syntax or Markdown.
    encoded = text.encode().hex()
    source = f"""import csv, io
from decimal import Decimal, localcontext
from collections import defaultdict
import matplotlib.pyplot as plt

data = bytes.fromhex('{encoded}').decode('utf-8-sig')
totals = defaultdict(Decimal)
with localcontext() as context:
    context.prec = 48
    for row in csv.DictReader(io.StringIO(data)):
        totals[row['region'].strip()] += Decimal(row['units']) * Decimal(row['price'])
    total = sum(totals.values())
    print('Total revenue:', total)
    ranked = sorted(totals, key=totals.get, reverse=True)
    if total > 0 and min(totals.values()) >= 0:
        print(ranked[0], 'accounts for', format(totals[ranked[0]] / total, '.1%'), 'of total revenue.')
"""
    return [
        {"kind": "markdown", "source": f"**Sales summary** | {rows} source rows | Calculated locally"},
        {"kind": "code", "source": source},
        {"kind": "code", "source": """top = ranked[:12]
with plt.rc_context({'text.parse_math': False}):
    fig, ax = plt.subplots(figsize=(8, max(2.4, 0.49 * len(top) + 1)))
    bars = ax.barh(range(len(top)), [float(totals[k]) for k in top], height=.53,
                   color=['#176a65'] + ['#8dc7bf'] * (len(top) - 1))
    ax.set_yticks(range(len(top)), [name if len(name) < 24 else name[:21] + '...' for name in top])
    ax.invert_yaxis()
    ax.set_title('Top 12 regions' if len(ranked) > 12 else 'Regional breakdown',
                 loc='left', fontsize=13, weight='bold', color='#18435a', pad=14)
    ax.bar_label(bars, labels=[str(totals[k]) for k in top], padding=5)
    ax.spines[:].set_visible(False)
    ax.set_axisbelow(True)
    ax.grid(axis='x', color='#e2eceb')
    ax.margins(x=.22)
    ax.tick_params(length=0, pad=7, colors='#38505b')
    fig.tight_layout()
    plt.show()
print('Region and revenue')
for region in ranked:
    print(region, totals[region])"""},
        {"kind": "markdown", "source": "### Calculation and source\n\n"
         "Revenue is units multiplied by price, summed by region. "
         "The chart shows up to twelve regions. The total includes every row.\n\n"
         f"CSV SHA-256 \n{hashlib.sha256(text.encode()).hexdigest()}"},
    ]
