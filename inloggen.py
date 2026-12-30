"""Bewaar de FTP-aanmelding uitsluitend lokaal bij de uitvoerende gebruiker."""
import getpass
import json
import os
import sys
from pathlib import Path

CONFIG = Path.home() / ".config" / "humax-sync" / "ftp.json"

if __name__ == "__main__":
    if not sys.stdin.isatty():
        raise SystemExit("Voer dit uit in een interactieve terminal.")
    os.umask(0o077)
    CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    user = input("FTP-gebruikersnaam: ")
    password = getpass.getpass("FTP-wachtwoord: ")
    if not user or not password or any(c in user + password for c in "\r\n\0"):
        raise SystemExit("Ongeldige invoer.")
    with CONFIG.open("x") as stream:
        json.dump([user, password], stream)
    print("Lokaal opgeslagen. Aanmelding nog niet getest.")
