#!/usr/bin/env bash
# Quick smoke test for a deployed MOSS-TTS instance.
# Run from anywhere — only requires curl.
#
# Usage:
#   ./scripts/smoke_test.sh <server_url> [voice_name]
#
# Examples:
#   ./scripts/smoke_test.sh http://103.x.x.x:8095
#   ./scripts/smoke_test.sh http://103.x.x.x:8095 Narrator
#   ./scripts/smoke_test.sh http://localhost:8095 Anna

set -euo pipefail

URL="${1:-http://localhost:8095}"
VOICE="${2:-}"
OUTPUT="/tmp/moss_smoke_test.ogg"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
pass() { echo -e "${GREEN}✓${NC} $1"; }
fail() { echo -e "${RED}✗${NC} $1"; FAILED=1; }
warn() { echo -e "${YELLOW}!${NC} $1"; }

FAILED=0

echo ""
echo "MOSS-TTS smoke test → $URL"
echo "────────────────────────────────────────────"

# ── 1. Health check ──────────────────────────────
echo -n "1. Health check ... "
HEALTH=$(curl -sf --max-time 10 "$URL/health" 2>/dev/null || true)
if [ -z "$HEALTH" ]; then
    fail "no response from $URL/health — is the server running?"
    echo ""
    echo "Try: docker compose ps"
    exit 1
fi

BACKEND_OK=$(echo "$HEALTH" | grep -o '"backend_healthy":true' || true)
if [ -n "$BACKEND_OK" ]; then
    pass "healthy  $HEALTH"
else
    fail "proxy up but sgl-omni not ready:  $HEALTH"
    warn "Wait ~2 min for model to load, then retry"
    exit 1
fi

# ── 2. List voices ───────────────────────────────
echo -n "2. List voices ... "
VOICES_JSON=$(curl -sf --max-time 10 "$URL/v1/audio/voices" 2>/dev/null || true)
if [ -z "$VOICES_JSON" ]; then
    fail "could not reach /v1/audio/voices"
    exit 1
fi

VOICE_COUNT=$(echo "$VOICES_JSON" | grep -o '"name"' | wc -l | tr -d ' ')
pass "$VOICE_COUNT voice(s) registered"
echo "   $VOICES_JSON"

# If no voice given on CLI, pick the first registered one
if [ -z "$VOICE" ]; then
    VOICE=$(echo "$VOICES_JSON" | grep -o '"name":"[^"]*"' | head -1 | sed 's/"name":"//;s/"//')
fi

if [ -z "$VOICE" ]; then
    warn "No voices registered yet — skipping TTS test"
    warn "Register a voice first:"
    warn "  curl -X POST $URL/v1/audio/voices -F name=Test -F audio_file=@ref.wav -F ref_text='Your transcript here'"
    echo ""
    echo "────────────────────────────────────────────"
    echo "Partial pass (no voices to test TTS with)"
    exit 0
fi

# ── 3. Single TTS request ────────────────────────
echo -n "3. TTS (voice='$VOICE', Opus) ... "
TEXT="Namaste! This is a quick test of the MOSS TTS system. Is everything working?"

HTTP_CODE=$(curl -s -o "$OUTPUT" -w "%{http_code}" \
    --max-time 60 \
    -X POST "$URL/v1/audio/speech" \
    -H "Content-Type: application/json" \
    -d "{\"input\":\"$TEXT\",\"voice\":\"$VOICE\",\"response_format\":\"opus\"}")

if [ "$HTTP_CODE" != "200" ]; then
    fail "HTTP $HTTP_CODE"
    [ -f "$OUTPUT" ] && echo "   Response body: $(cat "$OUTPUT")"
    FAILED=1
else
    BYTES=$(wc -c < "$OUTPUT" | tr -d ' ')
    if [ "$BYTES" -lt 1000 ]; then
        fail "response only $BYTES bytes — audio may be silent or truncated"
        FAILED=1
    else
        pass "got ${BYTES} bytes of Opus audio → $OUTPUT"
        echo "   Play it: ffplay $OUTPUT  (or open in VLC / drag to browser)"
    fi
fi

# ── 4. Hindi TTS ─────────────────────────────────
echo -n "4. Hindi TTS ... "
HINDI_OUTPUT="/tmp/moss_smoke_test_hindi.ogg"
HINDI_TEXT="Namaste! Aaj hum mathematics ke baare mein baat karenge."

HTTP_CODE=$(curl -s -o "$HINDI_OUTPUT" -w "%{http_code}" \
    --max-time 60 \
    -X POST "$URL/v1/audio/speech" \
    -H "Content-Type: application/json" \
    -d "{\"input\":\"$HINDI_TEXT\",\"voice\":\"$VOICE\",\"response_format\":\"opus\",\"language\":\"Hindi\"}")

if [ "$HTTP_CODE" != "200" ]; then
    fail "HTTP $HTTP_CODE"
    FAILED=1
else
    BYTES=$(wc -c < "$HINDI_OUTPUT" | tr -d ' ')
    if [ "$BYTES" -lt 1000 ]; then
        fail "response only $BYTES bytes"
        FAILED=1
    else
        pass "got ${BYTES} bytes → $HINDI_OUTPUT"
    fi
fi

# ── Summary ──────────────────────────────────────
echo "────────────────────────────────────────────"
if [ "$FAILED" -eq 0 ]; then
    echo -e "${GREEN}All tests passed.${NC} Server is ready."
    echo ""
    echo "Next: run the load test (from the server):"
    echo "  python3 scripts/bench_concurrent.py --users 5 --voice $VOICE --url $URL"
else
    echo -e "${RED}Some tests failed.${NC} Check docker logs:"
    echo "  docker logs moss-sglang-omni | tail -30"
    echo "  docker logs moss-proxy | tail -20"
    exit 1
fi
