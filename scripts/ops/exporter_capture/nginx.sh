# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the nginx pack (the
# contract is in that script's header): the official `nginx` image with a
# stub_status location — the page nginx-prometheus-exporter reads — and the
# exporter pointed at it.
#
# States:
#   serving   nginx up with stub_status on. That the page is readable is what
#             the runtime script's own wait proves: the exporter reports
#             nginx_up 1 only after it parsed the page.

capture_states() {
  printf '%s\n' serving
}

capture_exporter_port() {
  echo 9113
}

capture_server_up() {
  local image=$1 server="$CAP-srv-serving"
  # The image's default site has no stub_status: replace it before nginx starts.
  run_container "$server" "$image" sh -c \
    'printf "%s\n" "server { listen 80; location /stub_status { stub_status; } location / { return 200 ok; } }" > /etc/nginx/conf.d/default.conf && exec nginx -g "daemon off;"'
  # The master writes its pid once the configuration is loaded; that
  # stub_status answers is the runtime script's wait for nginx_up 1.
  wait_until 60 "the nginx master" docker exec "$server" test -s /var/run/nginx.pid
}

capture_exporter_args() {
  printf '%s\n' -e "SCRAPE_URI=http://$CAP-srv-$1/stub_status"
}

capture_scrape_ready() {
  grep -q '^nginx_up 1$' "$1"
}
