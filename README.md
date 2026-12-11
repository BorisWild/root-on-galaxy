# Root на Galaxy A03s (SM-A035F) при неактивной FRP

**Главный вывод.** Локальный Qwen 4 35B A3B справился с задачей в OpenCode, работая на локальном ИИ-кластере из восьми NVIDIA DGX Spark. Весь цикл, от разблокировки загрузчика и патча `boot.img` до прошивки и проверки Magisk, прошёл по USB на Ubuntu 24.04 без Windows и Odin. На задачу ушло около 180 тыс. токенов.

Устройство: **Samsung Galaxy A03s (SM-A035F/DS)**, Android 13, сборка `SM-A035FXXU4CWI1`, CSC `SER`.

Ниже описан опыт прошивки отдельного раздела `BOOT` на этом аппарате и сборке. Для первоначальной установки на Samsung документация Magisk описывает патч полного `AP` в приложении на целевом телефоне и прошивку пропатченного `AP` вместе с `BL`, `CP` и `CSC` из того же комплекта. [Установка Magisk на Samsung](https://topjohnwu.github.io/Magisk/install.html#samsung-devices)

---

## 0. Предварительная разведка

```bash
adb devices -l                      # убедиться, что телефон виден
adb shell "getprop ro.build.version.release"      # 13
adb shell "getprop ro.build.display.id"           # TP1A.220624.014.A035FXXU4CWI1
adb shell "getprop ro.build.version.security_patch"
adb shell "getprop ro.boot.verifiedbootstate"     # green = загрузчик заблокирован
adb shell "getprop ro.boot.flash.locked"          # 1 = заблокирован
adb shell "getprop ro.csc.sales_code"             # SER
```

Из `ro.build.display.id` берём **PDA-версию** `A035FXXU4CWI1`. Для этого способа нужен `BOOT` из прошивки с той же PDA-версией и для той же модели. Цифра `4` в `XXU4` обозначает ревизию загрузчика. Совпадения одной цифры недостаточно для выбора образа. [Журнал обновлений Samsung](https://doc.samsungmobile.com/SM-A035F/021143211230/eng.html)

---

## 1. Подготовить утилиты на Linux

Начинаем в каталоге проекта рядом с `s1flash.py`. Команды выполняем в одном сеансе Bash. При ошибке останавливаемся и выясняем причину перед следующим шагом. Распаковка пакетов выполняется с правами пользователя. Установка системного правила udev в шаге 6 требует прав администратора.

```bash
PROJECT_DIR="$PWD"
WORK_DIR=/tmp/opencode/root-a035f
mkdir -p "$WORK_DIR" && cd "$WORK_DIR"

# heimdall (прошивка) и lz4 — из .deb-пакетов Ubuntu
apt-get download heimdall-flash lz4
for f in *.deb; do dpkg-deb -x "$f" root; done
mkdir -p bin
cp root/usr/bin/heimdall bin/
cp root/usr/bin/lz4 bin/
./bin/heimdall version     # v2.0.2
./bin/lz4 --version

# Magisk APK (версия из этого опыта)
curl -fL -o Magisk-v31.1.apk \
  https://github.com/topjohnwu/Magisk/releases/download/v31.1/Magisk-v31.1.apk
sha256sum -c <<'EOF'
89cefac0a318afa39fb3880c45c87b036c05bc1ebf02a7a715b7f8d7c26ac6e7  Magisk-v31.1.apk
EOF
```

Дальше ожидаем `Magisk-v31.1.apk: OK`. APK понадобится на компьютере для извлечения файлов и для установки приложения после сброса. [SHA-256 в релизе Magisk v31.1](https://github.com/topjohnwu/Magisk/releases/expanded_assets/v31.1)

---

## 2. Скачать прошивку

Нужна прошивка с **той же PDA-версией**, что на телефоне: `A035FXXU4CWI1`.

Страница прошивки на SamFW: <https://samfw.com/firmware/SM-A035F/SER/A035FXXU4CWi1>

При открытии через vpn выдаёт блокирующую модалку на весь экран, типа у нас работает adblocker.
Выделяем ёё, нажимаем правой кнопкой inspect и удаляем весь родительский <div>.
Затем открываем console и вставляем скрипт, чтобы появились заблокированные полосы прокрутки.
```
document.documentElement.style.setProperty('overflow', 'auto', 'important');
document.body.style.setProperty('overflow', 'auto', 'important');
document.body.style.setProperty('position', 'static', 'important');
```

Источники и грабли:
- `samfwd.com` — мёртв (NXDOMAIN).
- `samfw.com` / `samfw.net` — за Cloudflare-челленджем; curl даёт 403.Opened в GUI-браузере
  (OpenCode browser) главная открывается, но `/firmware/...` висит на Turnstile-чексе.
  Итог: скачали вручную из браузера.
- `sammobile.com`, `upapk.com` — 403/таймауты.

Файл: `SAMFW.COM_SM-A035F_SER_A035FXXU4CWI1_fac.zip` (~4.9 ГБ).

Внутри:
```
AP_A035FXXU4CWI1_..._meta_OS13.tar.md5   (8.8 ГБ — тут boot.img)
BL_...tar.md5
CP_...tar.md5
CSC_OXE_... / HOME_CSC_OXE_...
```

До прошивки сохраните полный ZIP и убедитесь, что все файлы комплекта читаются. Оставьте место под ZIP и распакованный `AP`. Если Android перестанет загружаться, потребуется способ прошить полный стоковый комплект и может понадобиться сброс данных. В документации Magisk для Samsung восстановление отдельных стоковых разделов описано как риск для загрузки устройства. [Примечания Magisk для Samsung](https://topjohnwu.github.io/Magisk/install.html#samsung-devices)

---

## 3. Достать `boot.img` из AP-тара

```bash
cd "$WORK_DIR" && mkdir -p fw
unzip -o -q ~/Downloads/SAMFW.COM_SM-A035F_SER_A035FXXU4CWI1_fac.zip "AP_*" -d fw/
cd fw
tar -tf AP_*.tar.md5          # список: super.img boot.img dtbo.img ...
tar -xf AP_*.tar.md5 boot.img # достаём только boot
file boot.img                 # Android bootimg, Samsung header v3
```

`boot.img` — 64 МБ, заголовок `SRPUH31A004` (Samsung, SIGNER_VER02, VBMETA).

---

## 4. Пропатчить `boot.img` с Magisk

Magisk-патч = `boot_patch.sh` из APK + бинарники из `lib/arm64-v8a/` (переименованные):

| файл в каталоге патча | источник в APK            |
|------------------------|---------------------------|
| `boot_patch.sh`        | `assets/boot_patch.sh`    |
| `util_functions.sh`    | `assets/util_functions.sh`|
| `magiskboot`           | `lib/arm64-v8a/libmagiskboot.so` |
| `magisk`               | `lib/arm64-v8a/libmagisk.so`     |
| `magiskinit`           | `lib/arm64-v8a/libmagiskinit.so`|
| `init-ld`              | `lib/arm64-v8a/libinit-ld.so`   |

Собираем каталог и запускаем патч **на самом телефоне** (архитектура arm64 совпадает):

```bash
cd "$WORK_DIR" && mkdir -p patch
unzip -o -q Magisk-v31.1.apk 'assets/boot_patch.sh' 'assets/util_functions.sh' 'lib/arm64-v8a/*' -d magisk
cp magisk/assets/boot_patch.sh magisk/assets/util_functions.sh patch/
cp magisk/lib/arm64-v8a/libmagiskboot.so patch/magiskboot
cp magisk/lib/arm64-v8a/libmagisk.so     patch/magisk
cp magisk/lib/arm64-v8a/libmagiskinit.so patch/magiskinit
cp magisk/lib/arm64-v8a/libinit-ld.so    patch/init-ld
cp fw/boot.img patch/

PHONE_PATCH_DIR=$(adb shell 'mktemp -d /data/local/tmp/magisk-patch.XXXXXX')
adb push patch/. "$PHONE_PATCH_DIR/"
adb shell "cd '$PHONE_PATCH_DIR' && chmod -R 755 . && sh boot_patch.sh boot.img"
```

Ожидаем успешное завершение скрипта и появление `new-boot.img`. В описанном запуске встречались три сообщения `Failed to patch`. Чтобы понять, какая операция их выдала, нужен контекст полного лога. При ненулевом коде выхода или отсутствии нового образа к прошивке не переходим. [Исходник `boot_patch.sh` v31.1](https://raw.githubusercontent.com/topjohnwu/Magisk/v31.1/scripts/boot_patch.sh)

Забираем результат:

```bash
adb pull "$PHONE_PATCH_DIR/new-boot.img" new-boot.img &&
  test -s new-boot.img &&
  sha256sum new-boot.img
```

---

## 5. Разблокировка загрузчика

⚠️ **Разблокировка стирает все данные.** Сделайте резервную копию и проверьте доступ к Google-аккаунту, который был привязан к телефону. Если телефон уже запрашивает подтверждение владельца по FRP, пройдите штатную проверку Google. [Samsung о сбросе и FRP](https://www.samsung.com/us/support/answer/ANS10002030/)

1. На телефоне: **Настройки → Параметры разработчика → «Разблокировка OEM» (OEM unlocking)** — включить.
2. Полностью выключить телефон, зажать **Vol+ и Vol−** и, не отпуская кнопки, подключить USB. На экране **Warning** долго удерживать **Vol+**, затем подтвердить разблокировку по подсказке телефона. Телефон сбросит данные и перезагрузится.
3. Пройти первичную настройку с интернетом. Снова включить параметры разработчика и убедиться, что **OEM unlocking** отображается серым. При несовпадении состояния остановиться перед прошивкой и свериться с разделом про KnoxGuard. [Разблокировка в документации Magisk](https://topjohnwu.github.io/Magisk/install.html#samsung-devices)
4. Снова включить **USB-отладку** и подтвердить разрешение ADB на телефоне.

Проверка после загрузки в систему:

```bash
adb shell getprop ro.boot.flash.locked       # должно стать 0
adb shell getprop ro.boot.verifiedbootstate  # должно стать orange
```

`orange` + оранжевое предупреждение при загрузке — норма для разблокированного загрузчика.

На этом аппарате `adb reboot download` сразу открывал экран *Downloading...*. Для разблокировки нужен экран **Warning**, который появлялся при подключении полностью выключенного телефона. Если зажать кнопки во время перезагрузки, аппарат может уйти в безопасный режим.

---

## 6. Прошивка `new-boot.img`

Ниже описана прошивка одного раздела `BOOT` из этого опыта. Перед записью проверьте, что прошли проверки из шага 5 и на компьютере есть полный комплект стоковой прошивки. Для записи снова переведите аппарат в обычный **Download Mode** командой `adb reboot download`.

### 6a. udev-права (иначе libusb не имеет доступа к ноде)

```bash
# При отсутствии прав доступа к USB-устройству в Download Mode
pkexec cp "$WORK_DIR/root/usr/lib/udev/rules.d/60-heimdall-flash.rules" /etc/udev/rules.d/
pkexec sh -c 'udevadm control --reload && udevadm trigger'
```

### 6b. Ошибка Heimdall на использованном компьютере

В этом запуске Heimdall 2.0.2 завершился ошибкой на рукопожатии.

```text
./bin/heimdall flash --BOOT new-boot.img
# ERROR: Failed to reset device!
# ERROR: Failed to send handshake!
```

В отладочном логе на этом компьютере после USB-ресета телефон переподключался с новым адресом, а Heimdall продолжал работать со старым дескриптором и выдавал `first URB failed`.

### 6c. Свой прошивальщик на pyusb (обход ресета)

[`s1flash.py`](s1flash.py) использует протокол Download Mode (Odin/LOKE) без USB-ресета, на котором завершился Heimdall. Это экспериментальный прошивальщик. Он выбирает первое совпадение по USB VID/PID, не проверяет соответствие образа модели и сборке и не сверяет размер образа с размером раздела. Подключайте только целевой Samsung в Download Mode. Если передача завершится ошибкой, состояние записи может быть неизвестно: выясните, на каком этапе произошёл сбой, прежде чем запускать прошивку повторно.

```bash
cd "$WORK_DIR"
python3 -m venv .venv
.venv/bin/python -m pip install pyusb
.venv/bin/python "$PROJECT_DIR/s1flash.py" "$WORK_DIR/new-boot.img" BOOT
```

Для создания виртуального окружения на Ubuntu 24.04 может понадобиться пакет `python3-venv`.

Протокол (по исходникам Heimdall/libpit):
- рукопожатие: OUT `"ODIN"` → IN `"LOKE"`;
- управляющие пакеты 1024 байта: `[0:4]`=type, `[4:8]`=request, `[8:]`=доп.поля (LE);
  type `0x64` сессия, `0x65` PIT, `0x66` передача файла, `0x67` конец сессии;
- PIT: заголовок 28 байт, запись 132 байта, имя партиции по смещению `+36`;
- размер чанка в скрипте составляет 128 KiB или 1 MiB в зависимости от ответа на начало сессии.

Ключевые моменты, которые пришлось выяснить на практике:
- на этом аппарате активная USB-конфигурация появлялась с задержкой. Скрипт сначала опрашивает `get_active_configuration()` и вызывает `set_configuration()` только по истечении ожидания;
- эндпоинты: интерфейс CDC-Data (2 эндпоинта), OUT `0x06`, IN `0x85`;
- идентификатор и deviceType партиции BOOT берутся из PIT, скачанного с устройства
  (для A03s: BOOT id=39, deviceType=2).

Ожидаемый вывод: `handshake OK` → `pit downloaded` → `BOOT id 39` → прогресс → `flash done` → `rebooting`.

---

## 7. Проверка

После загрузки Android разблокируйте экран и при необходимости снова разрешите USB-отладку. Установите приложение Magisk.

```bash
adb wait-for-device
adb install -r "$WORK_DIR/Magisk-v31.1.apk"
```

Откройте Magisk. Если приложение предложит дополнительную настройку, завершите её и дождитесь перезагрузки. Затем проверьте выдачу root и подтвердите запрос Superuser на телефоне, если он появится.

```bash
adb shell getprop ro.boot.verifiedbootstate   # orange — загрузчик разблокирован
adb shell "ps -A | grep magiskd"              # демон Magisk запущен
adb shell su -c id                           # uid=0(root) — root выдан
```

Для проверки root нужен результат `uid=0`. Если `su` отсутствует или запрос отклонён, проверьте статус установки и разрешение для Shell в приложении Magisk. [Android Verified Boot](https://source.android.com/docs/security/features/verifiedboot/boot-flow) · [Настройка приложения Magisk](https://topjohnwu.github.io/Magisk/install.html#samsung-devices)

---

## 8. Обновления и известные особенности

- Оранжевое предупреждение о разблокированном загрузчике при запуске ожидаемо. Если телефон показывает `Only official software…` и Android не стартует, считайте это сбоем загрузки. [Android Verified Boot](https://source.android.com/docs/security/features/verifiedboot/boot-flow)
- Для обновления Android с сохранением Magisk скачивают полный комплект новой версии, заново патчат её `AP` в Magisk и прошивают его вместе с `BL`, `CP` и `HOME_CSC` из того же комплекта. `HOME_CSC` используется при обновлении для сохранения данных. Сделайте резервную копию перед обновлением. [Обновление Android на Samsung с Magisk](https://topjohnwu.github.io/Magisk/install.html#upgrading-the-os)
- При загрузке модифицированного ПО срабатывает необратимый **Knox Warranty Bit**. Это отключает зависящие от Knox функции, включая Samsung Pay и Secure Folder на поддерживаемых устройствах. [Samsung Knox FAQ](https://docs.samsungknox.com/admin/knox-platform-for-enterprise/faqs/faq-115013562087.htm/)
- Если USB работает нестабильно ещё до начала записи, проверьте кабель и порт. Ошибка во время записи требует диагностики перед повтором.

---

## Шпаргалка по шагам

1. Сверить модель, текущую сборку и CSC. Скачать полный комплект и проверить SHA-256 APK.
2. Распаковать пакеты циклом из шага 1, извлечь `BOOT` из `AP`, распаковать APK и пропатчить образ на целевом телефоне. Скопировать полученный образ на компьютер.
3. Сделать резервную копию, включить OEM unlocking, войти на экран **Warning** с выключенного телефона и удерживать **Vol+**. После сброса пройти первичную настройку с интернетом, проверить OEM unlocking и снова включить USB-отладку.
4. Войти в Download Mode и выполнить шаг 6 для описанного аппарата и сборки.
5. Установить и открыть Magisk, завершить дополнительную настройку и проверить, что `adb shell su -c id` возвращает `uid=0(root)`.
