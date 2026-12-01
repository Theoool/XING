"""邮件发送。

开发期没有 SMTP，但不能因为没有 SMTP 就让注册流程不可用 —— 那样整条认证链路
只能在有邮件账号的机器上验证。所以 provider 分三种：

    console  打进日志，同时塞进 Redis 的 ``dev:mailbox`` 列表，``/dev/mailbox`` 可查。
             邮箱验证与重置密码在本地能完整点通。
    smtp     真实投递（aiosmtplib）。生产用这个。

模板不做成文件：三封邮件的正文加起来不到 40 行，为它引入 jinja2 与模板加载路径
反而多一层「模板没找到」的故障模式。
"""

from __future__ import annotations

import json
from email.message import EmailMessage
from html import escape

import structlog
from aiosmtplib import SMTPException, send

from xing.cache.redis import get_redis
from xing.core.config import settings
from xing.core.errors import ApiError

log = structlog.get_logger(__name__)

DEV_MAILBOX_KEY = "dev:mailbox"
DEV_MAILBOX_SIZE = 50


async def send_mail(*, to: str, subject: str, text: str, html: str | None = None) -> None:
    if settings.mail_provider == "console":
        await _console(to=to, subject=subject, text=text)
        return
    if settings.mail_provider != "smtp":
        raise ApiError(500, "MAIL_MISCONFIGURED", f"未知的邮件 provider: {settings.mail_provider}")

    try:
        await send(
            _message(to=to, subject=subject, text=text, html=html),
            hostname=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username or None,
            password=settings.smtp_password or None,
            start_tls=settings.smtp_starttls,
        )
    except (SMTPException, OSError) as exc:
        # 邮件失败不能让「注册」整体失败：账号已经建好了，重发验证邮件是独立动作。
        # 调用方据此提示「账号已创建，但验证邮件没发出去」。
        log.error("mail.send_failed", to=to, subject=subject, error=str(exc))
        raise ApiError(502, "MAIL_DELIVERY_FAILED", "邮件发送失败，请稍后重试") from exc


def _message(*, to: str, subject: str, text: str, html: str | None) -> EmailMessage:
    message = EmailMessage()
    message["From"] = settings.mail_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)
    if html:
        message.add_alternative(html, subtype="html")
    return message


async def _console(*, to: str, subject: str, text: str) -> None:
    log.info("mail.console", to=to, subject=subject, body=text)
    try:
        redis = get_redis()
        await redis.lpush(
            DEV_MAILBOX_KEY,
            json.dumps(
                {"to": to, "subject": subject, "text": text, "provider": "console"},
                ensure_ascii=False,
            ),
        )
        await redis.ltrim(DEV_MAILBOX_KEY, 0, DEV_MAILBOX_SIZE - 1)
    except Exception as exc:  # noqa: BLE001 - 开发辅助，失败不影响主流程
        log.warning("mail.console_mailbox_failed", error=str(exc))


# ---------------------------------------------------------------- 模板


def _wrap(title: str, body: str, action: str, link: str) -> str:
    return (
        "<div style=\"font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;"
        'max-width:520px;margin:0 auto;padding:32px 24px;color:#1f2937">'
        f'<h1 style="font-size:20px;margin:0 0 16px">{escape(title)}</h1>'
        f'<p style="line-height:1.7;color:#4b5563;margin:0 0 24px">{body}</p>'
        f'<a href="{escape(link)}" style="display:inline-block;background:#111827;'
        "color:#fff;text-decoration:none;padding:11px 22px;border-radius:8px;"
        f'font-size:14px">{escape(action)}</a>'
        '<p style="margin:28px 0 0;font-size:12px;color:#9ca3af;line-height:1.6">'
        "如果不是你本人操作，忽略这封邮件即可。</p>"
        '<p style="margin:8px 0 0;font-size:12px;color:#9ca3af;'
        f'word-break:break-all">{escape(link)}</p>'
        "</div>"
    )


async def send_verification(*, to: str, link: str) -> None:
    await send_mail(
        to=to,
        subject="验证你的 XING 邮箱",
        text=f"点击下面的链接完成邮箱验证（24 小时内有效）：\n\n{link}\n",
        html=_wrap("验证邮箱", "点击下面的按钮完成验证，链接 24 小时内有效。", "验证邮箱", link),
    )


async def send_password_reset(*, to: str, link: str) -> None:
    await send_mail(
        to=to,
        subject="重置你的 XING 密码",
        text=f"点击下面的链接设置新密码（1 小时内有效）：\n\n{link}\n",
        html=_wrap("重置密码", "点击下面的按钮设置新密码，链接 1 小时内有效。", "重置密码", link),
    )


async def send_workspace_invite(*, to: str, workspace_name: str, inviter: str, link: str) -> None:
    await send_mail(
        to=to,
        subject=f"{inviter} 邀请你加入「{workspace_name}」",
        text=(
            f"{inviter} 邀请你加入工作区「{workspace_name}」。\n\n"
            f"点击下面的链接接受邀请（7 天内有效）：\n\n{link}\n"
        ),
        html=_wrap(
            "工作区邀请",
            f"{escape(inviter)} 邀请你加入「{escape(workspace_name)}」。链接 7 天内有效。",
            "接受邀请",
            link,
        ),
    )
