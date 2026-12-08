# iOS-launcher simulator

Publieke testomgeving om de twee APK's uit [adnan120hz/launcher-ios-for-android](https://github.com/adnan120hz/launcher-ios-for-android) te testen zonder ze op een telefoon te zetten:

- **Launcher-iOS** (`net.adnan120hz.launcher`) - een iOS-stijl home screen met Liquid Glass-dock, Control Center en App Library
- **Kamera-iOS** (`net.adnan120hz.camera26`) - een iOS 26-stijl camera-app

## Hoe het werkt

1. Ga naar het tabblad **Actions** en start de workflow **Android-simulator** (Run workflow).
2. De runner bouwt beide APK's vers uit de broncode, start Android in Docker (redroid), installeert beide apps en zet er een browserscherm omheen (ws-scrcpy).
3. De link naar het scherm verschijnt bovenaan de run-pagina en in een automatisch issue. Open de link, klik links op het apparaat (localhost:5555) en je kunt rondklikken.
4. Wil je de launcher als echte launcher testen: druk op Home en kies hem als standaard.
5. Klaar? Annuleer de run in het Actions-tabblad. Een sessie stopt automatisch na ongeveer 6 uur.

## Waarschuwingen

- De trycloudflare-link is open zonder wachtwoord: deel hem niet en log nergens in met persoonlijke accounts.
- De APK's zijn debug-builds uit de upstream-broncode; dit is een persoonlijke testopstelling, geen officiële distributie.

## Credits

- De simulator (sim.sh + workflow) is door Bren Uijl gemaakt (samen met Vibe), oorspronkelijk voor de SmartIsland-fork, en hier aangepast om beide APK's te bouwen en te testen.
- De geteste apps komen volledig uit [adnan120hz/launcher-ios-for-android](https://github.com/adnan120hz/launcher-ios-for-android) van Adnan.120hz: er staat geen code van die repo hier, hij wordt bij elke run vers gekloond en gebouwd.
