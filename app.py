import asyncio
import logging
import os
import sqlite3
import threading
import time
from flask import Flask, request as flask_request
import yt_dlp
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest

TOKEN = os.getenv("TOKEN", "8645266109:AAH5pXUxeUlM4HtqqRllSTOOIGFSivGj46o").strip().lstrip("bot").strip()
PROXY_URL = os.getenv("PROXY_URL", "").strip() or None
ADMIN_ID = int(os.getenv("ADMIN_ID", "5570615802"))
PORT = int(os.getenv("PORT", "7860"))
WEBHOOK_BASE_URL = (
    os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL") or ""
).strip().rstrip("/")
WEBHOOK_PATH = "/telegram/webhook"
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip() or None

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

DB_NAME = os.getenv("DB_NAME", "bot_database.db")
DB_LOCK = threading.Lock()

# ------------------ Flask Server (WSGI: app:app) ------------------
app = Flask(__name__)

_webhook_app = None
_webhook_loop = None
_webhook_init_lock = threading.Lock()


@app.route("/")
def home():
    return "Bot is running", 200


@app.route("/health")
def health():
    return {"status": "ok"}, 200


@app.route(WEBHOOK_PATH, methods=["POST"])
def telegram_webhook():
    if WEBHOOK_SECRET:
        header_secret = flask_request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if header_secret != WEBHOOK_SECRET:
            return {"ok": False, "error": "unauthorized"}, 403

    payload = flask_request.get_json(force=True, silent=True)
    if not payload:
        return {"ok": False}, 400

    bot_app = _ensure_webhook_initialized()
    if bot_app is None or _webhook_loop is None:
        return {"ok": False, "error": "bot not initialized"}, 503

    async def _process():
        update = Update.de_json(payload, bot_app.bot)
        await bot_app.process_update(update)

    future = asyncio.run_coroutine_threadsafe(_process(), _webhook_loop)
    try:
        future.result(timeout=30)
    except Exception:
        logger.exception("Webhook update processing failed")
        return {"ok": False}, 500

    return {"ok": True}, 200


# ------------------------------------------------------------

TRANS = {
    "en": {
        "welcome": (
            "❖ 𝐖𝐞𝐥𝐜𝐨𝐦𝐞 <b>{name}</b> ❖\n\n"
            "⚡︎ 𝐅𝐚𝐬𝐭𝐞𝐬𝐭 𝐌𝐞𝐝𝐢𝐚 𝐃𝐨𝐰𝐧𝐥𝐨𝐚𝐝𝐞𝐫 ⚡︎\n\n"
            "➢ 𝐒𝐮𝐩𝐩𝐨𝐫𝐭𝐬: 𝐘𝐨𝐮𝐓𝐮𝐛𝐞, 𝐓𝐢𝐤𝐓𝐨𝐤, 𝐈𝐆, 𝐅𝐁...\n"
            "➢ 𝐀𝐧𝐝 𝟏𝟎𝟎𝟎+ 𝐨𝐭𝐡𝐞𝐫 𝐬𝐢𝐭𝐞𝐬.\n"
            "➢ 𝐉𝐮𝐬𝐭 𝐬𝐞𝐧𝐝 𝐭𝐡𝐞 𝐔𝐑𝐋 𝐭𝐨 𝐬𝐭𝐚𝐫𝐭.\n\n"
            "❴ 𝐏𝐨𝐰𝐞𝐫𝐞𝐝 𝐛𝐲 𝐲𝐭-𝐝𝐥𝐩 ❵"
        ),
        "maintenance": "⚠︎ 𝐓𝐡𝐞 𝐁𝐨𝐭 𝐢𝐬 𝐮𝐧𝐝𝐞𝐫 𝐦𝐚𝐢𝐧𝐭𝐞𝐧𝐚𝐧𝐜𝐞 𝐧𝐨𝐰.",
        "process": "➢ 𝐏𝐫𝐨𝐜𝐞𝐬𝐬𝐢𝐧𝐠 𝐘𝐨𝐮𝐫 𝐑𝐞𝐪𝐮𝐞𝐬𝐭 ⚡︎...",
        "downloading": "⬇︎ 𝐃𝐨𝐰𝐧𝐥𝐨𝐚𝐝𝐢𝐧𝐠 𝐟𝐫𝐨𝐦 𝐒𝐞𝐫𝐯𝐞𝐫...",
        "uploading": "⬆︎ 𝐔𝐩𝐥𝐨𝐚𝐝𝐢𝐧𝐠 𝐭𝐨 𝐓𝐞𝐥𝐞𝐠𝐫𝐚𝐦...",
        "error_generic": "✕ 𝐄𝐫𝐫𝐨𝐫: {error}",
        "error_size": "✕ 𝐅𝐢𝐥𝐞 𝐢𝐬 𝐭𝐨𝐨 𝐥𝐚𝐫𝐠𝐞 𝐟𝐨𝐫 𝐓𝐞𝐥𝐞𝐠𝐫𝐚𝐦 (𝐋𝐢𝐦𝐢𝐭 𝟓𝟎𝐌𝐁).",
        "send_url": "⚠︎ 𝐏𝐥𝐞𝐚𝐬𝐞 𝐬𝐞𝐧𝐝 𝐚 𝐯𝐚𝐥𝐢𝐝 𝐔𝐑𝐋.",
        "caption": "❖ <b>{title}</b>\n\n➢ 𝐃𝐨𝐰𝐧𝐥𝐨𝐚𝐝𝐞𝐝 𝐛𝐲: @{bot_user}",
        "sites_btn": "⟡ 𝐒𝐮𝐩𝐩𝐨𝐫𝐭𝐞𝐝 𝐒𝐢𝐭𝐞𝐬 ⟡",
        "settings_btn": "⚙️ 𝐒𝐞𝐭𝐭𝐢𝐧𝐠𝐬",
        "sites_title": (
            "❖ <b>𝐒𝐮𝐩𝐩𝐨𝐫𝐭𝐞𝐝 𝐒𝐢𝐭𝐞𝐬 (𝟏𝟎𝟎𝟎+)</b> ❖\n\n"
            "➢ YouTube\n➢ Instagram\n➢ TikTok\n➢ Facebook\n➢ Twitter (X)\n"
            "➢ SoundCloud\n➢ Twitch\n➢ Pinterest\n➢ Vimeo\n➢ Dailymotion\n\n"
            "➕ 𝐀𝐧𝐝 𝐀𝐥𝐦𝐨𝐬𝐭 𝐀𝐧𝐲 𝐎𝐭𝐡𝐞𝐫 𝐒𝐢𝐭𝐞!"
        ),
        "back": "🔙 𝐁𝐚𝐜𝐤",
        "select_lang_msg": "❖ 𝐏𝐥𝐞𝐚𝐬𝐞 𝐒𝐞𝐥𝐞𝐜𝐭 𝐘𝐨𝐮𝐫 𝐋𝐚𝐧𝐠𝐮𝐚𝐠𝐞",
        "lang_set": "✅ 𝐋𝐚𝐧𝐠𝐮𝐚𝐠𝐞 𝐬𝐞𝐭 𝐭𝐨 𝐄𝐧𝐠𝐥𝐢𝐬𝐡",
    },
    "ar": {
        "welcome": (
            "❖ <b>أهلاً بك {name}</b> ❖\n\n"
            "⚡︎ <b>أقوى بوت تحميل ميديا</b> ⚡︎\n\n"
            "➢ يدعم: يوتيوب، تيك توك، انستا، فيسبوك...\n"
            "➢ وأكثر من 1000 موقع آخر.\n"
            "➢ فقط أرسل الرابط للبدء.\n\n"
            "❴ يعمل بقوة yt-dlp ❵"
        ),
        "maintenance": "⚠︎ البوت تحت الصيانة حالياً.",
        "process": "➢ جاري معالجة طلبك ⚡︎...",
        "downloading": "⬇︎ جاري التحميل بأعلى جودة...",
        "uploading": "⬆︎ جاري الرفع إلى تيليجرام...",
        "error_generic": "✕ حدث خطأ: {error}",
        "error_size": "✕ الملف كبير جداً (حد تيليجرام 50 ميجا).",
        "send_url": "⚠︎ الرجاء إرسال رابط صالح.",
        "caption": "❖ <b>{title}</b>\n\n➢ تم التحميل بواسطة: @{bot_user}",
        "sites_btn": "⟡ المواقع المدعومة ⟡",
        "settings_btn": "⚙️ الإعدادات",
        "sites_title": (
            "❖ <b>المواقع المدعومة (1000+)</b> ❖\n\n"
            "➢ يوتيوب (YouTube)\n➢ انستقرام (Instagram)\n➢ تيك توك (TikTok)\n"
            "➢ فيسبوك (Facebook)\n➢ تويتر (X)\n➢ ساوند كلاود (SoundCloud)\n"
            "➢ بينتيريست (Pinterest)\n➢ تويتش (Twitch)\n➢ فيميو (Vimeo)\n\n"
            "➕ وتقريباً أي موقع فيديو آخر!"
        ),
        "back": "🔙 رجوع",
        "select_lang_msg": "❖ اختر لغتك المفضلة\n❖ Select Language",
        "lang_set": "✅ تم تعيين اللغة العربية",
    },
}


def get_db_connection():
    conn = sqlite3.connect(DB_NAME, check_same_thread=False, timeout=30.0)
    return conn


def init_db():
    with DB_LOCK:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                date_joined TEXT,
                language TEXT
            )"""
        )
        try:
            cursor.execute("ALTER TABLE users ADD COLUMN language TEXT")
        except sqlite3.OperationalError:
            pass
        cursor.execute(
            """CREATE TABLE IF NOT EXISTS settings (
                id INTEGER PRIMARY KEY,
                maintenance_mode INTEGER DEFAULT 0,
                ban_list TEXT DEFAULT ''
            )"""
        )
        cursor.execute("SELECT count(*) FROM settings")
        if cursor.fetchone()[0] == 0:
            cursor.execute("INSERT INTO settings (id, maintenance_mode, ban_list) VALUES (1, 0, '')")
        conn.commit()
        conn.close()


def get_mandatory_buttons():
    return [
        [InlineKeyboardButton("𓄼𝗗𝗲𝘃𓄹", url="https://t.me/avetaar")],
        [InlineKeyboardButton("𓄼𝗦𝗼𝘂𝗿𝗰𝗲𓄹", url="https://t.me/+rawFtlErSFRlZjhk")],
    ]


def get_user_lang(user_id: int):
    with DB_LOCK:
        conn = get_db_connection()
        res = conn.execute("SELECT language FROM users WHERE user_id = ?", (user_id,)).fetchone()
        conn.close()
    return res[0] if res and res[0] else None


def get_ban_set(ban_list_str: str) -> set[str]:
    if not ban_list_str:
        return set()
    return {item.strip() for item in ban_list_str.split(",") if item.strip()}


def is_admin_awaiting_input(context: ContextTypes.DEFAULT_TYPE) -> bool:
    return bool(
        context.user_data.get("awaiting_broadcast")
        or context.user_data.get("awaiting_ban")
        or context.user_data.get("awaiting_unban")
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    with DB_LOCK:
        conn = get_db_connection()
        conn.execute(
            "INSERT OR IGNORE INTO users (user_id, username, date_joined) VALUES (?, ?, ?)",
            (user.id, user.username, time.strftime("%Y-%m-%d %H:%M:%S")),
        )
        conn.commit()
        settings = conn.execute("SELECT maintenance_mode, ban_list FROM settings WHERE id=1").fetchone()
        conn.close()

    if str(user.id) in get_ban_set(settings[1]):
        return

    lang = get_user_lang(user.id)
    if not lang:
        keyboard = [
            [
                InlineKeyboardButton("العربية 🇮🇶", callback_data="set_lang_ar"),
                InlineKeyboardButton("English 🇺🇸", callback_data="set_lang_en"),
            ]
        ] + get_mandatory_buttons()
        await update.message.reply_text(
            "❖ <b>Welcome</b> / <b>أهلاً بك</b>\n\n☟ Please Select Your Language ☟\n☟ اختر لغة البوت ☟",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    if settings[0] == 1 and user.id != ADMIN_ID:
        await update.message.reply_text(
            TRANS[lang]["maintenance"],
            reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
        )
        return
    await show_main_menu(update, context, lang)


async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, lang: str):
    user = update.effective_user
    text = TRANS[lang]["welcome"].format(name=user.first_name)
    buttons = [
        [InlineKeyboardButton(TRANS[lang]["sites_btn"], callback_data="sites_list")],
        [InlineKeyboardButton(TRANS[lang]["settings_btn"], callback_data="settings_menu")],
    ]
    if user.id == ADMIN_ID:
        buttons.insert(0, [InlineKeyboardButton("♛ 𝐀𝐝𝐦𝐢𝐧 𝐏𝐚𝐧𝐞𝐥 ♛", callback_data="admin_panel")])

    markup = InlineKeyboardMarkup(buttons + get_mandatory_buttons())
    if update.callback_query:
        await update.callback_query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
    else:
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=markup)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if user_id == ADMIN_ID and is_admin_awaiting_input(context):
        return

    text = (update.message.text or "").strip()
    with DB_LOCK:
        conn = get_db_connection()
        settings = conn.execute("SELECT maintenance_mode, ban_list FROM settings WHERE id=1").fetchone()
        conn.close()

    if str(user_id) in get_ban_set(settings[1]):
        return

    lang = get_user_lang(user_id) or "en"
    if settings[0] == 1 and user_id != ADMIN_ID:
        await update.message.reply_text(
            TRANS[lang]["maintenance"],
            reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
        )
        return

    if not text.startswith(("http://", "https://")):
        await update.message.reply_text(
            TRANS[lang]["send_url"],
            reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
        )
        return

    msg = await update.message.reply_text(
        TRANS[lang]["process"],
        reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
    )

    os.makedirs("downloads", exist_ok=True)
    out_template = f"downloads/{user_id}_{int(time.time())}.%(ext)s"

    ydl_opts = {
        "format": "best[ext=mp4]/best",
        "outtmpl": out_template,
        "quiet": True,
        "no_warnings": True,
        "max_filesize": 50 * 1024 * 1024,
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
    }

    filename = None
    try:
        await msg.edit_text(
            TRANS[lang]["downloading"],
            reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
        )

        loop = asyncio.get_running_loop()

        def _download():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(text, download=True)
                prepared = ydl.prepare_filename(info)
                return info, prepared

        info, filename = await loop.run_in_executor(None, _download)
        title = info.get("title", "Video")

        if not filename or not os.path.exists(filename):
            raise RuntimeError("Download failed")

        await msg.edit_text(
            TRANS[lang]["uploading"],
            reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
        )

        bot_username = context.bot.username or "bot"
        caption = TRANS[lang]["caption"].format(title=title, bot_user=bot_username)
        with open(filename, "rb") as video_file:
            await update.message.reply_video(
                video=video_file,
                caption=caption,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
            )

        await msg.delete()

    except yt_dlp.utils.DownloadError as e:
        if "File is larger than" in str(e):
            await msg.edit_text(
                TRANS[lang]["error_size"],
                reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
            )
        else:
            await msg.edit_text(
                TRANS[lang]["error_generic"].format(error="Link Not Supported or Private"),
                reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
            )
    except Exception as e:
        logger.exception("Download/upload error")
        await msg.edit_text(
            TRANS[lang]["error_generic"].format(error=str(e)),
            reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
        )
    finally:
        if filename and os.path.exists(filename):
            try:
                os.remove(filename)
            except OSError:
                pass


async def admin_panel_view(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query:
        if query.from_user.id != ADMIN_ID:
            await query.answer("⛔ Access Denied", show_alert=True)
            return
    elif update.effective_user.id != ADMIN_ID:
        return

    with DB_LOCK:
        conn = get_db_connection()
        total_users = conn.execute("SELECT count(*) FROM users").fetchone()[0]
        m_mode = conn.execute("SELECT maintenance_mode FROM settings WHERE id=1").fetchone()[0]
        conn.close()

    status = "🟢 𝐎𝐧𝐥𝐢𝐧𝐞" if m_mode == 0 else "🔴 𝐌𝐚𝐢𝐧𝐭𝐞𝐧𝐚𝐧𝐜𝐞"
    text = (
        f"♛ <b>𝐀𝐃𝐌𝐈𝐍 𝐏𝐀𝐍𝐄𝐋</b> ♛\n\n"
        f"👥 𝐓𝐨𝐭𝐚𝐥 𝐔𝐬𝐞𝐫𝐬: <code>{total_users}</code>\n"
        f"⚙️ 𝐁𝐨𝐭 𝐒𝐭𝐚𝐭𝐮𝐬: {status}\n"
        f"📡 𝐏𝐢𝐧𝐠: <code>{round(time.time() % 1, 3) * 100}ms</code>"
    )

    kb = [
        [
            InlineKeyboardButton("📢 𝐁𝐫𝐨𝐚𝐝𝐜𝐚𝐬𝐭", callback_data="broadcast"),
            InlineKeyboardButton("📊 𝐒𝐭𝐚𝐭𝐬", callback_data="stats"),
        ],
        [
            InlineKeyboardButton("🔒 𝐋𝐨𝐜𝐤 𝐁𝐨𝐭", callback_data="lock_bot"),
            InlineKeyboardButton("🔓 𝐔𝐧𝐥𝐨𝐜𝐤 𝐁𝐨𝐭", callback_data="unlock_bot"),
        ],
        [
            InlineKeyboardButton("🚫 𝐁𝐚𝐧 𝐔𝐬𝐞𝐫", callback_data="ban_user"),
            InlineKeyboardButton("✅ 𝐔𝐧𝐛𝐚𝐧 𝐔𝐬𝐞𝐫", callback_data="unban_user"),
        ],
        [InlineKeyboardButton("🔙 𝐁𝐚𝐜𝐤", callback_data="back_home")],
    ] + get_mandatory_buttons()

    if query:
        await query.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))
    else:
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    user_id = query.from_user.id
    lang = get_user_lang(user_id) or "en"

    if data == "admin_panel":
        await admin_panel_view(update, context)
        return

    if data.startswith("set_lang_"):
        new_lang = data.split("_")[2]
        with DB_LOCK:
            conn = get_db_connection()
            conn.execute("UPDATE users SET language = ? WHERE user_id = ?", (new_lang, user_id))
            conn.commit()
            conn.close()
        await query.answer(TRANS[new_lang]["lang_set"])
        await show_main_menu(update, context, new_lang)
        return

    if data == "back_home":
        await show_main_menu(update, context, lang)
        return

    if data == "settings_menu":
        kb = [
            [
                InlineKeyboardButton("العربية 🇮🇶", callback_data="set_lang_ar"),
                InlineKeyboardButton("English 🇺🇸", callback_data="set_lang_en"),
            ],
            [InlineKeyboardButton(TRANS[lang]["back"], callback_data="back_home")],
        ] + get_mandatory_buttons()
        await query.edit_message_text(
            f"⚙️ <b>{TRANS[lang]['settings_btn']}</b>\n\n{TRANS[lang]['select_lang_msg']}",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(kb),
        )
        return

    if data == "sites_list":
        kb = [[InlineKeyboardButton(TRANS[lang]["back"], callback_data="back_home")]] + get_mandatory_buttons()
        await query.edit_message_text(
            TRANS[lang]["sites_title"],
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(kb),
        )
        return

    if user_id != ADMIN_ID:
        await query.answer("⛔ Access Denied", show_alert=True)
        return

    with DB_LOCK:
        conn = get_db_connection()
        if data == "lock_bot":
            conn.execute("UPDATE settings SET maintenance_mode=1 WHERE id=1")
            conn.commit()
            conn.close()
            await query.answer("🔒 Bot Locked")
            await admin_panel_view(update, context)
            return
        if data == "unlock_bot":
            conn.execute("UPDATE settings SET maintenance_mode=0 WHERE id=1")
            conn.commit()
            conn.close()
            await query.answer("🔓 Bot Unlocked")
            await admin_panel_view(update, context)
            return
        conn.close()

    if data == "stats":
        await query.answer("Stats Updated")
        await admin_panel_view(update, context)
    elif data == "broadcast":
        context.user_data["awaiting_broadcast"] = True
        await query.message.reply_text(
            "➢ 𝐒𝐞𝐧𝐝 𝐭𝐡𝐞 𝐦𝐞𝐬𝐬𝐚𝐠𝐞 𝐭𝐨 𝐛𝐫𝐨𝐚𝐝𝐜𝐚𝐬𝐭 (𝐓𝐞𝐱𝐭/𝐏𝐡𝐨𝐭𝐨/𝐕𝐢𝐝𝐞𝐨):",
            reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
        )
    elif data == "ban_user":
        context.user_data["awaiting_ban"] = True
        await query.message.reply_text(
            "➢ 𝐒𝐞𝐧𝐝 𝐔𝐬𝐞𝐫 𝐈𝐃 𝐭𝐨 𝐁𝐚𝐧:",
            reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
        )
    elif data == "unban_user":
        context.user_data["awaiting_unban"] = True
        await query.message.reply_text(
            "➢ 𝐒𝐞𝐧𝐝 𝐔𝐬𝐞𝐫 𝐈𝐃 𝐭𝐨 𝐔𝐧𝐛𝐚𝐧:",
            reply_markup=InlineKeyboardMarkup(get_mandatory_buttons()),
        )


async def admin_input_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id != ADMIN_ID or not is_admin_awaiting_input(context):
        return
    kb = InlineKeyboardMarkup(get_mandatory_buttons())

    if context.user_data.get("awaiting_broadcast"):
        with DB_LOCK:
            conn = get_db_connection()
            users = conn.execute("SELECT user_id FROM users").fetchall()
            conn.close()
        success, failed = 0, 0
        msg = await update.message.reply_text("➢ 𝐒𝐭𝐚𝐫𝐭𝐢𝐧𝐠 𝐁𝐫𝐨𝐚𝐝𝐜𝐚𝐬𝐭...", reply_markup=kb)
        for (target_id,) in users:
            try:
                if update.message.photo:
                    await context.bot.send_photo(
                        target_id,
                        update.message.photo[-1].file_id,
                        caption=update.message.caption,
                        reply_markup=kb,
                    )
                elif update.message.video:
                    await context.bot.send_video(
                        target_id,
                        update.message.video.file_id,
                        caption=update.message.caption,
                        reply_markup=kb,
                    )
                else:
                    await context.bot.send_message(
                        target_id,
                        update.message.text,
                        reply_markup=kb,
                    )
                success += 1
                await asyncio.sleep(0.05)
            except Exception:
                failed += 1
        await msg.edit_text(
            f"✅ 𝐁𝐫𝐨𝐚𝐝𝐜𝐚𝐬𝐭 𝐂𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝\n\n🟢 𝐒𝐮𝐜𝐜𝐞𝐬𝐬: {success}\n🔴 𝐅𝐚𝐢𝐥𝐞𝐝: {failed}",
            reply_markup=kb,
        )
        context.user_data["awaiting_broadcast"] = False
        return

    text = (update.message.text or "").strip()
    with DB_LOCK:
        conn = get_db_connection()
        current_bans = conn.execute("SELECT ban_list FROM settings WHERE id=1").fetchone()[0]
        ban_set = get_ban_set(current_bans)

        if context.user_data.get("awaiting_ban"):
            if text.isdigit():
                ban_set.add(text)
                conn.execute("UPDATE settings SET ban_list=? WHERE id=1", (",".join(sorted(ban_set)),))
                conn.commit()
                await update.message.reply_text(f"🚫 𝐔𝐬𝐞𝐫 {text} 𝐁𝐚𝐧𝐧𝐞𝐝.", reply_markup=kb)
            context.user_data["awaiting_ban"] = False
        elif context.user_data.get("awaiting_unban"):
            if text.isdigit():
                if text in ban_set:
                    ban_set.remove(text)
                    conn.execute("UPDATE settings SET ban_list=? WHERE id=1", (",".join(sorted(ban_set)),))
                    conn.commit()
                    await update.message.reply_text(f"✅ 𝐔𝐬𝐞𝐫 {text} 𝐔𝐧𝐛𝐚𝐧𝐧𝐞𝐝.", reply_markup=kb)
                else:
                    await update.message.reply_text("⚠︎ 𝐔𝐬𝐞𝐫 𝐧𝐨𝐭 𝐢𝐧 𝐛𝐚𝐧 𝐥𝐢𝐬𝐭.", reply_markup=kb)
            context.user_data["awaiting_unban"] = False
        conn.close()


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Telegram update error: %s", context.error, exc_info=context.error)


def build_application():
    request = HTTPXRequest(
        connect_timeout=30.0,
        read_timeout=30.0,
        write_timeout=30.0,
        pool_timeout=30.0,
        proxy=PROXY_URL,
    )
    get_updates_request = HTTPXRequest(
        connect_timeout=30.0,
        read_timeout=60.0,
        write_timeout=30.0,
        pool_timeout=30.0,
        proxy=PROXY_URL,
    )

    application = (
        ApplicationBuilder()
        .token(TOKEN)
        .request(request)
        .get_updates_request(get_updates_request)
        .build()
    )
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("admin", admin_panel_view))
    application.add_handler(CallbackQueryHandler(button_handler))
    application.add_handler(
        MessageHandler(
            filters.User(ADMIN_ID) & (~filters.COMMAND) & (filters.TEXT | filters.PHOTO | filters.VIDEO),
            admin_input_handler,
        ),
        group=0,
    )
    application.add_handler(
        MessageHandler(filters.TEXT & (~filters.COMMAND), handle_message),
        group=1,
    )
    application.add_error_handler(error_handler)
    return application


def _run_webhook_loop(bot_app, loop, ready_event):
    asyncio.set_event_loop(loop)

    async def _setup():
        await bot_app.initialize()
        await bot_app.start()
        if WEBHOOK_BASE_URL:
            webhook_url = f"{WEBHOOK_BASE_URL}{WEBHOOK_PATH}"
            kwargs = {
                "url": webhook_url,
                "drop_pending_updates": True,
            }
            if WEBHOOK_SECRET:
                kwargs["secret_token"] = WEBHOOK_SECRET
            await bot_app.bot.set_webhook(**kwargs)
            logger.info("Webhook configured at %s", webhook_url)
        else:
            logger.warning("WEBHOOK_BASE_URL is empty; set RENDER_EXTERNAL_URL or WEBHOOK_URL for webhook mode.")

    loop.run_until_complete(_setup())
    ready_event.set()
    loop.run_forever()


def _ensure_webhook_initialized():
    global _webhook_app, _webhook_loop
    if _webhook_app is not None and _webhook_loop is not None:
        return _webhook_app

    with _webhook_init_lock:
        if _webhook_app is not None and _webhook_loop is not None:
            return _webhook_app
        if not TOKEN:
            logger.error("TOKEN environment variable is missing!")
            return None

        init_db()
        bot_app = build_application()
        loop = asyncio.new_event_loop()
        ready_event = threading.Event()
        worker = threading.Thread(
            target=_run_webhook_loop,
            args=(bot_app, loop, ready_event),
            daemon=True,
        )
        worker.start()
        ready_event.wait(timeout=20)
        _webhook_app = bot_app
        _webhook_loop = loop
        return _webhook_app


def run_flask():
    app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)


if __name__ != "__main__" and os.getenv("BOT_MODE", "auto") != "polling":
    # Gunicorn / WSGI entry: initialize webhook in background so /telegram/webhook receives updates.
    _ensure_webhook_initialized()

if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("TOKEN environment variable is missing!")

    init_db()

    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()
    logger.info("Flask server started on port %s", PORT)

    application = build_application()
    logger.info("Bot is running with yt-dlp (polling)...")
    application.run_polling(drop_pending_updates=True, bootstrap_retries=5)
