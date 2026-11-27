FROM ghcr.io/project-osrm/osrm-backend:latest

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY init.sh /usr/local/bin/osrm-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/osrm-entrypoint.sh && chmod +x /usr/local/bin/osrm-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/osrm-entrypoint.sh"]
CMD ["osrm-routed", "--algorithm", "mld", "/data/lviv_oblast-latest.osrm"]
