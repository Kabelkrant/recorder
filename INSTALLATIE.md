# Recorder voor Synology Container Manager en Linux

Gebruik het Linux-image voor amd64 uit GitHub Container Registry (GHCR).
Op een Synology met Container Manager heb je het Compose-bestand en twee
blijvende mappen nodig. Je NAS hoeft zelf geen software te compileren.

## 1. Mappen op de NAS

Maak in **File Station** een map `docker/recorder` met twee submappen.
Bij een ander volume of een andere gedeelde map pas je de paden aan.

| Pad | Doel |
|---|---|
| `/volume1/docker/recorder` | Projectmap met `docker-compose.yml` |
| `/volume1/docker/recorder/config` | Privémap met instellingen, pincode, SQLite-database, logboek, vergrendelingen en proxy's |
| `/volume1/docker/recorder/data` | Originele opnames, Humax-bijbestanden en `.humax.json` |

Maak `config` als gewone gebruiker aan (UID vanaf 1000). De container
neemt bij de start de eigenaar en groep van deze map over. Geef deze
gebruiker lees- en schrijfrechten in `config` en `data`. Houd
`config` privé; de FTP-client moet zijn pincode kunnen lezen. De
configuratiemap en de opnamemap worden respectievelijk `/config` en `/data`
binnen de container. Bewaar geen andere media in de opnamemap.

Download `docker-compose.yml` uit de gewenste [release](https://github.com/Kabelkrant/recorder/releases).
Plaats het in de projectmap. Voor een bestaande opnamemap kun je `./data`
vervangen door een absoluut NAS-pad. Behoud het gedeelte `:/data`. Schakel
een eerdere Humax-taak uit. Bewaar `.humax.json` bij de opnames.

## 2. Instellen en starten

Vervang de voorbeeldwaarden in `environment`:

| Variabele | Betekenis |
|---|---|
| `HUMAX_HOST` | Vast IPv4-adres van de Humax. `192.0.2.10` is een voorbeeld. |
| `WEB_HOSTNAME` | DNS-naam van de HTTPS-proxy, zonder schema, poort of pad |
| `WEB_BIND` | `127.0.0.1` voor een lokale proxy of het interne IPv4-adres van de NAS |
| `WEB_PORT` | Vrije lokale TCP-poort, standaard `8045` |
| `TRUSTED_PROXY` | Werkelijk IPv4-bronadres van de proxy zoals de container dat ziet |
| `TZ` | Lokale tijdzone voor de planning, standaard `Europe/Amsterdam` |

Stel de toegang in volgens stap 3 voordat je de webinterface gebruikt.
Voor Quick Sync activeer je de drie uitgecommentarieerde `devices`-regels.

1. Open **Container Manager → Project → Maken**.
2. Gebruik projectnaam `recorder` en pad `/docker/recorder` (op volume 1).
3. Kies het bestaande `docker-compose.yml` in deze map. Als DSM alleen
   een editor toont, plak daar de volledige inhoud van dat bestand.
4. Laat Web Station uit. Er is geen extra poortkoppeling nodig.
5. Kies **Gereed** en laat het project het image ophalen en starten.
   Controleer het containerlog. Op Linux gebruik je `docker compose up -d`.

`network_mode: host` is nodig voor de gekozen actieve FTP-aanpak. De webserver
luistert uitsluitend op het ingestelde adres. De opstartcode gebruikt kort de
rechten om naar de DSM-gebruiker en de apparaatgroepen te wisselen. Daarna
draaien webserver, planner en FFmpeg onder de DSM-gebruiker. Er is geen
privileged-modus, Docker-socket of aparte beheerpoort.

Ontbreekt een
apparaat, dan kan Docker het project weigeren te starten. Verwijder in dat
geval het `devices:`-blok inclusief beide regels en maak de container opnieuw aan.
Bij een beschikbaar apparaat maar mislukte Quick Sync-conversie probeert
de standaardinstelling automatisch nogmaals met de CPU. De hardwareversnelling
betreft het **encoderen**; decoderen, schalen en de-interlacing gebruiken de CPU.
Er draait één conversie tegelijk. Dit kan tegelijk met Jellyfin belasting geven.

## 3. Beveiligde toegang

Gebruik een interne reverse proxy op HTTPS-poort 443 met een geldig certificaat.
Stuur door naar `http://WEB_BIND:WEB_PORT` met je eigen waarden. De app
vertrouwt de proxy voor de login. **Beveilig alle routes**, bijvoorbeeld met
Basic Authentication. Controleer dat anonieme aanvragen op `/`, `/api` én
`/media/1/original` worden geweigerd. De app controleert de TCP-afzender en
de Host-header. Andere processen op de proxyserver kunnen ook deze ingang
gebruiken. Gebruik een vertrouwd netwerk voor de interne HTTP-verbinding.

Behoud de oorspronkelijke `Host` (`proxy_set_header Host $host;`), de
`Origin`-header, `Range` en `If-Range`. Zet caching en buffering van grote
downloads uit. Stuur de Basic Authentication-header na controle niet door
naar de NAS (`proxy_set_header Authorization "";`). Gebruik de volledige
hostnaam zonder subpad. Rechtstreeks browsen naar het NAS-IP geeft 403.

De NAS opent FTP naar de Humax op TCP-poort 21. De Humax opent voor lijsten en
downloads verbindingen terug naar de NAS op TCP 51000–51031. Wanneer
aanmelden lukt en `LIST` mislukt, controleer deze retourrichting. Geen
poort hoeft vanaf internet bereikbaar te zijn.

## 4. Eerste gebruik

1. Zet de Humax aan. Ga via de beveiligde site naar **Instellingen**.
   Vul de viercijferige FTP-pincode in en sla op. Typ deze uitsluitend in de
   webinterface. FTP zelf verzendt gegevens onversleuteld.
2. Kies **Test uitvoeren**. De diagnose probeert beide mappen te beschrijven,
   maakt korte H.264-testvideo's via Quick Sync en CPU en vraagt de FTP-lijst
   op. Kies **Rapport kopiëren** om de resultaten te delen. Het rapport bevat
   geen opnamenamen, inloggegevens of bestandsinhoud.
3. Kies **Nu synchroniseren** en volg **Logboek**. Deze opdracht loopt
   maximaal één uur vanaf het starten, ook buiten de planning. Na de twee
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

## 5. Bewaren en herstellen

Automatisch verwijderen staat aanvankelijk **uit**. Vergrendel eerst de
opnames die je wilt bewaren. Schakel daarna desgewenst automatisch verwijderen
in. De termijn begint bij de eerste bevestigde afwezigheid, ook wanneer
opruimen nog uitstaat. De app verwijdert alleen bij een volgende geslaagde
synchronisatie, minstens 168 uur later, met twee gelijke inventarisaties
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
een kanaaltag (`beta` of later `stable`) haal je het nieuwe image op en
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
