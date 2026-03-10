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
env_path = os.path.join(os.path.dirname(__file__), '..', '.env')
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
            # Determine recipients
            recipients = RECEIVER_CHAT_IDS if RECEIVER_CHAT_IDS else [ADMIN_CHAT_ID]
            for chat_id in recipients:
                try:
                    bot.send_message(chat_id=chat_id, text=message)
                except Exception as e:
                    logger.error(f"Failed to send Telegram message to {chat_id}: {e}")
            message_queue.task_done()
        except Exception as e:
            logger.error(f"Error in send_queued_messages: {e}")
            time.sleep(5)  # backoff on error

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Welcome! Use /help to see commands.")

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pass

async def logs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pass

async def clear_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pass

async def adduser_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pass

async def removeuser_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pass

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pass

def run_telegram_bot():
    """Run the Telegram bot polling in background."""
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

    # Start polling
    logger.info("Telegram bot started polling")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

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
    app.config['MAX_CONTENT_LENGTH'] = 2 * 1024 * 1024  # Optional: Limit to 2MB
    app.run(host='0.0.0.0', port=5000)
