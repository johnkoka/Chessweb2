"""Daily job: email every opted-in, confirmed user who has review cards due.
Run by a Render Cron Job:  python send_reminders.py
Needs: DATABASE_URL, BREVO_API_KEY, MAIL_FROM_EMAIL, APP_BASE_URL (e.g. https://chessweb3.onrender.com)
"""
import html
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import db
import mailer
import review

MIN_GAP = 3 * 3600  # never email the same person twice within 3 hours (also max one email per local day)


def local_now(prefs, now):
    """The person's local time. Uses their time zone name, or the saved UTC offset if the name is unknown."""
    utc = datetime.fromtimestamp(now, timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        return utc.astimezone(ZoneInfo(prefs["tz"]))
    except Exception:
        return utc + timedelta(minutes=prefs["tz_offset"])


def wants_email_now(prefs, last_sent_ts, now):
    """True when it is (or is past) their chosen hour on one of their chosen days, and they have not been emailed yet today."""
    loc = local_now(prefs, now)
    if str(loc.weekday()) not in prefs["send_days"] or loc.hour < prefs["send_hour"]:
        return False
    if last_sent_ts:
        last = local_now(prefs, last_sent_ts)
        if last.date() == loc.date():
            return False
    return True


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
        prefs = db.get_prefs(c["username"])
        if not wants_email_now(prefs, c.get("last_sent_ts", 0), now):
            continue
        _all, lines_due = review.active_lines(c["username"], now)
        if not lines_due:
            continue
        n = len(lines_due)
        lines = f"{n} game{'s' if n != 1 else ''}"
        review_url = f"{base}/review"
        unsub = f"{base}/review/unsubscribe?u={c['username']}&t={c['token']}"
        names = [l.get("gtitle") or l["title"] for l in lines_due[:5]]
        listing = "".join(f"<li>{html.escape(t)}</li>" for t in names)
        text = (f"Hi {c['username']},\n\nYou have {lines} due for review today:\n- " + "\n- ".join(names) + "\n"
                f"Review now: {review_url}\n\nStop these emails: {unsub}\n")
        page = (f"<p>Hi {html.escape(c['username'])},</p><p>You have <b>{lines}</b> due for review today:</p><ul>{listing}</ul>"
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
