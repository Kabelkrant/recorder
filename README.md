# Recorder

Nederlandstalige videobibliotheek voor de **Humax iHDR-5200C**. Recorder
kopieert opnames via actieve FTP naar je NAS, ordent ze op opnamedatum en
maakt automatisch een lichte MP4-versie voor de browser.

**Bèta · Linux amd64 en arm64 · Docker Compose · Lokale HTTP-interface**

- [Installatie, beveiliging en updates](INSTALLATIE.md)
- [Alle omgevingsvariabelen en voorrang](#instellingen)
- [Docker Compose voor CPU](docker-compose.yml) · [Docker Compose voor Intel Quick Sync](docker-compose.qsv.yml)
- [Alternatief met hostnetwerk](docker-compose.host.yml)
- [Versies en vastgezette Compose-bestanden](https://github.com/Kabelkrant/recorder/releases)
- [Container op GHCR](https://github.com/Kabelkrant/recorder/pkgs/container/recorder)

## Functies

- Meerdere dagelijkse tijdvakken of handmatig synchroniseren.
- Opnames zoeken, sorteren, filteren, afspelen en vergrendelen.
- H.264 op 360p met AAC, miniaturen en optionele Intel Quick Sync-encoding.
- Originele `.ts` voor VLC en de kleinere `.mp4` afzonderlijk downloaden.
- Logboek en ingebouwde diagnose voor FTP, opslag en video-encoding.
- Optioneel lokaal opruimen na een instelbare bewaartermijn (standaard
  zeven dagen). Dit staat standaard uit. Vergrendelde opnames blijven staan.

## Docker Compose

> **Versie:** bridge en `FTP_ACTIVE_IP` zitten op `main`, na bèta 2.
> Gebruik bij een bestaand image het Compose-bestand uit dezelfde release.
> Wil je bridge nu testen? [Bouw dan vanuit de broncode](INSTALLATIE.md#zelf-bouwen-vanaf-main).

Recorder biedt HTTP op het lokale netwerk. Een reverse proxy is optioneel.
Gebruik een vertrouwd netwerk: HTTP en de FTP-verbinding zijn onversleuteld.
Stel de dienst niet rechtstreeks bloot aan internet.

1. Maak als gewone gebruiker een projectmap met de submappen `data` en
   `config`. Houd `config` privé.
2. Kies het CPU-voorbeeld hieronder of [Intel Quick Sync](#intel-quick-sync).
   Sla het bestand op als `docker-compose.yml` in de projectmap.
3. Beide voorbeelden gebruiken standaard **Docker bridge**. Pas de twee
   IP-adressen aan: `HUMAX_HOST` voor de Humax en `FTP_ACTIVE_IP` voor de
   Docker-server of NAS. De webpoort kies je onder `ports:`.

[Download het CPU-voorbeeld](https://raw.githubusercontent.com/Kabelkrant/recorder/main/docker-compose.yml)

```yaml
services:
  recorder:
    image: ghcr.io/kabelkrant/recorder:beta
    restart: unless-stopped
    ports:
      - "8045:8045"                # Webinterface (HTTP)
      - "51000-51003:51000-51003"  # Actieve FTP: dataverbindingen vanaf de Humax
    init: true
    stop_grace_period: 30s
    environment:
      HUMAX_HOST: "192.168.1.50"     # IP van de Humax
      FTP_ACTIVE_IP: "192.168.1.20"  # LAN-IP van de Docker-server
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

De korte `ports:`-notatie publiceert op alle hostinterfaces. Gebruik dit
alleen op een interne server. Om de poorten aan één LAN-adres te koppelen,
gebruik bijvoorbeeld `"192.168.1.20:8045:8045"` en
`"192.168.1.20:51000-51003:51000-51003"`.

Start vanuit de projectmap met het bijbehorende release-image:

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

### Poortkeuze en actieve FTP

- **Webinterface:** kies de externe poort links van `:`. Met `"8080:8045"`
  open je Recorder op `http://192.168.1.20:8080`. De interne poort blijft 8045.
- **Actieve FTP:** de Humax stuurt bestandslijsten en opnames terug naar
  `FTP_ACTIVE_IP`. Laat TCP 51000–51003 aan beide kanten gelijk. Recorder
  opent zelf de verbinding naar de Humax op poort 21, dus die poort hoef
  je niet te publiceren.
- **Hostnetwerk:** gebruik [docker-compose.host.yml](docker-compose.host.yml)
  als alternatief. Laat `FTP_ACTIVE_IP` leeg, stel `WEB_BIND` en `WEB_PORT`
  in en laat `ports:` weg. Recorder kiest zelf het adres voor de FTP-terugverbinding.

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
    ports:
      - "8045:8045"                # Webinterface (HTTP)
      - "51000-51003:51000-51003"  # Actieve FTP: dataverbindingen vanaf de Humax
    init: true
    stop_grace_period: 30s
    environment:
      HUMAX_HOST: "192.168.1.50"     # IP van de Humax
      FTP_ACTIVE_IP: "192.168.1.20"  # LAN-IP van de Docker-server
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

## Instellingen

**Beschikbaar op `main` na bèta 2.** De volgende instellingen zijn zowel
via `environment:` in Docker Compose als via **Instellingen** aan te passen.
Het gepubliceerde bètakanaal krijgt deze uitbreiding bij een volgende release.

**Compose heeft per veld voorrang.** In de webinterface staat naast het
veld de variabelenaam, `Lokaal` of `Standaard`. Velden met een expliciete
Docker-waarde zijn alleen-lezen, ook via de API. Dit geldt ook voor
`"false"`. Verwijder de variabele en maak de container opnieuw aan met
`docker compose up -d` om terug te vallen op de eerdere lokale instelling
of de standaard. Een gewone herstart leest geen gewijzigd Compose-bestand.

| Variabele | Standaard zonder lokale instelling | Betekenis en invoer |
|---|---|---|
| `HUMAX_HOST` | Niet ingesteld | Privé-IPv4-adres van de tuner. Synchronisatie wacht tot adres en pincode zijn ingevuld. |
| `HUMAX_PORT` | `21` | FTP-controlepoort, 1–65535. |
| `FTP_ACTIVE_IP` | Leeg | Bridge: LAN-IPv4-adres van de Docker-server dat de Humax kan bereiken. Hostnetwerk: leeg voor automatische adreskeuze. |
| `HUMAX_PIN` / `HUMAX_PIN_FILE` | Niet ingesteld | Vier cijfers of het pad naar een bestand met de pincode. |
| `TZ` | `Europe/Amsterdam` | IANA-tijdzone voor planning en logboek, bijvoorbeeld `Europe/Brussels`. |
| `SYNC_WINDOWS` | `01:00-02:00` | Maximaal 24 niet-overlappende tijdvakken binnen één dag, gescheiden door komma’s. `off` schakelt de planning uit. |
| `MANUAL_SYNC_MINUTES` | `60` | Maximale duur van een handmatige synchronisatie, 2–1440 minuten. |
| `AUTO_DELETE` | `false` | `true` of `false`. Verwijder lokale, onvergrendelde opnames nadat de bron lang genoeg ontbreekt en twee controles dat bevestigen. |
| `RETENTION_DAYS` | `7` | Bewaartermijn na de eerste bevestigde afwezigheid, 1–3650 dagen van 24 uur. |
| `QUICK_SYNC` | `false` | `true` probeert Intel Quick Sync met terugval op de CPU; `false` gebruikt de CPU. Vereist voor hardware-encoding ook de apparaatkoppeling hierboven. |
| `WEB_BIND` | `auto` | Met `FTP_ACTIVE_IP` luistert Recorder op alle IPv4-interfaces in de container; zonder terugbeladres op localhost. In hostmodus kies je expliciet een eigen LAN-adres. |
| `WEB_PORT` | `8045` | Interne HTTP-poort, 1024–65535 behalve 51000–51003. Bij bridge wijzig je de externe poort via `ports:`. |
| `WEB_ACCESS_CODE` / `WEB_ACCESS_CODE_FILE` | Automatisch gegenereerd | Toegangscode van 24–128 afdrukbare ASCII-tekens zonder spaties, of een bestandspad in de container. |

De twee volledige Compose-voorbeelden hierboven zetten drie velden vast.
Wil je bijvoorbeeld het tijdschema, de bewaartermijn en de encoder ook
centraal beheren? Voeg dit toe onder het bestaande `environment:`:

```yml
      SYNC_WINDOWS: "01:00-02:00,13:30-14:15"
      MANUAL_SYNC_MINUTES: "90"
      AUTO_DELETE: "false"
      RETENTION_DAYS: "14"
      QUICK_SYNC: "true"
```

In de webinterface staan de FTP-, plannings- en opruimopties onder
**Algemeen**, de encoder onder **Videoconversie**, en het luisteradres,
de poort en de toegangscode onder **Webserver**. Na een wijziging van
het luisteradres of de poort via de webinterface moet je de container
herstarten. Een nieuwe toegangscode beëindigt bestaande aanmeldingen.
Overige wijzigingen gelden vanaf de volgende taak. Verkort de bewaartermijn
alleen nadat je de vergrendelingen hebt gecontroleerd.

### Geheimen via bestanden

Gebruik voor de pincode en toegangscode bij voorkeur de webinterface of
de `_FILE`-varianten. Gewone omgevingsvariabelen zijn voor Docker-beheerders
zichtbaar. Kies per geheim óf de directe variabele óf het bestandspad.
Sla nooit echte codes in Compose, Git of een issue op.

Voorbeeld als aanvulling op de service: maak vooraf twee privébestanden
met elk één code aan. Zorg dat de containergebruiker die bestanden kan lezen.
Voeg de regels toe aan de **bestaande** `environment`- en `volumes`-secties:

```yml
    environment:
      HUMAX_PIN_FILE: "/run/secrets/humax-pin"
      WEB_ACCESS_CODE_FILE: "/run/secrets/web-code"
    volumes:
      - ./secrets/humax-pin:/run/secrets/humax-pin:ro
      - ./secrets/web-code:/run/secrets/web-code:ro
```

Herstart na het wijzigen van een geheim bestand. Ontbrekende bestanden,
ongeldige variabelen en conflicterende invoer verhinderen de start. De app
stuurt de codes nooit terug via de instellingen-API. Docker beheert zelf
volumes, apparaten, gebruikersrechten en netwerkmodus; die koppelingen
wijzig je uitsluitend in Compose.

## Updates

Het voorbeeld volgt `ghcr.io/kabelkrant/recorder:beta`. Gebruik een vaste
versie uit een release voor voorspelbare upgrades. Maak voor updates een
back-up van de opnames en de instellingen.

## Compatibiliteit

De FTP-implementatie is getest met de iHDR-5200C. De tuner moet aanstaan
en het IP-adres van de NAS kunnen bereiken. De software ondersteunt geen
ontsleuteling. Gebruik alleen opnames die je mag kopiëren. Andere modellen
en andere FTP-lijstformaten zijn niet getest. De container ondersteunt
Docker bridge en het Linux-hostnetwerk. Op arm64 gebruik je de CPU.

## Ontwikkeling

`docker build -t recorder:test .` bouwt lokaal. GitHub Actions bouwt en
test wijzigingen op `main` en in pull requests. Tags als `v0.1.0-beta.1`
publiceren na de tests een prerelease met versietag en `beta`; een tag als
`v1.0.0` publiceert een release met versietag en `stable`.

De eigen code valt onder de [MIT-licentie](LICENSE). Voor meegeleverde
software, waaronder FFmpeg en de Intel-driver, gelden de eigen licenties.
Zie de copyrightbestanden in `/usr/share/doc` van het image.
