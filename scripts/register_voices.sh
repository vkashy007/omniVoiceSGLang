#!/usr/bin/env bash
# Register all WAV files from a source directory as voices.
# Usage: ./scripts/register_voices.sh [voices_source_dir] [proxy_url]
#
# Example:
#   ./scripts/register_voices.sh /home/vk/aiapps/tts/storybook/characters/jungle http://localhost:8095

set -euo pipefail

SOURCE_DIR="${1:-./sample_voices}"
PROXY_URL="${2:-http://localhost:8095}"

echo "Registering voices from $SOURCE_DIR → $PROXY_URL"

for wav in "$SOURCE_DIR"/*.wav; do
  [ -f "$wav" ] || continue
  name=$(basename "$wav" .wav)
  echo -n "  $name ... "
  result=$(curl -s -w "\n%{http_code}" -X POST "$PROXY_URL/v1/audio/voices" \
    -F "name=$name" \
    -F "audio_file=@$wav")
  http_code=$(echo "$result" | tail -n1)
  body=$(echo "$result" | head -n1)
  if [ "$http_code" = "200" ]; then
    dur=$(echo "$body" | python3 -c "import sys,json; print(json.load(sys.stdin)['duration_s'])" 2>/dev/null || echo "?")
    echo "ok (${dur}s)"
  else
    echo "FAILED ($http_code): $body"
  fi
done

echo ""
echo "Registered voices:"
curl -s "$PROXY_URL/v1/audio/voices" | python3 -m json.tool
