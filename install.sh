#!/usr/bin/env bash
# Interactive first-run installer for vps_tune_script components.
set -Eeuo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly PROJECT_DIR
readonly XUI_INSTALL_URL="https://raw.githubusercontent.com/mhsanaei/3x-ui/master/install.sh"
readonly NGINX_HTTP_CONF="/etc/nginx/conf.d/vps-tune-local-web.conf"
readonly NGINX_STREAM_CONF="/etc/nginx/modules-enabled/90-vps-tune-stream.conf"
readonly LOCAL_WEB_ROOT="/var/www/vps-tune-local"

die() {
    printf 'ОШИБКА: %s\n' "$*" >&2
    exit 1
}

ask_yes_no() {
    local prompt="$1" answer
    while true; do
        read -r -p "$prompt [y/N]: " answer || die "не удалось прочитать ответ"
        case "${answer,,}" in
            y|yes|д|да) return 0 ;;
            ''|n|no|н|нет) return 1 ;;
            *) echo "Введите да или нет." >&2 ;;
        esac
    done
}

ask_sni() {
    read -r -p "SNI-домен для Xray/REALITY (может быть внешним сайтом): " SNI_DOMAIN || die "не удалось прочитать SNI"
    SNI_DOMAIN="${SNI_DOMAIN,,}"
    [[ -n "$SNI_DOMAIN" ]] || die "домен SNI обязателен для выбранных компонентов"
}

ask_nginx_domain() {
    read -r -p "Отдельный домен для Nginx и HTTPS-сайта (DNS должен вести на этот VPS): " NGINX_DOMAIN || die "не удалось прочитать домен Nginx"
    NGINX_DOMAIN="${NGINX_DOMAIN,,}"
    [[ -n "$NGINX_DOMAIN" ]] || die "домен для Nginx обязателен"
}

validate_domain() {
    python3 - "$1" "$2" <<'PY'
import ipaddress
import re
import socket
import sys
import urllib.request

raw = sys.argv[1].strip().rstrip(".")
mode = sys.argv[2]
try:
    domain = raw.encode("idna").decode("ascii").lower()
except UnicodeError:
    sys.exit("SNI должен быть корректным DNS-именем")

labels = domain.split(".")
if len(domain) > 253 or len(labels) < 2 or any(
    not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
    for label in labels
):
    sys.exit("SNI должен быть полным доменом, например vpn.example.com")
try:
    ipaddress.ip_address(domain)
except ValueError:
    pass
else:
    sys.exit("В SNI нужен домен, а не IP-адрес")

try:
    resolved = {
        ipaddress.ip_address(item[4][0].split("%", 1)[0])
        for item in socket.getaddrinfo(domain + ".", 443, type=socket.SOCK_STREAM)
    }
except OSError as exc:
    sys.exit(f"DNS не разрешает {domain}: {exc}")
if not resolved:
    sys.exit(f"DNS не вернул адреса для {domain}")

families = {address.version for address in resolved}
if mode == "sni":
    print(f"{domain}|{' '.join(str(version) for version in sorted(families))}")
    print(f"SNI DNS проверен: {domain} разрешается; для Xray SNI может указывать на внешний сайт.", file=sys.stderr)
    sys.exit(0)
if mode != "nginx":
    sys.exit("неизвестный режим проверки домена")

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
public = set()
for version, url in (
    (4, "https://api.ipify.org"),
    (6, "https://api6.ipify.org"),
):
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "vps-tune-installer/1.0"})
        with opener.open(request, timeout=7) as response:
            address = ipaddress.ip_address(response.read(128).decode("ascii").strip())
        if address.version == version:
            public.add(address)
    except Exception:
        continue

if not public:
    sys.exit("не удалось определить внешний IP VPS; установку не начинаю")
wrong = resolved - public
if wrong:
    dns_text = ", ".join(sorted(map(str, resolved)))
    public_text = ", ".join(sorted(map(str, public)))
    sys.exit(
        f"SNI не указывает напрямую на этот VPS. DNS: {dns_text}; "
        f"внешние IP VPS: {public_text}. Проверьте A/AAAA и отключите CDN-проксирование."
    )

print(f"{domain}|{' '.join(str(version) for version in sorted(families))}")
print(f"Домен Nginx проверен: {domain} разрешается только в публичный IP этого VPS.", file=sys.stderr)
PY
}

xui_service_exists() {
    systemctl cat x-ui.service >/dev/null 2>&1 || systemctl cat 3x-ui.service >/dev/null 2>&1
}

check_nginx_ports() {
    command -v ss >/dev/null 2>&1 || die "для проверки портов нужен ss из пакета iproute2"
    local port443 other80
    port443="$(ss -H -ltnp 2>/dev/null | awk '$4 ~ /:443$/ {print}')"
    [[ -z "$port443" ]] || die "порт 443 уже занят; освободите его перед настройкой Nginx:\n$port443"
    other80="$(ss -H -ltnp 2>/dev/null | awk '$4 ~ /:80$/ && $0 !~ /nginx/ {print}')"
    [[ -z "$other80" ]] || die "порт 80 занят не Nginx; освободите его перед выпуском сертификата:\n$other80"
}

check_tcp_port_unused() {
    local port="$1" listeners
    command -v ss >/dev/null 2>&1 || die "для проверки портов нужен ss из пакета iproute2"
    listeners="$(ss -H -ltnp 2>/dev/null | awk -v suffix=":$port" 'substr($4, length($4) - length(suffix) + 1) == suffix {print}')"
    [[ -z "$listeners" ]] || die "TCP-порт $port уже занят; он нужен для Xray inbound:\n$listeners"
}

install_apt_packages() {
    (($# > 0)) || return 0
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y "$@"
}

install_3xui() {
    if xui_service_exists; then
        echo "3x-ui уже установлен; повторную установку пропускаю."
        return
    fi
    if ! command -v curl >/dev/null 2>&1; then
        install_apt_packages ca-certificates curl
    fi
    local installer
    installer="$(mktemp)"
    if ! curl --fail --location --silent --show-error "$XUI_INSTALL_URL" -o "$installer"; then
        rm -f -- "$installer"
        die "не удалось получить официальный установщик 3x-ui"
    fi
    echo "Запускаю официальный установщик 3x-ui. Следуйте его вопросам в терминале."
    if ! bash "$installer"; then
        rm -f -- "$installer"
        die "официальный установщик 3x-ui завершился с ошибкой"
    fi
    rm -f -- "$installer"
}

render_http_config() {
    local stage="$1" tmp ipv6_http=""
    [[ "$NGINX_HAS_IPV6" == 1 ]] && ipv6_http='    listen [::]:80;'
    tmp="$(mktemp)"
    if [[ "$stage" == bootstrap ]]; then
        cat > "$tmp" <<'NGINX'
server {
    listen 80;
__IPV6_HTTP__
    server_name __SNI__;
    root /var/www/vps-tune-local;
    location ^~ /.well-known/acme-challenge/ {
        default_type text/plain;
        try_files $uri =404;
    }
    location / { return 200 "VPS local site is being configured\n"; }
}
NGINX
    else
        cat > "$tmp" <<'NGINX'
server {
    listen 80;
__IPV6_HTTP__
    server_name __SNI__;
    root /var/www/vps-tune-local;
    location ^~ /.well-known/acme-challenge/ {
        default_type text/plain;
        try_files $uri =404;
    }
    location / { return 200 "VPS local HTTPS fallback is ready\n"; }
}

server {
    listen 127.0.0.1:8443 ssl;
    server_name __SNI__;
    root /var/www/vps-tune-local;
    index index.html;
    ssl_certificate /etc/letsencrypt/live/__SNI__/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/__SNI__/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
}
NGINX
    fi
    sed -e "s/__SNI__/$NGINX_DOMAIN/g" -e "s/__IPV6_HTTP__/$ipv6_http/" "$tmp" > "$NGINX_HTTP_CONF"
    rm -f -- "$tmp"
    chmod 0644 "$NGINX_HTTP_CONF"
}

setup_nginx_scheme() {
    check_nginx_ports
    [[ ! -e "$NGINX_HTTP_CONF" && ! -e "$NGINX_STREAM_CONF" ]] || \
        die "найдена предыдущая конфигурация установщика Nginx; автоматическую перезапись не выполняю"

    install_apt_packages ca-certificates nginx libnginx-mod-stream certbot
    [[ -f /etc/nginx/nginx.conf ]] || die "не найден /etc/nginx/nginx.conf"
    grep -Eq '^[[:space:]]*include[[:space:]]+/etc/nginx/modules-enabled/\*\.conf;' /etc/nginx/nginx.conf || \
        die "nginx.conf не загружает modules-enabled/*.conf; требуется ручная настройка"
    grep -Eq '^[[:space:]]*include[[:space:]]+/etc/nginx/conf\.d/\*\.conf;' /etc/nginx/nginx.conf || \
        die "nginx.conf не загружает conf.d/*.conf; требуется ручная настройка"
    grep -RqsE 'load_module[[:space:]].*ngx_stream_module\.so' /etc/nginx/modules-enabled || \
        die "модуль Nginx stream не активирован пакетом libnginx-mod-stream"
    if nginx -T 2>&1 | grep -Eq '^[[:space:]]*stream[[:space:]]*\{'; then
        die "в Nginx уже есть stream-блок; автоматическую настройку не выполняю"
    fi
    nginx -t
    if nginx -T 2>/dev/null | awk -v domain="$NGINX_DOMAIN" \
        '$1 == "server_name" { for (i=2; i<=NF; i++) { gsub(/;/, "", $i); if ($i == domain) found=1 } } END { exit !found }'; then
        die "домен $NGINX_DOMAIN уже настроен в Nginx; автоматическую настройку не выполняю"
    fi
    systemctl enable --now nginx
    check_nginx_ports
    [[ ! -e "$LOCAL_WEB_ROOT" ]] || die "$LOCAL_WEB_ROOT уже существует; оставляю его без изменений"

    install -d -m 0755 "$LOCAL_WEB_ROOT"
    cat > "$LOCAL_WEB_ROOT/index.html" <<'HTML'
<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Welcome</title>
<body><h1>Welcome</h1><p>The local HTTPS site is online.</p></body></html>
HTML
    chmod 0644 "$LOCAL_WEB_ROOT/index.html"
    render_http_config bootstrap
    if ! nginx -t || ! systemctl reload nginx; then
        rm -f -- "$NGINX_HTTP_CONF" "$LOCAL_WEB_ROOT/index.html"
        rmdir "$LOCAL_WEB_ROOT" 2>/dev/null || true
        die "не удалось включить временный HTTP-сайт; Nginx-конфиг установщика удалён"
    fi

    local certbot_args=(certonly --webroot --webroot-path "$LOCAL_WEB_ROOT" --domain "$NGINX_DOMAIN" --non-interactive --agree-tos)
    if [[ -n "$CERTBOT_EMAIL" ]]; then
        certbot_args+=(--email "$CERTBOT_EMAIL")
    else
        certbot_args+=(--register-unsafely-without-email)
    fi
    if ! certbot "${certbot_args[@]}"; then
        rm -f -- "$NGINX_HTTP_CONF" "$LOCAL_WEB_ROOT/index.html"
        rmdir "$LOCAL_WEB_ROOT" 2>/dev/null || true
        nginx -t && systemctl reload nginx || true
        die "Let's Encrypt не выдал сертификат. Проверьте DNS и доступность порта 80 снаружи; установку можно повторить."
    fi
    systemctl enable --now certbot.timer || \
        die "сертификат получен, но не удалось включить автоматическое продление certbot.timer"
    [[ -s "/etc/letsencrypt/live/$NGINX_DOMAIN/fullchain.pem" && -s "/etc/letsencrypt/live/$NGINX_DOMAIN/privkey.pem" ]] || \
        die "certbot завершился без полного набора сертификата"

    render_http_config final
    local ipv6_stream=""
    [[ "$NGINX_HAS_IPV6" == 1 ]] && ipv6_stream='    listen [::]:443 ipv6only=on;'
    cat > "$NGINX_STREAM_CONF" <<'NGINX'
stream {
    map $ssl_preread_server_name $vps_tune_sni_backend {
        __SNI__ 127.0.0.1:1448;
        default 127.0.0.1:8443;
    }
    server {
        listen 443;
__IPV6_STREAM__
        proxy_connect_timeout 3s;
        proxy_timeout 1h;
        proxy_pass $vps_tune_sni_backend;
        ssl_preread on;
    }
}
NGINX
    local tmp_stream
    tmp_stream="$(mktemp)"
    sed -e "s/__SNI__/$SNI_DOMAIN/g" -e "s/__IPV6_STREAM__/$ipv6_stream/" "$NGINX_STREAM_CONF" > "$tmp_stream"
    cat "$tmp_stream" > "$NGINX_STREAM_CONF"
    rm -f -- "$tmp_stream"
    chmod 0644 "$NGINX_STREAM_CONF"
    if ! nginx -t; then
        rm -f -- "$NGINX_STREAM_CONF"
        render_http_config bootstrap
        nginx -t && systemctl reload nginx || true
        die "проверка Nginx не прошла; stream-конфиг удалён, временный HTTP-сайт оставлен"
    fi
    if ! systemctl reload nginx; then
        rm -f -- "$NGINX_STREAM_CONF"
        render_http_config bootstrap
        nginx -t && systemctl reload nginx || true
        die "не удалось перечитать Nginx; stream-конфиг удалён, временный HTTP-сайт оставлен"
    fi
    echo "Nginx готов: :443 → Xray 127.0.0.1:1448 для SNI $SNI_DOMAIN; прочий TLS → HTTPS-сайт $NGINX_DOMAIN на 127.0.0.1:8443."
}

[[ $EUID -eq 0 ]] || die "запустите от root: sudo ./install.sh"
[[ -t 0 ]] || die "нужен интерактивный терминал"
command -v systemctl >/dev/null 2>&1 || die "нужен systemd"
command -v python3 >/dev/null 2>&1 || die "для предварительной проверки SNI нужен python3"
[[ -r /etc/os-release ]] || die "не удалось определить дистрибутив Linux"
. /etc/os-release
case "${ID:-} ${ID_LIKE:-}" in
    *debian*|*ubuntu*) ;;
    *) die "поддерживаются Debian и Ubuntu" ;;
esac

echo "Выберите компоненты. Пустой ответ означает «нет». Все выборы и проверка SNI выполняются до установки."
INSTALL_XUI=0
INSTALL_NGINX=0
INSTALL_BLOCKLIST=0
APPLY_TUNE=0
SNI_DOMAIN=""
NGINX_DOMAIN=""
NGINX_HAS_IPV6=0
CERTBOT_EMAIL=""

if ask_yes_no "Установить 3x-ui?"; then
    INSTALL_XUI=1
fi
if ask_yes_no "Настроить Nginx со stream на :443 и локальным HTTPS-сайтом?"; then
    INSTALL_NGINX=1
fi
if (( INSTALL_XUI || INSTALL_NGINX )); then
    ask_sni
fi
if (( INSTALL_NGINX )); then
    ask_nginx_domain
    read -r -p "Email для уведомлений Let's Encrypt (можно оставить пустым): " CERTBOT_EMAIL || die "не удалось прочитать email"
fi
if ask_yes_no "Установить Dynamic 3x-ui / Xray threat blocklist?"; then
    INSTALL_BLOCKLIST=1
fi
if ask_yes_no "После установки применить настройки из tune.sh?"; then
    APPLY_TUNE=1
fi

if [[ -n "$SNI_DOMAIN" ]]; then
    echo "Проверяю DNS SNI до установки компонентов…"
    SNI_CHECK="$(validate_domain "$SNI_DOMAIN" sni)" || die "проверка SNI не пройдена; ничего не устанавливалось"
    SNI_DOMAIN="${SNI_CHECK%%|*}"
fi
if [[ -n "$NGINX_DOMAIN" ]]; then
    [[ "$NGINX_DOMAIN" != "$SNI_DOMAIN" ]] || \
        die "укажите отдельный домен Nginx: он должен отличаться от SNI Xray"
    echo "Проверяю отдельный домен Nginx до установки компонентов…"
    NGINX_CHECK="$(validate_domain "$NGINX_DOMAIN" nginx)" || die "проверка домена Nginx не пройдена; ничего не устанавливалось"
    NGINX_DOMAIN="${NGINX_CHECK%%|*}"
    NGINX_FAMILIES="${NGINX_CHECK#*|}"
    if [[ " $NGINX_FAMILIES " == *" 6 "* ]]; then
        NGINX_HAS_IPV6=1
    fi
fi

if (( INSTALL_NGINX )); then
    command -v apt-get >/dev/null 2>&1 || die "для настройки Nginx нужен apt-get"
    check_nginx_ports
    [[ ! -e "$LOCAL_WEB_ROOT" ]] || die "$LOCAL_WEB_ROOT уже существует; автоматическую перезапись не выполняю"
    [[ ! -e "$NGINX_HTTP_CONF" && ! -e "$NGINX_STREAM_CONF" ]] || \
        die "найдена предыдущая конфигурация установщика Nginx; сначала проверьте её вручную"
fi

PANEL_PRESENT=0
xui_service_exists && PANEL_PRESENT=1 || true
CONFIGURE_XUI=0
if (( INSTALL_XUI )); then
    CONFIGURE_XUI=1
elif (( INSTALL_NGINX && PANEL_PRESENT )); then
    CONFIGURE_XUI=1
elif (( INSTALL_NGINX )); then
    die "режим Nginx → Xray требует установленную 3x-ui; выберите установку 3x-ui"
fi

if (( CONFIGURE_XUI )); then
    [[ -f "$PROJECT_DIR/xui-xhttp-inbound/create.py" ]] || \
        die "не найден модуль создания XHTTP inbound в $PROJECT_DIR/xui-xhttp-inbound"
    if (( INSTALL_NGINX )); then
        check_tcp_port_unused 1448
    else
        check_tcp_port_unused 443
    fi
fi

if (( INSTALL_BLOCKLIST )) && { (( ! INSTALL_XUI )) || (( PANEL_PRESENT )); }; then
    [[ -f "$PROJECT_DIR/xui-threatblocklist/xui-threatblocklist.py" ]] || \
        die "не найден модуль xui-threatblocklist в $PROJECT_DIR"
    echo "Проверяю существующую 3x-ui для установки blocklist…"
    python3 "$PROJECT_DIR/xui-threatblocklist/xui-threatblocklist.py" detect || \
        die "3x-ui не обнаружена; до исправления установку не начинаю"
fi

(( INSTALL_XUI )) && install_3xui
(( INSTALL_NGINX )) && setup_nginx_scheme
if (( APPLY_TUNE )); then
    [[ -f "$PROJECT_DIR/tune.sh" ]] || die "не найден $PROJECT_DIR/tune.sh"
    bash "$PROJECT_DIR/tune.sh"
fi
if (( CONFIGURE_XUI )); then
    if (( INSTALL_NGINX )); then
        python3 "$PROJECT_DIR/xui-xhttp-inbound/create.py" \
            --sni "$SNI_DOMAIN" --listen 127.0.0.1 --port 1448 \
            --client-address "$NGINX_DOMAIN"
    else
        python3 "$PROJECT_DIR/xui-xhttp-inbound/create.py" \
            --sni "$SNI_DOMAIN" --port 443
    fi
fi
if (( INSTALL_BLOCKLIST )); then
    [[ -f "$PROJECT_DIR/xui-threatblocklist/xui-threatblocklist.py" ]] || \
        die "не найден модуль xui-threatblocklist в $PROJECT_DIR"
    python3 "$PROJECT_DIR/xui-threatblocklist/xui-threatblocklist.py" install
fi

echo
echo "Установка завершена."
if (( INSTALL_NGINX )); then
    echo "Отдельный домен Nginx/сайта (проверен): $NGINX_DOMAIN"
    echo "Внешний SNI Xray (DNS проверен): $SNI_DOMAIN"
    echo "Создан XHTTP/REALITY inbound на 127.0.0.1:1448 и один клиент out. Клиент подключается к $NGINX_DOMAIN:443 с SNI $SNI_DOMAIN."
    echo "Nginx направляет SNI $SNI_DOMAIN в Xray; остальные TLS-запросы — на локальный сайт $NGINX_DOMAIN. Откройте TCP 80 и 443 во внешнем firewall."
elif [[ -n "$SNI_DOMAIN" ]]; then
    echo "SNI DNS проверен для 3x-ui: $SNI_DOMAIN"
    echo "Создан XHTTP/REALITY inbound на порту 443 и один клиент out; SNI/target: $SNI_DOMAIN. Клиентская ссылка выведена выше."
fi
if (( INSTALL_BLOCKLIST )); then
    echo "Статус blocklist: sudo /usr/local/sbin/xui-threatblocklist-update status"
fi
