# Asterisk 22 LTS from Ubuntu 26.04 packages (22 forwards caller keypad
# presses over AudioSocket; 20.6 in Ubuntu 24.04 drops them). The distro build ships
# app_audiosocket / chan_audiosocket, res_pjsip, res_ari, app_mixmonitor and
# func_curl, which is everything this project needs, without compiling
# Asterisk from source.
FROM ubuntu:26.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends asterisk asterisk-modules asterisk-core-sounds-en-gsm curl ca-certificates gettext-base \
    && rm -rf /var/lib/apt/lists/* \
    && rm -rf /etc/asterisk/*

COPY conf/ /etc/asterisk-templates/
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh \
    && mkdir -p /var/spool/asterisk/recording /var/run/asterisk \
    && chown -R asterisk:asterisk /var/spool/asterisk /var/lib/asterisk /var/log/asterisk /var/run/asterisk /etc/asterisk

HEALTHCHECK --interval=10s --timeout=5s --retries=6 \
    CMD asterisk -rx "core show uptime" >/dev/null 2>&1 || exit 1

ENTRYPOINT ["/entrypoint.sh"]
