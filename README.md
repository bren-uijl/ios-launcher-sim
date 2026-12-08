# iOS-launcher simulator

Publieke testomgeving om de twee launchers uit het launcher-onderzoek naast elkaar in een browser te testen, zonder ze op een telefoon te zetten:

- **Launcher-iOS** (`net.adnan120hz.launcher`) - uit [adnan120hz/launcher-ios-for-android](https://github.com/adnan120hz/launcher-ios-for-android), elke run vers gebouwd uit de broncode
- **Folio** (`com.mccal.folio`) - uit [McCal-Codes/folio](https://github.com/McCal-Codes/folio), de officiële release-APK (0.6.9.2) met SHA-256-check
- **Tellerium** (`com.mccal.folio.liquid`) - uit [qxmcu/tellerium](https://github.com/qxmcu/tellerium), een liquid-glass-take op Folio, de nieuwste release-APK

## Hoe het werkt

1. Ga naar het tabblad **Actions** en start de workflow **Android-simulator** (Run workflow).
2. De runner bouwt Launcher-iOS, downloadt Folio, start Android in Docker (redroid), installeert beide launchers en zet er een browserscherm omheen (ws-scrcpy).
3. De link naar het scherm verschijnt bovenaan de run-pagina en in een automatisch issue. Open de link, klik links op het apparaat (localhost:5555) en je kunt rondklikken.
4. Wisselen tussen de twee launchers: druk op Home en kies; met Altijd stel je er een in als standaard.
5. Klaar? Annuleer de run in het Actions-tabblad. Een sessie stopt automatisch na ongeveer 6 uur.

## Waarschuwingen

- De trycloudflare-link is open zonder wachtwoord: deel hem niet en log nergens in met persoonlijke accounts.
- Launcher-iOS is een debug-build uit de upstream-broncode; dit is een persoonlijke testopstelling, geen officiële distributie.

## Credits

- De simulator (sim.sh + workflow) is door Bren Uijl gemaakt (samen met Vibe), oorspronkelijk voor de SmartIsland-fork, en hier aangepast om twee launchers naast elkaar te testen.
- De geteste apps komen uit [adnan120hz/launcher-ios-for-android](https://github.com/adnan120hz/launcher-ios-for-android) en [McCal-Codes/folio](https://github.com/McCal-Codes/folio): er staat geen code van die repo's hier, Launcher-iOS wordt bij elke run vers gekloond en gebouwd en Folio komt uit de officiële release.
