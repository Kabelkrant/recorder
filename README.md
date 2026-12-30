# Recorder

Nederlandstalige videobibliotheek voor de **Humax iHDR-5200C**. Recorder
kopieert opnames via actieve FTP naar je NAS, ordent ze op opnamedatum en
maakt automatisch een lichte MP4-versie voor de browser.

**Bèta · Linux amd64 en arm64 · Docker Compose · Lokale HTTP-interface**

- [Installatie, beveiliging en updates](INSTALLATIE.md)
- [Docker Compose voor CPU](docker-compose.yml) · [Docker Compose voor Intel Quick Sync](docker-compose.qsv.yml)
- [Versies en vastgezette Compose-bestanden](https://github.com/Kabelkrant/recorder/releases)
- [Container op GHCR](https://github.com/Kabelkrant/recorder/pkgs/container/recorder)

## Functies

- Meerdere dagelijkse tijdvakken of handmatig synchroniseren.
- Opnames zoeken, sorteren, filteren, afspelen en vergrendelen.
- H.264 op 360p met AAC, miniaturen en optionele Intel Quick Sync-encoding.
- Originele `.ts` voor VLC en de kleinere `.mp4` afzonderlijk downloaden.
- Logboek en ingebouwde diagnose voor FTP, opslag en video-encoding.
- Optioneel lokaal opruimen nadat een opname minstens zeven dagen op de
  Humax ontbreekt. Dit staat standaard uit. Vergrendelde opnames blijven staan.

## Docker Compose

Recorder biedt HTTP op het lokale netwerk. Een reverse proxy is optioneel.
Gebruik een vertrouwd netwerk: HTTP en de FTP-verbinding zijn onversleuteld.
Stel de dienst niet rechtstreeks bloot aan internet.

1. Maak als gewone gebruiker een projectmap met de submappen `data` en
   `config`. Houd `config` privé.
2. Sla **één** van de twee voorbeelden op als `docker-compose.yml` in de
   projectmap. Pas `HUMAX_HOST` en `WEB_BIND` aan. Het eerste is het adres
   van de tuner, het tweede dat van de Docker-server.
3. Begin met de CPU-versie als je geen Intel-gpu wilt gebruiken. FFmpeg
   maakt de proxy’s dan met de software-encoder `libx264`.

[Download het CPU-voorbeeld](https://raw.githubusercontent.com/Kabelkrant/recorder/main/docker-compose.yml)

```yaml
services:
  recorder:
    image: ghcr.io/kabelkrant/recorder:beta
    restart: unless-stopped
    network_mode: host
    init: true
    stop_grace_period: 30s
    environment:
      HUMAX_HOST: "192.168.1.50"  # IP van de Humax
      WEB_BIND: "192.168.1.20"    # LAN-IP van de Docker-server
      WEB_PORT: "8045"
      TZ: "Europe/Amsterdam"
    volumes:
      - ./data:/data
      - ./config:/config
    read_only: true
    tmpfs:
      - /tmp:size=64m,mode=1777
    cap_drop: [ALL]
    cap_add: [SETUID, SETGID]
    security_opt:
      - no-new-privileges:true
    logging:
      driver: json-file
      options:
        max-size: "5m"
        max-file: "3"
```

Start vanuit de projectmap:

```sh
docker compose pull
docker compose up -d
```

Open `http://192.168.1.20:8045` met je eigen serveradres. Log in met
de automatisch aangemaakte code uit `config/toegangscode.txt`. Vul de
FTP-pincode van de tuner apart in bij **Instellingen → Algemeen**.
Zet de Humax aan en kies **Nu synchroniseren**.

**Synology:** gebruik hetzelfde bestand via **Container Manager → Project →
Maken**. De [installatiehandleiding](INSTALLATIE.md) beschrijft de mappen,
de eerste aanmelding en het bijwerken.

## Intel Quick Sync

Voor hardware-encoding op een Linux-server met ondersteunde Intel-gpu
geef je de container toegang tot het renderapparaat. Controleer vooraf of
`/dev/dri/renderD128` op de host bestaat en bij de Intel-gpu hoort. Ontbreekt
het apparaat, kies dan het CPU-voorbeeld: Docker kan een container met een
ontbrekende apparaatkoppeling niet starten.

[Download het volledige Quick Sync-voorbeeld](https://raw.githubusercontent.com/Kabelkrant/recorder/main/docker-compose.qsv.yml)

```yaml
services:
  recorder:
    image: ghcr.io/kabelkrant/recorder:beta
    restart: unless-stopped
    network_mode: host
    init: true
    stop_grace_period: 30s
    environment:
      HUMAX_HOST: "192.168.1.50"  # IP van de Humax
      WEB_BIND: "192.168.1.20"    # LAN-IP van de Docker-server
      WEB_PORT: "8045"
      TZ: "Europe/Amsterdam"
    volumes:
      - ./data:/data
      - ./config:/config
    devices:
      - /dev/dri/renderD128:/dev/dri/renderD128
    read_only: true
    tmpfs:
      - /tmp:size=64m,mode=1777
    cap_drop: [ALL]
    cap_add: [SETUID, SETGID]
    security_opt:
      - no-new-privileges:true
    logging:
      driver: json-file
      options:
        max-size: "5m"
        max-file: "3"
```

1. Start de container. Ga naar **Instellingen → Videoconversie**.
2. Klik op **Videotest starten**. De test maakt een korte 360p-video op
   de CPU en probeert hetzelfde via Quick Sync. Hiervoor mag de tuner uit staan.
3. Schakel **Intel Quick Sync gebruiken** in en sla de videoinstellingen op.

Recorder gebruikt vanaf de volgende conversie `h264_qsv`. Als de gpu
ontoegankelijk is of de hardware-encoding mislukt, neemt de CPU het over.
Het logboek vermeldt de gebruikte encoder. Bestaande MP4’s blijven behouden.
Decoderen, schalen en de-interlacing gebeuren op de CPU.

## Updates

Het voorbeeld volgt `ghcr.io/kabelkrant/recorder:beta`. Gebruik een vaste
versie uit een release voor voorspelbare upgrades. Maak voor updates een
back-up van de opnames en de instellingen.

## Compatibiliteit

De FTP-implementatie is getest met de iHDR-5200C. De tuner moet aanstaan
en het IP-adres van de NAS kunnen bereiken. De software ondersteunt geen
ontsleuteling. Gebruik alleen opnames die je mag kopiëren. Andere modellen
en andere FTP-lijstformaten zijn niet getest. De container gebruikt
Linux-hostnetwerk voor actieve FTP. Op arm64 gebruik je de CPU.

## Ontwikkeling

`docker build -t recorder:test .` bouwt lokaal. GitHub Actions bouwt en
test wijzigingen op `main` en in pull requests. Tags als `v0.1.0-beta.1`
publiceren na de tests een prerelease met versietag en `beta`; een tag als
`v1.0.0` publiceert een release met versietag en `stable`.

De eigen code valt onder de [MIT-licentie](LICENSE). Voor meegeleverde
software, waaronder FFmpeg en de Intel-driver, gelden de eigen licenties.
Zie de copyrightbestanden in `/usr/share/doc` van het image.
