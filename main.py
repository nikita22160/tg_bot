import os
import json
import uuid
import sqlite3
import asyncio
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List

from dotenv import load_dotenv

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton
)

from yookassa import Configuration, Payment


# ----------------------------
# ENV
# ----------------------------
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "").strip()
ADMIN_IDS = set(int(x.strip()) for x in (os.getenv("ADMIN_IDS", "") or "").split(",") if x.strip().isdigit())

SUPPORT_TEXT = os.getenv("SUPPORT_TEXT", "Техподдержка: https://t.me/your_support").strip()

PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()

DB_PATH = os.getenv("DB_PATH", "/app/db.sqlite3").strip()
PRODUCTS_PATH = os.getenv("PRODUCTS_PATH", "/app/products.json").strip()

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is empty in .env")
if not PUBLIC_BASE_URL:
    raise RuntimeError("PUBLIC_BASE_URL is empty in .env")
if not WEBHOOK_SECRET:
    raise RuntimeError("WEBHOOK_SECRET is empty in .env")


# ----------------------------
# DB
# ----------------------------
def db_conn():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    con = db_conn()
    cur = con.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS settings (
        k TEXT PRIMARY KEY,
        v TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS payments (
        payment_id TEXT PRIMARY KEY,
        tg_user_id INTEGER NOT NULL,
        product_id TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS purchases (
        tg_user_id INTEGER NOT NULL,
        product_id TEXT NOT NULL,
        paid_at TEXT NOT NULL,
        payment_id TEXT NOT NULL,
        UNIQUE(tg_user_id, product_id)
    )
    """)

    con.commit()
    con.close()


def set_setting(k: str, v: str):
    con = db_conn()
    cur = con.cursor()
    cur.execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))
    con.commit()
    con.close()


def get_setting(k: str) -> Optional[str]:
    con = db_conn()
    cur = con.cursor()
    cur.execute("SELECT v FROM settings WHERE k=?", (k,))
    row = cur.fetchone()
    con.close()
    return row["v"] if row else None


def save_payment(payment_id: str, tg_user_id: int, product_id: str, status: str):
    con = db_conn()
    cur = con.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO payments(payment_id, tg_user_id, product_id, status, created_at) VALUES(?,?,?,?,?)",
        (payment_id, tg_user_id, product_id, status, datetime.utcnow().isoformat())
    )
    con.commit()
    con.close()


def get_payment(payment_id: str) -> Optional[sqlite3.Row]:
    con = db_conn()
    cur = con.cursor()
    cur.execute("SELECT * FROM payments WHERE payment_id=?", (payment_id,))
    row = cur.fetchone()
    con.close()
    return row


def mark_purchase(tg_user_id: int, product_id: str, payment_id: str) -> bool:
    """
    Возвращает True если покупка добавлена впервые, False если уже была.
    """
    con = db_conn()
    cur = con.cursor()
    try:
        cur.execute(
            "INSERT INTO purchases(tg_user_id, product_id, paid_at, payment_id) VALUES(?,?,?,?)",
            (tg_user_id, product_id, datetime.utcnow().isoformat(), payment_id)
        )
        con.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        con.close()


def list_purchases(tg_user_id: int) -> List[str]:
    con = db_conn()
    cur = con.cursor()
    cur.execute("SELECT product_id FROM purchases WHERE tg_user_id=?", (tg_user_id,))
    rows = cur.fetchall()
    con.close()
    return [r["product_id"] for r in rows]


# ----------------------------
# Products
# ----------------------------
def load_products() -> List[Dict[str, Any]]:
    with open(PRODUCTS_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    # нормализуем
    for p in data:
        if "channel_id" not in p:
            p["channel_id"] = None
    return data


def save_products(products: List[Dict[str, Any]]):
    with open(PRODUCTS_PATH, "w", encoding="utf-8") as f:
        json.dump(products, f, ensure_ascii=False, indent=2)


def get_product(products: List[Dict[str, Any]], product_id: str) -> Optional[Dict[str, Any]]:
    for p in products:
        if p["id"] == product_id:
            return p
    return None


# ----------------------------
# Keyboards
# ----------------------------
def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎀 Гайды 🎀")],
            [KeyboardButton(text="🎁 Мои покупки 🎁")],
            [KeyboardButton(text="🛠 Тех.поддержка 🛠")]
        ],
        resize_keyboard=True
    )


def guides_list_kb(products: List[Dict[str, Any]]) -> InlineKeyboardMarkup:
    btns = []
    for p in products:
        btns.append([InlineKeyboardButton(text=p["title"], callback_data=f"guide:{p['id']}")])
    return InlineKeyboardMarkup(inline_keyboard=btns)


def guide_details_kb(product_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 Оплатить", callback_data=f"pay:{product_id}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="back:guides")]
    ])


def pay_link_kb(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Перейти к оплате", url=url)]
    ])


def channel_kb(invite_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Перейти в закрытый канал", url=invite_url)]
    ])


# ----------------------------
# YooKassa helpers
# ----------------------------
def yk_configured() -> bool:
    return bool(get_setting("yookassa_shop_id")) and bool(get_setting("yookassa_secret_key"))


def yk_setup_from_db():
    shop_id = get_setting("yookassa_shop_id")
    secret_key = get_setting("yookassa_secret_key")
    if not shop_id or not secret_key:
        raise RuntimeError("YooKassa is not configured. Use /admin_connect")
    Configuration.account_id = shop_id
    Configuration.secret_key = secret_key


def create_yk_payment(amount_rub: int, description: str, tg_user_id: int, product_id: str) -> Payment:
    yk_setup_from_db()

    idempotence_key = str(uuid.uuid4())
    payload = {
        "amount": {"value": f"{amount_rub:.2f}", "currency": "RUB"},
        "confirmation": {
            "type": "redirect",
            "return_url": f"{PUBLIC_BASE_URL}/return"
        },
        "capture": True,
        "description": description,
        "metadata": {
            "tg_user_id": str(tg_user_id),
            "product_id": product_id
        }
    }
    return Payment.create(payload, idempotence_key)


async def grant_access(bot: Bot, products: List[Dict[str, Any]], tg_user_id: int, product_id: str, payment_id: str):
    """
    Выдает доступ: создает инвайт в канал (member_limit=1) и отправляет пользователю.
    """
    product = get_product(products, product_id)
    if not product:
        return

    channel_id = product.get("channel_id")
    if not channel_id:
        await bot.send_message(
            tg_user_id,
            "Оплата прошла ✅\nНо канал ещё не привязан. Напиши администратору."
        )
        return

    # Ссылка одноразовая, можно сделать с ограничением по времени
    expire_date = datetime.utcnow() + timedelta(hours=24)

    try:
        invite = await bot.create_chat_invite_link(
            chat_id=int(channel_id),
            member_limit=1,
            expire_date=int(expire_date.timestamp())
        )
        await bot.send_message(
            tg_user_id,
            "✅ Спасибо за оплату!\nНажмите кнопку ниже, чтобы перейти в закрытый канал:",
            reply_markup=channel_kb(invite.invite_link)
        )
    except Exception as e:
        await bot.send_message(
            tg_user_id,
            "Оплата прошла ✅\nНо я не смог создать ссылку в канал.\n"
            "Проверь, что бот добавлен в админы канала и имеет право 'Приглашать пользователей'."
        )


# ----------------------------
# Bot + FastAPI
# ----------------------------
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
app = FastAPI()

PRODUCTS_CACHE: List[Dict[str, Any]] = []


@app.on_event("startup")
async def startup_event():
    global PRODUCTS_CACHE
    init_db()
    PRODUCTS_CACHE = load_products()
    # запускаем бота (polling) внутри того же процесса
    asyncio.create_task(dp.start_polling(bot))


@app.on_event("shutdown")
async def shutdown_event():
    await bot.session.close()


# ----------------------------
# Web endpoints
# ----------------------------
@app.get("/return", response_class=HTMLResponse)
async def pay_return():
    # Простая страница "вернитесь в телеграм"
    link = f"https://t.me/{BOT_USERNAME}" if BOT_USERNAME else "Откройте Telegram и вернитесь в чат с ботом."
    html = f"""
    <html>
      <head><meta charset="utf-8"><title>Оплата</title></head>
      <body style="font-family: Arial; padding: 24px;">
        <h2>Спасибо! Если оплата успешна — бот пришлёт доступ автоматически ✅</h2>
        <p><a href="{link}">Вернуться в Telegram</a></p>
      </body>
    </html>
    """
    return HTMLResponse(content=html)


@app.post("/yookassa/webhook/{secret}")
async def yk_webhook(secret: str, request: Request):
    if secret != WEBHOOK_SECRET:
        raise HTTPException(status_code=404, detail="Not found")

    data = await request.json()
    event = data.get("event")
    obj = data.get("object") or {}
    payment_id = obj.get("id")

    # Быстро отвечаем 200, но обработаем внутри
    asyncio.create_task(process_yk_event(event, payment_id))
    return {"ok": True}


async def process_yk_event(event: str, payment_id: Optional[str]):
    if not payment_id:
        return

    # Проверяем что payment_id есть в  базе
    local = get_payment(payment_id)
    if not local:
        return

    try:
        # Перепроверяем статус оплатой через API
        yk_setup_from_db()
        p: Payment = Payment.find_one(payment_id)

        status = getattr(p, "status", None)
        paid = getattr(p, "paid", None)

        save_payment(payment_id, int(local["tg_user_id"]), local["product_id"], status or "unknown")

        # Успех
        if status == "succeeded" and paid is True:
            tg_user_id = int(local["tg_user_id"])
            product_id = local["product_id"]

            first_time = mark_purchase(tg_user_id, product_id, payment_id)
            if first_time:
                await grant_access(bot, PRODUCTS_CACHE, tg_user_id, product_id, payment_id)
    except Exception:
        return


# ----------------------------
# Commands / Handlers
# ----------------------------
@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer(
        "Приветствуем ✨\n\nЧтобы приобрести гайд — нажмите кнопку «🎀 Гайды 🎀».",
        reply_markup=main_menu_kb()
    )


@dp.message(Command("myid"))
async def cmd_myid(message: Message):
    await message.answer(f"Ваш user_id: `{message.from_user.id}`", parse_mode="Markdown")


@dp.message(Command("admin"))
async def cmd_admin(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    text = (
        "Админ-панель:\n"
        "1) /admin_connect — подключить ЮKassa (shopId + secretKey)\n"
        "2) /admin_status — показать статус\n"
        "3) Перешли пост из канала сюда (FORWARD), чтобы бот поймал channel_id\n"
    )
    await message.answer(text)


@dp.message(Command("admin_connect"))
async def cmd_admin_connect(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    await message.answer("Пришли мне `shopId` одним сообщением (только цифры).", parse_mode="Markdown")
    set_setting("admin_step", "wait_shopid")


@dp.message(Command("admin_status"))
async def cmd_admin_status(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    shop_id = get_setting("yookassa_shop_id")
    channel_ids = {p["id"]: p.get("channel_id") for p in PRODUCTS_CACHE}

    await message.answer(
        "Статус:\n"
        f"- YooKassa подключена: {'✅' if shop_id else '❌'}\n"
        f"- WEBHOOK URL: {PUBLIC_BASE_URL}/yookassa/webhook/{WEBHOOK_SECRET}\n"
        f"- Каналы: {json.dumps(channel_ids, ensure_ascii=False)}"
    )


@dp.message()
async def admin_steps_and_menu(message: Message):
    # Админ "мастер" ввода shopId/secretKey
    if message.from_user.id in ADMIN_IDS:
        step = get_setting("admin_step")
        if step == "wait_shopid":
            shop_id = message.text.strip()
            if not shop_id.isdigit():
                await message.answer("shopId должен быть числом. Пришли ещё раз.")
                return
            set_setting("yookassa_shop_id", shop_id)
            set_setting("admin_step", "wait_secret")
            await message.answer("Теперь пришли `secretKey` одним сообщением.", parse_mode="Markdown")
            return

        if step == "wait_secret":
            secret = message.text.strip()
            if len(secret) < 10:
                await message.answer("secretKey выглядит слишком коротким. Пришли ещё раз.")
                return
            set_setting("yookassa_secret_key", secret)
            set_setting("admin_step", "")
            await message.answer("✅ ЮKassa подключена! Теперь настроим HTTP-уведомления (webhook) в кабинете ЮKassa.")
            return

        # Ловим пересланный пост из канала, чтобы получить channel_id
        channel_id = None

        # Старые поля
        if getattr(message, "forward_from_chat", None):
            if message.forward_from_chat.type == "channel":
                channel_id = message.forward_from_chat.id

        # Новые поля (forward_origin)
        if channel_id is None and getattr(message, "forward_origin", None):
            origin = message.forward_origin
            chat = getattr(origin, "chat", None)
            if chat and getattr(chat, "type", None) == "channel":
                channel_id = chat.id

        if channel_id is not None:
            # Привяжем ко всем продуктам, где channel_id == null (удобно если 1 гайд)
            changed = False
            for p in PRODUCTS_CACHE:
                if not p.get("channel_id"):
                    p["channel_id"] = int(channel_id)
                    changed = True
            if changed:
                save_products(PRODUCTS_CACHE)
                await message.answer(f"✅ Поймал channel_id: {channel_id}\nПривязал к продукту(ам) без channel_id.")
            else:
                await message.answer(f"✅ Поймал channel_id: {channel_id}\nНо продукты уже привязаны.")
            return

    # Меню пользователя
    txt = (message.text or "").strip()

    if txt == "🎀 Гайды 🎀":
        await message.answer(
            "Чтобы ознакомиться подробнее — выберите нужный гайд:",
            reply_markup=guides_list_kb(PRODUCTS_CACHE)
        )
        return

    if txt == "🎁 Мои покупки 🎁":
        bought = set(list_purchases(message.from_user.id))
        if not bought:
            await message.answer("Покупок пока нет. Зайди в «🎀 Гайды 🎀» 🙂")
            return

        kb = []
        for pid in bought:
            p = get_product(PRODUCTS_CACHE, pid)
            title = p["title"] if p else pid
            kb.append([InlineKeyboardButton(text=title, callback_data=f"my:{pid}")])

        await message.answer("✅ У вас есть доступ к следующим гайдам:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
        return

    if txt == "🛠 Тех.поддержка 🛠":
        await message.answer(SUPPORT_TEXT)
        return


@dp.callback_query(F.data.startswith("guide:"))
async def cb_guide(callback: CallbackQuery):
    product_id = callback.data.split(":", 1)[1]
    p = get_product(PRODUCTS_CACHE, product_id)
    if not p:
        await callback.answer("Гайд не найден")
        return

    text = (
        f"Тариф: {p['title']}\n"
        f"Стоимость: {p['price_rub']} RUB\n"
        f"Срок действия: бессрочно\n\n"
        f"{p.get('description', '')}"
    )
    await callback.message.answer(text, reply_markup=guide_details_kb(product_id))
    await callback.answer()


@dp.callback_query(F.data == "back:guides")
async def cb_back_guides(callback: CallbackQuery):
    await callback.message.answer(
        "Выберите нужный гайд:",
        reply_markup=guides_list_kb(PRODUCTS_CACHE)
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("pay:"))
async def cb_pay(callback: CallbackQuery):
    if not yk_configured():
        await callback.message.answer("Оплата временно недоступна. Напишите в поддержку.")
        await callback.answer()
        return

    product_id = callback.data.split(":", 1)[1]
    p = get_product(PRODUCTS_CACHE, product_id)
    if not p:
        await callback.answer("Гайд не найден")
        return

    # Если уже куплено — сразу выдаем ссылку снова
    bought = set(list_purchases(callback.from_user.id))
    if product_id in bought:
        await callback.message.answer("У вас уже есть доступ ✅\nОткройте «🎁 Мои покупки 🎁» и получите ссылку.")
        await callback.answer()
        return

    try:
        pay = create_yk_payment(
            amount_rub=int(p["price_rub"]),
            description=f"Доступ к гайду: {p['title']}",
            tg_user_id=callback.from_user.id,
            product_id=product_id
        )
        payment_id = pay.id
        save_payment(payment_id, callback.from_user.id, product_id, getattr(pay, "status", "created"))

        url = pay.confirmation.confirmation_url
        await callback.message.answer(
            "💳 Оплата создана.\n"
            "После успешной оплаты бот автоматически пришлёт кнопку для входа в закрытый канал ✅",
            reply_markup=pay_link_kb(url)
        )
    except Exception:
        await callback.message.answer("Не удалось создать оплату. Попробуйте позже или напишите в поддержку.")
    finally:
        await callback.answer()


@dp.callback_query(F.data.startswith("my:"))
async def cb_my(callback: CallbackQuery):
    product_id = callback.data.split(":", 1)[1]
    p = get_product(PRODUCTS_CACHE, product_id)
    if not p:
        await callback.answer("Не найдено")
        return

    channel_id = p.get("channel_id")
    if not channel_id:
        await callback.message.answer("Канал ещё не привязан. Напишите администратору.")
        await callback.answer()
        return

    expire_date = datetime.utcnow() + timedelta(hours=24)
    try:
        invite = await bot.create_chat_invite_link(
            chat_id=int(channel_id),
            member_limit=1,
            expire_date=int(expire_date.timestamp())
        )
        await callback.message.answer("Ваша ссылка для входа в канал:", reply_markup=channel_kb(invite.invite_link))
    except Exception:
        await callback.message.answer("Не смог создать ссылку. Проверь права бота в канале.")
    await callback.answer()
