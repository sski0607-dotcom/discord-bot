#!/usr/bin/env bash
# 쨈미나이 봇을 Ubuntu 서버에 설치한다(iwinv, 오라클 클라우드 등). 다시 실행해도 기록과 비밀 값은 그대로 둔다.
#   curl -fsSL https://raw.githubusercontent.com/sski0607-dotcom/discord-bot/main/deploy/setup.sh | sudo bash
# 설치만 하고 봇은 켜지 않는다. 다른 서버의 봇을 멈춘 뒤 `sudo jemini start` 로 켠다.
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/sski0607-dotcom/discord-bot.git}"
BRANCH="${BRANCH:-main}"
APP=/opt/jemini/app
VENV=/opt/jemini/venv
DATA=/var/lib/jemini
ENV_FILE=/etc/jemini.env

say() { printf '\n\033[1;32m▶ %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31m✖ %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "앞에 sudo 를 붙여 다시 실행해 주세요."
command -v apt-get >/dev/null || die "Ubuntu 서버에서만 쓸 수 있어요."

say "필요한 프로그램 설치 (몇 분 걸려요)"
export DEBIAN_FRONTEND=noninteractive
# 메모리 1GB 서버에서도 설치가 멈추지 않게 스왑을 먼저 만든다.
if [ "$(awk '/MemTotal/{print $2}' /proc/meminfo)" -lt 2000000 ] && [ ! -e /swapfile ]; then
  if fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile; then
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
  else
    rm -f /swapfile
  fi
fi
apt-get -o DPkg::Lock::Timeout=300 update -q
apt-get -o DPkg::Lock::Timeout=300 install -yq git curl ca-certificates python3-venv caddy

say "봇 코드 받기"
id jemini >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin jemini
install -d -o jemini -g jemini -m 755 /opt/jemini
install -d -o jemini -g jemini -m 700 "$DATA"
as_bot() { runuser -u jemini -- env HOME="$DATA" "$@"; }
if [ -d "$APP/.git" ]; then
  as_bot git -C "$APP" fetch -q origin "$BRANCH"
  as_bot git -C "$APP" checkout -q -B "$BRANCH" FETCH_HEAD
else
  as_bot git clone -q --branch "$BRANCH" "$REPO_URL" "$APP"
fi
[ -x "$VENV/bin/python" ] || as_bot python3 -m venv "$VENV"
as_bot "$VENV/bin/pip" install -q --disable-pip-version-check -r "$APP/requirements.txt"

say "사이트 주소 정하기"
if [ -z "${SITE_DOMAIN:-}" ] && [ -f "$ENV_FILE" ]; then
  SITE_DOMAIN="$(sed -n 's|^GUILD_PUBLIC_BASE_URL="https://\(.*\)"$|\1|p' "$ENV_FILE")"
  # IP로 만든 주소는 서버 IP가 바뀌었을 수 있으니 아래에서 다시 만든다.
  case "$SITE_DOMAIN" in *.sslip.io) SITE_DOMAIN="" ;; esac
fi
if [ -z "${SITE_DOMAIN:-}" ]; then
  IP="$(curl -fsS4 -m 20 https://checkip.amazonaws.com | tr -d '[:space:]')"
  [[ "$IP" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || die "서버의 공인 IP를 알아내지 못했어요."
  SITE_DOMAIN="${IP//./-}.sslip.io"
fi
echo "https://$SITE_DOMAIN/guild"

if [ ! -f "$ENV_FILE" ]; then
  say "Render의 Environment에 있는 값을 붙여넣어 주세요 (화면에는 보이지 않아요)"
  [ -r /dev/tty ] || die "터미널에서 직접 실행해 주세요."
  # systemd 가 읽는 따옴표 안에서 특별한 뜻을 갖는 글자를 막는다.
  quote() { printf '%s' "$1" | tr -d '\r\n' | sed 's/[\\"`$]/\\&/g'; }
  ask() { local v; read -rsp "$1: " v </dev/tty; echo >/dev/tty; printf '%s' "$v" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//'; }
  TOKEN=""
  while [ -z "$TOKEN" ]; do TOKEN="$(ask 'DISCORD_TOKEN')"; done
  PIN="$(ask 'GUILD_ADMIN_PIN (Render에 없으면 그냥 Enter)')"
  API="$(ask 'MINIAPP_API_TOKEN (없으면 Enter)')"
  WEATHER="$(ask 'OPENWEATHER_API_KEY (없으면 Enter)')"
  GUILD="$(ask 'GUILD_ID (없으면 Enter)')"
  umask 077
  {
    echo "DISCORD_TOKEN=\"$(quote "$TOKEN")\""
    [ -z "$PIN" ] || echo "GUILD_ADMIN_PIN=\"$(quote "$PIN")\""
    [ -z "$API" ] || echo "MINIAPP_API_TOKEN=\"$(quote "$API")\""
    [ -z "$WEATHER" ] || echo "OPENWEATHER_API_KEY=\"$(quote "$WEATHER")\""
    [ -z "$GUILD" ] || echo "GUILD_ID=\"$(quote "$GUILD")\""
    echo "WEB_SESSION_SECRET=\"$(od -An -tx1 -N32 /dev/urandom | tr -d ' \n')\""
    echo "GUILD_PUBLIC_BASE_URL=\"https://$SITE_DOMAIN\""
    echo "DATABASE_PATH=\"$DATA/bot.sqlite3\""
    echo "PORT=\"10000\""
  } > "$ENV_FILE.new"
  mv "$ENV_FILE.new" "$ENV_FILE"
  umask 022
else
  sed -i "s|^GUILD_PUBLIC_BASE_URL=.*|GUILD_PUBLIC_BASE_URL=\"https://$SITE_DOMAIN\"|" "$ENV_FILE"
  echo "비밀 값은 지난번에 넣은 것을 그대로 써요. ($ENV_FILE)"
fi

say "봇 서비스 등록"
cat > /etc/systemd/system/jemini.service <<UNIT
[Unit]
Description=Jemini Discord bot
After=network-online.target
Wants=network-online.target

[Service]
User=jemini
WorkingDirectory=$APP
EnvironmentFile=$ENV_FILE
Environment=PYTHONUNBUFFERED=1
ExecStart=/bin/sh -c 'RENDER_GIT_COMMIT=\$(git rev-parse HEAD) exec $VENV/bin/python bot.py'
Restart=always
RestartSec=60

[Install]
WantedBy=multi-user.target
UNIT
# main 이 바뀌면 받아서 다시 켠다 (Render 의 자동 배포와 같은 일).
cat > /etc/systemd/system/jemini-update.service <<UNIT
[Unit]
Description=Update Jemini bot from GitHub

[Service]
Type=oneshot
ExecStart=/usr/local/bin/jemini update
UNIT
cat > /etc/systemd/system/jemini-update.timer <<UNIT
[Unit]
Description=Check GitHub for a new Jemini bot version

[Timer]
OnActiveSec=5min
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
UNIT
cat > /usr/local/bin/jemini <<CMD
#!/usr/bin/env bash
# 사용법: sudo jemini check | start | stop | status | log | update
set -euo pipefail
bot() { runuser -u jemini -- env HOME=$DATA "\$@"; }
case "\${1:-}" in
  start)  systemctl enable --now jemini.service jemini-update.timer; echo "켰어요. 로그: sudo jemini log" ;;
  stop)   systemctl disable --now jemini-update.timer jemini.service; echo "멈췄어요." ;;
  status) systemctl --no-pager status jemini.service ;;
  log)    journalctl -u jemini.service -n 100 -f ;;
  update)
    bot git -C $APP fetch -q origin $BRANCH
    new="\$(bot git -C $APP rev-parse FETCH_HEAD)"
    [ "\$new" != "\$(bot git -C $APP rev-parse HEAD)" ] || exit 0
    bot git -C $APP reset -q --hard "\$new"
    bot $VENV/bin/pip install -q --disable-pip-version-check -r $APP/requirements.txt
    systemctl try-restart jemini.service
    echo "새 버전 \${new:0:7} 적용" ;;
  check)
    # 봇을 켜지 않고, 이 서버에서 디스코드에 접속되는지만 본다. 토큰은 화면에 나오지 않는다.
    python3 - $ENV_FILE <<'PY'
import re, sys, time, urllib.error, urllib.request
line = next(l for l in open(sys.argv[1]) if l.startswith("DISCORD_TOKEN="))
token = re.sub(r"\\\\(.)", r"\\1", line.strip().split("=", 1)[1][1:-1])
for number in range(3):
    time.sleep(2 if number else 0)
    request = urllib.request.Request("https://discord.com/api/v10/users/@me", headers={
        "Authorization": "Bot " + token, "User-Agent": "DiscordBot (https://github.com/sski0607-dotcom/discord-bot, 1.0)"})
    try:
        urllib.request.urlopen(request, timeout=15).close()
    except urllib.error.HTTPError as error:
        reason = {401: "토큰이 틀렸어요. Render 의 DISCORD_TOKEN 을 다시 확인해 주세요.",
                  403: "디스코드가 이 서버의 접속을 막고 있어요. 서버 IP 를 바꿔야 해요.",
                  429: "디스코드가 이 서버의 IP 를 막고 있어요. 서버 IP 를 바꿔야 해요."}.get(error.code, "디스코드 오류예요. 잠시 뒤 다시 해 주세요.")
        sys.exit(f"✖ {reason} (코드 {error.code})")
    except OSError as error:
        sys.exit(f"✖ 디스코드에 연결하지 못했어요: {error}")
print("✔ 디스코드 접속 정상 (3번 모두 성공)")
PY
    ;;
  *) echo "사용법: sudo jemini check | start | stop | status | log | update"; exit 1 ;;
esac
CMD
chmod 755 /usr/local/bin/jemini
systemctl daemon-reload

say "사이트 연결"
# 오라클의 Ubuntu 는 서버 안 방화벽이 80·443 을 막고 있다.
if command -v iptables >/dev/null && iptables -S INPUT | grep -q REJECT; then
  for port in 80 443; do
    iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null || iptables -I INPUT -p tcp --dport "$port" -j ACCEPT
  done
  if command -v netfilter-persistent >/dev/null; then netfilter-persistent save >/dev/null 2>&1; fi
fi
if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
  ufw allow proto tcp from any to any port 80,443 >/dev/null
fi
cat > /etc/caddy/Caddyfile <<CADDY
$SITE_DOMAIN {
	encode gzip
	reverse_proxy 127.0.0.1:10000
}
CADDY
systemctl enable -q caddy
systemctl restart caddy

say "설치 끝! 봇은 아직 켜지 않았어요."
echo "사이트 주소: https://$SITE_DOMAIN/guild"
echo "디스코드 접속 확인:"
/usr/local/bin/jemini check || true
echo "Render의 봇을 멈춘 다음 켜 주세요: sudo jemini start"
