from __future__ import annotations

import asyncio
import base64
import html
import logging
import mimetypes
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

_SCREENSHOT_DIR = (
    Path(__file__).resolve().parent.parent.parent / "static" / "uploads" / "screenshots"
)


def _load_local_screenshot(screenshot_url: str | None) -> tuple[str, bytes, str] | None:
    """Safely load a locally uploaded screenshot file if present on disk."""
    prefix = "/static/uploads/screenshots/"
    if not screenshot_url or not screenshot_url.startswith(prefix):
        return None
    filename = screenshot_url[len(prefix) :]
    if not filename or Path(filename).name != filename:
        return None
    target = _SCREENSHOT_DIR / filename
    if not target.is_file():
        return None
    try:
        data = target.read_bytes()
    except OSError as exc:
        logger.warning("Could not read screenshot %s for email attachment: %s", target, exc)
        return None
    mime_type, _ = mimetypes.guess_type(filename)
    return filename, data, mime_type or "application/octet-stream"


def _build_bug_report_bodies(report: dict[str, Any]) -> tuple[str, str, str]:
    priority = str(report.get("priority") or "MEDIUM").upper()
    title = str(report.get("title") or "Untitled Bug")
    subject = f"[NovaCP Bug][{priority}] {title}"

    reporter_name = report.get("reporter_name") or "Unknown"
    reporter_email = report.get("reporter_email") or "Unknown"
    user_id = report.get("user_id") or "Unknown"
    category = report.get("category") or "Other"
    report_id = report.get("id") or ""
    description = report.get("description") or ""
    repro = report.get("reproduction_steps") or "—"
    expected = report.get("expected_behavior") or "—"
    actual = report.get("actual_behavior") or "—"
    screenshot_full_url = (
        report.get("screenshot_full_url") or report.get("screenshot_url") or "None"
    )
    env = report.get("environment_metadata") or {}

    env_lines = [f"  - {k}: {v}" for k, v in env.items()] if isinstance(env, dict) else []
    plain_text = "\n".join(
        [
            f"New Bug Report on NovaCP ({priority})",
            "=" * 48,
            f"Title:       {title}",
            f"Report ID:   {report_id}",
            f"Category:    {category}",
            f"Priority:    {priority}",
            f"Reporter:    {reporter_name} <{reporter_email}> (user_id={user_id})",
            f"Screenshot:  {screenshot_full_url}",
            "",
            "Description:",
            description,
            "",
            "Steps to Reproduce:",
            repro,
            "",
            f"Expected Behavior: {expected}",
            f"Actual Behavior:   {actual}",
            "",
            "Diagnostics:",
            *(env_lines or ["  - None"]),
        ]
    )

    env_rows = "".join(
        f"<li><code>{html.escape(str(k))}</code>: {html.escape(str(v))}</li>"
        for k, v in (env.items() if isinstance(env, dict) else [])
    )
    html_body = f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; color: #111827; max-width: 640px;">
      <h2 style="margin-bottom: 4px;">[{html.escape(priority)}] {html.escape(title)}</h2>
      <p style="color: #6b7280; margin-top: 0;">NovaCP Bug Report &bull; ID: <code>{html.escape(str(report_id))}</code></p>
      <table style="border-collapse: collapse; width: 100%; margin: 12px 0; font-size: 14px;">
        <tr><td style="padding: 4px 8px; font-weight: 600;">Reporter</td><td style="padding: 4px 8px;">{html.escape(str(reporter_name))} ({html.escape(str(reporter_email))})</td></tr>
        <tr><td style="padding: 4px 8px; font-weight: 600;">Category</td><td style="padding: 4px 8px;">{html.escape(str(category))}</td></tr>
        <tr><td style="padding: 4px 8px; font-weight: 600;">Priority</td><td style="padding: 4px 8px;">{html.escape(priority)}</td></tr>
        <tr><td style="padding: 4px 8px; font-weight: 600;">Screenshot</td><td style="padding: 4px 8px;">{html.escape(str(screenshot_full_url))}</td></tr>
      </table>
      <h3>Description</h3>
      <pre style="white-space: pre-wrap; background: #f3f4f6; padding: 12px; border-radius: 6px; font-family: inherit;">{html.escape(str(description))}</pre>
      <h3>Steps to Reproduce</h3>
      <pre style="white-space: pre-wrap; background: #f3f4f6; padding: 12px; border-radius: 6px; font-family: inherit;">{html.escape(str(repro))}</pre>
      <p><strong>Expected:</strong> {html.escape(str(expected))}<br/><strong>Actual:</strong> {html.escape(str(actual))}</p>
      <h3>Environment Diagnostics</h3>
      <ul>{env_rows or "<li>None</li>"}</ul>
    </div>
    """.strip()

    return subject, plain_text, html_body


class EmailService:
    """Delivers transactional notification emails via Resend HTTP API or SMTP."""

    @classmethod
    async def send_bug_report_notification(cls, report: dict[str, Any]) -> bool:
        recipients = settings.bug_report_recipients
        if not recipients:
            logger.debug("BUG_REPORT_NOTIFY_EMAIL not configured; skipping email alert.")
            return False

        subject, plain_text, html_body = _build_bug_report_bodies(report)
        attachment = _load_local_screenshot(report.get("screenshot_url"))

        if settings.RESEND_API_KEY:
            return await cls._send_via_resend(
                recipients=recipients,
                subject=subject,
                plain_text=plain_text,
                html_body=html_body,
                reply_to=report.get("reporter_email"),
                attachment=attachment,
            )

        if settings.SMTP_HOST and settings.SMTP_USER and settings.SMTP_PASSWORD:
            return await asyncio.to_thread(
                cls._send_via_smtp,
                recipients=recipients,
                subject=subject,
                plain_text=plain_text,
                html_body=html_body,
                reply_to=report.get("reporter_email"),
                attachment=attachment,
            )

        logger.warning(
            "BUG_REPORT_NOTIFY_EMAIL is set, but neither RESEND_API_KEY nor SMTP credentials are configured."
        )
        return False

    @staticmethod
    async def _send_via_resend(
        *,
        recipients: list[str],
        subject: str,
        plain_text: str,
        html_body: str,
        reply_to: str | None,
        attachment: tuple[str, bytes, str] | None,
    ) -> bool:
        payload: dict[str, Any] = {
            "from": settings.EMAIL_FROM,
            "to": recipients,
            "subject": subject,
            "text": plain_text,
            "html": html_body,
        }
        if reply_to:
            payload["reply_to"] = reply_to
        if attachment:
            filename, data, _ = attachment
            payload["attachments"] = [
                {
                    "filename": filename,
                    "content": base64.b64encode(data).decode("ascii"),
                }
            ]

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
                resp.raise_for_status()
            logger.info("Sent bug report email via Resend to %s", recipients)
            return True
        except Exception as exc:
            logger.error("Failed to send bug report email via Resend: %s", exc)
            return False

    @staticmethod
    def _send_via_smtp(
        *,
        recipients: list[str],
        subject: str,
        plain_text: str,
        html_body: str,
        reply_to: str | None,
        attachment: tuple[str, bytes, str] | None,
    ) -> bool:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = (
            settings.EMAIL_FROM
            if settings.EMAIL_FROM != "NovaCP <onboarding@resend.dev>"
            else settings.SMTP_USER
        )
        msg["To"] = ", ".join(recipients)
        if reply_to:
            msg["Reply-To"] = reply_to
        msg.set_content(plain_text)
        msg.add_alternative(html_body, subtype="html")

        if attachment:
            filename, data, mime_type = attachment
            maintype, _, subtype = mime_type.partition("/")
            msg.add_attachment(
                data,
                maintype=maintype or "application",
                subtype=subtype or "octet-stream",
                filename=filename,
            )

        try:
            if settings.SMTP_PORT == 465:
                with smtplib.SMTP_SSL(
                    settings.SMTP_HOST, settings.SMTP_PORT, timeout=10.0
                ) as server:
                    server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10.0) as server:
                    server.starttls()
                    server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                    server.send_message(msg)
            logger.info("Sent bug report email via SMTP to %s", recipients)
            return True
        except Exception as exc:
            logger.error("Failed to send bug report email via SMTP: %s", exc)
            return False
