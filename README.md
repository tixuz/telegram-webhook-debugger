# gotwebhookbot

A Telegram bot for debugging webhooks. Run locally, receive webhook notifications directly in Telegram.

## Features

- Receives webhooks at `http://localhost:5000/webhook/custom` (direct) or `http://localhost:8500/webhook/custom` (Docker)
- Forwards notifications to authorized Telegram users
- Logs full payloads to `logs/custom.log`
- Admin commands to manage receivers and logs

## Setup

### Prerequisites

- Python 3.8+
- Telegram account
- Bot token from [@BotFather](https://t.me/botfather)
- Your Telegram user ID (use @userinfobot)

### Configuration

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```

2. Edit `.env` with your values:
   ```bash
   TG_BOT_TOKEN=1234567890:ABCdef...
   ADMIN_CHAT_ID=987654321
   RECEIVER_CHAT_IDS=111111,222222  # optional; leave empty for admin-only
   ```

3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

### Running

**Direct (development):**
```bash
cd app
python app.py
```

**With Docker:**
```bash
docker-compose up -d
```

The Flask webhook receiver will be available at `http://localhost:8500` (Docker maps container port 5000 to host port 8500).

Send a test webhook:
```bash
curl -X POST http://localhost:8500/webhook/custom \
  -H "Content-Type: application/json" \
  -d '{"test": "hello"}'
```

You should receive a Telegram message.

## Telegram Commands

| Command | Who Can Use | Description |
|---------|-------------|-------------|
| `/start` | Anyone authorized | Show welcome message |
| `/status` | Receivers/Admin | Show uptime, total webhooks, log size |
| `/logs` | Receivers/Admin | Download `custom.log` (ZIP if >50MB) |
| `/clear` | Admin only | Clear log file and reset counter |
| `/adduser <chat_id>` | Admin only | Add receiver to list |
| `/removeuser <chat_id>` | Admin only | Remove receiver |
| `/help` | Anyone authorized | Show command list |

## Message Format

Telegram messages display a concise summary:

```
Received POST from 1.2.3.4 | Path: /custom | Type: json
Body: {"order_id": 12345, "amount": 99.99...}
⚠ Full message in logs.
```

Bodies are truncated to 255 characters; full data is always in `logs/custom.log`.

## File Structure

```
.
├── app/
│   ├── app.py              # Main application (Flask + Telegram bot)
│   └── logs/
│       └── custom.log      # Webhook log (JSON entries)
├── .env                    # Configuration (not in git)
├── .env.example            # Configuration template
├── requirements.txt
├── docker-compose.yml
├── README.md
└── LICENSE
```

## Notes

- The bot uses polling; no webhooks needed.
- Only users in `RECEIVER_CHAT_IDS` (or admin if that list is empty) receive notifications.
- Log files grow indefinitely; use `/clear` to manage size.
- For production use, add rate limiting, authentication, and log rotation.

## Docker Networking

### From Host (your PC)
- **Direct run:** webhook endpoint is `http://localhost:5000`
- **Docker run:** webhook endpoint is `http://localhost:8500` (port mapped from container's 5000)

### From Another Docker Container (Same Host)

If you have another Docker container that needs to send webhooks to this bot:

**Option 1: Use host network access**
- On Docker Desktop (Mac/Windows): use `host.docker.internal` as the hostname
- On Linux: use the host's actual IP address (e.g., `172.17.0.1` for the default bridge)

Example from another container:
```bash
curl -X POST http://host.docker.internal:8500/webhook/custom \
  -H "Content-Type: application/json" \
  -d '{"from": "other-container"}'
```

**Option 2: Share the same Docker network**
1. Create a custom network: `docker network create webhook-net`
2. Update `docker-compose.yml` to use it:
   ```yaml
   networks:
     - default:
       name: webhook-net
   ```
3. In your other container, connect to the same network and use the service name `flask-webhook` as hostname:
   ```bash
   curl -X POST http://flask-webhook:5000/webhook/custom ...
   ```

**Option 3: Use host networking (Docker run only)**
Run the bot container with `--network=host`, then it binds directly to the host's network and other containers can reach it via `localhost:5000`. Not recommended with docker-compose (use network_mode: "host").

## Thank You

This project was created with help from **Claude CLI** (Anthropic), powered by **StepFun's Step 3.5 Flash** model and **Openrouter.ai**.
