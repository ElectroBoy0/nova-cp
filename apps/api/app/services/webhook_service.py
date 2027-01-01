from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

_WEBHOOK_HEADERS = {
    "User-Agent": "DiscordBot (https://nova-cp-web.vercel.app, 1.0)",
}

_SCREENSHOT_DIR = (
    Path(__file__).resolve().parent.parent.parent / "static" / "uploads" / "screenshots"
)

_PRIORITY_COLORS: dict[str, int] = {
    "CRITICAL": 0xEF4444,
    "HIGH": 0xF59E0B,
    "MEDIUM": 0x38BDF8,
    "LOW": 0x64748B,
}


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _is_valid_webhook_url(url: str | None, allowed_hosts: tuple[str, ...]) -> bool:
    if not url:
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme == "https" and parsed.netloc.lower() in allowed_hosts


def _load_local_screenshot(screenshot_url: str | None) -> tuple[str, bytes, str] | None:
    """Safely load a locally uploaded screenshot file from disk if present."""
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
        logger.warning("Could not read screenshot %s for webhook upload: %s", target, exc)
        return None
    mime_type, _ = mimetypes.guess_type(filename)
    return filename, data, mime_type or "application/octet-stream"


def _format_discord_payload(
    report: dict[str, Any],
    attachment_filename: str | None = None,
) -> dict[str, Any]:
    priority = str(report.get("priority") or "MEDIUM").upper()
    title = str(report.get("title") or "Untitled Bug")
    reporter_name = str(report.get("reporter_name") or "Unknown")
    reporter_email = str(report.get("reporter_email") or "Unknown")
    user_id = str(report.get("user_id") or "Unknown")
    category = str(report.get("category") or "Other")
    report_id = str(report.get("id") or "")
    description = str(report.get("description") or "")
    repro = str(report.get("reproduction_steps") or "").strip()
    expected = str(report.get("expected_behavior") or "").strip()
    actual = str(report.get("actual_behavior") or "").strip()
    env = report.get("environment_metadata") or {}

    sections = [description]
    if repro:
        sections.append(f"**Steps to Reproduce:**\n{repro}")
    if expected:
        sections.append(f"**Expected:** {expected}")
    if actual:
        sections.append(f"**Actual:** {actual}")

    route = env.get("route", "?") if isinstance(env, dict) else "?"
    browser = env.get("browser", "?") if isinstance(env, dict) else "?"
    os_name = env.get("os", "?") if isinstance(env, dict) else "?"
    viewport = env.get("viewport", "?") if isinstance(env, dict) else "?"

    embed: dict[str, Any] = {
        "title": _truncate(f"[{priority}] {title}", 256),
        "description": _truncate("\n\n".join(sections), 4000),
        "color": _PRIORITY_COLORS.get(priority, 0x38BDF8),
        "fields": [
            {"name": "Category", "value": category, "inline": True},
            {"name": "Priority", "value": priority, "inline": True},
            {"name": "Route", "value": str(route), "inline": True},
            {
                "name": "Reporter",
                "value": _truncate(f"{reporter_name} ({reporter_email})\n`{user_id}`", 1024),
                "inline": False,
            },
            {
                "name": "Environment",
                "value": _truncate(f"{browser} • {os_name} • {viewport}", 1024),
                "inline": False,
            },
        ],
        "footer": {"text": f"NovaCP Bug Report • ID {report_id}"},
    }

    if attachment_filename:
        embed["image"] = {"url": f"attachment://{attachment_filename}"}

    return {
        "username": "NovaCP Bug Reporter",
        "embeds": [embed],
    }


def _format_slack_payload(report: dict[str, Any]) -> dict[str, Any]:
    priority = str(report.get("priority") or "MEDIUM").upper()
    title = str(report.get("title") or "Untitled Bug")
    reporter_name = str(report.get("reporter_name") or "Unknown")
    reporter_email = str(report.get("reporter_email") or "Unknown")
    category = str(report.get("category") or "Other")
    report_id = str(report.get("id") or "")
    description = str(report.get("description") or "")
    repro = str(report.get("reproduction_steps") or "").strip()
    env = report.get("environment_metadata") or {}
    route = env.get("route", "?") if isinstance(env, dict) else "?"
    browser = env.get("browser", "?") if isinstance(env, dict) else "?"
    os_name = env.get("os", "?") if isinstance(env, dict) else "?"

    lines = [
        f"*[{priority}] {title}*",
        f"*Category:* {category}  |  *Route:* `{route}`  |  *ID:* `{report_id}`",
        f"*Reporter:* {reporter_name} ({reporter_email})",
        f"*Environment:* {browser} / {os_name}",
        "",
        description,
    ]
    if repro:
        lines.extend(["", f"*Steps to Reproduce:*\n{repro}"])

    return {"text": _truncate("\n".join(lines), 3800)}


class BugWebhookService:
    """Delivers write-only bug report alerts to a private Discord or Slack webhook."""

    @classmethod
    async def send_bug_report_alert(cls, report: dict[str, Any]) -> bool:
        discord_url = (settings.DISCORD_WEBHOOK_URL or "").strip()
        slack_url = (settings.SLACK_WEBHOOK_URL or "").strip()

        if not discord_url and not slack_url:
            logger.debug("No bug report webhook URL configured; skipping webhook alert.")
            return False

        sent_any = False

        if discord_url:
            if not _is_valid_webhook_url(
                discord_url,
                ("discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"),
            ):
                logger.warning("Ignoring invalid DISCORD_WEBHOOK_URL format.")
            elif await cls._send_discord(discord_url, report):
                sent_any = True

        if slack_url:
            if not _is_valid_webhook_url(slack_url, ("hooks.slack.com",)):
                logger.warning("Ignoring invalid SLACK_WEBHOOK_URL format.")
            elif await cls._send_slack(slack_url, report):
                sent_any = True

        return sent_any

    @staticmethod
    async def _send_discord(webhook_url: str, report: dict[str, Any]) -> bool:
        attachment = _load_local_screenshot(report.get("screenshot_url"))
        payload = _format_discord_payload(
            report,
            attachment_filename=attachment[0] if attachment else None,
        )

        try:
            async with httpx.AsyncClient(timeout=10.0, headers=_WEBHOOK_HEADERS) as client:
                for attempt in range(2):
                    if attachment:
                        filename, data, mime_type = attachment
                        resp = await client.post(
                            webhook_url,
                            data={"payload_json": json.dumps(payload)},
                            files={"files[0]": (filename, data, mime_type)},
                        )
                    else:
                        resp = await client.post(webhook_url, json=payload)

                    if resp.status_code == 429 and attempt == 0:
                        retry_after_raw = resp.headers.get("Retry-After")
                        try:
                            delay = (
                                min(max(float(retry_after_raw), 0.0), 5.0)
                                if retry_after_raw
                                else 1.5
                            )
                        except ValueError:
                            delay = 1.5
                        if delay > 0:
                            await asyncio.sleep(delay)
                        continue

                    if resp.status_code >= 400:
                        logger.error(
                            "Discord webhook rejected request (status=%s, retry_after=%s, body=%s)",
                            resp.status_code,
                            resp.headers.get("Retry-After"),
                            _truncate(resp.text.strip(), 200),
                        )
                        return False

                    logger.info("Sent bug report alert to Discord webhook.")
                    return True
            return False
        except Exception as exc:
            logger.error("Failed to send bug report to Discord webhook: %s", type(exc).__name__)
            return False

    @staticmethod
    async def _send_slack(webhook_url: str, report: dict[str, Any]) -> bool:
        payload = _format_slack_payload(report)
        try:
            async with httpx.AsyncClient(timeout=10.0, headers=_WEBHOOK_HEADERS) as client:
                resp = await client.post(webhook_url, json=payload)
                if resp.status_code >= 400:
                    logger.error(
                        "Slack webhook rejected request (status=%s, body=%s)",
                        resp.status_code,
                        _truncate(resp.text.strip(), 200),
                    )
                    return False
            logger.info("Sent bug report alert to Slack webhook.")
            return True
        except Exception as exc:
            logger.error("Failed to send bug report to Slack webhook: %s", type(exc).__name__)
            return False
