# Asterisk 22.11.0 LTS, built from the official release tarball (checksum
# pinned). Distro packages lag behind (Ubuntu 26.04 ships 22.5); 22.x is
# needed anyway because 20.6 drops caller keypad presses over AudioSocket.
#
# Stage 1 compiles Asterisk with bundled pjproject. Stage 2 is a slim runtime
# that installs only the shared libraries the built binaries actually link.

ARG UBUNTU=ubuntu:24.04

FROM ${UBUNTU} AS build
ARG ASTERISK_VERSION=22.11.0
ARG ASTERISK_SHA256=3bd5ee040509a3d3cd9b1ba9520c18e6ec0a7e7981ca68c457dcd36ba3c54d94
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential pkg-config ca-certificates curl wget bzip2 patch python3 xmlstarlet \
      libssl-dev libxml2-dev libsqlite3-dev uuid-dev libedit-dev libjansson-dev \
      libcurl4-openssl-dev libsrtp2-dev libspeexdsp-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /usr/src
RUN curl -fsSLo asterisk.tar.gz \
      "https://downloads.asterisk.org/pub/telephony/asterisk/releases/asterisk-${ASTERISK_VERSION}.tar.gz" \
    && echo "${ASTERISK_SHA256}  asterisk.tar.gz" | sha256sum -c - \
    && tar xzf asterisk.tar.gz && mv "asterisk-${ASTERISK_VERSION}" asterisk

WORKDIR /usr/src/asterisk
RUN ./configure --prefix=/usr --sysconfdir=/etc --localstatedir=/var --libdir=/usr/lib \
      --with-pjproject-bundled --with-jansson-bundled=no >/dev/null \
    && make menuselect.makeopts \
    && menuselect/menuselect \
         --disable BUILD_NATIVE \
         --enable CORE-SOUNDS-EN-GSM \
         --enable app_audiosocket --enable chan_audiosocket --enable res_audiosocket \
         --enable func_curl --enable app_mixmonitor --enable res_ari \
         menuselect.makeopts \
    && make -j"$(nproc)" >/dev/null \
    && make install DESTDIR=/out >/dev/null \
    && find /out/usr -type f \( -name '*.so*' -o -path '*/sbin/asterisk' \) -exec strip --strip-unneeded {} +
# Fail the build, not the first call, if a module this project relies on is missing.
RUN for m in app_audiosocket chan_audiosocket res_audiosocket res_pjsip res_pjsip_session \
        res_pjsip_outbound_registration res_pjsip_endpoint_identifier_ip res_ari res_ari_channels \
        res_ari_asterisk func_curl func_uri func_cut func_channel app_dial app_mixmonitor \
        app_senddtmf app_echo app_playback pbx_config codec_ulaw codec_alaw format_wav format_gsm; do \
      test -f "/out/usr/lib/asterisk/modules/$m.so" || { echo "missing module: $m"; exit 1; }; \
    done \
    && test -f /out/var/lib/asterisk/sounds/en/vm-nobodyavail.gsm
# The runtime packages that provide every library the binaries and modules link.
RUN find /out -type f \( -name '*.so*' -o -path '*/sbin/asterisk' \) -exec ldd {} + 2>/dev/null \
      | awk '$2 == "=>" && $3 ~ /^\// {print $3}' | sort -u \
      | while read -r lib; do \
          dpkg -S "$(readlink -f "$lib")" 2>/dev/null || dpkg -S "$lib" 2>/dev/null || true; \
        done \
      | cut -d: -f1 | sort -u > /out/runtime-packages \
    && cat /out/runtime-packages \
    && rm -rf /out/var/run && mkdir -p /out/var/lib /out/var/spool /out/var/log

FROM ${UBUNTU}
ENV DEBIAN_FRONTEND=noninteractive
COPY --from=build /out/runtime-packages /tmp/runtime-packages
RUN apt-get update \
    && apt-get install -y --no-install-recommends $(cat /tmp/runtime-packages) ca-certificates gettext-base \
    && rm -rf /var/lib/apt/lists/* /tmp/runtime-packages
COPY --from=build /out/usr /usr
# /var/run is a symlink to /run here: copy the real directories only.
COPY --from=build /out/var/lib /var/lib
COPY --from=build /out/var/spool /var/spool
COPY --from=build /out/var/log /var/log
RUN ldconfig \
    && useradd --system --user-group --home-dir /var/lib/asterisk --shell /usr/sbin/nologin asterisk \
    && mkdir -p /etc/asterisk /var/spool/asterisk/recording /var/run/asterisk /var/log/asterisk \
    && chown -R asterisk:asterisk /var/spool/asterisk /var/lib/asterisk /var/log/asterisk /var/run/asterisk /etc/asterisk \
    && asterisk -V | grep -q "Asterisk 22.11.0"

COPY conf/ /etc/asterisk-templates/
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

HEALTHCHECK --interval=10s --timeout=5s --retries=6 \
    CMD asterisk -rx "core show uptime" >/dev/null 2>&1 || exit 1

ENTRYPOINT ["/entrypoint.sh"]
