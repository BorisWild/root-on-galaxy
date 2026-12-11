#!/usr/bin/env python3
"""
s1flash.py — минималистичный прошивальщик Samsung в Download Mode по протоколу S1 (ODIN/LOKE).

Зачем: штатный heimdall 2.0.2 на некоторых хостах (xhci + свежий libusb) падает на
шаге USB-ресета («Failed to reset device / Failed to send handshake»). Этот скрипт
идёт по тому же протоколу, но БЕЗ ресета, поэтому обходит баг.

Использование:
    python3 s1flash.py <образ.bin|img> [партиция]

    по умолчанию прошивается партиция BOOT, можно шить и другие разделы.
    Требуется: python3 + pyusb  (pip install --user --break-system-packages pyusb)
    Телефон должен быть в Download Mode (VID:PID 04e8:685d).

    

Протокол (по исходникам Heimdall/libpit):
  * рукопожатие: OUT "ODIN" -> IN "LOKE"
  * управляющие пакеты 1024 байта: [0:4]=type, [4:8]=request, [8:..]=доп.поля (LE)
      type 0x64 = сессия, 0x65 = PIT, 0x66 = передача файла, 0x67 = конец сессии
  * PIT: заголовок 28 байт, запись 132 байта; имя партиции по смещению +36 (32 байта)
  * данные файла шлются сырыми чанками по 128 KiB с пустыми OUT-передачами между частями.
"""
import sys, struct, time
import usb.core, usb.util

VID, PID = 0x04E8, 0x685D
IMG = sys.argv[1] if len(sys.argv) > 1 else "new-boot.img"
PART = (sys.argv[2] if len(sys.argv) > 2 else "BOOT").upper()

def find_iface(dev):
    """Найти интерфейс CDC-Data (2 эндпоинта: IN+OUT)."""
    cfg = dev[0]
    for intf in cfg:
        eps = list(intf)
        if len(eps) == 2:
            in_ep = out_ep = None
            for ep in eps:
                if usb.util.endpoint_direction(ep.bEndpointAddress) == usb.util.ENDPOINT_IN:
                    in_ep = ep.bEndpointAddress
                else:
                    out_ep = ep.bEndpointAddress
            if in_ep is not None and out_ep is not None:
                return intf.bInterfaceNumber, in_ep, out_ep
    raise SystemExit("no CDC interface")

def open_dev():
    """Найти устройство, дождаться конфигурации, забрать интерфейс."""
    for attempt in range(6):
        dev = usb.core.find(idVendor=VID, idProduct=PID)
        if dev is None:
            time.sleep(0.5); continue
        try:
            ifn, in_ep, out_ep = find_iface(dev)
            configured = False
            for _ in range(20):
                try:
                    dev.get_active_configuration()
                    configured = True
                    break
                except Exception:
                    time.sleep(0.3)
            if not configured:
                try:
                    dev.set_configuration()
                except Exception:
                    pass
            if dev.is_kernel_driver_active(ifn):
                dev.detach_kernel_driver(ifn)
            usb.util.claim_interface(dev, ifn)
            return dev, ifn, in_ep, out_ep
        except Exception as e:
            print(f"open attempt {attempt}: {e}")
            time.sleep(0.7)
    raise SystemExit("device not found / claim failed")

dev, ifn, in_ep, out_ep = open_dev()
print("opened, ifn", ifn, "in", hex(in_ep), "out", hex(out_ep))

def send(data, timeout=10000):
    for _ in range(4):
        try:
            return dev.write(out_ep, bytes(data), timeout)
        except usb.core.USBError:
            time.sleep(0.3)
    return dev.write(out_ep, bytes(data), timeout)

def recv(n, timeout=10000):
    for _ in range(4):
        try:
            return bytes(dev.read(in_ep, n, timeout))
        except usb.core.USBError:
            time.sleep(0.3)
    return bytes(dev.read(in_ep, n, timeout))

def empty_out():
    try: dev.write(out_ep, b"", 1000)
    except Exception: pass
def empty_in():
    try: dev.read(in_ep, 1, 300)
    except Exception: pass

def ctrl(ctype, req, extra=b"", size=1024):
    buf = bytearray(size)
    struct.pack_into("<I", buf, 0, ctype)
    struct.pack_into("<I", buf, 4, req)
    if extra: buf[8:8+len(extra)] = extra
    return bytes(buf)

def resp(expect_type, timeout=10000):
    d = recv(8, timeout)
    t = struct.unpack_from("<I", d, 0)[0]
    if t != expect_type:
        raise SystemExit(f"unexpected resp type {t:#x} want {expect_type:#x}: {d.hex()}")
    return struct.unpack_from("<I", d, 4)[0]

# --- рукопожатие ---
send(b"ODIN")
hs = recv(7, 3000)
print("handshake resp:", hs[:8])
if not hs.startswith(b"LOKE"):
    raise SystemExit(f"handshake failed: {hs!r}")
print("handshake OK")

# --- начало сессии ---
send(ctrl(0x64, 0))
d = recv(8, 10000)
pkt_field = struct.unpack_from("<I", d, 4)[0]
print("begin session field =", pkt_field)
if pkt_field != 0:
    send(ctrl(0x64, 5, struct.pack("<I", 1048576)))
    resp(0x64)
    packet_size = 1048576; seq_max = 30
else:
    packet_size = 131072; seq_max = 800

data = open(IMG, "rb").read()
fsize = len(data)
print("file size", fsize)

# --- общий объём ---
send(ctrl(0x64, 2, struct.pack("<I", fsize)))
resp(0x64)
print("total bytes ok")

# --- скачать PIT с устройства ---
send(ctrl(0x65, 1))
d = recv(8, 10000)
pit_size = struct.unpack_from("<I", d, 4)[0]
print("pit size", pit_size)
nparts = (pit_size + 499) // 500
pit = bytearray()
for i in range(nparts):
    send(ctrl(0x65, 2, struct.pack("<I", i)))
    pit += recv(500, 10000)
send(ctrl(0x65, 3))
resp(0x65)
print("pit downloaded", len(pit))

# --- найти партицию в PIT ---
entry_count = struct.unpack_from("<I", pit, 4)[0]
part_id = part_dt = None
for i in range(entry_count):
    off = 28 + i*132
    name = pit[off+36:off+68].split(b"\0")[0].decode(errors="replace")
    if name.upper() == PART:
        part_dt = struct.unpack_from("<I", pit, off+4)[0]
        part_id = struct.unpack_from("<I", pit, off+8)[0]
        print(PART, "id", part_id, "deviceType", part_dt)
if part_id is None:
    raise SystemExit(f"{PART} not in PIT")

# --- передать файл ---
send(ctrl(0x66, 0))
resp(0x66)
send(ctrl(0x66, 2, struct.pack("<I", fsize)))
resp(0x66)
off = 0; part = 0
while off < fsize:
    chunk = data[off:off+packet_size]
    if part > 0: empty_out()
    send(chunk, 30000)
    d = recv(8, 30000)
    pi = struct.unpack_from("<I", d, 4)[0]
    if pi != part:
        raise SystemExit(f"part index mismatch {pi} != {part}")
    off += len(chunk); part += 1
    if part % 64 == 0: print(f"  {off}/{fsize}")
end = bytearray(ctrl(0x66, 3))
struct.pack_into("<I", end, 8, 0)          # назначение: телефон
struct.pack_into("<I", end, 12, fsize)     # байтов в последовательности
struct.pack_into("<I", end, 16, 0)          # неизвестно
struct.pack_into("<I", end, 20, part_dt)    # device type
struct.pack_into("<I", end, 24, part_id)    # идентификатор партиции
struct.pack_into("<I", end, 28, 1)          # конец файла
empty_out(); send(bytes(end), 30000); empty_in()
resp(0x66, 120000)
print("flash done")

# --- конец сессии + перезагрузка ---
send(ctrl(0x67, 0)); resp(0x67)
send(ctrl(0x67, 1)); resp(0x67)
print("rebooting")