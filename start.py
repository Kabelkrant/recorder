"""Neem bij starten als root de eigenaar van de configuratiemap over."""
import os
from pathlib import Path
import sys


def use_config_owner(config):
    if os.getuid() != 0:
        return
    owner = config.stat()
    if owner.st_uid == 0:
        sys.exit("Maak /config vooraf aan als gewone gebruiker of stel user: UID:GID in Compose in.")
    # Docker geeft group_add door als aanvullende groepen. De DSM-groepen
    # van de eigenaar worden bij setuid() niet automatisch opgezocht.
    groups = set(os.getgroups())
    for device in (Path("/dev/dri/renderD128"), Path("/dev/dri/card0")):
        if device.exists():
            groups.add(device.stat().st_gid)
    groups.discard(0)
    os.setgroups(sorted(groups))
    os.setgid(owner.st_gid)
    os.setuid(owner.st_uid)


def check_access(folder):
    rights = ((os.R_OK, "lezen"), (os.W_OK, "schrijven"), (os.X_OK, "betreden"))
    missing = [name for mode, name in rights if not os.access(folder, mode)]
    if missing:
        sys.exit(f"Onvoldoende toegang tot {folder}: {', '.join(missing)} niet toegestaan "
                 f"(UID={os.getuid()}, GID={os.getgid()}, extra groepen={os.getgroups()}). "
                 "Controleer de mapkoppeling en de rechten van deze gebruiker of een groep via group_add.")


if __name__ == "__main__":
    use_config_owner(Path("/config"))
    check_access(Path("/config"))
    check_access(Path("/data"))
    os.execv(sys.executable, [sys.executable, "/app/server.py"])
