# Recorder

Nederlandstalige videobibliotheek voor de **Humax iHDR-5200C**. Recorder
kopieert opnames via actieve FTP naar je NAS, ordent ze op opnamedatum en
maakt automatisch een 540p-versie voor de browser.

**Bèta · Linux amd64 en arm64 · Docker Compose · Lokale HTTP-interface**

- [Installatie, beveiliging en updates](INSTALLATIE.md)
- [Alle omgevingsvariabelen en voorrang](#instellingen)
- [Mapstructuur en bijbestanden](#mapstructuur-en-bijbestanden)
- [Extra beveiliging](INSTALLATIE.md#extra-beveiliging) · [Logrotatie](INSTALLATIE.md#logrotatie)
- [Docker Compose voor CPU](docker-compose.yml) · [Docker Compose voor Intel Quick Sync](docker-compose.qsv.yml)
- [Versies en vastgezette Compose-bestanden](https://github.com/Kabelkrant/recorder/releases)
- [Container op GHCR](https://github.com/Kabelkrant/recorder/pkgs/container/recorder)

## Functies

- Iedere drie minuten controleren op nieuwe en groeiende opnames. Je kunt
  het interval wijzigen, de synchronisatie onderbreken of handmatig synchroniseren.
  Een uitgeschakelde Humax veroorzaakt geen logboekmeldingen.
- Opnamelijst met miniaturen, tijd, datum, speelduur en zendernaam.
- Opnames zoeken, sorteren, filteren, afspelen en vergrendelen.
- Informatie per opname: Humax-programmagids, technische gegevens van het
  origineel en van de proxy.
- H.264 op 540p met AAC, miniaturen, voortgang en optionele Intel-videoversnelling.
- Al tijdens het opnemen [kijken en doorspoelen](INSTALLATIE.md#afspelen-tijdens-het-opnemen)
  tot het laatste complete fragment.
- Originele `.ts` voor VLC en de kleinere `.mp4` afzonderlijk downloaden.
- Logboek en ingebouwde diagnose voor FTP, opslag en video-encoding.
- Optioneel lokaal opruimen na een instelbare bewaartermijn (standaard
  zeven dagen). Dit staat standaard uit. Vergrendelde opnames blijven staan.

## Docker Compose

> **Beschikbaarheid:** `:latest` komt beschikbaar bij de eerste stabiele release.
> Tot die tijd kun je [zelf bouwen vanaf main](INSTALLATIE.md#zelf-bouwen-vanaf-main)
> of het Compose-bestand van een [gepubliceerde bèta](https://github.com/Kabelkrant/recorder/releases) gebruiken zodra die beschikbaar is.

Recorder ondersteunt uitsluitend het Linux-hostnetwerk (`network_mode: host`).
De webinterface gebruikt HTTP op het lokale netwerk. Een reverse proxy is optioneel.
Gebruik een vertrouwd netwerk: HTTP en de FTP-verbinding zijn onversleuteld.
Stel de dienst niet rechtstreeks bloot aan internet.

1. Maak als gewone gebruiker een projectmap met de submappen `data` en
   `config`. Houd `config` privé.
2. Sla het voorbeeld hieronder op als `docker-compose.yml` in de projectmap.
   Voor [Intel Quick Sync](#intel-quick-sync) voeg je één blok toe.
3. Pas de IP-adressen aan: `HUMAX_HOST` voor de Humax en `WEB_BIND`
   voor de Docker-server of NAS. Kies een vrije `WEB_PORT`.

[Download het CPU-voorbeeld](https://raw.githubusercontent.com/Kabelkrant/recorder/main/docker-compose.yml)

```yaml
services:
  recorder:
    image: ghcr.io/kabelkrant/recorder:latest
    restart: unless-stopped
    init: true
    network_mode: host

    environment:
      HUMAX_HOST: "192.168.1.50"  # IP van de Humax
      WEB_BIND: "192.168.1.20"    # LAN-IP van de Docker-server of NAS
      WEB_PORT: "8045"            # Webinterface (HTTP)
      TZ: "Europe/Amsterdam"

    volumes:
      - ./data:/data
      - ./config:/config
```

De container deelt het netwerk van de server. Laat `ports:` weg. Gebruik
voor `WEB_BIND` een adres dat aan de server is toegewezen. Zie ook
[overstappen naar hostmodus](INSTALLATIE.md#overstappen-naar-hostmodus).

Voor een gepubliceerd image start je Recorder vanuit de projectmap:

```sh
docker compose pull
docker compose up -d
```

Open `http://192.168.1.20:8045` met je eigen serveradres. Log in met
de automatisch aangemaakte code uit `config/toegangscode.txt`. Vul de
FTP-pincode van de tuner apart in bij **Instellingen → Algemeen**.
Zet de Humax aan. Recorder controleert automatisch zodra alles is ingesteld.
In de menubalk kun je de synchronisatie onderbreken en hervatten. Zet je
**Automatisch controleren** uit, dan verschijnt daar **Nu synchroniseren**.

**Synology:** gebruik hetzelfde bestand via **Container Manager → Project →
Maken**. Controleer de [maprechten en extra groepen](INSTALLATIE.md#maprechten-en-extra-groepen):
de container krijgt DSM-groepslidmaatschappen niet automatisch mee.

### Poortkeuze en actieve FTP

- **Webinterface:** met `WEB_PORT: "8080"` open je het voorbeeld op
  `http://192.168.1.20:8080`. Kies `WEB_BIND: "127.0.0.1"` voor toegang
  vanaf de server zelf.
- **Actieve FTP:** Recorder verbindt met de Humax op TCP 21 en kiest
  automatisch het lokale adres van die verbinding voor de terugweg.
  De Humax moet dat adres kunnen bereiken op TCP 51000–51003 voor
  bestandslijsten en opnames. `WEB_BIND` geldt alleen voor HTTP.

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

1. Start de container. Ga naar **Instellingen → Diagnose**.
2. Klik op **Videotest starten**. Bij een toegankelijk Intel-apparaat maakt
   de test een korte H.264-opname in 1080i en probeert Quick Sync en VAAPI
   afzonderlijk. De tuner mag uit staan. De test gebruikt ook kort de CPU.
3. Kies onder **Videoconversie → Videoverwerking** de gewenste stand en sla op. De keuze geldt vanaf de volgende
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
VAAPI te maken. Lukt dat niet, dan haalt hij één beeld uit de MP4 met
de CPU. Ook dit kan in de stand **Hardware verplicht**.

### CPU-gebruik bij conversies

Onder **Instellingen → Videoconversie** kun je het leestempo van FFmpeg
begrenzen en de audiomethode kiezen. Standaard neemt Recorder geschikt
AAC-geluid rechtstreeks over. Voor bijvoorbeeld MP2 gebruikt het de snelle
AAC-encoder. De standaardencoder van eerdere versies blijft beschikbaar.

De **Prestatietest** onder **Instellingen → Diagnose** vergelijkt beide AAC-encoders en het gebruik
van één veld van een 1080i50-testbeeld bij 360p25 en 540p25. De test toont
onder andere CPU-seconden per uur video. De veldproeven gebruiken CPU-filters
en gelden uitsluitend voor de test.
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
  Journaal_20261230_2000.mp4    540p-video (gefragmenteerde MP4)
  Journaal_20261230_2000.jpg    Miniatuur voor de webinterface
  Journaal_20261230_2000.json   Programma, media-analyse, bron, slot, conversiestatus en HLS-index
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
betekent dat het bestand groeit. Bij automatische synchronisatie kan Recorder
één nieuwe, groeiende opname met Humax-metadata alvast downloaden. De video
blijft voorlopig tot de eindcontrole. Stabiele opnames krijgen voorrang bij
het kiezen van de volgende download. In de opnameregel
zie je de download in blauw en de conversie naar 540p in mintgroen, met
snelheid en geschatte resterende tijd zodra die bekend zijn. Kies **In
verwerking** om alleen actieve opnames te zien. Als de encoder vrij is, maakt
Recorder al tijdens de download van dezelfde opname een miniatuur en een proxy.
Er loopt maximaal één download vanaf de Humax en één videoconversie tegelijk.
Is de encoder nog bezig met een eerdere opname, dan gaat de download door.

Nieuwe proxy’s zijn 960 × 540 bij 16:9 en 720 × 540 bij 4:3. De miniaturen
blijven 360 pixels hoog. Bestaande 360p-proxy’s blijven afspeelbaar en
worden bij een update niet opnieuw gemaakt. De Intel-encoders mikken op
1.912,5 kbit/s voor video. De CPU-encoder gebruikt een vaste kwaliteitsinstelling
(CRF 23) met variabele bitrate.

Zodra de eerste twee videofragmenten beschikbaar zijn, verschijnt een
mintgroen afspeelsymbool. De afspeelbalk toont hoeveel
je al hebt bekeken en hoe ver je kunt doorspoelen. De speler blijft na
de conversie dezelfde HLS-stream gebruiken. Alle fragmenten staan in één
`.mp4`, met de index in de bijbehorende `.json`. Bestaande gewone MP4’s
blijven afspeelbaar.

Alleen bij [Download proxy](INSTALLATIE.md#proxy-downloaden) maakt Recorder
van een HLS-proxy tijdelijk een gewone MP4, zonder beeld en geluid opnieuw
te coderen. Houd voor de download ongeveer één extra proxy aan vrije ruimte
beschikbaar op het opnamevolume.

Geeft de Humax herhaaldelijk een lege FTP-lijst terug, bijvoorbeeld na
formatteren, dan verschijnt **Niet gevonden op Humax** bij gesynchroniseerde
opnames. Een lege lijst start geen bewaartermijn en verwijdert geen bestanden.

Recorder leest de volledige bibliotheek bij het starten en na een downloadronde.
Heb je zelf bestanden aangepast? Klik boven de opnames op **Vernieuw** om
alleen de lokale mappen opnieuw te lezen. Bij deze scans ruimt Recorder ook
eigen tijdelijke `.humax-part`-bestanden van afgebroken downloads op.
Er is geen periodieke scan, zodat
de NAS-schijven in rust kunnen gaan. Zie [bestandsbeheer en herstel](INSTALLATIE.md#5-bewaren-en-herstellen).

### Opname-informatie

De opnamelijst gebruikt de programmatitel uit de Humax-metadata, ook bij
zoeken en sorteren. Ontbreekt de titel, dan gebruikt Recorder de bestandsnaam.
De lijst toont en sorteert standaard op de geplande start uit de programmagids.
Ontbreekt die, dan gebruikt Recorder de opnametijd. De werkelijke start van
de opname staat bij **ⓘ → Programma** als de Humax die heeft opgeslagen.

Klik in **Opnames** rechts op het **ⓘ** bij een opname. **Programma** toont
de beschikbare gidsinformatie uit de gelijknamige `.hmt`. **Media** toont
de eigenschappen van de originele `.ts` en **Proxy** die van de `.mp4`,
waaronder bestandsgrootte, resolutie, framerate, beeldopbouw en geluidssporen.
Zie [opname-informatie en bestaande opnames](INSTALLATIE.md#opname-informatie).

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
| `HUMAX_PIN` / `HUMAX_PIN_FILE` | Niet ingesteld | Vier cijfers of het pad naar een bestand met de pincode. |
| `TZ` | `Europe/Amsterdam` | IANA-tijdzone voor opnames en logboek, bijvoorbeeld `Europe/Brussels`. |
| `AUTO_SYNC` | `true` | `true`: automatisch controleren. `false`: alleen handmatige metingen. |
| `SYNC_INTERVAL_MINUTES` | `3` | Minuten tussen automatische FTP-controles, 1–1440. |
| `FTP_CONNECT_TIMEOUT` | `5` | Seconden voor de eerste FTP-verbinding, 1–60. Daarna geldt 20 seconden per netwerkoperatie. |
| `STABLE_CHECKS` | `2` | Aantal opeenvolgende gelijke metingen, 2–10. De eerste en de laatste liggen minstens 90 seconden uit elkaar. |
| `GROWING_DOWNLOADS` | `true` | Downloaden tijdens opnemen bij automatische synchronisatie. Met `false` begint elke download pas na de stabiliteitscontrole. |
| `FOLDER_LAYOUT` | `YYYY-MM-DD` | [Mapstructuur voor nieuwe downloads](#mapstructuur-en-bijbestanden): `YYYY-MM-DD`, `YYYY/MM/DD`, `YYYY-MM`, `flat` of `legacy`. |
| `AUTO_DELETE` | `false` | `true` of `false`. Verwijder lokale, onvergrendelde opnames nadat de bron lang genoeg ontbreekt en twee controles dat bevestigen. |
| `RETENTION_DAYS` | `7` | Bewaartermijn na de eerste bevestigde afwezigheid, 1–3650 dagen van 24 uur. |
| `QUICK_SYNC` | `false` | `false`: CPU; `true`: Intel met CPU-terugval; `required`: volledige hardwareversnelling verplicht. Voor Intel is de [apparaatkoppeling](#intel-quick-sync) nodig. |
| `INTEL_PREFERENCE` | `qsv` | Eerst `qsv` (Quick Sync) of eerst `vaapi` proberen. Geldt voor volledige Intel-routes. |
| `PROXY_SPEED` | `0` | Leestempo bij proxyconversie: `0` onbeperkt, `1`, `2` of `4` maal realtime. |
| `PROXY_AUDIO` | `auto` | `auto` kopieert passend AAC-geluid, anders AAC snel. `fast` en `standard` zetten het geluid altijd om met de snelle of standaard AAC-encoder. |
| `WEB_BIND` | `auto` | Privé-IPv4-adres van de server voor HTTP. `auto` luistert alleen op `127.0.0.1`. |
| `WEB_PORT` | `8045` | Vrije HTTP-poort op de server, 1024–65535 behalve 51000–51003. |
| `WEB_ACCESS_CODE` / `WEB_ACCESS_CODE_FILE` | Automatisch gegenereerd | Toegangscode van 8–128 afdrukbare ASCII-tekens zonder spaties, of een bestandspad in de container. |

Beide voorbeelden zetten vier velden vast: `HUMAX_HOST`, `WEB_BIND`,
`WEB_PORT` en `TZ`. Onder **Instellingen → Algemeen → Synchronisatie**
kun je automatisch controleren aan- of uitzetten en het interval aanpassen
(standaard drie minuten).

Wil je bijvoorbeeld automatisch controleren, de bewaartermijn en de encoder ook
centraal beheren? Voeg dit toe onder het bestaande `environment:`:

```yml
      AUTO_SYNC: "true"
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
de poort en de toegangscode onder **Webserver**. Onder **Diagnose** vind je
de systeemdiagnose, videotest en prestatietest. Na een wijziging van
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
en andere FTP-lijstformaten zijn niet getest. Gebruik Docker Engine met
het Linux-hostnetwerk. Op arm64 gebruik je de CPU.

## Ontwikkeling

`docker build -t recorder:test .` bouwt lokaal. GitHub Actions bouwt en
test wijzigingen op `main` en in pull requests. Tags als `v0.1.0-beta.1`
publiceren na de tests een prerelease met versietag en `beta`; een tag als
`v1.0.0` publiceert een release met versietag en `latest`.

De eigen code valt onder de [MIT-licentie](LICENSE). Voor meegeleverde
software, waaronder FFmpeg en de Intel-driver, gelden de eigen licenties.
Zie de copyrightbestanden in `/usr/share/doc` van het image.
De speler laadt [hls.js Light 1.7.5](https://github.com/video-dev/hls.js/releases/tag/v1.7.5)
lokaal uit het image. Zie de [auteursrechten](static/vendor/hls-1.7.5/LICENSE)
en [Apache-2.0-licentie](static/vendor/hls-1.7.5/Apache-2.0.txt).
