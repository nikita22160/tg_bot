import aiosqlite
from typing import Optional, List, Dict
from datetime import datetime

DB_PATH = "bot.db"

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS payments (
            order_id TEXT PRIMARY KEY,
            payment_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            product_id TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS purchases (
            user_id INTEGER NOT NULL,
            product_id TEXT NOT NULL,
            payment_id TEXT NOT NULL,
            paid_at TEXT NOT NULL,
            PRIMARY KEY (user_id, product_id)
        )
        """)
        await db.commit()

async def set_setting(key: str, value: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR REPLACE INTO settings(key, value, updated_at)
            VALUES (?, ?, ?)
        """, (key, value, datetime.utcnow().isoformat()))
        await db.commit()

async def get_setting(key: str) -> Optional[str]:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = await cur.fetchone()
        return row[0] if row else None

async def save_payment(order_id: str, payment_id: str, user_id: int, product_id: str, status: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR REPLACE INTO payments(order_id, payment_id, user_id, product_id, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (order_id, payment_id, user_id, product_id, status, datetime.utcnow().isoformat()))
        await db.commit()

async def update_payment_status(payment_id: str, status: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE payments SET status = ? WHERE payment_id = ?", (status, payment_id))
        await db.commit()

async def get_payment_by_order(order_id: str) -> Optional[Dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

async def add_purchase(user_id: int, product_id: str, payment_id: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR REPLACE INTO purchases(user_id, product_id, payment_id, paid_at)
            VALUES (?, ?, ?, ?)
        """, (user_id, product_id, payment_id, datetime.utcnow().isoformat()))
        await db.commit()

async def has_purchase(user_id: int, product_id: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT 1 FROM purchases WHERE user_id=? AND product_id=?", (user_id, product_id))
        return (await cur.fetchone()) is not None

async def list_purchases(user_id: int) -> List[str]:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT product_id FROM purchases WHERE user_id=?", (user_id,))
        rows = await cur.fetchall()
        return [r[0] for r in rows]
