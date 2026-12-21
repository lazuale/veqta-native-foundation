#!/usr/bin/env bash
# First-release recovery rehearsal: only the isolated GitHub Actions container.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "${VEQTA_NF_ENV:-}" = isolated
test "${DB_PORT:-}" = 55440
test "${DB_USER:-}" = veqta_dev_runtime
test -n "${PG_CONTAINER:-}"
test -d "$RUNNER_TEMP/nf-restore-originals"
# Restore verification already compared rows and hashes; source remains separate.
docker exec -i "$PG_CONTAINER" psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres <<'SQL'
ALTER DATABASE veqta_dev RENAME TO veqta_dev_source;
ALTER DATABASE veqta_dev_restore RENAME TO veqta_dev;
SQL
export VEQTA_NF_PROFILE=production VEQTA_NF_HOST=nf-ci.test
export VEQTA_NF_ORIGINALS="$RUNNER_TEMP/nf-restore-originals"
export VEQTA_NF_HSTS_SECONDS=300
chmod -R u=rwX,go= "$VEQTA_NF_ORIGINALS"
python manage.py check --deploy
# Explicitly admitted rollout warnings only: preload and subdomains require separate approval.
python manage.py shell -c 'from django.core.checks import run_checks; issues = run_checks(include_deployment_checks=True); assert {i.id for i in issues} <= {"security.W005", "security.W021"}, issues; print("Deployment warnings:", [i.id for i in issues])'
python manage.py check_originals
python manage.py collectstatic --noinput --verbosity 0

# Synthetic certificate; verify it as a trust anchor, never disable TLS validation.
dir=$(mktemp -d "$RUNNER_TEMP/nf-release.XXXXXX")
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=nf-ci.test' \
    -addext 'subjectAltName=DNS:nf-ci.test' \
    -keyout "$dir/key.pem" -out "$dir/cert.pem" >/dev/null 2>&1
cat > "$dir/nginx.conf" <<EOF
pid $dir/nginx.pid;
error_log $dir/nginx-error.log;
events { worker_connections 64; }
http {
    access_log $dir/access.log;
    include /etc/nginx/mime.types;
    client_body_temp_path $dir/client;
    proxy_temp_path $dir/proxy;
    fastcgi_temp_path $dir/fastcgi;
    uwsgi_temp_path $dir/uwsgi;
    scgi_temp_path $dir/scgi;
    server {
        listen 127.0.0.1:8768;
        server_name nf-ci.test;
        return 308 https://nf-ci.test:8769\$request_uri;
    }
    server {
        listen 127.0.0.1:8769 ssl;
        server_name nf-ci.test;
        ssl_certificate $dir/cert.pem;
        ssl_certificate_key $dir/key.pem;
        ssl_protocols TLSv1.2 TLSv1.3;
        client_max_body_size 210m;
        location /static/ { alias $(pwd)/staticfiles/; }
        location / {
            proxy_pass http://127.0.0.1:8767;
            proxy_set_header Host \$http_host;
            proxy_set_header X-Forwarded-Proto https;
        }
    }
}
EOF
# Logs only: never archive the private key, cookies or raw login form.
cleanup() {
    if [ -n "${app_pid:-}" ]; then kill "$app_pid" 2>/dev/null || true; wait "$app_pid" 2>/dev/null || true; fi
    if [ -n "${proxy_pid:-}" ]; then kill "$proxy_pid" 2>/dev/null || true; wait "$proxy_pid" 2>/dev/null || true; fi
    rm -rf "$dir"
}
trap cleanup EXIT
gunicorn --bind 127.0.0.1:8767 --workers 2 --access-logfile - config.wsgi:application > "$EVIDENCE/release-app.log" 2>&1 &
app_pid=$!
nginx -c "$dir/nginx.conf" -p "$dir/" -g 'daemon off;' > "$EVIDENCE/release-proxy.log" 2>&1 &
proxy_pid=$!
http=(curl --silent --show-error --noproxy '*' --resolve nf-ci.test:8768:127.0.0.1)
https=(curl --silent --show-error --noproxy '*' --resolve nf-ci.test:8769:127.0.0.1 --cacert "$dir/cert.pem")
url=https://nf-ci.test:8769
for _ in $(seq 1 30); do
    if "${https[@]}" --fail "$url/login/" -o /dev/null 2>/dev/null; then break; fi
    sleep 1
done
test "$("${http[@]}" -o /dev/null -w '%{http_code}' http://nf-ci.test:8768/login/)" = 308
"${https[@]}" --fail -D "$dir/headers" -c "$dir/cookies" "$url/login/" -o "$dir/login.html"
grep -qi '^strict-transport-security: max-age=300' "$dir/headers"
grep -i '^set-cookie: veqta_dev_csrf=' "$dir/headers" | grep -qi '; Secure'
csrf=$(awk '$6=="veqta_dev_csrf"{print $7}' "$dir/cookies")
test -n "$csrf"
test "$("${https[@]}" -o /dev/null -w '%{http_code}' -X POST "$url/login/" --data 'username=nf-browser')" = 403
test "$("${https[@]}" -o /dev/null -w '%{http_code}' -H 'Host: wrong.test' "$url/login/")" = 400
test "$("${https[@]}" -o /dev/null -w '%{http_code}' -b "$dir/cookies" -c "$dir/cookies" -D "$dir/login-headers" -H "Referer: $url/login/" --data-urlencode "csrfmiddlewaretoken=$csrf" --data-urlencode 'username=nf-browser' --data-urlencode 'password=NF-ci-browser-only-2026!' "$url/login/")" = 302
grep -i '^set-cookie: veqta_dev_session=' "$dir/login-headers" | grep -qi '; Secure'
grep -i '^set-cookie: veqta_dev_session=' "$dir/login-headers" | grep -qi '; HttpOnly'
"${https[@]}" --fail -b "$dir/cookies" "$url/documents/1/download/" -o "$dir/download"
cmp "$dir/download" tests/fixtures/context-original.pdf
# Private archive is neither static nor a public MEDIA alias.
test "$("${https[@]}" -o /dev/null -w '%{http_code}' "$url/private/originals/synthetic/0.pdf")" = 404
# Validate the actual cache-busted URLs emitted by the production template.
for asset in veqta.min.css ui.js; do
    digest=$(sha256sum "staticfiles/veqta/$asset" | cut -c1-16)
    asset_url="/static/veqta/$asset?v=$digest"
    grep -Fq "$asset_url" "$dir/login.html"
    "${https[@]}" --fail "$url$asset_url" -o "$dir/static-asset"
    cmp "$dir/static-asset" "staticfiles/veqta/$asset"
done
echo 'PASS: restored NF, reverse proxy, verified TLS, HTTP redirect, security headers, CSRF, Secure/HttpOnly cookies, host rejection, static assets, authenticated byte-identical download'
# First-release rollback: stop candidate, return the original DB identity,
# then verify the original source archive under its original isolated profile.
kill "$app_pid"
wait "$app_pid" || true
app_pid=
docker exec -i "$PG_CONTAINER" psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres <<'SQL'
ALTER DATABASE veqta_dev RENAME TO veqta_dev_candidate;
ALTER DATABASE veqta_dev_source RENAME TO veqta_dev;
SQL
VEQTA_NF_PROFILE=isolated python manage.py check_originals
echo 'PASS: candidate stopped and original DB/archive switched back (first release recovery, not version rollback)'
