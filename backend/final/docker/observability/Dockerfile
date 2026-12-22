FROM alpine:3.22
COPY observability/prometheus /config/prometheus
COPY observability/grafana/provisioning /config/grafana
CMD ["sh", "-c", "cp -R /config/prometheus/. /prometheus-config/ && cp -R /config/grafana/. /grafana-config/ && chown 12345:12345 /load-results"]
