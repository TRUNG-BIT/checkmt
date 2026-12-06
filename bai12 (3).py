import ctypes
import json
import locale
import os
import platform
import shutil
import socket
import subprocess
import threading
import time
import webbrowser
from datetime import datetime
from xml.sax.saxutils import escape as xml_escape

import psutil
from flask import Flask, Response, jsonify, render_template_string, request

app = Flask(__name__)
last_net = psutil.net_io_counters()
last_time = time.time()
last_disk = psutil.disk_io_counters()

_temp_cache = {"val": None, "ts": 0.0, "wmi_supported": True}
_proc_cache = {}


def is_admin():
    if platform.system() == "Windows":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0 if hasattr(os, "geteuid") else False


def run_ps(command, timeout=14):
    if platform.system() != "Windows":
        return ""
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
            timeout=timeout,
            creationflags=creationflags,
            stderr=subprocess.DEVNULL,
        )
        return out.decode("utf-8", errors="ignore").strip()
    except Exception as e:
        return f"[Lỗi]: {e}"


def parse_json_safe(raw):
    if not raw or raw.startswith("[Lỗi"):
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def detect_vendor_badge(text, default="SYS"):
    t = (text or "").upper()
    for key, label in [
        ("INTEL", "INTEL"),
        ("AMD", "AMD"),
        ("RYZEN", "AMD"),
        ("RADEON", "AMD"),
        ("NVIDIA", "NVIDIA"),
        ("QUADRO", "NVIDIA"),
        ("GEFORCE", "NVIDIA"),
        ("ASUS", "ASUS"),
        ("ROG", "ROG"),
        ("DELL", "DELL"),
        ("HP", "HP"),
        ("HEWLETT", "HP"),
        ("LENOVO", "LENOVO"),
        ("MSI", "MSI"),
        ("GIGABYTE", "GIGABYTE"),
        ("ASROCK", "ASROCK"),
        ("SAMSUNG", "SAMSUNG"),
        ("KINGSTON", "KINGSTON"),
        ("MICRON", "MICRON"),
        ("CRUCIAL", "CRUCIAL"),
        ("HYNIX", "SK HYNIX"),
        ("CORSAIR", "CORSAIR"),
        ("WESTERN DIGITAL", "WD"),
        ("WDC", "WD"),
        ("WD ", "WD"),
        ("SEAGATE", "SEAGATE"),
        ("KIOXIA", "KIOXIA"),
        ("REALTEK", "REALTEK"),
    ]:
        if key in t:
            return label
    return default


def get_gpu_vram_64bit(gpu_name):
    if platform.system() != "Windows":
        return None
    try:
        import winreg
        base_path = r"SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base_path) as base_key:
            for i in range(16):
                sub = f"{i:04d}"
                try:
                    with winreg.OpenKey(base_key, sub) as sk:
                        desc, _ = winreg.QueryValueEx(sk, "DriverDesc")
                        if gpu_name and desc and (gpu_name.lower() in desc.lower() or desc.lower() in gpu_name.lower()):
                            qw, _ = winreg.QueryValueEx(sk, "HardwareInformation.qwMemorySize")
                            if isinstance(qw, int) and qw > 0:
                                gb = qw / (1024**3)
                                return f"{round(gb, 1)} GB" if gb >= 1 else f"{qw // (1024**2)} MB"
                except OSError:
                    continue
    except Exception:
        pass
    return None


def get_real_hardware_info():
    info = {
        "cpu_name": (platform.processor() or platform.uname().processor or "Unknown CPU").strip(),
        "cpu_socket": "N/A",
        "cpu_brand": "CPU",
        "bios_name": "N/A",
        "bios_ver": "N/A",
        "board_mfg": "Unknown",
        "board_model": "Unknown",
        "board_serial": "N/A",
        "board_brand": "BOARD",
        "ram_type": "Unknown",
        "ram_mfg": "Unknown",
        "ram_brand": "RAM",
        "ram_speed": "",
        "ram_slots": "N/A",
        "ram_sticks_detail": "N/A",
        "gpu_name": "Unknown GPU",
        "gpu_brand": "GPU",
        "gpu_vram": "N/A",
        "gpu_driver": "N/A",
        "display_res": "N/A",
        "display_hz": "N/A",
        "os_disk_name": "Ổ cứng hệ thống",
        "os_disk_brand": "DISK",
        "net_adapter": socket.gethostname(),
        "net_brand": "NET",
        "vol_labels": {},
        "disks_health": [],
        "battery_info": "Không có pin (Desktop)",
    }

    if platform.system() == "Windows":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                val, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if val and str(val).strip():
                    info["cpu_name"] = str(val).strip()
        except Exception:
            pass

        ps_bundle = r"""
$res = @{
  cpu   = @(Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1 Name,SocketDesignation,MaxClockSpeed)
  board = @(Get-CimInstance Win32_BaseBoard -ErrorAction SilentlyContinue | Select-Object Manufacturer,Product,SerialNumber)
  bios  = @(Get-CimInstance Win32_BIOS -ErrorAction SilentlyContinue | Select-Object Name,SMBIOSBIOSVersion)
  ram   = @(Get-CimInstance Win32_PhysicalMemory -ErrorAction SilentlyContinue | Select-Object Manufacturer,Capacity,Speed,ConfiguredClockSpeed,SMBIOSMemoryType)
  gpu   = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | Select-Object Name,AdapterRAM,DriverVersion,CurrentHorizontalResolution,CurrentVerticalResolution,CurrentRefreshRate)
  disks = @(Get-PhysicalDisk -ErrorAction SilentlyContinue | Select-Object FriendlyName,MediaType,HealthStatus,Size)
  vols  = @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter } | Select-Object DriveLetter,FileSystemLabel)
  net   = @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' } | Select-Object -First 1 Name,InterfaceDescription)
}
$res | ConvertTo-Json -Depth 4 -Compress
"""
        bundle = parse_json_safe(run_ps(ps_bundle, timeout=14)) or {}

        cpus = bundle.get("cpu") or []
        if cpus:
            c0 = cpus[0]
            if not info["cpu_name"] or info["cpu_name"] == "Unknown CPU":
                info["cpu_name"] = (c0.get("Name") or info["cpu_name"]).strip()
            if c0.get("SocketDesignation"):
                info["cpu_socket"] = str(c0.get("SocketDesignation")).strip()

        boards = bundle.get("board") or []
        if boards:
            b = boards[0]
            info["board_mfg"] = (b.get("Manufacturer") or info["board_mfg"]).strip()
            info["board_model"] = (b.get("Product") or info["board_model"]).strip()
            info["board_serial"] = (b.get("SerialNumber") or info["board_serial"]).strip()

        bios_list = bundle.get("bios") or []
        if bios_list:
            bios = bios_list[0]
            info["bios_name"] = (bios.get("Name") or info["bios_name"]).strip()
            info["bios_ver"] = (bios.get("SMBIOSBIOSVersion") or info["bios_ver"]).strip()

        ddr_map = {
            20: "DDR", 21: "DDR2", 22: "DDR2 FB-DIMM", 24: "DDR3",
            26: "DDR4", 27: "LPDDR", 28: "LPDDR2", 29: "LPDDR3",
            30: "LPDDR4", 31: "LPDDR5", 34: "DDR5",
        }
        sticks = bundle.get("ram") or []
        if sticks:
            mfgs = sorted({(x.get("Manufacturer") or "").strip() for x in sticks if (x.get("Manufacturer") or "").strip()})
            speeds = sorted({str(x.get("ConfiguredClockSpeed") or x.get("Speed")) for x in sticks if (x.get("ConfiguredClockSpeed") or x.get("Speed"))})
            types = sorted({ddr_map.get(int(x["SMBIOSMemoryType"]), f"Type {x['SMBIOSMemoryType']}") for x in sticks if x.get("SMBIOSMemoryType") is not None})
            info["ram_slots"] = f"{len(sticks)} thanh"
            stick_parts = []
            for idx, x in enumerate(sticks, 1):
                cap = x.get("Capacity") or 0
                if cap:
                    stick_parts.append(f"{idx}: {round(int(cap)/(1024**3))}GB")
            if stick_parts:
                info["ram_sticks_detail"] = ", ".join(stick_parts)
            if mfgs:
                info["ram_mfg"] = ", ".join(mfgs)
            if types:
                info["ram_type"] = ", ".join(types)
            if speeds:
                info["ram_speed"] = f"{', '.join(speeds)} MT/s"

        gpus = bundle.get("gpu") or []
        if gpus:
            chosen = next((g for g in gpus if "Basic" not in (g.get("Name") or "")), gpus[0])
            info["gpu_name"] = (chosen.get("Name") or info["gpu_name"]).strip()
            info["gpu_driver"] = (chosen.get("DriverVersion") or info["gpu_driver"]).strip()

            vram_64 = get_gpu_vram_64bit(info["gpu_name"])
            if vram_64:
                info["gpu_vram"] = vram_64
            elif chosen.get("AdapterRAM"):
                try:
                    vram_mb = int(chosen["AdapterRAM"]) // (1024 * 1024)
                    if vram_mb > 0:
                        info["gpu_vram"] = f"{vram_mb} MB"
                except Exception:
                    pass

            for g in gpus:
                w, h, hz = g.get("CurrentHorizontalResolution"), g.get("CurrentVerticalResolution"), g.get("CurrentRefreshRate")
                if w and h:
                    info["display_res"] = f"{w} x {h}"
                    if hz:
                        info["display_hz"] = f"{hz} Hz"
                    break

        disks = bundle.get("disks") or []
        for idx, d in enumerate(disks):
            d_name = (d.get("FriendlyName") or "Unknown Disk").strip()
            size_gb = round((d.get("Size") or 0) / (1024**3), 1)
            if idx == 0:
                info["os_disk_name"] = d_name
                info["os_disk_brand"] = detect_vendor_badge(d_name, str(d.get("MediaType") or "DISK"))
            info["disks_health"].append({
                "name": d_name,
                "media": str(d.get("MediaType") or "Unknown"),
                "health": str(d.get("HealthStatus") or "Unknown"),
                "size_gb": size_gb,
            })

        for v in (bundle.get("vols") or []):
            dl = str(v.get("DriveLetter") or "").strip().upper()
            lbl = (v.get("FileSystemLabel") or "").strip()
            if dl:
                info["vol_labels"][f"{dl}:"] = lbl

        nets = bundle.get("net") or []
        if nets:
            n0 = nets[0]
            info["net_adapter"] = (n0.get("InterfaceDescription") or n0.get("Name") or info["net_adapter"]).strip()
            info["net_brand"] = detect_vendor_badge(info["net_adapter"], "LAN")

    info["cpu_brand"] = detect_vendor_badge(info["cpu_name"], "CPU")
    info["gpu_brand"] = detect_vendor_badge(info["gpu_name"], "GPU")
    info["board_brand"] = detect_vendor_badge(info["board_mfg"] + " " + info["board_model"], "BOARD")
    info["ram_brand"] = detect_vendor_badge(info["ram_mfg"], "RAM")

    try:
        bat = psutil.sensors_battery()
        if bat:
            status = "Đang sạc" if bat.power_plugged else "Đang dùng pin"
            info["battery_info"] = f"{round(bat.percent)}% ({status})"
    except Exception:
        pass

    return info


def get_realtime_temperature():
    now = time.time()
    if now - _temp_cache["ts"] < 10.0:
        return _temp_cache["val"]

    _temp_cache["ts"] = now
    if hasattr(psutil, "sensors_temperatures"):
        try:
            temps = psutil.sensors_temperatures()
            if temps:
                for _, entries in temps.items():
                    for item in entries:
                        if item.current is not None and item.current > 0:
                            _temp_cache["val"] = round(float(item.current), 1)
                            return _temp_cache["val"]
        except Exception:
            pass

    if platform.system() == "Windows" and _temp_cache["wmi_supported"]:
        raw = run_ps(
            "Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue "
            "| Select-Object -First 1 -ExpandProperty CurrentTemperature",
            timeout=4,
        )
        if raw and not raw.startswith("[Lỗi"):
            try:
                kelvin_10 = float(raw.splitlines()[0].strip())
                c_val = round((kelvin_10 / 10.0) - 273.15, 1)
                if 0 < c_val < 125:
                    _temp_cache["val"] = c_val
                    return c_val
            except Exception:
                pass
        _temp_cache["wmi_supported"] = False
        _temp_cache["val"] = None

    return _temp_cache["val"]


STATIC_SYS = None


def get_static_sys():
    global STATIC_SYS
    if STATIC_SYS is not None:
        return STATIC_SYS
    uname = platform.uname()
    mem = psutil.virtual_memory()
    freq = psutil.cpu_freq()
    hw = get_real_hardware_info()

    max_mhz = int(freq.max) if freq and freq.max else (int(freq.current) if freq and freq.current else 0)
    STATIC_SYS = {
        "cpu_name": hw["cpu_name"],
        "cores": f"{psutil.cpu_count(logical=False) or '?'} Nhân / {psutil.cpu_count(logical=True) or '?'} Luồng",
        "cores_short": f"{psutil.cpu_count(logical=False) or '?'} / {psutil.cpu_count(logical=True) or '?'}",
        "freq_max": f"{max_mhz} MHz" if max_mhz else "N/A",
        "freq_ghz": f"{round(max_mhz / 1000, 2)} GHz" if max_mhz else "N/A",
        "os": f"{uname.system} {uname.release} ({uname.version})",
        "hostname": socket.gethostname(),
        "ram_total_gb": round(mem.total / (1024**3), 1),
        "is_admin": is_admin(),
        **hw,
    }
    return STATIC_SYS


@app.route("/api/export_report")
def api_export_report():
    s = get_static_sys()
    lines = [
        f"=== BÁO CÁO CẤU HÌNH MÁY TÍNH: {s['hostname']} ===",
        f"Thời gian xuất: {datetime.now().strftime('%H:%M:%S %d/%m/%Y')}",
        f"Hệ điều hành  : {s['os']}",
        f"Quyền chạy    : {'Administrator' if s['is_admin'] else 'User thường'}",
        "",
        "[1] VI XỬ LÝ (CPU)",
        f"  - Tên CPU     : {s['cpu_name']}",
        f"  - Socket      : {s['cpu_socket']}",
        f"  - Nhân/Luồng  : {s['cores']}",
        f"  - Xung tối đa : {s['freq_max']}",
        "",
        "[2] BO MẠCH CHỦ & BIOS",
        f"  - Hãng        : {s['board_mfg']}",
        f"  - Model       : {s['board_model']}",
        f"  - Serial      : {s['board_serial']}",
        f"  - BIOS        : {s['bios_name']} ({s['bios_ver']})",
        "",
        "[3] BỘ NHỚ RAM",
        f"  - Dung lượng  : {s['ram_total_gb']} GB ({s['ram_slots']})",
        f"  - Khe & Thanh : {s['ram_sticks_detail']}",
        f"  - Chuẩn & Bus : {s['ram_type']} {s['ram_speed']}",
        f"  - Hãng        : {s['ram_mfg']}",
        "",
        "[4] ĐỒ HỌA & MÀN HÌNH",
        f"  - Card GPU    : {s['gpu_name']}",
        f"  - VRAM        : {s['gpu_vram']}",
        f"  - Driver      : {s['gpu_driver']}",
        f"  - Độ phân giải: {s['display_res']} @ {s['display_hz']}",
        f"  - Pin         : {s['battery_info']}",
        "",
        "[5] Ổ CỨNG VẬT LÝ (SMART / HEALTH)",
    ]
    if s["disks_health"]:
        for d in s["disks_health"]:
            lines.append(f"  - {d['name']} | {d['media']} | {d['size_gb']} GB | Tình trạng: {d['health']}")
    else:
        lines.append("  - Không có dữ liệu ổ cứng vật lý.")

    content = "\n".join(lines)
    filename = f"CauHinh_{s['hostname']}_{datetime.now().strftime('%Y%m%d')}.txt"
    return Response(
        content,
        mimetype="text/plain; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.route("/api/metrics")
def api_metrics():
    global last_net, last_time, last_disk
    now = time.time()
    dt = max(now - last_time, 0.1)

    cpu_pct = round(psutil.cpu_percent(interval=None))
    per_core = [round(x) for x in psutil.cpu_percent(interval=None, percpu=True)]
    mem = psutil.virtual_memory()

    root_drive = os.path.abspath(os.sep)
    disk_c = psutil.disk_usage(root_drive)

    net = psutil.net_io_counters()
    down_mbps = round(((net.bytes_recv - last_net.bytes_recv) * 8) / (dt * 1_000_000), 2)
    up_kbps = round(((net.bytes_sent - last_net.bytes_sent) * 8) / (dt * 1_000), 1)
    last_net = net

    dio = psutil.disk_io_counters()
    disk_rw_mbs = 0.0
    if dio and last_disk:
        bytes_rw = (dio.read_bytes - last_disk.read_bytes) + (dio.write_bytes - last_disk.write_bytes)
        disk_rw_mbs = round(bytes_rw / (dt * 1024 * 1024), 1)
    last_disk = dio
    last_time = now

    temp_c = get_realtime_temperature()
    vol_labels = get_static_sys().get("vol_labels") or {}

    partitions = []
    for p in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(p.mountpoint)
            dev_key = p.device.rstrip("\\").upper()
            v_lbl = vol_labels.get(dev_key) or p.fstype or "Local Disk"
            partitions.append({
                "device": p.device,
                "label": f"{dev_key} {v_lbl}",
                "percent": round(u.percent),
                "free_gb": round(u.free / (1024**3), 2),
                "used_gb": round(u.used / (1024**3), 2),
                "total_gb": round(u.total / (1024**3), 2),
            })
        except PermissionError:
            continue

    days_vi = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]
    dt_now = datetime.now()
    clock_str = f"{days_vi[dt_now.weekday()]}, {dt_now.strftime('%H:%M:%S - %d/%m/%Y')}"

    return jsonify({
        "clock": clock_str,
        "cpu_pct": cpu_pct,
        "per_core": per_core,
        "temp_c": temp_c,
        "ram_pct": round(mem.percent),
        "ram_used_gb": round(mem.used / (1024**3), 2),
        "ram_free_gb": round(mem.available / (1024**3), 1),
        "ram_total_gb": round(mem.total / (1024**3), 1),
        "disk_c_pct": round(disk_c.percent),
        "disk_c_used_gb": round(disk_c.used / (1024**3)),
        "disk_c_total_gb": round(disk_c.total / (1024**3)),
        "disk_rw_mbs": disk_rw_mbs,
        "down_mbps": down_mbps,
        "up_kbps": up_kbps,
        "partitions": partitions,
    })


def map_driver_category(dev_class, name):
    c = (dev_class or "").lower()
    n = (name or "").lower()
    if "display" in c or "vga" in n or "graphics" in n or "nvidia" in n or "radeon" in n:
        return "vga"
    if "media" in c or "audio" in c or "sound" in n or "realtek(r) audio" in n:
        return "audio"
    if "net" in c or "ethernet" in n or "wi-fi" in n or "wireless" in n or "lan" in n:
        return "net"
    if "bluetooth" in c or "bluetooth" in n:
        return "bt"
    if "usb" in c or "camera" in c or "image" in c or "webcam" in n:
        return "usb"
    if "hid" in c or "keyboard" in c or "mouse" in c or "touchpad" in n:
        return "input"
    if "biometric" in c or "fingerprint" in n:
        return "bio"
    if "ports" in c or "com" in n or "lpt" in n:
        return "ports"
    if "system" in c or "chipset" in n or "pci" in n or "acpi" in n or "processor" in c:
        return "chipset"
    return "other"


@app.route("/api/drivers_detail")
def api_drivers_detail():
    """Quét toàn bộ thiết bị PnP + phiên bản Driver + HWID giống giao diện Driver Off Install."""
    if platform.system() != "Windows":
        return jsonify({"devices": [], "missing": 0, "total": 0})

    ps_cmd = r"""
$signed = @{}
Get-CimInstance Win32_PnPSignedDriver -ErrorAction SilentlyContinue | Where-Object { $_.DeviceID } | ForEach-Object {
  $signed[$_.DeviceID] = @{
    ver = $_.DriverVersion
    dt  = if ($_.DriverDate) { $_.DriverDate.ToString('dd/MM/yyyy') } else { '' }
    mfg = $_.Manufacturer
    inf = $_.InfName
  }
}
$devs = Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object {
  $_.FriendlyName -and $_.Class -notin @('SoftwareDevice','Volume','DiskDrive','PrintQueue')
} | Select-Object -First 120 | ForEach-Object {
  $s = $signed[$_.InstanceId]
  $hwid = if ($_.HardwareID -and $_.HardwareID.Count -gt 0) { $_.HardwareID[0] } else { $_.InstanceId }
  [PSCustomObject]@{
    name   = $_.FriendlyName
    cls    = if ($_.Class) { $_.Class } else { 'Other' }
    status = $_.Status
    hwid   = $hwid
    ver    = if ($s) { $s.ver } else { '' }
    date   = if ($s) { $s.dt } else { '' }
    mfg    = if ($s -and $s.mfg) { $s.mfg } else { $_.Manufacturer }
    inf    = if ($s) { $s.inf } else { '' }
  }
}
@($devs) | ConvertTo-Json -Depth 3 -Compress
"""
    parsed = parse_json_safe(run_ps(ps_cmd, timeout=18))
    devices = []
    missing = 0
    if parsed:
        rows = parsed if isinstance(parsed, list) else [parsed]
        for r in rows:
            st = str(r.get("status") or "OK")
            is_missing = st.lower() not in ("ok", "started") or not r.get("ver")
            if is_missing:
                missing += 1
            cat = map_driver_category(r.get("cls"), r.get("name"))
            devices.append({
                "name": (r.get("name") or "Unknown Device").strip(),
                "cls": (r.get("cls") or "Other").strip(),
                "cat": cat,
                "status": "missing" if is_missing else "ok",
                "status_text": "Thiếu driver" if is_missing else "Đã có driver",
                "hwid": (r.get("hwid") or "N/A").strip(),
                "ver": (r.get("ver") or "Chưa cài").strip(),
                "date": (r.get("date") or "").strip(),
                "mfg": (r.get("mfg") or "Generic").strip(),
                "inf": (r.get("inf") or "").strip(),
            })
    devices.sort(key=lambda x: (0 if x["status"] == "missing" else 1, x["name"].lower()))
    return jsonify({"devices": devices, "missing": missing, "total": len(devices)})


@app.route("/api/driver/backup", methods=["POST"])
def api_driver_backup():
    if platform.system() != "Windows":
        return jsonify({"ok": False, "msg": "Chỉ hỗ trợ trên Windows."})
    dest = os.path.join(os.path.expanduser("~"), "Desktop", f"DriverBackup_{socket.gethostname()}")
    os.makedirs(dest, exist_ok=True)
    out = run_ps(f'pnputil /export-driver * "{dest}"', timeout=45)
    return jsonify({"ok": True, "msg": f"Đã sao lưu driver vào: {dest}", "detail": out[:800]})


@app.route("/api/driver/open_devmgmt", methods=["POST"])
def api_driver_open_devmgmt():
    if platform.system() != "Windows":
        return jsonify({"ok": False, "msg": "Chỉ hỗ trợ trên Windows."})
    try:
        subprocess.Popen(["mmc.exe", "devmgmt.msc"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return jsonify({"ok": True, "msg": "Đã mở Device Manager."})
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)})


@app.route("/api/driver/install_inf", methods=["POST"])
def api_driver_install_inf():
    if platform.system() != "Windows":
        return jsonify({"ok": False, "msg": "Chỉ hỗ trợ trên Windows."})
    data = request.get_json(silent=True) or {}
    inf_path = (data.get("inf_path") or "").strip().strip('"')
    if not inf_path or not os.path.exists(inf_path) or not inf_path.lower().endswith(".inf"):
        return jsonify({"ok": False, "msg": "Đường dẫn file .INF không tồn tại hoặc không hợp lệ."}), 400
    out = run_ps(f'pnputil /add-driver "{inf_path}" /install', timeout=30)
    return jsonify({"ok": True, "msg": out or "Đã gửi lệnh cài đặt file INF."})


def calc_dir_size_fast(path, max_files=2500):
    total = 0
    seen = 0
    stack = [path]
    while stack and seen < max_files:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if seen >= max_files:
                        break
                    try:
                        if entry.is_file(follow_symlinks=False):
                            total += entry.stat().st_size
                            seen += 1
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                    except OSError:
                        continue
        except OSError:
            continue
    return total


@app.route("/api/scan_disk")
def api_scan_disk():
    target = request.args.get("path") or os.path.expanduser("~")
    if not os.path.exists(target):
        return jsonify({"error": "Đường dẫn không tồn tại", "items": []})
    items = []
    try:
        with os.scandir(target) as it:
            for entry in it:
                try:
                    if entry.is_file(follow_symlinks=False):
                        sz = entry.stat().st_size
                        items.append({"name": entry.name, "type": "Tệp", "size_mb": round(sz / (1024**2), 2), "path": entry.path})
                    elif entry.is_dir(follow_symlinks=False):
                        sz = calc_dir_size_fast(entry.path)
                        items.append({"name": entry.name, "type": "Thư mục", "size_mb": round(sz / (1024**2), 2), "path": entry.path})
                except OSError:
                    continue
    except PermissionError:
        return jsonify({"error": "Không có quyền truy cập thư mục này", "items": []})
    items.sort(key=lambda x: x["size_mb"], reverse=True)
    return jsonify({"path": target, "items": items[:25]})


def get_junk_targets():
    folders = []
    temp_dir = os.environ.get("TEMP") or os.path.join(os.path.expanduser("~"), "AppData", "Local", "Temp")
    if temp_dir and os.path.exists(temp_dir):
        folders.append(("User TEMP", temp_dir))
    if platform.system() == "Windows":
        for label, path in [("Windows Temp", r"C:\Windows\Temp"), ("Prefetch Cache", r"C:\Windows\Prefetch")]:
            if os.path.exists(path):
                folders.append((label, path))
    return folders


def calc_folder_size(path):
    total = 0
    count = 0
    for root, _, files in os.walk(path):
        for name in files:
            fp = os.path.join(root, name)
            try:
                total += os.path.getsize(fp)
                count += 1
            except OSError:
                continue
    return total, count


@app.route("/api/junk/scan")
def api_junk_scan():
    results = []
    total_bytes = 0
    for label, path in get_junk_targets():
        sz, cnt = calc_folder_size(path)
        total_bytes += sz
        results.append({"label": label, "path": path, "files": cnt, "size_mb": round(sz / (1024**2), 2)})
    return jsonify({"total_mb": round(total_bytes / (1024**2), 2), "items": results})


@app.route("/api/junk/clean", methods=["POST"])
def api_junk_clean():
    freed = 0
    deleted = 0
    for _, folder in get_junk_targets():
        try:
            for entry in os.scandir(folder):
                try:
                    if entry.is_file(follow_symlinks=False):
                        sz = entry.stat().st_size
                        os.remove(entry.path)
                        freed += sz
                        deleted += 1
                    elif entry.is_dir(follow_symlinks=False):
                        sz, _ = calc_folder_size(entry.path)
                        shutil.rmtree(entry.path, ignore_errors=True)
                        freed += sz
                        deleted += 1
                except OSError:
                    continue
        except OSError:
            continue
    return jsonify({"deleted": deleted, "freed_mb": round(freed / (1024**2), 2)})


@app.route("/api/processes")
def api_processes():
    procs = []
    alive_pids = set()
    cores = psutil.cpu_count(logical=True) or 1
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            pid = p.info["pid"]
            alive_pids.add(pid)
            cached = _proc_cache.get(pid)
            if cached is None:
                p.cpu_percent(interval=None)
                _proc_cache[pid] = p
                cpu_val = 0.0
            else:
                cpu_val = round(cached.cpu_percent(interval=None) / cores, 1)
            mem_mb = round((p.info["memory_info"].rss if p.info.get("memory_info") else 0) / (1024**2), 1)
            procs.append({
                "pid": pid,
                "name": p.info["name"] or "unknown",
                "mem_mb": mem_mb,
                "cpu_pct": cpu_val,
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    for dead_pid in list(_proc_cache.keys()):
        if dead_pid not in alive_pids:
            _proc_cache.pop(dead_pid, None)
    procs.sort(key=lambda x: x["mem_mb"], reverse=True)
    return jsonify({"processes": procs[:35]})


@app.route("/api/processes/kill", methods=["POST"])
def api_process_kill():
    data = request.get_json(silent=True) or {}
    pid = int(data.get("pid", 0))
    if pid <= 4:
        return jsonify({"ok": False, "msg": "Không thể dừng PID hệ thống."}), 400
    try:
        psutil.Process(pid).terminate()
        return jsonify({"ok": True, "msg": f"Đã gửi tín hiệu dừng PID {pid}."})
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)}), 400


@app.route("/api/apps")
def api_apps():
    if platform.system() != "Windows":
        return jsonify({"apps": []})
    ps_cmd = (
        "Get-ItemProperty HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*,"
        "HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\* -ErrorAction SilentlyContinue "
        "| Where-Object { $_.DisplayName } | Select-Object -First 60 DisplayName,DisplayVersion,Publisher | ConvertTo-Json"
    )
    parsed = parse_json_safe(run_ps(ps_cmd, timeout=8))
    apps = []
    if parsed:
        items = parsed if isinstance(parsed, list) else [parsed]
        for item in items:
            apps.append({
                "name": item.get("DisplayName", ""),
                "version": item.get("DisplayVersion", ""),
                "publisher": item.get("Publisher", ""),
            })
    apps.sort(key=lambda x: x["name"].lower())
    return jsonify({"apps": apps})


@app.route("/api/lang_users")
def api_lang_users():
    sys_loc = locale.getlocale()
    win_lang = run_ps("Get-WinSystemLocale | Select-Object Name,DisplayName | ConvertTo-Json")
    win_user_lang = run_ps("Get-WinUserLanguageList | Select-Object LanguageTag,LocalizedName | ConvertTo-Json")
    u_parsed = parse_json_safe(run_ps("Get-LocalUser | Select-Object Name,Enabled,LastLogon | ConvertTo-Json"))
    users = u_parsed if isinstance(u_parsed, list) else ([u_parsed] if u_parsed else [])
    return jsonify({
        "python_locale": str(sys_loc),
        "win_system_locale": win_lang,
        "win_user_languages": win_user_lang,
        "local_users": users,
    })


@app.route("/api/bitlocker")
def api_bitlocker():
    if platform.system() != "Windows":
        return jsonify({"output": "BitLocker chỉ có trên Windows."})
    return jsonify({"output": run_ps("manage-bde -status", timeout=8)})


@app.route("/api/restore_points")
def api_restore_points():
    if platform.system() != "Windows":
        return jsonify({"output": "System Restore chỉ có trên Windows."})
    out = run_ps("Get-ComputerRestorePoint -ErrorAction SilentlyContinue | Select-Object SequenceNumber,Description,RestorePointType | Format-Table -AutoSize | Out-String")
    return jsonify({"output": out or "Chưa có System Restore Point hoặc cần quyền Administrator."})


@app.route("/api/lan/restart_spooler", methods=["POST"])
def api_restart_spooler():
    if platform.system() != "Windows":
        return jsonify({"ok": False, "msg": "Chỉ hỗ trợ trên Windows."})
    out = run_ps("Restart-Service -Name Spooler -Force; (Get-Service Spooler).Status", timeout=8)
    return jsonify({"ok": True, "msg": f"Kết quả Print Spooler: {out or 'Đã gửi lệnh khởi động lại (cần quyền Admin)'}"})


@app.route("/api/lan/ping", methods=["POST"])
def api_lan_ping():
    data = request.get_json(silent=True) or {}
    host = (data.get("host") or "").strip()
    if not host or any(c in host for c in ";&|$`<>\"'"):
        return jsonify({"output": "Địa chỉ IP / Hostname không hợp lệ."}), 400
    flag = "-n" if platform.system() == "Windows" else "-c"
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            ["ping", flag, "2", host],
            timeout=6,
            creationflags=creationflags,
            stderr=subprocess.STDOUT,
        ).decode("utf-8", errors="ignore")
        return jsonify({"output": out.strip()})
    except subprocess.CalledProcessError as e:
        return jsonify({"output": e.output.decode("utf-8", errors="ignore").strip()})
    except Exception as e:
        return jsonify({"output": str(e)})


@app.route("/api/generate_unattend", methods=["POST"])
def api_generate_unattend():
    data = request.get_json(silent=True) or {}
    pc_name = xml_escape((data.get("pc_name") or socket.gethostname() or "ADMIN-PC").strip()[:15])
    user_name = xml_escape((data.get("user_name") or "Administrator").strip() or "Administrator")
    edition = xml_escape(str(data.get("edition") or "Windows 11 Pro"))
    oem_mfg = xml_escape((data.get("oem_mfg") or get_static_sys()["board_mfg"]).strip())
    oem_phone = xml_escape((data.get("oem_phone") or "").strip())
    bypass_nro = bool(data.get("bypass_nro", True))

    bypass_block = ""
    if bypass_nro:
        bypass_block = """
      <FirstLogonCommands>
        <SynchronousCommand wcm:action="add">
          <Order>1</Order>
          <CommandLine>reg add HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\OOBE /v BypassNRO /t REG_DWORD /d 1 /f</CommandLine>
          <Description>Enable OOBE BypassNRO</Description>
        </SynchronousCommand>
      </FirstLogonCommands>"""

    xml_content = f"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
  <settings pass="specialize">
    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <ComputerName>{pc_name}</ComputerName>
      <OEMInformation>
        <Manufacturer>{oem_mfg}</Manufacturer>
        <SupportPhone>{oem_phone}</SupportPhone>
      </OEMInformation>
    </component>
  </settings>
  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <UserAccounts>
        <LocalAccounts>
          <LocalAccount wcm:action="add">
            <Name>{user_name}</Name>
            <Group>Administrators</Group>
          </LocalAccount>
        </LocalAccounts>
      </UserAccounts>
      <OOBE>
        <HideEULAPage>true</HideEULAPage>
        <NetworkLocation>Work</NetworkLocation>
        <ProtectYourPC>3</ProtectYourPC>
      </OOBE>{bypass_block}
    </component>
  </settings>
  <!-- Edition: {edition} -->
</unattend>
"""
    return Response(
        xml_content,
        mimetype="application/xml",
        headers={"Content-Disposition": "attachment; filename=autounattend.xml"},
    )


@app.route("/api/license_check")
def api_license_check():
    if platform.system() != "Windows":
        return jsonify({"status": "Không phải Windows", "detail": "Chức năng kiểm tra bản quyền áp dụng trên Windows."})
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            ["cscript", "//nologo", r"C:\Windows\System32\slmgr.vbs", "/dli"],
            timeout=6,
            creationflags=creationflags,
        ).decode("utf-8", errors="ignore").strip()
        return jsonify({"status": "OK", "detail": out})
    except Exception as e:
        return jsonify({"status": "Lỗi", "detail": str(e)})


HTML = r"""
<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>System Toolkit 2026 - Neon Dark &amp; Driver Suite</title>
<style>
  :root {
    --bg: #eaf3fc;
    --sidebar-bg: #f4f9ff;
    --surface: #ffffff;
    --surface-soft: #f8fbff;
    --border: #d5e4f5;
    --border-soft: #e6f0fa;
    --accent: #0284c7;
    --accent-2: #0ea5e9;
    --text: #0f172a;
    --text-2: #334155;
    --muted: #64748b;
    --track: #e2edf8;
    --shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
  }
  body.dark {
    --bg: #080d18;
    --sidebar-bg: #0c1322;
    --surface: #111a2e;
    --surface-soft: #16223a;
    --border: #233454;
    --border-soft: #1c2b47;
    --accent: #38bdf8;
    --accent-2: #0ea5e9;
    --text: #f1f5f9;
    --text-2: #cbd5e1;
    --muted: #8fa3bf;
    --track: #1f304d;
    --shadow: 0 6px 20px rgba(0, 0, 0, 0.45);
  }

  * { box-sizing: border-box; margin: 0; padding: 0; font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; }
  body { display: flex; height: 100vh; background: var(--bg); color: var(--text); overflow: hidden; font-size: 12.5px; }

  /* SIDEBAR */
  .sidebar {
    width: 238px; background: var(--sidebar-bg); border-right: 1px solid var(--border);
    display: flex; flex-direction: column; padding: 10px 8px 8px; flex-shrink: 0;
  }
  .brand {
    display: flex; align-items: center; gap: 10px; padding: 8px 10px 12px;
    border-bottom: 1px solid var(--border-soft); margin-bottom: 8px;
  }
  .brand-badge {
    width: 38px; height: 38px; border-radius: 10px;
    background: linear-gradient(135deg, #2563eb 0%, #06b6d4 100%);
    color: #ffffff; font-weight: 900; display: grid; place-items: center; font-size: 13px;
    box-shadow: 0 0 14px rgba(56, 189, 248, 0.35);
  }
  .brand-title { font-size: 14.5px; font-weight: 900; color: var(--text); line-height: 1.1; }
  .brand-sub { font-size: 9px; color: var(--accent); letter-spacing: 1px; font-weight: 700; margin-top: 3px; }

  .menu { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 2px; padding-right: 2px; }
  .menu::-webkit-scrollbar { width: 5px; }
  .menu::-webkit-scrollbar-thumb { background: var(--border); border-radius: 99px; }

  .m-item {
    position: relative; padding: 6.5px 10px; border-radius: 8px; font-size: 11.7px; font-weight: 500;
    color: var(--text-2); cursor: pointer; display: flex; align-items: center; gap: 9px;
    transition: .14s; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; border: 1px solid transparent;
  }
  .m-item:hover { background: rgba(56, 189, 248, 0.1); color: var(--text); }
  .m-item.active {
    background: linear-gradient(90deg, rgba(37,99,235,0.28) 0%, rgba(14,165,233,0.12) 100%);
    color: #7dd3fc; font-weight: 700; border-color: rgba(56,189,248,0.45);
    box-shadow: inset 3.5px 0 0 #38bdf8;
  }
  body:not(.dark) .m-item.active {
    background: linear-gradient(90deg, #d7edff 0%, #eaf6ff 100%);
    color: #0369a1; border-color: #93d5ff; box-shadow: inset 3.5px 0 0 #0284c7;
  }
  .m-ic {
    width: 19px; height: 19px; border-radius: 5px; display: grid; place-items: center;
    font-size: 11px; flex-shrink: 0; background: var(--surface); border: 1px solid var(--border-soft);
  }

  .sb-bottom { border-top: 1px solid var(--border-soft); padding-top: 8px; margin-top: 6px; display: flex; flex-direction: column; gap: 6px; }
  .btn-logout {
    width: 100%; padding: 7px; border-radius: 8px; border: 1px solid rgba(244,63,94,0.4);
    background: rgba(190,18,60,0.14); color: #fda4af; font-weight: 700; font-size: 11.5px; cursor: pointer;
  }
  body:not(.dark) .btn-logout { background: #fff5f6; border-color: #fecdd3; color: #be123c; }
  .dev-tag { text-align: center; font-size: 10.5px; color: var(--accent); font-weight: 600; }

  /* MAIN AREA */
  .main { flex: 1; display: flex; flex-direction: column; overflow: hidden; }
  .topbar {
    height: 46px; background: var(--sidebar-bg); border-bottom: 1px solid var(--border);
    padding: 0 16px; display: flex; align-items: center; justify-content: space-between; flex-shrink: 0;
  }
  .topbar-title { font-size: 14.5px; font-weight: 800; color: var(--text); }
  .top-right { display: flex; align-items: center; gap: 7px; }
  .pill {
    height: 28px; padding: 0 10px; border-radius: 8px; font-size: 11px; font-weight: 600;
    border: 1px solid var(--border); background: var(--surface); color: var(--text-2);
    display: inline-flex; align-items: center; gap: 5px;
  }
  .pill.online { background: rgba(16,185,129,0.16); border-color: rgba(16,185,129,0.5); color: #34d399; font-weight: 700; }
  body:not(.dark) .pill.online { background: #ecfdf5; border-color: #86efac; color: #047857; }
  .pill.warn { background: rgba(245,158,11,0.16); border-color: rgba(245,158,11,0.5); color: #fbbf24; font-weight: 700; }
  .icon-btn {
    height: 28px; min-width: 28px; padding: 0 8px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--surface); color: var(--text-2); font-size: 11.5px; font-weight: 700;
    cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 4px;
  }
  .icon-btn:hover { border-color: var(--accent); color: var(--accent); }

  .workspace { flex: 1; overflow-y: auto; padding: 11px 14px 12px; }
  .subtabs { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
  .tab-group { display: flex; gap: 6px; }
  .stab {
    padding: 6px 13px; border-radius: 8px; font-size: 11.8px; font-weight: 600; cursor: pointer;
    background: var(--surface); border: 1px solid var(--border); color: var(--text-2);
    display: inline-flex; align-items: center; gap: 6px; transition: .15s;
  }
  .stab.active {
    background: linear-gradient(135deg, #2563eb 0%, #0ea5e9 100%);
    color: #ffffff; border-color: #38bdf8; box-shadow: 0 0 12px rgba(14, 165, 233, 0.35);
  }

  /* NEON TOP 4 CARDS & 8 GAUGE GRID */
  .dash-panel {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 12px; box-shadow: var(--shadow);
  }
  .cards-8 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 11px; margin-bottom: 12px; }
  .gcard {
    position: relative; background: var(--surface-soft); border: 1.5px solid var(--border);
    border-radius: 12px; padding: 10px 11px; display: flex; flex-direction: column; align-items: center;
    transition: transform .15s, box-shadow .15s;
  }
  body.dark .gcard.neon-amber { border-color: rgba(245,158,11,0.55); box-shadow: inset 0 0 18px rgba(245,158,11,0.08); }
  body.dark .gcard.neon-pink  { border-color: rgba(236,72,153,0.55); box-shadow: inset 0 0 18px rgba(236,72,153,0.08); }
  body.dark .gcard.neon-blue  { border-color: rgba(56,189,248,0.55); box-shadow: inset 0 0 18px rgba(56,189,248,0.08); }
  body.dark .gcard.neon-green { border-color: rgba(16,185,129,0.55); box-shadow: inset 0 0 18px rgba(16,185,129,0.08); }
  body.dark .gcard.neon-purple{ border-color: rgba(139,92,246,0.55); box-shadow: inset 0 0 18px rgba(139,92,246,0.08); }
  body.dark .gcard.neon-teal  { border-color: rgba(20,184,166,0.55); box-shadow: inset 0 0 18px rgba(20,184,166,0.08); }

  .gcard-top {
    width: 100%; display: flex; justify-content: space-between; align-items: center;
    font-size: 9.8px; font-weight: 800; color: var(--muted); letter-spacing: .3px;
  }
  .gcard-top .dot-lbl { display: flex; align-items: center; gap: 5px; }
  .gcard-top .dot { width: 6px; height: 6px; border-radius: 50%; }
  .vendor-tag {
    font-weight: 900; font-size: 10px; color: var(--text); letter-spacing: .5px;
    padding: 1.5px 6px; border-radius: 5px; background: var(--surface); border: 1px solid var(--border);
  }

  .gauge-wrap { position: relative; width: 88px; height: 74px; margin: 4px 0 2px; display: grid; place-items: center; }
  .gauge-svg { width: 88px; height: 88px; transform: rotate(135deg); overflow: visible; }
  .gauge-track { fill: none; stroke: var(--track); stroke-width: 7; stroke-linecap: round; stroke-dasharray: 169.65 226.2; }
  .gauge-fill { fill: none; stroke-width: 7; stroke-linecap: round; stroke-dasharray: 0 226.2; transition: stroke-dasharray .45s ease; }
  .gauge-center { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; padding-top: 2px; }
  .gauge-ic { font-size: 13px; line-height: 1; margin-bottom: 2px; }
  .gauge-val { font-size: 15px; font-weight: 900; color: var(--text); line-height: 1.05; }
  .gauge-unit { font-size: 9px; font-weight: 700; color: var(--muted); }
  .gcard-name { width: 100%; font-size: 11.5px; font-weight: 800; text-align: center; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px; }
  .gcard-desc { width: 100%; font-size: 10.2px; color: var(--muted); text-align: center; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

  .bottom-grid {
    display: grid; grid-template-columns: 1fr 1fr 1.12fr; gap: 14px;
    border-top: 1px solid var(--border-soft); padding-top: 12px;
  }
  .spec-col { display: flex; flex-direction: column; gap: 12px; }
  .spec-block { padding: 2px 4px; }
  .spec-head {
    font-size: 11.5px; font-weight: 800; color: var(--accent); text-transform: uppercase;
    padding-bottom: 5px; margin-bottom: 6px; border-bottom: 1.5px solid var(--border-soft);
    display: flex; align-items: center; gap: 6px;
  }
  .srow { display: grid; grid-template-columns: 132px 1fr; font-size: 11.5px; padding: 3.5px 0; }
  .srow span:first-child { color: var(--muted); }
  .srow span:last-child { font-weight: 700; color: var(--text); word-break: break-word; }

  .drive-panel { background: var(--surface-soft); border: 1px solid var(--border-soft); border-radius: 10px; padding: 10px 12px; }
  .drive-tbl-head { display: grid; grid-template-columns: 105px 1fr; font-size: 10.8px; font-weight: 700; color: var(--muted); padding: 4px 0 6px; border-bottom: 1px solid var(--border); margin-bottom: 9px; }
  .d-row { display: grid; grid-template-columns: 105px 1fr; align-items: center; gap: 8px; margin-bottom: 11px; }
  .d-name { font-size: 11.5px; font-weight: 700; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .d-bar { height: 11px; background: var(--track); border-radius: 99px; overflow: hidden; }
  .d-fill { height: 100%; border-radius: 99px; transition: width .35s ease; }
  .d-info { font-size: 10.5px; color: var(--muted); margin-top: 3px; font-weight: 600; }

  /* 3-COLUMN DRIVER SUITE (Driver Off Install Style) */
  .drv-top-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 11px; }
  .drv-3col { display: grid; grid-template-columns: 195px 1fr 245px; gap: 11px; align-items: start; }
  .drv-box {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 10px; box-shadow: var(--shadow);
  }
  .drv-cat-title { font-size: 10px; font-weight: 800; color: var(--muted); letter-spacing: .6px; margin-bottom: 8px; padding: 0 4px; }
  .drv-cat-item {
    display: flex; justify-content: space-between; align-items: center;
    padding: 7px 9px; border-radius: 8px; cursor: pointer; font-size: 11.5px; font-weight: 600;
    color: var(--text-2); margin-bottom: 3px; border: 1px solid transparent; transition: .12s;
  }
  .drv-cat-item:hover { background: var(--surface-soft); color: var(--text); }
  .drv-cat-item.active {
    background: linear-gradient(90deg, #2563eb 0%, #1d4ed8 100%);
    color: #ffffff; border-color: #60a5fa;
  }
  .drv-badge {
    min-width: 22px; height: 18px; padding: 0 6px; border-radius: 99px; font-size: 10px; font-weight: 800;
    display: inline-flex; align-items: center; justify-content: center;
    background: var(--surface-soft); color: var(--accent);
  }
  .drv-cat-item.active .drv-badge { background: rgba(255,255,255,0.22); color: #ffffff; }
  .drv-badge.red { background: rgba(239,68,68,0.22); color: #f87171; }

  .drv-toolbar { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 9px; }
  .drv-search {
    width: 230px; padding: 6px 11px; border-radius: 99px; border: 1px solid var(--border);
    background: var(--surface-soft); color: var(--text); font-size: 11.5px; outline: none;
  }
  .drv-search:focus { border-color: var(--accent); }
  .drv-list-wrap { max-height: calc(100vh - 305px); overflow-y: auto; }
  .drv-row {
    display: grid; grid-template-columns: 26px 1.6fr 1fr 1.1fr 105px; gap: 8px; align-items: center;
    padding: 8px 9px; border-radius: 8px; border-bottom: 1px solid var(--border-soft); font-size: 11.5px;
  }
  .drv-row:hover { background: rgba(56,189,248,0.06); }
  .drv-row.missing-row { background: rgba(239,68,68,0.08); border: 1px solid rgba(239,68,68,0.3); margin-bottom: 4px; }
  .drv-head-row {
    display: grid; grid-template-columns: 26px 1.6fr 1fr 1.1fr 105px; gap: 8px;
    padding: 6px 9px; font-size: 10px; font-weight: 800; color: var(--muted);
    border-bottom: 1px solid var(--border); text-transform: uppercase;
  }
  .hwid-pill {
    font-family: Consolas, monospace; font-size: 10.5px; color: #38bdf8;
    background: rgba(14,165,233,0.1); border: 1px solid rgba(14,165,233,0.28);
    padding: 2px 6px; border-radius: 6px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .st-pill {
    padding: 3px 8px; border-radius: 99px; font-size: 10.5px; font-weight: 700; text-align: center;
  }
  .st-pill.ok { background: rgba(16,185,129,0.16); color: #34d399; border: 1px solid rgba(16,185,129,0.4); }
  .st-pill.miss { background: rgba(239,68,68,0.22); color: #fca5a5; border: 1px solid rgba(239,68,68,0.55); }

  .drv-ring-box { display: flex; align-items: center; gap: 11px; margin-bottom: 10px; }
  .drv-ring {
    width: 56px; height: 56px; border-radius: 50%; flex-shrink: 0;
    background: conic-gradient(#10b981 calc(var(--pct, 100) * 1%), var(--track) 0);
    display: grid; place-items: center;
  }
  .drv-ring-in {
    width: 44px; height: 44px; border-radius: 50%; background: var(--surface);
    display: grid; place-items: center; font-weight: 900; font-size: 13px; color: var(--text);
  }
  .drv-steps { display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; margin: 10px 0 12px; }
  .drv-step { text-align: center; font-size: 9.5px; color: var(--muted); }
  .drv-step-bar { height: 4px; border-radius: 99px; background: var(--track); margin-top: 4px; }
  .drv-step.done .drv-step-bar { background: #10b981; }
  .drv-step.active .drv-step-bar { background: #38bdf8; }
  .drv-quick-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin-top: 8px; }

  /* SHARED CARDS & CONTROLS */
  .scard {
    background: var(--surface); border: 1px solid var(--border); border-radius: 11px;
    padding: 12px 15px; margin-bottom: 10px; box-shadow: var(--shadow);
  }
  .scard-title { font-size: 12px; font-weight: 800; color: var(--accent); margin-bottom: 9px; display: flex; align-items: center; gap: 6px; text-transform: uppercase; }
  .hw-btn {
    padding: 6px 11px; border-radius: 7px; border: 1px solid var(--border); background: var(--surface-soft);
    font-weight: 600; font-size: 11.3px; cursor: pointer; text-decoration: none; color: var(--text);
    display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  }
  .hw-btn:hover { border-color: var(--accent); }
  .hw-btn.danger { background: rgba(239,68,68,0.16); border-color: rgba(239,68,68,0.5); color: #fca5a5; }
  .hw-btn.primary { background: linear-gradient(135deg, #2563eb 0%, #0ea5e9 100%); border-color: #38bdf8; color: #ffffff; }
  .hw-btn.green { background: linear-gradient(135deg, #059669 0%, #10b981 100%); border-color: #34d399; color: #ffffff; }

  table.tbl { width: 100%; border-collapse: collapse; background: var(--surface); border-radius: 8px; overflow: hidden; border: 1px solid var(--border); }
  table.tbl th, table.tbl td { padding: 7px 10px; text-align: left; border-bottom: 1px solid var(--border-soft); font-size: 12px; color: var(--text); }
  table.tbl th { background: var(--surface-soft); color: var(--accent); font-weight: 700; }

  .kbd-wrap { background: var(--surface-soft); border: 1px solid var(--border); border-radius: 9px; padding: 11px; margin-top: 8px; }
  .kbd-row { display: flex; gap: 5px; margin-bottom: 5px; justify-content: center; }
  .key {
    min-width: 36px; height: 33px; padding: 0 7px; background: var(--surface); border: 1px solid var(--border);
    border-radius: 5px; display: grid; place-items: center; font-size: 11px; font-weight: 700;
    box-shadow: 0 2px 0 var(--border); transition: .1s; user-select: none; color: var(--text);
  }
  .key.pressed { background: #10b981; border-color: #34d399; color: #ffffff; transform: translateY(1px); }
  .mouse-zone { margin-top: 11px; height: 140px; background: var(--surface-soft); border: 2px dashed #38bdf8; border-radius: 9px; display: flex; align-items: center; justify-content: center; gap: 30px; cursor: crosshair; }

  .form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 11px; margin-bottom: 12px; }
  .field label { display: block; font-size: 11.5px; font-weight: 700; color: var(--text-2); margin-bottom: 4px; }
  .field input, .field select { width: 100%; padding: 7px 10px; border: 1px solid var(--border); border-radius: 7px; font-size: 12px; background: var(--surface-soft); color: var(--text); }
  .cmd-wrap { position: relative; margin-top: 8px; }
  .cmd-box { background: #060a14; color: #38bdf8; padding: 11px 68px 11px 12px; border-radius: 8px; border: 1px solid var(--border); font-family: Consolas, monospace; font-size: 11.8px; white-space: pre-wrap; }
  .copy-btn { position: absolute; top: 7px; right: 7px; padding: 3px 9px; font-size: 10.5px; font-weight: 700; background: #1e293b; color: #e2e8f0; border: 1px solid #334155; border-radius: 5px; cursor: pointer; }
  .copy-btn:hover { background: #0284c7; border-color: #0284c7; }
  .oem-preview { background: var(--surface-soft); border: 1px solid var(--border); border-radius: 8px; padding: 12px; display: flex; justify-content: space-between; align-items: center; margin-top: 10px; }

  .statusbar {
    height: 30px; background: var(--sidebar-bg); border-top: 1px solid var(--border);
    padding: 0 14px; display: flex; align-items: center; justify-content: space-between;
    font-size: 11px; color: var(--muted); flex-shrink: 0;
  }
  .status-tab { background: var(--surface); border: 1px solid var(--border); border-radius: 6px; padding: 2px 10px; color: var(--accent); font-weight: 700; font-size: 11px; }
  .hidden { display: none !important; }
</style>
</head>
<body class="dark">

<aside class="sidebar">
  <div class="brand">
    <div class="brand-badge">SYS</div>
    <div>
      <div class="brand-title">TOOLKIT 2026 ⚡</div>
      <div class="brand-sub">NEON DRIVER SUITE</div>
    </div>
  </div>

  <div class="menu">
    <div class="m-item active" onclick="openModule(this, 'hw-check', 'Check Cấu Hình - Test Phần Cứng')"><span class="m-ic">🖥️</span>Check Cấu Hình - Test Phần Cứng</div>
    <div class="m-item" onclick="openModule(this, 'driver', 'Quản Lý &amp; Cài Đặt Driver (3 Cột)')"><span class="m-ic">🔧</span>Quản Lý &amp; Cài Đặt Driver</div>
    <div class="m-item" onclick="openModule(this, 'wsap', 'Cài Win Tự Động ( WSAP )')"><span class="m-ic">🪟</span>Cài Win Tự Động ( WSAP )</div>
    <div class="m-item" onclick="openModule(this, 'os-migrate', 'Di Chuyển Hệ Điều Hành')"><span class="m-ic">🔄</span>Di Chuyển Hệ Điều Hành</div>
    <div class="m-item" onclick="openModule(this, 'disk-analyzer', 'Phân Tích Dung Lượng Chiếm Dụng')"><span class="m-ic">📊</span>Phân Tích Dung Lượng Chiếm Dụng</div>
    <div class="m-item" onclick="openModule(this, 'startup', 'Quản Lý Khởi Động')"><span class="m-ic">🚀</span>Quản Lý Khởi Động</div>
    <div class="m-item" onclick="openModule(this, 'clean', 'Dọn Dẹp - Tăng Tốc')"><span class="m-ic">🧹</span>Dọn Dẹp - Tăng Tốc</div>
    <div class="m-item" onclick="openModule(this, 'uninstall', 'Gỡ cài đặt phần mềm - Diệt Virus Free')"><span class="m-ic">🛡️</span>Gỡ cài đặt phần mềm - Diệt Virus Free</div>
    <div class="m-item" onclick="openModule(this, 'usb-boot', 'Tạo Usb Boot Tự Động')"><span class="m-ic">🔌</span>Tạo Usb Boot Tự Động</div>
    <div class="m-item" onclick="openModule(this, 'custom-iso', 'Tạo ISO Custom')"><span class="m-ic">💿</span>Tạo ISO Custom</div>
    <div class="m-item" onclick="openModule(this, 'lang', 'Chuyển đổi ngôn ngữ window')"><span class="m-ic">🌐</span>Chuyển đổi ngôn ngữ window</div>
    <div class="m-item" onclick="openModule(this, 'multi-acc', 'Đa Tài Khoản')"><span class="m-ic">👤</span>Đa Tài Khoản</div>
    <div class="m-item" onclick="openModule(this, 'backup', 'SAO LƯU - PHỤC HỒI WINDOWS')"><span class="m-ic">💾</span>SAO LƯU - PHỤC HỒI WINDOWS</div>
    <div class="m-item" onclick="openModule(this, 'office', 'Tiện ích - Sửa Lỗi - Cài đặt Office')"><span class="m-ic">📄</span>Tiện ích - Sửa Lỗi - Cài đặt Office</div>
    <div class="m-item" onclick="openModule(this, 'activate', 'Kích Hoạt - Kiểm Tra Bản Quyền')"><span class="m-ic">🔑</span>Kích Hoạt - Kiểm Tra Bản Quyền</div>
    <div class="m-item" onclick="openModule(this, 'bitlocker', 'Tắt BitLocker - Quản lý EFS')"><span class="m-ic">🔒</span>Tắt BitLocker - Quản lý EFS</div>
    <div class="m-item" onclick="openModule(this, 'lan-printer', 'Fix Máy In - Share LAN')"><span class="m-ic">🖨️</span>Fix Máy In - Share LAN</div>
  </div>

  <div class="sb-bottom">
    <button class="btn-logout" onclick="location.reload()">↻ Quét Lại Thông Tin Máy</button>
    <div class="dev-tag">Host: {{ s.hostname }}</div>
  </div>
</aside>

<main class="main">
  <header class="topbar">
    <div class="topbar-title" id="mainTitle">Check Cấu Hình - Test Phần Cứng</div>
    <div class="top-right">
      <span class="pill online">● Đang hoạt động</span>
      {% if s.is_admin %}
      <span class="pill online">Admin</span>
      {% else %}
      <span class="pill warn" title="Một số lệnh BitLocker/Driver/Spooler cần quyền Admin">User</span>
      {% endif %}
      <span class="pill" id="liveClock">Đang tải...</span>
      <button class="icon-btn" id="themeBtn" onclick="toggleDark()" title="Đổi giao diện Sáng / Tối">☀️ Sáng</button>
      <div class="pill" style="padding:0 4px;gap:4px;">
        <button class="icon-btn" style="border:none;height:22px;min-width:20px;" onclick="setZoom(-5)">−</button>
        <span id="zoomVal" style="font-size:10.5px;">100%</span>
        <button class="icon-btn" style="border:none;height:22px;min-width:20px;" onclick="setZoom(5)">+</button>
      </div>
    </div>
  </header>

  <div class="workspace" id="workspace">

    <!-- MODULE 1: CHECK CẤU HÌNH -->
    <div id="mod-hw-check">
      <div class="subtabs">
        <div class="tab-group">
          <div class="stab active" onclick="switchSubTab(this, 'sub-overview')">🖥️ Check Cấu Hình</div>
          <div class="stab" onclick="switchSubTab(this, 'sub-sensors')">🔬 Kiểm Tra Phần Cứng</div>
          <div class="stab" onclick="switchSubTab(this, 'sub-test')">⌨️ Test Phần Cứng</div>
        </div>
        <a href="/api/export_report" class="hw-btn primary">⬇ Xuất Báo Cáo (.txt)</a>
      </div>

      <div id="sub-overview" class="dash-panel">
        <div class="cards-8">
          <div class="gcard neon-amber">
            <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#f59e0b"></i>VI XỬ LÝ (CPU)</span><span class="vendor-tag">{{ s.cpu_brand }}</span></div>
            <div class="gauge-wrap">
              <svg class="gauge-svg" viewBox="0 0 88 88"><circle class="gauge-track" cx="44" cy="44" r="36"></circle><circle class="gauge-fill" id="g-cpu" cx="44" cy="44" r="36" stroke="#f59e0b"></circle></svg>
              <div class="gauge-center"><span class="gauge-ic">⚙️</span><span class="gauge-val" id="t-cpu">0%</span></div>
            </div>
            <div class="gcard-name" title="{{ s.cpu_name }}">{{ s.cpu_name }}</div>
            <div class="gcard-desc">{{ s.cores }} • {{ s.freq_ghz }}</div>
          </div>

          <div class="gcard neon-pink">
            <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#ec4899"></i>ĐỒ HỌA (VGA)</span><span class="vendor-tag">{{ s.gpu_brand }}</span></div>
            <div class="gauge-wrap">
              <svg class="gauge-svg" viewBox="0 0 88 88"><circle class="gauge-track" cx="44" cy="44" r="36"></circle><circle class="gauge-fill" cx="44" cy="44" r="36" stroke="#ec4899" style="stroke-dasharray:120 226.2"></circle></svg>
              <div class="gauge-center"><span class="gauge-ic">🎮</span><span class="gauge-val" style="font-size:12.5px;">{{ s.gpu_vram }}</span></div>
            </div>
            <div class="gcard-name" title="{{ s.gpu_name }}">{{ s.gpu_name }}</div>
            <div class="gcard-desc">Driver: {{ s.gpu_driver }}</div>
          </div>

          <div class="gcard neon-blue">
            <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#38bdf8"></i>BO MẠCH</span><span class="vendor-tag">{{ s.board_brand }}</span></div>
            <div class="gauge-wrap">
              <svg class="gauge-svg" viewBox="0 0 88 88"><circle class="gauge-track" cx="44" cy="44" r="36"></circle><circle class="gauge-fill" cx="44" cy="44" r="36" stroke="#38bdf8" style="stroke-dasharray:169.65 226.2"></circle></svg>
              <div class="gauge-center"><span class="gauge-ic">🖥️</span><span class="gauge-val" style="font-size:12px;">OK</span></div>
            </div>
            <div class="gcard-name" title="{{ s.board_model }}">{{ s.board_model }}</div>
            <div class="gcard-desc">{{ s.board_mfg }} • BIOS {{ s.bios_ver }}</div>
          </div>

          <div class="gcard neon-green">
            <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#10b981"></i>BỘ NHỚ RAM</span><span class="vendor-tag">{{ s.ram_brand }}</span></div>
            <div class="gauge-wrap">
              <svg class="gauge-svg" viewBox="0 0 88 88"><circle class="gauge-track" cx="44" cy="44" r="36"></circle><circle class="gauge-fill" id="g-ram" cx="44" cy="44" r="36" stroke="#10b981"></circle></svg>
              <div class="gauge-center"><span class="gauge-ic">🧩</span><span class="gauge-val" id="t-ram">0%</span></div>
            </div>
            <div class="gcard-name" id="ram-free-txt">Còn trống -- / {{ s.ram_total_gb }} GB</div>
            <div class="gcard-desc">{{ s.ram_type }} {{ s.ram_speed }}</div>
          </div>

          <div class="gcard neon-amber">
            <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#f97316"></i>NHIỆT ĐỘ CPU</span><span class="vendor-tag">{{ s.cpu_brand }}</span></div>
            <div class="gauge-wrap">
              <svg class="gauge-svg" viewBox="0 0 88 88"><circle class="gauge-track" cx="44" cy="44" r="36"></circle><circle class="gauge-fill" id="g-temp" cx="44" cy="44" r="36" stroke="#f97316"></circle></svg>
              <div class="gauge-center"><span class="gauge-ic">🌡️</span><span class="gauge-val" id="t-temp">N/A</span></div>
            </div>
            <div class="gcard-name" id="temp-lbl">Đang kiểm tra cảm biến</div>
            <div class="gcard-desc">Cập nhật tự động (cache 10s)</div>
          </div>

          <div class="gcard neon-teal">
            <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#14b8a6"></i>DUNG LƯỢNG Ổ C:</span><span class="vendor-tag">{{ s.os_disk_brand }}</span></div>
            <div class="gauge-wrap">
              <svg class="gauge-svg" viewBox="0 0 88 88"><circle class="gauge-track" cx="44" cy="44" r="36"></circle><circle class="gauge-fill" id="g-disk" cx="44" cy="44" r="36" stroke="#14b8a6"></circle></svg>
              <div class="gauge-center"><span class="gauge-ic">💾</span><span class="gauge-val" id="t-disk">0%</span></div>
            </div>
            <div class="gcard-name" title="{{ s.os_disk_name }}">{{ s.os_disk_name }}</div>
            <div class="gcard-desc" id="disk-cap-txt">-- / -- GB</div>
          </div>

          <div class="gcard neon-purple">
            <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#8b5cf6"></i>TỐC ĐỘ Ổ ĐĨA</span><span class="vendor-tag">{{ s.os_disk_brand }}</span></div>
            <div class="gauge-wrap">
              <svg class="gauge-svg" viewBox="0 0 88 88"><circle class="gauge-track" cx="44" cy="44" r="36"></circle><circle class="gauge-fill" id="g-io" cx="44" cy="44" r="36" stroke="#8b5cf6"></circle></svg>
              <div class="gauge-center"><span class="gauge-ic">⚡</span><span class="gauge-val" id="t-io">0.0</span><span class="gauge-unit">MB/s</span></div>
            </div>
            <div class="gcard-name">Đọc / Ghi tức thời</div>
            <div class="gcard-desc">Băng thông I/O ổ đĩa</div>
          </div>

          <div class="gcard neon-blue">
            <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#0ea5e9"></i>TỐC ĐỘ MẠNG</span><span class="vendor-tag">{{ s.net_brand }}</span></div>
            <div class="gauge-wrap">
              <svg class="gauge-svg" viewBox="0 0 88 88"><circle class="gauge-track" cx="44" cy="44" r="36"></circle><circle class="gauge-fill" id="g-net" cx="44" cy="44" r="36" stroke="#0ea5e9"></circle></svg>
              <div class="gauge-center"><span class="gauge-ic">🌐</span><span class="gauge-val" id="t-net">0.0</span><span class="gauge-unit">Mbps</span></div>
            </div>
            <div class="gcard-name" title="{{ s.net_adapter }}">{{ s.net_adapter }}</div>
            <div class="gcard-desc" id="net-detail-txt">↓ 0 Mbps • ↑ 0 Kbps</div>
          </div>
        </div>

        <div class="bottom-grid">
          <div class="spec-col">
            <div class="spec-block">
              <div class="spec-head">⚙️ VI XỬ LÝ (CPU)</div>
              <div class="srow"><span>• Tên CPU:</span><span>{{ s.cpu_name }}</span></div>
              <div class="srow"><span>• Socket CPU:</span><span>{{ s.cpu_socket }}</span></div>
              <div class="srow"><span>• Số Nhân / Luồng:</span><span>{{ s.cores_short }}</span></div>
              <div class="srow"><span>• Xung Nhịp Tối Đa:</span><span>{{ s.freq_max }}</span></div>
            </div>
            <div class="spec-block">
              <div class="spec-head">🧩 BỘ NHỚ TRONG (RAM)</div>
              <div class="srow"><span>• Tổng Dung Lượng:</span><span>{{ s.ram_total_gb }} GB ({{ s.ram_slots }})</span></div>
              <div class="srow"><span>• Chuẩn DDR &amp; Bus:</span><span>{{ s.ram_type }} {{ s.ram_speed }}</span></div>
              <div class="srow"><span>• Hãng Sản Xuất:</span><span>{{ s.ram_mfg }}</span></div>
              <div class="srow"><span>• Khe Cắm &amp; Thanh:</span><span>{{ s.ram_sticks_detail }}</span></div>
              <div class="srow"><span>• Đang Sử Dụng:</span><span id="ram-used-row">--</span></div>
            </div>
          </div>

          <div class="spec-col">
            <div class="spec-block">
              <div class="spec-head">🖥️ BO MẠCH CHỦ (MAINBOARD)</div>
              <div class="srow"><span>• Hãng Sản Xuất:</span><span>{{ s.board_mfg }}</span></div>
              <div class="srow"><span>• Model Mainboard:</span><span>{{ s.board_model }}</span></div>
              <div class="srow"><span>• BIOS:</span><span>{{ s.bios_name }} ({{ s.bios_ver }})</span></div>
              <div class="srow"><span>• Số Serial Main:</span><span>{{ s.board_serial }}</span></div>
            </div>
            <div class="spec-block">
              <div class="spec-head">🎮 CARD ĐỒ HỌA &amp; MÀN HÌNH</div>
              <div class="srow"><span>• Tên Card Màn Hình:</span><span>{{ s.gpu_name }}</span></div>
              <div class="srow"><span>• Độ Phân Giải:</span><span id="res-txt">{{ s.display_res }}</span></div>
              <div class="srow"><span>• Tần Số Quét:</span><span>{{ s.display_hz }}</span></div>
              <div class="srow"><span>• Bộ Nhớ VRAM:</span><span>{{ s.gpu_vram }}</span></div>
              <div class="srow"><span>• Phiên Bản Driver:</span><span>{{ s.gpu_driver }}</span></div>
            </div>
          </div>

          <div class="drive-panel">
            <div class="spec-head" style="margin-bottom:4px;">💽 THÔNG TIN Ổ CỨNG - THIẾT BỊ LƯU TRỮ</div>
            <div class="drive-tbl-head"><span>Phân vùng</span><span>Dung lượng sử dụng</span></div>
            <div id="driveContainer"></div>
            <div style="margin-top:8px;padding-top:8px;border-top:1px dashed var(--border);font-size:11px;color:var(--muted);">
              🔋 Pin: <b style="color:var(--text)">{{ s.battery_info }}</b>
            </div>
          </div>
        </div>
      </div>

      <div id="sub-sensors" class="hidden">
        <div class="scard">
          <div class="scard-title">💽 SỨC KHỎE Ổ CỨNG VẬT LÝ (SMART / HEALTH)</div>
          <table class="tbl">
            <thead><tr><th>Tên ổ cứng</th><th>Loại (SSD/HDD)</th><th>Dung lượng</th><th>Tình trạng</th></tr></thead>
            <tbody>
              {% if s.disks_health %}
                {% for d in s.disks_health %}
                <tr><td><b>{{ d.name }}</b></td><td>{{ d.media }}</td><td>{{ d.size_gb }} GB</td>
                <td style="font-weight:700;color:{{ '#34d399' if d.health == 'Healthy' else '#f87171' }}">{{ d.health }}</td></tr>
                {% endfor %}
              {% else %}
                <tr><td colspan="4">Không đọc được thông tin ổ cứng vật lý.</td></tr>
              {% endif %}
            </tbody>
          </table>
        </div>
        <div class="scard">
          <div class="scard-title">🌡️ CẢM BIẾN REALTIME TỪNG NHÂN CPU &amp; TÀI NGUYÊN</div>
          <table class="tbl">
            <thead><tr><th>Cảm biến / Thành phần</th><th>Giá trị hiện tại</th><th>Trạng thái</th></tr></thead>
            <tbody id="sensorTableBody"></tbody>
          </table>
        </div>
      </div>

      <div id="sub-test" class="hidden">
        <div class="scard">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <div class="scard-title">⌨️ TEST BÀN PHÍM &amp; CHUỘT TRỰC TIẾP</div>
            <button class="hw-btn" onclick="resetKeys()">ĐẶT LẠI</button>
          </div>
          <p style="font-size:11.5px;color:var(--muted);">Nhấn phím bất kỳ trên bàn phím để kiểm tra tín hiệu phím (sáng xanh là hoạt động tốt):</p>
          <div class="kbd-wrap" id="kbdContainer"></div>
          <div class="mouse-zone" id="mouseZone" oncontextmenu="return false;">
            <div>
              <div style="font-weight:800;font-size:14px;color:var(--accent);">🖱️ VÙNG TEST CHUỘT</div>
              <div style="font-size:12px;color:var(--muted);" id="mouseStats">Trái: 0 • Phải: 0 • Giữa: 0 • Cuộn: 0</div>
            </div>
            <div style="text-align:center;">
              <div style="font-size:11px;color:var(--muted);font-weight:700;">TẦN SỐ SỰ KIỆN</div>
              <div style="font-size:22px;font-weight:900;color:var(--text);" id="mouseHz">0 Hz</div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- MODULE 2: DRIVER 3-COLUMN NEON SUITE -->
    <div id="mod-driver" class="hidden">
      <div class="drv-top-4">
        <div class="gcard neon-amber" style="padding:8px 10px;">
          <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#f59e0b"></i>VI XỬ LÝ (CPU)</span><span class="vendor-tag">{{ s.cpu_brand }}</span></div>
          <div class="gcard-name" style="margin-top:6px;">{{ s.cpu_name }}</div>
          <div class="gcard-desc">{{ s.cores }} • {{ s.freq_ghz }}</div>
        </div>
        <div class="gcard neon-pink" style="padding:8px 10px;">
          <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#ec4899"></i>ĐỒ HỌA (VGA)</span><span class="vendor-tag">{{ s.gpu_brand }}</span></div>
          <div class="gcard-name" style="margin-top:6px;">{{ s.gpu_name }}</div>
          <div class="gcard-desc">VRAM {{ s.gpu_vram }} • v{{ s.gpu_driver }}</div>
        </div>
        <div class="gcard neon-blue" style="padding:8px 10px;">
          <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#38bdf8"></i>BO MẠCH</span><span class="vendor-tag">{{ s.board_brand }}</span></div>
          <div class="gcard-name" style="margin-top:6px;">{{ s.board_model }}</div>
          <div class="gcard-desc">{{ s.board_mfg }} • BIOS {{ s.bios_ver }}</div>
        </div>
        <div class="gcard neon-green" style="padding:8px 10px;">
          <div class="gcard-top"><span class="dot-lbl"><i class="dot" style="background:#10b981"></i>BỘ NHỚ RAM</span><span class="vendor-tag">{{ s.ram_brand }}</span></div>
          <div class="gcard-name" style="margin-top:6px;">{{ s.ram_total_gb }} GB ({{ s.ram_slots }})</div>
          <div class="gcard-desc">{{ s.ram_type }} {{ s.ram_speed }}</div>
        </div>
      </div>

      <div class="drv-3col">
        <!-- Cột trái: Phân loại thiết bị -->
        <div class="drv-box">
          <div class="drv-cat-title">• PHÂN LOẠI THIẾT BỊ</div>
          <div id="drvCatList"></div>
        </div>

        <!-- Cột giữa: Danh sách thiết bị & HWID -->
        <div class="drv-box">
          <div class="drv-toolbar">
            <div style="display:flex;align-items:center;gap:8px;">
              <b style="font-size:13px;" id="drvListTitle">Tất cả thiết bị</b>
              <span class="drv-badge" id="drvTotalBadge">0 thiết bị</span>
              <span class="drv-badge red" id="drvMissBadge">0 thiếu</span>
            </div>
            <input type="text" class="drv-search" id="drvSearchInp" placeholder="🔍 Tìm thiết bị, hãng, HWID..." oninput="renderDriverList()">
          </div>
          <div class="drv-head-row">
            <span>✓</span><span>Thiết bị &amp; Driver</span><span>Loại thiết bị</span><span>Mã phần cứng (HWID)</span><span>Trạng thái</span>
          </div>
          <div class="drv-list-wrap" id="drvListBody">
            <div style="padding:20px;text-align:center;color:var(--muted);">Bấm "Quét lại" để đọc danh sách thiết bị và HWID...</div>
          </div>
        </div>

        <!-- Cột phải: Tổng quan & Công cụ nhanh -->
        <div style="display:flex;flex-direction:column;gap:10px;">
          <div class="drv-box">
            <div class="drv-ring-box">
              <div class="drv-ring" id="drvRing" style="--pct:100"><div class="drv-ring-in" id="drvRingTxt">100%</div></div>
              <div>
                <div style="font-size:10px;font-weight:800;color:#f87171;" id="drvStateHead">TRẠNG THÁI DRIVER</div>
                <div style="font-size:13px;font-weight:800;" id="drvStateMain">Đang chờ quét...</div>
                <div style="font-size:10.5px;color:var(--muted);" id="drvStateSub">Quét Win32_PnPSignedDriver</div>
              </div>
            </div>
            <div style="display:grid;grid-template-columns:1fr auto;gap:6px;">
              <button class="hw-btn green" onclick="loadDriversDetail()">🔍 Quét lại thiết bị</button>
              <button class="hw-btn" onclick="exportHwidTxt()" title="Xuất danh sách HWID">⬇ HWID</button>
            </div>
            <div class="drv-steps">
              <div class="drv-step" id="st-1">Quét<div class="drv-step-bar"></div></div>
              <div class="drv-step" id="st-2">Khớp<div class="drv-step-bar"></div></div>
              <div class="drv-step" id="st-3">Phân loại<div class="drv-step-bar"></div></div>
              <div class="drv-step" id="st-4">Hoàn tất<div class="drv-step-bar"></div></div>
            </div>
          </div>

          <div class="drv-box">
            <div class="drv-cat-title">• CÔNG CỤ NHANH</div>
            <div class="drv-quick-grid">
              <button class="hw-btn" onclick="backupDrivers()">💾 Sao lưu</button>
              <button class="hw-btn" onclick="installInfPrompt()">➕ Thêm INF</button>
              <button class="hw-btn" style="grid-column:1 / -1;" onclick="openDevMgmt()">🖥️ Mở Device Manager</button>
            </div>
            <div id="drvActionLog" style="margin-top:8px;font-size:10.5px;color:var(--muted);word-break:break-word;">Sẵn sàng.</div>
          </div>
        </div>
      </div>
    </div>

    <!-- CÁC MODULE CÒN LẠI -->
    <div id="mod-wsap" class="hidden">
      <div class="scard">
        <div class="scard-title">🪟 CÀI WIN TỰ ĐỘNG (WSAP) - TẠO AUTOUNATTEND.XML</div>
        <div class="form-grid">
          <div class="field"><label>Tên máy tính (ComputerName)</label><input type="text" id="xmlPcName" value="{{ s.hostname[:15] }}"></div>
          <div class="field"><label>Tên tài khoản Local Admin</label><input type="text" id="xmlUserName" value="Administrator"></div>
          <div class="field"><label>Hãng / Đơn vị hỗ trợ (OEM)</label><input type="text" id="xmlOemMfg" value="{{ s.board_mfg }}"></div>
          <div class="field"><label>Phiên bản Windows</label>
            <select id="xmlEdition"><option>Windows 11 Pro</option><option>Windows 11 Home</option><option>Windows 10 Pro</option></select>
          </div>
        </div>
        <label style="display:flex;align-items:center;gap:6px;margin-bottom:12px;font-size:12px;font-weight:600;">
          <input type="checkbox" id="xmlBypassNro" checked> Tích hợp OOBE\BYPASSNRO (Bỏ qua đăng nhập tài khoản Microsoft)
        </label>
        <button class="hw-btn primary" onclick="downloadUnattend()">⬇ Tải File autounattend.xml</button>
      </div>
    </div>

    <div id="mod-os-migrate" class="hidden">
      <div class="scard">
        <div class="scard-title">🔄 DI CHUYỂN HỆ ĐIỀU HÀNH &amp; KIỂM TRA PHÂN VÙNG</div>
        <div class="form-grid">
          <div class="field"><label>Phân vùng nguồn</label><select id="migSrc" onchange="buildMigrateCmd()"></select></div>
          <div class="field"><label>Phân vùng đích</label><select id="migDst" onchange="buildMigrateCmd()"></select></div>
        </div>
        <div class="cmd-wrap">
          <button class="copy-btn" onclick="copyText('migCmdBox', this)">Copy</button>
          <div class="cmd-box" id="migCmdBox"></div>
        </div>
      </div>
    </div>

    <div id="mod-disk-analyzer" class="hidden">
      <div class="scard">
        <div class="scard-title">📊 PHÂN TÍCH DUNG LƯỢNG CHIẾM DỤNG THƯ MỤC</div>
        <div style="display:flex;gap:8px;margin-bottom:12px;">
          <input type="text" id="scanPathInput" placeholder="Nhập đường dẫn thư mục..." style="flex:1;padding:7px 10px;border:1px solid var(--border);border-radius:7px;background:var(--surface-soft);color:var(--text);">
          <button class="hw-btn primary" onclick="runDiskScan()">▶ Phân Tích Ngay</button>
        </div>
        <table class="tbl">
          <thead><tr><th>Tên tệp / thư mục</th><th>Loại</th><th>Dung lượng (MB)</th><th>Đường dẫn</th></tr></thead>
          <tbody id="scanResultBody"><tr><td colspan="4">Đang tải...</td></tr></tbody>
        </table>
      </div>
    </div>

    <div id="mod-startup" class="hidden">
      <div class="scard">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <div class="scard-title">🚀 TIẾN TRÌNH ĐANG CHẠY (XẾP THEO RAM)</div>
          <button class="hw-btn primary" onclick="loadProcs()">↻ Làm Mới</button>
        </div>
        <table class="tbl">
          <thead><tr><th>PID</th><th>Tên tiến trình</th><th>RAM (MB)</th><th>CPU %</th><th>Thao tác</th></tr></thead>
          <tbody id="procTableBody"></tbody>
        </table>
      </div>
    </div>

    <div id="mod-clean" class="hidden">
      <div class="scard">
        <div class="scard-title">🧹 DỌN DẸP - TĂNG TỐC HỆ THỐNG</div>
        <div style="display:flex;gap:8px;margin-bottom:12px;align-items:center;">
          <button class="hw-btn primary" onclick="scanJunk()">🔍 Quét Tệp Rác</button>
          <button class="hw-btn danger" onclick="cleanJunk()">🗑️ Xóa Rác Đã Quét</button>
          <span id="junkSummary" style="font-weight:700;color:var(--accent);margin-left:8px;"></span>
        </div>
        <table class="tbl">
          <thead><tr><th>Nhóm thư mục</th><th>Đường dẫn</th><th>Số tệp</th><th>Dung lượng (MB)</th></tr></thead>
          <tbody id="junkTableBody"><tr><td colspan="4">Bấm "Quét Tệp Rác" để kiểm tra.</td></tr></tbody>
        </table>
      </div>
    </div>

    <div id="mod-uninstall" class="hidden">
      <div class="scard">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <div class="scard-title">🛡️ DANH SÁCH PHẦN MỀM ĐÃ CÀI &amp; QUÉT VIRUS</div>
          <button class="hw-btn primary" onclick="loadApps()">🔍 Tải Danh Sách App</button>
        </div>
        <div class="cmd-wrap" style="margin-bottom:10px;">
          <button class="copy-btn" onclick="copyText('defCmdBox', this)">Copy</button>
          <div class="cmd-box" id="defCmdBox">"C:\Program Files\Windows Defender\MpCmdRun.exe" -Scan -ScanType 1</div>
        </div>
        <table class="tbl">
          <thead><tr><th>Tên phần mềm</th><th>Phiên bản</th><th>Nhà phát hành</th></tr></thead>
          <tbody id="appTableBody"><tr><td colspan="3">Bấm "Tải Danh Sách App" để xem...</td></tr></tbody>
        </table>
      </div>
    </div>

    <div id="mod-usb-boot" class="hidden">
      <div class="scard">
        <div class="scard-title">🔌 TẠO USB BOOT TỰ ĐỘNG &amp; DANH SÁCH Ổ CẮM</div>
        <div class="form-grid">
          <div class="field"><label>Ổ đĩa USB đích</label><select id="usbDriveSel" onchange="buildUsbCmd()"></select></div>
          <div class="field"><label>Đường dẫn file ISO</label><input type="text" id="isoPathInp" value="D:\ISO\Win11.iso" oninput="buildUsbCmd()"></div>
        </div>
        <div class="cmd-wrap">
          <button class="copy-btn" onclick="copyText('usbCmdBox', this)">Copy</button>
          <div class="cmd-box" id="usbCmdBox"></div>
        </div>
      </div>
    </div>

    <div id="mod-custom-iso" class="hidden">
      <div class="scard">
        <div class="scard-title">💿 TẠO ISO CUSTOM - COMPUTER NAME, OEM &amp; XEM TRƯỚC</div>
        <div class="form-grid">
          <div class="field"><label>Computer Name</label><input type="text" id="isoPcName" value="{{ s.hostname[:15] }}" oninput="renderOemPreview()"></div>
          <div class="field"><label>Hãng / Đơn vị (OEM)</label><input type="text" id="isoOemName" value="{{ s.board_mfg }}" oninput="renderOemPreview()"></div>
          <div class="field"><label>Số điện thoại hỗ trợ</label><input type="text" id="isoPhone" value="" oninput="renderOemPreview()"></div>
          <div class="field"><label>Dòng máy / Bản dựng</label><input type="text" id="isoEdition" value="{{ s.os }}" oninput="renderOemPreview()"></div>
        </div>
        <div class="oem-preview">
          <div>
            <div style="font-weight:800;font-size:13px;color:var(--accent);" id="prevPc"></div>
            <div style="font-size:12px;color:var(--text-2);" id="prevOem"></div>
            <div style="font-size:11.5px;color:var(--muted);" id="prevEd"></div>
          </div>
          <button class="hw-btn primary" onclick="downloadCustomXml()">⬇ Tải XML Cấu Hình</button>
        </div>
      </div>
    </div>

    <div id="mod-lang" class="hidden">
      <div class="scard">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
          <div class="scard-title">🌐 NGÔN NGỮ WINDOWS &amp; BÀN PHÍM</div>
          <button class="hw-btn primary" onclick="loadLangInfo()">🔍 Kiểm Tra Ngôn Ngữ</button>
        </div>
        <div class="cmd-wrap">
          <button class="copy-btn" onclick="copyText('langOutput', this)">Copy</button>
          <div class="cmd-box" id="langOutput">Bấm "Kiểm Tra Ngôn Ngữ" để đọc cấu hình hiện tại...</div>
        </div>
      </div>
    </div>

    <div id="mod-multi-acc" class="hidden">
      <div class="scard">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <div class="scard-title">👤 ĐA TÀI KHOẢN NGƯỜI DÙNG HỆ THỐNG</div>
          <button class="hw-btn primary" onclick="loadLangInfo()">↻ Tải Danh Sách User</button>
        </div>
        <table class="tbl">
          <thead><tr><th>Tên tài khoản</th><th>Trạng thái</th><th>Lần đăng nhập cuối</th></tr></thead>
          <tbody id="userTableBody"><tr><td colspan="3">Bấm "Tải Danh Sách User"...</td></tr></tbody>
        </table>
      </div>
    </div>

    <div id="mod-backup" class="hidden">
      <div class="scard">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
          <div class="scard-title">💾 SAO LƯU - PHỤC HỒI WINDOWS &amp; RESTORE POINT</div>
          <button class="hw-btn primary" onclick="loadRestorePoints()">🔍 Kiểm Tra Restore Point</button>
        </div>
        <div class="cmd-wrap">
          <button class="copy-btn" onclick="copyText('restoreOutput', this)">Copy</button>
          <div class="cmd-box" id="restoreOutput">robocopy "C:\Users\%USERNAME%\Documents" "D:\Backup\Documents" /E /R:1 /W:1</div>
        </div>
      </div>
    </div>

    <div id="mod-office" class="hidden">
      <div class="scard">
        <div class="scard-title">📄 TIỆN ÍCH - SỬA LỖI - CÀI ĐẶT OFFICE</div>
        <div class="cmd-wrap">
          <button class="copy-btn" onclick="copyText('officeCmdBox', this)">Copy</button>
          <div class="cmd-box" id="officeCmdBox">Kiểm tra trạng thái Office (chạy CMD quyền Admin tại thư mục Office16):
cscript ospp.vbs /dstatus

Cài đặt Office qua Office Deployment Tool (ODT):
setup.exe /configure configuration.xml</div>
        </div>
      </div>
    </div>

    <div id="mod-activate" class="hidden">
      <div class="scard">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <div class="scard-title">🔑 KIỂM TRA TRẠNG THÁI BẢN QUYỀN WINDOWS (SLMGR)</div>
          <button class="hw-btn primary" onclick="checkLicense()">🔍 Kiểm Tra Ngay</button>
        </div>
        <div class="cmd-wrap">
          <button class="copy-btn" onclick="copyText('licenseOutput', this)">Copy</button>
          <div class="cmd-box" id="licenseOutput">Bấm "Kiểm Tra Ngay" để đọc thông tin bản quyền hệ điều hành...</div>
        </div>
      </div>
    </div>

    <div id="mod-bitlocker" class="hidden">
      <div class="scard">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
          <div class="scard-title">🔒 TẮT BITLOCKER - QUẢN LÝ EFS</div>
          <button class="hw-btn primary" onclick="loadBitlocker()">🔍 Kiểm Tra BitLocker</button>
        </div>
        <div class="cmd-wrap">
          <button class="copy-btn" onclick="copyText('bitlockerOutput', this)">Copy</button>
          <div class="cmd-box" id="bitlockerOutput">manage-bde -off C:</div>
        </div>
      </div>
    </div>

    <div id="mod-lan-printer" class="hidden">
      <div class="scard">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
          <div class="scard-title">🖨️ CÔNG CỤ KIỂM TRA &amp; SỬA LỖI MÁY IN MẠNG LAN</div>
          <button class="hw-btn primary" onclick="restartSpooler()">↻ Khởi Động Lại Print Spooler</button>
        </div>
        <div class="cmd-wrap">
          <button class="copy-btn" onclick="copyText('lanCmdBox', this)">Copy</button>
          <div class="cmd-box" id="lanCmdBox">reg add "HKLM\SYSTEM\CurrentControlSet\Control\Print" /v RpcAuthnLevelPrivacyEnabled /t REG_DWORD /d 0 /f
net stop spooler &amp;&amp; net start spooler</div>
        </div>
        <div style="display:flex;gap:8px;margin-top:12px;">
          <input type="text" id="pingHostInp" placeholder="Nhập IP máy in / máy chủ LAN (vd: 192.168.1.100)..." style="flex:1;padding:7px 10px;border:1px solid var(--border);border-radius:7px;background:var(--surface-soft);color:var(--text);">
          <button class="hw-btn primary" onclick="runLanPing()">📡 Ping Kiểm Tra</button>
        </div>
        <div class="cmd-box" id="pingOutput" style="margin-top:8px;">Kết quả Ping sẽ hiển thị tại đây...</div>
      </div>
    </div>

  </div>

  <footer class="statusbar">
    <span class="status-tab" id="statusTab">Check Cấu Hình - Test Phần Cứng</span>
    <span>{{ s.os }} • {{ s.hostname }}</span>
  </footer>
</main>

<script>
  const ARC_MAX = 169.65;
  const ARC_FULL = 226.2;
  let allDrivers = [];
  let curDrvCat = 'all';

  function setGauge(id, pct) {
    const el = document.getElementById(id);
    if (!el) return;
    const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
    el.style.strokeDasharray = `${((clamped / 100) * ARC_MAX).toFixed(1)} ${ARC_FULL}`;
  }

  function escHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
  }

  function copyText(elId, btn) {
    const txt = document.getElementById(elId)?.textContent || '';
    navigator.clipboard.writeText(txt).then(() => {
      const old = btn.textContent;
      btn.textContent = 'Đã copy';
      setTimeout(() => btn.textContent = old, 1200);
    });
  }

  function toggleDark() {
    const isDark = document.body.classList.toggle('dark');
    document.getElementById('themeBtn').textContent = isDark ? '☀️ Sáng' : '🌙 Tối';
  }

  let curZoom = 100;
  function setZoom(delta) {
    curZoom = Math.max(85, Math.min(115, curZoom + delta));
    document.getElementById('workspace').style.zoom = curZoom + '%';
    document.getElementById('zoomVal').textContent = curZoom + '%';
  }

  const curRes = document.getElementById('res-txt').textContent;
  if (curRes.startsWith('N/A')) {
    document.getElementById('res-txt').textContent = `${window.screen.width} x ${window.screen.height}`;
  }
  let latestPartitions = [];

  function openModule(el, modKey, title) {
    document.querySelectorAll('.m-item').forEach(i => i.classList.remove('active'));
    el.classList.add('active');
    document.getElementById('mainTitle').textContent = title;
    document.getElementById('statusTab').textContent = title;

    const allMods = [
      'mod-hw-check', 'mod-wsap', 'mod-driver', 'mod-os-migrate', 'mod-disk-analyzer',
      'mod-startup', 'mod-clean', 'mod-uninstall', 'mod-usb-boot', 'mod-custom-iso',
      'mod-lang', 'mod-multi-acc', 'mod-backup', 'mod-office', 'mod-activate',
      'mod-bitlocker', 'mod-lan-printer'
    ];
    allMods.forEach(id => document.getElementById(id).classList.add('hidden'));
    const target = document.getElementById('mod-' + modKey);
    if (target) target.classList.remove('hidden');

    if (modKey === 'disk-analyzer') runDiskScan();
    else if (modKey === 'clean') scanJunk();
    else if (modKey === 'startup') loadProcs();
    else if (modKey === 'driver' && !allDrivers.length) loadDriversDetail();
    else if (modKey === 'uninstall') loadApps();
    else if (modKey === 'os-migrate' || modKey === 'usb-boot') populateDriveSelects();
    else if (modKey === 'custom-iso') renderOemPreview();
    else if (modKey === 'lang' || modKey === 'multi-acc') loadLangInfo();
    else if (modKey === 'backup') loadRestorePoints();
    else if (modKey === 'activate') checkLicense();
    else if (modKey === 'bitlocker') loadBitlocker();
  }

  function switchSubTab(el, subId) {
    document.querySelectorAll('.stab').forEach(t => t.classList.remove('active'));
    el.classList.add('active');
    ['sub-overview', 'sub-sensors', 'sub-test'].forEach(id => document.getElementById(id).classList.add('hidden'));
    document.getElementById(subId).classList.remove('hidden');
  }

  /* ===== DRIVER 3-COLUMN LOGIC ===== */
  const DRV_CATS = [
    { key: 'all',     label: '📋 Tất cả thiết bị' },
    { key: 'missing', label: '⚠️ Thiếu Driver' },
    { key: 'chipset', label: '🧩 Chipset & Main' },
    { key: 'vga',     label: '🎮 Đồ họa VGA' },
    { key: 'audio',   label: '🔊 Âm thanh' },
    { key: 'net',     label: '🌐 Mạng LAN/WiFi' },
    { key: 'bt',      label: '📶 Bluetooth' },
    { key: 'usb',     label: '🔌 USB & Camera' },
    { key: 'input',   label: '⌨️ Touchpad & KB' },
    { key: 'ports',   label: '🔗 Cổng COM/LPT' },
    { key: 'other',   label: '📦 Thiết bị khác' },
  ];

  function setDrvStep(n) {
    for (let i = 1; i <= 4; i++) {
      const el = document.getElementById('st-' + i);
      if (!el) continue;
      el.classList.remove('done', 'active');
      if (i < n) el.classList.add('done');
      else if (i === n) el.classList.add('active');
    }
  }

  async function loadDriversDetail() {
    setDrvStep(1);
    document.getElementById('drvStateMain').textContent = 'Đang quét thiết bị...';
    document.getElementById('drvListBody').innerHTML = '<div style="padding:20px;text-align:center;color:var(--muted);">Đang đọc danh sách thiết bị PnP &amp; HWID...</div>';
    try {
      const res = await fetch('/api/drivers_detail');
      setDrvStep(2);
      const d = await res.json();
      allDrivers = d.devices || [];
      setDrvStep(3);

      const total = d.total || 0;
      const miss = d.missing || 0;
      const pct = total ? Math.round(((total - miss) / total) * 100) : 100;

      document.getElementById('drvRing').style.setProperty('--pct', pct);
      document.getElementById('drvRingTxt').textContent = pct + '%';
      document.getElementById('drvTotalBadge').textContent = `${total} thiết bị`;
      document.getElementById('drvMissBadge').textContent = `${miss} thiếu`;
      document.getElementById('drvStateMain').textContent = miss > 0 ? `${miss} thiết bị thiếu driver` : 'Đã đủ toàn bộ driver';
      document.getElementById('drvStateSub').textContent = `Đã khớp ${total - miss}/${total} thiết bị hoạt động`;

      renderDriverCats();
      renderDriverList();
      setDrvStep(4);
      document.getElementById('st-4').classList.add('done');
    } catch (e) {
      document.getElementById('drvListBody').innerHTML = '<div style="padding:20px;text-align:center;color:#f87171;">Lỗi khi quét danh sách thiết bị.</div>';
    }
  }

  function renderDriverCats() {
    const counts = { all: allDrivers.length, missing: 0 };
    allDrivers.forEach(x => {
      if (x.status === 'missing') counts.missing++;
      counts[x.cat] = (counts[x.cat] || 0) + 1;
    });
    document.getElementById('drvCatList').innerHTML = DRV_CATS.map(c => {
      const cnt = counts[c.key] || 0;
      const act = curDrvCat === c.key ? 'active' : '';
      const red = (c.key === 'missing' && cnt > 0) ? 'red' : '';
      return `<div class="drv-cat-item ${act}" onclick="selectDrvCat('${c.key}', '${c.label}')">
        <span>${c.label}</span><span class="drv-badge ${red}">${cnt}</span>
      </div>`;
    }).join('');
  }

  function selectDrvCat(cat, label) {
    curDrvCat = cat;
    document.getElementById('drvListTitle').textContent = label.replace(/^[^\s]+\s/, '');
    renderDriverCats();
    renderDriverList();
  }

  function renderDriverList() {
    const q = (document.getElementById('drvSearchInp').value || '').toLowerCase().trim();
    const list = allDrivers.filter(x => {
      if (curDrvCat === 'missing' && x.status !== 'missing') return false;
      if (curDrvCat !== 'all' && curDrvCat !== 'missing' && x.cat !== curDrvCat) return false;
      if (q && !(x.name.toLowerCase().includes(q) || x.hwid.toLowerCase().includes(q) || x.mfg.toLowerCase().includes(q))) return false;
      return true;
    });
    const body = document.getElementById('drvListBody');
    if (!list.length) {
      body.innerHTML = '<div style="padding:20px;text-align:center;color:var(--muted);">Không có thiết bị nào khớp bộ lọc.</div>';
      return;
    }
    body.innerHTML = list.map(x => {
      const isMiss = x.status === 'missing';
      const sub = isMiss ? `Thiếu driver • ${escHtml(x.mfg)}` : `v${escHtml(x.ver)} • ${escHtml(x.mfg)}${x.date ? ' (' + escHtml(x.date) + ')' : ''}`;
      return `<div class="drv-row ${isMiss ? 'missing-row' : ''}">
        <input type="checkbox" ${isMiss ? 'checked' : ''}>
        <div style="overflow:hidden;">
          <div style="font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="${escHtml(x.name)}">${escHtml(x.name)}</div>
          <div style="font-size:10.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${sub}</div>
        </div>
        <div style="font-size:11px;color:var(--text-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escHtml(x.cls)}</div>
        <div class="hwid-pill" title="${escHtml(x.hwid)}">${escHtml(x.hwid)}</div>
        <div class="st-pill ${isMiss ? 'miss' : 'ok'}">${isMiss ? '● Thiếu driver' : '● Đã có driver'}</div>
      </div>`;
    }).join('');
  }

  async function backupDrivers() {
    if (!confirm('Sao lưu toàn bộ driver bên thứ 3 ra thư mục Desktop?')) return;
    document.getElementById('drvActionLog').textContent = 'Đang sao lưu driver (có thể mất 15-30s)...';
    const res = await fetch('/api/driver/backup', { method: 'POST' });
    const d = await res.json();
    document.getElementById('drvActionLog').textContent = d.msg;
    alert(d.msg);
  }

  async function openDevMgmt() {
    const res = await fetch('/api/driver/open_devmgmt', { method: 'POST' });
    const d = await res.json();
    document.getElementById('drvActionLog').textContent = d.msg;
  }

  async function installInfPrompt() {
    const p = prompt('Nhập đường dẫn đầy đủ tới file .INF cần cài đặt:');
    if (!p) return;
    document.getElementById('drvActionLog').textContent = 'Đang cài đặt file INF...';
    const res = await fetch('/api/driver/install_inf', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ inf_path: p })
    });
    const d = await res.json();
    document.getElementById('drvActionLog').textContent = d.msg;
    alert(d.msg);
  }

  function exportHwidTxt() {
    if (!allDrivers.length) return alert('Hãy quét thiết bị trước.');
    const txt = allDrivers.map(d => `[${d.status.toUpperCase()}] ${d.name} | ${d.cls} | v${d.ver} | ${d.hwid}`).join('\n');
    const blob = new Blob([txt], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = 'DanhSach_HWID_Drivers.txt'; a.click();
    URL.revokeObjectURL(url);
  }

  /* ===== OTHER MODULES ===== */
  function populateDriveSelects() {
    const opts = latestPartitions.map(p => `<option value="${escHtml(p.device)}">${escHtml(p.label)} - Trống ${p.free_gb} GB</option>`).join('');
    const s1 = document.getElementById('migSrc');
    const s2 = document.getElementById('migDst');
    const s3 = document.getElementById('usbDriveSel');
    if (s1 && s2 && opts) { s1.innerHTML = opts; s2.innerHTML = opts; buildMigrateCmd(); }
    if (s3 && opts) { s3.innerHTML = opts; buildUsbCmd(); }
  }

  function buildMigrateCmd() {
    const src = document.getElementById('migSrc')?.value || 'C:\\';
    const dst = document.getElementById('migDst')?.value || 'D:\\';
    document.getElementById('migCmdBox').textContent = `robocopy "${src}" "${dst}OS_Backup" /MIR /XJ /R:1 /W:1 /XD "$Recycle.Bin" "System Volume Information"`;
  }

  function buildUsbCmd() {
    const drv = document.getElementById('usbDriveSel')?.value || 'E:\\';
    const iso = document.getElementById('isoPathInp')?.value || 'D:\\ISO\\Win11.iso';
    document.getElementById('usbCmdBox').textContent = `Mount-DiskImage -ImagePath "${iso}"\nGet-Volume -DriveLetter "${drv[0]}"`;
  }

  function renderOemPreview() {
    const pc = document.getElementById('isoPcName').value || '';
    const oem = document.getElementById('isoOemName').value || '';
    const ph = document.getElementById('isoPhone').value || '';
    const ed = document.getElementById('isoEdition').value || '';
    document.getElementById('prevPc').textContent = `Computer name: ${pc}`;
    document.getElementById('prevOem').textContent = `Manufacturer: ${oem}${ph ? ' • Support: ' + ph : ''}`;
    document.getElementById('prevEd').textContent = `OS/Edition: ${ed}`;
  }

  async function downloadCustomXml() {
    const res = await fetch('/api/generate_unattend', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        pc_name: document.getElementById('isoPcName').value,
        user_name: 'Administrator',
        oem_mfg: document.getElementById('isoOemName').value,
        oem_phone: document.getElementById('isoPhone').value,
        edition: document.getElementById('isoEdition').value,
        bypass_nro: true
      })
    });
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = 'autounattend.xml'; a.click();
    URL.revokeObjectURL(url);
  }

  const rows = [
    ['Escape','F1','F2','F3','F4','F5','F6','F7','F8','F9','F10','F11','F12'],
    ['Backquote','Digit1','Digit2','Digit3','Digit4','Digit5','Digit6','Digit7','Digit8','Digit9','Digit0','Minus','Equal','Backspace'],
    ['Tab','KeyQ','KeyW','KeyE','KeyR','KeyT','KeyY','KeyU','KeyI','KeyO','KeyP','BracketLeft','BracketRight','Backslash'],
    ['CapsLock','KeyA','KeyS','KeyD','KeyF','KeyG','KeyH','KeyJ','KeyK','KeyL','Semicolon','Quote','Enter'],
    ['ShiftLeft','KeyZ','KeyX','KeyC','KeyV','KeyB','KeyN','KeyM','Comma','Period','Slash','ShiftRight'],
    ['ControlLeft','MetaLeft','AltLeft','Space','AltRight','ControlRight']
  ];
  const kbd = document.getElementById('kbdContainer');
  rows.forEach(r => {
    const div = document.createElement('div');
    div.className = 'kbd-row';
    r.forEach(code => {
      const k = document.createElement('div');
      k.className = 'key'; k.id = 'k-' + code;
      k.textContent = code.replace('Key','').replace('Digit','').replace('Left','').replace('Right','');
      if (code === 'Space') k.style.minWidth = '220px';
      div.appendChild(k);
    });
    kbd.appendChild(div);
  });
  window.addEventListener('keydown', e => {
    const el = document.getElementById('k-' + e.code);
    if (el) el.classList.add('pressed');
  });
  function resetKeys() { document.querySelectorAll('.key').forEach(k => k.classList.remove('pressed')); }

  let mL = 0, mR = 0, mM = 0, mW = 0, moveCount = 0;
  const mz = document.getElementById('mouseZone');
  mz.addEventListener('mousedown', e => {
    if (e.button === 0) mL++; else if (e.button === 2) mR++; else if (e.button === 1) mM++;
    document.getElementById('mouseStats').textContent = `Trái: ${mL} • Phải: ${mR} • Giữa: ${mM} • Cuộn: ${mW}`;
  });
  mz.addEventListener('wheel', () => {
    mW++;
    document.getElementById('mouseStats').textContent = `Trái: ${mL} • Phải: ${mR} • Giữa: ${mM} • Cuộn: ${mW}`;
  });
  mz.addEventListener('mousemove', () => { moveCount++; });
  setInterval(() => { document.getElementById('mouseHz').textContent = (moveCount * 2) + ' Hz'; moveCount = 0; }, 500);

  async function runDiskScan() {
    const p = document.getElementById('scanPathInput').value;
    document.getElementById('scanResultBody').innerHTML = '<tr><td colspan="4">Đang quét dung lượng...</td></tr>';
    const res = await fetch('/api/scan_disk?path=' + encodeURIComponent(p));
    const data = await res.json();
    if (data.path && !p) document.getElementById('scanPathInput').value = data.path;
    const tbody = document.getElementById('scanResultBody');
    if (!data.items || !data.items.length) {
      tbody.innerHTML = `<tr><td colspan="4">${escHtml(data.error || 'Không tìm thấy dữ liệu')}</td></tr>`; return;
    }
    tbody.innerHTML = data.items.map(i => `
      <tr><td><b>${escHtml(i.name)}</b></td><td>${escHtml(i.type)}</td>
      <td style="color:var(--accent);font-weight:700;">${i.size_mb} MB</td>
      <td style="color:var(--muted);font-size:11px;">${escHtml(i.path)}</td></tr>`).join('');
  }

  async function scanJunk() {
    const res = await fetch('/api/junk/scan');
    const d = await res.json();
    document.getElementById('junkSummary').textContent = `Tổng rác phát hiện: ${d.total_mb} MB`;
    document.getElementById('junkTableBody').innerHTML = (d.items || []).map(i => `
      <tr><td><b>${escHtml(i.label)}</b></td><td>${escHtml(i.path)}</td><td>${i.files}</td><td><b>${i.size_mb} MB</b></td></tr>`).join('');
  }

  async function cleanJunk() {
    if (!confirm('Xóa các tệp tạm trong thư mục rác đã quét?')) return;
    const res = await fetch('/api/junk/clean', { method: 'POST' });
    const d = await res.json();
    alert(`Đã xóa ${d.deleted} mục, giải phóng ~${d.freed_mb} MB.`);
    scanJunk();
  }

  async function loadProcs() {
    const res = await fetch('/api/processes');
    const d = await res.json();
    document.getElementById('procTableBody').innerHTML = (d.processes || []).map(p => `
      <tr><td>${p.pid}</td><td><b>${escHtml(p.name)}</b></td><td>${p.mem_mb} MB</td><td>${p.cpu_pct}%</td>
      <td><button class="hw-btn danger" data-pid="${p.pid}" data-name="${escHtml(p.name)}" onclick="killProc(this.dataset.pid, this.dataset.name)">Dừng</button></td></tr>`).join('');
  }

  async function killProc(pid, name) {
    if (!confirm(`Dừng tiến trình ${name} (PID ${pid})?`)) return;
    const res = await fetch('/api/processes/kill', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pid: Number(pid) })
    });
    const d = await res.json();
    alert(d.msg); loadProcs();
  }

  async function loadApps() {
    document.getElementById('appTableBody').innerHTML = '<tr><td colspan="3">Đang đọc danh sách phần mềm...</td></tr>';
    const res = await fetch('/api/apps');
    const d = await res.json();
    if (!d.apps || !d.apps.length) {
      document.getElementById('appTableBody').innerHTML = '<tr><td colspan="3">Không có dữ liệu hoặc chỉ hỗ trợ trên Windows.</td></tr>'; return;
    }
    document.getElementById('appTableBody').innerHTML = d.apps.map(a => `
      <tr><td><b>${escHtml(a.name)}</b></td><td>${escHtml(a.version || '-')}</td><td>${escHtml(a.publisher || '-')}</td></tr>`).join('');
  }

  async function loadLangInfo() {
    const res = await fetch('/api/lang_users');
    const d = await res.json();
    const el = document.getElementById('langOutput');
    if (el) el.textContent = `Python Locale: ${d.python_locale}\n\nSystem Locale:\n${d.win_system_locale}\n\nUser Languages:\n${d.win_user_languages}`;
    const ub = document.getElementById('userTableBody');
    if (ub) {
      ub.innerHTML = (d.local_users || []).length
        ? d.local_users.map(u => `<tr><td><b>${escHtml(u.Name)}</b></td><td>${u.Enabled ? 'Bật' : 'Tắt'}</td><td>${escHtml(u.LastLogon || '-')}</td></tr>`).join('')
        : '<tr><td colspan="3">Không đọc được danh sách local user.</td></tr>';
    }
  }

  async function loadRestorePoints() {
    const res = await fetch('/api/restore_points');
    const d = await res.json();
    document.getElementById('restoreOutput').textContent = `robocopy "C:\\Users\\%USERNAME%\\Documents" "D:\\Backup\\Documents" /E /R:1 /W:1\n\nDanh sách System Restore Point:\n${d.output}`;
  }

  async function loadBitlocker() {
    const res = await fetch('/api/bitlocker');
    const d = await res.json();
    document.getElementById('bitlockerOutput').textContent = d.output;
  }

  async function restartSpooler() {
    const res = await fetch('/api/lan/restart_spooler', { method: 'POST' });
    const d = await res.json();
    alert(d.msg);
  }

  async function runLanPing() {
    const host = document.getElementById('pingHostInp').value.trim();
    if (!host) return;
    document.getElementById('pingOutput').textContent = 'Đang ping ' + host + '...';
    const res = await fetch('/api/lan/ping', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ host })
    });
    const d = await res.json();
    document.getElementById('pingOutput').textContent = d.output;
  }

  async function downloadUnattend() {
    const res = await fetch('/api/generate_unattend', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        pc_name: document.getElementById('xmlPcName').value,
        user_name: document.getElementById('xmlUserName').value,
        oem_mfg: document.getElementById('xmlOemMfg').value,
        edition: document.getElementById('xmlEdition').value,
        bypass_nro: document.getElementById('xmlBypassNro').checked
      })
    });
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = 'autounattend.xml'; a.click();
    URL.revokeObjectURL(url);
  }

  async function checkLicense() {
    document.getElementById('licenseOutput').textContent = 'Đang kiểm tra bản quyền...';
    const res = await fetch('/api/license_check');
    const d = await res.json();
    document.getElementById('licenseOutput').textContent = d.detail;
  }

  async function updateMetrics() {
    try {
      const res = await fetch('/api/metrics');
      const d = await res.json();
      latestPartitions = d.partitions || [];

      document.getElementById('liveClock').textContent = d.clock;
      setGauge('g-cpu', d.cpu_pct);
      document.getElementById('t-cpu').textContent = d.cpu_pct + '%';

      setGauge('g-ram', d.ram_pct);
      document.getElementById('t-ram').textContent = d.ram_pct + '%';
      document.getElementById('ram-free-txt').textContent = `Còn trống ${d.ram_free_gb} / ${d.ram_total_gb} GB`;
      document.getElementById('ram-used-row').textContent = `${d.ram_used_gb} GB (${d.ram_pct}%)`;

      if (d.temp_c !== null && d.temp_c !== undefined) {
        setGauge('g-temp', Math.min(d.temp_c, 100));
        document.getElementById('t-temp').textContent = d.temp_c + '°C';
        document.getElementById('temp-lbl').textContent = d.temp_c > 85 ? 'Nhiệt độ cao' : 'Bình thường';
      } else {
        setGauge('g-temp', 0);
        document.getElementById('t-temp').textContent = 'N/A';
        document.getElementById('temp-lbl').textContent = 'Cảm biến không khả dụng';
      }

      setGauge('g-disk', d.disk_c_pct);
      document.getElementById('t-disk').textContent = d.disk_c_pct + '%';
      document.getElementById('disk-cap-txt').textContent = `${d.disk_c_used_gb} / ${d.disk_c_total_gb} GB`;

      document.getElementById('t-io').textContent = d.disk_rw_mbs;
      setGauge('g-io', Math.min(d.disk_rw_mbs * 2, 100));

      document.getElementById('t-net').textContent = d.down_mbps;
      setGauge('g-net', Math.min(d.down_mbps * 4, 100));
      document.getElementById('net-detail-txt').textContent = `↓ ${d.down_mbps} Mbps • ↑ ${d.up_kbps} Kbps`;

      document.getElementById('driveContainer').innerHTML = latestPartitions.map(p => {
        const clr = p.percent > 85 ? '#ef4444' : (p.percent > 68 ? '#ea580c' : '#10b981');
        return `
          <div class="d-row">
            <div class="d-name" title="${escHtml(p.label)}">${escHtml(p.label)}</div>
            <div>
              <div class="d-bar"><div class="d-fill" style="width:${p.percent}%;background:${clr}"></div></div>
              <div class="d-info">${p.percent}% • Trống ${p.free_gb} / ${p.total_gb} GB</div>
            </div>
          </div>`;
      }).join('');

      const coreRows = d.per_core.map((v, idx) => `<tr><td>CPU Core #${idx} Usage</td><td><b>${v}%</b></td><td>Hoạt động</td></tr>`).join('');
      document.getElementById('sensorTableBody').innerHTML = `
        <tr><td>Total CPU Usage</td><td><b>${d.cpu_pct}%</b></td><td>Realtime</td></tr>
        <tr><td>Physical Memory Used</td><td><b>${d.ram_used_gb} / ${d.ram_total_gb} GB (${d.ram_pct}%)</b></td><td>Realtime</td></tr>
        <tr><td>CPU / System Temperature</td><td><b>${d.temp_c !== null ? d.temp_c + '°C' : 'N/A'}</b></td><td>${d.temp_c !== null ? 'Có dữ liệu' : 'Không phơi bày qua OS'}</td></tr>
        ${coreRows}`;
    } catch (e) {}
  }

  updateMetrics();
  setInterval(updateMetrics, 1500);
</script>
</body>
</html>
"""


@app.route("/")
def index():
    return render_template_string(HTML, s=get_static_sys())


if __name__ == "__main__":
    url = "http://127.0.0.1:5000"
    print(f"Đang quét và chạy giao diện Web tại: {url}")
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=5000, debug=False)
