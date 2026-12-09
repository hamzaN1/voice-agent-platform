#!/bin/sh
# Render /etc/asterisk from templates using environment variables, then run
# Asterisk in the foreground. Only the variables listed below are substituted,
# so Asterisk's own ${VAR} dialplan syntax is left untouched.
set -eu

: "${SIP_PORT:=5070}"
: "${RTP_START:=30000}"
: "${RTP_END:=30099}"
: "${ARI_BIND:=127.0.0.1}"
: "${ARI_PORT:=8188}"
: "${ARI_USER:=vap}"
: "${ARI_PASSWORD:=change-me-ari}"
: "${AGENT_HOST:=127.0.0.1}"
: "${AGENT_AUDIOSOCKET_PORT:=9093}"
: "${AGENT_HTTP_PORT:=8701}"
: "${SOFTPHONE_PASSWORD:=change-me-6001}"
: "${RECEPTION_PASSWORD:=change-me-6002}"
: "${LOCAL_NET:=192.168.0.0/16}"
: "${EXTERNAL_IP:=}"
: "${TRUNK_ENABLED:=false}"
export SIP_PORT RTP_START RTP_END ARI_BIND ARI_PORT ARI_USER ARI_PASSWORD AGENT_HOST \
  AGENT_AUDIOSOCKET_PORT AGENT_HTTP_PORT SOFTPHONE_PASSWORD RECEPTION_PASSWORD LOCAL_NET

# NAT: only advertise an external address when one is configured. Without it,
# Asterisk puts its own interface address in SDP, which is right for LAN use.
NAT_LINES=""
if [ -n "$EXTERNAL_IP" ]; then
  NAT_LINES="external_media_address=${EXTERNAL_IP}
external_signaling_address=${EXTERNAL_IP}"
fi
export NAT_LINES

# local_net: networks Asterisk reaches without NAT (comma-separated). Peers
# outside these get EXTERNAL_IP in SDP/Contact. Loopback is always local.
LOCAL_NET_LINES="local_net=127.0.0.0/8"
for net in $(echo "$LOCAL_NET" | tr ',' ' '); do
  LOCAL_NET_LINES="${LOCAL_NET_LINES}
local_net=${net}"
done
export LOCAL_NET_LINES

VARS='$SIP_PORT $RTP_START $RTP_END $ARI_BIND $ARI_PORT $ARI_USER $ARI_PASSWORD $AGENT_HOST $AGENT_AUDIOSOCKET_PORT $AGENT_HTTP_PORT $SOFTPHONE_PASSWORD $RECEPTION_PASSWORD $LOCAL_NET_LINES $NAT_LINES'
for f in /etc/asterisk-templates/*.conf; do
  envsubst "$VARS" < "$f" > "/etc/asterisk/$(basename "$f")"
done

# Optional SIP trunk: rendered from trunk env vars only when enabled.
: > /etc/asterisk/pjsip_trunk.conf
if [ "$TRUNK_ENABLED" = "true" ] && [ -f /etc/asterisk-templates/trunk/pjsip_trunk.conf.tpl ]; then
  envsubst '$TRUNK_HOST $TRUNK_PORT $TRUNK_USERNAME $TRUNK_PASSWORD $TRUNK_DID' \
    < /etc/asterisk-templates/trunk/pjsip_trunk.conf.tpl > /etc/asterisk/pjsip_trunk.conf
fi

chown -R asterisk:asterisk /etc/asterisk /var/spool/asterisk
exec /usr/sbin/asterisk -f -U asterisk -G asterisk -vvv
