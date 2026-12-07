"""Read-only analytics over retained completed orders, grouped by creation date."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import html

MSK = timezone(timedelta(hours=3))

def summarize(rows, days, now=None):
    now = now or datetime.now(MSK)
    start = now.astimezone(MSK).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days-1)
    totals, products = defaultdict(Decimal), Counter()
    count = missing = 0
    for raw, status in rows:
        if status != 3:
            continue
        try:
            order = json.loads(raw)
            ts = int(order.get("createdDate"))
            if ts > 10**11:
                ts //= 1000
            if not start.timestamp() <= ts <= now.timestamp():
                continue
        except (ValueError, TypeError, AttributeError, OverflowError):
            continue
        count += 1
        items = order.get("products") or []
        if not items:
            missing += 1
        for item in items:
            if not isinstance(item, dict):
                missing += 1
                continue
            try:
                qty = int(item.get("count", 1))
                if qty > 0:
                    products[str(item.get("name") or "Без названия")] += qty
            except (ValueError, TypeError, OverflowError):
                pass
            try:
                amount = Decimal(str(item["sum"]))
                if not amount.is_finite() or not item.get("currencyCode"):
                    raise ValueError()
                totals[str(item["currencyCode"])] += amount
            except (KeyError, ValueError, TypeError, InvalidOperation):
                missing += 1
    return count, totals, products, missing

def report(rows, days, now=None):
    count, totals, products, missing = summarize(rows, days, now)
    out = [f"📊 <b>KiT Analytics · {days} дн.</b>", f"Завершённых заказов: <b>{count}</b>", "", "💰 <b>Оборот товаров</b>"]
    for currency, amount in sorted(totals.items()):
        out.append(f"{amount:,.2f} {html.escape(currency)}".replace(",", " "))
    if not totals:
        out.append("Нет подтверждённых сумм")
    out += ["", "🏆 <b>Популярные товары (шт.)</b>"]
    for i, (name, qty) in enumerate(products.most_common(5), 1):
        out.append(f"{i}. {html.escape(name[:150])} — {qty}")
    if not products:
        out.append("Нет данных")
    if missing:
        out.append(f"⚠️ Записей без суммы/валюты или состава: {missing}")
    out += ["", "По дате создания заказа, МСК. Включены архивные записи локальной базы. История может быть неполной. Без учёта комиссий и выплат."]
    return "\n".join(out)
