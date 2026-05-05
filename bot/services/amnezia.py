"""
AmneziaWG integration — мульти-серверная версия.

На каждом VPN-сервере должен стоять awg (форк WireGuard с обфускацией).
Сервис умеет работать с произвольным количеством серверов — каждый описан
объектом Server из БД.

  - генерирует ключи/адрес клиенту
  - по SSH дописывает пир в конфиг
  - применяет изменения через `awg syncconf`
  - собирает клиентский .conf с параметрами обфускации
  - умеет удалять пир, ставить AmneziaWG, проверять подключение

ВАЖНО: SSH-авторизация — рекомендуется по ключу. Пароль поддерживается
для первичной настройки.
"""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import logging
import os
import re
import secrets
from dataclasses import dataclass
from typing import Iterable

import paramiko

from bot.database.models import Server

logger = logging.getLogger(__name__)


# --------- wg-ключи (без установки wireguard-tools локально) ----------

try:  # nacl — обычно тянется как зависимость paramiko
    from nacl.public import PrivateKey
    _HAS_NACL = True
except Exception:  # pragma: no cover
    _HAS_NACL = False


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def generate_keypair() -> tuple[str, str]:
    """Возвращает (private_key_b64, public_key_b64) для WireGuard/AmneziaWG."""
    if _HAS_NACL:
        sk = PrivateKey.generate()
        return _b64(bytes(sk)), _b64(bytes(sk.public_key))

    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives import serialization

    sk = X25519PrivateKey.generate()
    priv = sk.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub = sk.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return _b64(priv), _b64(pub)


def generate_preshared_key() -> str:
    return _b64(secrets.token_bytes(32))


# --------- адреса ----------

def next_address(used: Iterable[str], subnet: str = "10.8.0.0/24", reserved: set[int] | None = None) -> str:
    """Выдаёт следующий свободный /32 в подсети. .1 обычно сервер, .0/.255 резерв."""
    reserved = reserved or {0, 1, 255}
    used_last = {int(ipaddress.ip_address(a.split("/")[0]).packed[-1]) for a in used if a}
    net = ipaddress.ip_network(subnet)
    for host in net.hosts():
        last = int(host.packed[-1])
        if last in reserved or last in used_last:
            continue
        return f"{host}/32"
    raise RuntimeError("Подсеть AmneziaWG исчерпана")


# --------- AmneziaWG параметры обфускации ----------

@dataclass
class ObfuscationParams:
    jc: int = 4
    jmin: int = 40
    jmax: int = 70
    s1: int = 50
    s2: int = 100
    h1: int = 1
    h2: int = 2
    h3: int = 3
    h4: int = 4

    def as_lines(self) -> str:
        return (
            f"Jc = {self.jc}\n"
            f"Jmin = {self.jmin}\n"
            f"Jmax = {self.jmax}\n"
            f"S1 = {self.s1}\n"
            f"S2 = {self.s2}\n"
            f"H1 = {self.h1}\n"
            f"H2 = {self.h2}\n"
            f"H3 = {self.h3}\n"
            f"H4 = {self.h4}\n"
        )

    @classmethod
    def from_server_config(cls, raw: str) -> "ObfuscationParams":
        p = cls()
        for key in ("Jc", "Jmin", "Jmax", "S1", "S2", "H1", "H2", "H3", "H4"):
            m = re.search(rf"^\s*{key}\s*=\s*(\d+)", raw, re.MULTILINE)
            if m:
                setattr(p, key.lower(), int(m.group(1)))
        return p


# --------- SSH ----------

class SSHClient:
    """Тонкая обёртка над paramiko.SSHClient с async-интерфейсом, привязанная к Server."""

    def __init__(self, server: Server) -> None:
        self.server = server
        self._client: paramiko.SSHClient | None = None

    async def _connect(self) -> paramiko.SSHClient:
        if self._client and self._client.get_transport() and self._client.get_transport().is_active():
            return self._client

        srv = self.server

        def _sync() -> paramiko.SSHClient:
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            kwargs = dict(
                hostname=srv.host,
                port=srv.ssh_port,
                username=srv.ssh_user,
                timeout=30,
                banner_timeout=30,
                auth_timeout=30,
            )
            auth_kind = (srv.ssh_auth or "key").lower()
            if auth_kind == "key" and srv.ssh_key_path and os.path.exists(srv.ssh_key_path):
                kwargs["key_filename"] = srv.ssh_key_path
            elif auth_kind == "password" and srv.ssh_password:
                kwargs["password"] = srv.ssh_password
                kwargs["look_for_keys"] = False
                kwargs["allow_agent"] = False
            else:
                raise RuntimeError(
                    f"Сервер id={srv.id} ({srv.host}): не задан SSH-ключ или пароль "
                    f"(ssh_auth={srv.ssh_auth})"
                )
            client.connect(**kwargs)
            # Keepalive — чтобы SSH не отваливался при долгих apt-операциях
            tr = client.get_transport()
            if tr is not None:
                tr.set_keepalive(30)  # пакет каждые 30с
            return client

        self._client = await asyncio.to_thread(_sync)
        return self._client

    async def run(self, cmd: str, *, check: bool = True, timeout: int = 30) -> tuple[int, str, str]:
        client = await self._connect()

        def _exec() -> tuple[int, str, str]:
            stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
            out = stdout.read().decode("utf-8", errors="replace")
            err = stderr.read().decode("utf-8", errors="replace")
            rc = stdout.channel.recv_exit_status()
            return rc, out, err

        rc, out, err = await asyncio.to_thread(_exec)
        if check and rc != 0:
            raise RuntimeError(f"SSH `{cmd}` → rc={rc} stderr={err.strip()}")
        return rc, out, err

    async def read_file(self, path: str) -> str:
        rc, out, err = await self.run(f"cat {path}", check=False)
        if rc != 0:
            raise FileNotFoundError(f"{path}: {err.strip()}")
        return out

    async def write_file(self, path: str, content: str, *, mode: str = "0600") -> None:
        tmp = f"{path}.tmp.{secrets.token_hex(6)}"
        escaped = content.replace("\\", "\\\\").replace("$", "\\$").replace("`", "\\`")
        cmd = (
            f"bash -c 'umask 077 && cat > {tmp} <<\"EOF_AWG_CONF\"\n{escaped}\nEOF_AWG_CONF\n"
            f"chmod {mode} {tmp} && mv {tmp} {path}'"
        )
        await self.run(cmd)

    async def close(self) -> None:
        if self._client:
            await asyncio.to_thread(self._client.close)
            self._client = None


# --------- Сервис ----------

class AmneziaService:
    """Высокоуровневый API для одного VPN-сервера."""

    def __init__(self, server: Server) -> None:
        self.server = server
        self.ssh = SSHClient(server)

    # ----- серверные данные -----

    async def get_server_public_key(self) -> str:
        raw = await self.ssh.read_file(self.server.awg_config_path)
        m = re.search(r"^\s*PrivateKey\s*=\s*(\S+)", raw, re.MULTILINE)
        if not m:
            raise RuntimeError("В awg0.conf не найден PrivateKey сервера")
        priv_b64 = m.group(1)
        if _HAS_NACL:
            from nacl.public import PrivateKey as NaclPriv
            pk = NaclPriv(base64.b64decode(priv_b64))
            return _b64(bytes(pk.public_key))
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
        sk = X25519PrivateKey.from_private_bytes(base64.b64decode(priv_b64))
        from cryptography.hazmat.primitives import serialization
        pub = sk.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return _b64(pub)

    async def get_obfuscation_params(self) -> ObfuscationParams:
        raw = await self.ssh.read_file(self.server.awg_config_path)
        return ObfuscationParams.from_server_config(raw)

    # ----- управление пирами -----

    async def add_peer(self, *, name: str, public_key: str, preshared_key: str, address: str) -> None:
        raw = await self.ssh.read_file(self.server.awg_config_path)
        peer_block = (
            f"\n# BEGIN_PEER {name}\n"
            f"[Peer]\n"
            f"PublicKey = {public_key}\n"
            f"PresharedKey = {preshared_key}\n"
            f"AllowedIPs = {address}\n"
            f"# END_PEER {name}\n"
        )
        if f"# BEGIN_PEER {name}" in raw:
            logger.info("peer %s уже есть в конфиге сервера %s — пропускаю", name, self.server.host)
            return
        new_raw = raw.rstrip() + peer_block
        await self.ssh.write_file(self.server.awg_config_path, new_raw)
        await self._apply_config()

    async def remove_peer(self, name: str) -> None:
        raw = await self.ssh.read_file(self.server.awg_config_path)
        pattern = re.compile(
            rf"\n?# BEGIN_PEER {re.escape(name)}.*?# END_PEER {re.escape(name)}\n?",
            re.DOTALL,
        )
        new_raw, n = pattern.subn("\n", raw)
        if n == 0:
            logger.warning("peer %s не найден в конфиге сервера %s", name, self.server.host)
            return
        await self.ssh.write_file(self.server.awg_config_path, new_raw)
        await self._apply_config()

    async def _apply_config(self) -> None:
        iface = self.server.awg_interface
        cmd = f"awg syncconf {iface} <(awg-quick strip {iface})"
        rc, out, err = await self.ssh.run(f"bash -c '{cmd}'", check=False)
        if rc != 0:
            logger.warning("syncconf на %s failed (%s), делаю restart", self.server.host, err.strip())
            await self.ssh.run(f"systemctl restart awg-quick@{iface}")

    # ----- генерация клиентского конфига -----

    def build_client_conf(
        self,
        *,
        private_key: str,
        preshared_key: str,
        address: str,
        server_public_key: str,
        obf: ObfuscationParams,
    ) -> str:
        allowed_ips = "0.0.0.0/0, ::/0"
        endpoint = self.server.awg_endpoint
        dns = self.server.awg_client_dns

        return (
            "[Interface]\n"
            f"PrivateKey = {private_key}\n"
            f"Address = {address}\n"
            f"DNS = {dns}\n"
            f"{obf.as_lines()}"
            "\n"
            "[Peer]\n"
            f"PublicKey = {server_public_key}\n"
            f"PresharedKey = {preshared_key}\n"
            f"AllowedIPs = {allowed_ips}\n"
            f"Endpoint = {endpoint}\n"
            "PersistentKeepalive = 25\n"
        )

    # ----- диагностика и установка -----

    async def test_connection(self) -> dict:
        """Возвращает dict с результатами тестов: SSH, AWG, конфиг.
        Не бросает исключений — упаковывает ошибки в результат."""
        result = {
            "ssh_ok": False,
            "awg_installed": False,
            "config_readable": False,
            "interface_up": False,
            "peer_count": 0,
            "error": None,
        }
        try:
            rc, out, _ = await self.ssh.run("echo ok", check=False, timeout=10)
            if rc != 0 or "ok" not in out:
                result["error"] = "SSH работает, но команды не выполняются"
                return result
            result["ssh_ok"] = True
        except Exception as exc:
            result["error"] = f"SSH: {exc}"
            return result

        # awg установлен?
        rc, out, _ = await self.ssh.run("which awg", check=False)
        result["awg_installed"] = rc == 0

        # конфиг читается?
        try:
            await self.ssh.read_file(self.server.awg_config_path)
            result["config_readable"] = True
        except Exception:
            pass

        # интерфейс поднят?
        rc, out, _ = await self.ssh.run(
            f"ip link show {self.server.awg_interface}", check=False
        )
        result["interface_up"] = rc == 0 and "UP" in out

        # количество пиров
        rc, out, _ = await self.ssh.run(
            f"awg show {self.server.awg_interface} peers 2>/dev/null | wc -l",
            check=False,
        )
        try:
            result["peer_count"] = int(out.strip())
        except Exception:
            pass

        return result

    async def _ssh_run_with_retry(
        self, cmd: str, *, timeout: int, max_retries: int = 3
    ) -> tuple[int, str, str]:
        """Run SSH с автоматическим переподключением если соединение умерло."""
        last_exc: Exception | None = None
        for attempt in range(max_retries):
            try:
                return await self.ssh.run(cmd, check=False, timeout=timeout)
            except Exception as exc:
                last_exc = exc
                # принудительно закрываем кэш и пересоздадим
                try:
                    await self.ssh.close()
                except Exception:
                    pass
                if attempt + 1 < max_retries:
                    await asyncio.sleep(3)
        raise last_exc if last_exc else RuntimeError("SSH retry exhausted")

    async def _wait_for_apt(self, log: list[str], max_wait_sec: int = 600) -> bool:
        """Опрашиваем сервер из Python — ждём пока освободится apt-lock.
        Каждая SSH-команда короткая (15с), при ошибке — переподключаемся."""
        msg = f"$ ждём пока освободится apt (до {max_wait_sec}s)"
        log.append(msg); logger.info("[provision %s] %s", self.server.host, msg)
        polled = 0
        consecutive_errors = 0
        while polled < max_wait_sec:
            try:
                rc, out, _ = await self._ssh_run_with_retry(
                    "if pgrep -x apt-get >/dev/null 2>&1 || pgrep -x unattended-upgr >/dev/null 2>&1; "
                    "then echo busy; else echo free; fi",
                    timeout=15,
                )
                consecutive_errors = 0
            except Exception as exc:
                consecutive_errors += 1
                msg = f"  {polled:>4}s: SSH ошибка #{consecutive_errors}: {exc}"
                log.append(msg); logger.warning("[provision %s] %s", self.server.host, msg)
                if consecutive_errors >= 5:
                    log.append(f"FAIL: 5 подряд ошибок SSH — сдаюсь")
                    return False
                await asyncio.sleep(10)
                polled += 10
                continue
            status = (out or "").strip()
            if status == "free":
                msg = f"apt свободен (после {polled}s)"
                log.append(msg); logger.info("[provision %s] %s", self.server.host, msg)
                return True
            msg = f"  {polled:>4}s: apt busy, ждём 5с…"
            log.append(msg); logger.info("[provision %s] %s", self.server.host, msg)
            await asyncio.sleep(5)
            polled += 5
        log.append(f"FAIL: apt всё ещё занят после {max_wait_sec}s")
        return False

    async def install_amneziawg(self) -> tuple[bool, str]:
        """Ставит AmneziaWG через PPA на Ubuntu. Возвращает (success, log).

        Все долгие команды разбиты на короткие SSH-вызовы. Внутренний цикл ожидания
        cloud-init работает на стороне Python (опрос каждые 5 секунд) — это обходит
        проблему буферизации stdout у `bash -c 'while ...'` через SSH без PTY.
        """
        log_lines: list[str] = []

        # 0a. Принудительно прибиваем cloud-init и unattended-upgrades — они могут
        #     держать apt-lock 5-15 минут на свежем VPS, что замедляет Provision до часа.
        msg = "$ убираем cloud-init / unattended-upgrades, чтобы освободить apt"
        log_lines.append(msg); logger.info("[provision %s] %s", self.server.host, msg)
        kill_cmd = (
            "(systemctl stop unattended-upgrades.service apt-daily.service apt-daily-upgrade.service "
            "cloud-init.service cloud-final.service 2>/dev/null; "
            "pkill -9 unattended-upgr 2>/dev/null; "
            "pkill -9 apt-get 2>/dev/null; "
            "pkill -9 dpkg 2>/dev/null; "
            "sleep 2; "
            "rm -f /var/lib/apt/lists/lock /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock 2>/dev/null; "
            "dpkg --configure -a 2>/dev/null | tail -3; "
            "echo APT_RELEASED) || true"
        )
        try:
            rc, out, _ = await self._ssh_run_with_retry(kill_cmd, timeout=60)
            log_lines.append(f"  → {out.strip()[-200:]}")
        except Exception as exc:
            log_lines.append(f"  → не получилось убить cloud-init: {exc} (продолжаем)")

        # 0b. Если что-то ещё держит lock — ждём кратко
        if not await self._wait_for_apt(log_lines, max_wait_sec=120):
            return False, "\n".join(log_lines)

        # Дальнейшие apt-команды — каждая отдельным SSH-запросом
        steps = [
            (
                "apt update",
                "DEBIAN_FRONTEND=noninteractive apt-get -y "
                "-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "
                "update 2>&1",
                300,
            ),
            (
                "install software-properties-common",
                "DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a "
                "apt-get -y install software-properties-common ca-certificates curl 2>&1",
                300,
            ),
            (
                "add ppa amnezia",
                "DEBIAN_FRONTEND=noninteractive add-apt-repository -y ppa:amnezia/ppa 2>&1",
                300,
            ),
            (
                "apt update (после ppa)",
                "DEBIAN_FRONTEND=noninteractive apt-get -y update 2>&1",
                300,
            ),
            (
                "install amneziawg",
                "DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a "
                "apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "
                "install amneziawg amneziawg-tools 2>&1",
                900,
            ),
            (
                "enable ip_forward",
                "sysctl -w net.ipv4.ip_forward=1 && "
                "( grep -q '^net.ipv4.ip_forward' /etc/sysctl.conf || "
                "echo 'net.ipv4.ip_forward=1' >> /etc/sysctl.conf ) && echo OK",
                30,
            ),
        ]
        for name, cmd, timeout in steps:
            msg = f"\n$ {name} (timeout {timeout}s)"
            log_lines.append(msg); logger.info("[provision %s] %s", self.server.host, msg.strip())
            # перед каждой apt-командой ещё раз ждём, что lock свободен
            if name.startswith("apt") or name.startswith("install") or name.startswith("add ppa"):
                if not await self._wait_for_apt(log_lines, max_wait_sec=120):
                    return False, "\n".join(log_lines)
            try:
                rc, out, err = await self.ssh.run(cmd, check=False, timeout=timeout)
            except Exception as exc:
                msg = f"FAIL exception: {exc}"
                log_lines.append(msg); logger.error("[provision %s] %s", self.server.host, msg)
                return False, "\n".join(log_lines)
            tail = (out.strip()[-1500:] if out else "")
            if tail:
                log_lines.append(tail)
                logger.info("[provision %s] step '%s' rc=%s, output (last 200 chars): %s",
                            self.server.host, name, rc, tail[-200:])
            if err.strip():
                log_lines.append(f"stderr: {err.strip()[-500:]}")
            if rc != 0:
                msg = f"rc={rc}, шаг '{name}' упал"
                log_lines.append(msg); logger.error("[provision %s] %s", self.server.host, msg)
                return False, "\n".join(log_lines)
        log_lines.append("\n=== install: всё ОК ===")
        logger.info("[provision %s] === install ALL OK ===", self.server.host)
        return True, "\n".join(log_lines)

    async def provision(self) -> tuple[bool, str]:
        """Полная настройка AmneziaWG на сервере с нуля.

        Делает по шагам:
          1. apt install amneziawg + amneziawg-tools (через install_amneziawg)
          2. Генерирует приватный ключ сервера (если конфига ещё нет)
          3. Создаёт /etc/amnezia/amneziawg/awg0.conf
          4. Включает форвардинг IPv4
          5. Открывает UDP-порт в UFW (если установлен)
          6. Поднимает awg-quick@<iface> через systemctl
          7. Финальная проверка test_connection

        Идемпотентна: если конфиг уже есть, не перезаписывает.
        """
        log: list[str] = []

        # принудительно сбрасываем кэшированное SSH-соединение —
        # старое после Test connection могло зависнуть
        try:
            await self.ssh.close()
        except Exception:
            pass

        # 1. Install
        log.append("===== 1/6: Установка AmneziaWG =====")
        ok, install_log = await self.install_amneziawg()
        log.append(install_log)
        if not ok:
            return False, "\n".join(log)

        # 2. Сетевой интерфейс по умолчанию (для NAT)
        log.append("\n===== 2/6: Определяем дефолтный сетевой интерфейс =====")
        rc, out, _ = await self.ssh.run(
            "ip -4 route show default | awk '{print $5; exit}'", check=False
        )
        default_iface = out.strip() or "eth0"
        log.append(f"default interface: {default_iface}")

        # 3. Генерация ключа + конфига (если ещё нет)
        log.append("\n===== 3/6: Генерация ключа и конфига =====")
        cfg_path = self.server.awg_config_path
        rc, _, _ = await self.ssh.run(f"test -f {cfg_path}", check=False)
        cfg_exists = rc == 0

        if cfg_exists:
            log.append(f"конфиг {cfg_path} уже существует — оставляем как есть")
        else:
            # генерируем приватный ключ через awg
            rc, priv_out, err = await self.ssh.run("awg genkey", check=False)
            if rc != 0:
                log.append(f"awg genkey failed: {err}")
                return False, "\n".join(log)
            server_priv = priv_out.strip()

            # подсеть и порт сервера
            subnet = self.server.awg_subnet or "10.8.0.0/24"
            try:
                net = ipaddress.ip_network(subnet)
                server_addr = f"{next(net.hosts())}/{net.prefixlen}"  # первый хост — серверный IP
            except Exception as exc:
                log.append(f"невалидная подсеть {subnet}: {exc}")
                return False, "\n".join(log)

            # порт из endpoint (например, "1.2.3.4:51820")
            try:
                listen_port = int(self.server.awg_endpoint.rsplit(":", 1)[-1])
            except Exception:
                listen_port = 51820

            config_text = (
                f"[Interface]\n"
                f"PrivateKey = {server_priv}\n"
                f"Address = {server_addr}\n"
                f"ListenPort = {listen_port}\n"
                f"\n"
                f"# AmneziaWG обфускация\n"
                f"Jc = 4\n"
                f"Jmin = 40\n"
                f"Jmax = 70\n"
                f"S1 = 50\n"
                f"S2 = 100\n"
                f"H1 = 1113905447\n"
                f"H2 = 1473117892\n"
                f"H3 = 1928132336\n"
                f"H4 = 1626130754\n"
                f"\n"
                f"PostUp = iptables -A FORWARD -i %i -j ACCEPT; "
                f"iptables -t nat -A POSTROUTING -o {default_iface} -j MASQUERADE\n"
                f"PostDown = iptables -D FORWARD -i %i -j ACCEPT; "
                f"iptables -t nat -D POSTROUTING -o {default_iface} -j MASQUERADE\n"
            )

            # пишем конфиг
            await self.ssh.run(f"mkdir -p $(dirname {cfg_path}) && chmod 700 $(dirname {cfg_path})")
            await self.ssh.write_file(cfg_path, config_text, mode="0600")
            log.append(f"создан {cfg_path}")
            log.append(f"  → подсеть: {subnet}, серверный адрес: {server_addr}, порт: {listen_port}")

        # 4. IPv4 forwarding (на всякий, install_amneziawg уже делал)
        log.append("\n===== 4/6: Включаем IPv4 forwarding =====")
        await self.ssh.run("sysctl -w net.ipv4.ip_forward=1", check=False)

        # 5. UFW (если установлен) — открыть UDP-порт
        log.append("\n===== 5/6: UFW =====")
        try:
            listen_port = int(self.server.awg_endpoint.rsplit(":", 1)[-1])
        except Exception:
            listen_port = 51820
        rc, _, _ = await self.ssh.run("command -v ufw", check=False)
        if rc == 0:
            await self.ssh.run(f"ufw allow {listen_port}/udp", check=False)
            log.append(f"открыт UDP-порт {listen_port} в UFW")
        else:
            log.append("UFW не установлен — пропускаю")

        # 6. Поднимаем интерфейс
        log.append("\n===== 6/6: Запуск awg-quick =====")
        iface = self.server.awg_interface
        # на случай, если уже был запущен — рестартим, чтобы подхватил свежий конфиг
        rc, out, err = await self.ssh.run(
            f"systemctl enable --now awg-quick@{iface}",
            check=False, timeout=30,
        )
        if rc != 0:
            # пробуем рестарт (если сервис уже был, enable иногда фейлит)
            rc2, out2, err2 = await self.ssh.run(
                f"systemctl restart awg-quick@{iface}",
                check=False, timeout=30,
            )
            if rc2 != 0:
                log.append(f"FAIL systemctl: {err or out} | restart: {err2 or out2}")
                return False, "\n".join(log)
            log.append(f"awg-quick@{iface} перезапущен")
        else:
            log.append(f"awg-quick@{iface} запущен и в автозагрузке")

        # 7. Проверка
        rc, status_out, _ = await self.ssh.run(
            f"systemctl is-active awg-quick@{iface}", check=False
        )
        is_active = status_out.strip() == "active"
        log.append(f"\n===== Готово =====")
        log.append(f"awg-quick@{iface} status: {status_out.strip()}")

        return is_active, "\n".join(log)


# --------- Реестр сервисов: кэш по server_id ----------

_services: dict[int, AmneziaService] = {}


def get_service(server: Server) -> AmneziaService:
    """Возвращает закэшированный AmneziaService для данного Server.
    Кэш переиспользует SSH-соединение между вызовами."""
    svc = _services.get(server.id)
    if (
        svc is None
        or svc.server.host != server.host
        or svc.server.ssh_port != server.ssh_port
        or svc.server.ssh_user != server.ssh_user
        or svc.server.ssh_auth != server.ssh_auth
        or svc.server.ssh_password != server.ssh_password
        or svc.server.ssh_key_path != server.ssh_key_path
    ):
        # инвалидируем если изменились ключевые поля
        svc = AmneziaService(server)
        _services[server.id] = svc
    else:
        # обновляем ссылку на актуальный объект Server (в нём могли измениться endpoint/dns)
        svc.server = server
    return svc


def invalidate_service(server_id: int) -> None:
    """Удаляет закэшированный сервис (полезно после удаления/изменения сервера)."""
    svc = _services.pop(server_id, None)
    if svc:
        # async close в синхронной функции — закроем при следующем GC, не страшно
        try:
            if svc.ssh._client:
                svc.ssh._client.close()
        except Exception:
            pass
