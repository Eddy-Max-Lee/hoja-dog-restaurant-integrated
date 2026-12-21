#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"

domain=foodcall.panoviz.xyz
address=139.162.85.29
webroot=/var/www/foodcall-acme
site=/etc/nginx/sites-available/$domain
enabled=/etc/nginx/sites-enabled/$domain
proposal=$domain.conf.proposed

for nameserver in dns1.registrar-servers.com dns2.registrar-servers.com; do
    actual_ipv4=$(dig @"$nameserver" +time=3 +tries=1 +short "$domain" A)
    actual_ipv6=$(dig @"$nameserver" +time=3 +tries=1 +short "$domain" AAAA)
    if [[ "$actual_ipv4" != "$address" || -n "$actual_ipv6" && "$actual_ipv6" != 2400:8902::f03c:92ff:feff:1730 ]]; then
        printf 'Waiting for DNS on %s. Set %s A to %s.\n' "$nameserver" "$domain" "$address" >&2
        exit 1
    fi
done

[[ "$(readlink -f "$enabled")" == "$site" ]]
if ! cmp -s "$site" foodcall-http.conf && ! cmp -s "$site" "$proposal"; then
    printf 'FoodCall site differs from both deployment templates: %s\n' "$site" >&2
    exit 1
fi

certbot certonly --non-interactive --webroot -w "$webroot" \
    --cert-name "$domain" -d "$domain" --keep-until-expiring \
    --deploy-hook 'nginx -t && systemctl reload nginx'

backup=$(mktemp)
trap 'unlink "$backup"' EXIT
cp "$site" "$backup"
install -o root -g root -m 0644 "$proposal" "$site"
if ! nginx -t || ! systemctl reload nginx; then
    install -o root -g root -m 0644 "$backup" "$site"
    nginx -t && systemctl reload nginx
    exit 1
fi

curl --fail --silent --show-error --retry 5 --retry-all-errors --retry-delay 1 \
    --max-time 5 --resolve "$domain:443:$address" "https://$domain/health"
printf '\n'
status=$(curl --silent --show-error --max-time 5 --output /dev/null --write-out '%{http_code}' \
    --resolve "$domain:443:$address" -X POST "https://$domain/mcp")
[[ "$status" == 401 ]]
printf 'Anonymous MCP request: HTTP %s\n' "$status"
