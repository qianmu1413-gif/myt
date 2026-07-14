#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo env PUBLIC_DOMAIN='example.com' EMAIL='you@example.com' bash enable_https_after_dns.sh" >&2
  exit 1
fi

: "${PUBLIC_DOMAIN:?Set PUBLIC_DOMAIN after DNS points to this server}"

EMAIL="${EMAIL:-}"
SKIP_DNS_CHECK="${SKIP_DNS_CHECK:-false}"
SKIP_IPV6_DNS_CHECK="${SKIP_IPV6_DNS_CHECK:-false}"
SITE_CONF="/etc/nginx/sites-available/moyunteng-public-relay.conf"

if [[ "$PUBLIC_DOMAIN" != "${PUBLIC_DOMAIN,,}" ]]; then
  PUBLIC_DOMAIN="${PUBLIC_DOMAIN,,}"
fi

if [[ ! "$PUBLIC_DOMAIN" =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]]; then
  echo "PUBLIC_DOMAIN must be a valid DNS name, got: $PUBLIC_DOMAIN" >&2
  exit 1
fi

if [[ "$SKIP_DNS_CHECK" != "true" && "$SKIP_DNS_CHECK" != "false" ]]; then
  echo "SKIP_DNS_CHECK must be true or false." >&2
  exit 1
fi

if [[ "$SKIP_IPV6_DNS_CHECK" != "true" && "$SKIP_IPV6_DNS_CHECK" != "false" ]]; then
  echo "SKIP_IPV6_DNS_CHECK must be true or false." >&2
  exit 1
fi

if [[ ! -f "$SITE_CONF" ]]; then
  echo "Missing $SITE_CONF. Run install_ubuntu.sh first." >&2
  exit 1
fi

SERVER_IP="$(curl -fsS https://api.ipify.org || true)"
DOMAIN_IPS="$(getent ahostsv4 "$PUBLIC_DOMAIN" | awk '{print $1}' | sort -u | tr '\n' ' ' || true)"
SERVER_IPV6="$(curl -6 -fsS --max-time 5 https://api6.ipify.org || true)"
DOMAIN_IPV6S="$(getent ahostsv6 "$PUBLIC_DOMAIN" | awk '{print $1}' | sort -u | tr '\n' ' ' || true)"

if [[ "$SKIP_DNS_CHECK" != "true" ]]; then
  if [[ -z "$SERVER_IP" || -z "$DOMAIN_IPS" || " $DOMAIN_IPS " != *" $SERVER_IP "* ]]; then
    echo "DNS is not ready for $PUBLIC_DOMAIN." >&2
    echo "Server public IP: ${SERVER_IP:-unknown}" >&2
    echo "Domain A records: ${DOMAIN_IPS:-none}" >&2
    echo "Set SKIP_DNS_CHECK=true only if you have verified DNS another way." >&2
    exit 1
  fi
  if [[ "$SKIP_IPV6_DNS_CHECK" != "true" && -n "$DOMAIN_IPV6S" ]]; then
    if [[ -z "$SERVER_IPV6" || " $DOMAIN_IPV6S " != *" $SERVER_IPV6 "* ]]; then
      echo "IPv6 DNS may break certificate validation for $PUBLIC_DOMAIN." >&2
      echo "Server IPv6: ${SERVER_IPV6:-none}" >&2
      echo "Domain AAAA records: ${DOMAIN_IPV6S:-none}" >&2
      echo "Fix the AAAA record, remove it, or set SKIP_IPV6_DNS_CHECK=true after manual verification." >&2
      exit 1
    fi
  fi
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl nginx certbot python3-certbot-nginx

sed -i -E "s/server_name .+;/server_name ${PUBLIC_DOMAIN};/" "$SITE_CONF"
nginx -t
systemctl reload nginx

CERTBOT_ARGS=(--nginx -d "$PUBLIC_DOMAIN" --redirect --non-interactive --agree-tos --keep-until-expiring --no-eff-email)
if [[ -n "$EMAIL" ]]; then
  CERTBOT_ARGS+=(-m "$EMAIL")
else
  CERTBOT_ARGS+=(--register-unsafely-without-email)
fi

certbot "${CERTBOT_ARGS[@]}"
nginx -t
systemctl reload nginx

echo
echo "HTTPS is enabled for https://${PUBLIC_DOMAIN}"
echo "Check: curl -fsS https://${PUBLIC_DOMAIN}/health"
