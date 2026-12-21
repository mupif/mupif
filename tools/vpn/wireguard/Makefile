COMPOSE=docker compose -f docker-compose-wireguard.yml
CONFS=central.conf client1.conf client2.conf client3.conf

default: keys
	$(COMPOSE) up --build --remove-orphans --abort-on-container-exit

# the WireGuard configurations, with keys generated here (never committed): with the host's wg, or else with the
# one of the test image (built first)
keys:
	@if [ -f central.conf ]; then echo "keys: central.conf exists (make clean for new keys)"; \
	elif command -v wg >/dev/null 2>&1; then ./genconf.sh; \
	else $(COMPOSE) build central && docker run --rm --user "$$(id -u):$$(id -g)" -v "$$PWD":/w -w /w --entrypoint /bin/sh wg ./genconf.sh; fi

clean:
	rm -f $(CONFS)

.PHONY: default keys clean
