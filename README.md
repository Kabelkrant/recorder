# Recorder

Nederlandstalige videobibliotheek voor de **Humax iHDR-5200C**. Recorder
kopieert opnames via actieve FTP naar je NAS, ordent ze op opnamedatum en
maakt automatisch een lichte MP4-versie voor de browser.

**Bèta · Linux amd64 en arm64 · Docker Compose · Lokale HTTP-interface**

- [Installatie, beveiliging en updates](INSTALLATIE.md)
- [Alle omgevingsvariabelen en voorrang](#instellingen)
- [Mapstructuur en bijbestanden](#mapstructuur-en-bijbestanden)
- [Extra beveiliging](INSTALLATIE.md#extra-beveiliging) · [Logrotatie](INSTALLATIE.md#logrotatie)
- [Docker Compose voor CPU](docker-compose.yml) · [Docker Compose voor Intel Quick Sync](docker-compose.qsv.yml)
- [Alternatief met hostnetwerk](docker-compose.host.yml)
- [Versies en vastgezette Compose-bestanden](https://github.com/Kabelkrant/recorder/releases)
- [Container op GHCR](https://github.com/Kabelkrant/recorder/pkgs/container/recorder)

## Functies

- Iedere drie minuten controleren op nieuwe en groeiende opnames. Je kunt
  het interval wijzigen, direct controleren en de synchronisatie pauzeren.
  Een uitgeschakelde Humax veroorzaakt geen logboekmeldingen.
- Compacte opnamelijst met miniaturen, tijd, datum, speelduur en bestandsgrootte.
- Opnames zoeken, sorteren, filteren, afspelen en vergrendelen.
- H.264 op 360p met AAC, miniaturen, voortgang en optionele Intel-videoversnelling.
- Originele `.ts` voor VLC en de kleinere `.mp4` afzonderlijk downloaden.
- Logboek en ingebouwde diagnose voor FTP, opslag en video-encoding.
- Optioneel lokaal opruimen na een instelbare bewaartermijn (standaard
  zeven dagen). Dit staat standaard uit. Vergrendelde opnames blijven staan.

## Docker Compose

> **Beschikbaarheid:** `:latest` komt beschikbaar bij de eerste stabiele release.
> Tot die tijd kun je [zelf bouwen vanaf main](INSTALLATIE.md#zelf-bouwen-vanaf-main)
> of het Compose-bestand van een [gepubliceerde bèta](https://github.com/Kabelkrant/recorder/releases) gebruiken zodra die beschikbaar is.

Recorder biedt HTTP op het lokale netwerk. Een reverse proxy is optioneel.
Gebruik een vertrouwd netwerk: HTTP en de FTP-verbinding zijn onversleuteld.
Stel de dienst niet rechtstreeks bloot aan internet.

1. Maak als gewone gebruiker een projectmap met de submappen `data` en
   `config`. Houd `config` privé.
2. Sla het voorbeeld hieronder op als `docker-compose.yml` in de projectmap.
   Voor [Intel Quick Sync](#intel-quick-sync) voeg je één blok toe.
3. Pas de IP-adressen aan: `HUMAX_HOST` voor de Humax en `FTP_ACTIVE_IP`
   voor de Docker-server of NAS. De webpoort kies je onder `ports:`.

[Download het CPU-voorbeeld](https://raw.githubusercontent.com/Kabelkrant/recorder/main/docker-compose.yml)

```yaml
services:
  recorder:
    image: ghcr.io/kabelkrant/recorder:latest
    restart: unless-stopped
    init: true

    ports:
      - "8045:8045"                # Webinterface (HTTP)
      - "51000-51003:51000-51003"  # Actieve FTP: dataverbindingen vanaf de Humax

    environment:
      HUMAX_HOST: "192.168.1.50"     # IP van de Humax
      FTP_ACTIVE_IP: "192.168.1.20"  # LAN-IP van de Docker-server
      TZ: "Europe/Amsterdam"

    volumes:
      - ./data:/data
      - ./config:/config
```

De korte `ports:`-notatie publiceert op alle hostinterfaces. Gebruik dit
alleen op een interne server. Om de poorten aan één LAN-adres te koppelen,
gebruik bijvoorbeeld `"192.168.1.20:8045:8045"` en
`"192.168.1.20:51000-51003:51000-51003"`.

Voor een gepubliceerd image start je Recorder vanuit de projectmap:

```sh
docker compose pull
docker compose up -d
```

Open `http://192.168.1.20:8045` met je eigen serveradres. Log in met
de automatisch aangemaakte code uit `config/toegangscode.txt`. Vul de
FTP-pincode van de tuner apart in bij **Instellingen → Algemeen**.
Zet de Humax aan. Recorder controleert automatisch zodra alles is ingesteld.
Met **Nu controleren** vraag je direct één nieuwe meting aan.

**Synology:** gebruik hetzelfde bestand via **Container Manager → Project →
Maken**. Controleer de [maprechten en extra groepen](INSTALLATIE.md#maprechten-en-extra-groepen):
de container krijgt DSM-groepslidmaatschappen niet automatisch mee.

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

Voeg onder `services.recorder` dit blok toe op dezelfde hoogte als `volumes:`
of [download het volledige Quick Sync-voorbeeld](https://raw.githubusercontent.com/Kabelkrant/recorder/main/docker-compose.qsv.yml).

```yaml
    devices:
      - /dev/dri/renderD128:/dev/dri/renderD128
```

1. Start de container. Ga naar **Instellingen → Videoconversie**.
2. Klik op **Videotest starten**. Bij een toegankelijk Intel-apparaat maakt
   de test een korte H.264-opname in 1080i en probeert Quick Sync en VAAPI
   afzonderlijk. De tuner mag uit staan. De test gebruikt ook kort de CPU.
3. Kies **Videoverwerking** en sla op. De keuze geldt vanaf de volgende
   conversie. Bestaande MP4’s blijven behouden.

| Webinterface | `QUICK_SYNC` | Gedrag |
|---|---|---|
| Alleen CPU | `"false"` | Standaard. FFmpeg gebruikt YADIF, softwarematig schalen en `libx264`. |
| Intel met CPU-terugval | `"true"` | Eerst volledige versnelling. Daarna alleen hardware-encoding via Quick Sync en ten slotte de CPU. |
| Hardware verplicht | `"required"` | Alleen volledige versnelling. Bij een fout blijft de opname beschikbaar en kun je de conversie opnieuw proberen. |

Bij volledige versnelling doet de Intel-gpu het decoderen, de-interlacen,
schalen en H.264-encoderen. Recorder probeert voor geschikte bronnen standaard
Quick Sync vóór VAAPI. Je kunt de volgorde omdraaien via **Intel-voorkeur**.
**Quick Sync + CPU** in de test of het logboek
betekent dat alleen de encoder op de gpu draait. Voor **Hardware verplicht**
moet minstens één van de twee volledige 1080i-tests slagen. De ondersteuning
hangt ook af van het bronformaat, de gpu en de driver.

De CPU verzorgt onder andere audio, het inlezen van de bron en het schrijven
van de MP4. Recorder probeert bij volledige versnelling de miniatuur via
VAAPI te maken. Lukt dat niet, dan haalt hij één beeld uit de 360p-MP4 met
de CPU. Ook dit kan in de stand **Hardware verplicht**.

### CPU-gebruik bij conversies

Onder **Instellingen → Videoconversie** kun je het leestempo van FFmpeg
begrenzen en de audiomethode kiezen. Standaard neemt Recorder geschikt
AAC-geluid rechtstreeks over. Voor bijvoorbeeld MP2 gebruikt het de snelle
AAC-encoder. De standaardencoder van eerdere versies blijft beschikbaar.

De aparte **Prestatietest** vergelijkt beide AAC-encoders en het gebruik
van één veld van een 1080i50-testbeeld bij 360p25 en 540p25. De test toont
onder andere CPU-seconden per uur video. De veldproeven gebruiken CPU-filters
en gelden uitsluitend voor de test. Gewone proxy’s blijven 360p.
Zie [meten en begrenzen](INSTALLATIE.md#meten-en-begrenzen).

## Mapstructuur en bijbestanden

Recorder maakt standaard één map per opnamedatum. Ook een opname uit een
submap op de Humax komt direct in die dagmap. Voorbeeld:

```text
data/2026-12-30/
  Journaal_20261230_2000.ts     Origineel
  Journaal_20261230_2000.hmt    Humax-metadata, indien aanwezig
  Journaal_20261230_2000.nts    Humax-index, indien aanwezig
  Journaal_20261230_2000.thm    Humax-miniatuur, indien aanwezig
  Journaal_20261230_2000.mp4    360p-video
  Journaal_20261230_2000.jpg    Miniatuur voor de webinterface
  Journaal_20261230_2000.json   Metadata, bron, vergrendeling en conversiestatus
```

Kies **Instellingen → Algemeen → Opslag → Mapstructuur** of stel
`FOLDER_LAYOUT` in onder `environment:`. Alleen nieuwe downloads volgen de
gekozen indeling. Recorder gebruikt de datum in de bestandsnaam of, als
die ontbreekt, de dag vóór de eerste download.

| `FOLDER_LAYOUT` | Map onder `/data` |
|---|---|
| `YYYY-MM-DD` (standaard) | `2026-12-30/` |
| `YYYY/MM/DD` | `2026/12/30/` |
| `YYYY-MM` | `2026-12/` |
| `flat` | Direct in `/data` |
| `legacy` | `2026-12/30 Woensdag/` met eventuele Humax-submappen |

Verplaats of hernoem alle bestanden met dezelfde basisnaam samen. Het
oorspronkelijke Humax-pad blijft in de JSON staan. Bij gelijke namen uit
verschillende Humax-mappen krijgt de volgende opname een volgnummer.
**Verwijder je een volledige set lokaal terwijl de opname nog op de Humax
staat, dan kan Recorder haar na ‘Vernieuw’ en de stabiliteitscontrole opnieuw downloaden.**

Een nieuwe opname verschijnt bij de eerste FTP-meting. **Wordt opgenomen**
betekent dat het bestand groeit. Na minstens twee gelijke metingen over
minimaal 90 seconden begint de download. In de opnameregel
zie je de download in blauw en de conversie naar 360p in mintgroen, met
snelheid en geschatte resterende tijd zodra die bekend zijn. Kies **In
verwerking** om alleen actieve opnames te zien. Terwijl de volgende opname
binnenkomt, kan Recorder voor de vorige al een miniatuur en een proxy maken.
Er loopt maximaal één download en één videoconversie tegelijk.

Recorder leest de volledige bibliotheek bij het starten en na een downloadronde.
Heb je zelf bestanden aangepast? Klik boven de opnames op **Vernieuw** om
alleen de lokale mappen opnieuw te lezen. Bij deze scans ruimt Recorder ook
eigen tijdelijke `.humax-part`-bestanden van afgebroken downloads op.
Er is geen periodieke scan, zodat
de NAS-schijven in rust kunnen gaan. Zie [bestandsbeheer en herstel](INSTALLATIE.md#5-bewaren-en-herstellen).

## Instellingen

De volgende instellingen zijn zowel
via `environment:` in Docker Compose als via **Instellingen** aan te passen.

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
| `TZ` | `Europe/Amsterdam` | IANA-tijdzone voor opnames en logboek, bijvoorbeeld `Europe/Brussels`. |
| `AUTO_SYNC` | `true` | `true`: automatisch controleren. `false`: alleen handmatige metingen. |
| `SYNC_INTERVAL_MINUTES` | `3` | Minuten tussen automatische FTP-controles, 1–1440. |
| `FTP_CONNECT_TIMEOUT` | `5` | Seconden voor de eerste FTP-verbinding, 1–60. Daarna geldt 20 seconden per netwerkoperatie. |
| `STABLE_CHECKS` | `2` | Aantal opeenvolgende gelijke metingen, 2–10. De eerste en de laatste liggen minstens 90 seconden uit elkaar. |
| `FOLDER_LAYOUT` | `YYYY-MM-DD` | [Mapstructuur voor nieuwe downloads](#mapstructuur-en-bijbestanden): `YYYY-MM-DD`, `YYYY/MM/DD`, `YYYY-MM`, `flat` of `legacy`. |
| `AUTO_DELETE` | `false` | `true` of `false`. Verwijder lokale, onvergrendelde opnames nadat de bron lang genoeg ontbreekt en twee controles dat bevestigen. |
| `RETENTION_DAYS` | `7` | Bewaartermijn na de eerste bevestigde afwezigheid, 1–3650 dagen van 24 uur. |
| `QUICK_SYNC` | `false` | `false`: CPU; `true`: Intel met CPU-terugval; `required`: volledige hardwareversnelling verplicht. Voor Intel is de [apparaatkoppeling](#intel-quick-sync) nodig. |
| `INTEL_PREFERENCE` | `qsv` | Eerst `qsv` (Quick Sync) of eerst `vaapi` proberen. Geldt voor volledige Intel-routes. |
| `PROXY_SPEED` | `0` | Leestempo bij proxyconversie: `0` onbeperkt, `1`, `2` of `4` maal realtime. |
| `PROXY_AUDIO` | `auto` | `auto` kopieert passend AAC-geluid, anders AAC snel. `fast` en `standard` zetten het geluid altijd om met de snelle of standaard AAC-encoder. |
| `WEB_BIND` | `auto` | Met `FTP_ACTIVE_IP` luistert Recorder op alle IPv4-interfaces in de container; zonder terugbeladres op localhost. In hostmodus kies je expliciet een eigen LAN-adres. |
| `WEB_PORT` | `8045` | Interne HTTP-poort, 1024–65535 behalve 51000–51003. Bij bridge wijzig je de externe poort via `ports:`. |
| `WEB_ACCESS_CODE` / `WEB_ACCESS_CODE_FILE` | Automatisch gegenereerd | Toegangscode van 24–128 afdrukbare ASCII-tekens zonder spaties, of een bestandspad in de container. |

Het standaardvoorbeeld zet drie velden vast: `HUMAX_HOST`, `FTP_ACTIVE_IP` en `TZ`.
Wil je bijvoorbeeld het controle-interval, de bewaartermijn en de encoder ook
centraal beheren? Voeg dit toe onder het bestaande `environment:`:

```yml
      AUTO_SYNC: "true"
      SYNC_INTERVAL_MINUTES: "3"
      AUTO_DELETE: "false"
      RETENTION_DAYS: "14"
      QUICK_SYNC: "true"
```

**Upgrade vanaf bèta 7 of eerder:** een expliciet opgeslagen oud tijdschema
(ook een lege lijst) laat automatisch controleren uit tot je het aanzet.
Vervang `SYNC_WINDOWS` in Compose door `AUTO_SYNC` of verwijder die oude
variabele om het veld vrij te geven. `MANUAL_SYNC_MINUTES` vervalt.
Zonder expliciet schema geldt de nieuwe standaard. Zie
[synchronisatie en pauzeren](INSTALLATIE.md#synchronisatie-en-pauzeren).

In de webinterface staan de FTP-, synchronisatie- en opruimopties onder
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

Kies de tag achter `ghcr.io/kabelkrant/recorder:`:

- `latest` volgt de nieuwste stabiele release.
- `beta` volgt de nieuwste testversie.
- Een versienummer uit een release zet de versie vast.

Maak eerst een back-up van de opnames en instellingen. Volg daarna de
[instructies voor updates](INSTALLATIE.md#6-updates-en-teruggaan).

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
`v1.0.0` publiceert een release met versietag en `latest`.

De eigen code valt onder de [MIT-licentie](LICENSE). Voor meegeleverde
software, waaronder FFmpeg en de Intel-driver, gelden de eigen licenties.
Zie de copyrightbestanden in `/usr/share/doc` van het image.
