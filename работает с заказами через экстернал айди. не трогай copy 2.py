# --- gemini_bot_v_RECOVERY_STABLE_FINAL.py ---

import json
import logging
import telegram
from telegram.ext import Updater, MessageHandler, Filters, CommandHandler
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import requests
import re
import openai
from datetime import date, timedelta
import os
from dotenv import load_dotenv
from moysklad_client import create_moysklad_client, InventoryStatus
load_dotenv()


# Получаем значения из переменных окружения (секретов)
TELEGRAM_TOKEN = os.getenv("telegram_token")
RETAILCRM_API_KEY = os.getenv("retailcrm_api_key")
RETAILCRM_URL = os.getenv("retailcrm_url")
GOOGLE_SHEET_NAME = os.getenv("google_sheet_name")
OPENAI_API_KEY = os.getenv("openai_api_key")
OPENAI_MODEL = os.getenv("openai_model")
MOYSKLAD_USERNAME = os.getenv("moysklad_username")
MOYSKLAD_PASSWORD = os.getenv("moysklad_password")

# Пример использования:
print("TELEGRAM_TOKEN:", TELEGRAM_TOKEN[:6] + "..." if TELEGRAM_TOKEN else "нет токена")
print("RetailCRM URL:", RETAILCRM_URL)


# --- КОНФИГУРАЦИЯ И ИНИЦИАЛИЗАЦИЯ ---
#try:
#    with open("config.json", "r") as f: config = json.load(f)
#except FileNotFoundError: print("Ошибка: Файл config.json не найден."); exit()

#BOT_TOKEN, RETAILCRM_API_KEY, RETAILCRM_URL, GOOGLE_SHEET_NAME, OPENAI_API_KEY = (
 #   config.get("telegram_token"), config.get("retailcrm_api_key"), config.get("retailcrm_url"),
#    config.get("google_sheet_name"), config.get("openai_api_key")
#)
#if not all([BOT_TOKEN, RETAILCRM_API_KEY, RETAILCRM_URL, GOOGLE_SHEET_NAME, OPENAI_API_KEY]):
#    print("Ошибка: В файле config.json отсутствуют необходимые ключи."); exit()

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

try:
    scope = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]
    creds = ServiceAccountCredentials.from_json_keyfile_name("gspread_credentials.json", scope)
    client = gspread.authorize(creds)
    sheet = client.open(GOOGLE_SHEET_NAME).sheet1
    ALL_PRODUCTS_DATA = sheet.get_all_records()
    logger.info(f"Успешно загружено {len(ALL_PRODUCTS_DATA)} товаров из Google Sheets.")
except Exception as e: logger.error(f"Критическая ошибка при загрузке данных из Google Sheets: {e}"); exit()

try:
    with open("offers_map.json", "r", encoding="utf-8") as f: offer_lookup = json.load(f)
    logger.info("Карта товаров offers_map.json успешно загружена.")
except Exception as e: logger.error(f"Ошибка загрузки offers_map.json: {e}"); exit()

openai_client = openai.OpenAI(api_key=OPENAI_API_KEY)
user_context = {}
UPSELL_ITEMS = ["Увлажняющий крем", "Патчи для глаз"]

# Инициализация клиента МойСклад (опционально)
moysklad_client = None
if MOYSKLAD_USERNAME and MOYSKLAD_PASSWORD:
    try:
        moysklad_client = create_moysklad_client(MOYSKLAD_USERNAME, MOYSKLAD_PASSWORD)
        logger.info("МойСклад клиент успешно инициализирован")
    except Exception as e:
        logger.warning(f"Не удалось инициализировать МойСклад клиент: {e}")
else:
    logger.info("МойСклад credentials не настроены - проверка остатков отключена")
# --- ПРОМПТ ДЛЯ LLM (стабильная рабочая версия) ---
PROMPT_TEMPLATE = (
    "Ты — профессиональный, вежливый и сдержанный ассистент-менеджер. Твоя задача — вести диалог с клиентом и оформить заказ.\n\n"
    "**Твои правила:**\n"
    "1. **Роль:** Всегда оставайся в роли менеджера. На неуместные вопросы отвечай вежливо и возвращай диалог к заказу.\n"
    "2. **Знание цен:** Ты знаешь цены на товары. Если клиент спрашивает цену, отвечай ему, указывая розничную и оптовую цену.\n"
    "{customer_info_block}"
    "3. **Сбор данных:** Собери: список товаров, количество, ФИО, телефон, адрес и дату доставки.\n"
    "4. **Уточнение:** Если название неоднозначно (например, 'ювидерм'), ты **ОБЯЗАН** перечислить варианты из прайса и попросить уточнить.\n"
    "5. **Большие заказы:** Если клиент запрашивает более 30 штук любого товара, сообщи: 'Для больших заказов необходимо индивидуальное согласование. Свяжитесь с менеджером для уточнения условий.'\n"
    "6. **Наличие товаров:** Не обещай конкретные сроки доставки без проверки наличия. Используй фразы: 'проверим наличие', 'уточним у склада'.\n"
    "7. **Финальный вопрос:** Когда у тебя есть ВСЕ данные, задай **ОДИН** финальный вопрос: 'Отлично, все данные для заказа есть. Хотите добавить что-то еще?'\n"
    "8. **Завершение:** Если клиент отвечает 'нет' или 'все', немедленно, **без прощальных фраз и без накладной**, верни JSON со всей информацией о заказе.\n\n"
    "**Актуальный прайс-лист с синонимами:**\n{PRICE_LIST}\n\n"
    "**СТРОГИЙ ФОРМАТ JSON:**\n```json\n"
    '{{"action": "create_order", "customer_details": {{"full_name": "...", "phone": "..."}}, "delivery_details": {{"address_text": "...", "delivery_date_text": "..."}}, "items": [{{"name": "...", "quantity": ...}}]}}\n'
    "```"
)
CUSTOMER_INFO_TEMPLATE = (
    "\n**ИНФОРМАЦИЯ О КЛИЕНТЕ:**\n"
    "Ты знаешь этого клиента. **НЕ СПРАШИВАЙ** его данные заново, а **ПРЕДЛАГАЙ** их для подтверждения.\n"
    "- Имя: {full_name}\n- Телефон: {phone}\n- Адрес: {address}\n"
    "**ВАЖНО:** Если клиент предоставляет новые данные (например, новое имя или адрес), используй в финальном JSON именно их, а не старые."
)

# --- ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ---
def add_to_dialog_history(chat_id, role, content):
    if chat_id not in user_context: user_context[chat_id] = {}
    if "dialog_history" not in user_context[chat_id]: user_context[chat_id]["dialog_history"] = []
    user_context[chat_id]["dialog_history"].append({"role": role, "content": content})

def normalize_phone(phone):
    clean_phone = re.sub(r'[^0-9]', '', str(phone))
    if len(clean_phone) == 11 and (clean_phone.startswith('7') or clean_phone.startswith('8')):
        return '+7' + clean_phone[1:]
    if len(clean_phone) == 10:
        return '+7' + clean_phone
    return phone

def get_product_by_name(name):
    normalized_search_name = re.sub(r'[\s()]', '', name.lower())
    for product in ALL_PRODUCTS_DATA:
        if re.sub(r'[\s()]', '', product.get('Товар', '').lower()) == normalized_search_name: return product
    for product in ALL_PRODUCTS_DATA:
        synonyms = [re.sub(r'[\s()]', '', s.lower()) for s in product.get('Синонимы', '').split(',')]
        if normalized_search_name in synonyms: return product
    return None

def check_inventory_and_build_receipt(items_from_llm):
    """
    Проверяет наличие товаров в МойСклад и формирует чек с учетом остатков
    """
    receipt_lines, processed_items, total_sum = ["*Ваш заказ:*"], [], 0
    inventory_issues = []
    
    for item in items_from_llm:
        product_data = get_product_by_name(item['name'])
        if not product_data: 
            continue
            
        quantity = int(item.get('quantity', 0))
        if quantity == 0: 
            continue
            
        # Получаем цены
        try:
            price_retail_str = str(product_data.get('Розница', '0')).replace('₽', '').replace('\xa0', '').strip()
            price_bulk_str = str(product_data.get('От 3х шт.', price_retail_str)).replace('₽', '').replace('\xa0', '').strip()
            price_retail, price_bulk = int(price_retail_str), int(price_bulk_str)
        except (ValueError, TypeError): 
            continue
            
        final_price = price_bulk if quantity >= 3 else price_retail
        item_sum = final_price * quantity
        
        # Проверяем наличие в МойСклад если клиент подключен
        inventory_status = None
        if moysklad_client:
            # Ищем ID товара в offers_map
            product_name_lower = product_data['Товар'].lower().strip()
            moysklad_id = offer_lookup.get(product_name_lower)
            
            if moysklad_id:
                inventory_info = moysklad_client.check_inventory_safe(moysklad_id, quantity)
                inventory_status = inventory_info.status
                
                # Если товара нет или нужно согласование
                if not inventory_info.can_fulfill:
                    inventory_issues.append({
                        "product": product_data['Товар'],
                        "quantity": quantity,
                        "message": inventory_info.message,
                        "status": inventory_status
                    })
                    
                    # Для больших заказов и отсутствующих товаров не добавляем в заказ
                    if inventory_status in [InventoryStatus.OUT_OF_STOCK, InventoryStatus.LARGE_ORDER]:
                        continue
        
        # Добавляем товар в заказ
        total_sum += item_sum
        status_mark = ""
        if inventory_status == InventoryStatus.LOW_STOCK:
            status_mark = " ⚠️"
        elif inventory_status == InventoryStatus.LARGE_ORDER:
            status_mark = " 🔔"
            
        receipt_lines.append(f"- {product_data['Товар']} ({quantity} шт.) x {final_price} ₽ = *{item_sum} ₽*{status_mark}")
        processed_items.append({
            "name": product_data['Товар'], 
            "quantity": quantity, 
            "price": final_price,
            "inventory_status": inventory_status
        })
    
    receipt_lines.append(f"\n*Итого к оплате: {total_sum} ₽*")
    
    # Добавляем информацию о проблемах с наличием
    if inventory_issues:
        receipt_lines.append("\n*Информация о наличии:*")
        for issue in inventory_issues:
            if issue["status"] == InventoryStatus.LOW_STOCK:
                receipt_lines.append(f"⚠️ {issue['product']}: {issue['message']}")
            elif issue["status"] == InventoryStatus.OUT_OF_STOCK:
                receipt_lines.append(f"❌ {issue['product']}: {issue['message']}")
            elif issue["status"] == InventoryStatus.LARGE_ORDER:
                receipt_lines.append(f"🔔 {issue['product']}: {issue['message']}")
    
    return "\n".join(receipt_lines), processed_items, total_sum, inventory_issues

def calculate_price_and_build_receipt(items_from_llm):
    receipt_lines, processed_items, total_sum = ["*Ваш заказ:*"], [], 0
    for item in items_from_llm:
        product_data = get_product_by_name(item['name'])
        if not product_data: continue
        quantity = int(item.get('quantity', 0))
        if quantity == 0: continue
        try:
            price_retail_str = str(product_data.get('Розница', '0')).replace('₽', '').replace('\xa0', '').strip()
            price_bulk_str = str(product_data.get('От 3х шт.', price_retail_str)).replace('₽', '').replace('\xa0', '').strip()
            price_retail, price_bulk = int(price_retail_str), int(price_bulk_str)
        except (ValueError, TypeError): continue
        final_price = price_bulk if quantity >= 3 else price_retail
        item_sum = final_price * quantity
        total_sum += item_sum
        receipt_lines.append(f"- {product_data['Товар']} ({quantity} шт.) x {final_price} ₽ = *{item_sum} ₽*")
        processed_items.append({"name": product_data['Товар'], "quantity": quantity, "price": final_price})
    receipt_lines.append(f"\n*Итого к оплате: {total_sum} ₽*")
    return "\n".join(receipt_lines), processed_items, total_sum

def convert_human_date_to_iso(text_date):
    today, lower_text = date.today(), text_date.lower().strip()
    target_date = None
    date_match = re.search(r'(\d{1,2})[./-](\d{1,2})[./-](\d{4})', lower_text)
    if date_match:
        try:
            day, month, year = map(int, date_match.groups())
            target_date = date(year, month, day)
        except ValueError: pass
    else:
        weekdays = {"понедельник": 0, "вторник": 1, "среда": 2, "четверг": 3, "пятница": 4, "суббота": 5, "воскресенье": 6}
        if "сегодня" in lower_text: target_date = today
        elif "завтра" in lower_text: target_date = today + timedelta(days=1)
        elif "послезавтра" in lower_text: target_date = today + timedelta(days=2)
        else:
            for day_name, day_num in weekdays.items():
                if day_name in lower_text:
                    days_ahead = day_num - today.weekday()
                    if days_ahead < 0: days_ahead += 7
                    target_date = today + timedelta(days=days_ahead); break
    if target_date:
        months_ru = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
        weekdays_ru = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
        pretty_date = f"{weekdays_ru[target_date.weekday()]}, {target_date.day} {months_ru[target_date.month - 1]}"
        time_match = re.search(r'после \d{1,2}|вечером|утром|в \d{1,2}:\d{2}', lower_text)
        if time_match: pretty_date += f" ({time_match.group(0)})"
        return target_date.isoformat(), pretty_date
    return "", text_date

# --- ФУНКЦИИ РАБОТЫ С CRM ---
def find_customer_in_crm(phone=None, telegram_id=None):
    """Поиск клиента в CRM по номеру телефона или telegram_id."""
    url = f"{RETAILCRM_URL}/api/v5/customers"
    params = {"apiKey": RETAILCRM_API_KEY}
    search_key = ""
    if telegram_id:
        params["filter[customFields][telegram_id]"] = str(telegram_id)
        search_key = f"telegram_id {telegram_id}"
    elif phone:
        params["filter[phone]"] = normalize_phone(phone)
        search_key = f"phone {phone}"
    else:
        return None
    try:
        response = requests.get(url, params=params)
        response.raise_for_status()
        data = response.json()
        if data.get("success") and data.get("customers"):
            customer = data["customers"][0]
            logger.info(f"Найден клиент в CRM по {search_key}")
            return {
                "id": customer.get("id"),
                "full_name": f"{customer.get('firstName', '')} {customer.get('lastName', '')}".strip(),
                "phone": customer.get("phones", [{}])[0].get("number", ""),
                "address": customer.get("address", {}).get("text", ""),
            }
    except requests.exceptions.HTTPError as e:
        logger.error(
            f"Ошибка HTTP при поиске клиента: {e.response.status_code} - {e.response.text}"
        )
    except Exception as e:
        logger.error(f"Ошибка при поиске клиента в CRM: {e}")
    return None

def create_or_update_customer_in_crm(order_data, telegram_user):
    details = order_data.get("customer_details", {})
    delivery_details = order_data.get("delivery_details", {})
    full_name = details.get("full_name")
    phone = details.get("phone")
    address = delivery_details.get("address_text")

    if not phone:
        logger.error("Телефон не указан, клиент не может быть создан.")
        return None

    # externalId по телеграму
    external_id = f"tg-{telegram_user.id}"

    # Попробуем найти клиента в CRM
    customer = find_customer_in_crm(phone=phone)
    name_parts = full_name.split() if full_name else []

    # Собираем данные для CRM
    customer_data = {
        "externalId": external_id,
        "firstName": name_parts[0] if name_parts else "",
        "lastName": " ".join(name_parts[1:]) if len(name_parts) > 1 else "",
        "phones": [{"number": normalize_phone(phone)}],
        "address": {"text": address},
        "customFields": {
            "telegram_id": str(telegram_user.id),
            "telegram_username": str(telegram_user.username),
            "telegram_fullname": full_name or "",
        },
    }

    # Если клиент найден, привязываем ему externalId через fix-external-ids
    if customer and customer.get("id"):
        try:
            fix_url = f"{RETAILCRM_URL}/api/v5/customers/fix-external-ids"
            fix_payload = {
                "apiKey": RETAILCRM_API_KEY,
                "customers": json.dumps([{"id": customer["id"], "externalId": external_id}], ensure_ascii=False)
            }
            fix_resp = requests.post(fix_url, data=fix_payload)
            fix_resp.raise_for_status()
            logger.info(f"Привязка externalId: {fix_resp.json()}")
        except Exception as e:
            logger.error(f"Ошибка при fix-external-ids: {e}")

    # Теперь используем externalId для обновления/создания
    url = f"{RETAILCRM_URL}/api/v5/customers/{external_id}/edit?by=externalId"
    payload = {
        "apiKey": RETAILCRM_API_KEY,
        "site": "allfillers",
        "customer": json.dumps(customer_data, ensure_ascii=False),
    }

    logger.info(f"URL для запроса: {url}")
    logger.info(f"Payload для CRM: {json.dumps(payload, ensure_ascii=False)}")

    try:
        response = requests.post(url, data=payload)
        response.raise_for_status()
        data = response.json()
        logger.info(f"[DEBUG CRM] Ответ: {data}")

        if data.get("success"):
            customer_id = data.get("id") or (data.get("customer", {}) or {}).get("id")
            logger.info(f"Клиент {customer_id} успешно создан/обновлен.")
            return customer_id
        else:
            logger.error(f"RetailCRM вернул ошибку: {data}")

    except requests.exceptions.HTTPError as e:
        logger.error(f"Ошибка HTTP при работе с клиентом: {e.response.status_code} - {e.response.text}")
    except Exception as e:
        logger.error(f"Ошибка при создании/обновлении клиента: {e}")

    return None

def create_order_in_crm(order_data, user_info, dialog_history):
    customer_id = create_or_update_customer_in_crm(order_data, user_info)
    if not customer_id: return "Не удалось создать или найти карточку клиента в CRM."
    items_with_prices = order_data["items"]
    crm_items = []
    for item in items_with_prices:
        lookup_name = item.get("name", "").lower().strip()
        product_id = offer_lookup.get(lookup_name)
        if not product_id: logger.warning(f"Товар '{lookup_name}' не найден. Пропускаем."); continue
        crm_items.append({"offer": {"externalId": str(product_id)}, "quantity": item['quantity'], "initialPrice": item['price']})
    if not crm_items: return "Не удалось добавить товары в заказ."
    customer_details = order_data.get("customer_details", {})
    delivery_details = order_data.get("delivery_details", {})
    full_name, phone = customer_details.get("full_name"), customer_details.get("phone")
    name_parts = full_name.split()
    iso_delivery_date, delivery_comment_text = convert_human_date_to_iso(delivery_details.get("delivery_date_text", ""))
    dialog_log = "\n".join([f"{'Клиент' if m['role'] == 'user' else 'Менеджер'}: {m['content']}" for m in dialog_history])
    order_payload = {"customer": {"id": customer_id}, "firstName": name_parts[0], "lastName": " ".join(name_parts[1:]) if len(name_parts) > 1 else "", "phone": normalize_phone(phone), "orderMethod": "telegram", "status": "new", "items": crm_items, "delivery": {"code": "courier", "address": {"text": delivery_details.get("address_text", "")}, "date": iso_delivery_date, "comment": delivery_comment_text}, "customerComment": dialog_log}
    url = f"{RETAILCRM_URL}/api/v5/orders/create"
    try:
        response = requests.post(url, data={"apiKey": RETAILCRM_API_KEY, "order": json.dumps(order_payload, ensure_ascii=False)}); response.raise_for_status()
        data = response.json()
        if data.get("success"):
            order_id = data.get("order", {}).get("id", "N/A"); logger.info(f"✅✅✅ ЗАКАЗ #{order_id} УСПЕШНО СОЗДАН В CRM! ✅✅✅"); return None
        else: logger.error(f"Ошибка CRM: {data}"); return f"Ошибка регистрации: {data.get('errorMsg', 'Неизвестная ошибка')}"
    except requests.exceptions.HTTPError as e: logger.error(f"Ошибка HTTP: {e}\nОтвет: {e.response.text}"); return f"Ошибка сервера CRM: {e.response.status_code}."
    except requests.exceptions.RequestException as e: logger.error(f"Ошибка сети: {e}"); return "Ошибка сети."
def edit_order(order_id, products):
    """Обновляет список товаров в существующем заказе."""
    url = f"{RETAILCRM_URL}/api/v5/orders/{order_id}/edit"
    items = []
    for item in products:
        product_id = offer_lookup.get(item.get("name", "").lower().strip())
        if not product_id:
            logger.warning(f"Товар '{item.get('name')}' не найден. Пропускаем")
            continue
        items.append({
            "offer": {"externalId": str(product_id)},
            "quantity": item.get("quantity", 1),
        })
    if not items:
        logger.error("Нет товаров для обновления заказа")
        return False
    payload = {"order": json.dumps({"id": order_id, "items": items}, ensure_ascii=False)}
    try:
        response = requests.post(url, data={"apiKey": RETAILCRM_API_KEY, **payload})
        response.raise_for_status()
        data = response.json()
        return bool(data.get("success"))
    except Exception as e:
        logger.error(f"Ошибка при обновлении заказа {order_id}: {e}")
        return False

def cancel_order(order_id):
    """Отменяет заказ в CRM."""
    url = f"{RETAILCRM_URL}/api/v5/orders/{order_id}/edit"
    payload = {"order": json.dumps({"id": order_id, "status": "cancelled"}, ensure_ascii=False)}
    try:
        response = requests.post(url, data={"apiKey": RETAILCRM_API_KEY, **payload})
        response.raise_for_status()
        return response.json().get("success", False)
    except Exception as e:
        logger.error(f"Ошибка при отмене заказа {order_id}: {e}")
        return False

def generate_invoice_text(order):
    """Формирует текстовый чек для отправки в чат."""
    lines = ["*Чек:*"]
    total = 0
    for item in order.get("items", []):
        item_sum = item["price"] * item.get("quantity", 1)
        total += item_sum
        lines.append(f"- {item['name']} x {item['quantity']} = {item_sum} ₽")
    lines.append(f"\n*Итого:* {total} ₽")
    return "\n".join(lines)

def get_llm_decision(chat_id, user_message, price_list_text):
    add_to_dialog_history(chat_id, "user", user_message)
    current_context = user_context.get(chat_id, {})
    dialog_history, customer_info_block = current_context.get("dialog_history", []), ""
    if current_context.get("known_customer"):
        customer_data = current_context["known_customer"]
        customer_info_block = CUSTOMER_INFO_TEMPLATE.format(full_name=customer_data.get("full_name", ""), phone=customer_data.get("phone", ""), address=customer_data.get("address", ""))
    system_prompt = PROMPT_TEMPLATE.format(PRICE_LIST=price_list_text, customer_info_block=customer_info_block)
    all_messages = [{"role": "system", "content": system_prompt}] + dialog_history
    try:
        response = openai_client.chat.completions.create(model="gpt-4o-mini", messages=all_messages, temperature=0.1, max_tokens=1500)
        answer = response.choices[0].message.content.strip()
        logger.info(f"Ответ от LLM для chat_id {chat_id}:\n{answer}")
        add_to_dialog_history(chat_id, "assistant", answer)
        return parse_llm_response(answer)
    except Exception as e: logger.error(f"Ошибка API: {e}"); return "К сожалению, произошла ошибка связи с ассистентом.", None

def parse_llm_response(llm_full_text):
    json_data, text_reply = None, llm_full_text
    match = re.search(r"```json\s*({.*?})\s*```", llm_full_text, re.DOTALL)
    if match:
        json_str = match.group(1)
        try: json_data, text_reply = json.loads(json_str), llm_full_text.replace(match.group(0), "").strip()
        except json.JSONDecodeError as e: logger.error(f"Ошибка парсинга JSON: {e}\n{json_str}"); text_reply = "Извините, техническая ошибка."
    return text_reply, json_data

# --- ОБРАБОТЧИКИ TELEGRAM ---
def start(update, context):
    user, chat_id = update.message.from_user, update.message.chat_id
    logger.info(f"Пользователь {user.first_name} ({user.id}) начал диалог.")
    user_context[chat_id] = {"dialog_history": []}
    customer_data = find_customer_in_crm(telegram_id=user.id)
    if customer_data:
        user_context[chat_id]["known_customer"] = customer_data
        welcome_message = f"Здравствуйте, *{customer_data['full_name']}*! Рад вас снова видеть. Что бы вы хотели заказать?"
    else: welcome_message = "Здравствуйте! Я ваш персональный менеджер. Что бы вы хотели заказать?"
    update.message.reply_text(welcome_message, parse_mode='Markdown')

def handle_message(update, context):
    chat_id, user, user_message = update.message.chat_id, update.message.from_user, update.message.text.strip()
    if not user_message:
        return
    if chat_id not in user_context:
        logger.info(f"Первое сообщение в сессии от {user.first_name} ({user.id}). Ищем в CRM.")
        user_context[chat_id] = {"dialog_history": []}
        customer_data = find_customer_in_crm(telegram_id=user.id)
        if customer_data:
            user_context[chat_id]["known_customer"] = customer_data

    session = user_context[chat_id]
    if session.get("upsell_stage"):
        order_json = session.pop("pending_order")
        if user_message.lower() in ("да", "yes", "ага", "конечно"):
            for upsell_name in UPSELL_ITEMS:
                product = get_product_by_name(upsell_name)
                if not product:
                    continue
                price = int(str(product.get('Розница', '0')).replace('₽', '').replace('\xa0', '').strip())
                order_json["items"].append({"name": product['Товар'], "quantity": 1, "price": price})
            update.message.reply_text("Дополнительные товары добавлены.")
        else:
            update.message.reply_text("Хорошо, без дополнительных товаров.")
        session.pop("upsell_stage", None)
        receipt_text = generate_invoice_text(order_json)
        delivery_details = order_json.get("delivery_details", {})
        _, pretty_delivery_date = convert_human_date_to_iso(delivery_details.get("delivery_date_text", "не указана"))
        final_message = (
            f"{receipt_text}\n\nДоставка по адресу: *{delivery_details.get('address_text', 'не указан')}*\n"
            f"Дата: *{pretty_delivery_date}*\n\n"
            "Спасибо за ваш заказ! Курьер свяжется с вами для уточнения деталей."
        )
        try:
            update.message.reply_text(final_message, parse_mode='Markdown')
        except telegram.error.BadRequest:
            update.message.reply_text(final_message)

        dialog_history = session.get("dialog_history", [])
        error_message = create_order_in_crm(order_json, user, dialog_history)
        if error_message:
            update.message.reply_text(f"*Ошибка при создании заказа:* {error_message}", parse_mode='Markdown')
        if not error_message:
            user_context.pop(chat_id, None)
        return
    logger.info(f"Получено сообщение от {chat_id}: '{user_message}'")
    price_list_text = "\n".join([f"- {p['Товар']} (синонимы: {p.get('Синонимы', '')}), цена: {p['Розница']}, от 3-х шт: {p['От 3х шт.']}" for p in ALL_PRODUCTS_DATA if all(k in p for k in ['Товар', 'Розница', 'От 3х шт.'])])
    text_reply, order_json = get_llm_decision(chat_id, user_message, price_list_text)
    if order_json and order_json.get("action") == "create_order":
        logger.info(f"LLM вернула JSON для обработки заказа: {order_json}")
        # Используем новую функцию с проверкой остатков
        receipt_text, processed_items, _, inventory_issues = check_inventory_and_build_receipt(order_json.get("items", []))
        
        if not processed_items:
            update.message.reply_text("К сожалению, не удалось распознать товары в вашем заказе.", parse_mode='Markdown'); return
        
        # Проверяем критические проблемы с наличием
        critical_issues = [issue for issue in inventory_issues if issue["status"] in [InventoryStatus.OUT_OF_STOCK, InventoryStatus.LARGE_ORDER]]
        
        if critical_issues:
            # Если есть критические проблемы - отправляем сообщение и не продолжаем заказ
            issue_text = "\n".join([f"• {issue['product']}: {issue['message']}" for issue in critical_issues])
            message = f"⚠️ *Обнаружены проблемы с наличием товаров:*\n\n{issue_text}\n\nПожалуйста, свяжитесь с менеджером для уточнения."
            try:
                update.message.reply_text(message, parse_mode='Markdown')
            except telegram.error.BadRequest:
                update.message.reply_text(message)
            return
        
        order_json["items"] = processed_items
        session["pending_order"] = order_json
        session["upsell_stage"] = True
        upsell_text = "\n".join([f"- {name}" for name in UPSELL_ITEMS])
        prompt = (
            f"{receipt_text}\n\nВозможно, вас заинтересует:\n{upsell_text}\nДобавить?"
        )
        try:
            update.message.reply_text(prompt, parse_mode='Markdown')
        except telegram.error.BadRequest:
            update.message.reply_text(prompt)
        return
    elif text_reply:
        try: update.message.reply_text(text_reply, parse_mode='Markdown')
        except telegram.error.BadRequest: update.message.reply_text(text_reply)

def cancel(update, context):
    chat_id = update.message.chat_id; update.message.reply_text("Диалог сброшен.", parse_mode='Markdown')
    if chat_id in user_context: del user_context[chat_id]; logger.info(f"Диалог сброшен для {chat_id}.")

def error_handler(update, context): logger.warning(f'Update "{update}" caused error "{context.error}"')

def main():
    updater = Updater(TELEGRAM_TOKEN, use_context=True); dp = updater.dispatcher
    dp.add_handler(CommandHandler("start", start)); dp.add_handler(CommandHandler("cancel", cancel))
    dp.add_handler(MessageHandler(Filters.text & ~Filters.command, handle_message)); dp.add_error_handler(error_handler)
    logger.info("Бот запускается..."); updater.start_polling(); updater.idle()

if __name__ == "__main__": main()