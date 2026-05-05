#!/usr/bin/env bash
# Генерирует SSH-ключ на твоей локальной машине и копирует public на сервер.
# Запускать У СЕБЯ (Mac/Linux), не на сервере.
set -euo pipefail

KEY_PATH="${KEY_PATH:-$HOME/.ssh/vpn_bot_ed25519}"
SERVER_USER="${SERVER_USER:-root}"
SERVER_HOST="${SERVER_HOST:-45.61.135.163}"

if [[ ! -f "$KEY_PATH" ]]; then
  echo "==> Генерю SSH-ключ в $KEY_PATH"
  ssh-keygen -t ed25519 -C "vpn_bot@ondollar_bot" -f "$KEY_PATH" -N ""
fi

echo "==> Копирую публичный ключ на ${SERVER_USER}@${SERVER_HOST} (нужен пароль root — один раз)"
ssh-copy-id -i "${KEY_PATH}.pub" "${SERVER_USER}@${SERVER_HOST}"

echo ""
echo "==> Готово. Теперь в .env укажи:"
echo "    VPN_SSH_KEY_PATH=${KEY_PATH}"
echo "    VPN_SSH_PASSWORD="
echo ""
echo "Проверь подключение без пароля:"
echo "    ssh -i ${KEY_PATH} ${SERVER_USER}@${SERVER_HOST} 'uptime'"
echo ""
echo "Как убедишься что ключ работает — ОБЯЗАТЕЛЬНО выключи вход по паролю:"
echo "    ssh ${SERVER_USER}@${SERVER_HOST} 'sed -i s/^#\\\?PasswordAuthentication.*/PasswordAuthentication\\ no/ /etc/ssh/sshd_config && systemctl restart ssh'"
