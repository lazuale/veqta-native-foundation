#!/usr/bin/env bash
# Репетиция первого выпуска только на одноразовом раннере GitHub Actions.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "${VEQTA_NF_ENV:-}" = isolated
test "${VEQTA_NF_MODE:-}" = runtime
test "${DB_PORT:-}" = 55441
test "${DB_USER:-}" = veqta_dev_runtime
test -d "$RUNNER_TEMP/nf-restore-originals"

stop_servers() {
    if [ -n "${proxy_pid:-}" ]; then kill "$proxy_pid" 2>/dev/null || true; wait "$proxy_pid" 2>/dev/null || true; proxy_pid=; fi
    if [ -n "${app_pid:-}" ]; then kill "$app_pid" 2>/dev/null || true; wait "$app_pid" 2>/dev/null || true; app_pid=; fi
}

# Сохраняем только журналы, без ключа TLS, cookies и форм.
cleanup() {
    local status=$?
    stop_servers
    if [ -n "${stage:-}" ]; then sudo rm -rf -- "$stage" || status=1; fi
    if [ -n "${dir:-}" ]; then rm -rf -- "$dir" || status=1; fi
    if [ "${user_created:-}" = true ]; then sudo userdel "$service_user" || status=1; fi
    exit "$status"
}
trap cleanup EXIT

# Из каталогов выпуска служебной учётной записи на запись доступен только архив.
service_user=veqta-nf-ci
sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$service_user"
user_created=true
stage=$(mktemp -d /tmp/nf-release.XXXXXX)
chmod 755 "$stage"
mkdir -m 755 "$stage/app" "$stage/deps"
cp -R accounts activity catalogs config documents shared static templates workwear manage.py "$stage/app/"
cp -R "$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')/." "$stage/deps/"
chmod -R a+rX,go-w "$stage/app" "$stage/deps"
mkdir -m 700 "$stage/originals"
cp -R "$RUNNER_TEMP/nf-restore-originals/." "$stage/originals/"
chmod -R u=rwX,go= "$stage/originals"
sudo chown -R "$service_user:$service_user" "$stage/originals"
export VEQTA_NF_PROFILE=production VEQTA_NF_HOST=nf-ci.test
export VEQTA_NF_ORIGINALS="$stage/originals" VEQTA_NF_HSTS_SECONDS=300
service=(sudo -n -u "$service_user" --preserve-env=VEQTA_NF_ENV,VEQTA_NF_MODE,VEQTA_NF_PROFILE,VEQTA_NF_HOST,VEQTA_NF_ORIGINALS,VEQTA_NF_HSTS_SECONDS,DJANGO_SECRET_KEY,DB_HOST,DB_PORT,DB_NAME,DB_USER,DB_PASSWORD)
service_python=("${service[@]}" env "PYTHONPATH=$stage/deps" /usr/bin/python3.14 -B)
(
    cd "$stage/app"
    test "$("${service[@]}" id -u)" != 0
    "${service[@]}" test ! -w "$stage/app"
    "${service_python[@]}" manage.py check --deploy
    # Только согласованные предупреждения: preload и поддомены требуют отдельного допуска.
    "${service_python[@]}" manage.py shell -c 'from django.core.checks import run_checks; issues = run_checks(include_deployment_checks=True); assert {i.id for i in issues} <= {"security.W005", "security.W021"}, issues; print("Deployment warnings:", [i.id for i in issues])'
    "${service_python[@]}" manage.py shell < "$GITHUB_WORKSPACE/tests/runtime_acl.py"
    "${service_python[@]}" manage.py check_originals
    python manage.py collectstatic --noinput --verbosity 0
)

# Синтетический сертификат используем как доверенный; проверку TLS не отключаем.
dir=$(mktemp -d "$RUNNER_TEMP/nf-release-proxy.XXXXXX")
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
        location /static/ { alias $stage/app/staticfiles/; }
        location / {
            proxy_pass http://127.0.0.1:8767;
            proxy_set_header Host \$http_host;
            proxy_set_header X-Forwarded-Proto https;
        }
    }
}
EOF
(
    cd "$stage/app"
    exec "${service_python[@]}" -m gunicorn --bind 127.0.0.1:8767 --workers 2 --access-logfile - config.wsgi:application
) > "$EVIDENCE/release-app.log" 2>&1 &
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
# Закрытый архив не входит в статику и не раздаётся через публичный путь MEDIA.
test "$("${https[@]}" -o /dev/null -w '%{http_code}' "$url/private/originals/synthetic/0.pdf")" = 404
# Проверяем фактические URL с ключом версии из шаблона промышленного профиля.
for asset in veqta.min.css ui.js; do
    digest=$(sha256sum "$stage/app/staticfiles/veqta/$asset" | cut -c1-16)
    asset_url="/static/veqta/$asset?v=$digest"
    grep -Fq "$asset_url" "$dir/login.html"
    "${https[@]}" --fail "$url$asset_url" -o "$dir/static-asset"
    cmp "$dir/static-asset" "$stage/app/staticfiles/veqta/$asset"
done

# После входа Django меняет CSRF-токен. Записываем новый оригинал только в восстановленную копию.
csrf=$(awk '$6=="veqta_dev_csrf"{print $7}' "$dir/cookies")
test -n "$csrf"
read -r direction operation kind < <(python -c 'import json, sys; seed = json.load(open(sys.argv[1])); print(seed["direction"], seed["operation"], seed["kind"])' "$EVIDENCE/browser-fixture.json")
printf 'NF release rehearsal original\n' > "$dir/upload.txt"
test "$("${https[@]}" -o /dev/null -w '%{http_code}' -D "$dir/upload-headers" \
    -b "$dir/cookies" -H "Referer: $url/documents/new/" \
    -F "csrfmiddlewaretoken=$csrf" -F "direction=$direction" -F "operation_kind=$operation" \
    -F "document_kind=$kind" -F 'context_note=NF release rehearsal' \
    -F "file=@$dir/upload.txt;type=text/plain" "$url/documents/new/")" = 302
location=$(awk 'tolower($1)=="location:"{sub(/\r$/, "", $2); print $2}' "$dir/upload-headers")
location=${location%%\?*}
[[ "$location" =~ ^/documents/[0-9]+/$ ]]
"${https[@]}" --fail -b "$dir/cookies" "$url${location}download/" -o "$dir/upload-download"
cmp "$dir/upload.txt" "$dir/upload-download"
(
    cd "$stage/app"
    "${service_python[@]}" manage.py check_originals
)
echo 'PASS: restored NF, verified TLS and security headers, static assets, original download and authenticated multipart upload/readback under the unprivileged service user and runtime DB role'
stop_servers
# Исходная БД не переключалась и не участвовала в пробной записи.
DB_PORT=55440 VEQTA_NF_PROFILE=isolated python manage.py check_originals
echo 'PASS: candidate stopped; original DB/archive verified on the source instance'
