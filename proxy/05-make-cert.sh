#!/bin/sh
# First start only: make a self-signed certificate for SERVER_NAME. Replace it with one from your own CA
# by putting server.crt and server.key in certs/ (see INSTALL.md).
set -eu
CERT=/certs/server.crt
KEY=/certs/server.key
if [ -s "$CERT" ] && [ -s "$KEY" ]; then
  exit 0
fi
NAME="${SERVER_NAME:-localhost}"
case "$NAME" in
  *[!A-Za-z0-9.-]*) echo "SERVER_NAME contains characters that aren't allowed in a host name" >&2; exit 1 ;;
esac
echo "Creating a self-signed certificate for $NAME"
umask 077
openssl req -x509 -newkey rsa:3072 -sha256 -days 825 -nodes \
  -keyout "$KEY" -out "$CERT" -subj "/CN=$NAME" \
  -addext "subjectAltName=DNS:$NAME" >/dev/null 2>&1
chmod 600 "$KEY"
chmod 644 "$CERT"
