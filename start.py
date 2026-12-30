"""Neem bij starten als root de eigenaar van de configuratiemap over."""
import os
from pathlib import Path
import sys


if __name__ == "__main__":
    config = Path("/config")
    owner = config.stat()
    if os.getuid() == 0:
        if owner.st_uid == 0:
            sys.exit("Maak /config vooraf aan als gewone gebruiker of stel user: UID:GID in Compose in.")
        devices = [Path("/dev/dri/renderD128"), Path("/dev/dri/card0")]
        groups = {device.stat().st_gid for device in devices if device.exists()}
        os.setgroups(sorted(groups))
        os.setgid(owner.st_gid)
        os.setuid(owner.st_uid)
    for folder in (config, Path("/data")):
        if not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
            sys.exit(f"Geef de eigenaar van /config lees- en schrijfrechten in {folder}.")
    os.execv(sys.executable, [sys.executable, "/app/server.py"])
