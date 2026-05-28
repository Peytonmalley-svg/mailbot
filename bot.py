import os
import imaplib
import email
import json
import re
import asyncio
import logging
from email.header import decode_header
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, ContextTypes
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
ICLOUD_EMAIL   = os.environ.get("ICLOUD_EMAIL", "")
ICLOUD_PASS    = os.environ.get("ICLOUD_PASS", "")
IMAP_HOST      = "imap.mail.me.com"
IMAP_PORT      = 993
DATA_FILE      = "preferences.json"
FOLDERS        = ["INBOX", "Junk", "Sent"]

KNOWN_KEEP = [
    r"bank", r"chase", r"wellsfargo", r"bankofamerica", r"citibank",
    r"paypal", r"venmo", r"cashapp", r"zelle", r"rent", r"lease",
    r"landlord", r"invoice", r"receipt", r"order confirm", r"purchase",
    r"irs", r"tax", r"government", r"doctor", r"hospital", r"insurance",
    r"university", r"school", r"college", r"financial aid", r"apple\.com",
]
KNOWN_DELETE = [
    r"unsubscribe", r"newsletter", r"weekly digest", r"daily deals",
    r"promo", r"sale ends", r"limited time", r"% off", r"no-reply@marketing",
]
KNOWN_SPAM = [
    r"lottery", r"you have won", r"claim your prize", r"wire transfer",
    r"bitcoin investment", r"free money",
]

def load_prefs():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE) as f:
            return json.load(f)
    return {
        "keep_senders": [], "delete_senders": [],
        "keep_keywords": [], "delete_keywords": [],
        "decisions": 0, "auto_threshold": 100,
        "pending": [],
        "stats": {"kept": 0, "deleted": 0, "uncertain": 0}
    }

def save_prefs(prefs):
    with open(DATA_FILE, "w") as f:
        json.dump(prefs, f, indent=2)

def decode_str(s):
    if not s: return ""
    parts = decode_header(s)
    result = ""
    for part, enc in parts:
        if isinstance(part, bytes):
            result += part.decode(enc or "utf-8", errors="replace")
        else:
            result += str(part)
    return result.strip()

def get_body(msg):
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                try:
                    body = part.get_payload(decode=True).decode("utf-8", errors="replace")
                    break
                except: pass
    else:
        try:
            body = msg.get_payload(decode=True).decode("utf-8", errors="replace")
        except: pass
    return body[:500]

def fetch_emails(folder="INBOX", limit=15):
    out = []
    try:
        mail = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
        mail.login(ICLOUD_EMAIL, ICLOUD_PASS)
        status, _ = mail.select(f'"{folder}"')
        if status != "OK":
            status, _ = mail.select(folder)
        if status != "OK":
            mail.logout()
            return []
        _, ids_data = mail.search(None, "ALL")
        ids = ids_data[0].split()[-limit:]
        for uid in reversed(ids):
            try:
                _, data = mail.fetch(uid, "(RFC822)")
                msg = email.message_from_bytes(data[0][1])
                out.append({
                    "uid": uid.decode(),
                    "folder": folder,
                    "from": decode_str(msg.get("From", "")),
                    "subject": decode_str(msg.get("Subject", "(no subject)")),
                    "date": decode_str(msg.get("Date", ""))[:20],
                    "body_preview": get_body(msg)[:200],
                })
            except Exception as e:
                logger.warning(f"Email parse error: {e}")
        mail.logout()
    except Exception as e:
        logger.error(f"IMAP {folder} error: {e}")
    return out

def delete_email(uid, folder):
    try:
        mail = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
        mail.login(ICLOUD_EMAIL, ICLOUD_PASS)
        mail.select(f'"{folder}"')
        mail.store(uid, "+FLAGS", "\\Deleted")
        mail.expunge()
        mail.logout()
        return True
    except Exception as e:
        logger.error(f"Delete error: {e}")
        return False

def classify(em, prefs):
    sender  = em["from"].lower()
    subject = em["subject"].lower()
    body    = em["body_preview"].lower()
    text    = sender + " " + subject + " " + body

    for s in prefs["keep_senders"]:
        if s.lower() in sender:
            return "keep", 0.95, f"You've kept emails from {s} before"
    for s in prefs["delete_senders"]:
        if s.lower() in sender:
            return "delete", 0.95, f"You've deleted emails from {s} before"
    for kw in prefs["keep_keywords"]:
        if kw.lower() in text:
            return "keep", 0.85, f"Keyword match: '{kw}'"
    for kw in prefs["delete_keywords"]:
        if kw.lower() in text:
            return "delete", 0.85, f"Keyword match: '{kw}'"

    for p in KNOWN_SPAM:
        if re.search(p, text, re.I):
            return "spam", 0.92, "Looks like spam"

    keep_score   = sum(1 for p in KNOWN_KEEP   if re.search(p, text, re.I))
    delete_score = sum(1 for p in KNOWN_DELETE if re.search(p, text, re.I))

    if keep_score > 0 and delete_score == 0:
        return "keep", 0.75, "Matches important email patterns"
    if delete_score > 0 and keep_score == 0:
        return "delete", 0.75, "Matches promo/newsletter patterns"

    return "uncertain", 0.5, "Not sure — your call!"

def extract_domain(from_str):
    m = re.search(r"@([\w.]+)", from_str)
    return m.group(1) if m else from_str

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 *Hi Peyton! I'm your Mail Assistant.*\n\n"
        "I'll scan your iCloud inbox and help you decide what to keep or delete. "
        "Over time I learn your preferences and handle more automatically.\n\n"
        "Commands:\n"
        "• /scan — Scan your inbox\n"
        "• /stats — See what I've learned\n"
        "• /auto — Check progress to auto-mode\n"
        "• /help — Show this message",
        parse_mode="Markdown"
    )

async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prefs = load_prefs()
    s = prefs["stats"]
    remaining = max(0, prefs["auto_threshold"] - prefs["decisions"])
    await update.message.reply_text(
        f"📊 *Your Mail Stats*\n\n"
        f"✅ Kept: {s['kept']}\n"
        f"🗑️ Deleted: {s['deleted']}\n"
        f"❓ Uncertain (asked you): {s['uncertain']}\n"
        f"🧠 Total decisions: {prefs['decisions']}\n\n"
        f"📚 Senders I keep: {len(prefs['keep_senders'])}\n"
        f"🚫 Senders I delete: {len(prefs['delete_senders'])}\n\n"
        f"🤖 Auto-mode unlocks in: *{remaining} more decisions*",
        parse_mode="Markdown"
    )

async def auto_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prefs = load_prefs()
    d = prefs["decisions"]
    t = prefs["auto_threshold"]
    pct = min(100, int((d / t) * 100))
    bar = "█" * (pct // 10) + "░" * (10 - pct // 10)
    status = "✅ AUTO-MODE ACTIVE!" if d >= t else f"{t - d} decisions to go"
    await update.message.reply_text(
        f"🤖 *Auto-mode Progress*\n\n`[{bar}] {pct}%`\n\n{d}/{t} decisions\n{status}",
        parse_mode="Markdown"
    )

async def scan_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prefs = load_prefs()
    await update.message.reply_text("🔍 Scanning your iCloud mailbox... one moment.")

    all_emails = []
    for folder in FOLDERS:
        fetched = fetch_emails(folder, limit=15)
        all_emails.extend(fetched)

    if not all_emails:
        await update.message.reply_text(
            "❌ Couldn't connect to iCloud.\n\n"
            "Make sure:\n"
            "• App-specific password is correct\n"
            "• iCloud Mail IMAP is enabled in Settings → iCloud → Mail"
        )
        return

    to_review = []
    auto_kept = auto_deleted = 0

    for em in all_emails:
        cat, conf, reason = classify(em, prefs)
        em.update({"category": cat, "confidence": conf, "reason": reason})

        if prefs["decisions"] >= prefs["auto_threshold"] and conf >= 0.85:
            if cat == "keep":
                auto_kept += 1
            else:
                delete_email(em["uid"], em["folder"])
                auto_deleted += 1
        else:
            to_review.append(em)

    if auto_kept + auto_deleted > 0:
        await update.message.reply_text(
            f"🤖 *Auto-handled {auto_kept + auto_deleted} emails*\n"
            f"✅ Kept: {auto_kept} | 🗑️ Deleted: {auto_deleted}",
            parse_mode="Markdown"
        )

    if not to_review:
        await update.message.reply_text("✨ Nothing left to review!")
        return

    prefs["pending"] = to_review
    save_prefs(prefs)

    await update.message.reply_text(
        f"📬 Found *{len(all_emails)}* emails. *{len(to_review)}* need your review.\n"
        f"_Let's go one by one — I learn from every choice you make!_",
        parse_mode="Markdown"
    )
    await show_next(update, context, prefs)

async def show_next(update, context, prefs=None):
    if prefs is None:
        prefs = load_prefs()

    reply_fn = (
        update.message.reply_text
        if hasattr(update, 'message') and update.message
        else update.callback_query.message.reply_text
    )

    if not prefs["pending"]:
        await reply_fn(
            "🎉 *All done! Inbox reviewed.*\n"
            f"Decisions made: {prefs['decisions']}\n"
            "Run /scan for new emails.",
            parse_mode="Markdown"
        )
        return

    em = prefs["pending"][0]
    cat = em.get("category", "uncertain")
    conf = int(em.get("confidence", 0.5) * 100)
    reason = em.get("reason", "")

    if cat == "keep":
        hint = f"💡 I think: *KEEP* ({conf}% sure)\n_{reason}_"
    elif cat in ("delete", "spam"):
        hint = f"💡 I think: *DELETE* ({conf}% sure)\n_{reason}_"
    else:
        hint = f"💡 *Not sure — your call!*\n_{reason}_"

    text = (
        f"📧 *{len(prefs['pending'])} email(s) remaining*\n"
        f"{'─'*28}\n"
        f"*From:* {em['from']}\n"
        f"*Subject:* {em['subject']}\n"
        f"*Folder:* {em['folder']}  |  {em['date']}\n\n"
        f"{em['body_preview'][:150]}{'...' if len(em['body_preview']) > 150 else ''}\n\n"
        f"{hint}"
    )

    uid = em["uid"]
    folder = em["folder"]
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Keep", callback_data=f"keep|{uid}|{folder}"),
            InlineKeyboardButton("🗑️ Delete", callback_data=f"delete|{uid}|{folder}"),
        ],
        [
            InlineKeyboardButton("🚫 Spam", callback_data=f"spam|{uid}|{folder}"),
            InlineKeyboardButton("⏭️ Skip", callback_data="skip"),
        ]
    ])

    await reply_fn(text, parse_mode="Markdown", reply_markup=keyboard)

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    prefs = load_prefs()

    if not prefs["pending"]:
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text("No more emails! Run /scan to fetch new ones.")
        return

    em = prefs["pending"][0]
    data = query.data

    if data == "skip":
        prefs["pending"].append(prefs["pending"].pop(0))
        save_prefs(prefs)
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text("⏭️ Skipped — moved to end of queue.")
        await show_next(update, context, prefs)
        return

    action, uid, folder = data.split("|")
    domain = extract_domain(em["from"])

    if action == "keep":
        if domain not in prefs["keep_senders"]:
            prefs["keep_senders"].append(domain)
        prefs["stats"]["kept"] += 1
        feedback = f"✅ *Kept!* I'll remember to keep emails from *{domain}*."
    else:
        ok = delete_email(uid, folder)
        if domain not in prefs["delete_senders"]:
            prefs["delete_senders"].append(domain)
        prefs["stats"]["deleted"] += 1
        label = "🚫 Spam" if action == "spam" else "🗑️ Deleted"
        feedback = f"{label}! I'll auto-delete future emails from *{domain}*."
        if not ok:
            feedback += "\n⚠️ _Server delete failed — check connection._"

    if em.get("category") == "uncertain":
        prefs["stats"]["uncertain"] += 1

    prefs["decisions"] += 1
    prefs["pending"].pop(0)

    # Milestones
    milestones = {
        10: "\n\n🌱 *10 decisions — I'm learning your style!*",
        50: "\n\n🧠 *50 decisions — getting pretty accurate!*",
        prefs["auto_threshold"]: "\n\n🤖 *Auto-mode UNLOCKED! I'll handle obvious emails automatically now.*"
    }
    feedback += milestones.get(prefs["decisions"], "")

    save_prefs(prefs)
    await query.edit_message_reply_markup(reply_markup=None)
    await query.message.reply_text(feedback, parse_mode="Markdown")
    await show_next(update, context, prefs)

def main():
    if not TELEGRAM_TOKEN:
        raise ValueError("TELEGRAM_TOKEN not set!")
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("scan",  scan_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("auto",  auto_cmd))
    app.add_handler(CommandHandler("help",  start))
    app.add_handler(CallbackQueryHandler(button_handler))
    logger.info("Bot is running...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
