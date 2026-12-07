# vps_tune_script

## Стартовый установщик

Для первого запуска на Debian/Ubuntu:

```bash
git clone --depth 1 --single-branch --branch main https://github.com/elabunsky/vps_tune_script.git
cd vps_tune_script
sudo ./install.sh
```

Установщик задаёт четыре вопроса; пустой ответ означает «нет». До установки он проверяет, что SNI разрешается через DNS. SNI может указывать на внешний TLS-сайт/CDN. Если выбрана схема Nginx, установщик отдельно запрашивает домен локального сайта и проверяет, что его DNS A/AAAA указывает напрямую на публичный IP VPS.

Если 3x-ui уже установлена и нужно добавить этот inbound и клиента, ответьте «да» на вопрос про 3x-ui: повторная установка панели будет пропущена.

1. **3x-ui** — запускает официальный интерактивный установщик [MHSanaei/3x-ui](https://github.com/MHSanaei/3x-ui/wiki/Installation). Проверяет, что SNI разрешается в DNS; внешний адрес, в том числе CDN, допустим. После установки автоматически создаёт VLESS XHTTP/REALITY inbound с `serverNames` из SNI и `target` `SNI:443`, а также ровно одного клиента `out` без лимита трафика и срока действия. XHTTP использует `path=/`, `mode=auto`; sniffing включён с `http,tls`, без `quic` и `fakedns`, как в `tune.sh`. Без Nginx inbound слушает порт `443`.
2. **Nginx и локальный HTTPS-сайт** — отдельно запрашивает домен для Nginx и проверяет, что он указывает напрямую на VPS. Ставит Nginx, stream-модуль и Certbot, получает сертификат Let's Encrypt для этого домена и настраивает публичный `:443`: введённый SNI Xray → созданный inbound на `127.0.0.1:1448`, остальные TLS-запросы → локальный HTTPS-сайт на `127.0.0.1:8443`. Клиент подключается к домену Nginx на порту `443`, передавая тот же внешний SNI. Порты TCP 80 и 443 должны быть доступны извне; firewall установщик не меняет. Режим Nginx требует установленную или выбранную к установке 3x-ui.
3. **Dynamic 3x-ui / Xray threat blocklist** — устанавливает отдельный модуль. Если для включения RoutingService потребуется перезапуск 3x-ui, скрипт модуля предупредит об этом и выполнит его один раз.
4. **Настройки `tune.sh`** — запускает полный `tune.sh` последним шагом после остальных выбранных установок. Если `/dev/zram0` ещё нет, скрипт предложит размер ZRAM: 1×, 1,5× или 2× RAM либо свой размер в МиБ. Существующий ZRAM не изменяется. Это обычный режим без `--restart-xray`; если изменится sniffing, скрипт покажет команду для перезапуска Xray.

После добавления inbound установщик кратко останавливает и запускает 3x-ui, чтобы применить конфигурацию. Клиентская ссылка `out` выводится в терминале; в режиме Nginx в ней используется введённый домен, а без Nginx — определённый внешний IP VPS. Перед добавлением проверяется, что нужный порт свободен. Установщик создаёт резервную копию базы 3x-ui перед изменением.

Установщик работает от root и требует systemd, Python 3 и доступ в интернет. Для автоматической схемы Nginx порты 80/443 должны быть свободны для указанных служб. Существующие файлы конфигурации установщик не перезаписывает.

## Interactive first-run installer

On a Debian or Ubuntu VPS, run `sudo ./install.sh` from the project checkout. It asks whether to install 3x-ui, configure Nginx with a local HTTPS site, install the dynamic threat blocklist, and apply the full `tune.sh` settings. Blank answers mean no. All choices are collected before installation.

If 3x-ui is already installed and you want the inbound and client created, answer yes to the 3x-ui question; the panel installation itself will be skipped.

When 3x-ui or Nginx is selected, the installer asks for an Xray SNI and verifies that it resolves in DNS; it may point to an external TLS site or CDN. It creates a VLESS XHTTP/REALITY inbound with `serverNames` set to the Xray SNI and `target` set to `<SNI>:443`, plus one unlimited client named `out`. XHTTP uses `path=/` and `mode=auto`; sniffing is enabled for `http,tls` only, following the `tune.sh` exclusions for `quic` and `fakedns`. Without Nginx, the inbound listens on port `443`. The Nginx option asks separately for the local site's domain and requires its DNS A/AAAA records to point directly to this VPS. It obtains a Let's Encrypt certificate for that domain and routes public `:443` traffic for the entered Xray SNI to the inbound at `127.0.0.1:1448`; other TLS traffic goes to the local HTTPS site at `127.0.0.1:8443`. Clients connect to the Nginx domain on port `443` while sending the Xray SNI. TCP ports 80 and 443 must be reachable from outside. The installer backs up the 3x-ui database and restarts the panel once to apply the inbound; it prints the `out` share link. The `tune.sh` option runs its normal full mode without restarting Xray; it prints a restart command if the sniffing config changes. If zram is absent, `tune.sh` prompts for 1x, 1.5x, 2x RAM or a custom MiB size; existing zram is left as is.

## Dynamic 3x-ui / Xray threat blocklist

Отдельный модуль проекта для 3x-ui/Xray: находит панель, конфигурацию и базу 3x-ui, сам включает RoutingService, загружает Spamhaus DROP и Feodo Tracker и применяет IP/CIDR-правило через Xray API. Если локальный API/RoutingService ещё не активен, установка настроит его и один раз перезапустит 3x-ui; клиенты кратковременно переподключатся. Дальнейшие обновления работают без перезапусков. Feodo обновляется каждые 15 минут, Spamhaus — раз в сутки.

Быстрая установка на VPS:

    git clone --depth 1 --single-branch --branch main https://github.com/elabunsky/vps_tune_script.git
    cd vps_tune_script/xui-threatblocklist
    sudo python3 xui-threatblocklist.py detect
    sudo python3 xui-threatblocklist.py install
    sudo python3 /usr/local/sbin/xui-threatblocklist-update status

Это отдельный модуль: обычный запуск tune.sh его не устанавливает. Он сам включает локальный RoutingService и при необходимости перезапускает 3x-ui один раз для активации. Подробности и IP-исключения: [xui-threatblocklist/README.md](xui-threatblocklist/README.md).

## SNI Xray и отдельный домен для Nginx

SNI для Xray/REALITY и домен локального сайта Nginx — разные значения. SNI может быть внешним TLS-сайтом (например, `ruutu.fi`) и не обязан разрешаться в IP VPS. Домен для Nginx должен принадлежать вам и напрямую указывать на VPS, потому что на него выпускается сертификат и с него отдается локальный сайт.

Важно для REALITY: Xray пересылает не прошедшие проверку подключения на `target`. Если выбранный сайт находится за CDN, VPS может стать TCP-форвардером к CDN и быть использован после сканирования. Nginx отсеивает подключения с другими SNI, но это не ограничивает трафик, который пришёл с ожидаемым SNI. [Предупреждение и детали в документации Xray](https://xtls.github.io/en/config/transports/reality.html).

Общая схема настройки:

1. Для локального сайта создайте отдельную DNS-запись A на IP VPS. Публикуйте AAAA, только если IPv6 тоже ведёт на VPS. Не включайте CDN-проксирование для домена Nginx: Certbot должен проверить доступность порта 80.
2. Настройте HTTPS-виртуальный хост Nginx для собственного домена с сертификатом, TLS 1.2/1.3 и обычной страницей на **`127.0.0.1:8443`**. Внутренние порты наружу не открывайте.
3. Если Nginx принимает публичный `:443`, включите `stream` с `ssl_preread` и направьте введённый Xray SNI (например, `ruutu.fi`) на Xray `127.0.0.1:1448`; `default` отправляйте на локальный сайт `127.0.0.1:8443`. TLS проходит насквозь до Xray.
4. Настройте Xray inbound с транспортом **XHTTP** и REALITY: `serverNames: ["<SNI>"]`, `target: "<SNI>:443"` (в старых конфигурациях — `dest`). С Nginx inbound слушает `127.0.0.1:1448`; клиенты подключаются к собственному домену Nginx или IP VPS на порту **443** и передают внешний SNI. Без Nginx inbound слушает публичный `443`. Согласуйте XHTTP path и Host с inbound.
5. Проверьте DNS, `nginx -t`, конфиг Xray и HTTPS из внешней сети (`curl -I https://vpn.example.com`), затем подключение VPN. Локальный сайт можно проверить через `curl --resolve vpn.example.com:8443:127.0.0.1 https://vpn.example.com:8443/`. Reload Nginx выполняйте после успешной проверки; отдельно проверяйте продление сертификата.

Схема: **клиент (адрес VPS, SNI внешнего сайта) → Nginx stream :443 → Xray 127.0.0.1:1448; другие SNI → локальный HTTPS-сайт на отдельном домене Nginx**. SNI-маршрутизация различает имена, а не браузер и VPN с одинаковым именем.

На `moscow` при проверке 7 ноября 2026 года собственный домен уже указывал на IP VPS, а его SNI направлялся Nginx в локальный Xray на `1448`. Это пример устройства сервера, не готовый конфиг для копирования. `tune.sh` настраивает лимиты Nginx, но не создаёт домен, сертификат, stream-map или REALITY inbound — их нужно настроить отдельно.

Документация: [Nginx ssl_preread](https://nginx.org/en/docs/stream/ngx_stream_ssl_preread_module.html), [Xray REALITY](https://xtls.github.io/en/config/transports/reality.html).

Набор скриптов и настроек для небольшого Linux VPS (VPN-сервер / тг-боты на ~1 ГБ RAM), который устраняет типовые симптомы деградации:

1. **Фризы, «зависание» SSH** — при переполнении conntrack-таблицы ядро начинает дропать пакеты новых соединений.
2. **Ложное ощущение дискового свопа** — когда холодные страницы вытесняются на диск, а не в быстрый zram.
3. **Тормоза и разрывы под нагрузкой** — маленькие сетевые буферы и очереди, копящиеся TIME_WAIT-сокеты.
4. **Неправильный сниффинг xray** — `fakedns` и `quic` в `destOverride` ломают/замедляют проксирование реального трафика.
5. **Ограничения Nginx** — низкие лимиты файловых дескрипторов systemd/master и worker-процессов, маленький `worker_connections`.

Настройки сохраняются в sysctl/modprobe, systemd и конфигурациях соответствующих сервисов. Nginx получает изменения workers через reload, а лимит master от systemd — при следующем запуске либо с `--restart-nginx`. Секция Nginx идемпотентна: повторный запуск с теми же значениями не переписывает файлы, не создаёт новые backup и не перезагружает сервис. Полный запуск также меняет DNS, swap, сеть и xray; для отдельной настройки Nginx используйте `--nginx-only`.

Поддерживается Linux с systemd, прежде всего Debian/Ubuntu. Нужны root и `python3` для секции Nginx. Если Nginx не установлен, секция пропускается; скрипт его не устанавливает.

## Что настраивает

### 1. Своп / zram
Скрипт проверяет наличие `/dev/zram0`: если его нет, интерактивный запуск предлагает размер **1×, 1,5× или 2× физической RAM либо своё значение в МиБ** (по умолчанию выбран вариант 1,5×). Затем создаёт zram с алгоритмом lz4, приоритетом 100 и автозапуском через `zram-setup.service`. Для неинтерактивного запуска по умолчанию остаётся 1536 МиБ; размер можно задать параметром `--zram-size` (64–1048576 МиБ). Если zram уже есть, его размер не меняется.

| Параметр | Значение | Зачем |
|---|---|---|
| `vm.swappiness` | `60` | Как на `moscow`: разрешить своевременное вытеснение в swap/zram при нехватке RAM |
| `vm.page-cluster` | `0` | Вытеснять страницы по одной — правильное поведение для zram |

`vm.watermark_scale_factor=150` также перенесён с `moscow`: увеличивает запас для фонового освобождения памяти (единицы — 1/10000, то есть 1,5%). `swappiness=0` откладывает swap до сильного дефицита памяти; для VPS с 1 ГБ это может приводить к задержкам освобождения памяти. Значение `60` — текущий рабочий вариант сервера, не универсальный оптимум. [Описание параметров ядра](https://docs.kernel.org/admin-guide/sysctl/vm.html#swappiness).

На `moscow` 7 ноября 2026 года: 956 МиБ RAM, zram 1536 МиБ с приоритетом 100 и резервный `/swapfile` 512 МиБ с приоритетом 10; `page-cluster=0`, `watermark_scale_factor=150`. Эти VM-параметры также заданы в профиле TuneD `vpn-zram`: при ручной настройке учитывайте его, иначе он может вернуть свои значения. Скрипт не редактирует профили TuneD, не создаёт резервный swap-файл и не меняет размер существующего zram. Логический размер zram не равен занятой физической RAM. Остальные сетевые значения проверены по серверу; его повышенные лимиты Nginx/systemd сохраняются. Настройки DNS зависят от окружения: на `moscow` отдельный dnsmasq слушает `127.0.0.2`; полный запуск скрипта использует свою схему системного resolver, а не копирует её с сервера. Проверка сервера выполнялась только на чтение.

### 2. Conntrack
| Параметр | Значение | Зачем |
|---|---|---|
| `nf_conntrack_max` | `131072` | Как на `moscow`: запас ёмкости таблицы; при её переполнении ядро дропает пакеты новых соединений |
| hashsize | `32768` | Размер хэш-таблицы (`max / 4`), переживает ребут через `modprobe.d`; большее текущее значение сохраняется |
| `nf_conntrack_tcp_timeout_established` | `86400` | Записи «мертвых» TCP-сессий живут сутки, а не 5 дней — меньше мусора в таблице |

Более высокий текущий `nf_conntrack_max` и более короткий established timeout сохраняются и в runtime, и в файле для следующей загрузки.

### 3. TCP-стек (буферы и очереди)
| Параметр | Значение | Зачем |
|---|---|---|
| `net.ipv4.tcp_rmem` / `tcp_wmem` | `4096 87380 16777216` / `4096 87380 16777216` | Буферы приёма/передачи: min/default/max. Потолок 16 МБ — чтобы длинные VPN-туннели не упирались в буфер |
| `net.core.rmem_max` / `wmem_max` | `16777216` | Абсолютный потолок буферов сокета |
| `net.core.default_qdisc` / `tcp_congestion_control` | `fq` / `bbr` | BBR поверх fq — проверенная связка для прокси-сервера |
| `net.ipv4.ip_forward` | `1` | Форвардинг пакетов — обязателен для VPN-сервера |
| `net.ipv4.tcp_fin_timeout` | `20` | Таймаут осиротевших соединений FIN_WAIT_2 (не TIME_WAIT) |
| `net.ipv4.tcp_tw_reuse` | `1` | Переиспользовать сокеты в TIME_WAIT для новых соединений |
| `net.ipv4.tcp_max_syn_backlog` | `8192` | Очередь полуоткрытых SYN — запас на всплески подключений VPN-клиентов |
| `net.core.somaxconn` | `4096` | Глубина accept-очереди (nginx/xray) |
| `net.core.netdev_max_backlog` | `8192` | Очередь входящих пакетов в ядре |
| `net.ipv4.tcp_syncookies` | `1` | Выживание при SYN-flood |
| `net.ipv4.tcp_fastopen` | `3` | TCP Fast Open на клиент и сервер — минус один RTT на установку |
| `net.ipv4.tcp_keepalive_time` | `300` | Через сколько простоя слать keepalive-пробы — мёртвые соединения выявляются быстрее |
| `net.ipv4.tcp_notsent_lowat` | `131072` | Не копить большие неотправленные очереди в сокете — ниже задержка |

### 4. Сниффинг xray
Скрипт находит конфиги xray (x-ui и standalone) и убирает `fakedns` и `quic` из `sniffing.destOverride` у всех inbound. Эти протоколы в сниффинге ломают/замедляют проксирование реального трафика. Изменение требует рестарта xray: `sudo ./tune.sh --restart-xray` (или через панель x-ui).

### 5. DNS-кэш
Ставит **dnsmasq** как системный резолвер вместо stub'а systemd-resolved. Кэш 10000 записей и `min-cache-ttl=3600` — записи держатся минимум час, даже если upstream-TTL короткий (у google ~300с). На боевом боксе это опустило `systemd-resolved` с 4.1% → 0.3% CPU и убрало шторм upstream-DNS (~98 запр/сек). Cutover безопасный: dnsmasq сначала поднимается и проверяется, и только потом переключается `/etc/resolv.conf` (который дополнительно защищается `chattr +i` от перезаписи cloud-init'ом при будущих загрузках). Tailscale MagicDNS сохраняется через форвард `*.ts.net` → `100.100.100.100` (автодетект tailscale0).

### 6. Сетевые кольца и UDP
Скрипт определяет физические интерфейсы и выставляет основные RX/TX-кольца в максимум, который сообщает драйвер через `ethtool -g`. Например: `ens192` на fn — 4096/4096, `ens3` на moscow — 256/256. Неподдерживаемые интерфейсы пропускаются; RX Mini/Jumbo не меняются. При загрузке `network-ring-max.service` заново определяет интерфейсы и их максимумы. Изменение колец может кратковременно прервать сетевой обмен.

`net.core.rmem_default` и `net.core.wmem_default` устанавливаются в **1048576 (1 МиБ)**; пределы остаются **16777216 (16 МиБ)**. Это запас для всплесков UDP. Значения по умолчанию действуют на новые сокеты; уже открытые сохраняют размеры до пересоздания, а приложение может задавать собственный размер. Сервисы автоматически не перезапускаются.

`Udp.RcvbufErrors` и `Udp.SndbufErrors` — накопленные счётчики. Скрипт выводит их как статистику с момента загрузки, не сбрасывает и не объявляет старое ненулевое значение текущей неисправностью. Для проверки нужны два замера под нагрузкой: важно отсутствие **новых** потерь. Увеличение буферов не гарантирует нулевые потери, если приложение не успевает читать данные.

### 7. Nginx: файловые дескрипторы и соединения

| Параметр | Минимальная цель | Контекст |
|---|---|---|
| `LimitNOFILE` | `262144` для soft и hard | Управляемый drop-in `nginx.service`; сохраняется больший существующий soft/hard |
| `worker_rlimit_nofile` | `262144` | `main`, лимит каждого worker |
| `worker_connections` | `32768` | `events`, соединения на worker |

Более высокие текущие значения сохраняются. Лимит worker дополнительно увеличивается, если нужен запас `worker_connections + 1024` для логов и других файлов. `fs.nr_open` проверяется, но не меняется; если нужное значение превышает потолок ядра, секция завершается ошибкой до изменения файлов. `fs.file-max`, глобальные лимиты systemd и `/etc/security/limits.conf` эта секция не меняет.

`worker_connections` учитывает клиентские **и upstream-соединения**: reverse proxy обычно расходует как минимум два соединения на клиента. Это ёмкость, а не обещание выдержать столько клиентов: RAM, TLS и приложение могут ограничить нагрузку раньше. `worker_processes` и выбор event method остаются прежними.

Секция поддерживает обычный `nginx.service` с root master, тем же бинарником из PATH и его стандартным конфигом (`--conf-path` из `nginx -V`). Читает `include` в `main` и `events`, обновляет существующие директивы в их файлах, сохраняет комментарии; симлинки конфигов сохраняются, меняются их целевые файлы. Custom `-c`/`-p`, обёртки запуска, бесконечные лимиты и неоднозначная/неподдерживаемая структура конфигурации требуют ручной настройки. В этом случае файлы не меняются.

Порядок применения:

1. Проверить исходный конфиг через `nginx -t`, рассчитать значения и заблокировать параллельный запуск секции.
2. Сохранить изменяемые файлы и `manifest.json` в отдельный каталог `/var/backups/vps-tune/nginx/<timestamp>-<random>/`. В manifest `null` означает, что файл до запуска отсутствовал.
3. Атомарно заменить конфиги, выполнить `nginx -t` и `systemctl daemon-reload`, проверить эффективные soft/hard лимиты systemd.
4. Для работающего Nginx выполнить reload при изменении конфигурации или устаревших лимитах workers, дождаться новых workers и проверить их реальные soft/hard лимиты через `/proc`. Остановленный сервис оставить остановленным.
5. При ошибке записи, проверки, reload/restart или проверки workers восстановить прежние файлы, удалить новые, перечитать systemd и при необходимости восстановить работу сервиса. Backup сохраняется; ошибка восстановления выводится отдельно. Откат относится только к секции Nginx, а не к уже применённым DNS/sysctl/xray изменениям. SIGKILL, отключение питания и параллельное редактирование сторонними программами не покрываются транзакцией.

Обычный **reload не изменяет лимиты существующего master**. `--restart-nginx` перезапускает активный сервис, только если лимит master ниже требуемого, и проверяет результат. Рестарт кратковременно прерывает соединения; без флага секция сообщает о необходимости рестарта. При повторном запуске без изменений и без флага рестарта reload/restart не выполняется. `--nginx-only --dry-run` показывает план без записи файлов и без reload/restart.

На проверенном сервере исходно были systemd/master `1024:524288`, workers `65535:65535` и `worker_connections=32768`. План сохраняет service hard-limit `524288`, поднимает service soft до `524288` и workers до `262144`. Это пример, фактические значения скрипт определяет на каждом сервере.

Документация: [Nginx core directives](https://nginx.org/en/docs/ngx_core_module.html), [systemd.exec resource limits](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#Process%20Properties).

## Использование

```bash
cd ~/vps_tune_script
sudo ./tune.sh                 # применить все секции (включая dnsmasq-кэш)
sudo ./tune.sh --dry-run       # показать, что изменится, не меняя ничего
sudo ./tune.sh --restart-xray  # после патча сниффинга — рестарт x-ui/xray
sudo ./tune.sh --nginx-only --dry-run  # только план Nginx
sudo ./tune.sh --nginx-only            # Nginx: backup + проверка + reload
sudo ./tune.sh --nginx-only --restart-nginx  # применить лимиты master сейчас
sudo ./tune.sh --zram-size 1.5x        # новый zram размером 1,5× RAM
sudo ./tune.sh --zram-size 2048        # новый zram размером 2048 МиБ
./stat.sh                      # сводка здоровья (без root, ничего не меняет)
./stat.sh --access             # HTTPS-панель Moscow, логин, пароль и VPN URI через SSH
```

## Как проверять результат

`./stat.sh` показывает всё необходимое одной панелью: RAM, своп/zram со сжатием, zram-трафик, conntrack (заполненность + дропы `table full`), PSI, топ процессов, лимиты ядра/systemd и реальные FD-лимиты master/workers Nginx с числом открытых файлов. Без root некоторые данные `/proc` недоступны — для полного отчёта запустите `sudo ./stat.sh`. Для справки те же проверки вручную:

```bash
sysctl vm.swappiness vm.page-cluster net.netfilter.nf_conntrack_max
cat /proc/sys/net/netfilter/nf_conntrack_count   # текущая заполненность
dmesg -T | grep "table full"                     # не должно появляться новых строк
cat /proc/pressure/cpu /proc/pressure/memory     # PSI: full ≈ 0 = нет фризов
ss -s                                            # состояние сокетов
sudo nginx -t
systemctl show nginx -p LimitNOFILE -p LimitNOFILESoft
sudo cat /proc/$(systemctl show nginx -p MainPID --value)/limits
python3 -m unittest discover -s tests -v           # тесты без root и без изменения сервисов
```

## Какие файлы создаёт/правит

```
/etc/sysctl.d/99-swap.conf          # vm.swappiness, vm.page-cluster
/etc/sysctl.d/99-conntrack.conf     # nf_conntrack_max, timeout
/etc/sysctl.d/99-tune-net.conf      # tcp/core параметры
/etc/sysctl.d/99-zz-udp-buffers.conf # буферы новых UDP/других сокетов
/usr/local/sbin/network-ring-max.sh
/etc/systemd/system/network-ring-max.service
/etc/modprobe.d/nf_conntrack-hashsize.conf
<path к конфигу xray>               # sniffing.destOverride
/etc/nginx/nginx.conf              # worker_rlimit_nofile / events; также их include-файлы
/etc/systemd/system/nginx.service.d/zz-vps-tune-nofile.conf
/var/backups/vps-tune/nginx/         # исходные файлы + manifest.json
/etc/dnsmasq.d/vps-tune.conf
/etc/systemd/resolved.conf
/etc/resolv.conf                    # DNS; chattr +i при полном запуске
/usr/local/sbin/zram-setup.sh
/etc/systemd/system/zram-setup.service
/etc/x-ui/x-ui.db                   # sniffing в БД панели, если есть
```

---

# vps_tune_script

## Xray SNI and a separate Nginx domain

Keep the Xray/REALITY SNI separate from the Nginx website domain. The SNI can be an external TLS site (for example, `ruutu.fi`) and does not have to resolve to the VPS. The Nginx domain must be yours and point directly to the VPS because it is used for the local website and its certificate.

REALITY forwards unauthenticated connections to its `target`. If the selected site is behind a CDN, the VPS can become a TCP forwarder to that CDN and may be abused after scanning. Nginx filters other SNI values but does not limit traffic sent with the expected SNI. See [Xray's warning](https://xtls.github.io/en/config/transports/reality.html).

Create an A record for the Nginx domain pointing to the VPS, and publish AAAA only if IPv6 reaches the VPS. Avoid CDN proxying for this domain so Certbot can validate port 80. Configure the local HTTPS site and its automatically renewed certificate for this domain, listening on `127.0.0.1:8443`. If Nginx owns public `:443`, enable `stream` / `ssl_preread` and map the Xray SNI to the local inbound `127.0.0.1:1448`; send other SNI to the local HTTPS site. The stream listener passes TLS through rather than terminating it.

Use the **XHTTP** transport with REALITY. Set `serverNames` and client SNI / `serverName` to the external Xray SNI; set the REALITY `target` (formerly `dest`) to `<SNI>:443`. With Nginx, bind Xray locally at `127.0.0.1:1448`; clients connect to the VPS or its Nginx domain on public port **443** while sending the external SNI. Without Nginx, the XHTTP inbound listens directly on public port `443`. Match the client's XHTTP path and Host to the inbound.

Validate DNS, `nginx -t`, the Xray configuration, external HTTPS and a VPN connection before applying changes. Test certificate renewal separately. `tune.sh` only tunes Nginx limits; DNS, certificates, stream routing and REALITY inbounds must be configured separately. SNI routing distinguishes names, not browser and VPN traffic sharing the same name.

References: [Nginx ssl_preread](https://nginx.org/en/docs/stream/ngx_stream_ssl_preread_module.html), [Xray REALITY](https://xtls.github.io/en/config/transports/reality.html).

A set of scripts and settings for a small Linux VPS (VPN server / Telegram bots on ~1 GB RAM) that fixes typical degradation symptoms:

1. **Freezes / SSH «hangs»** — when the kernel conntrack table overflows, the kernel starts dropping packets of new connections.
2. **The false impression of disk swap** — when cold pages are evicted to disk instead of into fast zram.
3. **Sluggishness and disconnects under load** — small network buffers and queues, accumulating TIME_WAIT sockets.
4. **Wrong xray sniffing** — `fakedns` and `quic` in `destOverride` break/slow down proxying of real traffic.
5. **Nginx capacity limits** — low systemd/master and worker file descriptor limits and a small `worker_connections`.

Settings persist through sysctl/modprobe, systemd and service configuration files. Nginx workers receive changes through reload; the master receives systemd limits on its next start or with `--restart-nginx`. The Nginx section is idempotent: an unchanged run does not rewrite files, create backups or reload the service. A full run also changes DNS, swap, networking and xray; use `--nginx-only` to tune Nginx independently.

Requires Linux with systemd, primarily Debian/Ubuntu. The Nginx section needs root and `python3`. If Nginx is absent, this section is skipped; the script does not install it.

## What it configures

### 1. Swap / zram
The script checks whether `/dev/zram0` exists: if absent, an interactive run offers **1x, 1.5x or 2x physical RAM, or a custom MiB size** (1.5x is the default choice). It then creates zram with lz4, priority 100 and auto-start via `zram-setup.service`. Non-interactive runs keep the 1536 MiB default unless `--zram-size` is supplied (valid range: 64–1048576 MiB). An existing zram device is left at its current size.

| Parameter | Value | Why |
|---|---|---|
| `vm.swappiness` | `60` | Match `moscow`: allow timely swap/zram reclaim under memory pressure |
| `vm.page-cluster` | `0` | Swap pages one at a time — the correct behaviour for zram |

`vm.watermark_scale_factor=150` also matches `moscow` and gives background reclaim more headroom (units are 1/10000, i.e. 1.5%). `swappiness=0` delays swapping until severe memory pressure; `60` is the server's current working setting, not a universal optimum. See the [kernel documentation](https://docs.kernel.org/admin-guide/sysctl/vm.html#swappiness).

Read-only audit on 7 November 2026: `moscow` has 956 MiB RAM, 1536 MiB zram at priority 100 and a 512 MiB disk swap reserve at priority 10. Its TuneD `vpn-zram` profile also sets these VM values; keep TuneD consistent when editing them manually. The script does not edit TuneD profiles, create disk swap or resize existing zram. Logical zram capacity is not physical RAM usage. Higher existing Nginx/systemd limits are preserved. DNS remains environment-specific: the server uses a separate dnsmasq on `127.0.0.2`; a full script run uses the script's own system-resolver setup rather than cloning that topology. No server settings were changed during the audit.

### 2. Conntrack
| Parameter | Value | Why |
|---|---|---|
| `nf_conntrack_max` | `131072` | Match `moscow`: table capacity headroom; overflow drops packets for new connections |
| hashsize | `32768` | Hash table size (`max / 4`), survives reboot via `modprobe.d`; preserves a higher current value |
| `nf_conntrack_tcp_timeout_established` | `86400` | Dead TCP session records live one day instead of five — less garbage in the table |

A higher current `nf_conntrack_max` and a shorter established timeout are preserved both at runtime and in the persistent file.

### 3. TCP stack (buffers and queues)
| Parameter | Value | Why |
|---|---|---|
| `net.ipv4.tcp_rmem` / `tcp_wmem` | `4096 87380 16777216` / `4096 87380 16777216` | Receive/send buffers: min/default/max. 16 MB ceiling so long VPN tunnels don't stall on buffer limits |
| `net.core.rmem_max` / `wmem_max` | `16777216` | Absolute cap for socket buffers |
| `net.core.default_qdisc` / `tcp_congestion_control` | `fq` / `bbr` | BBR over fq — a proven pair for proxy servers |
| `net.ipv4.ip_forward` | `1` | Packet forwarding — required for a VPN server |
| `net.ipv4.tcp_fin_timeout` | `20` | Timeout for orphaned FIN_WAIT_2 sockets (not TIME_WAIT) |
| `net.ipv4.tcp_tw_reuse` | `1` | Reuse sockets in TIME_WAIT for new connections |
| `net.ipv4.tcp_max_syn_backlog` | `8192` | Half-open SYN queue — headroom for VPN client connect bursts |
| `net.core.somaxconn` | `4096` | Accept-queue depth (nginx/xray) |
| `net.core.netdev_max_backlog` | `8192` | Kernel incoming-packet queue |
| `net.ipv4.tcp_syncookies` | `1` | Survive SYN floods |
| `net.ipv4.tcp_fastopen` | `3` | TCP Fast Open on client and server — one RTT less on connect |
| `net.ipv4.tcp_keepalive_time` | `300` | Idle time before keepalive probes — dead connections are detected sooner |
| `net.ipv4.tcp_notsent_lowat` | `131072` | Don't accumulate large unsent queues in the socket — lower latency |

### 4. xray sniffing
The script finds xray configs (x-ui and standalone) and removes `fakedns` and `quic` from `sniffing.destOverride` on all inbounds. Those protocols in sniffing break/slow down proxying of real traffic. The change needs an xray restart: `sudo ./tune.sh --restart-xray` (or via the x-ui panel).

### 5. DNS cache
Installs **dnsmasq** as the system resolver in place of the systemd-resolved stub. A 10000-entry cache with `min-cache-ttl=3600` keeps records for at least an hour even when the upstream TTL is short (google's is ~300s). On the production box this dropped `systemd-resolved` from 4.1% to 0.3% CPU and eliminated the upstream DNS storm (~98 q/s). The cutover is safe: dnsmasq is started and verified first, and only then is `/etc/resolv.conf` repointed (and additionally locked with `chattr +i` so cloud-init cannot rewrite it at later boots). Tailscale MagicDNS is preserved by forwarding `*.ts.net` to `100.100.100.100` (tailscale0 is auto-detected).

### 6. Network rings and UDP
The script discovers physical interfaces and maximizes the main RX/TX rings using each driver's `ethtool -g` limits. Examples: fn's `ens192` — 4096/4096; moscow's `ens3` — 256/256. Unsupported interfaces are skipped; RX Mini/Jumbo are unchanged. At boot, `network-ring-max.service` discovers interfaces and limits again. Changing rings may briefly interrupt network traffic.

`net.core.rmem_default` and `net.core.wmem_default` are set to **1048576 (1 MiB)**, keeping the **16777216 (16 MiB)** caps. This provides UDP burst headroom. Defaults apply to new sockets; existing sockets retain their buffers until recreated, and applications may choose their own sizes. Services are not automatically restarted.

`Udp.RcvbufErrors` and `Udp.SndbufErrors` are cumulative counters. The script labels them as since-boot statistics without resetting them or treating a historical nonzero value as a current failure. Compare two samples under load and check for **new** drops. Larger buffers cannot guarantee zero drops if the application cannot drain its sockets fast enough.

### 7. Nginx: file descriptors and connections

| Parameter | Minimum target | Context |
|---|---|---|
| `LimitNOFILE` | `262144` soft and hard | Managed `nginx.service` drop-in; preserves a higher existing soft/hard limit |
| `worker_rlimit_nofile` | `262144` | `main`, per-worker FD limit |
| `worker_connections` | `32768` | `events`, connections per worker |

Higher existing values are preserved. The worker FD limit is raised further when needed to leave `worker_connections + 1024` headroom for logs and other files. `fs.nr_open` is checked but never changed; exceeding the kernel ceiling fails before writing files. This section does not change `fs.file-max`, global systemd limits or `/etc/security/limits.conf`.

`worker_connections` counts both client **and upstream connections**: a reverse proxy usually needs at least two connections per client. These are capacity settings, not a promise of concurrent client throughput; RAM, TLS and the application can become limiting factors first. `worker_processes` and event method selection are preserved.

Supports a conventional `nginx.service` with a root master, the same binary as PATH and its compiled default configuration (`--conf-path` from `nginx -V`). Follows `main` and `events` includes and updates existing directives in their own files while keeping comments. Config symlinks are preserved by editing their targets. Custom `-c`/`-p`, service wrappers, infinite limits and ambiguous/unsupported configuration syntax require manual configuration; files are left unchanged in these cases.

Application sequence:

1. Validate the baseline with `nginx -t`, calculate targets and lock concurrent runs of this section.
2. Back up changed files and a `manifest.json` in a unique `/var/backups/vps-tune/nginx/<timestamp>-<random>/` directory. A manifest value of `null` means the file did not previously exist.
3. Replace files atomically, run `nginx -t` and `systemctl daemon-reload`, then check effective systemd soft/hard limits.
4. Reload active Nginx when its configuration changes or running worker limits are stale, wait for new workers and verify their actual soft/hard limits via `/proc`. Leave an inactive service stopped.
5. On write, validation, reload/restart or worker verification failure, restore original files, remove newly created files, reload systemd and recover the service when necessary. Backups remain available; recovery failures are reported separately. Rollback covers the Nginx section only, not earlier DNS/sysctl/xray changes. SIGKILL, power loss and concurrent edits by other programs are outside the transaction guarantee.

A normal **reload does not change the running master's limits**. `--restart-nginx` restarts an active service only when its master limit is below target, then verifies the result. Restart briefly interrupts connections; without the flag, the script reports a pending restart. An unchanged rerun without the restart flag performs no reload/restart. `--nginx-only --dry-run` prints the plan without writing files or reloading/restarting services.

The inspected server started with systemd/master `1024:524288`, workers `65535:65535` and `worker_connections=32768`. Its plan preserves the service hard limit of `524288`, raises its soft limit to `524288` and workers to `262144`. This is an example; each host is inspected independently.

References: [Nginx core directives](https://nginx.org/en/docs/ngx_core_module.html), [systemd.exec resource limits](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#Process%20Properties).

## Usage

```bash
cd ~/vps_tune_script
sudo ./tune.sh                 # apply everything (incl. dnsmasq cache)
sudo ./tune.sh --dry-run       # show what would change without changing anything
sudo ./tune.sh --restart-xray  # after the sniffing patch — restart x-ui/xray
sudo ./tune.sh --nginx-only --dry-run  # Nginx plan only
sudo ./tune.sh --nginx-only            # Nginx: backup + validation + reload
sudo ./tune.sh --nginx-only --restart-nginx  # apply master limits now
sudo ./tune.sh --zram-size 1.5x        # create zram sized at 1.5x RAM
sudo ./tune.sh --zram-size 2048        # create zram sized at 2048 MiB
./stat.sh                      # one-screen health report (read-only, no root)
./stat.sh --access             # Moscow HTTPS panel URL, credentials and VPN URI over SSH
```

## Verifying the result

`./stat.sh` renders everything that matters on one screen: RAM, swap/zram with compression, zram traffic, conntrack (fill level + `table full` drops), PSI, top processes, kernel/systemd FD limits and real Nginx master/worker limits with open FD counts. Some `/proc` data may be unavailable without root; run `sudo ./stat.sh` for the complete report. For reference, the same checks by hand:
```bash
sysctl vm.swappiness vm.page-cluster net.netfilter.nf_conntrack_max
cat /proc/sys/net/netfilter/nf_conntrack_count   # current fill level
dmesg -T | grep "table full"                     # no new lines should appear
cat /proc/pressure/cpu /proc/pressure/memory     # PSI: full ≈ 0 means no freezes
ss -s                                            # socket state
sudo nginx -t
systemctl show nginx -p LimitNOFILE -p LimitNOFILESoft
sudo cat /proc/$(systemctl show nginx -p MainPID --value)/limits
python3 -m unittest discover -s tests -v           # tests without root or service changes
```

## Files it creates/modifies

```
/etc/sysctl.d/99-swap.conf          # vm.swappiness, vm.page-cluster
/etc/sysctl.d/99-conntrack.conf     # nf_conntrack_max, timeout
/etc/sysctl.d/99-tune-net.conf      # tcp/core parameters
/etc/sysctl.d/99-zz-udp-buffers.conf # new UDP/other socket buffers
/usr/local/sbin/network-ring-max.sh
/etc/systemd/system/network-ring-max.service
/etc/modprobe.d/nf_conntrack-hashsize.conf
<path to xray config>               # sniffing.destOverride
/etc/nginx/nginx.conf              # worker_rlimit_nofile / events; or their include files
/etc/systemd/system/nginx.service.d/zz-vps-tune-nofile.conf
/var/backups/vps-tune/nginx/         # original files + manifest.json
/etc/dnsmasq.d/vps-tune.conf
/etc/systemd/resolved.conf
/etc/resolv.conf                    # DNS; chattr +i on a full run
/usr/local/sbin/zram-setup.sh
/etc/systemd/system/zram-setup.service
/etc/x-ui/x-ui.db                   # panel DB sniffing, if present
```

## File layout

```
vps_tune_script/
├── tune.sh    # main tuning script (run as root)
├── install.sh # interactive first-run installer
├── stat.sh    # health report (read-only; sudo for complete /proc data)
├── tests/     # nginx parsing, idempotence and rollback tests
└── README.md  # this documentation
```

## Сайты и резервные копии

- `website/` — сохранённые страницы и настройки Nginx.
- `website/cdnsync-moscow/` — актуальные страницы Happ/Incy и генератор одного Moscow-профиля.
- `backup-tools/` — создание и восстановление копий серверов через SSH.
- Ветка [`arch`](https://github.com/elabunsky/vps_tune_script/tree/arch/archives/web_archive-2026-11-03) — зашифрованная копия серверов, разбитая на 35 частей по 64 МиБ. Для распаковки нужны все части и пароль, переданный отдельно.

## Optional integration test / Интеграционный тест

```bash
sudo python3 tests/integration_nginx.py tune.sh
```

Linux + systemd + Nginx only. Creates a disposable service and configuration,
checks real reload/restart, worker limits, idempotence and invalid-config rollback,
then removes the test service and files. Does not change `nginx.service`.

Только Linux + systemd + Nginx. Создаёт временный сервис и конфиг, проверяет
реальные reload/restart, лимиты workers, повторный запуск и откат невалидного
конфига, затем удаляет тестовые файлы и сервис. `nginx.service` не меняет.
