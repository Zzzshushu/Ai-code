#!/usr/bin/env bash
# HotShot 一键落地（阿里云 ECS / Ubuntu 22.04），把 docs/DEPLOY.md 第 12 节的 12.2-12.6 串起来。
#
# 用法（把项目传到服务器后，在项目根目录执行）：
#   sudo bash deploy/bootstrap.sh
#   sudo bash deploy/bootstrap.sh --no-service     # 只准备到自检，不装 systemd、不起服务
#   sudo bash deploy/bootstrap.sh --skip-deps      # 跳过 apt（已装好或网络受限）
#   sudo bash deploy/bootstrap.sh --src /root/hotshot
#
# 幂等：重复执行只补差，不会动 /opt/hotshot 下的数据（hotshot.db / output / data 都保留）。
set -euo pipefail

# 可用环境变量覆盖，便于装到别处或本地演练：HOTSHOT_APP_DIR / HOTSHOT_APP_USER / HOTSHOT_SERVICE / HOTSHOT_PORT
APP_DIR="${HOTSHOT_APP_DIR:-/opt/hotshot}"
APP_USER="${HOTSHOT_APP_USER:-hotshot}"
SERVICE="${HOTSHOT_SERVICE:-hotshot}"
TZ_NAME=Asia/Shanghai
PORT="${HOTSHOT_PORT:-8787}"
SRC_DIR=""
SKIP_DEPS=0
NO_SERVICE=0
PY="$APP_DIR/.venv/bin/python"

usage() {
  cat <<'EOF'
用法：sudo bash deploy/bootstrap.sh [选项]

  --src DIR      代码来源目录（默认：本脚本所在目录的上一级）
  --port N       服务端口（默认 8787，只监听 127.0.0.1，不对公网）
  --skip-deps    跳过 apt 安装（已装好依赖，或 apt 源不可用）
  --no-service   准备好依赖与 .env 就停，不装 systemd、不起服务
  -h, --help     看这页
EOF
}

log()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[!] %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m[x] %s\033[0m\n' "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --src) SRC_DIR="${2:?--src 需要目录参数}"; shift 2 ;;
    --port) PORT="${2:?--port 需要端口号}"; shift 2 ;;
    --skip-deps) SKIP_DEPS=1; shift ;;
    --no-service) NO_SERVICE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage; die "未知参数：$1" ;;
  esac
done

[[ "${EUID:-$(id -u)}" -eq 0 ]] || die "请用 root 执行：sudo bash $0"
command -v apt-get >/dev/null 2>&1 || die "本脚本只覆盖 Ubuntu/Debian；其他发行版按 docs/DEPLOY.md 第 12 节手工走"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -z "$SRC_DIR" ]]; then
  SRC_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
fi
[[ -f "$SRC_DIR/hotshot/api.py" ]] || die "在 $SRC_DIR 找不到 hotshot/api.py，用 --src 指定项目根目录"

# ---------- 12.2 系统准备：先把时区定死 ----------
log "1/6 系统准备（时区 -> $TZ_NAME）"
if ! timedatectl set-timezone "$TZ_NAME"; then
  warn "timedatectl 没成功（不是 systemd 主机？）；后面 .env 里的 TZ 仍能兜住进程时区"
fi
if [[ $SKIP_DEPS -eq 1 ]]; then
  warn "按 --skip-deps 跳过 apt（需要 python3-venv / rsync 已装好）"
else
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y
  apt-get install -y python3-venv python3-pip sqlite3 rsync curl
fi
command -v rsync >/dev/null 2>&1 || die "缺 rsync：apt-get install -y rsync（或去掉 --skip-deps）"

# ---------- 12.3 放代码 + 装依赖 ----------
log "2/6 同步代码到 $APP_DIR"
if ! id -u "$APP_USER" >/dev/null 2>&1; then
  useradd -r -d "$APP_DIR" -s /bin/bash "$APP_USER"
fi
mkdir -p "$APP_DIR" "$APP_DIR/output" "$APP_DIR/data"
if [[ "$(readlink -f "$SRC_DIR")" != "$(readlink -f "$APP_DIR")" ]]; then
  rsync -a \
    --exclude '.venv' --exclude '__pycache__' --exclude '.git' \
    --exclude '.selenium_profile' --exclude 'data-db' \
    --exclude '*.db' --exclude '*.db-wal' --exclude '*.db-shm' --exclude '*.log' \
    "$SRC_DIR"/ "$APP_DIR"/
else
  log "代码已经在 $APP_DIR，跳过同步"
fi
# 库文件单独处理：rsync 不碰 *.db，避免重复执行时用旧副本盖掉线上数据；
# 只有目标还没有库时才带一份过去（想把本机那 60 件商品搬过来就靠这一步）。
if [[ -f "$SRC_DIR/hotshot.db" && ! -f "$APP_DIR/hotshot.db" ]]; then
  if [[ -s "$SRC_DIR/hotshot.db-wal" ]]; then
    warn "来源库还有未合并的 WAL：更稳的做法是本机先停服务，执行 sqlite3 hotshot.db \"PRAGMA wal_checkpoint(TRUNCATE);\" 再上传"
  fi
  cp "$SRC_DIR/hotshot.db" "$APP_DIR/hotshot.db"
fi
chown -R "$APP_USER":"$APP_USER" "$APP_DIR"

log "3/6 建 venv 并装依赖"
if [[ ! -x "$PY" ]]; then
  sudo -u "$APP_USER" python3 -m venv "$APP_DIR/.venv"
fi
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -q --upgrade pip
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
if ! sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -q opencv-python-headless; then
  warn "opencv-python-headless 没装上：包装文字擦除会退回插值填充，不影响运行"
fi

# ---------- 12.4 .env ----------
log "4/6 处理 .env"
if [[ ! -f "$APP_DIR/.env" ]]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  warn "已按 .env.example 生成 .env，里面的 key 需要你填（IMAGE_API_KEY / 联盟 AppKey 等）"
fi
if ! grep -qE '^[[:space:]]*TZ=' "$APP_DIR/.env"; then
  printf '\n# 业务时区：调度（每天 10:00 / 22:00）与每日生图额度都按本地时区算\nTZ=%s\n' "$TZ_NAME" >> "$APP_DIR/.env"
fi
chown -R "$APP_USER":"$APP_USER" "$APP_DIR"
chmod 600 "$APP_DIR/.env"      # 里面是能直接花钱的钥匙

# ---------- 12.5 自检（不花生图的钱） ----------
log "5/6 部署自检（数据源只拉 1 条，不生图）"
cd "$APP_DIR"
SELF_OK=0
if sudo -u "$APP_USER" env PYTHONPATH="$APP_DIR" HOME="$APP_DIR" \
     "$PY" -X utf8 -m hotshot.selftest; then
  SELF_OK=1
else
  warn "自检未通过：按上面的 [✗] 逐条修（多半是 .env 里的 key / 权限包），修完重跑本脚本"
fi

# ---------- 12.6 systemd ----------
if [[ $NO_SERVICE -eq 1 ]]; then
  log "6/6 按 --no-service 跳过 systemd"
  exit 0
fi

log "6/6 安装 systemd 常驻"
cat > "/etc/systemd/system/${SERVICE}.service" <<UNIT
[Unit]
Description=HotShot 生图工作台
After=network-online.target
Wants=network-online.target

[Service]
User=${APP_USER}
Group=${APP_USER}
WorkingDirectory=${APP_DIR}
Environment=PYTHONUNBUFFERED=1
Environment=TZ=${TZ_NAME}
Environment=PYTHONPATH=${APP_DIR}
Environment=WEB_HOST=127.0.0.1
Environment=WEB_PORT=${PORT}
ExecStart=${PY} -X utf8 -m hotshot.api
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null

if [[ $SELF_OK -eq 1 ]]; then
  systemctl restart "$SERVICE"
  sleep 3
  systemctl --no-pager --full status "$SERVICE" | head -n 8 || true
  journalctl -u "$SERVICE" -n 20 --no-pager | grep -E "业务时区|Uvicorn running" || true
else
  warn "自检没过，先不起服务；把 .env 补好后执行：systemctl restart $SERVICE"
fi

cat <<EOF

下一步：
  1. 本机开隧道：ssh -L ${PORT}:127.0.0.1:${PORT} root@<ECS公网IP>
     浏览器打开 http://127.0.0.1:${PORT}
     （${PORT} 不要开进安全组：本工具没有登录鉴权，对公网开放等于把 API Key 交给别人）
  2. 看日志：journalctl -u ${SERVICE} -f      # 应出现「业务时区：UTC+8」
  3. 备份与省钱：docs/DEPLOY.md 12.8（SQLite 先 wal_checkpoint 再复制，产物同步到 OSS）
EOF
