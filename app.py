import os  # تم تصحيح الحرف الأول
import logging
import threading
import io
import json
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, MessageHandler, filters, CallbackQueryHandler, ContextTypes, CommandHandler
from pymongo import MongoClient
from bson import json_util
import dns.resolver

# --- 1. إعداد التوكن ---
# ضع التوكن الخاص بك بين العلامات "" أدناه
TOKEN = "8462466366:AAGJVsKnVjClxORueYp00q2wJxHvKYhUgpM" 

# --- 2. حل مشكلة الاتصال (DNS Fix) ---
try:
    dns.resolver.default_resolver = dns.resolver.Resolver(configure=False)
    dns.resolver.default_resolver.nameservers = ['8.8.8.8', '1.1.1.1']
except Exception as e:
    print(f"DNS Setup Warning: {e}")

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)

# --- 3. خادم ويب بسيط ---
app = Flask(__name__)
@app.route('/')
def home(): return "البوت يعمل الآن! 🚀"

def run_flask():
    app.run(host="0.0.0.0", port=7860)

def format_size(size_bytes):
    if size_bytes == 0: return "0 B"
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size_bytes < 1024: return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.2f} GB"

# --- 4. أوامر ومعالجة الرسائل ---

# أمر /start للتأكد من استجابة البوت
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("✅ أهلاً بك! البوت متصل ومستعد.\nأرسل لي رابط MongoDB (بداية بـ mongodb+srv://) للبدء.")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    
    if text.startswith("mongodb"):
        context.user_data['uri'] = text
        status_msg = await update.message.reply_text("🔍 جاري فحص الرابط والاتصال...")
        
        try:
            client = MongoClient(text, serverSelectionTimeoutMS=5000)
            db_info = client.admin.command('listDatabases')
            databases = db_info.get('databases', [])
            
            keyboard = []
            for db in databases:
                name = db['name']
                size = format_size(db['sizeOnDisk'])
                keyboard.append([InlineKeyboardButton(f"🗄 {name} ({size})", callback_data=f"db_{name}")])
            
            if not keyboard:
                await status_msg.edit_text("❌ لم يتم العثور على قواعد بيانات متاحة.")
                return

            await status_msg.edit_text(
                "✅ **تم الاتصال بنجاح!**\nاختر قاعدة البيانات:",
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
        except Exception as e:
            await status_msg.edit_text(f"❌ فشل الاتصال. تأكد من صحة الرابط.\n`Error: {str(e)[:100]}`", parse_mode='Markdown')

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    uri = context.user_data.get('uri')

    if not uri:
        await query.edit_message_text("❌ انتهت الجلسة، يرجى إرسال الرابط مرة أخرى.")
        return

    if data.startswith("db_"):
        db_name = data[3:]
        keyboard = [
            [
                InlineKeyboardButton("📥 تحميل (JSON)", callback_data=f"dl_{db_name}"),
                InlineKeyboardButton("📂 فتح المجموعات", callback_data=f"op_{db_name}")
            ],
            [InlineKeyboardButton("🔙 العودة للقائمة", callback_data="back_to_main")]
        ]
        await query.edit_message_text(f"💎 القاعدة: **{db_name}**", 
                                  reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

    elif data.startswith("op_"):
        db_name = data[3:]
        try:
            client = MongoClient(uri)
            collections = client[db_name].list_collection_names()
            keyboard = [[InlineKeyboardButton(f"📄 {col}", callback_data=f"view_{db_name}_{col}")] for col in collections]
            keyboard.append([InlineKeyboardButton("🔙 رجوع", callback_data=f"db_{db_name}")])
            await query.edit_message_text(f"📂 مجموعات **{db_name}**:", 
                                      reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
        except Exception as e:
            await query.edit_message_text(f"❌ خطأ: {e}")

    elif data.startswith("dl_") or data.startswith("view_"):
        is_full_db = data.startswith("dl_")
        target = data[3:] if is_full_db else data.split('_')[2]
        db_name = data[3:] if is_full_db else data.split('_')[1]

        await query.edit_message_text(f"⏳ جاري التحميل: **{target}**...")
        
        try:
            client = MongoClient(uri)
            db = client[db_name]
            col_to_export = db.list_collection_names()[0] if is_full_db else target
            data_list = list(db[col_to_export].find({}).limit(5000))
            
            json_data = json_util.dumps(data_list, indent=2)
            file_stream = io.BytesIO(json_data.encode())
            file_stream.name = f"{target}.json"

            await context.bot.send_document(chat_id=query.message.chat_id, document=file_stream)
        except Exception as e:
            await query.edit_message_text(f"❌ فشل: {e}")

# --- 5. تشغيل البوت ---
def main():
    # محاولة جلب التوكن من الإعدادات، وإذا لم يوجد نستخدم التوكن المكتوب يدوياً في الأعلى
    final_token = os.environ.get("BOT_TOKEN") or TOKEN

    if not final_token or final_token == "ضـع_تـوك_بـوتـك_هـنـا":
        print("خطأ: يجب عليك وضع التوكن الخاص بك!")
        return

    threading.Thread(target=run_flask, daemon=True).start()

    application = Application.builder().token(final_token).build()
    
    # إضافة الأوامر
    application.add_handler(CommandHandler("start", start))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    application.add_handler(CallbackQueryHandler(button_callback))

    print("--- البوت بدأ العمل الآن ---")
    application.run_polling(drop_pending_updates=True)

if __name__ == '__main__':
    main()
