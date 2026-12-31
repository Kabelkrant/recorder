"""Gemeenschappelijke regels voor de Docker-omgeving en de webinterface."""
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


LAN = tuple(map(IPv4Network, ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
NAMES = {
    "host": "HUMAX_HOST", "ftpPort": "HUMAX_PORT", "pin": "HUMAX_PIN",
    "activeIp": "FTP_ACTIVE_IP",
    "layout": "FOLDER_LAYOUT",
    "bind": "WEB_BIND", "port": "WEB_PORT", "access": "WEB_ACCESS_CODE",
    "timezone": "TZ", "windows": "SYNC_WINDOWS", "minutes": "MANUAL_SYNC_MINUTES",
    "cleanup": "AUTO_DELETE", "days": "RETENTION_DAYS", "encoder": "QUICK_SYNC",
    "speed": "PROXY_SPEED", "audio": "PROXY_AUDIO", "intel": "INTEL_PREFERENCE",
}
VIDEO = {"encoder", "speed", "audio", "intel"}
DEFAULTS = {
    "host": "", "ftpPort": 21, "activeIp": "", "bind": "auto", "port": 8045,
    "timezone": "Europe/Amsterdam", "windows": [["01:00", "02:00"]],
    "minutes": 60, "cleanup": False, "days": 7, "encoder": "cpu",
    "speed": 0, "audio": "auto", "intel": "qsv",
    "layout": "YYYY-MM-DD",
}
RANGES = {"ftpPort": (1, 65535), "port": (1024, 65535), "days": (1, 3650), "minutes": (2, 1440)}
SECRETS = {"access", "pin"}


def valid_windows(windows):
    if not isinstance(windows, list) or len(windows) > 24:
        return False
    for pair in windows:
        if not isinstance(pair, list) or len(pair) != 2 or not all(
                isinstance(t, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", t) for t in pair):
            return False
    last = ""
    for start, end in sorted(windows):
        if start >= end or start < last:
            return False
        last = end
    return True


def validate(key, value):
    if key in RANGES:
        low, high = RANGES[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{NAMES[key]}: kies een geheel getal van {low} t/m {high}.")
        return
    if key == "windows":
        if not valid_windows(value):
            raise ValueError("SYNC_WINDOWS: kies niet-overlappende tijdvakken binnen één dag.")
        return
    if key == "cleanup" and type(value) is bool:
        return
    if key == "speed" and type(value) is int and value in (0, 1, 2, 4):
        return
    if isinstance(value, str):
        if key == "audio" and value in ("auto", "fast", "standard"):
            return
        if key == "intel" and value in ("qsv", "vaapi"):
            return
        if key == "layout" and value in ("YYYY-MM-DD", "YYYY/MM/DD", "YYYY-MM", "flat", "legacy"):
            return
        if (key == "activeIp" and not value) or (key == "bind" and value == "auto"):
            return
        if key == "encoder" and value in ("cpu", "auto", "required"):
            return
        if key == "pin" and re.fullmatch("[0-9]{4}", value):
            return
        if key == "access" and re.fullmatch(r"[!-~]{24,128}", value):
            return
        if key == "timezone":
            try:
                ZoneInfo(value)
                return
            except (ValueError, ZoneInfoNotFoundError, OSError):
                raise ValueError("TZ: gebruik een geldige tijdzone, bijvoorbeeld Europe/Amsterdam.") from None
        if key in ("host", "bind", "activeIp"):
            try:
                addr = IPv4Address(value)
            except ValueError:
                pass
            else:
                networks = LAN if key == "bind" else LAN[1:]
                if any(addr in network for network in networks):
                    return
            raise ValueError(f"{NAMES[key]}: gebruik een intern IPv4-adres.")
    raise ValueError(f"Ongeldige waarde voor {NAMES[key]}.")


def environment(env):
    values, locks = {}, {}
    for key, name in NAMES.items():
        file_name = name + "_FILE"
        if key in SECRETS and file_name in env:
            if name in env:
                raise ValueError(f"Gebruik {name} of {file_name}, niet beide.")
            name = file_name
            try:
                value = Path(env[name]).read_text(encoding="ascii").rstrip("\r\n")
            except (OSError, UnicodeError, ValueError):
                raise ValueError(f"{name}: bestand niet leesbaar.") from None
        elif name in env:
            value = env[name]
        else:
            continue
        if (key in RANGES or key == "speed") and re.fullmatch("[0-9]{1,5}", value):
            value = int(value)
        if key == "encoder":
            modes = {"true": "auto", "false": "cpu", "required": "required"}
            if value.lower() not in modes:
                raise ValueError(f"{name}: gebruik true, false of required.")
            value = modes[value.lower()]
        if key == "cleanup":
            if value.lower() not in ("true", "false"):
                raise ValueError(f"{name}: gebruik true of false.")
            value = value.lower() == "true"
        if key == "windows":
            value = [] if value.lower() == "off" else [s.strip().split("-") for s in value.split(",")]
        validate(key, value)
        values[key], locks[key] = value, name
    return values, locks


def apply_timezone(zone):
    os.environ["TZ"] = zone
    time.tzset()


def listener(options):
    bind = options["bind"]
    if bind == "auto":
        # Bridge: Docker bepaalt het gepubliceerde adres. Host: alleen lokaal,
        # tenzij de beheerder een specifiek LAN-adres heeft opgegeven.
        bind = "0.0.0.0" if options["activeIp"] else "127.0.0.1"
    return bind, options["port"]


# Leg de expliciete variabelen vast voordat het proces zelf TZ instelt.
OVERRIDES, LOCKS = environment(os.environ)
