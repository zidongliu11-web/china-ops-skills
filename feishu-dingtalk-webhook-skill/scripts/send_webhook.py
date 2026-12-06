#!/usr/bin/env python3
"""Pure Python stdlib CLI for building, signing, and sending Feishu / DingTalk / WeCom webhooks.

Supports:
- Feishu (飞书) custom bot: text & interactive card (lark_md) + HMAC-SHA256 timestamp signing
- DingTalk (钉钉) custom bot: markdown & actionCard + HMAC-SHA256 URL-encoded query signing
- WeCom (企业微信) group bot: text, markdown & template_card (text_notice)
- --dry-run mode: builds & signs full request payload without making any network calls

Zero external dependencies.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def sign_feishu(timestamp_sec: int, secret: str) -> str:
    """Compute Feishu custom bot HMAC-SHA256 signature.

    Per Feishu docs: key = f"{timestamp}\\n{secret}", msg = b"".
    """
    string_to_sign = f"{timestamp_sec}\n{secret}".encode("utf-8")
    digest = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def sign_dingtalk(timestamp_ms: int, secret: str) -> str:
    """Compute DingTalk custom bot URL-encoded HMAC-SHA256 signature."""
    string_to_sign = f"{timestamp_ms}\n{secret}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
    return urllib.parse.quote_plus(base64.b64encode(digest).decode("utf-8"))


def append_dingtalk_signature(webhook_url: str, timestamp_ms: int, secret: str) -> str:
    """Attach timestamp and sign query parameters to a DingTalk webhook URL."""
    parsed = urllib.parse.urlparse(webhook_url)
    query_items = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    filtered = [(k, v) for (k, v) in query_items if k not in ("timestamp", "sign")]
    filtered.append(("timestamp", str(timestamp_ms)))
    sign_val = sign_dingtalk(timestamp_ms, secret)
    # Keep sign already percent-encoded once by manually joining
    base_query = urllib.parse.urlencode([(k, v) for (k, v) in filtered if k != "sign"])
    full_query = f"{base_query}&sign={sign_val}" if base_query else f"sign={sign_val}"
    return urllib.parse.urlunparse(parsed._replace(query=full_query))


def build_feishu_payload(
    *,
    msg_type: str,
    title: str,
    body: str,
    template: str = "blue",
    fields: list[tuple[str, str]] | None = None,
    button_text: str | None = None,
    button_url: str | None = None,
    secret: str | None = None,
    timestamp_sec: int | None = None,
) -> dict[str, Any]:
    if msg_type == "text":
        payload: dict[str, Any] = {
            "msg_type": "text",
            "content": {"text": f"{title}\n{body}".strip() if title else body},
        }
    else:
        elements: list[dict[str, Any]] = [
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": body},
            }
        ]
        if fields:
            elements.append(
                {
                    "tag": "div",
                    "fields": [
                        {
                            "is_short": True,
                            "text": {"tag": "lark_md", "content": f"**{k}**\n{v}"},
                        }
                        for k, v in fields
                    ],
                }
            )
        if button_text and button_url:
            elements.append(
                {
                    "tag": "action",
                    "actions": [
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": button_text},
                            "type": "primary",
                            "url": button_url,
                        }
                    ],
                }
            )
        payload = {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "template": template,
                    "title": {"tag": "plain_text", "content": title or "Notification"},
                },
                "elements": elements,
            },
        }

    if secret:
        ts = int(time.time()) if timestamp_sec is None else int(timestamp_sec)
        payload["timestamp"] = str(ts)
        payload["sign"] = sign_feishu(ts, secret)

    return payload


def build_dingtalk_payload(
    *,
    msg_type: str,
    title: str,
    body: str,
    fields: list[tuple[str, str]] | None = None,
    button_text: str | None = None,
    button_url: str | None = None,
    at_mobiles: list[str] | None = None,
    at_all: bool = False,
) -> dict[str, Any]:
    md_lines = [f"### {title}"] if title else []
    if body:
        md_lines.append(body)
    if fields:
        md_lines.append("")
        for k, v in fields:
            md_lines.append(f"- **{k}**：{v}")
    full_md = "\n".join(md_lines).strip()

    if msg_type == "card" and button_url:
        return {
            "msgtype": "actionCard",
            "actionCard": {
                "title": title or "Notification",
                "text": full_md,
                "btnOrientation": "0",
                "singleTitle": button_text or "查看详情",
                "singleURL": button_url,
            },
        }

    if msg_type == "text":
        return {
            "msgtype": "text",
            "text": {"content": f"{title}\n{body}".strip() if title else body},
            "at": {
                "atMobiles": at_mobiles or [],
                "isAtAll": at_all,
            },
        }

    return {
        "msgtype": "markdown",
        "markdown": {
            "title": title or "Notification",
            "text": full_md,
        },
        "at": {
            "atMobiles": at_mobiles or [],
            "isAtAll": at_all,
        },
    }


def build_wecom_payload(
    *,
    msg_type: str,
    title: str,
    body: str,
    fields: list[tuple[str, str]] | None = None,
    button_text: str | None = None,
    button_url: str | None = None,
    mentioned_list: list[str] | None = None,
) -> dict[str, Any]:
    if msg_type == "text":
        return {
            "msgtype": "text",
            "text": {
                "content": f"{title}\n{body}".strip() if title else body,
                "mentioned_list": mentioned_list or [],
            },
        }

    if msg_type == "card":
        card: dict[str, Any] = {
            "card_type": "text_notice",
            "source": {"desc": "china-ops-skills"},
            "main_title": {
                "title": title or "Notification",
                "desc": body[:100] if body else "",
            },
            "horizontal_content_list": [
                {"keyname": k, "value": v} for k, v in (fields or [])[:6]
            ],
            "card_action": {
                "type": 1,
                "url": button_url or "https://zidliu11-ops.github.io/",
            },
        }
        if button_text and button_url:
            card["jump_list"] = [{"type": 1, "title": button_text, "url": button_url}]
        return {
            "msgtype": "template_card",
            "template_card": card,
        }

    md_lines = [f"### {title}"] if title else []
    if body:
        md_lines.append(body)
    if fields:
        for k, v in fields:
            md_lines.append(f"> {k}：**{v}**")
    if button_text and button_url:
        md_lines.append(f"[{button_text}]({button_url})")
    return {
        "msgtype": "markdown",
        "markdown": {"content": "\n".join(md_lines).strip()},
    }


def prepare_request(
    *,
    platform: str,
    webhook_url: str,
    msg_type: str,
    title: str,
    body: str,
    secret: str | None = None,
    timestamp: int | None = None,
    template: str = "blue",
    fields: list[tuple[str, str]] | None = None,
    button_text: str | None = None,
    button_url: str | None = None,
    at_mobiles: list[str] | None = None,
    at_all: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    parsed_url = urllib.parse.urlparse(webhook_url)
    allowed_schemes = ("https", "http") if dry_run else ("https",)
    if parsed_url.scheme not in allowed_schemes or not parsed_url.netloc:
        raise ValueError(f"Invalid webhook URL (scheme must be {'/'.join(allowed_schemes)}): {webhook_url}")

    target_url = webhook_url
    signed = False

    if platform == "feishu":
        payload = build_feishu_payload(
            msg_type=msg_type,
            title=title,
            body=body,
            template=template,
            fields=fields,
            button_text=button_text,
            button_url=button_url,
            secret=secret,
            timestamp_sec=timestamp,
        )
        signed = bool(secret)
    elif platform == "dingtalk":
        payload = build_dingtalk_payload(
            msg_type=msg_type,
            title=title,
            body=body,
            fields=fields,
            button_text=button_text,
            button_url=button_url,
            at_mobiles=at_mobiles,
            at_all=at_all,
        )
        if secret:
            ts_ms = int(time.time() * 1000) if timestamp is None else int(timestamp)
            target_url = append_dingtalk_signature(webhook_url, ts_ms, secret)
            signed = True
    elif platform == "wecom":
        payload = build_wecom_payload(
            msg_type=msg_type,
            title=title,
            body=body,
            fields=fields,
            button_text=button_text,
            button_url=button_url,
            mentioned_list=["@all"] if at_all else None,
        )
    else:
        raise ValueError(f"Unsupported platform: {platform}")

    return {
        "platform": platform,
        "url": target_url,
        "method": "POST",
        "headers": {"Content-Type": "application/json; charset=utf-8"},
        "signed": signed,
        "payload": payload,
    }


def send_request(prepared: dict[str, Any], timeout: float = 10.0) -> dict[str, Any]:
    data = json.dumps(prepared["payload"], ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url=prepared["url"],
        data=data,
        headers=prepared["headers"],
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = {"raw": raw}
            return {"status_code": resp.status, "response": parsed}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Webhook HTTP {exc.code}: {err_body}") from exc


def _parse_fields(raw_fields: list[str]) -> list[tuple[str, str]]:
    parsed: list[tuple[str, str]] = []
    for item in raw_fields:
        if "=" not in item:
            raise ValueError(f"Invalid --field '{item}', expected KEY=VALUE")
        k, v = item.split("=", 1)
        parsed.append((k.strip(), v.strip()))
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build, sign, and optionally send Feishu, DingTalk, or WeCom webhook payloads."
    )
    parser.add_argument("--platform", required=True, choices=["feishu", "dingtalk", "wecom"], help="Target webhook platform")
    parser.add_argument("--webhook-url", required=True, help="Bot webhook URL")
    parser.add_argument("--msg-type", choices=["card", "markdown", "text"], default="card", help="Message type (default: card)")
    parser.add_argument("--title", default="", help="Message or card title")
    parser.add_argument("--body", default="", help="Markdown or text body")
    parser.add_argument("--body-file", help="Read body content from UTF-8 file")
    parser.add_argument("--secret", help="Optional HMAC-SHA256 signing secret (Feishu / DingTalk)")
    parser.add_argument("--timestamp", type=int, help="Optional deterministic timestamp (sec for Feishu, ms for DingTalk)")
    parser.add_argument("--template", default="blue", help="Feishu card header color template (default: blue)")
    parser.add_argument("--field", action="append", default=[], help="Repeatable KEY=VALUE structured field")
    parser.add_argument("--button-text", help="Optional action button text")
    parser.add_argument("--button-url", help="Optional action button URL")
    parser.add_argument("--at-mobile", action="append", default=[], help="DingTalk @mobile number")
    parser.add_argument("--at-all", action="store_true", help="Mention @all where supported")
    parser.add_argument("--dry-run", action="store_true", help="Build and sign payload without sending HTTP request")
    parser.add_argument("--timeout", type=float, default=10.0, help="HTTP request timeout in seconds")

    args = parser.parse_args(argv)
    body = args.body
    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    if not body and not sys.stdin.isatty():
        stdin_text = sys.stdin.read().strip()
        if stdin_text:
            body = stdin_text

    fields = _parse_fields(args.field)
    prepared = prepare_request(
        platform=args.platform,
        webhook_url=args.webhook_url,
        msg_type=args.msg_type,
        title=args.title,
        body=body,
        secret=args.secret,
        timestamp=args.timestamp,
        template=args.template,
        fields=fields,
        button_text=args.button_text,
        button_url=args.button_url,
        at_mobiles=args.at_mobile,
        at_all=args.at_all,
        dry_run=args.dry_run,
    )

    if args.dry_run:
        sys.stdout.write(json.dumps({"dry_run": True, **prepared}, ensure_ascii=False, indent=2) + "\n")
        return 0

    result = send_request(prepared, timeout=args.timeout)
    sys.stdout.write(json.dumps({"dry_run": False, "platform": args.platform, **result}, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
