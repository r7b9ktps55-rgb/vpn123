#!/usr/bin/env bash
# install_amneziawg.sh — ставит AmneziaWG на Ubuntu 24.04 (тестировано на чистом сервере).
# Запускать ОТ ROOT: bash install_amneziawg.sh
set -euo pipefail

AWG_INTERFACE="${AWG_INTERFACE:-awg0}"
AWG_PORT="${AWG_PORT:-51820}"
AWG_SUBNET="${AWG_SUBNET:-10.8.0.1/24}"

echo "==> 1/8 Обновляю пакеты и ставлю зависимости"
apt-get update -y
apt-get install -y software-properties-common curl iptables-persistent resolvconf

echo "==> 2/8 Добавляю репозиторий AmneziaWG"
add-apt-repository -y ppa:amnezia/ppa
apt-get update -y

echo "==> 3/8 Ставлю amneziawg + amneziawg-tools"
apt-get install -y amneziawg amneziawg-tools

echo "==> 4/8 Включаю ip_forward"
sed -i 's|^#\?net\.ipv4\.ip_forward.*|net.ipv4.ip_forward=1|' /etc/sysctl.conf
sysctl -p

echo "==> 5/8 Генерирую ключи сервера"
mkdir -p /etc/amnezia/amneziawg
cd /etc/amnezia/amneziawg
umask 077
awg genkey | tee privatekey | awg pubkey > publickey
SERVER_PRIV=$(cat privatekey)
SERVER_PUB=$(cat publickey)

echo "==> 6/8 Определяю сетевой интерфейс для NAT"
WAN_IF=$(ip route show default | awk '/default/ {print $5; exit}')
echo "WAN interface: $WAN_IF"

echo "==> 7/8 Пишу ${AWG_INTERFACE}.conf"
cat > /etc/amnezia/amneziawg/${AWG_INTERFACE}.conf <<EOF
[Interface]
Address = ${AWG_SUBNET}
ListenPort = ${AWG_PORT}
PrivateKey = ${SERVER_PRIV}

# Параметры обфускации AmneziaWG (стандартные)
Jc = 4
Jmin = 40
Jmax = 70
S1 = 50
S2 = 100
H1 = 1
H2 = 2
H3 = 3
H4 = 4

PostUp = iptables -A FORWARD -i %i -j ACCEPT; iptables -A FORWARD -o %i -j ACCEPT; iptables -t nat -A POSTROUTING -o ${WAN_IF} -j MASQUERADE
PostDown = iptables -D FORWARD -i %i -j ACCEPT; iptables -D FORWARD -o %i -j ACCEPT; iptables -t nat -D POSTROUTING -o ${WAN_IF} -j MASQUERADE
EOF

chmod 600 /etc/amnezia/amneziawg/${AWG_INTERFACE}.conf

echo "==> 8/8 Поднимаю и включаю в автозагрузку"
systemctl enable --now awg-quick@${AWG_INTERFACE}

echo ""
echo "=========================================="
echo " AmneziaWG готов."
echo " Интерфейс:      ${AWG_INTERFACE}"
echo " Порт:           ${AWG_PORT}/udp"
echo " Сеть:           ${AWG_SUBNET}"
echo " Public key:     ${SERVER_PUB}"
echo "=========================================="
echo ""
echo "Не забудь открыть UDP-порт в фаерволе:"
echo "   ufw allow ${AWG_PORT}/udp"
echo ""
echo "Проверить статус:"
echo "   awg show"
