#!/usr/bin/env python3
"""Install and maintain live threat-IP routing rules for 3x-ui / Xray."""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import fcntl
import hashlib
import ipaddress
import json
import os
import pathlib
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

APP = "xui-threatblocklist-update"
INSTALL_PATH = pathlib.Path("/usr/local/sbin/xui-threatblocklist-update")
CONFIG_PATH = pathlib.Path("/etc/xui-threatblocklist.json")
STATE_DIR = pathlib.Path("/var/lib/xui-threatblocklist")
CACHE_DIR = STATE_DIR / "feeds"
BACKUP_DIR = pathlib.Path("/var/backups/x-ui-threatblocklist")
LOCK_PATH = pathlib.Path("/run/lock/x-ui-threatblocklist.lock")
SERVICE_PATH = pathlib.Path(f"/etc/systemd/system/{APP}.service")
TIMER_PATH = pathlib.Path(f"/etc/systemd/system/{APP}.timer")
RULE_TAG = "threat-ip-blocklist"
FEEDS = {
    "drop_v4": ("https://www.spamhaus.org/drop/drop_v4.json", 24 * 60 * 60),
    "drop_v6": ("https://www.spamhaus.org/drop/drop_v6.json", 24 * 60 * 60),
    "feodo": (
        "https://feodotracker.abuse.ch/downloads/ipblocklist_recommended.txt",
        15 * 60,
    ),
}
MIN_DROP_V4 = 50
MIN_DROP_V6 = 1
MAX_STALE_SECONDS = 7 * 24 * 60 * 60


class SetupError(RuntimeError):
    pass


def command(args: list[str], *, timeout: int = 30, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if check and result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise SetupError(f"{' '.join(args)} failed: {detail}")
    return result


def atomic_write(path: pathlib.Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise SetupError(f"refusing to replace symlink: {path}")
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def xui_service() -> str:
    result = command(
        ["systemctl", "list-unit-files", "--type=service", "--no-legend", "--no-pager"]
    )
    names = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if fields and re.fullmatch(r"(?:x-ui|3x-ui|3xui)\.service", fields[0]):
            names.append(fields[0])
    if not names:
        raise SetupError("не найден systemd-сервис x-ui.service / 3x-ui.service")
    active = [
        name for name in names
        if command(["systemctl", "is-active", "--quiet", name], check=False).returncode == 0
    ]
    if not active:
        raise SetupError(f"найден {', '.join(names)}, но сервис 3x-ui не запущен")
    return active[0]


def running_xray() -> tuple[pathlib.Path, pathlib.Path]:
    proc = pathlib.Path("/proc")
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            args = (entry / "cmdline").read_bytes().decode(errors="replace").split("\0")
            args = [value for value in args if value]
            executable = pathlib.Path(os.readlink(entry / "exe"))
            if "xray" not in executable.name.lower():
                continue
            config_arg = None
            for index, value in enumerate(args[:-1]):
                if value in ("-c", "-config", "--config"):
                    config_arg = args[index + 1]
                    break
                if value.startswith("--config="):
                    config_arg = value.split("=", 1)[1]
                    break
                if value.startswith("-c="):
                    config_arg = value.split("=", 1)[1]
                    break
            if not config_arg:
                continue
            config_path = pathlib.Path(config_arg)
            if not config_path.is_absolute():
                config_path = pathlib.Path(os.readlink(entry / "cwd")) / config_path
            config_path = config_path.resolve(strict=True)
            executable = executable.resolve(strict=True)
            if config_path.is_file():
                return executable, config_path
        except (OSError, PermissionError, FileNotFoundError):
            continue
    raise SetupError("не найден работающий Xray с аргументом -c config.json")


def has_xui_database(path: pathlib.Path) -> bool:
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
        try:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not {"settings", "inbounds"}.issubset(tables):
                return False
            return {row[1] for row in connection.execute("PRAGMA table_info(settings)")} >= {
                "key", "value"
            }
        finally:
            connection.close()
    except sqlite3.Error:
        return False


def find_database() -> pathlib.Path:
    known = [
        pathlib.Path("/etc/x-ui/x-ui.db"),
        pathlib.Path("/etc/3x-ui/x-ui.db"),
        pathlib.Path("/usr/local/x-ui/x-ui.db"),
        pathlib.Path("/usr/local/3x-ui/x-ui.db"),
    ]
    for path in known:
        if path.is_file() and has_xui_database(path):
            return path.resolve()
    for root in (pathlib.Path("/etc"), pathlib.Path("/usr/local")):
        for directory, subdirs, files in os.walk(root):
            depth = len(pathlib.Path(directory).relative_to(root).parts)
            if depth >= 5:
                subdirs[:] = []
            if "x-ui.db" in files:
                candidate = pathlib.Path(directory) / "x-ui.db"
                if has_xui_database(candidate):
                    return candidate.resolve()
    raise SetupError("не найдена SQLite-база 3x-ui с таблицами settings и inbounds")


def local_endpoint(host: str, port: int) -> str:
    value = host.strip() or "127.0.0.1"
    if value == "localhost":
        value = "127.0.0.1"
    if not 1 <= port <= 65535:
        raise SetupError(f"неверный порт Xray API: {port}")
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError as exc:
        raise SetupError(f"адрес Xray API должен быть локальным IP, получено: {host}") from exc
    if not address.is_loopback:
        raise SetupError(f"Xray API слушает не loopback адрес: {host}; включать его снаружи небезопасно")
    host_part = f"[{value}]" if address.version == 6 else value
    return f"{host_part}:{port}"


def split_endpoint(endpoint: str) -> tuple[str, int]:
    match = re.fullmatch(r"(.+):([0-9]{1,5})", endpoint.strip())
    if not match:
        raise SetupError(f"не удалось разобрать адрес Xray API: {endpoint}")
    return match.group(1).strip("[]"), int(match.group(2))


def choose_local_port() -> int:
    for candidate in (62789, 10085, 10086):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            try:
                listener.bind(("127.0.0.1", candidate))
                return candidate
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def detect_api(config: dict) -> str:
    api = config.get("api") or {}
    api_tag = api.get("tag") or "api"
    services = api.get("services", [])
    if "RoutingService" not in services:
        raise SetupError("в конфигурации Xray не включён RoutingService")
    endpoint = api.get("listen")
    if endpoint:
        host, port = split_endpoint(endpoint)
        return local_endpoint(host, port)
    inbound = next(
        (item for item in config.get("inbounds", []) if item.get("tag") == api_tag),
        None,
    )
    if not inbound or not inbound.get("port"):
        raise SetupError(f"не найден API inbound с tag={api_tag}")
    routes_api = any(
        api_tag in item.get("inboundTag", [])
        and item.get("outboundTag") == api_tag
        for item in config.get("routing", {}).get("rules", [])
    )
    if not routes_api:
        raise SetupError(f"не найден маршрут API inbound {api_tag} в outbound {api_tag}")
    return local_endpoint(inbound.get("listen", "127.0.0.1"), int(inbound["port"]))


def ensure_api_config(
    config: dict,
    forced_server: str | None = None,
    direct_mode: bool | None = None,
) -> tuple[str, bool]:
    api = config.setdefault("api", {})
    api_tag = api.get("tag") or "api"
    api["tag"] = api_tag
    services = list(api.get("services") or [])
    if not services:
        services = ["HandlerService", "LoggerService", "StatsService"]
    if "RoutingService" not in services:
        services.append("RoutingService")
    api["services"] = list(dict.fromkeys(services))

    if direct_mode is None:
        direct_mode = bool(api.get("listen"))
    if direct_mode:
        if forced_server:
            host, port = split_endpoint(forced_server)
        elif api.get("listen"):
            try:
                host, port = split_endpoint(api["listen"])
                if not 1 <= port <= 65535:
                    raise SetupError(f"неверный порт Xray API: {port}")
            except SetupError:
                host, port = "127.0.0.1", choose_local_port()
        else:
            host, port = "127.0.0.1", choose_local_port()
        try:
            server = local_endpoint(host, port)
        except SetupError:
            server = local_endpoint("127.0.0.1", port)
        api["listen"] = server
        return server, True

    api.pop("listen", None)
    inbounds = config.setdefault("inbounds", [])
    inbound = next(
        (item for item in inbounds if item.get("tag") == api_tag),
        None,
    )
    if forced_server:
        _, port = split_endpoint(forced_server)
    elif inbound and inbound.get("port"):
        try:
            port = int(inbound["port"])
            if not 1 <= port <= 65535:
                port = choose_local_port()
        except (TypeError, ValueError):
            port = choose_local_port()
    else:
        port = choose_local_port()
    if inbound is None:
        inbound = {
            "listen": "127.0.0.1",
            "port": port,
            "protocol": "dokodemo-door",
            "settings": {"address": "127.0.0.1"},
            "tag": api_tag,
        }
        inbounds.insert(0, inbound)
    else:
        inbound["listen"] = "127.0.0.1"
        inbound["port"] = port
    server = local_endpoint("127.0.0.1", port)

    routing = config.setdefault("routing", {})
    rules = routing.setdefault("rules", [])
    api_rules = []
    other_rules = []
    for rule in rules:
        tags = rule.get("inboundTag", [])
        if isinstance(tags, str):
            tags = [tags]
        if api_tag in tags and rule.get("outboundTag") == api_tag:
            api_rules.append(rule)
        else:
            other_rules.append(rule)
    rules[:] = [
        api_rules[0] if api_rules else {
            "type": "field",
            "inboundTag": [api_tag],
            "outboundTag": api_tag,
        },
        *other_rules,
    ]
    return server, False


def discover() -> dict:
    service = xui_service()
    xray, runtime_config = running_xray()
    database = find_database()
    try:
        config = json.loads(runtime_config.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SetupError(f"не удалось прочитать конфигурацию Xray {runtime_config}: {exc}") from exc
    return {
        "xui_service": service,
        "xray": str(xray),
        "runtime_config": str(runtime_config),
        "database": str(database),
    }


def api_ready(xray: pathlib.Path, api_server: str) -> bool:
    result = command(
        [str(xray), "api", "lsrules", f"--server={api_server}"],
        timeout=15,
        check=False,
    )
    if result.returncode:
        return False
    try:
        data = json.loads(result.stdout)
        return isinstance(data.get("rules"), list)
    except Exception:
        return False


def ensure_routing_service(settings: dict) -> tuple[str, bool]:
    config_path = pathlib.Path(settings["runtime_config"])
    database_path = pathlib.Path(settings["database"])
    original_config_bytes = config_path.read_bytes()
    config = json.loads(original_config_bytes)
    original_config = json.loads(original_config_bytes)
    connection = sqlite3.connect(str(database_path), timeout=30)
    try:
        row = connection.execute(
            "SELECT value FROM settings WHERE key='xrayTemplateConfig'"
        ).fetchone()
        template_missing = row is None
        if row:
            original_template_value = row[0]
            template = json.loads(original_template_value)
        else:
            # 3x-ui reads this setting from its built-in default on a fresh
            # install and may not persist it until the operator changes it.
            # Seed the setting from the running config before enabling the API.
            original_template_value = None
            template = json.loads(json.dumps(original_config))
        original_template = json.loads(json.dumps(template))
    finally:
        connection.close()

    api_server, direct_mode = ensure_api_config(config)
    ensure_api_config(template, forced_server=api_server, direct_mode=direct_mode)
    config_bytes = (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode()
    template_value = json.dumps(template, ensure_ascii=False, indent=2)
    config_changed = config_path.read_bytes() != config_bytes
    template_changed = template_missing or original_template_value != template_value
    if config_changed or template_changed:
        backup_files(config_path, database_path)
        connection = sqlite3.connect(str(database_path), timeout=30)
        try:
            connection.execute("BEGIN IMMEDIATE")
            if template_missing:
                connection.execute(
                    "INSERT INTO settings (key, value) VALUES ('xrayTemplateConfig', ?)",
                    (template_value,),
                )
            else:
                connection.execute(
                    "UPDATE settings SET value=? WHERE key='xrayTemplateConfig'",
                    (template_value,),
                )
                if connection.total_changes == 0:
                    raise SetupError("не удалось сохранить xrayTemplateConfig")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        if config_changed:
            atomic_write(config_path, config_bytes)

    ready = api_ready(pathlib.Path(settings["xray"]), api_server)
    restarted = False
    activation_changed = (
        original_config != config or original_template != template or template_missing
    )
    if activation_changed or not ready:
        try:
            command(["systemctl", "restart", settings["xui_service"]], timeout=180)
            restarted = True
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if api_ready(pathlib.Path(settings["xray"]), api_server):
                    return api_server, restarted
                time.sleep(2)
            raise SetupError(f"Xray API {api_server} не поднялся после перезапуска")
        except Exception as exc:
            if activation_changed:
                rollback_errors = []
                try:
                    atomic_write(config_path, original_config_bytes)
                    connection = sqlite3.connect(str(database_path), timeout=30)
                    try:
                        connection.execute("BEGIN IMMEDIATE")
                        if template_missing:
                            connection.execute(
                                "DELETE FROM settings WHERE key='xrayTemplateConfig'"
                            )
                        else:
                            connection.execute(
                                "UPDATE settings SET value=? WHERE key='xrayTemplateConfig'",
                                (original_template_value,),
                            )
                        connection.commit()
                    finally:
                        connection.close()
                    command(["systemctl", "restart", settings["xui_service"]], timeout=180)
                except Exception as rollback_exc:
                    rollback_errors.append(str(rollback_exc))
                suffix = (
                    "; откат конфигурации тоже не прошёл: " + "; ".join(rollback_errors)
                    if rollback_errors
                    else "; исходная конфигурация восстановлена"
                )
                raise SetupError(
                    f"не удалось активировать RoutingService: {exc}{suffix}"
                ) from exc
            raise SetupError(f"не удалось проверить RoutingService: {exc}") from exc
    return api_server, restarted


def parse_spamhaus(body: bytes, label: str, version: int) -> set[ipaddress._BaseNetwork]:
    networks = set()
    for line_no, line in enumerate(body.decode("utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
            raw = row.get("cidr") if isinstance(row, dict) else None
            if raw is None or str(raw).strip().lower() == "cidr":
                continue
            network = ipaddress.ip_network(raw, strict=True)
        except Exception as exc:
            raise SetupError(f"ошибка в {label}, строка {line_no}: {exc}") from exc
        if network.version != version:
            raise SetupError(f"неожиданная версия IP в {label}, строка {line_no}")
        if network.prefixlen < (8 if version == 4 else 16):
            raise SetupError(f"слишком широкая сеть в {label}: {network}")
        networks.add(network)
    if not networks:
        raise SetupError(f"{label} не содержит CIDR")
    return networks


def parse_feodo(body: bytes) -> set[ipaddress._BaseAddress]:
    text = body.decode("utf-8-sig")
    if "Feodo Tracker Botnet C2 IP Blocklist" not in text:
        raise SetupError("ответ Feodo Tracker не содержит ожидаемый заголовок списка")
    addresses = set()
    for line in text.splitlines():
        content = line.split("#", 1)[0].strip()
        if not content:
            continue
        token = re.split(r"[\s,;]+", content, maxsplit=1)[0]
        try:
            address = ipaddress.ip_address(token)
        except ValueError:
            continue
        if not address.is_global:
            raise SetupError(f"в Feodo найден неглобальный адрес: {address}")
        addresses.add(address)
    if not addresses:
        raise SetupError("Feodo Tracker не вернул IP-адреса")
    return addresses


def fetch(url: str) -> bytes:
    last_error = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "vps-tune-xui-threatblocklist/1.0"}
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                if response.status != 200:
                    raise SetupError(f"HTTP {response.status}: {url}")
                body = response.read(4 * 1024 * 1024 + 1)
            if not body or len(body) > 4 * 1024 * 1024:
                raise SetupError(f"пустой или слишком большой фид: {url}")
            return body
        except Exception as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(2**attempt)
    raise SetupError(f"не удалось загрузить {url}: {last_error}")


def feed_parser(name: str, body: bytes):
    if name == "drop_v4":
        value = parse_spamhaus(body, "Spamhaus DROP IPv4", 4)
        if len(value) < MIN_DROP_V4:
            raise SetupError(f"Spamhaus DROPv4 слишком мал: {len(value)}")
        return value
    if name == "drop_v6":
        value = parse_spamhaus(body, "Spamhaus DROP IPv6", 6)
        if len(value) < MIN_DROP_V6:
            raise SetupError(f"Spamhaus DROPv6 слишком мал: {len(value)}")
        return value
    if name == "feodo":
        return parse_feodo(body)
    raise SetupError(f"неизвестный фид: {name}")


def load_feed(name: str, url: str, interval: int):
    path = CACHE_DIR / f"{name}.feed"
    age = time.time() - path.stat().st_mtime if path.exists() else None
    if age is not None and age < interval:
        return feed_parser(name, path.read_bytes()), "cache"
    try:
        body = fetch(url)
        parsed = feed_parser(name, body)
        atomic_write(path, body)
        os.utime(path, None)
        return parsed, "fresh"
    except Exception as exc:
        if path.exists():
            age = time.time() - path.stat().st_mtime
            if age <= MAX_STALE_SECONDS:
                parsed = feed_parser(name, path.read_bytes())
                print(
                    f"WARNING: используется кеш {name}, возраст {int(age)} сек.; "
                    f"обновление не удалось: {exc}",
                    file=sys.stderr,
                )
                return parsed, f"stale({int(age // 3600)}h)"
        raise SetupError(f"обновление {name} не удалось и нет пригодного кеша: {exc}") from exc


def collapsed_entries(v4, v6, addresses, excluded_ips: list[str]) -> list[str]:
    networks = set(v4) | set(v6)
    networks.update(
        ipaddress.ip_network(f"{address}/{address.max_prefixlen}")
        for address in addresses
    )
    collapsed = []
    for version in (4, 6):
        collapsed.extend(
            ipaddress.collapse_addresses(
                network for network in networks if network.version == version
            )
        )
    for raw_ip in excluded_ips:
        excluded = ipaddress.ip_address(raw_ip)
        excluded_network = ipaddress.ip_network(
            f"{excluded}/{excluded.max_prefixlen}"
        )
        remaining = []
        for network in collapsed:
            if network.version != excluded.version or excluded not in network:
                remaining.append(network)
            elif network.prefixlen < network.max_prefixlen:
                remaining.extend(network.address_exclude(excluded_network))
        collapsed = remaining
    return [
        str(network)
        for network in sorted(
            collapsed,
            key=lambda item: (
                item.version,
                int(item.network_address),
                item.prefixlen,
            ),
        )
    ]


def update_config(config: dict, entries: list[str]) -> None:
    routing = config.setdefault("routing", {})
    routing["domainStrategy"] = "IPOnDemand"
    rules = routing.setdefault("rules", [])
    rules[:] = [rule for rule in rules if rule.get("ruleTag") != RULE_TAG]
    api_tag = (config.get("api") or {}).get("tag") or "api"
    block_rule = {
        "type": "field",
        "ruleTag": RULE_TAG,
        "network": "tcp,udp",
        "ip": entries,
        "outboundTag": "blocked",
    }
    private_index = next(
        (
            index
            for index, rule in enumerate(rules)
            if rule.get("outboundTag") == "blocked"
            and "geoip:private" in rule.get("ip", [])
        ),
        None,
    )
    api_index = next(
        (
            index
            for index, rule in enumerate(rules)
            if rule.get("inboundTag")
            and rule.get("outboundTag") == api_tag
        ),
        None,
    )
    anchor = private_index if private_index is not None else api_index
    if anchor is None:
        raise SetupError("не найдено безопасное место для threat-IP правила в routing.rules")
    rules.insert(anchor + 1, block_rule)


def backup_files(config_path: pathlib.Path, database_path: pathlib.Path) -> None:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(BACKUP_DIR, 0o700)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    config_backup = BACKUP_DIR / f"config.json.{stamp}.bak"
    database_backup = BACKUP_DIR / f"x-ui.db.{stamp}.bak"
    shutil.copy2(config_path, config_backup)
    os.chmod(config_backup, 0o600)
    source = sqlite3.connect(str(database_path), timeout=30)
    target = sqlite3.connect(str(database_backup))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    os.chmod(database_backup, 0o600)
    for pattern in ("config.json.*.bak", "x-ui.db.*.bak"):
        old = sorted(
            BACKUP_DIR.glob(pattern),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        for path in old[12:]:
            path.unlink()


def persist(config: dict, database_path: pathlib.Path, config_path: pathlib.Path) -> None:
    connection = sqlite3.connect(str(database_path), timeout=30)
    try:
        row = connection.execute(
            "SELECT value FROM settings WHERE key='xrayTemplateConfig'"
        ).fetchone()
        if row:
            template_value = row[0]
            template = json.loads(template_value)
        else:
            # Keep live-only updates compatible with a fresh panel database
            # even if RoutingService was configured by another installer.
            template_value = None
            template = json.loads(config_path.read_text(encoding="utf-8"))
        entries = next(
            rule["ip"]
            for rule in config["routing"]["rules"]
            if rule.get("ruleTag") == RULE_TAG
        )
        update_config(template, entries)
        config_bytes = (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode()
        new_template_value = json.dumps(template, ensure_ascii=False, indent=2)
        config_changed = config_path.read_bytes() != config_bytes
        template_changed = template_value != new_template_value
        if config_changed or template_changed:
            backup_files(config_path, database_path)
        if template_changed:
            connection.execute("BEGIN IMMEDIATE")
            if template_value is None:
                connection.execute(
                    "INSERT INTO settings (key, value) VALUES ('xrayTemplateConfig', ?)",
                    (new_template_value,),
                )
            else:
                connection.execute(
                    "UPDATE settings SET value=? WHERE key='xrayTemplateConfig'",
                    (new_template_value,),
                )
            if connection.total_changes == 0:
                raise SetupError("не удалось сохранить xrayTemplateConfig")
            connection.commit()
        if config_changed:
            atomic_write(config_path, config_bytes)
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def live_has_rule(xray: pathlib.Path, api_server: str) -> bool:
    result = command(
        [str(xray), "api", "lsrules", f"--server={api_server}"],
        timeout=20,
    )
    data = json.loads(result.stdout)
    return any(item.get("ruleTag") == RULE_TAG for item in data.get("rules", []))


def apply_live(xray: pathlib.Path, api_server: str, routing: dict) -> None:
    fd, temporary = tempfile.mkstemp(prefix="xui-routing-", suffix=".json", dir="/run")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"routing": routing}, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        result = subprocess.run(
            [
                str(xray),
                "api",
                "adrules",
                f"--server={api_server}",
                "--timeout=60",
                temporary,
            ],
            text=True,
            capture_output=True,
            timeout=120,
        )
        if result.returncode:
            raise SetupError(
                "Xray RoutingService не принял правила: "
                + (result.stderr.strip() or result.stdout.strip())
            )
        if not live_has_rule(xray, api_server):
            raise SetupError("Xray API ответил успешно, но threat-IP правило не появилось")
    finally:
        try:
            os.unlink(temporary)
        except OSError:
            pass


def update(config_path: pathlib.Path) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(STATE_DIR, 0o700)
    os.chmod(CACHE_DIR, 0o700)
    with LOCK_PATH.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        settings = json.loads(config_path.read_text(encoding="utf-8"))
        parsed = {}
        freshness = {}
        for name, (url, interval) in FEEDS.items():
            parsed[name], freshness[name] = load_feed(name, url, interval)
        addresses = set(parsed["feodo"])
        entries = collapsed_entries(
            parsed["drop_v4"],
            parsed["drop_v6"],
            addresses,
            settings.get("excluded_ips", []),
        )
        if not entries:
            raise SetupError("итоговый threat-IP список пуст")
        config_file = pathlib.Path(settings["runtime_config"])
        database = pathlib.Path(settings["database"])
        xray = pathlib.Path(settings["xray"])
        runtime = json.loads(config_file.read_text(encoding="utf-8"))
        update_config(runtime, entries)
        persist(runtime, database, config_file)
        routing = runtime["routing"]
        fingerprint = hashlib.sha256(
            json.dumps(
                routing, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode()
        ).hexdigest()
        fingerprint_path = STATE_DIR / "applied-routing.sha256"
        previous = fingerprint_path.read_text().strip() if fingerprint_path.exists() else ""
        try:
            active = live_has_rule(xray, settings["api_server"])
        except Exception:
            active = False
        if previous != fingerprint or not active:
            apply_live(xray, settings["api_server"], routing)
            atomic_write(fingerprint_path, (fingerprint + "\n").encode())
            live_state = "правило обновлено в работающем Xray через API"
        else:
            live_state = "правило не изменилось"
        print(
            f"Spamhaus DROPv4={len(parsed['drop_v4'])}, "
            f"DROPv6={len(parsed['drop_v6'])}, Feodo IP={len(parsed['feodo'])}, "
            f"исключённых IP={len(settings.get('excluded_ips', []))}; "
            f"итоговых CIDR/IP-записей={len(entries)}. "
            f"Обновление фидов: Spamhaus {freshness['drop_v4']}/{freshness['drop_v6']}, "
            f"Feodo {freshness['feodo']}; {live_state}. 3x-ui не перезапускался."
        )


def migrate_exclusions() -> list[str]:
    if not INSTALL_PATH.is_file():
        return []
    try:
        tree = ast.parse(INSTALL_PATH.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "EXEMPT_IPS"
                for target in node.targets
            ):
                value = ast.literal_eval(node.value)
                return sorted({str(ipaddress.ip_address(item)) for item in value})
    except Exception:
        pass
    return []


def backup_install_files() -> None:
    existing = [path for path in (INSTALL_PATH, CONFIG_PATH, SERVICE_PATH, TIMER_PATH) if path.exists()]
    if not existing:
        return
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    directory = BACKUP_DIR / "installer" / stamp
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    for path in existing:
        destination = directory / path.name
        shutil.copy2(path, destination)
        os.chmod(destination, 0o600)


def install(excluded_args: list[str]) -> None:
    if os.geteuid() != 0:
        raise SetupError("запустите установщик от root: sudo ./xui-threatblocklist.py install")
    settings = discover()
    api_server, api_restarted = ensure_routing_service(settings)
    settings["api_server"] = api_server
    excluded = set()
    if CONFIG_PATH.exists():
        try:
            excluded.update(json.loads(CONFIG_PATH.read_text()).get("excluded_ips", []))
        except Exception as exc:
            raise SetupError(f"не удалось прочитать {CONFIG_PATH}: {exc}") from exc
    else:
        excluded.update(migrate_exclusions())
    for raw_ip in excluded_args:
        excluded.add(str(ipaddress.ip_address(raw_ip)))
    settings["excluded_ips"] = sorted({str(ipaddress.ip_address(item)) for item in excluded})
    backup_install_files()
    source = pathlib.Path(__file__).resolve()
    atomic_write(INSTALL_PATH, source.read_bytes(), 0o750)
    atomic_write(
        CONFIG_PATH,
        (json.dumps(settings, ensure_ascii=False, indent=2) + "\n").encode(),
        0o600,
    )
    after = settings["xui_service"]
    service = f"""[Unit]
Description=Update malicious IP routing lists for 3x-ui/Xray
Wants=network-online.target
After=network-online.target {after}

[Service]
Type=oneshot
UMask=0077
TimeoutStartSec=10min
ExecStart={INSTALL_PATH} update --config {CONFIG_PATH}
"""
    timer = f"""[Unit]
Description=Refresh 3x-ui/Xray threat IP lists every 15 minutes

[Timer]
OnBootSec=3min
OnUnitActiveSec=15min
AccuracySec=1s
Unit={APP}.service

[Install]
WantedBy=timers.target
"""
    atomic_write(SERVICE_PATH, service.encode(), 0o644)
    atomic_write(TIMER_PATH, timer.encode(), 0o644)
    command(["systemctl", "daemon-reload"])
    command(["systemctl", "enable", "--now", TIMER_PATH.name])
    command(["systemctl", "restart", TIMER_PATH.name])
    command(["systemctl", "start", SERVICE_PATH.name], timeout=600)
    print(f"3x-ui service: {settings['xui_service']}")
    print(f"Xray config: {settings['runtime_config']}")
    print(f"Xray API: {settings['api_server']}")
    print(
        "RoutingService: enabled"
        + ("; 3x-ui restarted once to activate it" if api_restarted else "; already active")
    )
    print(f"Excluded IPs: {', '.join(settings['excluded_ips']) or 'none'}")
    print(f"Timer enabled: {TIMER_PATH.name}; next runs every 15 minutes")


def status(config_path: pathlib.Path) -> None:
    settings = json.loads(config_path.read_text(encoding="utf-8"))
    xray = pathlib.Path(settings["xray"])
    active = live_has_rule(xray, settings["api_server"])
    timer = command(
        ["systemctl", "list-timers", f"{APP}.timer", "--no-pager"],
        check=False,
    )
    print(f"Xray API: {settings['api_server']}")
    print(f"Threat rule active: {'yes' if active else 'no'}")
    print(f"Excluded IPs: {', '.join(settings.get('excluded_ips', [])) or 'none'}")
    print(timer.stdout.strip() or timer.stderr.strip())


def show_detection() -> None:
    settings = discover()
    print(f"3x-ui service: {settings['xui_service']}")
    print(f"Xray binary: {settings['xray']}")
    print(f"Xray config: {settings['runtime_config']}")
    print(f"3x-ui database: {settings['database']}")
    config = json.loads(pathlib.Path(settings["runtime_config"]).read_text(encoding="utf-8"))
    try:
        api_server = detect_api(config)
        active = api_ready(pathlib.Path(settings["xray"]), api_server)
    except SetupError:
        api_server = None
        active = False
    print(f"Local Xray API: {api_server or 'will be configured by install'}")
    print(
        "RoutingService: already active"
        if active
        else "RoutingService: install will configure it and restart 3x-ui once if needed"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Live Spamhaus/Feodo IP blocklist updater for 3x-ui and Xray"
    )
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("detect", help="find 3x-ui, Xray config, database, and local API")
    install_parser = subparsers.add_parser(
        "install",
        help="find 3x-ui, enable RoutingService, and install the systemd timer",
    )
    install_parser.add_argument(
        "--exclude-ip",
        action="append",
        default=[],
        help="never add this address to the blocked routing list; may be repeated",
    )
    update_parser = subparsers.add_parser("update", help="fetch feeds and apply routing rules live")
    update_parser.add_argument("--config", type=pathlib.Path, default=CONFIG_PATH)
    status_parser = subparsers.add_parser("status", help="show timer and active Xray rule")
    status_parser.add_argument("--config", type=pathlib.Path, default=CONFIG_PATH)
    args = parser.parse_args()
    if args.action == "install":
        install(args.exclude_ip)
    elif args.action == "detect":
        show_detection()
    elif args.action == "update":
        update(args.config)
    elif args.action == "status":
        status(args.config)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        if isinstance(exc, subprocess.CalledProcessError):
            print(exc.stderr, file=sys.stderr)
        sys.exit(1)
