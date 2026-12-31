# FTP op de Humax iHDR-5200C

Recorder gebruikt alleen leesopdrachten. De FTP-server van dit model heeft
een aantal eigenschappen die van belang zijn voor betrouwbare overdrachten.

| Onderdeel | Waarneming |
|---|---|
| Aanmelden | Gebruikersnaam `HumaxFTP` en de pincode van het apparaat |
| Verbinding | `PORT` werkt; `PASV` en `EPSV` niet |
| Transport | `AUTH TLS` wordt geweigerd; houd FTP binnen een vertrouwd netwerk |
| Mappen | Start in `/media`; `/media/My Video` kan als `/mnt/hd2/My Video` worden gerapporteerd |
| Inventaris | `LIST` geeft een UNIX-lijst met groottes, inclusief bestanden groter dan 4 GiB |
| Metadata | `SIZE`, `MDTM`, `MLST`, `MLSD` en `NLST` zijn niet beschikbaar |
| Hervatten | `REST` wordt geweigerd: een onderbroken bestand begint opnieuw |
| Bestanden | `.ts` met eventuele `.hmt`, `.nts` en `.thm` |

Bij actieve FTP gebruikt Recorder afwisselend TCP 51000–51003. Er is één
overdracht tegelijk. Een bezette poort wordt overgeslagen. Recorder
gebruikt het Linux-hostnetwerk en geeft via `PORT` het lokale adres van
de controleverbinding door. De bron van de terugverbinding moet gelijk
zijn aan het adres van de FTP-server op de controleverbinding.

Een opname die nog loopt is al leesbaar. Tijdens een test leverde `RETR`
meer bytes dan de vooraf opgevraagde bestandsgrootte en meldde de server
toch succescode 226. Bij drie leesproeven kwamen alle vroeg ontvangen bytes
overeen met het begin van de voltooide opname. Dit is geen garantie van FTP.
Recorder vergelijkt minimaal twee inventarisaties over minstens 90 seconden.
Bij een groeiende opname gebeurt die controle na `RETR`. Recorder controleert
ook de ontvangen lengte, de starttijd in de `.hmt` en de kenmerken van de hele
opnamegroep. De definitieve naam wordt pas daarna toegekend.

Een gepauzeerde opname kan tijdelijk stabiel lijken. Latere groei wordt bij
een volgende synchronisatie opnieuw verwerkt. Veranderingen met exact
dezelfde grootte en FTP-wijzigingstijd zijn niet te herkennen. De datum in
de opnamenaam heeft voorrang boven de klok in `LIST`. Zonder bruikbare
datum wordt de dag vóór de eerste overdracht gebruikt.
