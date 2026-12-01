#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != Darwin ]] || ! command -v xcodebuild >/dev/null; then
  echo 'Xcode on macOS is required. Use the included GitHub Actions workflow.' >&2
  exit 1
fi
OUT="$PWD/build"
mkdir -p "$OUT"
xcodebuild -project SSNMobile.xcodeproj -target SSNMusic -configuration Release -sdk iphoneos -arch arm64 CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY= CONFIGURATION_BUILD_DIR="$OUT/products" build
APP="$OUT/products/SSNMusic.app"
test -f "$APP/SSNMusic"
file "$APP/SSNMusic" | grep -q 'arm64'
rm -rf "$OUT/Payload"
mkdir "$OUT/Payload"
cp -R "$APP" "$OUT/Payload/"
rm -f "$OUT/SSN.music_iOS_0.2.0_unsigned.ipa"
(cd "$OUT" && /usr/bin/ditto -c -k --sequesterRsrc --keepParent Payload SSN.music_iOS_0.2.0_unsigned.ipa)
echo "Unsigned IPA: $OUT/SSN.music_iOS_0.2.0_unsigned.ipa"
