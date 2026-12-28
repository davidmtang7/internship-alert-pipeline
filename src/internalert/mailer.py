"""Send the digest through Gmail SMTP."""

import os
import smtplib
import ssl
from collections.abc import Callable
from email.message import EmailMessage

HOST, PORT = "smtp.gmail.com", 465
REQUIRED = ("GMAIL_USER", "GMAIL_APP_PASSWORD", "DIGEST_TO")

Sender = Callable[[str, str, str], None]  # subject, text, html


class MailError(Exception):
    """The digest was not sent."""


def missing_settings() -> list[str]:
    return [name for name in REQUIRED if not os.environ.get(name)]


def build_message(subject: str, text: str, html: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = os.environ["GMAIL_USER"]
    message["To"] = os.environ["DIGEST_TO"]
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    return message


def send_digest(subject: str, text: str, html: str) -> None:
    message = build_message(subject, text, html)
    try:
        with smtplib.SMTP_SSL(
            HOST, PORT, timeout=30, context=ssl.create_default_context()
        ) as smtp:
            smtp.login(os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"])
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        # The type is enough to diagnose; server replies can echo the account address.
        raise MailError(f"could not send the digest: {type(exc).__name__}") from exc
