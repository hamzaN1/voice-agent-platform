; ---------------------------------------------------------------------------
; Optional SIP trunk (rendered only when TRUNK_ENABLED=true).
; Works with typical registration-based providers (e.g. a DID from a VoIP
; carrier). Inbound calls to the DID land in [from-trunk] and reach the agent.
; ---------------------------------------------------------------------------
[trunk-auth]
type=auth
auth_type=userpass
username=${TRUNK_USERNAME}
password=${TRUNK_PASSWORD}

[trunk-aor]
type=aor
contact=sip:${TRUNK_HOST}:${TRUNK_PORT}
qualify_frequency=60

[trunk-reg]
type=registration
transport=transport-udp
outbound_auth=trunk-auth
server_uri=sip:${TRUNK_HOST}:${TRUNK_PORT}
client_uri=sip:${TRUNK_USERNAME}@${TRUNK_HOST}
contact_user=${TRUNK_DID}
retry_interval=60
forbidden_retry_interval=300
expiration=3600
line=yes
endpoint=trunk

[trunk](endpoint-tpl)
context=from-trunk
outbound_auth=trunk-auth
aors=trunk-aor
from_user=${TRUNK_USERNAME}
from_domain=${TRUNK_HOST}
send_pai=yes
trust_id_inbound=no

[trunk-identify]
type=identify
endpoint=trunk
match=${TRUNK_HOST}
