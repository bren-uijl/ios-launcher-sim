#!/bin/bash
# Draait de twee iOS-launchers uit het launcher-onderzoek in Android-in-Docker op
# een GitHub-runner, met een browserscherm (ws-scrcpy) eromheen zodat Bren kan
# rondklikken:
#   1. Launcher-iOS (adnan120hz/launcher-ios-for-android) - zelf gebouwd uit broncode
#   2. Folio (McCal-Codes/folio) - officiële release-APK met SHA-256-check
#   3. Tellerium (qxmcu/tellerium) - liquid-glass-take op Folio, nieuwste release-APK
# v8: idem, plus commandokanaal: de runner pollt elke 10s een verborgen wachtrij op uijl.org
#     (token via repo-variable SIMCMD_TOKEN), voert nieuwe opdrachten uit en post de
#     uitvoer als reactie op het simulator-issue. Zo kan Vibe de sim bedienen.
# v7: gebaseerd op de smartisland-simulator (v4: gpu_mode=guest, ashmem uit
#     redroid-modules, images 16/15/14/13). Test twee LAUNCHERS naast elkaar;
#     met de Home-knop kies je in Android welke van de twee je gebruikt.
set -x
set -o pipefail
cd "$GITHUB_WORKSPACE"
export PATH="$PATH:$ANDROID_HOME/platform-tools"
exec > >(tee -a sim.log) 2>&1

IMAGES="redroid/redroid:16.0.0-latest redroid/redroid:15.0.0-latest redroid/redroid:14.0.0-latest redroid/redroid:13.0.0-latest"
LAUNCHER_IOS_PKG="net.adnan120hz.launcher"
FOLIO_PKG="com.mccal.folio"
FOLIO_APK="Folio-0.6.9.2.apk"
FOLIO_SHA="879ee4d43163c33d8d6583ffcfa718fcf69a62b46c17665d5c9fe8481a3892e0"
FOLIO_URL="https://github.com/McCal-Codes/folio/releases/download/v0.6.9.2/Folio-0.6.9.2.apk"

diag() {
  echo "=== DIAGNOSTIEK ==="
  echo "--- kernel:"; uname -r
  echo "--- lsmod binder/ashmem:"; lsmod | grep -Ei 'binder|ashmem' || echo "(geen)"
  echo "--- /dev binder/ashmem:"; ls -la /dev/binder /dev/hwbinder /dev/vndbinder /dev/ashmem 2>/dev/null || echo "(geen)"
  echo "--- ro.hardware.egl:"; timeout 15 docker exec redroid /system/bin/getprop ro.hardware.egl 2>&1 || true
  echo "--- adb devices:"; adb devices -l 2>&1 || true
  echo "--- docker containers:"; docker ps -a --format '{{.Names}}: {{.Status}}' 2>&1 || true
  echo "--- docker logs redroid (laatste 40):" ; docker logs redroid --tail 40 2>&1 || true
  echo "--- logcat via docker exec (laatste 60):" ; timeout 20 docker exec redroid /system/bin/logcat -d 2>&1 | tail -60 || true
  echo "--- dmesg flinger/graphics/crash:" ; sudo dmesg | grep -iE 'flinger|graphic|gralloc|crash|fatal|zygote|egl' | tail -25 || true
  echo "--- dmesg (laatste 15):" ; sudo dmesg 2>/dev/null | tail -15 || true
}

fail() {
  { diag; echo; echo "=== LAATSTE 40 REGELS VAN sim.log ==="; tail -40 sim.log; } > sim-tail.log 2>/dev/null || true
  gh issue create --title "Simulator mislukt" --body-file sim-tail.log || true
  exit 1
}

# 1a. Launcher-iOS bouwen uit de broncode van adnan120hz
git clone --depth 1 https://github.com/adnan120hz/launcher-ios-for-android.git launcher-src || fail
cd launcher-src
SDKM="$[REDACTED:entropy:48]"
[ -x "$SDKM" ] || SDKM=sdkmanager
yes | "$SDKM" "platforms;android-37" >/dev/null 2>&1 || true
GRADLE_OK=""
for i in 1 2 3 4; do
  if ./gradlew :launcher:assembleDebug --stacktrace; then GRADLE_OK=1; break; fi
  echo "gradle-poging $i faalde (bv. Maven 429), over 60s opnieuw..."
  sleep 60
done
[ -n "$GRADLE_OK" ] || fail
mv launcher/build/outputs/apk/debug/launcher-debug.apk ../Launcher-iOS.apk || fail
cd ..

# 1b. Folio: officiële release-APK downloaden en de SHA-256 controleren
curl -sL --max-time 300 -o "$FOLIO_APK" "$FOLIO_URL" || fail
echo "$FOLIO_SHA  $FOLIO_APK" | sha256sum -c - || fail

# 1c. Tellerium: nieuwste release-APK (package com.mccal.folio.liquid, kan naast Folio)
TELLERIUM_URL=$(curl -s https://api.github.com/repos/qxmcu/tellerium/releases/latest | grep -o 'https://[^"]*\.apk' | head -1)
[ -n "$TELLERIUM_URL" ] || fail
curl -sL --max-time 300 -o Tellerium.apk "$TELLERIUM_URL" || fail

ls -la Launcher-iOS.apk "$FOLIO_APK" Tellerium.apk || fail

# 2. binder-module moet er echt in, anders start Android nooit op
if ! sudo modprobe binder_linux devices="binder,hwbinder,vndbinder"; then
  echo "binder-module ontbrak, linux-modules-extra installeren..."
  sudo apt-get update -qq && sudo apt-get install -y -qq "linux-modules-extra-$(uname -r)" || true
  sudo modprobe binder_linux devices="binder,hwbinder,vndbinder" || fail
fi
lsmod | grep -i binder || fail

# 3. ashmem: moderne kernels (zoals 7.0) hebben hem niet meer in de boom.
#    Probeer hem te bouwen uit redroid-modules; lukt het niet, dan verder
#    zonder (sommige redroid-versies redden zich met memfd).
if ! sudo modprobe ashmem_linux 2>/dev/null; then
  echo "ashmem-module ontbreekt, bouwen uit redroid-modules..."
  sudo apt-get install -y -qq "linux-headers-$(uname -r)" git kmod make gcc >/dev/null 2>&1 || true
  rm -rf redroid-modules
  git clone --depth 1 https://github.com/remote-android/redroid-modules.git || true
  if [ -d redroid-modules ]; then
    (cd redroid-modules && sudo make install >/dev/null 2>&1) || echo "ashmem-build faalde (niet fataal, verder zonder)"
  fi
  sudo modprobe ashmem_linux 2>/dev/null && echo "ashmem geladen" || echo "geen ashmem beschikbaar"
fi

# 4. Beurtelings de nieuwste images proberen (16, 15, 14, 13).
#    gpu_mode=guest = software rendering via ANGLE (de enige juiste mode
#    op een GPU-loze runner). Init-regels elke ronde printen.
BOOTED=""
for IMG in $IMAGES; do
  echo "=== POGING MET $IMG ==="
  docker rm -f redroid >/dev/null 2>&1 || true
  adb disconnect >/dev/null 2>&1 || true
  if ! docker run -d --privileged --security-opt apparmor:unconfined --name redroid -p 5555:5555 \
      "$IMG" \
      androidboot.redroid_width=720 androidboot.redroid_height=1600 \
      androidboot.redroid_dpi=320 androidboot.redroid_gpu_mode=guest; then
    echo "docker run faelde voor $IMG"
    continue
  fi
  for i in $(seq 1 50); do
    BOOT=$(timeout 15 docker exec redroid /system/bin/getprop sys.boot_completed 2>/dev/null | tr -d '\r')
    [ "$BOOT" = "1" ] && { BOOTED="$IMG"; break; }
    echo "--- $IMG poging $i:"
    sudo dmesg | grep -i ' init:' | tail -2 || true
    sleep 10
  done
  if [ -n "$BOOTED" ]; then break; fi
  echo "=== $IMG bootte niet, oorzaak zoeken:"
  timeout 20 docker exec redroid /system/bin/logcat -d 2>&1 | grep -iE 'flinger|fatal|crash|graphic|egl' | tail -15 || true
  sudo dmesg | grep -iE 'flinger|graphic|gralloc|crash|fatal|egl' | tail -15 || true
done
[ -n "$BOOTED" ] || { echo "Geen enkele redroid-image bootte"; fail; }
echo "GEBOOT MET: $BOOTED"

# 5. adb opzetten (voor de APK-installatie en ws-scrcpy)
adb connect localhost:5555 || fail
adb devices

# 6. Beide launchers installeren; docker-fallback per APK
install_apk() {
  APK="$1"
  if ! timeout 300 adb -s localhost:5555 install -r -g "$APK"; then
    echo "adb-install faelde voor $APK, docker-fallback:"
    docker cp "$APK" redroid:/data/local/tmp/ || fail
    timeout 180 docker exec redroid /system/bin/pm install -r -g "/data/local/tmp/$APK" || fail
  fi
}
install_apk Launcher-iOS.apk
install_apk "$FOLIO_APK"
install_apk Tellerium.apk
timeout 60 adb -s localhost:5555 shell monkey -p "$LAUNCHER_IOS_PKG" -c android.intent.category.LAUNCHER 1 || true

# 7. Browserscherm: ws-scrcpy op poort 8000
git clone --depth 1 https://github.com/NetrisTV/ws-scrcpy.git || fail
cd ws-scrcpy
timeout 900 npm install --no-audit --no-fund || fail
nohup npm start -- --port 8000 > ../wss.log 2>&1 &
cd ..
WSS=""
for i in $(seq 1 60); do
  if curl -s -o /dev/null -w "%{http_code}" --max-time 5 http://localhost:8000 | grep -q 200; then WSS=ok; break; fi
  sleep 3
done
[ -n "$WSS" ] || { echo "ws-scrcpy startte niet"; tail -40 wss.log; fail; }

# 8. Tunnel naar buiten (willekeurige trycloudflare-URL, geen account nodig)
curl -sL --max-time 120 https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o cloudflared && chmod +x cloudflared || fail
nohup ./cloudflared tunnel --url http://localhost:8000 > tunnel.log 2>&1 &
URL=""
for i in $(seq 1 30); do
  URL=$(grep -o 'https://[a-zA-Z0-9-]*\.trycloudflare\.com' tunnel.log | head -1)
  [ -n "$URL" ] && break
  sleep 2
done
[ -n "$URL" ] || { echo "tunnel kwam niet op"; tail -40 tunnel.log; fail; }

# 9. URL delen: bovenaan de run-pagina en als issue
echo "### 🔗 Android-simulator: $URL" >> "$GITHUB_STEP_SUMMARY"
echo "SIMULATOR-DRAAIT $URL"
ISSUE_URL=$(gh issue create --title "Android-simulator draait" --body "De simulator staat aan: $URL (Android-image: $BOOTED)

Er staan nu twee iOS-launchers in:
- Launcher-iOS ($LAUNCHER_IOS_PKG, zelf gebouwd uit broncode) - al geopend
- Folio ($FOLIO_PKG, officiële release 0.6.9.2) - de winnaar van het launcher-onderzoek
- Tellerium (com.mccal.folio.liquid, nieuwste release) - liquid-glass-take op Folio, kan naast Folio

Open de link, klik links op het apparaat (localhost:5555) en je ziet het scherm.

- Wisselen tussen de launchers: druk op Home en kies; met 'Altijd' stel je er een in als standaard (in Instellingen > Apps > Standaard-apps > Home-app kun je dat weer ongedaan maken).
- Stoppen: annuleer de run in het Actions-tabblad (of tegen Vibe zeggen).
- De link werkt tot de run stopt (max 6 uur).
- Let op: de link is niet beveiligd met een wachtwoord, deel hem dus niet. Log nergens in met persoonlijke accounts." ) || true
ISSUE_NR=$(echo "$ISSUE_URL" | grep -oE "[0-9]+$")
echo "ISSUE-NR: $ISSUE_NR"

# 11. Commandokanaal: Vibe kan opdrachten geven via een wachtrij op uijl.org
#     Regels in de wachtrij: "<id> <base64-opdracht>"; de runner slaat uitgevoerde id's op.
if [ -n "$SIMCMD_TOKEN" ] && [ -n "$ISSUE_NR" ]; then
  (
    touch /tmp/simcmd_done.txt
    while true; do
      CODE=$(curl -s -o /tmp/simcmd_q.txt -w '%{http_code}' --max-time 10 "https://uijl.org/static/simcmd-$SIMCMD_TOKEN-queue.txt?i=$RANDOM$RANDOM")
      if [ "$CODE" = "200" ] && [ -s /tmp/simcmd_q.txt ]; then
        while IFS=' ' read -r CID B64; do
          [ -z "$CID" ] && continue
          grep -q "^$CID$" /tmp/simcmd_done.txt && continue
          echo "$CID" >> /tmp/simcmd_done.txt
          CMD=$(echo "$B64" | base64 -d 2>/dev/null)
          [ -z "$CMD" ] && continue
          OUT=$(timeout 180 bash -c "$CMD" 2>&1 | tail -c 3000)
          { echo "simcmd #$CID:"; echo '\`\`\`'; echo "$OUT"; echo '\`\`\`'; } > /tmp/simcmd_body.md
          gh issue comment "$ISSUE_NR" --body-file /tmp/simcmd_body.md >/dev/null 2>&1 || true
        done < /tmp/simcmd_q.txt
      fi
      sleep 10
    done
  ) &
  echo "COMMANDOKANAAL ACTIEF"
else
  echo "geen SIMCMD_TOKEN of issue-nummer: commandokanaal uit"
fi

# 10. Sessie vasthouden tot annuleren of de time-out
sleep 20880
