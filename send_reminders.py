"""Daily job: email every opted-in, confirmed user who has review cards due.
Run by a Render Cron Job:  python send_reminders.py
Needs: DATABASE_URL, BREVO_API_KEY, MAIL_FROM_EMAIL, APP_BASE_URL (e.g. https://chessweb3.onrender.com)
"""
import html
import os
import sys
import time

import db
import mailer

MIN_GAP = 20 * 3600  # never email the same person twice within 20 hours


def main():
    if not mailer.is_configured():
        print("Email is not configured (BREVO_API_KEY / MAIL_FROM_EMAIL missing).")
        return 1
    base = os.environ.get("APP_BASE_URL", "").rstrip("/")
    if not base:
        print("APP_BASE_URL is not set.")
        return 1
    db.init_db()
    now = int(time.time())
    sent = failed = 0
    for c in db.reminder_candidates(now, MIN_GAP):
        n = c["due"]
        lines = f"{n} line{'s' if n != 1 else ''}"
        review_url = f"{base}/review"
        unsub = f"{base}/review/unsubscribe?u={c['username']}&t={c['token']}"
        text = (f"Hi {c['username']},\n\nYou have {lines} due for review today.\n"
                f"Review now: {review_url}\n\nStop these emails: {unsub}\n")
        page = (f"<p>Hi {html.escape(c['username'])},</p><p>You have <b>{lines}</b> due for review today.</p>"
                f"<p><a href='{review_url}'>Review now</a></p>"
                f"<p style='color:#888;font-size:12px'><a href='{unsub}'>Stop these emails</a></p>")
        ok, err = mailer.send_email(c["email"], f"{lines} due for review", page, text)
        if ok:
            db.mark_reminder_sent(c["username"], now)
            sent += 1
        else:
            failed += 1
            print("failed for", c["username"], err)
    print(f"reminders sent: {sent}, failed: {failed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
