#!/usr/bin/env python3
"""Create the installer's VLESS/XHTTP/REALITY inbound and its `out` client."""

from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import json
import os
import pathlib
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import urllib.parse
import urllib.request
import uuid

TAG = "vps-tune-xhttp-reality-443"
REMARK = "vps-tune XHTTP REALITY"
EMAIL = "out"
BACKUP_DIR = pathlib.Path("/var/backups/vps-tune/xui-xhttp")
DB_CANDIDATES = (
    pathlib.Path("/etc/x-ui/x-ui.db"),
    pathlib.Path("/etc/3x-ui/x-ui.db"),
    pathlib.Path("/usr/local/x-ui/x-ui.db"),
    pathlib.Path("/usr/local/3x-ui/x-ui.db"),
)
XRAY_CANDIDATES = (
    pathlib.Path("/usr/local/x-ui/bin/xray-linux-amd64"),
    pathlib.Path("/usr/local/3x-ui/bin/xray-linux-amd64"),
    pathlib.Path("/usr/local/x-ui/bin/xray"),
    pathlib.Path("/usr/local/3x-ui/bin/xray"),
)


class SetupError(RuntimeError):
    pass


def command(args: list[str], timeout: int = 180, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if check and result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise SetupError(f"{' '.join(args)}: {detail}")
    return result


def xui_service() -> str:
    for candidate in ("x-ui.service", "3x-ui.service", "3xui.service"):
        if command(["systemctl", "cat", candidate], check=False).returncode == 0:
            return candidate
    raise SetupError("не найден systemd-сервис x-ui / 3x-ui")


def xui_database() -> pathlib.Path:
    for path in DB_CANDIDATES:
        if path.is_file():
            return path
    raise SetupError("не найдена база SQLite 3x-ui")


def xray_binary() -> pathlib.Path:
    for path in XRAY_CANDIDATES:
        if path.is_file() and os.access(path, os.X_OK):
            return path
    found = shutil.which("xray")
    if found:
        return pathlib.Path(found)
    for entry in pathlib.Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            executable = pathlib.Path(os.readlink(entry / "exe")).resolve()
            if "xray" in executable.name.lower() and executable.is_file():
                return executable
        except OSError:
            continue
    raise SetupError("не найден исполняемый файл Xray для генерации REALITY-ключей")


def generate_reality_keys(xray: pathlib.Path) -> tuple[str, str]:
    result = command([str(xray), "x25519"], timeout=20)
    private = re.search(r"(?im)^\s*PrivateKey:\s*(\S+)\s*$", result.stdout)
    public = re.search(r"(?im)^\s*Password(?:\s*\(PublicKey\))?:\s*(\S+)\s*$", result.stdout)
    if not private or not public:
        raise SetupError("Xray не вернул PrivateKey/Password для пары REALITY")
    return private.group(1), public.group(1)


def runtime_config() -> pathlib.Path:
    for entry in pathlib.Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            args = [item for item in (entry / "cmdline").read_bytes().decode(errors="replace").split("\0") if item]
            executable = pathlib.Path(os.readlink(entry / "exe"))
            if "xray" not in executable.name.lower():
                continue
            for index, item in enumerate(args[:-1]):
                if item in ("-c", "-config", "--config"):
                    candidate = pathlib.Path(args[index + 1])
                    if not candidate.is_absolute():
                        candidate = pathlib.Path(os.readlink(entry / "cwd")) / candidate
                    if candidate.is_file():
                        return candidate.resolve()
                if item.startswith(("--config=", "-c=")):
                    candidate = pathlib.Path(item.split("=", 1)[1])
                    if not candidate.is_absolute():
                        candidate = pathlib.Path(os.readlink(entry / "cwd")) / candidate
                    if candidate.is_file():
                        return candidate.resolve()
        except OSError:
            continue
    for candidate in (
        pathlib.Path("/usr/local/x-ui/bin/config.json"),
        pathlib.Path("/usr/local/3x-ui/bin/config.json"),
    ):
        if candidate.is_file():
            return candidate
    raise SetupError("не найден runtime config.json Xray для первичной настройки xrayTemplateConfig")


def backup_database(path: pathlib.Path) -> pathlib.Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(BACKUP_DIR, 0o700)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target_path = BACKUP_DIR / f"x-ui.db.{stamp}.bak"
    source = sqlite3.connect(str(path), timeout=30)
    target = sqlite3.connect(str(target_path))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    os.chmod(target_path, 0o600)
    old = sorted(BACKUP_DIR.glob("x-ui.db.*.bak"), key=lambda item: item.stat().st_mtime, reverse=True)
    for item in old[12:]:
        item.unlink()
    return target_path


def table_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}


def insert_available(connection: sqlite3.Connection, table: str, values: dict[str, object]) -> int:
    columns = table_columns(connection, table)
    selected = [(name, value) for name, value in values.items() if name in columns]
    if not selected:
        raise SetupError(f"не удалось подготовить запись таблицы {table}")
    names = ", ".join(f'"{name}"' for name, _ in selected)
    marks = ", ".join("?" for _ in selected)
    cursor = connection.execute(
        f'INSERT INTO "{table}" ({names}) VALUES ({marks})',
        tuple(value for _, value in selected),
    )
    return int(cursor.lastrowid)


def existing_configuration(connection: sqlite3.Connection, listen: str, port: int, sni: str) -> tuple[int, str, str] | None:
    row = connection.execute(
        "SELECT id, settings, stream_settings, listen, port, protocol FROM inbounds WHERE tag=?",
        (TAG,),
    ).fetchone()
    if not row:
        return None
    inbound_id, settings_text, stream_text, actual_listen, actual_port, protocol = row
    try:
        settings = json.loads(settings_text or "{}")
        stream = json.loads(stream_text or "{}")
        clients = settings.get("clients", [])
        out = next((item for item in clients if item.get("email") == EMAIL), None)
        reality = stream.get("realitySettings", {})
        actual_sni = reality.get("serverNames", [""])[0]
        client_uuid = out.get("id", "") if out else ""
        public_key = reality.get("settings", {}).get("publicKey", "")
        short_id = (reality.get("shortIds") or [""])[0]
    except (TypeError, ValueError, AttributeError, IndexError):
        raise SetupError(f"tag {TAG} уже есть в базе, но его настройки не распознаны; оставил без изменений")
    if (
        int(actual_port or 0) != port
        or (actual_listen or "") != listen
        or protocol != "vless"
        or stream.get("network") != "xhttp"
        or actual_sni.lower() != sni.lower()
        or not client_uuid
        or not public_key
        or not short_id
    ):
        raise SetupError(f"tag {TAG} уже занят другой конфигурацией; ничего не перезаписал")
    return int(inbound_id), client_uuid, f"{public_key}|{short_id}"


def detect_public_address() -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for url in ("https://api.ipify.org", "https://api6.ipify.org"):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "vps-tune-installer/1.0"})
            with opener.open(request, timeout=5) as response:
                value = response.read(128).decode("ascii").strip()
            return str(ipaddress.ip_address(value))
        except Exception:
            continue
    return ""


def client_uri(address: str, port: int, sni: str, client_uuid: str, public_key: str, short_id: str) -> str:
    if not address:
        return ""
    try:
        host = str(ipaddress.ip_address(address))
        if ":" in host:
            host = f"[{host}]"
    except ValueError:
        host = address
    params = urllib.parse.urlencode({
        "type": "xhttp",
        "encryption": "none",
        "path": "/",
        "host": "",
        "mode": "auto",
        "security": "reality",
        "fp": "chrome",
        "sni": sni,
        "pbk": public_key,
        "sid": short_id,
        "spx": "/",
    })
    return f"vless://{client_uuid}@{host}:{port}?{params}#out"


def configure(args: argparse.Namespace) -> None:
    if os.geteuid() != 0:
        raise SetupError("запустите настройку от root")
    sni = args.sni.strip().rstrip(".").lower()
    if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", sni):
        raise SetupError("передан некорректный SNI")
    if not 1 <= args.port <= 65535:
        raise SetupError("неверный порт inbound")
    listen = args.listen.strip()
    if listen and listen != "127.0.0.1":
        raise SetupError("разрешён только пустой listen или 127.0.0.1")

    service = xui_service()
    database = xui_database()
    xray = xray_binary()
    config_path = runtime_config()
    try:
        runtime = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SetupError(f"не удалось прочитать runtime config.json: {exc}") from exc

    connection = sqlite3.connect(str(database), timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        required = {"inbounds", "settings", "clients", "client_inbounds", "client_traffics"}
        present = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = sorted(required - present)
        if missing:
            raise SetupError("эта версия базы 3x-ui не содержит таблиц v3: " + ", ".join(missing))
        setting_row = connection.execute(
            "SELECT value FROM settings WHERE key='xrayTemplateConfig' LIMIT 1"
        ).fetchone()
        if setting_row:
            try:
                json.loads(setting_row["value"])
            except Exception as exc:
                raise SetupError(f"xrayTemplateConfig уже есть, но повреждён: {exc}") from exc
        else:
            if not isinstance(runtime, dict) or not isinstance(runtime.get("inbounds"), list):
                raise SetupError("runtime config Xray имеет неожиданный формат")

        prior = existing_configuration(connection, listen, args.port, sni)
        if prior:
            inbound_id, client_uuid, key_info = prior
            public_key, short_id = key_info.split("|", 1)
            address = args.client_address or detect_public_address()
            uri = client_uri(address, 443, sni, client_uuid, public_key, short_id)
            print(f"Inbound уже настроен: id={inbound_id}, client={EMAIL} (повторный запуск без изменений).")
            if uri:
                print(f"Ссылка клиента out: {uri}")
            return

        conflict = connection.execute(
            "SELECT id, tag FROM inbounds WHERE port=? LIMIT 1", (args.port,)
        ).fetchone()
        if conflict:
            raise SetupError(
                f"порт {args.port} уже назначен inbound id={conflict['id']} tag={conflict['tag']!r}; ничего не изменил"
            )
        existing_out = connection.execute(
            "SELECT id FROM clients WHERE lower(email)=lower(?) LIMIT 1", (EMAIL,)
        ).fetchone()
        if existing_out:
            raise SetupError(
                "клиент с меткой out уже существует в этой панели; ничего не перезаписал"
            )

        private_key, public_key = generate_reality_keys(xray)
        short_id = secrets.token_hex(8)
        client_uuid = str(uuid.uuid4())
        now = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
        sub_id = secrets.token_urlsafe(9).rstrip("=")
        stream_settings = {
            "network": "xhttp",
            "security": "reality",
            "externalProxy": [],
            "xhttpSettings": {"host": "", "path": "/", "mode": "auto"},
            "realitySettings": {
                "show": False,
                "xver": 0,
                "target": f"{sni}:443",
                "serverNames": [sni],
                "privateKey": private_key,
                "minClientVer": "",
                "maxClientVer": "",
                "maxTimediff": 0,
                "shortIds": [short_id],
                "settings": {
                    "publicKey": public_key,
                    "fingerprint": "chrome",
                    "serverName": "",
                    "spiderX": "/",
                    "mldsa65Verify": "",
                },
            },
        }
        client = {
            "comment": "",
            "created_at": now,
            "email": EMAIL,
            "enable": True,
            "expiryTime": 0,
            "flow": "",
            "id": client_uuid,
            "limitIp": 0,
            "reset": 0,
            "subId": sub_id,
            "tgId": 0,
            "totalGB": 0,
            "updated_at": now,
        }
        inbound_settings = {"clients": [client], "decryption": "none", "encryption": "none", "fallbacks": []}
        sniffing = {
            "enabled": True,
            "destOverride": ["http", "tls"],
            "metadataOnly": False,
            "routeOnly": False,
        }
        client_address = args.client_address.strip() or detect_public_address()
        share_strategy = "custom" if client_address else "node"
        share_address = client_address
        user = connection.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
        user_id = int(user["id"]) if user else 0

        was_active = command(["systemctl", "is-active", "--quiet", service], check=False).returncode == 0
        command(["systemctl", "stop", service])
        backup_database(database)
        connection.execute("BEGIN IMMEDIATE")
        inbound_id = insert_available(connection, "inbounds", {
            "user_id": user_id,
            "up": 0,
            "down": 0,
            "total": 0,
            "remark": REMARK,
            "sub_sort_index": 1,
            "exclude_from_sub": 0,
            "enable": 1,
            "expiry_time": 0,
            "traffic_reset": "never",
            "traffic_reset_day": 1,
            "last_traffic_reset_time": 0,
            "preserve_client_traffic": 0,
            "listen": listen,
            "port": args.port,
            "protocol": "vless",
            "settings": json.dumps(inbound_settings, ensure_ascii=False, separators=(",", ":")),
            "stream_settings": json.dumps(stream_settings, ensure_ascii=False, separators=(",", ":")),
            "tag": TAG,
            "sniffing": json.dumps(sniffing, ensure_ascii=False, separators=(",", ":")),
            "share_addr_strategy": share_strategy,
            "share_addr": share_address,
            "disable_flow": 0,
        })
        client_id = insert_available(connection, "clients", {
            "email": EMAIL,
            "sub_id": sub_id,
            "uuid": client_uuid,
            "flow": "",
            "security": "",
            "limit_ip": 0,
            "limit_hwid": 0,
            "total_gb": 0,
            "expiry_time": 0,
            "enable": 1,
            "group_name": "",
            "comment": "",
            "reset": 0,
            "reset_day": 0,
            "reset_weekday": 0,
            "reset_max": 0,
            "traffic_reset": "never",
            "traffic_reset_day": 1,
            "created_at": now,
            "updated_at": now,
        })
        insert_available(connection, "client_inbounds", {
            "client_id": client_id,
            "inbound_id": inbound_id,
            "flow_override": None,
            "created_at": now,
        })
        insert_available(connection, "client_traffics", {
            "inbound_id": inbound_id,
            "enable": 1,
            "email": EMAIL,
            "up": 0,
            "down": 0,
            "expiry_time": 0,
            "total": 0,
            "reset": 0,
            "reset_day": 0,
            "reset_weekday": 0,
            "reset_max": 0,
            "reset_count": 0,
            "last_online": 0,
            "last_sub_fetch": 0,
        })
        template_created = False
        if not setting_row:
            connection.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?)",
                ("xrayTemplateConfig", json.dumps(runtime, ensure_ascii=False, indent=2)),
            )
            template_created = True
        connection.commit()
    except Exception:
        connection.rollback()
        connection.close()
        if "was_active" in locals() and was_active:
            command(["systemctl", "start", service], check=False)
        raise
    connection.close()

    try:
        command(["systemctl", "restart", service], timeout=240)
        if command(["systemctl", "is-active", "--quiet", service], check=False).returncode != 0:
            raise SetupError(f"сервис {service} не активен после перезапуска")
    except Exception as exc:
        rollback = sqlite3.connect(str(database), timeout=30)
        try:
            rollback.execute("BEGIN IMMEDIATE")
            rollback.execute("DELETE FROM client_inbounds WHERE inbound_id=?", (inbound_id,))
            rollback.execute("DELETE FROM client_traffics WHERE email=?", (EMAIL,))
            rollback.execute("DELETE FROM clients WHERE id=?", (client_id,))
            rollback.execute("DELETE FROM inbounds WHERE id=? AND tag=?", (inbound_id, TAG))
            if template_created:
                rollback.execute("DELETE FROM settings WHERE key='xrayTemplateConfig'")
            rollback.commit()
        except Exception:
            rollback.rollback()
            raise SetupError(f"перезапуск {service} не прошёл ({exc}); откат БД тоже не удался") from exc
        finally:
            rollback.close()
        command(["systemctl", "restart", service], timeout=240, check=False)
        raise SetupError(f"не удалось применить inbound: {exc}; записи удалены, сохранена резервная копия") from exc

    uri = client_uri(client_address, 443, sni, client_uuid, public_key, short_id)
    print(f"Создан inbound {REMARK}: {listen or '0.0.0.0'}:{args.port}, XHTTP/REALITY, SNI={sni}.")
    print(f"Создан один клиент: {EMAIL}; UUID={client_uuid}; лимит трафика не задан.")
    print("Sniffing: enabled, destOverride=http,tls (без quic и fakedns — как в tune.sh).")
    print(f"Резервная копия базы: {BACKUP_DIR}")
    if uri:
        print(f"Ссылка клиента out: {uri}")
    else:
        print("Для получения ссылки задайте адрес сервера в поле share address у inbound в 3x-ui.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sni", required=True)
    parser.add_argument("--listen", default="")
    parser.add_argument("--port", type=int, default=443)
    parser.add_argument("--client-address", default="")
    args = parser.parse_args()
    try:
        configure(args)
    except (SetupError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print(f"ОШИБКА: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
