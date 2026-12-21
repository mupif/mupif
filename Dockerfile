FROM debian:bookworm-20240612
LABEL maintainer="vaclav.smilauer@fsv.cvut.cz"
LABEL version="0.1"
LABEL description="Containerized MuPIF for testing"
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update
RUN apt-get -y install python3-pip wireguard wireguard-tools iproute2 iputils-ping sudo
RUN useradd -m docker && echo "docker:docker" | chpasswd && adduser docker sudo
ENV MUPIF "/tmp/mupif"
COPY ./requirements.txt $MUPIF/
RUN rm /usr/lib/python3.11/EXTERNALLY-MANAGED
RUN pip3 install --only-binary=:all: --upgrade -r $MUPIF/requirements.txt
COPY . $MUPIF/
# RUN cd $MUPIF; python3 setup.py install
RUN cd $MUPIF; pip3 install .
# the WireGuard configurations of docker-compose-wireguard.yml are mounted by it (keys made by its genconf.sh), not
# built into the image
