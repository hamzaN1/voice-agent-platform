# Software "softphone" for testing Docker networking

A second Asterisk, on the host network, that behaves like a SIP phone:
it registers to the PBX as extension 6001 (through whatever Docker network
mode the PBX uses) and places calls whose audio is bridged to
`scripts/telephony_check.py`. Used to verify two-way RTP through Docker's
port publishing without a physical phone.

    PBX_HOST=192.168.1.20 ./run.sh          # start the test phone
    python scripts/telephony_check.py --ari-port 8189 --endpoint PJSIP/600@pbx
    ./stop.sh
