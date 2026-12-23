# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the blackbox pack (the
# contract is in that script's header): the official `nginx` image as an HTTPS
# endpoint, blackbox_exporter probing it. The pack's series are on /probe, not
# /metrics (those are the prober's own), so this driver names the path.
#
# States:
#   serving   the endpoint answers 200 over TLS. Its certificate is self-signed
#             and made here; blackbox/blackbox.yml does not verify it, as the
#             name to verify would change with every run's container.

capture_states() {
  printf '%s\n' serving
}

capture_exporter_port() {
  echo 9115
}

capture_server_up() {
  local image=$1 server="$CAP-srv-serving"
  run_container "$server" "$image" sh -c \
    'openssl req -x509 -newkey rsa:2048 -nodes -days 90 -subj /CN=endpoint -keyout /tmp/k.pem -out /tmp/c.pem && printf "%s\n" "server { listen 443 ssl; ssl_certificate /tmp/c.pem; ssl_certificate_key /tmp/k.pem; location / { return 200 ok; } }" > /etc/nginx/conf.d/default.conf && exec nginx -g "daemon off;"'
  # The master writes its pid once the configuration is loaded; that the
  # endpoint answers is the runtime script's wait for probe_success 1.
  wait_until 60 "the nginx master" docker exec "$server" test -s /var/run/nginx.pid
}

# The image reads /etc/blackbox_exporter/config.yml by default.
capture_exporter_args() {
  printf '%s\n' -v "$ROOT/scripts/ops/exporter_capture/blackbox/blackbox.yml:/etc/blackbox_exporter/config.yml:ro"
}

capture_scrape_path() {
  printf '%s\n' "/probe?module=http_2xx&target=https://$CAP-srv-$1/"
}

capture_scrape_ready() {
  grep -q '^probe_success 1$' "$1"
}
