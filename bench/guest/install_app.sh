#!/bin/sh
# Install the prebuilt, bit-identical runtime (/opt/sen421-api) and its systemd unit. Idempotent.
set -eu
tar -C / -xzf /tmp/sen421-runtime.tar.gz
id sen421 >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin sen421
install -m 0644 /tmp/sen421-api.service /etc/systemd/system/sen421-api.service
systemctl daemon-reload
systemctl enable sen421-api.service
systemctl restart sen421-api.service
