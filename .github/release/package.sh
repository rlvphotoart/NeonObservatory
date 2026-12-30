#!/usr/bin/env bash
# Usage: package.sh TAG SOURCE_SHA RUN_ID  (run from repo root, artifacts in ./artifacts)
set -euo pipefail
TAG="$1"; SHA="$2"; RUN="$3"
DATE=$(echo "$TAG" | sed -E 's/^v([0-9]{4})\.([0-9]{2})\.([0-9]{2}).*/\1.\2.\3/')
NAME="${TAG#v}"  # keeps the suffix of a second release on one day, e.g. 2026.12.30.1
LONG=$(date -d "${DATE//./-}" '+%-d %B %Y')
WIN=artifacts/NeonObservatory-Windows-x64/NeonObservatory.exe
MAC=artifacts/NeonObservatory-macOS-arm64/NeonObservatory-macOS-arm64.zip
test -f "$WIN"; test -f "$MAC"
mkdir -p release stage
cp "$WIN" stage/
(cd stage && sha256sum NeonObservatory.exe > SHA256.txt)
cat > stage/START-HERE.txt <<TXT
NeonObservatory - Windows x64 - ${LONG}

Extract this ZIP into a writable folder and double-click NeonObservatory.exe. No Python installation is needed. Load your CCS reference and vehicle logs, choose an Excel output path, and run the check.

Keep this app in a writable user folder rather than Program Files.
These executables are not Authenticode signed. Follow your organization's software policy if Windows blocks execution.

Source commit: ${SHA}
Built and tested in GitHub Actions run ${RUN}.
Windows GUI and physical vehicle/device testing have not been performed for this release.
TXT
WZIP="NeonObservatory-Windows-x64-${NAME}.zip"
(cd stage && zip -q -X "../release/$WZIP" NeonObservatory.exe SHA256.txt START-HERE.txt)
cp stage/NeonObservatory.exe release/
cp "$MAC" "release/NeonObservatory-macOS-arm64-${NAME}.zip"
(cd release && sha256sum "$WZIP" NeonObservatory.exe "NeonObservatory-macOS-arm64-${NAME}.zip" > NeonObservatory-SHA256.txt)
