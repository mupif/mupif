#!/bin/sh
# Writes the WireGuard configurations of the VPN test (central.conf, client1.conf ... client3.conf) with new keys.
#
# The keys are generated here, on the machine running the test; they are never committed (the configurations are in
# .gitignore). Needs "wg" (wireguard-tools); the Makefile runs this script in the test image when the host has none.
set -eu
cd "$(dirname "$0")"
umask 077
NCLIENTS=3
HEADER='# written by genconf.sh: new keys on each run, never commit this file'

centralPriv=$(wg genkey)
centralPub=$(printf '%s\n' "$centralPriv" | wg pubkey)
cat > central.conf.tmp <<EOF
$HEADER
[Interface]
Address = 192.168.132.1/24
ListenPort = 11111
PrivateKey = $centralPriv
EOF
i=1
while [ "$i" -le "$NCLIENTS" ]; do
    priv=$(wg genkey)
    pub=$(printf '%s\n' "$priv" | wg pubkey)
    psk=$(wg genpsk)
    addr=192.168.132.$((i+1))
    cat >> central.conf.tmp <<EOF

[Peer]
PublicKey = $pub
PresharedKey = $psk
AllowedIPs = $addr/32
EOF
    cat > "client$i.conf" <<EOF
$HEADER
[Interface]
Address = $addr/24
PrivateKey = $priv

[Peer]
PublicKey = $centralPub
PresharedKey = $psk
AllowedIPs = 192.168.132.0/24
Endpoint = central:11111
EOF
    i=$((i+1))
done
mv central.conf.tmp central.conf
echo "genconf.sh: wrote central.conf and client1.conf ... client$NCLIENTS.conf with new keys"
