import asyncio
import smtplib
from email.message import EmailMessage
from typing import cast

from app.core.config import (
    SMTP_FROM,
    SMTP_HOST,
    SMTP_PASS,
    SMTP_PORT,
    SMTP_SECURE,
    SMTP_TIMEOUT_SECONDS,
    SMTP_USER,
    is_smtp_configured,
)


class EmailDeliveryError(Exception):
    pass


class EmailService:
    async def send_local_auth_code(self, *, to_email: str, code: str, scene: str) -> None:
        if not is_smtp_configured():
            raise EmailDeliveryError("SMTP is not configured")

        smtp_host = cast(str | None, SMTP_HOST)
        smtp_user = cast(str | None, SMTP_USER)
        smtp_pass = cast(str | None, SMTP_PASS)
        smtp_from = cast(str | None, SMTP_FROM)
        if not smtp_host or not smtp_user or not smtp_pass or not smtp_from:
            raise EmailDeliveryError("SMTP is not configured")

        subject, intro = self._message_content(scene)
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = smtp_from
        message["To"] = to_email
        message.set_content(
            "\n".join(
                [
                    intro,
                    "",
                    f"验证码：{code}",
                    "有效期：10 分钟",
                    "如果这不是你本人操作，请忽略这封邮件。",
                ]
            )
        )

        try:
            if SMTP_SECURE:
                await asyncio.to_thread(
                    self._send_smtp_ssl, smtp_host, smtp_user, smtp_pass, message
                )
            else:
                await asyncio.to_thread(
                    self._send_smtp_starttls, smtp_host, smtp_user, smtp_pass, message
                )
        except (OSError, smtplib.SMTPException) as exc:
            raise EmailDeliveryError("Failed to send email") from exc

    async def send_sos_record(
        self,
        *,
        to_email: str,
        blind_user_name: str,
        created_at: str,
        latitude: float | None,
        longitude: float | None,
        accuracy_meters: float | None,
        battery_level: float | None,
        is_charging: bool | None,
    ) -> None:
        if not is_smtp_configured():
            raise EmailDeliveryError("SMTP is not configured")

        smtp_host = cast(str | None, SMTP_HOST)
        smtp_user = cast(str | None, SMTP_USER)
        smtp_pass = cast(str | None, SMTP_PASS)
        smtp_from = cast(str | None, SMTP_FROM)
        if not smtp_host or not smtp_user or not smtp_pass or not smtp_from:
            raise EmailDeliveryError("SMTP is not configured")

        location_url = None
        if latitude is not None and longitude is not None:
            location_url = f"https://maps.google.com/?q={latitude},{longitude}"
        battery_text = "未知" if battery_level is None else f"{round(battery_level * 100)}%"
        charging_text = "未知" if is_charging is None else ("充电中" if is_charging else "未充电")
        accuracy_text = "未知" if accuracy_meters is None else f"约 {round(accuracy_meters)} 米"

        message = EmailMessage()
        message["Subject"] = f"【领航助手】SOS 求助记录 - {blind_user_name}"
        message["From"] = smtp_from
        message["To"] = to_email
        message.set_content(
            "\n".join(
                [
                    f"{blind_user_name} 于 {created_at} 触发 SOS。",
                    "",
                    "位置：",
                    location_url or "未能获取定位。",
                    "",
                    f"电量：{battery_text}",
                    f"定位精度：{accuracy_text}",
                    f"设备状态：{charging_text}",
                    "",
                    "请打开领航助手 App 查看并确认。",
                    "本邮件用于记录和备份，不保证实时送达。",
                ]
            )
        )

        try:
            if SMTP_SECURE:
                await asyncio.to_thread(
                    self._send_smtp_ssl, smtp_host, smtp_user, smtp_pass, message
                )
            else:
                await asyncio.to_thread(
                    self._send_smtp_starttls, smtp_host, smtp_user, smtp_pass, message
                )
        except (OSError, smtplib.SMTPException) as exc:
            raise EmailDeliveryError("Failed to send email") from exc

    def _send_smtp_ssl(
        self, host: str, user: str, password: str, message: EmailMessage
    ) -> None:
        with smtplib.SMTP_SSL(host, SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS) as client:
            client.login(user, password)
            client.send_message(message)

    def _send_smtp_starttls(
        self, host: str, user: str, password: str, message: EmailMessage
    ) -> None:
        with smtplib.SMTP(host, SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS) as client:
            client.starttls()
            client.login(user, password)
            client.send_message(message)

    def _message_content(self, scene: str) -> tuple[str, str]:
        if scene == "verify_email":
            return "Globi 邮箱验证", "你正在验证 Globi 家属账号邮箱。"
        if scene == "reset_password":
            return "Globi 重置密码", "你正在重置 Globi 家属账号密码。"
        return "Globi 验证码", "你正在进行 Globi 账号安全操作。"
