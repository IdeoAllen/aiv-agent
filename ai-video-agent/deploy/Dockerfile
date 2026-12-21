# 爆款口播智能体 · Web 版镜像
# 只装云端出片链路需要的依赖：ffmpeg + Python 运行库 + 中文字体，不需要 GPU。
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUTF8=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    TZ=Asia/Shanghai \
    DEBIAN_FRONTEND=noninteractive

# ffmpeg：剪辑/烧字幕/编码；fonts-noto-cjk：中文封面与字幕兜底；
# tzdata：日志与任务时间按北京时间
# 构建走国内源（阿里云），海外机器可把 MIRROR 换成官方源
ARG MIRROR=mirrors.aliyun.com
RUN set -eux; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
        sed -i "s|deb.debian.org|${MIRROR}|g; s|security.debian.org|${MIRROR}|g" \
            /etc/apt/sources.list.d/debian.sources; \
    else \
        sed -i "s|deb.debian.org|${MIRROR}|g; s|security.debian.org|${MIRROR}|g" /etc/apt/sources.list; \
    fi; \
    apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg curl ca-certificates tzdata fonts-noto-cjk \
    && ln -snf /usr/share/zoneinfo/${TZ} /etc/localtime && echo ${TZ} > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 依赖单独一层，改代码不用重装
COPY deploy/requirements-server.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -i https://${MIRROR}/pypi/simple/ \
        --trusted-host ${MIRROR} -r /tmp/requirements.txt

# 业务代码（.dockerignore 已排除本机数据、vendor、node_modules、App 工程）
COPY . /app

# 非 root 运行；/data 是数据库、成片、上传素材的落盘位置
RUN useradd -m -u 10001 aiv \
    && mkdir -p /data /app/logs \
    && chown -R aiv:aiv /app /data
USER aiv

ENV AIV_DATA_DIR=/data \
    AIV_PORT=8765 \
    AIV_DEPLOY_MODE=saas \
    AIV_FORCE_CLOUD=1

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8765/api/health || exit 1

CMD ["python", "-m", "app.main"]
