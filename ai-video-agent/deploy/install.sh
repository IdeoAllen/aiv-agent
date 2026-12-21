#!/usr/bin/env bash
# 爆款口播智能体 · Web 版（saas）一键部署
# 支持：Alibaba Cloud Linux 3 / CentOS 8+（dnf）、Ubuntu 22.04+ / Debian 12（apt）
#
# 用法（代码已放到 /opt/aiv）：
#   sudo DOMAIN=aiv.yourdomain.com bash deploy/install.sh
#   sudo bash deploy/install.sh                        # 只用公网 IP 访问，不开 HTTPS
#   sudo DOMAIN=... AIV_DATA_DISK=/dev/vdb bash deploy/install.sh   # 顺带挂数据盘
#
# 做的事：装依赖 → (可选)挂数据盘 → 建 venv → 写 .env → systemd → Nginx
#        → SELinux/firewalld 放行 → 签发 HTTPS → 健康检查
# 不装：本地模型/GPU 依赖（云版不需要）
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/aiv}"
DOMAIN="${DOMAIN:-}"
SERVICE_USER="${SERVICE_USER:-aiv}"
PORT="${AIV_PORT:-8765}"
DATA_DISK="${AIV_DATA_DISK:-}"
DATA_DIR="${AIV_DATA_DIR:-}"
ACME_WEBROOT="/var/www/acme"
SSL_DIR="/etc/nginx/ssl"

log() { printf '\033[36m[deploy]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[deploy:warn]\033[0m %s\n' "$*"; }
die() { printf '\033[31m[deploy:error]\033[0m %s\n' "$*" >&2; exit 1; }

[[ ${EUID} -eq 0 ]] || die "请用 sudo 执行"
[[ -f "${APP_DIR}/app/main.py" ]] || die "${APP_DIR} 下没有 app/main.py，请先把代码放到 ${APP_DIR}"

# ---------- 0. 识别发行版 ----------
if command -v dnf >/dev/null 2>&1; then
    PKG="dnf"
elif command -v apt-get >/dev/null 2>&1; then
    PKG="apt"
else
    die "只支持 dnf / apt 系发行版"
fi
log "发行版：$(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-unknown}") · 包管理器 ${PKG}"

# ---------- 1. 系统依赖 ----------
log "安装系统依赖（Python / Nginx / ffmpeg / 解压与证书工具）"
if [[ "${PKG}" == "apt" ]]; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq python3 python3-venv python3-pip ffmpeg nginx \
        curl tar xz-utils openssl ca-certificates fonts-noto-cjk >/dev/null
    PY=python3
else
    dnf install -y -q python3.11 python3.11-pip nginx curl tar xz openssl ca-certificates >/dev/null
    # 中文字体：随包已带商用字体，系统字体只是兜底（缺了字幕/封面会退回内置）
    dnf install -y -q google-noto-sans-cjk-ttc-fonts >/dev/null 2>&1 || \
        dnf install -y -q wqy-zenhei-fonts >/dev/null 2>&1 || \
        warn "系统中文未装上，将使用随包内置字体"
    PY=python3.11
    command -v python3.11 >/dev/null 2>&1 || die "缺 python3.11，请先执行 dnf install python3.11"
fi

# ffmpeg：dnf 源里未必有（ALinux 3 默认无），缺了就装静态构建
if ! command -v ffmpeg >/dev/null 2>&1; then
    warn "源里没有 ffmpeg，改装静态构建到 /usr/local/bin"
    tmp="$(mktemp -d)"
    curl -fsSL https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz \
        -o "${tmp}/ffmpeg.tar.xz" || die "ffmpeg 静态包下载失败，请手动安装 ffmpeg"
    tar -xJf "${tmp}/ffmpeg.tar.xz" -C "${tmp}"
    install -m 0755 "${tmp}"/ffmpeg-*-static/ffmpeg /usr/local/bin/ffmpeg
    install -m 0755 "${tmp}"/ffmpeg-*-static/ffprobe /usr/local/bin/ffprobe
    rm -rf "${tmp}"
fi
ffmpeg -version >/dev/null 2>&1 || die "ffmpeg 不可用"
log "ffmpeg $(ffmpeg -version | head -1 | awk '{print $3}')"

# ---------- 2. 数据盘（可选，显式给 AIV_DATA_DISK 才动） ----------
if [[ -n "${DATA_DISK}" ]]; then
    [[ -b "${DATA_DISK}" ]] || die "${DATA_DISK} 不是块设备"
    if ! mountpoint -q /data; then
        log "格式化并挂载 ${DATA_DISK} → /data（成片与数据库都落这里）"
        mkfs.xfs -f "${DATA_DISK}" >/dev/null
        mkdir -p /data
        DISK_UUID="$(blkid -s UUID -o value "${DATA_DISK}")"
        grep -q "UUID=${DISK_UUID}" /etc/fstab || \
            echo "UUID=${DISK_UUID} /data xfs defaults,nofail 0 2" >> /etc/fstab
        mount -a
        mountpoint -q /data || die "挂载 /data 失败，检查 ${DATA_DISK}"
    else
        log "/data 已挂载，跳过格式化（避免动到已有数据）"
    fi
fi
if [[ -z "${DATA_DIR}" ]]; then
    if mountpoint -q /data; then DATA_DIR="/data/aiv"; else DATA_DIR="${APP_DIR}/data"; fi
fi
log "数据目录：${DATA_DIR}"

# ---------- 3. 运行账号与目录 ----------
id -u "${SERVICE_USER}" >/dev/null 2>&1 || {
    log "创建运行账号 ${SERVICE_USER}"
    useradd --system --create-home --home-dir "${APP_DIR}" --shell /bin/bash "${SERVICE_USER}"
}
mkdir -p "${DATA_DIR}" "${APP_DIR}/logs" "${ACME_WEBROOT}" "${SSL_DIR}"
chown -R "${SERVICE_USER}:${SERVICE_USER}" "${DATA_DIR}" "${APP_DIR}"
chmod 755 "${ACME_WEBROOT}"

# ---------- 4. Python 依赖 ----------
if [[ ! -x "${APP_DIR}/.venv/bin/python" ]]; then
    log "创建 venv（${PY}）"
    "${PY}" -m venv "${APP_DIR}/.venv"
fi
log "安装 Python 依赖"
"${APP_DIR}/.venv/bin/pip" install -q -U pip
"${APP_DIR}/.venv/bin/pip" install -q -r "${APP_DIR}/deploy/requirements-server.txt"

# ---------- 5. .env ----------
if [[ ! -f "${APP_DIR}/.env" ]]; then
    ADMIN_PW="Aiv$(head -c 12 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 12)!"
    log "生成 ${APP_DIR}/.env（初始管理员 admin / ${ADMIN_PW}，登录后请立即改）"
    sed -e "s|^AIV_DATA_DIR=.*|AIV_DATA_DIR=${DATA_DIR}|" \
        -e "s|^AIV_DEFAULT_PASSWORD=.*|AIV_DEFAULT_PASSWORD=${ADMIN_PW}|" \
        -e "s|^AIV_PORT=.*|AIV_PORT=${PORT}|" \
        -e "s|^AIV_ADMIN_ACCOUNTS=.*|AIV_ADMIN_ACCOUNTS=admin|" \
        "${APP_DIR}/deploy/env.example" > "${APP_DIR}/.env"
    chmod 600 "${APP_DIR}/.env"
else
    log "沿用已有 ${APP_DIR}/.env（不覆盖线上配置）"
    ADMIN_PW="（沿用原配置）"
fi
chown "${SERVICE_USER}:${SERVICE_USER}" "${APP_DIR}/.env"

# ---------- 6. systemd ----------
log "写入 systemd 服务"
sed "s|/opt/aiv|${APP_DIR}|g; s|User=aiv|User=${SERVICE_USER}|; s|Group=aiv|Group=${SERVICE_USER}|" \
    "${APP_DIR}/deploy/aiv.service" > /etc/systemd/system/aiv.service
systemctl daemon-reload
systemctl enable aiv >/dev/null
systemctl restart aiv

# ---------- 7. SELinux / firewalld（ALinux 3 默认都有） ----------
if command -v getenforce >/dev/null 2>&1 && [[ "$(getenforce)" == "Enforcing" ]]; then
    log "SELinux 为 Enforcing：放行 Nginx 反代与证书目录"
    setsebool -P httpd_can_network_connect 1 || warn "setsebool 失败，反代可能 502"
    chcon -R -t httpd_sys_content_t "${ACME_WEBROOT}" 2>/dev/null || true
fi
if systemctl is-active firewalld >/dev/null 2>&1; then
    log "firewalld 放行 80/443"
    firewall-cmd --permanent --add-service=http >/dev/null
    firewall-cmd --permanent --add-service=https >/dev/null
    firewall-cmd --reload >/dev/null
fi

# ---------- 8. Nginx ----------
function write_site() {  # $1=域名占位值 $2=http|https
    local conf
    conf="$(mktemp)"
    sed -e "s|__DOMAIN__|$1|" -e "s|__PORT__|${PORT}|" \
        -e "s|__ACME_ROOT__|${ACME_WEBROOT}|" \
        "${APP_DIR}/deploy/nginx-aiv.conf" > "${conf}"
    if [[ "$2" == "https" ]]; then
        cat >> "${conf}" <<EOF

server {
    listen 443 ssl http2;
    server_name $1;
    ssl_certificate     ${SSL_DIR}/aiv.crt;
    ssl_certificate_key ${SSL_DIR}/aiv.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size 80m;
    proxy_read_timeout 900s;
    proxy_send_timeout 900s;
    location /.well-known/acme-challenge/ { root ${ACME_WEBROOT}; }
    location /ws/ {
        proxy_pass http://127.0.0.1:${PORT};
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
    location / {
        proxy_pass http://127.0.0.1:${PORT};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_buffering off;
    }
}
EOF
    fi
    if [[ -d /etc/nginx/sites-available ]]; then
        install -m 0644 "${conf}" /etc/nginx/sites-available/aiv.conf
        ln -sf /etc/nginx/sites-available/aiv.conf /etc/nginx/sites-enabled/aiv.conf
        rm -f /etc/nginx/sites-enabled/default
    else
        install -m 0644 "${conf}" /etc/nginx/conf.d/aiv.conf
    fi
    rm -f "${conf}"
}

log "写入 Nginx 反代（80 端口）"
write_site "${DOMAIN:-_}" http
nginx -t && systemctl enable nginx >/dev/null 2>&1 || true
systemctl restart nginx

# ---------- 9. HTTPS（acme.sh，跨发行版一致） ----------
if [[ -n "${DOMAIN}" ]]; then
    log "为 ${DOMAIN} 申请 HTTPS 证书"
    if [[ ! -x /root/.acme.sh/acme.sh ]]; then
        curl -fsSL https://get.acme.sh | sh -s email="admin@${DOMAIN}" >/dev/null 2>&1 || \
            warn "acme.sh 安装失败，可稍后手动签发"
    fi
    if [[ -x /root/.acme.sh/acme.sh ]]; then
        /root/.acme.sh/acme.sh --set-default-ca --server letsencrypt >/dev/null 2>&1 || true
        if /root/.acme.sh/acme.sh --issue -d "${DOMAIN}" -w "${ACME_WEBROOT}" --force; then
            /root/.acme.sh/acme.sh --install-cert -d "${DOMAIN}" \
                --key-file "${SSL_DIR}/aiv.key" \
                --fullchain-file "${SSL_DIR}/aiv.crt" \
                --reloadcmd "systemctl reload nginx"
            write_site "${DOMAIN}" https
            nginx -t && systemctl reload nginx
            log "HTTPS 已就绪：https://${DOMAIN}"
        else
            warn "证书未签发：确认 ${DOMAIN} 已解析到本机公网 IP、安全组放行 80，然后重跑本脚本"
        fi
    fi
else
    warn "未指定 DOMAIN：先按 http://<公网IP> 访问，配好域名后重跑本脚本即可上 HTTPS"
fi

# ---------- 10. 健康检查 ----------
sleep 3
if curl -fsS "http://127.0.0.1:${PORT}/api/health" >/dev/null; then
    log "后端已就绪：http://127.0.0.1:${PORT}/api/health"
else
    die "后端未就绪，看日志：journalctl -u aiv -n 80 --no-pager"
fi

cat <<EOF

部署完成
  访问地址   : ${DOMAIN:+https://${DOMAIN}}${DOMAIN:-http://<ECS 公网 IP>}
  管理员账号 : admin
  初始口令   : ${ADMIN_PW}
  配置文件   : ${APP_DIR}/.env
  数据目录   : ${DATA_DIR}      （数据库 / 成片 / 上传 / 加密凭证，备份这一个目录）
  服务日志   : journalctl -u aiv -f
  重启服务   : systemctl restart aiv

上线前还要做三件事
  1) 阿里云安全组放行 80 / 443（${PORT} 不要对公网开放）
  2) 域名解析 A 记录指向本机公网 IP（HTTPS 签发需要）
  3) 登录后到「配置」页填云唇形（百炼）与云配音（MiniMax）Key，
     或直接写进 ${APP_DIR}/.env 的 AIV_LIPSYNC_KEY / AIV_MINIMAX_KEY 再重启服务
EOF
