
.. _VPN:

Using Virtual Private Network (VPN)
--------------------------------------

Generalities
~~~~~~~~~~~~~~~~~~~

Virtual Private Networks (VPN) provide encryption and
authorization services. The VPNs work on a lower level of communication
(OSI Layer 2/3) by establishing “virtual” (existing on the top of other
networks) network, where all nodes have the illusion of direct
communication with other nodes through TCP or UDP, which have IP
addresses assigned in the virtual network space, see :numref:`fig-vpn-arch`. The VPN
itself communicates through existing underlying networks, but this
aspect is not visible to the nodes; it includes data encryption,
compression, routing, but also authentication of clients which may
connect to the VPN. `Wireguard <https://wireguard.org/>`__ is a major
implementation of VPN, and is supported on many platforms, including
Linux, Windows, Android and others.

Using VPN with MuPIF, the infrastructure must be set up beforehand, but clients
can communicate in a secure manner without any additional provisions -
it is thus safe to pass unencrypted data over the VPN, as authentication
has been done already.

Note that all traffic exchanged between VPN clients will go through the
VPN server instance; the connection of this computer should be fast
enough to accommodate all communication between clients combined.


.. _fig-vpn-arch:
.. figure:: img/vpn-arch.*

   VPN architecture



.. _sect-vpn-setup:

VPN Set-up
~~~~~~~~~~~~

Since WireGuard is a relatively low-level VPN architecture, it is very flexible in terms of topology. MuPIF uses `Star network topology <https://en.wikipedia.org/wiki/Star_network>`__.

Becoming a part of the VPN network comprises the following:

1. Obtaining Wireguard configuration from the central hub administrators (they coordinate IP address assignment to clients);

2. Ensuring that the VPN endpoint (the ``Peer``/``Endpoint`` entry in the config file) is reachable from your machine (it runs at a dedicated port, so ensure your local network is not blocking outbound traffic to that IP/port).

   .. note:: The node does not need to be reachable from outside, thus it is not necessary to open firewall for inbound traffic. The node establishes UDP connection to the hub, and it is kept open via periodic keep-alive packet from node to the hub (every 30s in usual configurations, via ``Peer/PersistentKeepalive`` option).

3. Deploying the configuration on the local node.

   * Windows: the configuration file can be imported straght into the Wireguard client.
   * Linux, two options:

     * the config file is copied into ``/etc/wireguard/somename.conf`` (the name is arbitrary) and the VPN is started with `sudo wg-quick somename` (or started persistently with `sudo systemctl enable --now wg-quick@somename`.
     * the config file is imported into NetworkManager via ``sudo nmcli connection import type wireguard file configfile.conf`` and subsequently the connection is saved persistently in NetworkManager and can be activated as other network connections. (You will need the wireguard module for NetworkManager installed for this to work)

Confirm that VPN connection works by pinging the central hub. The config file contains e.g. ``Address = 172.22.2.13/24``; replace the last number by ``1`` and test ping onto the machine: ``ping 172.22.2.1``. If the IP address is IPv6 (e.g. ``Address = fd4e:6fb7:b3af:0000::12/32``), also replace the last number by ``1``: ``ping fd4e:6fb7:b3af:0000::1``. If the ping responds, your VPN connection is working.

Whenever node connects to the Wireguard endpoint, the following happens:

#. The node is authenticated via its public key (stored in the hub);

#. New network interface is created on the node, with IP address as specified in the Wireguard config file.

#. Routing is established such that *only* VPN traffic is routed through the hub.

#. The node is sending periodic keep-alive packets to the hub (``Peer/PersistentKeepalive`` option) so that di-directional connection is always possible.


.. warning:: Do not install the same Wireguard configuration on multiple machines. Simultaneous connection to the hub would result in connection malfunction. If you need to connect several machines, request several Wireguard configurations.


Running workflows over the VPN
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Once the VPN is up and ``MUPIF_NS`` points to the nameserver of the platform
(:numref:`sect-connect-infrastructure`), workflows and servers are run exactly as locally: the
model servers register in the nameserver with their VPN addresses and workflows find them there.
For example, *examples/07-stacTM-JobMan-distrib* runs the thermal and mechanical models of the
thermo-mechanical workflow on two model servers, which may run on different computers of the VPN.

The CI tests of mupif include a complete VPN setup in Docker (a hub with the nameserver and three
clients on separate networks, running example 07), see ``tools/vpn/wireguard`` in the mupif
repository. Its keys are generated for each test run and never committed. Generate the keys of a
real VPN on its own machines (``wg genkey``); never use keys copied from a repository: the keys
once committed in ``tools/vpn/wireguard`` (in the git history) are public.


.. _sect-monitor:

Monitoring the platform
------------------------

The status of a MuPIF platform is shown by the web monitor
(`github.com/mupif/mupif-monitor <https://github.com/mupif/mupif-monitor>`__), served by the
central node (at ``/mon/`` in the demo infrastructure). Its pages show:

* **Overview**: the state of the platform at a glance;
* **VPN**: the peers of the WireGuard VPN, their addresses and last handshakes;
* **Nameserver**: the registered objects and their metadata;
* **Model servers**: the model servers and their instances, running jobs and load;
* **Schedulers**: the MuPIF DB schedulers with their counters of executions, load history and
  last executions.

The monitor reads this information from the safe REST API of MuPIF DB. The same information is
available on the command line through ``python -m mupif`` (:numref:`sect-cli`).
