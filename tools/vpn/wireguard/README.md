# Running

Just run `make`, it should:

* (re)build the base Docker container with mupif, if needed
* generate the WireGuard configurations with new keys (`genconf.sh`, see below), unless they exist
* create 1 central node with pyro nameserver
* create 3 client nodes, each being in a different LAN (created by docker-compose) with the central node
* create wireguard VPN (via wg-quick and config files in /etc/wireguard) on the top of those network in the 192.168.132.x range (central node .1, clients .2, .3, .4)
* run example 7 on 3 clients (thermal, mechanical server and the workflow), communicating through the VPN, using nameserver on the central node (the NS does *not* have to be on the central node, however)
* all this runs with no configuration of the servers (local-noconf mode), relying on discovery of the NS and pulling information about other components from the NS
* the entire docker-compose will exit when the workflow finishes

# Wireguard config

`make` first runs `genconf.sh` (target `keys`), which writes `central.conf` and `client1.conf` ... `client3.conf` with
**new keys**: a private key per node and a pre-shared key per client. It uses `wg` (wireguard-tools) if the host has
it, otherwise the one in the test image. `docker-compose-wireguard.yml` mounts each node's file read-only into
`/etc/wireguard`; the keys are not built into the image. The files are in `.gitignore`: never commit them. `make
clean` removes them, so that the next `make` generates new ones.

The network: listen port 11111 on the central node (`central:11111`, resolved by the internal DNS of docker-compose),
VPN range 192.168.132.0/24 (central .1, clients .2, .3, .4), pre-shared keys, no PostUp/PostDown rules (the central
node is not behind NAT).

**The keys in the git history must never be used.** Earlier versions of this directory committed the four
configurations with their private and pre-shared keys (made at wireguardconfig.com). They are public: anyone can
decrypt the traffic of, or join, a VPN that uses them. Do not copy them into any deployment.
