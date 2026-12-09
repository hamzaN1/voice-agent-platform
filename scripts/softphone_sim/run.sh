#!/bin/sh
# Start the test phone. PBX_HOST: the address phones use to reach the PBX.
set -e
cd "$(dirname "$0")"
: "${PBX_HOST:?set PBX_HOST to the PBX address, e.g. the host LAN IP}"
. ../../.env
docker rm -f vap-softphone-sim >/dev/null 2>&1 || true
# Same image as the PBX; only the rendered config differs.
docker run -d --name vap-softphone-sim --network host \
  -e PBX_HOST="$PBX_HOST" -e SIP_PORT="${SIP_PORT:-5070}" \
  -e SOFTPHONE_PASSWORD="$SOFTPHONE_PASSWORD" -e ARI_USER="$ARI_USER" -e ARI_PASSWORD="$ARI_PASSWORD" \
  -v "$PWD/conf:/etc/asterisk-templates:ro" \
  --entrypoint sh vap-asterisk:dev -c '
    for f in /etc/asterisk-templates/*.conf; do
      envsubst "\$PBX_HOST \$SIP_PORT \$SOFTPHONE_PASSWORD \$ARI_USER \$ARI_PASSWORD" < "$f" > "/etc/asterisk/$(basename "$f")"
    done
    exec asterisk -f -vvv'
echo "waiting for registration..."
for i in $(seq 1 20); do
  if docker exec vap-softphone-sim asterisk -rx "pjsip show registrations" 2>/dev/null | grep -q Registered; then
    echo "registered as 6001 to $PBX_HOST"; exit 0
  fi
  sleep 1
done
echo "registration failed"; docker exec vap-softphone-sim asterisk -rx "pjsip show registrations"; exit 1
