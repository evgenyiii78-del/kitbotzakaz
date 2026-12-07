"""Render MCP results without interpreting unknown fields as catalog facts."""
import html
import json

LABELS = {"name":"Название","title":"Название","id":"ID","product_id":"ID товара","sku":"Артикул","article":"Артикул","stock":"Остаток","quantity":"Количество","description":"Описание","missing_fields":"Отсутствуют поля","missing_photo":"Нет фото","missing_description":"Нет описания","missing_sku":"Нет артикула","products":"Товары","items":"Позиции","total":"Всего","count":"Количество","issues":"Замечания","has_photo":"Есть фото","has_description":"Есть описание","has_sku":"Есть артикул"}

def lines(value, depth=0):
    if depth > 12:
        yield "…"
    elif isinstance(value, dict):
        for key, val in value.items():
            label = LABELS.get(key, key)
            if isinstance(val, (dict, list)):
                yield f"{label}:"
                yield from lines(val, depth+1)
            else:
                yield f"{label}: {scalar(val)}"
    elif isinstance(value, list):
        if not value:
            yield "Нет записей в ответе"
        for index, item in enumerate(value, 1):
            yield f"— {index} —"
            yield from lines(item, depth+1)
    else:
        yield scalar(value)

def scalar(value):
    if value is None:
        return "Не указано"
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    return str(value)

def render(result, tool, limit=5):
    heading = "📉 Остатки до " + str(limit) + " шт." if tool == "find_low_stock_products" else "📋 Аудит каталога"
    data = result.get("structuredContent")
    if data is None:
        data = []
        for part in result.get("content", []):
            if part.get("type") == "text":
                raw = part.get("text", "")
                try:
                    data.append(json.loads(raw))
                except (ValueError, TypeError):
                    data.append(raw)
        if not data:
            data = "Сервис не вернул текстовых данных."
    # Escape each chunk separately so Telegram HTML is always valid.
    body = "\n".join(lines(data))
    chunks = [body[i:i+550] for i in range(0, len(body), 550)] or [""]
    # Bound Telegram traffic; explicitly report truncation.
    for i, chunk in enumerate(chunks[:20]):
        yield "<b>" + html.escape(heading) + f" · {i+1}/{min(len(chunks),20)}</b>\n" + html.escape(chunk)
    if len(chunks) > 20:
        yield "⚠️ Ответ сокращён: показаны первые 20 сообщений."
