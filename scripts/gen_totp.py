"""Генератор TOTP-секрета для двухфакторки веб-админки.

Запуск (на сервере):
    cd /opt/vpn_bot
    .venv/bin/python scripts/gen_totp.py

Скрипт:
    1. Сгенерирует случайный base32-секрет
    2. Покажет строку для .env (ADMIN_WEB_TOTP_SECRET=...)
    3. Покажет otpauth:// URI и QR-код в терминале
    4. Сохранит QR в /tmp/admin_totp_qr.png

Дальше:
    1. Сосканируй QR в Google Authenticator / Authy / 1Password
    2. Допиши строку из шага 1 в /opt/vpn_bot/.env
    3. systemctl restart vpn-admin
    4. На /login появится поле «Код из аутентификатора»
"""
from __future__ import annotations

import sys
from pathlib import Path

import pyotp
import qrcode

LABEL = "VPN Admin"
ISSUER = "VPN Bot"
QR_PNG = "/tmp/admin_totp_qr.png"


def main() -> int:
    secret = pyotp.random_base32()
    totp = pyotp.TOTP(secret)
    uri = totp.provisioning_uri(name=LABEL, issuer_name=ISSUER)

    bar = "=" * 64
    print()
    print(bar)
    print("СЕКРЕТ ДЛЯ .env (скопируй строку ЦЕЛИКОМ):")
    print(bar)
    print(f"ADMIN_WEB_TOTP_SECRET={secret}")
    print()
    print(bar)
    print("Если QR не сканируется — введи в приложении вручную:")
    print(bar)
    print(f"Аккаунт : {LABEL}")
    print(f"Издатель: {ISSUER}")
    print(f"Ключ    : {secret}")
    print(f"Тип     : Time-based (TOTP), 6 цифр, 30 секунд, SHA-1")
    print()
    print(bar)
    print("QR-код для Google Authenticator / Authy / 1Password:")
    print(bar)
    qr = qrcode.QRCode(border=1)
    qr.add_data(uri)
    qr.make(fit=True)
    qr.print_ascii(invert=True)

    # PNG на случай, если терминал кривой
    try:
        img = qrcode.make(uri)
        img.save(QR_PNG)
        print(f"Также сохранено в {QR_PNG}")
    except Exception as exc:
        print(f"(не удалось сохранить PNG: {exc})", file=sys.stderr)

    print()
    print(bar)
    print("ДАЛЬШЕ:")
    print(bar)
    print("1. Сосканируй QR (или введи ключ вручную) в Google Authenticator")
    print("   или Authy, или 1Password, или Bitwarden — любой TOTP-клиент.")
    print("2. Открой /opt/vpn_bot/.env и добавь/замени строку:")
    print(f"     ADMIN_WEB_TOTP_SECRET={secret}")
    print("3. Перезапусти админку:")
    print("     systemctl restart vpn-admin")
    print("4. На странице входа появится поле «Код из аутентификатора».")
    print("5. ВАЖНО: сохрани этот секрет в надёжном месте (менеджер паролей)")
    print("   на случай переустановки или потери телефона. Без него зайти")
    print("   будет нельзя — только удалив строку из .env вручную.")
    print(bar)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
