# Dynamic 3x-ui / Xray threat blocklist

This standalone utility installs a systemd updater for 3x-ui and Xray. It fetches high-confidence malicious network feeds and replaces the tagged Xray routing rule through the local RoutingService API. The panel and Xray process are not restarted.

## Install

Run on the VPS as root, from a checkout of this project:

    cd xui-threatblocklist
    sudo python3 xui-threatblocklist.py detect
    sudo python3 xui-threatblocklist.py install

To keep a known client address out of the block rule, add an IP exclusion:

    sudo python3 xui-threatblocklist.py install --exclude-ip 203.0.113.10

Repeat the option to exclude more addresses. Existing exclusions are retained on reinstall. If an excluded address is inside a listed CIDR, the updater splits that network so the exact address stays out of the blocked range.

Check the timer and active Xray rule:

    sudo python3 xui-threatblocklist.py status

The installer detects the running 3x-ui service, Xray binary and config, 3x-ui database, and local Xray API. It requires the API RoutingService to be enabled and reachable on a loopback address. If that prerequisite is missing, installation stops and reports the issue; it does not change the Xray API configuration or restart the panel.

## Sources and schedule

- Spamhaus DROP IPv4 and IPv6: refreshed at most once per day. The feed covers high-confidence malicious network ranges.
- Feodo Tracker recommended C2 IP list: refreshed every 15 minutes. This feed covers several tracked botnet families and prioritizes currently active or recently active C2 addresses.

The systemd timer starts three minutes after boot and then runs every 15 minutes. Each run validates feeds, keeps a bounded local cache for temporary network failures, updates the 3x-ui Xray template and runtime config, and applies the complete routing table live through Xray RoutingService. It keeps existing route order and inserts the managed rule after the private-IP block. The updater does not restart 3x-ui or Xray.

This is not a complete list of every botnet. Spamhaus and Feodo publish the specific network and C2 indicators described on their sites:

- https://www.spamhaus.org/blocklists/do-not-route-or-peer/
- https://feodotracker.abuse.ch/blocklist/

## Files created on the VPS

- /usr/local/sbin/xui-threatblocklist-update — installed updater
- /etc/xui-threatblocklist.json — detected paths and excluded IP addresses
- /etc/systemd/system/xui-threatblocklist-update.service
- /etc/systemd/system/xui-threatblocklist-update.timer
- /var/lib/xui-threatblocklist — feed cache and live-rule fingerprint
- /var/backups/x-ui-threatblocklist — backups of changed Xray config and 3x-ui database

## Динамический список угроз для 3x-ui / Xray

Это отдельная утилита: она находит работающие 3x-ui и Xray, проверяет доступность локального RoutingService, а затем устанавливает systemd-службу и таймер. Правило маршрутизации обновляется в работающем Xray через API; панель и Xray не перезапускаются.

Установка на VPS от root:

    cd xui-threatblocklist
    sudo python3 xui-threatblocklist.py detect
    sudo python3 xui-threatblocklist.py install

Чтобы навсегда исключить IP клиента из блокировки:

    sudo python3 xui-threatblocklist.py install --exclude-ip 203.0.113.10

Исключения сохраняются при повторной установке. Если исключённый IP входит в заблокированную CIDR-сеть, установщик разделяет сеть так, чтобы этот адрес не попал под блокировку.

Проверка таймера и активного правила:

    sudo python3 xui-threatblocklist.py status

Обновляются Spamhaus DROP IPv4/IPv6 не чаще раза в сутки и рекомендованный список Feodo Tracker каждые 15 минут. Таймер стартует через три минуты после загрузки VPS, затем срабатывает каждые 15 минут.

Для live-обновления в Xray уже должны быть настроены локальный inbound API и RoutingService. Если их нет, установщик остановится и сообщит об этом; он не меняет конфигурацию API и не перезапускает 3x-ui автоматически.
