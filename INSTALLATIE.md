# Recorder op een Linux Docker-server of NAS

Gebruik Docker Engine met Compose op Linux (amd64 of arm64). De webinterface
werkt met HTTP op je lokale netwerk. Een reverse proxy is optioneel en blijft
in eigen beheer.

De voorbeelden op `main` gebruiken `:latest` voor stabiele releases.
Zolang er geen stabiele release is, kun je [zelf bouwen](#zelf-bouwen-vanaf-main)
of het bijbehorende Compose-bestand van een gepubliceerde bèta gebruiken.

## 1. Projectmap

Maak als gewone gebruiker de mappen aan:

```sh
mkdir -p recorder/data recorder/config
cd recorder
chmod 700 config
```

Gebruik `docker-compose.yml` voor CPU of `docker-compose.qsv.yml` voor Intel
Quick Sync. Beide gebruiken het standaard bridge-netwerk van Compose.
`docker-compose.host.yml` is een zelfstandig alternatief. Sla het gekozen
bestand op als `docker-compose.yml`. In `data` staan de originele opnames
en in `config` de instellingen, toegangscode, proxyvideo’s en database.

### Zelf bouwen vanaf main

Pak de [broncode van main](https://github.com/Kabelkrant/recorder/archive/refs/heads/main.zip)
uit en gebruik de map met `Dockerfile` als projectmap. Vervang
in het gekozen Compose-bestand de regel `image: ghcr.io/kabelkrant/recorder:latest`
door `build: .` met dezelfde inspringing. Maak de mappen hierboven aan en
pas de adressen hieronder aan. Start met `docker compose up -d --build`
of laat Container Manager het project bouwen. Houd bij een overgang naar
een release de beide gegevensmappen gelijk.

### Synology

Maak in **File Station** een map `docker/recorder` met twee submappen.
Bij een ander volume of een andere gedeelde map pas je de paden aan.

| Pad | Doel |
|---|---|
| `/volume1/docker/recorder` | Projectmap met `docker-compose.yml` |
| `/volume1/docker/recorder/config` | Privémap met instellingen, pincode, SQLite-database, logboek, vergrendelingen en proxy's |
| `/volume1/docker/recorder/data` | Originele opnames, Humax-bijbestanden en `.humax.json` |

Maak `config` als gewone gebruiker aan (geen root). De container
neemt bij de start de eigenaar en groep van deze map over. Geef deze
gebruiker lees- en schrijfrechten in `config` en `data`. Houd
`config` privé; de FTP-client moet zijn pincode kunnen lezen. De
configuratiemap en de opnamemap worden respectievelijk `/config` en `/data`
binnen de container. Bewaar geen andere media in de opnamemap.

Gebruik je een gepubliceerd image? Plaats het Compose-bestand uit de
[release](https://github.com/Kabelkrant/recorder/releases) in de projectmap.
Voor een bestaande opnamemap kun je `./data`
vervangen door een absoluut NAS-pad. Behoud het gedeelte `:/data`. Schakel
een eerdere Humax-taak uit. Bewaar `.humax.json` bij de opnames.

## 2. Instellen en starten

### Docker bridge (standaard)

Pas in het [CPU-voorbeeld](docker-compose.yml) of het
[Quick Sync-voorbeeld](docker-compose.qsv.yml) de twee IP-adressen aan.
Dit zijn de relevante regels onder `services.recorder`:

```yaml
    ports:
      - "8045:8045"                # Webinterface (HTTP)
      - "51000-51003:51000-51003"  # Actieve FTP: dataverbindingen vanaf de Humax

    environment:
      HUMAX_HOST: "192.168.1.50"     # IP van de Humax
      FTP_ACTIVE_IP: "192.168.1.20"  # LAN-IP van de Docker-server
      TZ: "Europe/Amsterdam"
```

- **Webinterface:** verander alleen het getal links van `:` als je een andere
  webpoort wilt. Met `"8080:8045"` open je `http://192.168.1.20:8080`.
- **Actieve FTP:** gebruik voor `FTP_ACTIVE_IP` het LAN-adres van de server
  of NAS dat de Humax kan bereiken. Laat de vier poorten aan beide kanten
  gelijk. De Humax gebruikt ze voor bestandslijsten en opnames.

De korte notatie bindt aan alle hostinterfaces. Beperk op een server met
meerdere netwerken de koppelingen tot het LAN-adres, bijvoorbeeld
`"192.168.1.20:8045:8045"` en `"192.168.1.20:51000-51003:51000-51003"`.

Zie de [volledige lijst met variabelen](README.md#instellingen) voor
planning, toegang, FTP-poort, bewaartermijn en video. Expliciete variabelen
hebben voorrang. Laat een variabele weg als je het veld in de webinterface
wilt wijzigen. Laat bij bridge `FTP_ACTIVE_IP` bij de eerste start ingesteld:
`WEB_BIND=auto` gebruikt dit als signaal om in de container op alle
IPv4-interfaces te luisteren. Zonder terugbeladres luistert `auto` alleen
op localhost.

### Alternatief: hostnetwerk

Gebruik [docker-compose.host.yml](docker-compose.host.yml) met
`network_mode: host` zonder `ports:` en zonder `FTP_ACTIVE_IP`. Stel
`WEB_BIND` in op het LAN-adres van de server of `127.0.0.1` voor uitsluitend
lokale toegang. Kies met `WEB_PORT` een vrije webpoort (standaard `8045`).
De tuner krijgt automatisch het lokale adres
van de FTP-controleverbinding. Voor Quick Sync kun je hetzelfde blok
`devices:` uit het QSV-voorbeeld toevoegen.

**Overstappen:** behoud de volumepaden. Controleer bij de overstap naar
bridge of er nog een lokaal luisteradres is opgeslagen. Kies dan
`WEB_BIND: "auto"` en `WEB_PORT: "8045"` in Compose om dat te overschrijven.
Controleer bij de overstap naar hostmodus dat ook het lokale terugbeladres
leeg is. Gebruik zo nodig `FTP_ACTIVE_IP: ""`. Maak de container na een
wijziging aan het netwerk opnieuw aan.

### Project starten

Op Linux: controleer met `docker compose config --quiet` en start met
`docker compose up -d` (of `docker compose up -d --build` bij een lokale build).
Op Synology:

1. Open **Container Manager → Project → Maken**.
2. Gebruik projectnaam `recorder` en pad `/docker/recorder` (op volume 1).
3. Kies het bestaande `docker-compose.yml` in deze map. Als DSM alleen
   een editor toont, plak daar de volledige inhoud van dat bestand.
4. Laat Web Station uit. Er is geen extra poortkoppeling nodig.
5. Kies **Gereed** en laat het project het image ophalen of bouwen en starten.
   Controleer het containerlog.

`init: true` laat Docker stopsignalen doorgeven en beëindigde subprocessen
opruimen. De opstartcode wisselt naar de eigenaar van `config` en stelt
de apparaatgroepen in. De webserver, planner en FFmpeg draaien daarna
onder die gebruiker.

Voor een eigen niet-rootgebruiker kun je optioneel `user: "UID:GID"` met
de juiste numerieke waarden opnemen onder de service. Die gebruiker moet
zelf beide mappen kunnen beschrijven. Voor Quick Sync heeft die gebruiker
ook de groep van het apparaat nodig, bijvoorbeeld via `group_add`. De
standaardopstartcode regelt dit automatisch bij het wisselen van gebruiker.

Ontbreekt een apparaat, dan kan Docker het project weigeren te starten.
Verwijder in dat geval het `devices:`-blok en maak de container opnieuw aan.
Bij een beschikbaar apparaat maar mislukte Quick Sync-conversie probeert
de standaardinstelling automatisch nogmaals met de CPU. De hardwareversnelling
betreft het **encoderen**; decoderen, schalen en de-interlacing gebruiken de CPU.
Er draait één conversie tegelijk. Dit kan tegelijk met Jellyfin belasting geven.

### Extra beveiliging

Optioneel: voeg dit blok toe onder `services.recorder`, op dezelfde hoogte
als `volumes:`. De opnamemap en configuratiemap blijven beschrijfbaar.

```yaml
    read_only: true
    tmpfs:
      - /tmp:size=64m,mode=1777
    cap_drop: [ALL]
    cap_add: [SETUID, SETGID]
    security_opt:
      - no-new-privileges:true
```

- `read_only` maakt het bestandssysteem van de container alleen-lezen.
  `tmpfs` houdt `/tmp` beschrijfbaar voor onder andere de videotest, met
  een limiet van 64 MiB.
- `cap_drop` en `cap_add` beperken de rechten bij het opstarten tot het
  wisselen van gebruiker en groepen. Houd deze regels bij elkaar.
- `no-new-privileges` voorkomt dat een proces extra rechten krijgt door
  een programma te starten.

### Logrotatie

Het standaardvoorbeeld gebruikt de loginstellingen van je Docker-server.
Als die de loggrootte niet beperken, kun je dit blok toevoegen onder
`services.recorder`, op dezelfde hoogte als `volumes:`:

```yaml
    logging:
      driver: json-file
      options:
        max-size: "5m"
        max-file: "3"
```

Docker bewaart dan maximaal drie logbestanden van ongeveer 5 MiB per stuk.
Het logboek in de webinterface blijft apart in de database staan.

## 3. Lokale HTTP-toegang

Ga naar `http://<server-IP>:8045`. Zonder `WEB_ACCESS_CODE` of
`WEB_ACCESS_CODE_FILE` maakt Recorder bij de eerste start een unieke
code aan in `config/toegangscode.txt`. Open dit privébestand via
de server of File Station en voer de code in op het aanmeldscherm. Deze
code geeft volledige beheerrechten. Deel het bestand niet. De sessie
verloopt na twaalf uur of bij herstart van de container. Een lokale code
wijzig je bij **Instellingen → Webserver**. Bij verlies van de lokale
code: stop Recorder, verplaats het bestand naar een veilige privémap
en start opnieuw. Opnames en instellingen blijven behouden.

HTTP en FTP gebruiken geen versleuteling. Houd beide op een vertrouwd
netwerk. De server accepteert alleen verbindingen vanaf privé-IPv4-adressen
(RFC 1918) en localhost. Stel de dienst niet via internet beschikbaar.
Een eigen proxy mag HTTP of HTTPS aanbieden. Behoud de oorspronkelijke
`Host` inclusief eventuele poort en de `Origin`-header, plus `Range` en
`If-Range` voor het afspelen. Bied de app aan op `/` zonder subpad.
`WEB_HOSTNAME` en `TRUSTED_PROXY` uit de eerste versie vervallen. Controleer
bij een upgrade je netwerktoegang en laat oude proxybeveiliging intact.

De server opent FTP naar de Humax op `HUMAX_PORT` (standaard 21). De Humax opent voor lijsten en
downloads verbindingen terug naar de server op TCP 51000–51003. Wanneer
aanmelden lukt en `LIST` mislukt, controleer het terugbeladres, de vier
poortkoppelingen en de retourrichting. Recorder accepteert alleen data van
het IPv4-adres van de tuner. Als een netwerkproxy dat adres vervangt, kies
dan hostnetwerk. Geen poort hoeft vanaf internet bereikbaar te zijn.

## 4. Eerste gebruik

1. Zet de Humax aan. Ga naar **Instellingen → Algemeen**.
   Vul de viercijferige FTP-pincode in en sla op. Typ deze uitsluitend in de
   webinterface. FTP zelf verzendt gegevens onversleuteld.
2. Kies **Test uitvoeren**. De diagnose probeert beide mappen te beschrijven,
   maakt korte H.264-testvideo's via Quick Sync en CPU en vraagt de FTP-lijst
   op. Kies **Rapport kopiëren** om de resultaten te delen. Het rapport bevat
   geen opnamenamen, inloggegevens of bestandsinhoud.
3. Kies **Nu synchroniseren** en volg **Logboek**. Deze opdracht loopt
   standaard maximaal één uur vanaf het starten (`MANUAL_SYNC_MINUTES`), ook buiten de planning. Na de twee
   inventarisaties (90 seconden ertussen) worden de nieuwste opnames eerst
   gekopieerd. De catalogus wordt na de synchronisatie bijgewerkt. Ook bij
   een onderbreking worden reeds voltooide downloads opnieuw geïnventariseerd.
4. Een MP4 en miniatuur worden automatisch aangemaakt. Klik op een opname
   om de proxy te bekijken of te downloaden. **Origineel voor VLC** levert
   de ongewijzigde `.ts`. De browser speelt de 360p-versie. De eerste
   audiostream wordt naar AAC omgezet indien aanwezig. Extra geluidssporen
   en ondertiteling blijven alleen in het origineel. Bij een conversiefout
   kun je opnieuw proberen via de opname.
5. Controleer onder **Instellingen** de dagelijkse tijdvakken. Standaard is
   dat 01:00–02:00 in de ingestelde tijdzone. Kies niet-overlappende tijdvakken
   binnen één dag, met ruim voldoende tijd voor de overdracht. Een opname
   moet in één tijdvak passen. Zonder tijdvakken blijft handmatig starten
   mogelijk. De planner wekt de tuner zelf niet. De videowachtrij loopt ook
   buiten deze tijdvakken door.
6. Stel onder **Instellingen → Videoconversie** de encoder in. Standaard
   gebruikt Recorder de CPU. De aparte videotest controleert de beschikbare
   encoders zonder FTP-verbinding. Zie [Intel Quick Sync](README.md#intel-quick-sync).

## 5. Bewaren en herstellen

Automatisch verwijderen staat standaard **uit**. Vergrendel eerst de
opnames die je wilt bewaren. Schakel daarna desgewenst automatisch verwijderen
in. De termijn begint bij de eerste bevestigde afwezigheid, ook wanneer
opruimen nog uitstaat. De app verwijdert alleen bij een volgende geslaagde
synchronisatie, na de ingestelde bewaartermijn (standaard 168 uur), met twee gelijke inventarisaties
waarin nog andere opnames voorkomen. Een lege lijst, FTP-fout of ongelijke
metingen leiden niet tot opruimen. Als je de allerlaatste opname op de
Humax wist, blijft die lokale kopie dus staan tot er weer een betrouwbare
inventaris is. Terugkeer van een opname zet de termijn terug.

De verwijdering geldt voor de beheerde `.ts`, bijbestanden, miniatuur en
proxy op de NAS en is definitief. Het slot beschermt tegen deze automatische
verwijdering. Ontgrendelen kan bij de volgende controle direct tot opruimen
leiden als de termijn al voorbij is. Losse lokale `.ts`-bestanden zonder
overeenkomstige registratie in `.humax.json` worden nooit automatisch gewist.
Op de tuner wordt uitsluitend gelezen.

Maak vóór ingebruikname en upgrades een back-up van beide persistente
mappen. Stop het project voor een consistente kopie van SQLite. De map
`config/proxies` kan opnieuw worden opgebouwd; de database bevat ook de
sloten en het logboek (laatste 2.000 regels). Herstel database en opnames
als samenhangende set.

## 6. Updates en teruggaan

Plan een update buiten de synchronisatie en videoconversie. Lees de
release-opmerkingen. Bewaar je eigen paden en netwerkinstellingen. Bij
een kanaaltag (`latest` voor stabiele versies of `beta` voor testversies) haal je het nieuwe image op en
maak je de container opnieuw aan. Alleen herstarten houdt het oude image.
Gebruik in Container Manager de image-update en bouw het project opnieuw
met hetzelfde Compose-bestand. Via de terminal in de projectmap:

```sh
docker compose pull
docker compose up -d
docker compose logs --tail=50
```

Kies voor een vaste versie de `image:`-regel uit `docker-compose.pinned.yml`
bij de release. Om terug te gaan, herstel je de vorige versietag, controleer
je de databasecompatibiliteit en voer je dezelfde stappen uit. Herstel zo
nodig de bijbehorende back-up. Controleer na afloop de diagnose en de sloten.

## Ontwikkeltests

In een aparte Python-omgeving met `requirements.txt`, FFmpeg en ffprobe:
`python -m unittest -b`. Optioneel: `python browser_test.py` met Playwright
en Chromium. De browsertest onderschept alle aanvragen met de Flask-testclient.
Zie `FTP-onderzoek.md` voor de beperkingen van de tuner.
