# Mail Assistant Bot

A Telegram bot that reads your iCloud email and learns what to keep or delete.

## Setup on Railway

### Environment Variables (set these in Railway dashboard)
| Variable | Value |
|---|---|
| `TELEGRAM_TOKEN` | Your bot token from @BotFather |
| `ICLOUD_EMAIL` | peytonmalley@icloud.com |
| `ICLOUD_PASS` | Your app-specific password |

## Commands
- `/start` or `/help` — Introduction
- `/scan` — Scan inbox and start reviewing emails
- `/stats` — See what the bot has learned
- `/auto` — Check progress toward auto-mode

## How It Works
1. Bot scans your iCloud inbox via IMAP
2. Shows you emails one at a time with a suggestion (Keep/Delete)
3. You tap a button — bot learns from your choice
4. After 100 decisions, bot handles obvious emails automatically
5. Only asks you when it's genuinely uncertain

## Enabling iCloud IMAP
1. Go to icloud.com → Settings → Mail
2. Make sure IMAP access is enabled
