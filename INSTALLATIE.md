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
Quick Sync. Recorder ondersteunt uitsluitend het Linux-hostnetwerk.
Sla het gekozen bestand op als `docker-compose.yml`.
In `data` staan de originele opnames
met alle bijbestanden. In `config` staan instellingen, toegangscodes,
diagnoseresultaten en het logboek.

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
| `/volume1/docker/recorder/config` | Privémap met instellingen, inloggegevens en logboek |
| `/volume1/docker/recorder/data` | Originele opnames, Humax-bijbestanden, MP4, JPG en JSON per opname |

Maak `config` als gewone gebruiker aan (geen root). De container
neemt bij de start de eigenaar en groep van deze map over. Geef deze
gebruiker rechten om `config` en `data` te lezen, te beschrijven en te betreden. Houd
`config` privé; de FTP-client moet zijn pincode kunnen lezen. De
configuratiemap en de opnamemap worden respectievelijk `/config` en `/data`
binnen de container. Bewaar geen andere media in de opnamemap.

Gebruik je een gepubliceerd image? Plaats het Compose-bestand uit de
[release](https://github.com/Kabelkrant/recorder/releases) in de projectmap.
Voor een bestaande opnamemap kun je `./data`
vervangen door een absoluut NAS-pad. Behoud het gedeelte `:/data`. Schakel
een eerdere Humax-taak uit. Lees bij een upgrade eerst [de migratiestappen](#oude-ontwikkelversie).

### Maprechten en extra groepen

Een container krijgt de DSM-groepslidmaatschappen van een gebruiker niet
automatisch mee. Toegang via de groep `administrators` in File Station
kan daardoor in Recorder ontbreken, ook bij dezelfde eigenaar. Controleer
bij een startfout eerst de gekoppelde mappen en de lees- en schrijfinstelling
van de koppelingen. Geef in **File Station → Eigenschappen → Machtiging**
de gebruiker van Recorder rechtstreeks toegang tot de opnamemap, inclusief
het betreden van de map. Controleer ook de rechten op bestaande opnames en
de overerving voor nieuwe bestanden. Houd de configuratiemap privé.

Wil je rechten per groep beheren? Geef een aparte opslaggroep alleen de
benodigde rechten op de opnamemap en voeg de **numerieke groeps-ID** toe
onder `services.recorder`, op dezelfde hoogte als `volumes:`:

```yaml
    group_add:
      - "23456"  # Voorbeeld: vervang door de GID van de opslaggroep op de NAS
```

Maak de container daarna opnieuw aan. Gebruik geen beheerdersgroep en geef
geen algemene schrijftoegang aan iedereen. De standaardopstartcode behoudt
extra groepen van Docker behalve groep 0 en voegt de apparaatgroepen toe.
**Versie 0.1.0-beta.3** vervangt bij de automatische gebruikerswissel de
extra groepen nog door alleen de apparaatgroepen. Gebruik voor die versie
de rechtstreekse machtiging hierboven.

## 2. Instellen en starten

### Hostnetwerk

Pas in het [CPU-voorbeeld](docker-compose.yml) of het
[Quick Sync-voorbeeld](docker-compose.qsv.yml) de twee IP-adressen aan.
Dit zijn de relevante regels onder `services.recorder`:

```yaml
    network_mode: host

    environment:
      HUMAX_HOST: "192.168.1.50"  # IP van de Humax
      WEB_BIND: "192.168.1.20"    # LAN-IP van de Docker-server of NAS
      WEB_PORT: "8045"            # Webinterface (HTTP)
      TZ: "Europe/Amsterdam"
```

De container deelt de netwerkinterfaces en poorten van de server. Gebruik
geen `ports:` of `networks:` bij deze service.

- **Webinterface:** kies bij `WEB_BIND` een bestaand LAN-adres van de
  server en bij `WEB_PORT` een vrije poort. Met `WEB_PORT: "8080"` open
  je het voorbeeld op `http://192.168.1.20:8080`. Met `WEB_BIND: "auto"`
  of `"127.0.0.1"` is de website alleen op de server zelf bereikbaar.
- **Actieve FTP:** Recorder geeft automatisch het lokale adres van de
  verbinding met de Humax door. De tuner moet dat adres op TCP 51000–51003
  kunnen bereiken. Het luisteradres voor HTTP staat hier los van.
- **Automatische controle:** onder **Instellingen → Algemeen → Synchronisatie**
  kun je automatisch controleren aan- of uitzetten en het interval kiezen
  (1–1440 minuten, standaard drie). Staat `SYNC_INTERVAL_MINUTES` nog in
  je Compose-bestand? Verwijder die regel en maak de container opnieuw aan
  om het interval in de webinterface te kunnen wijzigen. Zie de
  [volledige lijst met variabelen](README.md#instellingen).

### Overstappen naar hostmodus

Gebruik je nog een oud bridge-voorbeeld? Behoud de bestaande volumes en
eventuele `devices:` en `group_add:`. Vervang de poortkoppelingen en
netwerkinstellingen van de service door `network_mode: host`. Stel
`WEB_BIND` en `WEB_PORT` in zoals hierboven. Verwijder `FTP_ACTIVE_IP`,
ook als de waarde leeg is. Recorder negeert oude terugbeladressen.
Maak de container opnieuw aan. Draai maar één instantie per bibliotheek.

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
Kies **Instellingen → Videoconversie → Videoverwerking**. Standaard is
**Alleen CPU** actief. **Intel met CPU-terugval** (`QUICK_SYNC: "true"`)
probeert eerst volledig via Intel te converteren. Daarna probeert Recorder
zo nodig Quick Sync met softwarefilters en uiteindelijk alleen de CPU.
**Hardware verplicht** (`QUICK_SYNC: "required"`) voorkomt beide vormen van
CPU-terugval bij het maken van de proxy. Zie [Intel Quick Sync](README.md#intel-quick-sync)
voor de videotest en de taken die de CPU nog uitvoert.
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
Het logboek in de webinterface staat apart in `config/events.json` (laatste 2.000 regels).

## 3. Lokale HTTP-toegang

Ga naar `http://<server-IP>:8045`. Zonder `WEB_ACCESS_CODE` of
`WEB_ACCESS_CODE_FILE` maakt Recorder bij de eerste start een unieke
code aan in `config/toegangscode.txt`. Open dit privébestand via
de server of File Station en voer de code in op het aanmeldscherm. Deze
code geeft volledige beheerrechten. Deel het bestand niet. De sessie
verloopt na twaalf uur of bij herstart van de container. Een lokale code
wijzig je bij **Instellingen → Webserver**. Kies 8 tot 128 afdrukbare
ASCII-tekens zonder spaties. Gebruik bij voorkeur een lange, unieke code.
Voor `WEB_ACCESS_CODE` en `WEB_ACCESS_CODE_FILE` gelden dezelfde eisen.
Bij verlies van de lokale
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
aanmelden lukt en `LIST` mislukt, controleer of de Humax die poorten
op de server kan bereiken en of het bronadres onderweg behouden blijft.
Recorder accepteert alleen data van het IPv4-adres van de tuner.
Geen poort hoeft vanaf internet bereikbaar te zijn.

### Rechten van het pincodebestand

Bij een lokaal opgeslagen FTP-pincode controleert Recorder de rechten van
`/config/ftp.json` vóór de verbinding met de tuner. In bèta 3 kan de melding
`Fout bij aanmelden: PermissionError` ook wijzen op te ruime bestandsrechten.
Controleer in de containerterminal met `stat -c '%A %a %u:%g %n' /config/ftp.json`
of het een gewoon bestand van de Recorder-gebruiker is. Beperk zo nodig
alleen dit bestand met `chmod 600 /config/ftp.json` en controleer opnieuw.
Kies **Instellingen → Diagnose → Test uitvoeren**. Een herstart is niet nodig. Deel nooit de inhoud.
Als anderen de pincode konden lezen, wijzig die dan op de tuner en in
Recorder en controleer de rechten na het opslaan nogmaals.

## 4. Eerste gebruik

1. Zet de Humax aan. Ga naar **Instellingen → Algemeen**.
   Vul de viercijferige FTP-pincode in en sla op. Typ deze uitsluitend in de
   webinterface. FTP zelf verzendt gegevens onversleuteld.
2. Kies **Instellingen → Diagnose → Test uitvoeren**. De diagnose probeert beide mappen te beschrijven,
   maakt korte H.264-testvideo's via Quick Sync en CPU en vraagt de FTP-lijst
   op. Kies **Rapport kopiëren** om de resultaten te delen. Het rapport bevat
   geen opnamenamen, inloggegevens of bestandsinhoud.
3. Kijk boven **Opnames** wanneer Recorder de Humax voor het laatst heeft
   gecontroleerd. De eerste meting gebeurt automatisch zodra adres en pincode
   bekend zijn. Elke opname verschijnt al bij de eerste meting. Bij de volgende
   meting kan Recorder ook een groeiende opname gaan volgen.
4. Tijdens de download kan Recorder al een miniatuur en een 540p-proxy
   van dezelfde opname maken. De videowachtrij verwerkt één
   opname tegelijk. Lukt het niet om een beeld uit de `.ts` te halen, dan
   probeert Recorder het opnieuw met de voltooide MP4. Het mintgroene afspeelsymbool
   geeft aan dat je al tijdens de conversie kunt kijken. Klik op de miniatuur of op de regel
   ernaast om een opname te openen. Met **↑** en **↓** ga je door de lijst,
   met **Enter** open je de geselecteerde opname. Het slotje rechts bedien
   je apart. **Download proxy** levert na de conversie een gewone MP4
   met dezelfde resolutie als de proxy.
   **Download origineel** levert na de broncontrole de ongewijzigde `.ts`
   voor bijvoorbeeld VLC. De eerste
   audiostream wordt indien aanwezig gekopieerd of omgezet naar AAC. Extra geluidssporen
   en ondertiteling blijven alleen in het origineel. Bij een conversiefout
   kun je opnieuw proberen via de opname.
5. Controleer onder **Instellingen → Algemeen → Synchronisatie** het interval
   (standaard drie minuten). Staat er **Docker** bij het veld, wijzig dan
   `SYNC_INTERVAL_MINUTES` in Compose. Als de tuner uit staat probeert Recorder het
   na dat interval opnieuw. Lokale videoconversies gaan gewoon door.
6. Stel onder **Instellingen → Videoconversie** de gewenste stand in.
   De videotest onder **Instellingen → Diagnose** heeft geen FTP-verbinding nodig. De stand geldt
   vanaf de volgende conversie. Stop eerst een eventuele synchronisatie
   als je de container wilt herstarten. Een onderbroken proxy wordt bij
   opstarten opnieuw ingepland en begint vanaf het begin.

### Voortgang per opname

Boven de lijst staan de aantallen actieve downloads, conversies en wachtende
opnames, plus de laatst gemeten vrije ruimte. Kies **In verwerking** voor
groeiende opnames, lopende metingen, downloads en conversies. Met **Proxy bezig of in wachtrij**
zie je ook welke opnames nog op een proxy wachten.

Bij **Wordt opgenomen** is de eindgrootte nog onbekend. Je ziet dan de
ontvangen bytes en de verwerkte speelduur zonder percentages of resterende tijd.
**Eindcontrole** betekent dat de FTP-overdracht van de video is beëindigd en
Recorder controleert of de opname compleet is.

Bij een stabiele opname toont **Downloaden** (blauw) hoeveel van de bestanden voor die
opname is ontvangen, in bytes en als percentage. Ook Humax-bijbestanden
tellen mee. De gemiddelde snelheid bepaalt de geschatte resterende tijd.
Bij 100% kan de controle van de bestanden nog bezig zijn. Een afgebroken
download verdwijnt uit de lijst; eerder opgeslagen bestanden blijven behouden.

**Proxy maken** (mintgroen) toont de gebruikte videomethode, de verstreken
tijd en de snelheid zodra FFmpeg die doorgeeft. `2×` betekent twee seconden video
per seconde verwerkingstijd. Bij gelijktijdige verwerking staan beide balken
onder dezelfde opname. Zolang de totale speelduur onbekend is, toont Recorder
bij een vroege conversie welk percentage van de `.ts` FFmpeg heeft ingelezen.
Ingelezen beelden zijn pas afspeelbaar zodra het fragment is afgerond.
Bij een conversie vanuit een volledig bestand gebruikt Recorder de speelduur
voor het percentage en de resterende tijd, als die bekend is.
Bij een nieuwe poging begint het percentage opnieuw en blijft de verstreken
tijd doorlopen. In het logboek staan de pogingen, de succesvolle methode,
de tijd vanaf de start van de miniatuur tot de controle van de MP4 en de
gemiddelde snelheid over die periode.
De webinterface vraagt tijdens het verwerken elke seconde de voortgang
op uit het geheugen. Daarvoor leest Recorder geen opnamebestanden en
schrijft het geen voortgang naar schijf.

### Afspelen tijdens het opnemen

**Instellingen → Algemeen → Synchronisatie → Downloaden tijdens opnemen**
(`GROWING_DOWNLOADS`, standaard `true`) werkt bij automatisch controleren.
Kies `false` als je pas wilt downloaden zodra de opname stabiel is.
Handmatig synchroniseren wacht altijd op stabiliteit.

Recorder herkent groei aan twee opeenvolgende FTP-metingen. Met een leesbare
`.hmt` kan Recorder een nieuwe opname volgen vanaf 8 MiB en 30 seconden
opnametijd. De klok van de Docker-server en die van de Humax moeten kloppen.
Stabiele downloads gaan voor. Groeien er meerdere opnames, dan kiest Recorder
de oudste. Er is één FTP-overdracht tegelijk. Tijdens die overdracht wachten
andere downloads en inventarisaties, soms tot na de hele uitzending.

Recorder leest vanaf het begin en gebruikt de tijdsignalen van de uitzending
om ongeveer twee minuten achter de Humax te blijven. Ontbreken de tijdsignalen,
dan schat Recorder de snelheid op basis van de bestandsgrootte en de verstreken
opnametijd. Bij een korte opname kan die afstand kleiner zijn. De afspeelbalk
groeit mee met de beschikbare fragmenten. Je kunt al kijken voordat de
Humax stopt met opnemen.

Het einde van de FTP-overdracht kan ook betekenen dat Recorder de Humax heeft
ingehaald. Daarom blijven video, miniatuur en proxy voorlopig. Recorder
controleert de grootte, de opname en alle bijbestanden na de overdracht met
het ingestelde aantal gelijke metingen over minstens 90 seconden. Pas daarna
zijn de originele bestanden beschikbaar. Bij verdere groei, uitval of een
afwijking stopt de voorlopige stream. De opnameregel toont vervolgens
**Wacht op stabiele opname**. Na de gewone stabiliteitscontrole haalt
Recorder de opname opnieuw op vanaf het begin. De vroege poging duurt
maximaal twaalf uur. Na een herstart kan Recorder opnieuw een poging doen.
De Humax ondersteunt geen hervatting vanaf een bytepositie.

### Afspelen tijdens de conversie

Vanaf 2 MiB ontvangen video
probeert Recorder de conversie te starten zodra de encoder vrij is. Hiervoor
gebruikt Recorder het groeiende tijdelijke bestand op het opnamevolume.
FFmpeg wacht op nieuwe gegevens als het de download inhaalt. Een tragere
encoder laat de FTP-overdracht doorgaan. De ingestelde videoversnelling,
snelheidslimiet en audiokeuze blijven gelden.

Een `.ts` kan midden in een groep van onderling afhankelijke beelden
beginnen. Ontbreken de gegevens om het beeld te herkennen, dan probeert
Recorder de analyse opnieuw met de eerste 4 en zo nodig 8 MiB. Aan het
begin kan het beeld kort stilstaan of ontbreken tot het eerste bruikbare
beeld. Recorder wijzigt het origineel niet.

Bij een korte of snelle overdracht kan de download al klaar zijn voordat de
encoder begint. Kan Recorder de eerste beelden niet analyseren of mislukt
de vroege conversie, dan probeert de videowachtrij het opnieuw met de
volledige opname. Bij weinig vrije ruimte krijgt de download voorrang:
Recorder controleert tijdens de vroege conversie of er nog ruimte is voor
het bekende restant van de overdracht plus 256 MiB. Houd daarnaast ruimte
vrij voor de verdere groei en de proxy.

Je kunt kijken zodra er twee complete fragmenten van ongeveer twee seconden klaar zijn.
Open je de opname eerder, dan wacht de speler daarop. Sommige browsers
vragen je nog een keer op **Afspelen** te drukken.

De afspeelbalk toont drie delen:

- **Mintgroen:** tot de huidige afspeelpositie.
- **Lichtgrijs:** al beschikbaar om verder te kijken.
- **Donkergrijs:** nog in bewerking.

Klik of sleep op de balk om te springen. Met de focus op de balk springen
**←** en **→** vijf seconden. Je kunt tot het einde van het beschikbare
deel zoeken. De balk volgt de complete fragmenten en kan daardoor iets
achterlopen op het conversiepercentage. Bij een onbekende speelduur groeit
de balk met de beschikbare video en staat er rechts `–:–`.

Haal je de conversie in, dan wacht de speler en gaat hij verder zodra er
meer beeld is. Sluit de speler met **Esc**, het kruisje of door buiten het
venster te klikken of te tikken. De conversie gaat dan door. Na de
conversie blijft dezelfde HLS-stream open. De bediening, afspeelpositie
en een eventuele pauze blijven behouden. Ook als je de opname later opent,
gebruik je dezelfde afspeelbalk.

Nieuwe proxy’s gebruiken HLS met gefragmenteerde MP4. De browser moet
H.264 en eventueel AAC ondersteunen, met Media Source Extensions of ingebouwde
HLS-ondersteuning. Lukt dat niet, dan probeert de speler na de conversie
het bestand rechtstreeks te openen. Eerdere gewone MP4’s behouden de
browserbediening. Onder **ⓘ → Proxy → Opslag** zie je het formaat.
De speler gebruikt dezelfde aanmelding als de rest van Recorder. Een extra
poort, externe videodienst of instelling is niet nodig.

### Proxy downloaden

Kies **Download proxy** voor een gewone MP4. Bij een HLS-proxy kopieert
FFmpeg de beeld- en geluidssporen zonder hercodering naar een tijdelijk
bestand op het opnamevolume. Het kan even duren voordat de browser de
download start. Houd bij een reverse proxy rekening met deze wachttijd
bij het instellen van de leestime-out.

Recorder controleert vooraf of de grootte van de proxy plus 64 MiB vrij is.
Er kunnen twee HLS-proxydownloads tegelijk lopen. Bij dezelfde opname
delen ze één tijdelijke kopie, ieder met een eigen leespositie. Na de
laatste overdracht of het afbreken ervan komt de ruimte weer vrij.
Bij annuleren tijdens de voorbereiding kan FFmpeg de kopie nog afmaken.
Bestaande gewone MP4’s en originele `.ts`-bestanden kun je direct downloaden.

### Meten en begrenzen

Onder **Instellingen → Videoconversie** gelden de volgende keuzes voor
nieuwe conversies. Bestaande MP4’s en lopende conversies blijven intact.
Nieuwe proxy’s krijgen 540 beeldlijnen (960 × 540 bij breedbeeld).
De speler toont de werkelijke resolutie, ook bij oudere 360p-opnames.
De Intel-encoders gebruiken voor 540p een videodoelbitrate van 1.912,5 kbit/s,
2,25 keer de eerdere 850 kbit/s. Reken met 96 kbit/s AAC op ongeveer
0,90 GB per uur voor de proxy. Bij gekopieerd geluid kan dit afwijken.
De CPU-encoder gebruikt CRF 23. De bitrate hangt dan af van de beelden.

- **Maximale conversiesnelheid** (`PROXY_SPEED`): `0` is onbeperkt.
  `1`, `2` en `4` begrenzen met FFmpeg `-readrate` het inlezen van de
  lokale opname. Bij `2` duurt een uur video ongeveer een halfuur of langer.
  Dit kan de piekbelasting verlagen. Korte pieken blijven mogelijk en de
  totale CPU-tijd kan gelijk blijven. Downloads hebben een eigen tempo.
- **Geluid** (`PROXY_AUDIO`): `auto` kopieert de eerste audiostream als
  het AAC-LC is met één of twee kanalen en 44,1 of 48 kHz. De oorspronkelijke
  bitrate blijft dan behouden. Bij andere formaten, zoals MP2, gebruikt
  Recorder AAC snel. Mislukt de conversie met gekopieerd geluid, dan probeert
  Recorder bij een FFmpeg- of validatiefout dezelfde videoroute met AAC snel.
  `fast` en `standard` zetten geluid altijd om naar AAC-stereo op 96 kbit/s.
  De snelle encoder kan iets anders klinken. Kies `standard` voor de
  audiomethode van bèta 6. Een opname zonder geluid blijft stil.
- **Intel-voorkeur** (`INTEL_PREFERENCE`): `qsv` begint met Quick Sync,
  `vaapi` met VAAPI. Bij een fout probeert Recorder de andere geschikte
  Intel-route. **Hardware verplicht** blijft CPU-terugval voor video uitsluiten.

Kies **Instellingen → Diagnose → Prestatietest starten** als er geen conversie of andere taak loopt.
De Humax mag uit staan. De test maakt in `/tmp` zes seconden 1080i50 met
bewegend testbeeld en synthetisch MP2-stereogeluid. Houd minstens 64 MB
vrij. De test draait zonder snelheidslimiet en gebruikt tijdelijk CPU-tijd,
ook bij **Hardware verplicht**. De videowachtrij wacht tot de meting klaar is.

Met een toegankelijk renderapparaat test Recorder Quick Sync en VAAPI
afzonderlijk. Per route vergelijkt het Bob op 540p met beide AAC-encoders
en twee proeven met AAC snel. Die proeven nemen steeds het bovenste veld
van elk paar. Bij 960×540 blijft de verticale resolutie van dat veld
behouden; bij 640×360 wordt ook verticaal verkleind. De meegeleverde
Intel-filters kunnen geen los veld selecteren. Voor die twee proeven gaan
de beelden daarom naar de CPU voor veldselectie en schalen en terug naar
de GPU voor encoding. Zonder renderapparaat test Recorder alleen de CPU
met YADIF en veldselectie. De uitvoer moet 25 progressieve beelden per
seconde met geluid bevatten. De test past geen instellingen aan.

**CPU** toont de gemiddelde belasting van FFmpeg, waarbij 100% één kern is.
**CPU-tijd** telt gebruikers- en systeemtijd van het FFmpeg-proces op.
**CPU-s/uur** rekent die tijd om naar één uur bronvideo. Vergelijk bij
voorkeur dezelfde videoroute en resolutie. De korte proef is indicatief:
opstartkosten, bronmateriaal en andere taken beïnvloeden de uitkomst.
Het logboek toont ook de CPU-tijd van de geslaagde FFmpeg-poging bij echte
opnames. De afzonderlijke gemiddelde conversiesnelheid omvat ook eventuele
eerdere pogingen en het maken van de miniatuur.

### Opname-informatie

De opnamelijst en de speler tonen de programmatitel uit de `.hmt`. Ontbreekt
de gidstitel, dan gebruikt Recorder de opnametitel uit datzelfde bestand.
Zonder bruikbare titel of zolang de metadata nog niet zijn gedownload, zie
je de titel uit de bestandsnaam. Zoeken en sorteren op titel volgen de
weergegeven naam. De bestandsnamen en mapindeling blijven ongewijzigd.

Onder de titel staan de starttijd, datum (dag/maand), speelduur en, indien
bekend, de zendernaam. Beweeg de muis over de tijd of
datum om ook het jaar te zien. Tot de conversie klaar is, gebruikt Recorder
de opnameduur uit de `.hmt` als die beschikbaar is.

Klik rechts bij een opname op **ⓘ**. Gebruik de tabbladen of de pijltjes
**←** en **→**. Sluit het venster met **Esc**, het kruisje of door buiten
het venster te klikken of te tikken.

- **Programma** toont voor zover beschikbaar de titel, zender, het genre,
  de beschrijving en de geplande en werkelijke opnametijden. Recorder leest
  deze uit de gelijknamige `.hmt` van de iHDR-5200C (formaat `0x0111`).
  Een opname kan eerder beginnen en langer doorlopen dan de uitzending.
  De tijden volgen de tijdzone van Recorder. De lijst gebruikt **Geplande start**
  voor de tijd, datum en sortering. Zonder gidsinformatie zie je de opnametijd.
  De geplande start komt uit de programmagids en kan bij uitloop afwijken
  van het daadwerkelijke begin.
- **Media** toont de analyse van de originele `.ts`, met onder meer
  bestandsgrootte, speelduur, codec, resolutie, framerate, beeldverhouding,
  beeldopbouw, bitrate, geluidssporen en ondertiteling als die bekend zijn.
- **Proxy** toont de analyse van de `.mp4` en de gebruikte conversiemethode.
  Zolang de proxy ontbreekt, zie je de conversiestatus.

Bij het starten, na een download en bij **Vernieuw** verwerkt Recorder ook
nieuwe of gewijzigde HMT-bestanden. Ontbrekende of onbekende gidsgegevens
blokkeren het afspelen niet. De originele bestanden blijven ongewijzigd.
Voor opnames die nog op de Humax staan te wachten zijn de details pas na
de download beschikbaar.

Recorder bewaart deze gegevens in de bestaande `.json` per opname. Nieuwe
conversies gebruiken de analyses die FFprobe al uitvoert. Bij bestaande
opnames wordt een ontbrekende analyse pas uitgevoerd als je **Media** of
**Proxy** opent. Dat kan de NAS-schijven wekken. Je hoeft hiervoor geen
opnames opnieuw te downloaden of te converteren.

### Synchronisatie en pauzeren

De knop in de menubalk volgt **Instellingen → Algemeen → Synchronisatie**:

- **Automatisch controleren aan:** kies **Synchronisatie onderbreken** om de
  lopende ronde en volgende controles te stoppen. De knop verandert in
  **Synchronisatie hervatten**. De pauze blijft na een herstart gelden.
- **Automatisch controleren uit:** kies **Nu synchroniseren** voor één
  FTP-meting en het downloaden van stabiele opnames. Tijdens de ronde
  kun je met dezelfde knop de **Synchronisatie stoppen**.

Bij de eerste meting staat
**Stabiliteit controleren** naast nieuwe opnames. Groeit de `.ts`, dan zie
je **Wordt opgenomen**. Elke wijziging in omvang, tijd of bijbestanden
laat de telling voor die opname opnieuw beginnen. Bij een interval van
één minuut zijn minstens drie automatische metingen nodig om de minimale
90 seconden te halen. Bij alleen handmatig gebruik herhaal je de controle
zelf. Recorder controleert de bron opnieuw na de overdracht.

Recorder gebruikt één FTP-verbinding tegelijk. Als het volgende interval
verstrijkt tijdens een download, volgt de controle na de lopende opname
en haar bijbestanden. Een offline tuner, lege of mislukte inventarisatie
onderbreekt de reeks. De metingen staan alleen in het geheugen. Een
herstart of hervatting begint met een nieuwe meting. De actuele status
en eventuele FTP-fout staan boven de opnames. Het logboek vermeldt
voltooide downloads, geen controlepogingen of herhaalde verbindingsfouten.

**Na een fabrieksreset of formattering:** controleer het IP-adres, de
FTP-instelling en de pincode van de Humax. Bij **Instellingen → Diagnose →
Test uitvoeren** betekent `FTP: {"lijst": true, "opnames": 0}` dat de
verbinding werkt en er geen opnames zijn gevonden. De diagnose zelf telt
niet mee als synchronisatie.

Bij een lege FTP-lijst toont Recorder bovenaan **Opnamelijst leeg, wacht op
bevestiging**. Na het ingestelde aantal opeenvolgende lege metingen over
minimaal 90 seconden verschijnt **Niet gevonden op Humax** bij eerder
gesynchroniseerde opnames. Ze vallen dan ook onder **Van Humax verdwenen**.
Deze tijdelijke melding staat alleen in het geheugen. Een FTP-fout, herstart
of niet-lege lijst beëindigt de reeks. Eerder bevestigde datums blijven bij
een lege lijst behouden. Een lege lijst start geen bewaartermijn en leidt
nooit tot verwijdering. Zodra de Humax weer opnames bevat, geldt het
[gewone bewaarbeleid](#automatisch-opruimen). Vergrendel opnames die je
wilt bewaren voordat de Humax weer opneemt.

Bij stoppen of onderbreken blijft Recorder volledig gedownloade opnames
verwerken. De voorlopige proxy van de afgebroken download verdwijnt en de
bijbehorende stream stopt. Dat gebeurt ook als de controle van de bron
of de bijbestanden mislukt.
Het bestand dat nog werd overgedragen begint bij een volgende synchronisatie
opnieuw, als het nog op de Humax staat. Een lokale schrijf- of opruimactie
die al begonnen is mag eerst afronden. Het ingestelde interval blijft bewaard.

## 5. Bewaren en herstellen

### Bestandsbeheer

De standaardmap is `/data/2026-12-30/` voor opnames van 30 december 2026.
Kies een andere [mapstructuur](README.md#mapstructuur-en-bijbestanden) via
**Instellingen → Algemeen → Opslag** of bijvoorbeeld `FOLDER_LAYOUT: "YYYY/MM/DD"`
onder `environment:`. Bestaande opnames blijven staan.

- Verplaats of hernoem een volledige set binnen `/data`, met behoud van
  extensies en wijzigingstijden. Stop Recorder bij grote verplaatsingen of
  als je via een ander bestandssysteem kopieert. Bewerk geen bestanden
  tijdens synchronisatie of conversie.
- Recorder herkent ook lokale `.ts`-bestanden. Bij het starten en na elke
  downloadronde bouwt Recorder de bibliotheek in het geheugen op. Ook na een
  onderbroken synchronisatie verschijnen de voltooide downloads. Klik na
  handmatige wijzigingen boven de opnames op **Vernieuw**. Dit leest de
  lokale bestanden zonder de tuner te benaderen. Verborgen mappen en NAS-systeemmappen die
  beginnen met `.`, `#` of `@` worden overgeslagen.
- Een ontbrekende `.jpg` of `.mp4` wordt opnieuw gemaakt. De `.json`
  bevat onder meer het slot en de bronkoppeling: bewaar dit bestand in je back-up.
  Zonder JSON wordt de opname lokaal geïmporteerd en beschermd tegen opschoning.
  Onbekende MP4- en JPG-bestanden worden niet overschreven. Verplaats ze bij
  een conflict eerst naar een veilige map en probeer de conversie opnieuw.
  Bij beschadigde JSON slaat Recorder de set over en meldt dit in het logboek.
- Verwijder je alle bijbehorende bestanden, dan verdwijnt de opname uit de
  bibliotheek bij de volgende scan. Staat ze nog op de Humax, dan wordt ze opnieuw opgehaald
  bij de volgende synchronisatie. Recorder houdt geen verwijderlijst bij.

### Achtergebleven tijdelijke downloads

Bij stoppen of een verbroken verbinding
verwijdert Recorder de tijdelijke download. Na een stroomstoring of een
geforceerde containerstop kan die nog op schijf staan. Bij het opstarten,
na een downloadronde en bij **Vernieuw** controleert Recorder de mappen
tijdens de gewone scan. Dit werkt ook voor restanten uit bèta 3.

Recorder reserveert de namen `.recorder-xxxxxxxx.humax-part`, met acht
kleine letters, cijfers of underscores. Alleen gewone bestanden met dat
naamformaat, dezelfde eigenaar als het Recorder-proces en één harde koppeling
komen in aanmerking. Bij een bezet synchronisatieslot blijft het bestand
staan. Symbolische koppelingen en verborgen of speciale NAS-mappen worden
overgeslagen. In **Logboek → Opschoning** staat hoeveel ruimte is vrijgemaakt.
Dit staat los van automatisch verwijderen van opnames (`AUTO_DELETE`).

Nieuwe conversies gebruiken een verborgen werkmap `.recorder-video-xxxxxxxx`.
Daarin schrijft FFmpeg alle fragmenten naar één `proxy.mp4` met een tijdelijke
afspeellijst. Recorder controleert de video en fragmentgrenzen, verplaatst
de MP4 naast de opname en bewaart de fragmentindex in de gelijknamige JSON.
De werkmap verdwijnt. Bewaar bij verplaatsen en back-ups de hele set samen.
De opstartscan ruimt achtergebleven eigen werkmappen op als ze niet vergrendeld
zijn en alleen de verwachte tijdelijke bestanden bevatten.

**Oude proxyrestanten (t/m bèta 4)** worden uitsluitend op verzoek opgeruimd.
Zorg dat er geen oude container meer draait. Kies **Instellingen →
Videoconversie → Restanten zoeken**. Bekijk de paden, datum en grootte
voordat je **Getoonde restanten verwijderen** bevestigt. De lijst is vijf
minuten geldig. Verwijderen is definitief.

Recorder zoekt naar `.recorder-xxxxxxxx` met uitsluitend een `proxy.mp4`
van minstens een uur oud en de herkenbare kop van een onvoltooide FFmpeg-MP4.
Map en bestand moeten van de Recorder-gebruiker zijn. Koppelingen, bezette
bestanden, gewijzigde resultaten en onbekende inhoud worden overgeslagen.
Een volgende zoekopdracht vervangt de vorige lijst. De controle staat los
van `AUTO_DELETE` en raakt geen gewone MP4’s naast opnames.

### Slaapstand van de NAS

Recorder scant de opnamemappen niet op een timer. De planner, de lege
videowachtrij en de statusweergave gebruiken gegevens uit het geheugen.
De vrije ruimte wordt bij een scan, na een download en na een conversie gemeten. Bij het
openen van miniaturen, afspelen, synchroniseren, converteren of opslaan
van instellingen kunnen schijven wel actief worden. Pas je bestanden in
`config` handmatig aan, herstart dan de container.

### Automatisch opruimen

Automatisch verwijderen staat standaard **uit**. Vergrendel eerst de
opnames die je wilt bewaren. Schakel daarna desgewenst automatisch verwijderen
in. De termijn begint bij de eerste bevestigde afwezigheid, ook wanneer
opruimen nog uitstaat. De app verwijdert alleen bij een volgende geslaagde
synchronisatie, na de ingestelde bewaartermijn (standaard 168 uur), met minstens twee gelijke inventarisaties
waarin nog andere opnames voorkomen. Een lege lijst, FTP-fout of ongelijke
metingen leiden niet tot opruimen. Als je de allerlaatste opname op de
Humax wist, blijft die lokale kopie dus staan tot er weer een betrouwbare
inventaris is. Terugkeer van een opname zet de termijn terug.

De verwijdering geldt voor de beheerde `.ts`, bijbestanden, miniatuur en
proxy op de NAS en is definitief. Het slot beschermt tegen deze automatische
verwijdering. Ontgrendelen kan bij de volgende controle direct tot opruimen
leiden als de termijn al voorbij is. Losse lokale `.ts`-bestanden zonder
geldige bronregistratie in de bijbehorende JSON worden nooit automatisch gewist.
Op de tuner wordt uitsluitend gelezen.

### Oude ontwikkelversie

Stop de oude container en maak een back-up van `data` en `config`. Behoud
dezelfde volumepaden. Bij de eerste start zonder `config/settings.json`
leest Recorder indien aanwezig de oude `config/humax.sqlite` en
`data/.humax.json`. Instellingen, logboek en vergrendelingen worden
overgenomen voor zover de bestanden nog overeenkomen. Bewaartermijnen
beginnen opnieuw. Controleer de sloten en houd automatisch verwijderen
uit tijdens de overgang.

De oorspronkelijke bestanden en `config/proxies` blijven staan voor herstel.
Reserveer ruimte voor nieuwe MP4's en JPG's naast de opnames. De nieuwe
versie gebruikt een index in het geheugen en heeft na import geen centrale
opnamedatabase meer nodig. Herstel `config` en `data` samen uit je back-up.

## 6. Updates en teruggaan

Ga je terug naar bèta 4 of ouder? Kies vóór de terugkeer **Alleen CPU** of
**Intel met CPU-terugval** en verwijder een eventuele `QUICK_SYNC: "required"`
uit Compose. Eerdere versies kennen de stand **Hardware verplicht** niet.

**Van bèta 7 of eerder:** controleer eerst de [hostmodus](#overstappen-naar-hostmodus).
De tijdvakken vervallen. Zonder eigen tijdschema
start de automatische controle standaard elke drie minuten. Had je lokaal
tijden opgeslagen of de lijst leeggemaakt, zet **Automatisch controleren**
dan zelf aan. Een nog ingestelde `SYNC_WINDOWS` zet die optie uit en
vergrendelt haar, tenzij je expliciet `AUTO_SYNC` opgeeft. Verwijder
`SYNC_WINDOWS` en `MANUAL_SYNC_MINUTES` uit Compose. Controleer na de
upgrade ook de [nieuwe opties](README.md#instellingen).

Vanaf bèta 12 gebruikt Recorder voor nieuwe proxy’s HLS. Bestaande MP4’s
hoef je niet om te zetten. Let bij teruggaan op lange opnames: oudere
versies kunnen JSON-bestanden groter dan 64 KiB overslaan en kennen
de fragmentindex niet. Bewaar een back-up van de volledige opnamesets.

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
je de compatibiliteit van de opslag en voer je dezelfde stappen uit. Herstel zo
nodig de bijbehorende back-up. Controleer na afloop de diagnose en de sloten.

## Ontwikkeltests

In een aparte Python-omgeving met `requirements.txt`, FFmpeg en ffprobe:
`python -m unittest -b`. Optioneel: `python browser_test.py` en
`python browser_preview_test.py` met Playwright en Chromium met H.264/AAC.
De tweede test speelt een synthetische opname af tijdens een gesimuleerde
FTP-download via loopback, controleert beide voortgangsbalken en het
hervatten van de speler. Ook test hij twee kijkers bij afronding van de
conversie en het opnieuw openen van de opname. Beide browsertests
onderscheppen alle aanvragen met de Flask-testclient.
Zie `FTP-onderzoek.md` voor de beperkingen van de tuner.
