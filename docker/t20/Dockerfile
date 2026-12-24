# T20 (plan §6): mt5_worker + MT5 terminal in a container, measured against native.
# Measurement only: v0.0 runs native (decision #8). No secrets in the image:
# the Wine prefix, src/, accounts/demo.json and the token are mounted read-only
# (prefix read-write) at run time; see docs/poc_v0_0_setup.md.
FROM ubuntu:22.04
ARG WINE_VERSION=12.0~rc3~jammy-1
ENV DEBIAN_FRONTEND=noninteractive
RUN dpkg --add-architecture i386 \
 && apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates wget gnupg xvfb xauth procps \
 && mkdir -pm755 /etc/apt/keyrings \
 && wget -qO /etc/apt/keyrings/winehq-archive.key https://dl.winehq.org/wine-builds/winehq.key \
 && wget -qNP /etc/apt/sources.list.d/ https://dl.winehq.org/wine-builds/ubuntu/dists/jammy/winehq-jammy.sources \
 && apt-get update \
 && apt-get install -y --install-recommends \
      winehq-staging=${WINE_VERSION} wine-staging=${WINE_VERSION} \
      wine-staging-amd64=${WINE_VERSION} wine-staging-i386=${WINE_VERSION} \
 && rm -rf /var/lib/apt/lists/*
RUN useradd -u 1000 -m moonie
USER moonie
ENV WINEPREFIX=/wine WINEDEBUG=-all PYTHONPATH='Z:\moonie\src' PYTHONUTF8=1
COPY --chown=moonie entrypoint.sh /entrypoint.sh
ENTRYPOINT ["/bin/bash", "/entrypoint.sh"]
