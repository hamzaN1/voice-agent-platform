#!/bin/sh
# Place a test call from the softphone sim and print the media address the PBX
# advertises in its SDP answer. It must be an address your phones can reach
# (the host LAN IP in bridge mode / behind NAT), never a 172.x container IP.
set -e
cd "$(dirname "$0")/../.."
docker exec vap-softphone-sim asterisk -rx 'pjsip set logger on' >/dev/null
PY=python; [ -x .venv/bin/python ] && PY=.venv/bin/python
"$PY" scripts/telephony_check.py --ari-port 8189 --endpoint PJSIP/600@pbx --context phone-out
docker logs --since 30s vap-softphone-sim 2>&1 | sed 's/\x1b\[[0-9;]*m//g' \
  | grep -A40 'SIP/2.0 200 OK' | grep -m1 -E '^c=IN IP4' | sed 's/^/PBX advertises media at: /'
docker exec vap-softphone-sim asterisk -rx 'pjsip set logger off' >/dev/null
