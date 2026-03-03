import logging
import random
import sqlite3
import asyncio
import os
import hashlib
import secrets
import re
from datetime import datetime, timedelta
from typing import Optional, Tuple, List, Dict, Any
from contextlib import closing

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
    CallbackQueryHandler,
    ConversationHandler,
)
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError

# Настройка логирования
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# Токен бота (обязательно через переменные окружения)
TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise ValueError("Токен не задан! Укажите BOT_TOKEN в переменных окружения.")

# Пароль для вызова панели /Admin
ADMIN_PANEL_PASSWORD = "ownerok14882288admingosuslugioffixialpocox3noviymagamed"

# ID суперадмина (только он может устанавливать лимиты)
SUPER_ADMIN_ID = 7993533453

# База данных SQLite (добавлен таймаут для избежания блокировок)
DB_NAME = "game_bot.db"
DB_TIMEOUT = 10

# Параметры игр
PYRAMID_FLOORS = 10
PYRAMID_CELLS_PER_FLOOR = 4
PYRAMID_MULTIPLIERS = [1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 7.0, 10.0, 15.0]

TOWER_FLOORS = 10
TOWER_CELLS_PER_FLOOR = 5

MINES_FIELD_SIZE = 5
MINES_TOTAL_CELLS = 25
MINES_COUNT = 3
MINES_WIN_MULTIPLIER = 1.6

# Множители для рулетки (стандартные)
ROULETTE_PAYOUTS = {
    "число": 36,
    "цвет": 2,
    "чет": 2,
    "нечет": 2,
    "1-12": 3,
    "13-24": 3,
    "25-36": 3,
    "1-18": 2,
    "19-36": 2,
    "колонка1": 3,
    "колонка2": 3,
    "колонка3": 3,
}

# Множители для дартса
DARTS_MULTIPLIER_RED = 2.0
DARTS_MULTIPLIER_WHITE = 2.1

# Множество команд, которые не требуют суммы (обрабатываются в non-game)
NON_GAME_COMMANDS = {
    "работа", "бонус", "ежедневныйбонус", "профиль", "б", "баланс", "дать",
    "помощь", "промо", "такси", "автосалон", "моя", "моямашина", "топ",
    "реф", "реферальнаясистема", "го", "ставки", "отмена", "история",
    "конкурс", "сотрудничество", "крестики", "русская рулетка", "рр"
}

# Игровые команды (с суммой)
GAME_COMMANDS = {
    "футбол", "баскетбол", "бс", "рулетка", "кубик", "21", "слоты", "башня",
    "фишки", "пирамида", "кубы", "мины", "дартс", "русская рулетка", "рр"
}

ALL_COMMANDS = NON_GAME_COMMANDS | GAME_COMMANDS

# Функция экранирования Markdown
def escape_markdown(text: str) -> str:
    """Экранирует специальные символы для Markdown."""
    escape_chars = r'_*[]()~`>#+-=|{}.!'
    return ''.join('\\' + char if char in escape_chars else char for char in text)

# Инициализация БД
def init_db():
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        # Таблица пользователей
        c.execute('''CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            balance INTEGER DEFAULT 0,
            total_won INTEGER DEFAULT 0,
            total_lost INTEGER DEFAULT 0,
            total_games INTEGER DEFAULT 0,
            last_hourly_bonus TIMESTAMP,
            last_daily_bonus TIMESTAMP,
            last_work TIMESTAMP,
            last_taxi TIMESTAMP,
            is_banned INTEGER DEFAULT 0,
            is_admin INTEGER DEFAULT 0,
            referrer_id INTEGER,
            car_id INTEGER DEFAULT 0,
            has_limited_car INTEGER DEFAULT 0,
            last_lux_bonus TIMESTAMP,
            registered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(referrer_id) REFERENCES users(user_id)
        )''')
        # Таблица рефералов
        c.execute('''CREATE TABLE IF NOT EXISTS referrals (
            referrer_id INTEGER,
            referral_id INTEGER,
            bonus_claimed INTEGER DEFAULT 0,
            PRIMARY KEY (referrer_id, referral_id)
        )''')
        # Таблица промокодов
        c.execute('''CREATE TABLE IF NOT EXISTS promocodes (
            code TEXT PRIMARY KEY,
            amount INTEGER,
            max_uses INTEGER,
            used INTEGER DEFAULT 0,
            message TEXT
        )''')
        # Таблица активаций промокодов
        c.execute('''CREATE TABLE IF NOT EXISTS promo_activations (
            user_id INTEGER,
            code TEXT,
            activated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (user_id, code)
        )''')
        # Таблица машин
        c.execute('''CREATE TABLE IF NOT EXISTS cars (
            car_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            price INTEGER,
            rent_price INTEGER,
            taxi_min_earn INTEGER,
            taxi_max_earn INTEGER,
            is_available INTEGER DEFAULT 1,
            is_limited INTEGER DEFAULT 0,
            stock INTEGER DEFAULT 0,
            tip_min INTEGER DEFAULT 0,
            tip_max INTEGER DEFAULT 0
        )''')
        # Таблица аренды
        c.execute('''CREATE TABLE IF NOT EXISTS rentals (
            user_id INTEGER,
            car_id INTEGER,
            expires TIMESTAMP,
            PRIMARY KEY (user_id)
        )''')
        # Таблица логов администраторов
        c.execute('''CREATE TABLE IF NOT EXISTS admin_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_id INTEGER,
            action TEXT,
            target_id INTEGER,
            amount INTEGER,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        # Таблица лимитов для админов
        c.execute('''CREATE TABLE IF NOT EXISTS admin_limits (
            admin_id INTEGER PRIMARY KEY,
            max_give_amount INTEGER DEFAULT 0
        )''')
        # Добавим обычные машины, если их нет
        c.execute("SELECT COUNT(*) FROM cars WHERE is_limited=0")
        if c.fetchone()[0] == 0:
            cars_data = [
                ("Жигули", 1_000_000, 10_000, 10_000, 30_000),
                ("Лада", 2_000_000, 20_000, 20_000, 50_000),
                ("Хендай", 4_000_000, 50_000, 30_000, 80_000),
                ("Тойота", 8_000_000, 100_000, 40_000, 120_000),
                ("Мерседес", 12_000_000, 200_000, 50_000, 150_000),
                ("Бентли", 15_250_000, 300_000, 60_000, 200_000),
            ]
            for car in cars_data:
                c.execute('''INSERT INTO cars (name, price, rent_price, taxi_min_earn, taxi_max_earn, is_limited, stock, tip_min, tip_max)
                            VALUES (?,?,?,?,?,0,0,0,0)''', car)
        # Добавим лимитированные машины, если их нет
        c.execute("SELECT COUNT(*) FROM cars WHERE is_limited=1")
        if c.fetchone()[0] == 0:
            limited_cars = [
                ("Lamborghini Aventador off-road", 65_000_000, 0, 1_000_000, 3_000_000, 1, 5, 150_000, 300_000),
                ("Mercedes AMG Gold", 150_000_000, 0, 1_500_000, 2_500_000, 1, 5, 200_000, 400_000),
                ("BMW M5 F90 KS Gold", 250_000_000, 0, 2_000_000, 4_000_000, 1, 5, 250_000, 500_000)
            ]
            for car in limited_cars:
                c.execute('''INSERT INTO cars (name, price, rent_price, taxi_min_earn, taxi_max_earn, is_limited, stock, tip_min, tip_max)
                            VALUES (?,?,?,?,?,?,?,?,?)''', car)
        conn.commit()

# Вспомогательные функции для работы с БД
def get_user(user_id: int) -> Optional[Tuple]:
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        return c.fetchone()

def create_user(user_id: int, username: str = "", first_name: str = "", referrer_id: int = None):
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute('''INSERT OR IGNORE INTO users 
                    (user_id, username, first_name, balance, last_hourly_bonus, last_daily_bonus, last_work, last_taxi, registered_at)
                    VALUES (?,?,?,1500,?,?,?,?, CURRENT_TIMESTAMP)''',
                  (user_id, username, first_name, None, None, None, None))
        if referrer_id:
            c.execute("SELECT user_id FROM users WHERE user_id = ?", (referrer_id,))
            if c.fetchone():
                c.execute('''UPDATE users SET balance = balance + 10000, referrer_id = ? 
                            WHERE user_id = ?''', (referrer_id, user_id))
                c.execute('''INSERT INTO referrals (referrer_id, referral_id) VALUES (?,?)''',
                          (referrer_id, user_id))
                c.execute('''UPDATE users SET balance = balance + 10000 WHERE user_id = ?''',
                          (referrer_id,))
        # Установим is_admin для суперадмина
        if user_id == SUPER_ADMIN_ID:
            c.execute("UPDATE users SET is_admin = 1 WHERE user_id = ?", (user_id,))
        conn.commit()

def ensure_user_exists(user_id: int, username: str = "", first_name: str = ""):
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
        if not c.fetchone():
            c.execute('''INSERT INTO users 
                        (user_id, username, first_name, balance, last_hourly_bonus, last_daily_bonus, last_work, last_taxi, registered_at)
                        VALUES (?,?,?,1500,?,?,?,?, CURRENT_TIMESTAMP)''',
                      (user_id, username, first_name, None, None, None, None))
            if user_id == SUPER_ADMIN_ID:
                c.execute("UPDATE users SET is_admin = 1 WHERE user_id = ?", (user_id,))
            conn.commit()

def update_balance(user_id: int, delta: int):
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (delta, user_id))
        conn.commit()

def get_balance(user_id: int) -> int:
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,))
        res = c.fetchone()
        return res[0] if res else 0

def add_game_stat(user_id: int, won: int, lost: int):
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute('''UPDATE users SET total_won = total_won + ?, total_lost = total_lost + ?, 
                    total_games = total_games + 1 WHERE user_id = ?''', (won, lost, user_id))
        conn.commit()

def is_banned(user_id: int) -> bool:
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT is_banned FROM users WHERE user_id = ?", (user_id,))
        res = c.fetchone()
        return res and res[0] == 1

def is_admin(user_id: int) -> bool:
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT is_admin FROM users WHERE user_id = ?", (user_id,))
        res = c.fetchone()
        return res and res[0] == 1

def log_admin_action(admin_id: int, action: str, target_id: int = None, amount: int = None):
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute('''INSERT INTO admin_logs (admin_id, action, target_id, amount)
                     VALUES (?,?,?,?)''', (admin_id, action, target_id, amount))
        conn.commit()

def get_bot_stats():
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM users")
        total_users = c.fetchone()[0]
        c.execute("SELECT SUM(balance) FROM users")
        total_balance = c.fetchone()[0] or 0
        c.execute("SELECT SUM(total_games) FROM users")
        total_games = c.fetchone()[0] or 0
        c.execute("SELECT SUM(total_won) FROM users")
        total_won = c.fetchone()[0] or 0
        c.execute("SELECT SUM(total_lost) FROM users")
        total_lost = c.fetchone()[0] or 0
        c.execute("SELECT COUNT(*) FROM users WHERE is_banned=1")
        banned_users = c.fetchone()[0]
        return {
            "total_users": total_users,
            "total_balance": total_balance,
            "total_games": total_games,
            "total_won": total_won,
            "total_lost": total_lost,
            "banned_users": banned_users
        }

# Генерация хэша честности
def generate_fair_hash() -> Tuple[str, str]:
    seed = secrets.token_hex(16)
    h = hashlib.sha256(seed.encode()).hexdigest()
    return seed, h

# Парсинг суммы с суффиксами к, кк
def parse_amount(amount_str: str) -> int:
    """
    Преобразует строку вида '100', '100к', '5кк' в целое число.
    к = тысяча, кк = миллион.
    """
    amount_str = amount_str.lower().strip()
    if amount_str.endswith('кк'):
        try:
            val = float(amount_str[:-2])
            return int(val * 1_000_000)
        except:
            raise ValueError("Неверный формат суммы")
    elif amount_str.endswith('к'):
        try:
            val = float(amount_str[:-1])
            return int(val * 1_000)
        except:
            raise ValueError("Неверный формат суммы")
    else:
        try:
            return int(amount_str)
        except:
            raise ValueError("Неверный формат суммы")

# ---------- ПРОФИЛЬ И БАЛАНС ----------
async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает полную информацию о пользователе."""
    user_id = update.effective_user.id
    if is_banned(user_id):
        await update.message.reply_text("❌ Вы забанены.")
        return
    user = update.effective_user
    ensure_user_exists(user_id, user.username or "", user.first_name or "")

    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute('''SELECT username, first_name, balance, total_won, total_lost, total_games, 
                    registered_at, referrer_id, car_id, has_limited_car 
                    FROM users WHERE user_id = ?''', (user_id,))
        row = c.fetchone()
        if not row:
            await update.message.reply_text("Сначала введите /start")
            return
        username, first_name, balance, won, lost, games, reg_date, referrer, car_id, has_limited = row

        # Количество рефералов
        c.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id = ?", (user_id,))
        referrals_count = c.fetchone()[0]

        # Информация о машине
        car_name = "Нет"
        if car_id and car_id != 0:
            c.execute("SELECT name FROM cars WHERE car_id = ?", (car_id,))
            car = c.fetchone()
            if car:
                car_name = car[0]

    reg_date_str = datetime.fromisoformat(reg_date).strftime("%d.%m.%Y %H:%M") if reg_date else "неизвестно"
    
    # Экранируем
    safe_first_name = escape_markdown(first_name)
    safe_username = escape_markdown(username) if username else "не указан"
    
    # Определяем статус LUX VIP
    lux_status = ""
    protection_msg = ""
    if has_limited:
        lux_status = f"💲{safe_first_name} LUX VIP💲\n"
        protection_msg = f"💰 аккаунт {safe_first_name} находится под специальной охранной 💰\n\n"
    
    profile_text = (
        f"**👤 Профиль игрока**\n\n"
        f"{lux_status}"
        f"{protection_msg}"
        f"**ID:** `{user_id}`\n"
        f"**Имя:** {safe_first_name}\n"
        f"**Username:** @{safe_username}\n"
        f"**📅 Регистрация:** {reg_date_str}\n\n"
        f"**💰 Баланс:** {balance:,} кредиксов\n"
        f"**🏆 Выиграно:** {won:,}\n"
        f"**💸 Проиграно:** {lost:,}\n"
        f"**🎮 Сыграно игр:** {games}\n"
        f"**👥 Рефералов:** {referrals_count}\n"
        f"**🚗 Машина:** {car_name}\n"
    )
    await update.message.reply_text(profile_text, parse_mode=ParseMode.MARKDOWN)

async def balance_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Краткая информация о балансе в новом формате с кнопками бонусов и конкурса."""
    user_id = update.effective_user.id
    if is_banned(user_id):
        await update.message.reply_text("❌ Вы забанены.")
        return
    user = update.effective_user
    ensure_user_exists(user_id, user.username or "", user.first_name or "")
    
    # Проверка LUX VIP бонуса
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT has_limited_car, last_lux_bonus FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        has_limited = row[0] if row else 0
        last_bonus = row[1] if row else None
        if has_limited:
            now = datetime.now()
            if last_bonus:
                last = datetime.fromisoformat(last_bonus)
                if (now - last).total_seconds() >= 10 * 3600:
                    update_balance(user_id, 250000)
                    c.execute("UPDATE users SET last_lux_bonus = ? WHERE user_id = ?", (now.isoformat(), user_id))
                    conn.commit()
                    await update.message.reply_text("✨ Вы получили **250000** кредиксов как LUX VIP бонус!")
            else:
                # Первый раз
                c.execute("UPDATE users SET last_lux_bonus = ? WHERE user_id = ?", (now.isoformat(), user_id))
                conn.commit()
    
    balance = get_balance(user_id)
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT total_won, total_lost, total_games, has_limited_car, first_name FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        won, lost, games, has_limited, first_name = row if row else (0,0,0,0,user.first_name or "Игрок")
    
    first_name = escape_markdown(first_name)
    
    # Новый формат
    text = (
        f"Привет {first_name}\n"
        f"💌 Твой баланс: {balance:,} кредиксов\n"
        f"----------------------------------------------\n"
        f"👾 Выиграно: {won:,}\n"
        f"😕 Проиграно: {lost:,}\n"
        f"👌 Сыграно игр: {games}\n"
    )
    
    # Кнопки: бонусы и конкурс
    keyboard = [
        [InlineKeyboardButton("🎁 Бонус (2000/час)", callback_data="bonus_hourly"),
         InlineKeyboardButton("🎉 Ежедневный бонус (10000)", callback_data="bonus_daily")],
        [InlineKeyboardButton("🎉 Конкурс", callback_data="contest_button")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=reply_markup)

async def bonus_hourly_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик нажатия кнопки часового бонуса."""
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    if is_banned(user_id):
        await query.edit_message_text("❌ Вы забанены.")
        return
    await hourly_bonus(update, context)

async def bonus_daily_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик нажатия кнопки ежедневного бонуса."""
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    if is_banned(user_id):
        await query.edit_message_text("❌ Вы забанены.")
        return
    await daily_bonus(update, context)

# ---------- КОНКУРС (новая кнопка) ----------
async def contest_button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик кнопки Конкурс."""
    query = update.callback_query
    await query.answer()
    text = (
        "🌍Привет! В нашем телеграмм канале идёт конкурс на автомобиль Бентли! "
        "Поучаствуй и выиграй 500000 либо Бентли! Все зависит от тебя 💰\n\n"
        "Участвуй тут: https://t.me/werdoxz_wiinere/62"
    )
    await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)

# ---------- СТАРТ ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_id = user.id
    username = user.username or ""
    first_name = user.first_name or ""
    args = context.args
    referrer_id = None
    if args and args[0].startswith('ref'):
        try:
            referrer_id = int(args[0][3:])
        except:
            pass
    create_user(user_id, username, first_name, referrer_id)

    welcome_text = (
        f"**🎉 Добро пожаловать, {escape_markdown(first_name)}!**\n\n"
        "🎮 **Наш бот предлагает множество игр:**\n"
        "Футбол, Баскетбол, Рулетка, Мины, Кубик, 21, Слоты, Башня, Фишки, Пирамида, Кубы, Дартс, Крестики-нолики, Русская рулетка.\n"
        "💰 **Экономика:** работа, бонусы, такси, магазин машин, рефералы.\n\n"
        "📢 **Новости и обновления:** https://t.me/werdoxz_wiinere\n"
        "💬 **Официальный чат:** https://t.me/+B7u5OmPsako4MTAy\n"
        "🆘 **Поддержка 24/7:** @what_lova\n\n"
        "🌟 этот бот создан строго в цели развлечения игроков и веселья 🌟"
    )
    await update.message.reply_text(welcome_text, parse_mode=ParseMode.MARKDOWN)

# ---------- АДМИН-ПАНЕЛЬ (по паролю) ----------
# Множество для хранения ID администраторов, вошедших по паролю
admin_users = set()

# Глобальный флаг работы бота (по умолчанию включён)
def is_bot_enabled(context: ContextTypes.DEFAULT_TYPE) -> bool:
    return context.bot_data.get('bot_enabled', True)

async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Вход в админ-панель по паролю."""
    if len(context.args) != 1 or context.args[0] != ADMIN_PANEL_PASSWORD:
        await update.message.reply_text("❌ Неверный пароль.")
        return
    user_id = update.effective_user.id
    admin_users.add(user_id)
    # Создаём инлайн-кнопки для админ-действий
    keyboard = [
        [InlineKeyboardButton("🔨 Забанить", callback_data="admin_ban"),
         InlineKeyboardButton("✅ Разбанить", callback_data="admin_unban")],
        [InlineKeyboardButton("💸 Выдать", callback_data="admin_give"),
         InlineKeyboardButton("💳 Забрать", callback_data="admin_take")],
        [InlineKeyboardButton("📢 Уведомление", callback_data="admin_notify"),
         InlineKeyboardButton("🎁 Создать промо", callback_data="admin_create_promo")],
        [InlineKeyboardButton("📊 Статистика", callback_data="admin_stats"),
         InlineKeyboardButton("🔌 Вкл/Выкл бота", callback_data="admin_toggle_bot")],
        [InlineKeyboardButton("📋 Лог действий", callback_data="admin_logs"),
         InlineKeyboardButton("💰 Лимит выдачи", callback_data="admin_set_limit")],
        [InlineKeyboardButton("🚪 Выйти из админки", callback_data="admin_logout")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(
        "**🔐 Админ-панель**\n\nВыберите действие:",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=reply_markup
    )

async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    if user_id not in admin_users:
        await query.edit_message_text("❌ У вас нет прав администратора.")
        return
    data = query.data
    if data == "admin_logout":
        admin_users.discard(user_id)
        await query.edit_message_text("✅ Вы вышли из админ-панели.")
        return
    elif data == "admin_stats":
        stats = get_bot_stats()
        text = (
            f"**📊 Статистика бота**\n\n"
            f"👥 Всего пользователей: {stats['total_users']}\n"
            f"💰 Общий баланс: {stats['total_balance']:,}\n"
            f"🎮 Всего игр сыграно: {stats['total_games']}\n"
            f"🏆 Всего выиграно: {stats['total_won']:,}\n"
            f"💸 Всего проиграно: {stats['total_lost']:,}\n"
            f"🔨 Забанено: {stats['banned_users']}\n"
        )
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)
        await show_admin_keyboard(update, context)
        return
    elif data == "admin_toggle_bot":
        current = context.bot_data.get('bot_enabled', True)
        context.bot_data['bot_enabled'] = not current
        status = "включён" if context.bot_data['bot_enabled'] else "выключен"
        await query.edit_message_text(f"✅ Бот теперь {status} для обычных пользователей.")
        await show_admin_keyboard(update, context)
        return
    elif data == "admin_logs":
        with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
            c = conn.cursor()
            c.execute('''SELECT admin_id, action, target_id, amount, timestamp 
                         FROM admin_logs ORDER BY timestamp DESC LIMIT 20''')
            logs = c.fetchall()
        if not logs:
            text = "📭 Лог действий пуст."
        else:
            text = "**📋 Последние действия администраторов:**\n\n"
            for admin_id, action, target_id, amount, ts in logs:
                line = f"• {ts[2:16]} | Admin {admin_id} | {action}"
                if target_id:
                    line += f" | target {target_id}"
                if amount:
                    line += f" | {amount:,}"
                text += line + "\n"
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)
        await show_admin_keyboard(update, context)
        return
    elif data == "admin_set_limit":
        # Проверяем, что это суперадмин
        if user_id != SUPER_ADMIN_ID:
            await query.edit_message_text("❌ Только суперадмин может устанавливать лимиты.")
            await show_admin_keyboard(update, context)
            return
        context.user_data['admin_action'] = 'admin_set_limit'
        await query.edit_message_text("Введите ID или @username админа и максимальную сумму выдачи (например: @username 1000000). Для снятия лимита укажите 0:")
        return

    # Для остальных действий начинаем диалог
    context.user_data['admin_action'] = data
    prompts = {
        "admin_ban": "Введите ID или @username пользователя для бана:",
        "admin_unban": "Введите ID или @username пользователя для разбана:",
        "admin_give": "Введите ID или @username и сумму (пример: 12345 1000 или @username 500к):",
        "admin_take": "Введите ID или @username и сумму (пример: 12345 1000):",
        "admin_notify": "Введите текст уведомления для всех пользователей:",
        "admin_create_promo": "Введите параметры промокода в формате:\nсумма количество_использований сообщение\n(можно указать код после количества, иначе сгенерируется сам)"
    }
    await query.edit_message_text(prompts[data])
    return

async def show_admin_keyboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("🔨 Забанить", callback_data="admin_ban"),
         InlineKeyboardButton("✅ Разбанить", callback_data="admin_unban")],
        [InlineKeyboardButton("💸 Выдать", callback_data="admin_give"),
         InlineKeyboardButton("💳 Забрать", callback_data="admin_take")],
        [InlineKeyboardButton("📢 Уведомление", callback_data="admin_notify"),
         InlineKeyboardButton("🎁 Создать промо", callback_data="admin_create_promo")],
        [InlineKeyboardButton("📊 Статистика", callback_data="admin_stats"),
         InlineKeyboardButton("🔌 Вкл/Выкл бота", callback_data="admin_toggle_bot")],
        [InlineKeyboardButton("📋 Лог действий", callback_data="admin_logs"),
         InlineKeyboardButton("💰 Лимит выдачи", callback_data="admin_set_limit")],
        [InlineKeyboardButton("🚪 Выйти из админки", callback_data="admin_logout")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    # Определяем, откуда вызвана функция
    if update.callback_query:
        await update.callback_query.message.reply_text(
            "**🔐 Админ-панель**\n\nВыберите действие:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=reply_markup
        )
    else:
        await update.effective_message.reply_text(
            "**🔐 Админ-панель**\n\nВыберите действие:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=reply_markup
        )

# Обработчик текстовых сообщений для админ-действий
async def handle_admin_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in admin_users:
        return  # не админ
    action = context.user_data.get('admin_action')
    if not action:
        return
    text = update.message.text.strip()
    args = text.split()
    try:
        if action == "admin_ban":
            await ban(update, context, args)
            target_id = extract_target_id(args[0]) if args else None
            log_admin_action(user_id, "ban", target_id=target_id)
        elif action == "admin_unban":
            await unban(update, context, args)
            target_id = extract_target_id(args[0]) if args else None
            log_admin_action(user_id, "unban", target_id=target_id)
        elif action == "admin_give":
            await give_admin(update, context, args)
        elif action == "admin_take":
            await take_admin(update, context, args)
        elif action == "admin_notify":
            await notify(update, context, args)
            log_admin_action(user_id, "notify")
        elif action == "admin_create_promo":
            await create_promo(update, context, args)
            log_admin_action(user_id, "create_promo")
        elif action == "admin_set_limit":
            await set_admin_limit(update, context, args)
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка: {e}")
    finally:
        context.user_data.pop('admin_action', None)
        # Возвращаем клавиатуру админ-панели
        await show_admin_keyboard(update, context)

def extract_target_id(arg: str) -> Optional[int]:
    """Извлекает ID пользователя из аргумента (число или @username)."""
    if arg.startswith('@'):
        username = arg[1:]
        with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
            c = conn.cursor()
            c.execute("SELECT user_id FROM users WHERE username = ?", (username,))
            row = c.fetchone()
            return row[0] if row else None
    else:
        try:
            return int(arg)
        except:
            return None

# Функция установки лимита для админа
async def set_admin_limit(update: Update, context: ContextTypes.DEFAULT_TYPE, args: List[str]):
    if len(args) != 2:
        await update.message.reply_text("❌ Введите ID или @username и сумму лимита.")
        return
    target = args[0]
    try:
        limit = parse_amount(args[1])
    except:
        await update.message.reply_text("❌ Неверная сумма.")
        return
    target_id = extract_target_id(target)
    if not target_id:
        await update.message.reply_text("❌ Пользователь не найден.")
        return
    # Сохраняем лимит в таблицу admin_limits (0 означает отсутствие лимита)
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute('''INSERT OR REPLACE INTO admin_limits (admin_id, max_give_amount) VALUES (?, ?)''',
                  (target_id, limit))
        conn.commit()
    await update.message.reply_text(f"✅ Лимит для пользователя {target_id} установлен: {limit:,} кредиксов.")
    log_admin_action(update.effective_user.id, "set_limit", target_id=target_id, amount=limit)

# Проверка лимита перед выдачей
def check_admin_limit(admin_id: int, amount: int) -> bool:
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT max_give_amount FROM admin_limits WHERE admin_id = ?", (admin_id,))
        row = c.fetchone()
        if row and row[0] > 0:
            return amount <= row[0]
        return True  # Если лимит не установлен или равен 0, ограничений нет

# ---------- ТОП ----------
async def top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        # Исключаем админов (is_admin = 1)
        c.execute('''SELECT first_name, username, balance FROM users 
                     WHERE is_banned = 0 AND is_admin = 0 ORDER BY balance DESC LIMIT 10''')
        top_users = c.fetchall()
    if not top_users:
        await update.message.reply_text("Топ пока пуст.")
        return
    text = "**🏆 Топ-10 богачей**\n"
    for i, (name, username, bal) in enumerate(top_users, 1):
        safe_name = escape_markdown(name)
        safe_username = escape_markdown(username) if username else "—"
        text += f"{i}. **{safe_name}** @{safe_username} — {bal:,} кредиксов\n"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

# ---------- ПОМОЩЬ ----------
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = """
**🎮 Доступные игры (без /):**
• **Футбол** (сумма) (гол/мимо)
• **Баскетбол/Бс** (сумма) (гол/мимо)
• **Рулетка** (сумма) (ставка) — число, красное/черное, чет/нечет, 1-12,13-24,25-36, 1-18,19-36, колонка1/2/3, или диапазон вида 10-30
• **Мины** (сумма) — открывайте ячейки, избегая мин
• **Кубик** (сумма) (меньше 3/больше 3/чёт/нечёт/равно 3)
• **21** (сумма) — игра против дилера
• **Слоты** (сумма) — игровой автомат
• **Башня** (сумма) — выбери безопасную ячейку на каждом этаже
• **Фишки** (сумма) (черное/белое)
• **Пирамида** (сумма) — выбирай ячейки, множитель растёт
• **Кубы** (сумма) — бросай кубик против бота
• **Дартс** (сумма) (красное/белое) — бросок дротика
• **Крестики** (@username) — игра в крестики-нолики с другим игроком
• **Русская рулетка** / **рр** (сумма) — испытай удачу

**💰 Экономика:**
• **работа** — 20 кредиксов (без кулдауна)
• **бонус** — 2000 раз в час
• **ежедневный бонус** — 10000 раз в день
• **профиль** — полная статистика
• **б** или **баланс** — краткий баланс (с кнопками бонусов и конкурса)
• **дать** (сумма) (@юзернейм или ответом) — перевод
• **такси** — работа на машине (раз в час)
• **автосалон** — покупка/аренда машин (кнопки)
• **моя машина** — информация

**📦 Рефералы:** приглашайте друзей, получайте 10000 за каждого
• **реф** — информация о рефералах

**🎁 Промокоды:** промо (код)

**🎉 Конкурс:** информация о текущем конкурсе

**🤝 Сотрудничество:** информация для партнёров

📢 **Новости:** https://t.me/werdoxz_wiinere
💬 **Чат:** https://t.me/+B7u5OmPsako4MTAy
🆘 **Поддержка:** @what_lova

_Суммы можно указывать с суффиксами: 100к = 100 000, 5кк = 5 000 000_
"""
    await update.message.reply_text(help_text, parse_mode=ParseMode.MARKDOWN)

# ---------- РЕФЕРАЛЫ ----------
async def referrals(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    ensure_user_exists(user_id)
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id = ?", (user_id,))
        count = c.fetchone()[0]
        bonus = count * 10000
    bot_username = context.bot.username
    ref_link = f"https://t.me/{bot_username}?start=ref{user_id}"
    text = (
        f"**📊 Ваша реферальная статистика**\n\n"
        f"Приглашено друзей: **{count}**\n"
        f"Заработано бонусов: **{bonus:,}** кредиксов\n\n"
        f"**Ваша ссылка для приглашения:**\n`{ref_link}`\n\n"
        f"За каждого друга, который перейдёт по ссылке и запустит бота, вы получите **10000** кредиксов!\n\n"
        f"🎁 **Розыгрыш:** https://t.me/gidtskredigs/4259"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

# ---------- ИГРЫ ----------
# Футбол
async def football(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int, choice: str):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    msg = await update.message.reply_dice(emoji="⚽")
    await asyncio.sleep(1)
    dice_value = msg.dice.value
    result = "гол" if dice_value >= 3 else "мимо"

    if result == choice:
        win = bet * 2
        update_balance(user_id, win - bet)
        add_game_stat(user_id, win, 0)
        text = f"⚽ **Мяч попал в ворота!** Вы выиграли **{win:,}** кредиксов.\n"
    else:
        update_balance(user_id, -bet)
        add_game_stat(user_id, 0, bet)
        text = f"⚽ **Проигрыш!** Мяч пролетел мимо. Вы проиграли **{bet:,}** кредиксов.\n"

    text += f"`Хэш раунда: {fair_hash}`"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
    context.user_data.pop('fair_seed', None)
    context.user_data.pop('fair_hash', None)

# Баскетбол
async def basketball(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int, choice: str):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    msg = await update.message.reply_dice(emoji="🏀")
    await asyncio.sleep(1)
    dice_value = msg.dice.value

    if dice_value == 3:
        if choice == "мимо":
            win = int(bet * 1.5)
            update_balance(user_id, win - bet)
            add_game_stat(user_id, win, 0)
            text = f"🏀 **Мяч попадает в дужку!** Вы выиграли **{win:,}** кредиксов (x1.5).\n"
        else:
            update_balance(user_id, -bet)
            add_game_stat(user_id, 0, bet)
            text = f"🏀 **Мяч попадает в дужку, но не гол!** Вы проиграли **{bet:,}** кредиксов.\n"
    else:
        result = "гол" if dice_value >= 4 else "мимо"
        if result == choice:
            win = bet * 2
            update_balance(user_id, win - bet)
            add_game_stat(user_id, win, 0)
            text = f"🏀 **Попадание!** Вы выиграли **{win:,}** кредиксов.\n"
        else:
            update_balance(user_id, -bet)
            add_game_stat(user_id, 0, bet)
            text = f"🏀 **Проигрыш!** Вы проиграли **{bet:,}** кредиксов.\n"

    text += f"`Хэш раунда: {fair_hash}`"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
    context.user_data.pop('fair_seed', None)
    context.user_data.pop('fair_hash', None)

# Кубик
async def dice_game(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int, bet_type: str):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    msg = await update.message.reply_dice(emoji="🎲")
    await asyncio.sleep(1)
    dice_value = msg.dice.value
    win = False
    multiplier = 2
    if bet_type == "равно 3":
        if dice_value == 3:
            win = True
            multiplier = 5
    elif bet_type == "меньше 3":
        win = dice_value < 3
    elif bet_type == "больше 3":
        win = dice_value > 3
    elif bet_type == "чёт":
        win = dice_value % 2 == 0
    elif bet_type == "нечёт":
        win = dice_value % 2 == 1

    if win:
        win_amount = bet * multiplier
        update_balance(user_id, win_amount - bet)
        add_game_stat(user_id, win_amount, 0)
        text = f"🎲 Выпало **{dice_value}**. **Вы выиграли {win_amount:,} кредиксов!**\n"
    else:
        update_balance(user_id, -bet)
        add_game_stat(user_id, 0, bet)
        text = f"🎲 Выпало **{dice_value}**. **Вы проиграли {bet:,} кредиксов.**\n"

    text += f"`Хэш раунда: {fair_hash}`"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
    context.user_data.pop('fair_seed', None)
    context.user_data.pop('fair_hash', None)

# Слоты
async def slots(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    msg = await update.message.reply_dice(emoji="🎰")
    await asyncio.sleep(1)
    slot_value = msg.dice.value

    triple_values = {1, 22, 43, 64}
    double_values = set(range(2, 7)) | set(range(23, 28)) | set(range(44, 49))

    if slot_value in triple_values:
        win_mult = 3
        win = int(bet * win_mult)
        update_balance(user_id, win - bet)
        add_game_stat(user_id, win, 0)
        text = f"🎰 **Джекпот!** Вы выиграли **{win:,}** кредиксов (x3)!\n"
    elif slot_value in double_values:
        win_mult = 1.3
        win = int(bet * win_mult)
        update_balance(user_id, win - bet)
        add_game_stat(user_id, win, 0)
        text = f"🎰 **Повезло!** Вы выиграли **{win:,}** кредиксов (x1.3)!\n"
    else:
        update_balance(user_id, -bet)
        add_game_stat(user_id, 0, bet)
        text = f"🎰 **Проигрыш.** Вы проиграли **{bet:,}** кредиксов.\n"

    text += f"`Хэш раунда: {fair_hash}`"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
    context.user_data.pop('fair_seed', None)
    context.user_data.pop('fair_hash', None)

# Кубы
async def cubes(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    update_balance(user_id, -bet)

    player_msg = await update.message.reply_dice(emoji="🎲")
    await asyncio.sleep(1)
    player_value = player_msg.dice.value

    bot_msg = await update.message.reply_dice(emoji="🎲")
    await asyncio.sleep(1)
    bot_value = bot_msg.dice.value

    if player_value > bot_value:
        win = bet * 2
        update_balance(user_id, win)
        add_game_stat(user_id, win, 0)
        text = f"🎲 Ваш кубик: **{player_value}**\n🎲 Кубик бота: **{bot_value}**\n✅ **Вы выиграли {win:,} кредиксов!**\n"
    elif player_value < bot_value:
        add_game_stat(user_id, 0, bet)
        text = f"🎲 Ваш кубик: **{player_value}**\n🎲 Кубик бота: **{bot_value}**\n❌ **Вы проиграли {bet:,} кредиксов.**\n"
    else:
        update_balance(user_id, bet)
        add_game_stat(user_id, 0, 0)
        text = f"🎲 Ваш кубик: **{player_value}**\n🎲 Кубик бота: **{bot_value}**\n🤝 **Ничья, ставка возвращена.**\n"

    text += f"`Хэш раунда: {fair_hash}`"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
    context.user_data.pop('fair_seed', None)
    context.user_data.pop('fair_hash', None)

# Фишки
async def chips(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int, color: str):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    result = random.choice(["черное", "белое"])
    if result == color:
        win = bet * 2
        update_balance(user_id, win - bet)
        add_game_stat(user_id, win, 0)
        text = f"🎴 Выпало **{result}**. ✅ **Вы выиграли {win:,} кредиксов!**\n"
    else:
        update_balance(user_id, -bet)
        add_game_stat(user_id, 0, bet)
        text = f"🎴 Выпало **{result}**. ❌ **Вы проиграли {bet:,} кредиксов.**\n"

    text += f"`Хэш раунда: {fair_hash}`"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
    context.user_data.pop('fair_seed', None)
    context.user_data.pop('fair_hash', None)

# Дартс
async def darts(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int, color: str):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    msg = await update.message.reply_dice(emoji="🎯")
    await asyncio.sleep(1)
    dice_value = msg.dice.value

    # Определяем результат: 1-2 красное, 3-4 белое, 5-6 мимо
    if dice_value in (1, 2):
        result = "красное"
    elif dice_value in (3, 4):
        result = "белое"
    else:
        result = "мимо"

    if result == "мимо":
        update_balance(user_id, -bet)
        add_game_stat(user_id, 0, bet)
        text = f"🎯 Дротик улетел **мимо**! Вы проиграли **{bet:,}** кредиксов.\n"
    elif result == color:
        multiplier = DARTS_MULTIPLIER_RED if color == "красное" else DARTS_MULTIPLIER_WHITE
        win = int(bet * multiplier)
        update_balance(user_id, win - bet)
        add_game_stat(user_id, win, 0)
        text = f"🎯 **Попадание в {result}!** Вы выиграли **{win:,}** кредиксов (x{multiplier})!\n"
    else:
        update_balance(user_id, -bet)
        add_game_stat(user_id, 0, bet)
        text = f"🎯 Выпало **{result}**, а вы ставили на **{color}**. ❌ Проигрыш **{bet:,}** кредиксов.\n"

    text += f"`Хэш раунда: {fair_hash}`"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
    context.user_data.pop('fair_seed', None)
    context.user_data.pop('fair_hash', None)

# ---------- РУЛЕТКА (расширенная) ----------
async def roulette_bet(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int, bet_type: str):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    # Проверка допустимости типа ставки (расширенная, включая диапазоны)
    valid_bet_types = (
        [str(i) for i in range(37)] +
        ["красное", "черное", "чет", "нечет", "1-12", "13-24", "25-36",
         "1-18", "19-36", "колонка1", "колонка2", "колонка3"]
    )
    # Проверим, является ли ставка диапазоном
    is_range = False
    if '-' in bet_type and not bet_type.startswith('колонка'):
        parts = bet_type.split('-')
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            low = int(parts[0])
            high = int(parts[1])
            if 0 <= low <= 36 and 0 <= high <= 36 and low <= high:
                is_range = True
    if not is_range and bet_type not in valid_bet_types:
        await update.message.reply_text("❌ Неверный тип ставки.")
        return

    update_balance(user_id, -bet)

    if 'roulette' not in context.bot_data:
        context.bot_data['roulette'] = {'bets': [], 'last_spin': None, 'last_bet_time': None}
    # Обновляем время последней ставки
    context.bot_data['roulette']['last_bet_time'] = datetime.now()
    context.bot_data['roulette']['bets'].append({
        'user_id': user_id,
        'bet': bet,
        'bet_type': bet_type
    })

    await update.message.reply_text(f"✅ Ставка принята: {bet:,} на {bet_type}. Всего ставок: {len(context.bot_data['roulette']['bets'])}")

async def roulette_spin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    roulette_data = context.bot_data.get('roulette')
    if not roulette_data or not roulette_data['bets']:
        await update.message.reply_text("❌ Нет активных ставок.")
        return

    # Проверяем кулдаун 12 секунд после последней ставки
    last_bet = roulette_data.get('last_bet_time')
    now = datetime.now()
    if last_bet:
        elapsed = (now - last_bet).total_seconds()
        if elapsed < 12:
            remaining = 12 - elapsed
            await update.message.reply_text(f"⏳ Рулетку можно запускать через 12 секунд после последней ставки. Подождите ещё {remaining:.1f} сек.")
            return

    seed, fair_hash = generate_fair_hash()
    number = random.randint(0, 36)
    red_numbers = [1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36]
    color = "зеленое" if number == 0 else ("красное" if number in red_numbers else "черное")

    # Определение колонок и дюжин
    column = None
    if number != 0:
        if number % 3 == 1:
            column = "колонка1"
        elif number % 3 == 2:
            column = "колонка2"
        else:
            column = "колонка3"
    dozen = None
    if 1 <= number <= 12:
        dozen = "1-12"
    elif 13 <= number <= 24:
        dozen = "13-24"
    elif 25 <= number <= 36:
        dozen = "25-36"

    results = []
    total_bet = 0
    total_win = 0
    for bet_info in roulette_data['bets']:
        uid = bet_info['user_id']
        bet = bet_info['bet']
        bet_type = bet_info['bet_type']
        total_bet += bet

        win_multiplier = 0
        # Обработка числа
        if bet_type.isdigit() and 0 <= int(bet_type) <= 36:
            if int(bet_type) == number:
                win_multiplier = ROULETTE_PAYOUTS["число"]
        # Обработка цвета
        elif bet_type in ("красное", "черное"):
            if bet_type == color:
                win_multiplier = ROULETTE_PAYOUTS["цвет"]
        # Чет/нечет
        elif bet_type in ("чет", "нечет"):
            if number != 0:
                if (bet_type == "чет" and number % 2 == 0) or (bet_type == "нечет" and number % 2 == 1):
                    win_multiplier = ROULETTE_PAYOUTS["чет"]
        # Диапазоны
        elif bet_type in ("1-12", "13-24", "25-36"):
            if bet_type == dozen:
                win_multiplier = ROULETTE_PAYOUTS[bet_type]
        elif bet_type == "1-18":
            if 1 <= number <= 18:
                win_multiplier = ROULETTE_PAYOUTS["1-18"]
        elif bet_type == "19-36":
            if 19 <= number <= 36:
                win_multiplier = ROULETTE_PAYOUTS["19-36"]
        # Колонки
        elif bet_type in ("колонка1", "колонка2", "колонка3"):
            if bet_type == column:
                win_multiplier = ROULETTE_PAYOUTS[bet_type]
        # Произвольный диапазон (например, "10-30")
        elif '-' in bet_type and not bet_type.startswith('колонка'):
            parts = bet_type.split('-')
            if len(parts) == 2:
                low, high = int(parts[0]), int(parts[1])
                if low <= number <= high:
                    # Множитель = 36 / количество чисел в диапазоне, округлённый до целого
                    count = high - low + 1
                    win_multiplier = int(36 / count)  # целочисленное деление

        if win_multiplier > 0:
            win = int(bet * win_multiplier)
            update_balance(uid, win)
            add_game_stat(uid, win, 0)
            results.append(f"🟢 Игрок {uid} выиграл {win:,} (ставка {bet:,} на {bet_type})")
            total_win += win
        else:
            add_game_stat(uid, 0, bet)
            results.append(f"🔴 Игрок {uid} проиграл {bet:,} (ставка {bet_type})")

    report = f"**🎲 Рулетка: выпало {number} ({color})**\n\n"
    report += "\n".join(results)
    report += f"\n\n**Итог:** Всего ставок: {total_bet:,}, выплачено: {total_win:,}\n`Хэш раунда: {fair_hash}`"

    roulette_data['bets'] = []
    roulette_data['last_spin'] = now
    roulette_data['last_hash'] = fair_hash
    roulette_data['last_seed'] = seed

    await update.message.reply_text(report, parse_mode=ParseMode.MARKDOWN)

async def roulette_bets(update: Update, context: ContextTypes.DEFAULT_TYPE):
    roulette_data = context.bot_data.get('roulette')
    if not roulette_data or not roulette_data['bets']:
        await update.message.reply_text("Сейчас нет активных ставок.")
        return
    text = "**Текущие ставки в рулетке:**\n"
    for b in roulette_data['bets']:
        text += f"• Игрок {b['user_id']}: {b['bet']:,} на {b['bet_type']}\n"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

# ---------- ПОШАГОВЫЕ ИГРЫ ----------
# Мины
async def mines_start(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    update_balance(user_id, -bet)

    cells = [0] * MINES_TOTAL_CELLS
    mines_positions = random.sample(range(MINES_TOTAL_CELLS), MINES_COUNT)
    for pos in mines_positions:
        cells[pos] = 1

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    context.user_data['mines'] = {
        'cells': cells,
        'revealed': [False] * MINES_TOTAL_CELLS,
        'bet': bet,
        'step': 0,
        'max_step': 10,
        'hash': fair_hash,
        'seed': seed,
        'user_id': user_id
    }
    context.user_data['current_game'] = 'mines'

    await update.message.reply_text(
        f"**💣 Игра Мины начата!**\nОткройте 10 безопасных ячеек для выигрыша x{MINES_WIN_MULTIPLIER}.\n"
        f"`Хэш раунда: {fair_hash}`",
        parse_mode=ParseMode.MARKDOWN
    )
    await show_mines_field(update, context)

async def show_mines_field(update: Update, context: ContextTypes.DEFAULT_TYPE):
    mines = context.user_data.get('mines')
    if not mines:
        return
    revealed = mines['revealed']
    cells = mines['cells']
    keyboard = []
    for i in range(0, MINES_TOTAL_CELLS, 5):
        row = []
        for j in range(5):
            idx = i + j
            if revealed[idx]:
                if cells[idx] == 1:
                    text = "💥"
                else:
                    text = "💰"
            else:
                text = "❓"
            row.append(InlineKeyboardButton(text, callback_data=f"mine_{idx}"))
        keyboard.append(row)
    keyboard.append([InlineKeyboardButton("💰 Забрать выигрыш", callback_data="mine_take")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    if update.callback_query:
        await update.callback_query.edit_message_text("Выберите ячейку:", reply_markup=reply_markup)
    else:
        await update.message.reply_text("Выберите ячейку:", reply_markup=reply_markup)

async def mines_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    data = query.data

    mines = context.user_data.get('mines')
    if not mines:
        await query.edit_message_text("Игра не найдена.")
        return
    # Проверка владельца
    if mines.get('user_id') != user_id:
        await query.answer("Это не ваша игра!", show_alert=True)
        return

    if data == "mine_take":
        if mines['step'] == 0:
            await query.edit_message_text("Вы ещё не открыли ни одной ячейки.")
            return
        win = int(mines['bet'] * (1 + 0.06 * mines['step']))
        update_balance(user_id, win)
        add_game_stat(user_id, win, 0)
        text = f"✅ **Вы забрали выигрыш: {win:,} кредиксов.**\n"
        text += f"`Seed раунда: {mines['seed']}`"
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)
        context.user_data.pop('mines', None)
        context.user_data.pop('current_game', None)
        return

    if not data.startswith("mine_"):
        return
    cell = int(data.split("_")[1])
    if mines['revealed'][cell]:
        await query.answer("Эта ячейка уже открыта.", show_alert=True)
        await show_mines_field(update, context)  # возвращаем поле
        return
    mines['revealed'][cell] = True
    mines['step'] += 1
    if mines['cells'][cell] == 1:
        await query.edit_message_text("💥 **БАХ! Вы наступили на мину!**", parse_mode=ParseMode.MARKDOWN)
        add_game_stat(user_id, 0, mines['bet'])
        context.user_data.pop('mines', None)
        context.user_data.pop('current_game', None)
        return
    if mines['step'] >= mines['max_step']:
        win = int(mines['bet'] * MINES_WIN_MULTIPLIER)
        update_balance(user_id, win)
        add_game_stat(user_id, win, 0)
        text = f"🎉 **Вы открыли 10 безопасных ячеек! Выигрыш: {win:,} кредиксов (x{MINES_WIN_MULTIPLIER}).**\n"
        text += f"`Seed раунда: {mines['seed']}`"
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)
        context.user_data.pop('mines', None)
        context.user_data.pop('current_game', None)
        return
    await show_mines_field(update, context)

# Башня
async def tower_start(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    update_balance(user_id, -bet)
    tower = []
    for floor in range(TOWER_FLOORS):
        mine_pos = random.randint(0, TOWER_CELLS_PER_FLOOR - 1)
        tower.append(mine_pos)

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    context.user_data['tower'] = {
        'tower': tower,
        'floor': 0,
        'bet': bet,
        'hash': fair_hash,
        'seed': seed,
        'user_id': user_id
    }
    context.user_data['current_game'] = 'tower'

    await update.message.reply_text(
        f"**🏛 Игра Башня!** Пройдите все 10 этажей, избегая мин. Выигрыш x3.\n"
        f"`Хэш раунда: {fair_hash}`",
        parse_mode=ParseMode.MARKDOWN
    )
    await show_tower_floor(update, context)

async def show_tower_floor(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tower_data = context.user_data.get('tower')
    if not tower_data:
        return
    floor = tower_data['floor'] + 1
    keyboard = []
    row = []
    for i in range(1, TOWER_CELLS_PER_FLOOR + 1):
        row.append(InlineKeyboardButton(str(i), callback_data=f"tower_{i-1}"))
    keyboard.append(row)
    reply_markup = InlineKeyboardMarkup(keyboard)
    if update.callback_query:
        await update.callback_query.edit_message_text(f"Этаж {floor}. Выберите ячейку:", reply_markup=reply_markup)
    else:
        await update.message.reply_text(f"Этаж {floor}. Выберите ячейку:", reply_markup=reply_markup)

async def tower_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    data = query.data
    if not data.startswith("tower_"):
        return
    cell = int(data.split("_")[1])
    tower_data = context.user_data.get('tower')
    if not tower_data:
        await query.edit_message_text("Игра не найдена.")
        return
    if tower_data.get('user_id') != user_id:
        await query.answer("Это не ваша игра!", show_alert=True)
        return
    floor = tower_data['floor']
    mine_pos = tower_data['tower'][floor]
    if cell == mine_pos:
        await query.edit_message_text("💥 **БАХ! Вы подорвались на мине!**", parse_mode=ParseMode.MARKDOWN)
        add_game_stat(user_id, 0, tower_data['bet'])
        context.user_data.pop('tower', None)
        context.user_data.pop('current_game', None)
        return
    tower_data['floor'] += 1
    if tower_data['floor'] >= TOWER_FLOORS:
        win = int(tower_data['bet'] * 3)
        update_balance(user_id, win)
        add_game_stat(user_id, win, 0)
        text = f"🎉 **Вы прошли все 10 этажей! Выигрыш: {win:,} кредиксов (x3)!**\n"
        text += f"`Seed раунда: {tower_data['seed']}`"
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)
        context.user_data.pop('tower', None)
        context.user_data.pop('current_game', None)
        return
    await show_tower_floor(update, context)

# Пирамида
async def pyramid_start(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    update_balance(user_id, -bet)
    pyramid = []
    for floor in range(PYRAMID_FLOORS):
        mine_pos = random.randint(0, PYRAMID_CELLS_PER_FLOOR - 1)
        pyramid.append(mine_pos)

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    context.user_data['pyramid'] = {
        'pyramid': pyramid,
        'floor': 0,
        'bet': bet,
        'multiplier': 1.0,
        'hash': fair_hash,
        'seed': seed,
        'user_id': user_id
    }
    context.user_data['current_game'] = 'pyramid'

    await update.message.reply_text(
        f"**🏛 Игра Пирамида!**\nНа каждом этаже {PYRAMID_CELLS_PER_FLOOR} ячейки, одна мина.\n"
        f"Множители: {', '.join([f'{m}x' for m in PYRAMID_MULTIPLIERS])}\n"
        f"`Хэш раунда: {fair_hash}`",
        parse_mode=ParseMode.MARKDOWN
    )
    await show_pyramid_floor(update, context)

async def show_pyramid_floor(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pyramid_data = context.user_data.get('pyramid')
    if not pyramid_data:
        return
    floor = pyramid_data['floor'] + 1
    current_mult = PYRAMID_MULTIPLIERS[pyramid_data['floor']] if pyramid_data['floor'] < PYRAMID_FLOORS else 1.0
    keyboard = []
    row = []
    for i in range(1, PYRAMID_CELLS_PER_FLOOR + 1):
        row.append(InlineKeyboardButton(str(i), callback_data=f"pyramid_{i-1}"))
    keyboard.append(row)
    keyboard.append([InlineKeyboardButton("💰 Забрать", callback_data="pyramid_take")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    if update.callback_query:
        await update.callback_query.edit_message_text(
            f"Этаж {floor}. Текущий множитель: {current_mult}x. Выберите ячейку:",
            reply_markup=reply_markup
        )
    else:
        await update.message.reply_text(
            f"Этаж {floor}. Текущий множитель: {current_mult}x. Выберите ячейку:",
            reply_markup=reply_markup
        )

async def pyramid_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    data = query.data
    pyramid_data = context.user_data.get('pyramid')
    if not pyramid_data:
        await query.edit_message_text("Игра не найдена.")
        return
    if pyramid_data.get('user_id') != user_id:
        await query.answer("Это не ваша игра!", show_alert=True)
        return

    if data == "pyramid_take":
        floor = pyramid_data['floor']
        if floor == 0:
            await query.edit_message_text("Вы ещё не открыли ни одного этажа.")
            return
        win = int(pyramid_data['bet'] * pyramid_data['multiplier'])
        update_balance(user_id, win)
        add_game_stat(user_id, win, 0)
        text = f"✅ **Вы забрали выигрыш: {win:,} кредиксов (x{pyramid_data['multiplier']}).**\n"
        text += f"`Seed раунда: {pyramid_data['seed']}`"
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)
        context.user_data.pop('pyramid', None)
        context.user_data.pop('current_game', None)
        return

    if data.startswith("pyramid_"):
        cell = int(data.split("_")[1])
        floor = pyramid_data['floor']
        if floor >= PYRAMID_FLOORS:
            return
        mine_pos = pyramid_data['pyramid'][floor]
        if cell == mine_pos:
            await query.edit_message_text("💥 **БАХ! Вы подорвались на мине!**", parse_mode=ParseMode.MARKDOWN)
            add_game_stat(user_id, 0, pyramid_data['bet'])
            context.user_data.pop('pyramid', None)
            context.user_data.pop('current_game', None)
            return
        pyramid_data['floor'] += 1
        pyramid_data['multiplier'] = PYRAMID_MULTIPLIERS[pyramid_data['floor'] - 1]
        if pyramid_data['floor'] >= PYRAMID_FLOORS:
            win = int(pyramid_data['bet'] * pyramid_data['multiplier'])
            update_balance(user_id, win)
            add_game_stat(user_id, win, 0)
            text = f"🎉 **Поздравляем! Вы прошли все {PYRAMID_FLOORS} этажей!**\n"
            text += f"**Выигрыш: {win:,} кредиксов (x{pyramid_data['multiplier']}).**\n"
            text += f"`Seed раунда: {pyramid_data['seed']}`"
            await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)
            context.user_data.pop('pyramid', None)
            context.user_data.pop('current_game', None)
            return
        await show_pyramid_floor(update, context)

# 21 очко
async def blackjack_start(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    update_balance(user_id, -bet)
    deck = list(range(2, 12)) * 4
    random.shuffle(deck)
    player_cards = [deck.pop(), deck.pop()]
    dealer_cards = [deck.pop(), deck.pop()]
    player_sum = sum(player_cards)
    dealer_sum = sum(dealer_cards)
    context.user_data['blackjack'] = {
        'bet': bet,
        'deck': deck,
        'player': player_cards,
        'dealer': dealer_cards,
        'player_sum': player_sum,
        'dealer_sum': dealer_sum,
        'hash': fair_hash,
        'seed': seed,
        'user_id': user_id
    }
    context.user_data['current_game'] = 'blackjack'

    keyboard = [
        [InlineKeyboardButton("➕ Ещё", callback_data="bj_hit"),
         InlineKeyboardButton("⏹ Хватит", callback_data="bj_stand")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(
        f"**🃏 21 очко**\n\n"
        f"**Ваши карты:** {' '.join(map(str, player_cards))} (сумма {player_sum})\n"
        f"**Карта дилера:** {dealer_cards[0]} и ?\n\n"
        f"`Хэш раунда: {fair_hash}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=reply_markup
    )

async def blackjack_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    data = query.data
    bj = context.user_data.get('blackjack')
    if not bj:
        await query.edit_message_text("Игра не найдена.")
        return
    if bj.get('user_id') != user_id:
        await query.answer("Это не ваша игра!", show_alert=True)
        return

    if data == "bj_hit":
        deck = bj['deck']
        if not deck:
            deck = list(range(2, 12)) * 4
            random.shuffle(deck)
        card = deck.pop()
        bj['player'].append(card)
        bj['player_sum'] += card
        bj['deck'] = deck
        if bj['player_sum'] > 21:
            text = f"**🃏 21 очко**\n\nВы взяли карту {card}. Сумма {bj['player_sum']} — **перебор!**\n"
            text += f"`Seed раунда: {bj['seed']}`"
            await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)
            add_game_stat(user_id, 0, bj['bet'])
            context.user_data.pop('blackjack', None)
            context.user_data.pop('current_game', None)
            return
        keyboard = [
            [InlineKeyboardButton("➕ Ещё", callback_data="bj_hit"),
             InlineKeyboardButton("⏹ Хватит", callback_data="bj_stand")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(
            f"**🃏 21 очко**\n\n"
            f"**Ваши карты:** {' '.join(map(str, bj['player']))} (сумма {bj['player_sum']})\n"
            f"**Карта дилера:** {bj['dealer'][0]} и ?\n\n",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=reply_markup
        )

    elif data == "bj_stand":
        dealer_sum = bj['dealer_sum']
        deck = bj['deck']
        while dealer_sum < 17:
            if not deck:
                deck = list(range(2, 12)) * 4
                random.shuffle(deck)
            card = deck.pop()
            dealer_sum += card
            bj['dealer'].append(card)
            bj['deck'] = deck
        bj['dealer_sum'] = dealer_sum
        result = ""
        if dealer_sum > 21 or bj['player_sum'] > dealer_sum:
            win = bj['bet'] * 2
            update_balance(user_id, win)
            add_game_stat(user_id, win, 0)
            result = f"**✅ Вы выиграли {win:,} кредиксов!**"
        elif dealer_sum == bj['player_sum']:
            update_balance(user_id, bj['bet'])
            add_game_stat(user_id, 0, 0)
            result = "**🤝 Ничья, ставка возвращена.**"
        else:
            add_game_stat(user_id, 0, bj['bet'])
            result = f"**❌ Вы проиграли {bj['bet']:,} кредиксов.**"
        text = f"**🃏 21 очко**\n\n**Карты дилера:** {' '.join(map(str, bj['dealer']))} (сумма {dealer_sum})\n" \
               f"**Ваши карты:** {' '.join(map(str, bj['player']))} (сумма {bj['player_sum']})\n\n{result}\n" \
               f"`Seed раунда: {bj['seed']}`"
        await query.edit_message_text(text, parse_mode=ParseMode.MARKDOWN)
        context.user_data.pop('blackjack', None)
        context.user_data.pop('current_game', None)

# ---------- КРЕСТИКИ-НОЛИКИ (новая игра) ----------
async def xo_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Начать игру в крестики-нолики с другим пользователем."""
    user_id = update.effective_user.id
    if is_banned(user_id):
        await update.message.reply_text("❌ Вы забанены.")
        return
    
    args = update.message.text.split()
    if len(args) != 2:
        await update.message.reply_text("❌ Использование: крестики @username")
        return
    
    target_username = args[1].lstrip('@')
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT user_id FROM users WHERE username = ?", (target_username,))
        row = c.fetchone()
        if not row:
            await update.message.reply_text("❌ Пользователь не найден в базе.")
            return
        opponent_id = row[0]
    
    if opponent_id == user_id:
        await update.message.reply_text("❌ Нельзя играть с самим собой.")
        return
    
    # Проверим, не занят ли уже opponent
    if context.user_data.get('current_game') == 'xo' or context.bot_data.get(f'xo_{opponent_id}'):
        await update.message.reply_text("❌ Соперник уже в игре. Попробуйте позже.")
        return
    
    # Создаём приглашение
    game_id = f"xo_{user_id}_{opponent_id}_{random.randint(1000,9999)}"
    context.bot_data[game_id] = {
        'players': [user_id, opponent_id],
        'board': [' ']*9,
        'turn': user_id,  # кто ходит первым
        'message_id': None,
        'chat_id': update.effective_chat.id
    }
    
    keyboard = [
        [InlineKeyboardButton("✅ Принять", callback_data=f"xo_accept_{game_id}"),
         InlineKeyboardButton("❌ Отклонить", callback_data=f"xo_decline_{game_id}")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(
        f"@{target_username}, вас приглашают сыграть в крестики-нолики!",
        reply_markup=reply_markup
    )

async def xo_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = query.from_user.id
    
    if data.startswith('xo_accept_'):
        game_id = data[10:]
        game = context.bot_data.get(game_id)
        if not game:
            await query.edit_message_text("Игра устарела или уже завершена.")
            return
        if user_id not in game['players']:
            await query.answer("Это не ваша игра!", show_alert=True)
            return
        
        # Определяем, кто крестики (X) и кто нолики (O)
        # Первый игрок (кто пригласил) - X, второй - O
        player_x = game['players'][0]
        player_o = game['players'][1]
        
        # Помечаем, что игра началась
        game['started'] = True
        game['turn'] = player_x  # X ходит первым
        game['board'] = [' ']*9
        
        # Отправляем игровое поле
        await show_xo_board(query, context, game_id, game)
    
    elif data.startswith('xo_decline_'):
        game_id = data[11:]
        game = context.bot_data.get(game_id)
        if game:
            await query.edit_message_text("❌ Игрок отклонил приглашение.")
            context.bot_data.pop(game_id, None)
        else:
            await query.edit_message_text("Игра уже неактуальна.")
    
    elif data.startswith('xo_move_'):
        # Формат: xo_move_gameId_cell
        parts = data.split('_')
        if len(parts) != 4:
            return
        game_id = parts[2]
        cell = int(parts[3])
        game = context.bot_data.get(game_id)
        if not game or not game.get('started'):
            await query.edit_message_text("Игра не найдена или не начата.")
            return
        if user_id not in game['players']:
            await query.answer("Это не ваша игра!", show_alert=True)
            return
        if game['turn'] != user_id:
            await query.answer("Сейчас не ваш ход!", show_alert=True)
            return
        
        # Определяем символ игрока
        symbol = 'X' if user_id == game['players'][0] else 'O'
        if game['board'][cell] != ' ':
            await query.answer("Эта клетка уже занята!", show_alert=True)
            return
        
        # Делаем ход
        game['board'][cell] = symbol
        # Проверяем победу
        win_combinations = [
            [0,1,2], [3,4,5], [6,7,8],  # строки
            [0,3,6], [1,4,7], [2,5,8],  # столбцы
            [0,4,8], [2,4,6]             # диагонали
        ]
        winner = None
        for combo in win_combinations:
            if game['board'][combo[0]] == game['board'][combo[1]] == game['board'][combo[2]] != ' ':
                winner = game['board'][combo[0]]
                break
        if winner:
            winner_id = game['players'][0] if winner == 'X' else game['players'][1]
            # Начисляем выигрыш? Можно добавить ставку позже, пока просто уведомление
            await query.edit_message_text(f"🏆 Игрок {winner_id} победил!")
            context.bot_data.pop(game_id, None)
            return
        
        # Проверка на ничью
        if ' ' not in game['board']:
            await query.edit_message_text("🤝 Ничья!")
            context.bot_data.pop(game_id, None)
            return
        
        # Смена хода
        game['turn'] = game['players'][1] if user_id == game['players'][0] else game['players'][0]
        await show_xo_board(query, context, game_id, game)

async def show_xo_board(query, context, game_id, game):
    board = game['board']
    # Строим клавиатуру 3x3
    keyboard = []
    for i in range(0, 9, 3):
        row = []
        for j in range(3):
            cell = i+j
            text = board[cell] if board[cell] != ' ' else str(cell+1)
            row.append(InlineKeyboardButton(text, callback_data=f"xo_move_{game_id}_{cell}"))
        keyboard.append(row)
    reply_markup = InlineKeyboardMarkup(keyboard)
    current_player_id = game['turn']
    try:
        current_player_name = (await context.bot.get_chat(current_player_id)).first_name
    except:
        current_player_name = str(current_player_id)
    await query.edit_message_text(
        f"Крестики-нолики\nХод игрока: {current_player_name} ({'X' if current_player_id == game['players'][0] else 'O'})",
        reply_markup=reply_markup
    )

# ---------- РУССКАЯ РУЛЕТКА ----------
async def russian_roulette(update: Update, context: ContextTypes.DEFAULT_TYPE, bet: int):
    user_id = update.effective_user.id
    balance = get_balance(user_id)
    if bet <= 0 or bet > balance:
        await update.message.reply_text("❌ Недостаточно средств или неверная ставка.")
        return

    seed, fair_hash = generate_fair_hash()
    context.user_data['fair_seed'] = seed
    context.user_data['fair_hash'] = fair_hash

    # Шанс выигрыша 40% (множитель 1.7), проигрыш 60%
    win = random.random() < 0.4
    if win:
        win_amount = int(bet * 1.7)
        update_balance(user_id, win_amount - bet)
        add_game_stat(user_id, win_amount, 0)
        text = f"🔫 **Щелчок... Вы выжили!**\n💰 Вы выиграли **{win_amount:,}** кредиксов (x1.7)!\n"
    else:
        update_balance(user_id, -bet)
        add_game_stat(user_id, 0, bet)
        text = f"🔫 **Бах... Вы не выжили.**\n💔 Вы проиграли **{bet:,}** кредиксов.\n"

    text += f"`Хэш раунда: {fair_hash}`"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
    context.user_data.pop('fair_seed', None)
    context.user_data.pop('fair_hash', None)

# ---------- ИСТОРИЯ ИГР ----------
async def history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает текущую активную игру, если есть."""
    user_id = update.effective_user.id
    current_game = context.user_data.get('current_game')
    if not current_game:
        await update.message.reply_text("У вас нет активных игр.")
        return

    game_data = None
    game_name = ""
    if current_game == 'mines' and 'mines' in context.user_data:
        game_data = context.user_data['mines']
        game_name = "Мины"
    elif current_game == 'tower' and 'tower' in context.user_data:
        game_data = context.user_data['tower']
        game_name = "Башня"
    elif current_game == 'pyramid' and 'pyramid' in context.user_data:
        game_data = context.user_data['pyramid']
        game_name = "Пирамида"
    elif current_game == 'blackjack' and 'blackjack' in context.user_data:
        game_data = context.user_data['blackjack']
        game_name = "21 очко"

    if not game_data:
        await update.message.reply_text("Активная игра не найдена.")
        return

    text = f"**🎮 У вас есть активная игра: {game_name}**\n"
    if current_game == 'mines':
        text += f"Открыто ячеек: {game_data['step']} из {game_data['max_step']}\n"
    elif current_game == 'tower':
        text += f"Пройдено этажей: {game_data['floor']} из {TOWER_FLOORS}\n"
    elif current_game == 'pyramid':
        text += f"Пройдено этажей: {game_data['floor']} из {PYRAMID_FLOORS}, текущий множитель: {game_data['multiplier']}x\n"
    elif current_game == 'blackjack':
        text += f"Ваши карты: {' '.join(map(str, game_data['player']))} (сумма {game_data['player_sum']})\n"

    keyboard = [[InlineKeyboardButton("▶️ Перейти к игре", callback_data="continue_game")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=reply_markup)

async def continue_game_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    if query.data != "continue_game":
        return
    current_game = context.user_data.get('current_game')
    if not current_game:
        await query.edit_message_text("Активная игра не найдена.")
        return

    # Восстанавливаем игру
    if current_game == 'mines':
        await show_mines_field(update, context)
    elif current_game == 'tower':
        await show_tower_floor(update, context)
    elif current_game == 'pyramid':
        await show_pyramid_floor(update, context)
    elif current_game == 'blackjack':
        # Для 21 нужно восстановить сообщение с кнопками
        bj = context.user_data['blackjack']
        keyboard = [
            [InlineKeyboardButton("➕ Ещё", callback_data="bj_hit"),
             InlineKeyboardButton("⏹ Хватит", callback_data="bj_stand")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(
            f"**🃏 21 очко**\n\n"
            f"**Ваши карты:** {' '.join(map(str, bj['player']))} (сумма {bj['player_sum']})\n"
            f"**Карта дилера:** {bj['dealer'][0]} и ?\n\n",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=reply_markup
        )

# ---------- ОТМЕНА ИГРЫ ----------
async def cancel_game(update: Update, context: ContextTypes.DEFAULT_TYPE, reason: str = "Отмена", force_return: bool = True):
    user_id = update.effective_user.id
    game = context.user_data.get('current_game')
    if not game:
        return False
    bet = None
    returned = False
    if game == 'mines' and 'mines' in context.user_data:
        bet = context.user_data['mines'].get('bet')
        # Возвращаем ставку только если не было ходов
        if force_return and context.user_data['mines']['step'] == 0:
            returned = True
    elif game == 'tower' and 'tower' in context.user_data:
        bet = context.user_data['tower'].get('bet')
        if force_return and context.user_data['tower']['floor'] == 0:
            returned = True
    elif game == 'pyramid' and 'pyramid' in context.user_data:
        bet = context.user_data['pyramid'].get('bet')
        if force_return and context.user_data['pyramid']['floor'] == 0:
            returned = True
    elif game == 'blackjack' and 'blackjack' in context.user_data:
        bet = context.user_data['blackjack'].get('bet')
        # В 21 ставка уже списана, возвращаем только если не было ходов? В 21 первый ход - это уже взятие карты, поэтому сложно.
        # Пока не будем возвращать для 21, так как там первый ход уже сделан (раздача карт).
        pass

    if bet and returned:
        update_balance(user_id, bet)
        await update.message.reply_text(f"⚡ {reason}. Ставка {bet:,} возвращена.")
    else:
        await update.message.reply_text(f"⚡ {reason}.")
    context.user_data.clear()
    return True

# ---------- ЭКОНОМИКА ----------
async def work(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    ensure_user_exists(user_id)
    # Убираем кулдаун на работу
    update_balance(user_id, 20)
    await update.message.reply_text("💼 Вы получили **20 кредиксов** за работу.", parse_mode=ParseMode.MARKDOWN)

async def hourly_bonus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    ensure_user_exists(user_id)
    now = datetime.now()
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT last_hourly_bonus FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        last = row[0] if row else None
        if last:
            last_time = datetime.fromisoformat(last)
            if (now - last_time).total_seconds() < 3600:
                remaining = 3600 - (now - last_time).total_seconds()
                minutes = int(remaining // 60)
                seconds = int(remaining % 60)
                await update.message.reply_text(f"❌ Бонус можно получить раз в час. Осталось {minutes} мин {seconds} сек.")
                return
        update_balance(user_id, 2000)
        c.execute("UPDATE users SET last_hourly_bonus = ? WHERE user_id = ?", (now.isoformat(), user_id))
        conn.commit()
    # Если вызвано через callback, нужно отредактировать сообщение
    if update.callback_query:
        await update.callback_query.edit_message_text("🎁 Вы получили **2000 кредиксов** (часовой бонус).", parse_mode=ParseMode.MARKDOWN)
    else:
        await update.message.reply_text("🎁 Вы получили **2000 кредиксов** (часовой бонус).", parse_mode=ParseMode.MARKDOWN)

async def daily_bonus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    ensure_user_exists(user_id)
    now = datetime.now()
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT last_daily_bonus FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        last = row[0] if row else None
        if last:
            last_time = datetime.fromisoformat(last)
            if (now - last_time).total_seconds() < 86400:
                remaining = 86400 - (now - last_time).total_seconds()
                hours = int(remaining // 3600)
                minutes = int((remaining % 3600) // 60)
                await update.message.reply_text(f"❌ Ежедневный бонус можно получить раз в день. Осталось {hours} ч {minutes} мин.")
                return
        update_balance(user_id, 10000)
        c.execute("UPDATE users SET last_daily_bonus = ? WHERE user_id = ?", (now.isoformat(), user_id))
        conn.commit()
    if update.callback_query:
        await update.callback_query.edit_message_text("🎁 Вы получили **10000 кредиксов** (ежедневный бонус).", parse_mode=ParseMode.MARKDOWN)
    else:
        await update.message.reply_text("🎁 Вы получили **10000 кредиксов** (ежедневный бонус).", parse_mode=ParseMode.MARKDOWN)

async def give(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    ensure_user_exists(user_id)
    text = update.message.text
    if update.message.reply_to_message:
        to_user = update.message.reply_to_message.from_user.id
        if to_user == user_id:
            await update.message.reply_text("❌ Нельзя перевести средства самому себе.")
            return
        parts = text.split()
        if len(parts) != 2:
            await update.message.reply_text("❌ Формат: Дать (сумма) в ответ на сообщение")
            return
        try:
            amount = parse_amount(parts[1])
        except:
            await update.message.reply_text("❌ Неверная сумма.")
            return
        ensure_user_exists(to_user)
    else:
        parts = text.split(maxsplit=2)
        if len(parts) != 3:
            await update.message.reply_text("❌ Формат: Дать (сумма) (юзернейм) или ответом на сообщение")
            return
        try:
            amount = parse_amount(parts[1])
            username = parts[2].lstrip('@')
        except:
            await update.message.reply_text("❌ Неверная сумма или юзернейм.")
            return
        with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
            c = conn.cursor()
            c.execute("SELECT user_id FROM users WHERE username = ?", (username,))
            row = c.fetchone()
            if not row:
                await update.message.reply_text("❌ Пользователь не найден в базе.")
                return
            to_user = row[0]
            if to_user == user_id:
                await update.message.reply_text("❌ Нельзя перевести средства самому себе.")
                return
    if amount <= 0:
        await update.message.reply_text("❌ Сумма должна быть положительной.")
        return
    balance = get_balance(user_id)
    if balance < amount:
        await update.message.reply_text("❌ Недостаточно средств.")
        return
    update_balance(user_id, -amount)
    update_balance(to_user, amount)
    await update.message.reply_text(f"✅ Вы перевели **{amount:,}** кредиксов пользователю.", parse_mode=ParseMode.MARKDOWN)

# ---------- АВТОСАЛОН С КНОПКАМИ ----------
async def car_shop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT car_id, name, price, rent_price, taxi_min_earn, taxi_max_earn, is_limited, stock, tip_min, tip_max FROM cars WHERE is_available=1")
        cars = c.fetchall()
    text = "**🚗 Автосалон:**\n\n"
    keyboard = []
    for car in cars:
        car_id, name, price, rent_price, min_earn, max_earn, is_limited, stock, tip_min, tip_max = car
        if is_limited:
            stock_info = f" (в наличии: {stock})" if stock > 0 else " (нет в наличии)"
            price_info = f"💰 Цена: {price:,} | 🚖 Доход такси: {min_earn:,}-{max_earn:,} + чаевые {tip_min:,}-{tip_max:,}"
        else:
            stock_info = ""
            price_info = f"💰 Цена: {price:,} | 🕒 Аренда: {rent_price:,}/24ч | 🚖 Доход такси: {min_earn:,}-{max_earn:,}"
        text += f"**{car_id}. {name}**{stock_info}\n{price_info}\n\n"
        if stock > 0 or not is_limited:
            keyboard.append([
                InlineKeyboardButton(f"Купить {name}", callback_data=f"buy_car_{car_id}"),
                InlineKeyboardButton(f"Арендовать {name}", callback_data=f"rent_car_{car_id}") if not is_limited else InlineKeyboardButton("❌ Аренда недоступна", callback_data="ignore")
            ])
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=reply_markup)

async def car_shop_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    data = query.data
    if data.startswith("buy_car_"):
        car_id = int(data.split("_")[2])
        await buy_car(update, context, car_id)
    elif data.startswith("rent_car_"):
        # ИСПРАВЛЕНО: было data.split("")[2] – исправлено на split("_")[2]
        car_id = int(data.split("_")[2])
        await rent_car(update, context, car_id)

async def buy_car(update: Update, context: ContextTypes.DEFAULT_TYPE, car_id: int):
    user_id = update.effective_user.id
    ensure_user_exists(user_id)
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT price, is_limited, stock, name FROM cars WHERE car_id = ? AND is_available=1", (car_id,))
        row = c.fetchone()
        if not row:
            await update.message.reply_text("❌ Машина не найдена.")
            return
        price, is_limited, stock, name = row
        if is_limited and stock <= 0:
            await update.message.reply_text("❌ Эта лимитированная машина закончилась.")
            return
        balance = get_balance(user_id)
        if balance < price:
            await update.message.reply_text("❌ Недостаточно средств.")
            return
        c.execute("SELECT car_id, has_limited_car FROM users WHERE user_id = ?", (user_id,))
        current = c.fetchone()
        if current and current[0] != 0:
            await update.message.reply_text("❌ У вас уже есть машина. Продажа пока не реализована.")
            return
        # Покупаем
        update_balance(user_id, -price)
        c.execute("UPDATE users SET car_id = ?, has_limited_car = ? WHERE user_id = ?", (car_id, 1 if is_limited else 0, user_id))
        if is_limited:
            c.execute("UPDATE cars SET stock = stock - 1 WHERE car_id = ?", (car_id,))
            # Если это первая лимитированная, устанавливаем время последнего бонуса сейчас (чтобы не начислить сразу)
            if current[1] == 0:
                c.execute("UPDATE users SET last_lux_bonus = ? WHERE user_id = ?", (datetime.now().isoformat(), user_id))
        conn.commit()
    await update.message.reply_text(f"✅ Вы купили машину **{name}**! Используйте 'моя машина' для просмотра.")

async def rent_car(update: Update, context: ContextTypes.DEFAULT_TYPE, car_id: int):
    user_id = update.effective_user.id
    ensure_user_exists(user_id)
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT rent_price, is_limited FROM cars WHERE car_id = ? AND is_available=1", (car_id,))
        row = c.fetchone()
        if not row:
            await update.message.reply_text("❌ Машина не найдена.")
            return
        rent_price, is_limited = row
        if is_limited:
            await update.message.reply_text("❌ Лимитированные машины нельзя арендовать.")
            return
        balance = get_balance(user_id)
        if balance < rent_price:
            await update.message.reply_text("❌ Недостаточно средств.")
            return
        c.execute("SELECT car_id FROM users WHERE user_id = ?", (user_id,))
        current_car = c.fetchone()
        if current_car and current_car[0] != 0:
            await update.message.reply_text("❌ У вас уже есть машина (купленная или арендованная).")
            return
        c.execute("SELECT expires FROM rentals WHERE user_id = ?", (user_id,))
        rental = c.fetchone()
        now = datetime.now()
        if rental:
            expires = datetime.fromisoformat(rental[0])
            if expires > now:
                await update.message.reply_text("❌ У вас уже есть арендованная машина.")
                return
            else:
                c.execute("DELETE FROM rentals WHERE user_id = ?", (user_id,))
        expires = now + timedelta(hours=24)
        update_balance(user_id, -rent_price)
        c.execute("INSERT INTO rentals (user_id, car_id, expires) VALUES (?,?,?)",
                  (user_id, car_id, expires.isoformat()))
        c.execute("UPDATE users SET car_id = ? WHERE user_id = ?", (car_id, user_id))
        conn.commit()
    await update.message.reply_text(f"✅ Вы арендовали машину на 24 часа. ID {car_id}")

async def my_car(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    ensure_user_exists(user_id)
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT car_id FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        if not row or row[0] == 0:
            await update.message.reply_text("У вас нет машины. Купите или арендуйте в автосалоне.")
            return
        car_id = row[0]
        c.execute("SELECT name, taxi_min_earn, taxi_max_earn, is_limited, tip_min, tip_max FROM cars WHERE car_id = ?", (car_id,))
        car = c.fetchone()
        if not car:
            await update.message.reply_text("Ошибка: машина не найдена.")
            return
        name, min_earn, max_earn, is_limited, tip_min, tip_max = car
        c.execute("SELECT expires FROM rentals WHERE user_id = ?", (user_id,))
        rental = c.fetchone()
        if rental:
            expires = datetime.fromisoformat(rental[0])
            if expires < datetime.now():
                c.execute("UPDATE users SET car_id = 0 WHERE user_id = ?", (user_id,))
                c.execute("DELETE FROM rentals WHERE user_id = ?", (user_id,))
                conn.commit()
                await update.message.reply_text("Срок аренды истек, машина изъята.")
                return
            else:
                time_left = expires - datetime.now()
                hours = time_left.seconds // 3600
                minutes = (time_left.seconds % 3600) // 60
                rent_info = f" (аренда, осталось {hours} ч {minutes} мин)"
        else:
            rent_info = ""
        tip_text = f" + чаевые {tip_min:,}-{tip_max:,}" if is_limited else ""
        await update.message.reply_text(f"Ваша машина: **{name}**{rent_info}\nДоход в такси: {min_earn:,}-{max_earn:,}{tip_text}", parse_mode=ParseMode.MARKDOWN)

async def taxi(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    ensure_user_exists(user_id)
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT car_id FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        if not row or row[0] == 0:
            await update.message.reply_text("У вас нет машины. Купите или арендуйте.")
            return
        car_id = row[0]
        c.execute("SELECT expires FROM rentals WHERE user_id = ?", (user_id,))
        rental = c.fetchone()
        if rental:
            expires = datetime.fromisoformat(rental[0])
            if expires < datetime.now():
                c.execute("UPDATE users SET car_id = 0 WHERE user_id = ?", (user_id,))
                c.execute("DELETE FROM rentals WHERE user_id = ?", (user_id,))
                conn.commit()
                await update.message.reply_text("Срок аренды истек, машина изъята.")
                return
        c.execute("SELECT taxi_min_earn, taxi_max_earn, is_limited, tip_min, tip_max FROM cars WHERE car_id = ?", (car_id,))
        row2 = c.fetchone()
        if not row2:
            await update.message.reply_text("Ошибка: данные машины не найдены.")
            return
        min_earn, max_earn, is_limited, tip_min, tip_max = row2
        c.execute("SELECT last_taxi FROM users WHERE user_id = ?", (user_id,))
        row3 = c.fetchone()
        last_taxi = row3[0] if row3 else None
        now = datetime.now()
        if last_taxi:
            last = datetime.fromisoformat(last_taxi)
            if (now - last).total_seconds() < 3600:
                remaining = 3600 - (now - last).total_seconds()
                minutes = int(remaining // 60)
                await update.message.reply_text(f"❌ Такси можно вызывать раз в час. Осталось {minutes} мин.")
                return
        earn = random.randint(min_earn, max_earn)
        if is_limited:
            tip = random.randint(tip_min, tip_max)
            earn += tip
            tip_text = f" (включая чаевые {tip})"
        else:
            tip_text = ""
        update_balance(user_id, earn)
        c.execute("UPDATE users SET last_taxi = ? WHERE user_id = ?", (now.isoformat(), user_id))
        conn.commit()
    await update.message.reply_text(f"🚕 Вы поработали в такси и заработали **{earn:,}** кредиксов{tip_text}.", parse_mode=ParseMode.MARKDOWN)

# ---------- КОНКУРС И СОТРУДНИЧЕСТВО ----------
async def contest(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Информация о текущем конкурсе (текстовая команда)."""
    await update.message.reply_text(
        "**🎉 Конкурс на автомобиль Bentley уже идёт!**\n\n"
        "Присоединяйтесь к конкурсу в телеграмм канале: https://t.me/werdoxz_wiinere",
        parse_mode=ParseMode.MARKDOWN
    )

async def cooperation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Информация для сотрудничества."""
    await update.message.reply_text(
        "**🤝 Сотрудничество**\n\n"
        "Для сотрудничества напишите @what_lova\n"
        "Нам нужны люди, которые будут раздавать валюту в своём телеграмм канале!\n"
        "О зарплате разберёмся, пишите!",
        parse_mode=ParseMode.MARKDOWN
    )

# ---------- АДМИН-КОМАНДЫ (используются после входа) ----------
async def ban(update: Update, context: ContextTypes.DEFAULT_TYPE, args: List[str]):
    if len(args) != 1:
        await update.message.reply_text("❌ Введите ID или @username пользователя.")
        return
    target = args[0]
    target_id = extract_target_id(target)
    if not target_id:
        await update.message.reply_text("❌ Пользователь не найден.")
        return
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET is_banned = 1 WHERE user_id = ?", (target_id,))
        conn.commit()
    await update.message.reply_text(f"✅ Пользователь {target_id} забанен.")
    log_admin_action(update.effective_user.id, "ban", target_id=target_id)

async def unban(update: Update, context: ContextTypes.DEFAULT_TYPE, args: List[str]):
    if len(args) != 1:
        await update.message.reply_text("❌ Введите ID или @username пользователя.")
        return
    target = args[0]
    target_id = extract_target_id(target)
    if not target_id:
        await update.message.reply_text("❌ Пользователь не найден.")
        return
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET is_banned = 0 WHERE user_id = ?", (target_id,))
        conn.commit()
    await update.message.reply_text(f"✅ Пользователь {target_id} разбанен.")
    log_admin_action(update.effective_user.id, "unban", target_id=target_id)

async def give_admin(update: Update, context: ContextTypes.DEFAULT_TYPE, args: List[str]):
    if len(args) != 2:
        await update.message.reply_text("❌ Введите ID или @username и сумму.")
        return
    target = args[0]
    try:
        amount = parse_amount(args[1])
    except:
        await update.message.reply_text("❌ Неверная сумма.")
        return
    target_id = extract_target_id(target)
    if not target_id:
        await update.message.reply_text("❌ Пользователь не найден.")
        return
    # Проверяем лимит для текущего админа
    admin_id = update.effective_user.id
    if not check_admin_limit(admin_id, amount):
        await update.message.reply_text(f"❌ Вы не можете выдать сумму больше вашего лимита.")
        return
    update_balance(target_id, amount)
    await update.message.reply_text(f"✅ Выдано {amount:,} кредиксов пользователю {target_id}.")
    log_admin_action(admin_id, "give", target_id=target_id, amount=amount)

async def take_admin(update: Update, context: ContextTypes.DEFAULT_TYPE, args: List[str]):
    if len(args) != 2:
        await update.message.reply_text("❌ Введите ID или @username и сумму.")
        return
    target = args[0]
    try:
        amount = parse_amount(args[1])
    except:
        await update.message.reply_text("❌ Неверная сумма.")
        return
    target_id = extract_target_id(target)
    if not target_id:
        await update.message.reply_text("❌ Пользователь не найден.")
        return
    balance = get_balance(target_id)
    if balance < amount:
        await update.message.reply_text("❌ У пользователя недостаточно средств.")
        return
    update_balance(target_id, -amount)
    await update.message.reply_text(f"✅ Списано {amount:,} кредиксов у пользователя {target_id}.")
    log_admin_action(update.effective_user.id, "take", target_id=target_id, amount=amount)

async def notify(update: Update, context: ContextTypes.DEFAULT_TYPE, args: List[str]):
    if len(args) < 1:
        await update.message.reply_text("❌ Введите текст уведомления.")
        return
    message = ' '.join(args)
    await update.message.reply_text("⏳ Начинаю рассылку уведомлений...")
    asyncio.create_task(broadcast_notification(context.bot, message, update.effective_user.id))

async def broadcast_notification(bot, text: str, admin_id: int):
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT user_id FROM users WHERE is_banned = 0")
        users = c.fetchall()
    sent = 0
    failed = 0
    for (user_id,) in users:
        try:
            await bot.send_message(chat_id=user_id, text=f"📢 **Уведомление от администрации:**\n\n{text}", parse_mode=ParseMode.MARKDOWN)
            sent += 1
            await asyncio.sleep(0.05)
        except Forbidden:
            failed += 1
        except TelegramError as e:
            logger.error(f"Ошибка при отправке уведомления пользователю {user_id}: {e}")
            failed += 1
    try:
        await bot.send_message(chat_id=admin_id, text=f"✅ Рассылка завершена.\nОтправлено: {sent}\nНе удалось отправить: {failed}")
    except:
        logger.error("Не удалось отправить отчёт админу")

async def create_promo(update: Update, context: ContextTypes.DEFAULT_TYPE, args: List[str]):
    if len(args) < 3:
        await update.message.reply_text("❌ Формат: сумма кол-во [код] текст")
        return
    try:
        amount = parse_amount(args[0])
        max_uses = int(args[1])
    except:
        await update.message.reply_text("❌ Сумма и количество должны быть числами.")
        return

    if len(args) >= 4:
        code = args[2].upper()
        promo_text = ' '.join(args[3:])
    else:
        code = ''.join(random.choices('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789', k=8))
        promo_text = ' '.join(args[2:])

    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT code FROM promocodes WHERE code = ?", (code,))
        if c.fetchone():
            await update.message.reply_text(f"❌ Промокод **{code}** уже существует. Придумайте другой.")
            return
        c.execute('''INSERT INTO promocodes (code, amount, max_uses, message) VALUES (?,?,?,?)''',
                  (code, amount, max_uses, promo_text))
        conn.commit()
    await update.message.reply_text(
        f"✅ Промокод создан: **{code}**\nСумма: {amount:,}, активаций: {max_uses}\nСообщение: {promo_text}",
        parse_mode=ParseMode.MARKDOWN
    )

async def activate_promo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    ensure_user_exists(user_id)
    text = update.message.text
    parts = text.split()
    if len(parts) != 2:
        await update.message.reply_text("❌ Формат: промо (код)")
        return
    code = parts[1].upper()
    with closing(sqlite3.connect(DB_NAME, timeout=DB_TIMEOUT)) as conn:
        c = conn.cursor()
        c.execute("SELECT 1 FROM promo_activations WHERE user_id = ? AND code = ?", (user_id, code))
        if c.fetchone():
            await update.message.reply_text("❌ Вы уже активировали этот промокод.")
            return
        c.execute("SELECT amount, max_uses, used, message FROM promocodes WHERE code = ?", (code,))
        row = c.fetchone()
        if not row:
            await update.message.reply_text("❌ Промокод не найден.")
            return
        amount, max_uses, used, promo_message = row
        if used >= max_uses:
            await update.message.reply_text("❌ Промокод уже использован максимальное количество раз.")
            return
        update_balance(user_id, amount)
        c.execute("INSERT INTO promo_activations (user_id, code) VALUES (?,?)", (user_id, code))
        c.execute("UPDATE promocodes SET used = used + 1 WHERE code = ?", (code,))
        conn.commit()
    await update.message.reply_text(f"✅ Промокод активирован! Вы получили **{amount:,}** кредиксов.\n{promo_message}", parse_mode=ParseMode.MARKDOWN)

# ---------- ГЛАВНЫЙ ОБРАБОТЧИК ТЕКСТОВЫХ СООБЩЕНИЙ ----------
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    # Проверка, включён ли бот
    if not is_bot_enabled(context) and user_id not in admin_users:
        await update.message.reply_text("🔌 Бот временно отключён администратором.")
        return

    # Сначала проверяем, ожидаем ли мы ввод от админа
    if 'admin_action' in context.user_data:
        await handle_admin_input(update, context)
        return

    if is_banned(user_id):
        await update.message.reply_text("❌ Вы забанены.")
        return

    text = update.message.text.strip()
    if not text:
        return
    lower_text = text.lower()
    parts = lower_text.split()
    if not parts:
        return
    cmd = parts[0]

    # Проверяем, является ли команда допустимой
    if cmd not in ALL_COMMANDS:
        # Игнорируем сообщения, не являющиеся командами
        return

    # Отмена игры
    if cmd == "отмена":
        await cancel_game(update, context, "Игра отменена")
        return

    # Если есть активная игра, обрабатываем только отмену и историю (уже выше)
    if context.user_data.get('current_game'):
        # Счётчик сообщений для защиты от флуда
        msg_count = context.user_data.get('game_msg_count', 0) + 1
        context.user_data['game_msg_count'] = msg_count
        # Если превышено количество сообщений и не сделано ни одного хода
        if msg_count > 3:
            game = context.user_data.get('current_game')
            force_return = False
            if game == 'mines':
                if context.user_data['mines']['step'] == 0:
                    force_return = True
            elif game == 'tower':
                if context.user_data['tower']['floor'] == 0:
                    force_return = True
            elif game == 'pyramid':
                if context.user_data['pyramid']['floor'] == 0:
                    force_return = True
            # Для 21 не возвращаем, так как уже разданы карты
            if force_return:
                await cancel_game(update, context, "Превышено количество сообщений во время игры", force_return=True)
            else:
                # Просто игнорируем сообщение
                return
        # Если игра активна, не обрабатываем другие команды (кроме отмены)
        return

    # Обработка "вб" / "все"
    if cmd in ("вб", "все"):
        rest = text[len(cmd):].strip()
        if not rest:
            await update.message.reply_text("❌ Укажите игру и параметры. Например: вб футбол гол")
            return
        balance = get_balance(user_id)
        if balance <= 0:
            await update.message.reply_text("❌ У вас нет средств для ставки.")
            return
        rest_parts = rest.split()
        if len(rest_parts) < 2:
            await update.message.reply_text("❌ Недостаточно параметров. Например: вб футбол гол")
            return
        game_cmd = rest_parts[0]
        params = rest_parts[1:]
        new_parts = [game_cmd, str(balance)] + params
        new_lower_text = ' '.join(new_parts)
        if context.user_data.get('processing_vb'):
            return
        context.user_data['processing_vb'] = True
        try:
            # Повторно вызываем обработку, но с подменой
            await handle_game_command(update, context, game_cmd, balance, params)
        finally:
            context.user_data.pop('processing_vb', None)
        return

    # Разделяем команды на неигровые и игровые
    if cmd in NON_GAME_COMMANDS:
        await process_non_game(update, context, cmd)
    elif cmd in GAME_COMMANDS:
        # Для игровых команд ожидаем сумму
        if len(parts) < 2:
            await update.message.reply_text("❌ Укажите сумму ставки.")
            return
        try:
            bet = parse_amount(parts[1])
        except ValueError:
            await update.message.reply_text("❌ Неверная сумма. Используйте число, 100к или 5кк.")
            return
        rest_args = parts[2:] if len(parts) > 2 else []
        await process_game(update, context, cmd, bet, rest_args)
    else:
        # Неизвестная команда (не должно достигаться)
        pass

async def process_game(update: Update, context: ContextTypes.DEFAULT_TYPE, cmd: str, bet: int, args: List[str]):
    """Обрабатывает игровые команды с суммой."""
    try:
        if cmd == "футбол":
            if not args:
                await update.message.reply_text("❌ Укажите: гол или мимо")
                return
            choice = args[0].lower()
            if choice not in ("гол", "мимо"):
                await update.message.reply_text("❌ Выбор должен быть 'гол' или 'мимо'.")
                return
            await football(update, context, bet, choice)
        elif cmd in ("баскетбол", "бс"):
            if not args:
                await update.message.reply_text("❌ Укажите: гол или мимо")
                return
            choice = args[0].lower()
            if choice not in ("гол", "мимо"):
                await update.message.reply_text("❌ Выбор должен быть 'гол' или 'мимо'.")
                return
            await basketball(update, context, bet, choice)
        elif cmd == "рулетка":
            if not args:
                await update.message.reply_text("❌ Укажите тип ставки (число, цвет, чет/нечет, диапазон)")
                return
            bet_type = ' '.join(args)
            await roulette_bet(update, context, bet, bet_type)
        elif cmd == "кубик":
            if not args:
                await update.message.reply_text("❌ Укажите: меньше 3, больше 3, чёт, нечёт, равно 3")
                return
            bet_type = ' '.join(args)
            if bet_type not in ("меньше 3", "больше 3", "чёт", "нечёт", "равно 3"):
                await update.message.reply_text("❌ Выбор: меньше 3, больше 3, чёт, нечёт, равно 3")
                return
            await dice_game(update, context, bet, bet_type)
        elif cmd == "21":
            await blackjack_start(update, context, bet)
        elif cmd == "слоты":
            await slots(update, context, bet)
        elif cmd == "башня":
            await tower_start(update, context, bet)
        elif cmd == "фишки":
            if not args:
                await update.message.reply_text("❌ Укажите: черное или белое")
                return
            color = args[0].lower()
            if color not in ("черное", "белое"):
                await update.message.reply_text("❌ Цвет: черное или белое.")
                return
            await chips(update, context, bet, color)
        elif cmd == "пирамида":
            await pyramid_start(update, context, bet)
        elif cmd == "кубы":
            await cubes(update, context, bet)
        elif cmd == "мины":
            await mines_start(update, context, bet)
        elif cmd == "дартс":
            if not args:
                await update.message.reply_text("❌ Укажите: красное или белое")
                return
            color = args[0].lower()
            if color not in ("красное", "белое"):
                await update.message.reply_text("❌ Цвет: красное или белое.")
                return
            await darts(update, context, bet, color)
        elif cmd in ("русская рулетка", "рр"):
            await russian_roulette(update, context, bet)
        else:
            await update.message.reply_text("❌ Неизвестная команда.")
    except Exception as e:
        logger.exception("Ошибка в игре")
        await update.message.reply_text(f"❌ Произошла ошибка: {e}")

async def process_non_game(update: Update, context: ContextTypes.DEFAULT_TYPE, cmd: str):
    """Обрабатывает команды без суммы."""
    if cmd == "работа":
        await work(update, context)
    elif cmd == "бонус":
        await hourly_bonus(update, context)
    elif cmd == "ежедневныйбонус":
        await daily_bonus(update, context)
    elif cmd in ("профиль", "профиль"):
        await profile(update, context)
    elif cmd in ("б", "баланс"):
        await balance_command(update, context)
    elif cmd == "дать":
        await give(update, context)
    elif cmd == "помощь":
        await help_command(update, context)
    elif cmd == "промо":
        await activate_promo(update, context)
    elif cmd == "такси":
        await taxi(update, context)
    elif cmd == "автосалон":
        await car_shop(update, context)
    elif cmd == "моя" and len(update.message.text.split()) > 1 and update.message.text.split()[1] == "машина":
        await my_car(update, context)
    elif cmd == "моямашина":
        await my_car(update, context)
    elif cmd == "топ":
        await top(update, context)
    elif cmd in ("реф", "реферальнаясистема"):
        await referrals(update, context)
    elif cmd == "го":
        await roulette_spin(update, context)
    elif cmd == "ставки":
        await roulette_bets(update, context)
    elif cmd == "история":
        await history(update, context)
    elif cmd == "конкурс":
        await contest(update, context)
    elif cmd == "сотрудничество":
        await cooperation(update, context)
    elif cmd == "крестики":
        await xo_start(update, context)
    else:
        # Игнорируем неизвестные команды
        pass

# ---------- ЗАПУСК ----------
def main():
    init_db()
    app = Application.builder().token(TOKEN).build()

    # Команды со слешем
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("Admin", admin_panel))
    app.add_handler(CommandHandler("balance", balance_command))

    # Callback-обработчики для игр
    app.add_handler(CallbackQueryHandler(mines_callback, pattern="^mine_"))
    app.add_handler(CallbackQueryHandler(tower_callback, pattern="^tower_"))
    app.add_handler(CallbackQueryHandler(pyramid_callback, pattern="^(pyramid_|pyramid_take)"))
    app.add_handler(CallbackQueryHandler(blackjack_callback, pattern="^bj_"))
    app.add_handler(CallbackQueryHandler(car_shop_callback, pattern="^(buy_car_|rent_car_)"))
    app.add_handler(CallbackQueryHandler(admin_callback, pattern="^admin_"))
    app.add_handler(CallbackQueryHandler(continue_game_callback, pattern="^continue_game$"))
    # Кнопки бонусов под балансом
    app.add_handler(CallbackQueryHandler(bonus_hourly_callback, pattern="^bonus_hourly$"))
    app.add_handler(CallbackQueryHandler(bonus_daily_callback, pattern="^bonus_daily$"))
    # Кнопка конкурса
    app.add_handler(CallbackQueryHandler(contest_button_callback, pattern="^contest_button$"))
    # Крестики-нолики
    app.add_handler(CallbackQueryHandler(xo_callback, pattern="^xo_"))

    # Основной обработчик текстовых сообщений (игры, экономика)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    app.run_polling()

if __name__ == "__main__":
    main()