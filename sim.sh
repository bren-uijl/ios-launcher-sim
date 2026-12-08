#!/bin/bash
# Draait de Launcher-iOS + Kamera-iOS APK's (uit adnan120hz/launcher-ios-for-android)
# in Android-in-Docker op een GitHub-runner, met een browserscherm (ws-scrcpy)
# eromheen zodat Bren kan rondklikken.
# v5: gebaseerd op de smartisland-simulator (v4: gpu_mode=guest, ashmem uit
#     redroid-modules, images 16/15/14/13). Nieuw: bouwt beide APK's zelf uit
#     de broncode en installeert ze allebei, in plaats van een eigen release-APK
#     te downloaden.
set -x
set -o pipefail
cd "$GITHUB_WORKSPACE"
export PATH="$PATH:$ANDROID_HOME/platform-tools"
exec > >(tee -a sim.log) 2>&1

IMAGES="redroid/redroid:16.0.0-latest redroid/redroid:15.0.0-latest redroid/redroid:14.0.0-latest redroid/redroid:13.0.0-latest"
LAUNCHER_PKG="net.adnan120hz.launcher"
CAMERA_PKG="net.adnan120hz.camera26"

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

# 1. Beide APK's bouwen uit de broncode van adnan120hz
git clone --depth 1 https://github.com/adnan120hz/launcher-ios-for-android.git launcher-src || fail
cd launcher-src
SDKM="$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager"
[ -x "$SDKM" ] || SDKM=sdkmanager
yes | "$SDKM" "platforms;android-37" >/dev/null 2>&1 || true
./gradlew :launcher:assembleDebug :camera26:assembleDebug --stacktrace || fail
mv launcher/build/outputs/apk/debug/launcher-debug.apk ../Launcher-iOS.apk || fail
mv camera26/build/outputs/apk/debug/camera26-debug.apk ../Kamera-iOS.apk || fail
cd ..
ls -la Launcher-iOS.apk Kamera-iOS.apk || fail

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
    echo "docker run faalde voor $IMG"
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

# 6. Beide APK's installeren; docker-fallback per APK
install_apk() {
  APK="$1"
  if ! timeout 300 adb -s localhost:5555 install -r -g "$APK"; then
    echo "adb-install faelde voor $APK, docker-fallback:"
    docker cp "$APK" redroid:/data/local/tmp/ || fail
    timeout 180 docker exec redroid /system/bin/pm install -r -g "/data/local/tmp/$APK" || fail
  fi
}
install_apk Launcher-iOS.apk
install_apk Kamera-iOS.apk
timeout 60 adb -s localhost:5555 shell monkey -p "$LAUNCHER_PKG" -c android.intent.category.LAUNCHER 1 || true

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
gh issue create --title "Android-simulator draait" --body "De simulator staat aan: $URL (Android-image: $BOOTED)

Er draaien nu twee apps in:
- Launcher-iOS ($LAUNCHER_PKG) - de iOS-stijl launcher (al geopend)
- Kamera-iOS ($CAMERA_PKG) - de iOS 26-stijl camera (open via het camera-icoon op het beginscherm)

Open de link, klik links op het apparaat (localhost:5555) en je ziet het scherm.

- Wil je de launcher als echte launcher testen: druk op Home en kies Launcher iOS als standaard.
- Stoppen: annuleer de run in het Actions-tabblad (of tegen Vibe zeggen).
- De link werkt tot de run stopt (max 6 uur).
- Let op: de link is niet beveiligd met een wachtwoord, deel hem dus niet. Log nergens in met persoonlijke accounts." || true

# 10. Sessie vasthouden tot annuleren of de time-out
sleep 20880
