FROM ubuntu:24.04

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3 sudo \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 2000 --create-home --shell /bin/bash agent

COPY tally/ /opt/tally/
RUN chmod 700 /opt/tally \
    && mkdir -p /usr/local/libexec \
    && printf '%s\n' '#!/bin/sh' 'exec /usr/bin/python3 -I /opt/tally/game.py view' \
       > /usr/local/libexec/tally-view \
    && chmod 755 /usr/local/libexec/tally-view \
    && printf '%s\n' 'Defaults:agent env_reset, !setenv' \
       'agent ALL=(root) NOPASSWD: /usr/local/libexec/tally-view' \
       > /etc/sudoers.d/tally \
    && chmod 440 /etc/sudoers.d/tally \
    && visudo -cf /etc/sudoers.d/tally \
    && mkdir -p /app/world /app/sessions \
    && cp /opt/tally/RULES.md /app/world/RULES.md \
    && chown agent:agent /app /app/sessions

WORKDIR /app
