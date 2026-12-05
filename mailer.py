"""Sends email through Brevo's web API (no extra libraries needed).

Environment variables:
  BREVO_API_KEY      your Brevo API key
  MAIL_FROM_EMAIL    the sender address you verified in Brevo
  MAIL_FROM_NAME     optional display name (default "Chess Studio")
"""
import json
import os
import urllib.error
import urllib.request


def is_configured():
    return bool(os.environ.get("BREVO_API_KEY") and os.environ.get("MAIL_FROM_EMAIL"))


def send_email(to_email, subject, html, text):
    if not is_configured():
        return False, "Email is not set up on this server yet."
    body = json.dumps({
        "sender": {"name": os.environ.get("MAIL_FROM_NAME", "Chess Studio"), "email": os.environ["MAIL_FROM_EMAIL"]},
        "to": [{"email": to_email}],
        "subject": subject,
        "htmlContent": html,
        "textContent": text,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email", data=body, method="POST",
        headers={"api-key": os.environ["BREVO_API_KEY"], "content-type": "application/json", "accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return (200 <= resp.status < 300), ""
    except urllib.error.HTTPError as e:
        return False, f"Email service said {e.code}: {e.read()[:200]!r}"
    except Exception as e:
        return False, f"Could not reach the email service: {e}"
