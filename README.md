# Recorder

Nederlandstalige videobibliotheek voor de **Humax iHDR-5200C**. Recorder
kopieert opnames via actieve FTP naar je NAS, ordent ze op opnamedatum en
maakt automatisch een lichte MP4-versie voor de browser.

**Bèta · Linux x86-64 · Docker Compose · Synology Container Manager**

- [Installatie, beveiliging en updates](INSTALLATIE.md)
- [Docker Compose downloaden](https://raw.githubusercontent.com/Kabelkrant/recorder/main/docker-compose.yml)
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

## Voordat je begint

Je hebt een **interne HTTPS-reverse-proxy met authenticatie** nodig.
De webinterface heeft geen eigen login. De container gebruikt hostnetwerk
voor de actieve FTP-verbinding en luistert standaard alleen op localhost.
Gebruik de app niet rechtstreeks op internet.

Maak eerst de mappen `data` en `config` als gewone gebruiker. Pas de
voorbeeldadressen en paden in `docker-compose.yml` aan. Geef je FTP-pincode
bij de eerste start in de beveiligde webinterface op. Bekijk eerst de
[stappen voor je NAS](INSTALLATIE.md).

```sh
docker compose pull
docker compose up -d
```

Het voorbeeld volgt `ghcr.io/kabelkrant/recorder:beta`. Gebruik een vaste
versie uit een release voor voorspelbare upgrades. Maak voor updates een
back-up van de opnames en de instellingen.

## Compatibiliteit

De FTP-implementatie is getest met de iHDR-5200C. De tuner moet aanstaan
en het IP-adres van de NAS kunnen bereiken. De software ondersteunt geen
ontsleuteling. Gebruik alleen opnames die je mag kopiëren. Andere modellen,
andere FTP-lijstformaten en ARM-processors zijn niet getest.

## Ontwikkeling

`docker build -t recorder:test .` bouwt lokaal. GitHub Actions bouwt en
test wijzigingen op `main` en in pull requests. Tags als `v0.1.0-beta.1`
publiceren na de tests een prerelease met versietag en `beta`; een tag als
`v1.0.0` publiceert een release met versietag en `stable`.

De eigen code valt onder de [MIT-licentie](LICENSE). Voor meegeleverde
software, waaronder FFmpeg en de Intel-driver, gelden de eigen licenties.
Zie de copyrightbestanden in `/usr/share/doc` van het image.
