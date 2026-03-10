import csv
import json
import base64
import logging
import os
import queue
import re
import threading
import time
from datetime import datetime
from dotenv import load_dotenv
from flask import Flask, request, jsonify
from flask import send_from_directory
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

app = Flask(__name__)
app.url_map.strict_slashes = False
LOG_DIR = "logs"
os.makedirs(LOG_DIR, exist_ok=True)  # Ensure logs directory exists

# Load environment variables
# .env is in the same directory as app.py inside the container/app directory
env_path = os.path.join(os.path.dirname(__file__), '.env')
load_dotenv(env_path)

# Configuration
TG_BOT_TOKEN = os.getenv('TG_BOT_TOKEN')
ADMIN_CHAT_ID = int(os.getenv('ADMIN_CHAT_ID', '0'))
RECEIVER_IDS_STR = os.getenv('RECEIVER_CHAT_IDS', '')

# Validate required config
if not TG_BOT_TOKEN or not ADMIN_CHAT_ID:
    raise ValueError("TG_BOT_TOKEN and ADMIN_CHAT_ID must be set in .env")

# Parse receiver chat IDs
RECEIVER_CHAT_IDS = []
if RECEIVER_IDS_STR:
    try:
        RECEIVER_CHAT_IDS = [int(cid.strip()) for cid in RECEIVER_IDS_STR.split(',') if cid.strip()]
    except ValueError:
        raise ValueError("RECEIVER_CHAT_IDS must be comma-separated integers")

# Thread-safe message queue for Telegram
message_queue = queue.Queue()

# Total webhooks counter (thread-safe)
total_webhooks = 0
webhooks_lock = threading.Lock()

# Bot start time for uptime calculation
start_time = datetime.now()

# Logging configuration for python-telegram-bot
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Combined authorized set: admin + receivers
AUTHORIZED_CHAT_IDS = {ADMIN_CHAT_ID} | set(RECEIVER_CHAT_IDS)

# --- Telegram Bot ---

def send_queued_messages():
    """Consume message_queue and send to authorized receivers."""
    from telegram import Bot
    bot = Bot(token=TG_BOT_TOKEN)

    while True:
        try:
            message = message_queue.get()
            logger.info(f"Processing queued message: {message[:80]}...")
            # Determine recipients
            recipients = RECEIVER_CHAT_IDS if RECEIVER_CHAT_IDS else [ADMIN_CHAT_ID]
            logger.debug(f"Sending to recipients: {recipients}")
            for chat_id in recipients:
                try:
                    bot.send_message(chat_id=chat_id, text=message)
                    logger.info(f"✓ Sent to chat_id {chat_id}")
                except Exception as e:
                    logger.error(f"Failed to send to {chat_id}: {e}")
            message_queue.task_done()
        except Exception as e:
            logger.error(f"Error in send_queued_messages: {e}")
            time.sleep(5)  # backoff on error

def authorized_only(handler):
    """Decorator to restrict command to authorized chat IDs."""
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        chat_id = update.effective_chat.id
        if chat_id not in AUTHORIZED_CHAT_IDS:
            logger.warning(f"Unauthorized access attempt from chat_id {chat_id}")
            return
        return await handler(update, context, *args, **kwargs)
    return wrapper

@authorized_only
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🧾 Webhook Debugger Bot is running.\n"
        "Use /help to see commands."
    )

@authorized_only
async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = """Available commands:
/start - Start the bot
/status - Show bot status and stats
/logs - Download the log file
/clear - Clear log file (admin only)
/adduser <chat_id> - Add receiver (admin only)
/removeuser <chat_id> - Remove receiver (admin only)
/help - Show this help"""
    await update.message.reply_text(help_text)

@authorized_only
async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Uptime
    uptime_seconds = (datetime.now() - start_time).total_seconds()
    hours = int(uptime_seconds // 3600)
    minutes = int((uptime_seconds % 3600) // 60)
    seconds = int(uptime_seconds % 60)

    # Log file size
    log_path = os.path.join(os.path.dirname(__file__), 'logs', 'custom.log')
    log_size_mb = 0
    if os.path.exists(log_path):
        log_size_bytes = os.path.getsize(log_path)
        log_size_mb = log_size_bytes / (1024 * 1024)

    status = (
        f"🟢 Bot is running\n"
        f"Uptime: {hours}h {minutes}m {seconds}s\n"
        f"Total webhooks received: {total_webhooks}\n"
        f"Log file size: {log_size_mb:.2f} MB"
    )
    if log_size_mb > 10:
        status += "\n⚠ Log exceeding 10MB - run /clear"

    await update.message.reply_text(status)

@authorized_only
async def logs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    log_path = os.path.join(os.path.dirname(__file__), 'logs', 'custom.log')
    if not os.path.exists(log_path):
        await update.message.reply_text("No log file found.")
        return

    log_size_mb = os.path.getsize(log_path) / (1024 * 1024)

    # If log > 50MB, compress
    if log_size_mb > 50:
        import zipfile
        zip_path = log_path + '.zip'
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.write(log_path, arcname='custom.log')
        send_file = zip_path
        filename = 'custom.log.zip'
    else:
        send_file = log_path
        filename = 'custom.log'

    try:
        await context.bot.send_document(
            chat_id=update.effective_chat.id,
            document=open(send_file, 'rb'),
            filename=filename
        )
    except Exception as e:
        await update.message.reply_text(f"Failed to send log file: {e}")

@authorized_only
async def clear_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.id != ADMIN_CHAT_ID:
        await update.message.reply_text("❌ Only admin can clear logs.")
        return

    log_path = os.path.join(os.path.dirname(__file__), 'logs', 'custom.log')
    try:
        with open(log_path, 'w') as f:
            f.truncate(0)
        with webhooks_lock:
            global total_webhooks
            total_webhooks = 0
        await update.message.reply_text("✅ Log cleared and counter reset.")
    except Exception as e:
        await update.message.reply_text(f"Failed to clear log: {e}")

@authorized_only
async def adduser_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.id != ADMIN_CHAT_ID:
        await update.message.reply_text("❌ Only admin can add users.")
        return

    if not context.args or len(context.args) != 1:
        await update.message.reply_text("Usage: /adduser <chat_id>")
        return

    try:
        new_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("chat_id must be an integer.")
        return

    if new_id in AUTHORIZED_CHAT_IDS:
        await update.message.reply_text(f"User {new_id} is already authorized.")
        return

    RECEIVER_CHAT_IDS.append(new_id)
    AUTHORIZED_CHAT_IDS.add(new_id)
    await update.message.reply_text(f"✅ Added receiver {new_id}. Remember to update .env for persistence.")

@authorized_only
async def removeuser_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.id != ADMIN_CHAT_ID:
        await update.message.reply_text("❌ Only admin can remove users.")
        return

    if not context.args or len(context.args) != 1:
        await update.message.reply_text("Usage: /removeuser <chat_id>")
        return

    try:
        rm_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("chat_id must be an integer.")
        return

    if rm_id == ADMIN_CHAT_ID:
        await update.message.reply_text("❌ Cannot remove admin.")
        return

    if rm_id in RECEIVER_CHAT_IDS:
        RECEIVER_CHAT_IDS.remove(rm_id)
        AUTHORIZED_CHAT_IDS.discard(rm_id)
        await update.message.reply_text(f"✅ Removed receiver {rm_id}.")
    else:
        await update.message.reply_text(f"User {rm_id} not found in receiver list.")

def run_telegram_bot():
    """Run the Telegram bot polling in background with its own asyncio event loop."""
    import asyncio

    # Create a new event loop for this thread
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    # Build application
    application = Application.builder().token(TG_BOT_TOKEN).build()

    # Register command handlers
    application.add_handler(CommandHandler("start", start_cmd))
    application.add_handler(CommandHandler("status", status_cmd))
    application.add_handler(CommandHandler("logs", logs_cmd))
    application.add_handler(CommandHandler("clear", clear_cmd))
    application.add_handler(CommandHandler("adduser", adduser_cmd))
    application.add_handler(CommandHandler("removeuser", removeuser_cmd))
    application.add_handler(CommandHandler("help", help_cmd))

    # Start consumer thread for message queue
    consumer_thread = threading.Thread(target=send_queued_messages, daemon=True)
    consumer_thread.start()

    logger.info("Telegram bot starting polling...")
    try:
        loop.run_until_complete(application.run_polling(allowed_updates=Update.ALL_TYPES))
    except Exception as e:
        logger.error(f"Telegram bot polling crashed: {e}")
    finally:
        loop.close()

# --- Utility: Sanitize any string value for safe logging ---
def sanitize_value(value):
    if isinstance(value, str):
        # Replace control characters, limit length if needed
        value = re.sub(r'[\x00-\x1f\x7f]', '', value)
        return value.replace('\r', '\\r').replace('\n', '\\n')
    return value

# --- Sanitize dict recursively ---
def sanitize_dict(data):
    if isinstance(data, dict):
        return {k: sanitize_dict(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [sanitize_dict(item) for item in data]
    else:
        return sanitize_value(data)

# --- File logger ---
def log_to_file(filename, data):
    full_path = os.path.join(LOG_DIR, filename)
    with open(full_path, "a") as f:
        f.write(f"[{datetime.now().isoformat()}]\n")
        f.write(json.dumps(sanitize_dict(data), indent=2, ensure_ascii=False))
        f.write("\n\n")


def format_webhook_message(method, ip, path, content_type, body, subpath=''):
    """Format webhook data into plain text message for Telegram."""
    # Ensure body is string and trim to 255 chars
    body_str = str(body) if body is not None else ''
    body_preview = body_str[:255]

    # Add truncation warning if needed
    if len(body_str) > 255:
        body_preview += "\n⚠ Full message in logs."

    # Build full path
    full_path = f"{path}{subpath}" if subpath else path

    return f"Received {method} from {ip} | Path: {full_path} | Type: {content_type}\nBody: {body_preview}"


# --- Routes ---
@app.route('/')
def index():
    return '''
    <html>
    <head><title>Webhook Logger</title></head>
    <body>
        <h1>🧾 Webhook Logger Mini Server</h1>
        <p>This mini Flask server logs all incoming webhook requests.</p>
        <ul>
            <li><strong><code>/webhook/custom</code></strong> – accepts anonymous webhook calls.</li>
            </ul>
        <p>👉 You can <a href="/logs">view logs here</a>.</p>
    </body>
    </html>
    '''

@app.route('/logs')
def list_logs():
     files = [f for f in os.listdir(LOG_DIR) if os.path.isfile(os.path.join(LOG_DIR, f))]
     links = '\n'.join([f'<li><a href="/logs/{f}" target="_blank">{f}</a></li>' for f in sorted(files)])
     return f'''
     <html>
     <head><title>Webhook Logs</title></head>
     <body>
         <h1>📁 Webhook Logs</h1>
         <p>Click on a log file to view its contents:</p>
         <ul>{links}</ul>
         <p><a href="/">← Back to Index</a></p>
     </body>
     </html>
     '''

@app.route('/logs/<path:filename>')
def view_log_file(filename):
    full_path = os.path.join(LOG_DIR, filename)
    if not os.path.isfile(full_path):
        return "Log file not found", 404

    with open(full_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # Escape HTML chars for safe display
    escaped = (
        content
        .replace('&', '&amp;')
        .replace('<', '&lt;')
        .replace('>', '&gt;')
    )

    return f'''
    <html>
    <head>
        <title>{filename} - Log Viewer</title>
        <style>
            body {{ font-family: monospace; white-space: pre-wrap; background: #f9f9f9; padding: 1em; }}
            a {{ display: block; margin-bottom: 1em; }}
        </style>
    </head>
    <body>
        <a href="/logs">← Back to Logs List</a>
        <h2>{filename}</h2>
        <pre>{escaped}</pre>
    </body>
    </html>
    '''


@app.route('/webhook/custom', defaults={'subpath': ''}, methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH'])
@app.route('/webhook/custom/<path:subpath>', methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH'])
def custom_webhook_receiver(subpath):
    body_data = request.get_json(silent=True) or request.form.to_dict() or request.data.decode('utf-8')

    # Determine content type
    content_type = "raw"
    if request.is_json:
        content_type = "json"
    elif request.form:
        content_type = "form"

    log_data = {
        "method": request.method,
        "ip": request.remote_addr,
        "query_string": request.args.to_dict(),
        "headers": dict(request.headers),
        "body": body_data,
        "path_tail": f"/{subpath}" if subpath else ""
    }

    print("=== CUSTOM WEBHOOK RECEIVED ===")
    log_to_file("custom.log", log_data)

    # Format and queue message for Telegram
    message = format_webhook_message(
        method=request.method,
        ip=request.remote_addr,
        path=request.path,
        content_type=content_type,
        body=body_data,
        subpath=''  # request.path already includes full path
    )
    message_queue.put(message)

    # Increment total counter
    with webhooks_lock:
        global total_webhooks
        total_webhooks += 1

    return jsonify({"status": "received", "data": sanitize_dict(log_data)}), 200

# --- Start server ---
if __name__ == '__main__':
    app.config['MAX_CONTENT_LENGTH'] = 2 * 1024 * 1024

    # Start Telegram bot in background thread
    bot_thread = threading.Thread(target=run_telegram_bot, daemon=True)
    bot_thread.start()
    print("🚀 Starting Flask webhook server on http://0.0.0.0:5000")
    print("🤖 Telegram bot running in background thread")

    try:
        app.run(host='0.0.0.0', port=5000)
    except KeyboardInterrupt:
        print("\n🛑 Shutting down gracefully...")
