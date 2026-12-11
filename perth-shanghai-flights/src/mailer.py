"""Stdlib smtplib email sender configured via environment variables / GitHub Secrets."""

from __future__ import annotations

from dataclasses import dataclass
from email.message import EmailMessage
import os
import smtplib
import ssl
from typing import Callable


class MailerConfigError(ValueError):
    """Raised when required SMTP environment variables are missing or invalid."""


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    user: str
    password: str
    email_from: str
    email_to: tuple[str, ...]

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "SmtpSettings":
        src = env if env is not None else os.environ
        host = (src.get("SMTP_HOST") or "").strip()
        port_raw = (src.get("SMTP_PORT") or "587").strip()
        user = (src.get("SMTP_USER") or "").strip()
        password = (src.get("SMTP_PASSWORD") or "").strip()
        email_from = (src.get("EMAIL_FROM") or user).strip()
        email_to_raw = (src.get("EMAIL_TO") or "").strip()

        missing: list[str] = []
        if not host:
            missing.append("SMTP_HOST")
        if not user:
            missing.append("SMTP_USER")
        if not password:
            missing.append("SMTP_PASSWORD")
        if not email_from:
            missing.append("EMAIL_FROM")
        if not email_to_raw:
            missing.append("EMAIL_TO")

        if missing:
            raise MailerConfigError(f"Missing required email environment variables: {', '.join(missing)}")

        try:
            port = int(port_raw)
        except ValueError as exc:
            raise MailerConfigError(f"Invalid SMTP_PORT: {port_raw!r}") from exc

        recipients = tuple(addr.strip() for addr in email_to_raw.split(",") if addr.strip())
        if not recipients:
            raise MailerConfigError("EMAIL_TO must contain at least one recipient email address.")

        return cls(
            host=host,
            port=port,
            user=user,
            password=password,
            email_from=email_from,
            email_to=recipients,
        )


def build_email_message(
    settings: SmtpSettings,
    subject: str,
    text_body: str,
    html_body: str,
) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.email_from
    msg["To"] = ", ".join(settings.email_to)
    msg.set_content(text_body, subtype="plain", charset="utf-8")
    msg.add_alternative(html_body, subtype="html", charset="utf-8")
    return msg


def send_html_email(
    settings: SmtpSettings,
    subject: str,
    text_body: str,
    html_body: str,
    timeout: int = 30,
    smtp_class: Callable[..., smtplib.SMTP] | None = None,
    smtp_ssl_class: Callable[..., smtplib.SMTP_SSL] | None = None,
) -> EmailMessage:
    """Send a UTF-8 multipart plain+HTML email using Python stdlib smtplib."""
    msg = build_email_message(settings=settings, subject=subject, text_body=text_body, html_body=html_body)
    context = ssl.create_default_context()

    if settings.port == 465:
        ssl_cls = smtp_ssl_class or smtplib.SMTP_SSL
        with ssl_cls(settings.host, settings.port, timeout=timeout, context=context) as server:
            server.login(settings.user, settings.password)
            server.send_message(msg)
    else:
        plain_cls = smtp_class or smtplib.SMTP
        with plain_cls(settings.host, settings.port, timeout=timeout) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(settings.user, settings.password)
            server.send_message(msg)

    return msg
