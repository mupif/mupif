# TEST IMAGE ONLY: MuPIF for the CI and the docker-compose examples (tools/vpn/wireguard, docker-compose.yml).
# It is not hardened for production: it runs as root, has a user "docker" with the password "docker" and sudo, and
# installs mupif from this source tree. Deploy mupif from its package instead (pip install mupif).
#
# The base image is pinned by date (bookworm: Python 3.11, the oldest mupif supports); refresh the tag now and then.
FROM debian:bookworm-20261218
LABEL maintainer="vaclav.smilauer@fsv.cvut.cz"
LABEL version="0.2"
LABEL description="Containerized MuPIF for testing only (CI, docker-compose examples); not for production"
LABEL org.opencontainers.image.description="MuPIF test image (CI only, not for production)"
ARG DEBIAN_FRONTEND=noninteractive
# update and install in one layer, so that a cached package index is never used with a newer install line
RUN apt-get update && apt-get -y install python3-pip wireguard wireguard-tools iproute2 iputils-ping sudo
RUN useradd -m docker && echo "docker:docker" | chpasswd && adduser docker sudo
ENV MUPIF "/tmp/mupif"
COPY ./requirements.txt $MUPIF/
RUN rm /usr/lib/python3.11/EXTERNALLY-MANAGED
RUN pip3 install --only-binary=:all: --upgrade -r $MUPIF/requirements.txt
COPY . $MUPIF/
RUN cd $MUPIF; pip3 install .
# the WireGuard configurations of docker-compose-wireguard.yml are mounted by it (keys made by its genconf.sh), not
# built into the image
