# ReqRadar 统一 PostgreSQL 17 镜像
# 基于 postgres:17，编译安装 Apache AGE + pgvector + zhparser/scws。
# 参考：MemLake deploy/Dockerfile.pg（基线 c22b50d）。
#
# 可配置构建参数（避免把镜像源写死）：
#   APT_MIRROR     Debian 镜像源主机（例如 mirrors.aliyun.com；留空使用官方源）
#   GITHUB_MIRROR  GitHub 加速前缀（例如 https://ghfast.top/；留空使用官方 GitHub）
#   AGE_VERSION    AGE 分支/标签（默认 PG17/v1.7.0-rc0）
#   PGVECTOR_VERSION pgvector 标签（默认 v0.8.6）

FROM postgres:17

ARG APT_MIRROR=""
ARG GITHUB_MIRROR=""
ARG AGE_VERSION="PG17/v1.7.0-rc0"
ARG PGVECTOR_VERSION="v0.8.6"

# 可选 Debian 镜像源替换
RUN if [ -n "${APT_MIRROR}" ]; then \
      sed -i "s|deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources 2>/dev/null \
      || sed -i "s|deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list 2>/dev/null \
      || true; \
    fi

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    postgresql-server-dev-17 \
    git \
    wget \
    ca-certificates \
    flex \
    bison \
    autoconf \
    automake \
    libtool \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

# 放宽 git HTTP 限制，便于大仓库浅克隆
RUN git config --global http.postBuffer 524288000 \
    && git config --global http.lowSpeedLimit 0 \
    && git config --global http.lowSpeedTime 999999

# 编译安装 Apache AGE（PG17 对应版本）
RUN git clone --depth 1 --branch "${AGE_VERSION}" \
        "${GITHUB_MIRROR}https://github.com/apache/age.git" /tmp/age \
    && cd /tmp/age \
    && make PG_CONFIG=/usr/lib/postgresql/17/bin/pg_config install \
    && rm -rf /tmp/age

# 编译安装 pgvector
RUN git clone --depth 1 --branch "${PGVECTOR_VERSION}" \
        "${GITHUB_MIRROR}https://github.com/pgvector/pgvector.git" /tmp/pgvector \
    && cd /tmp/pgvector \
    && make PG_CONFIG=/usr/lib/postgresql/17/bin/pg_config \
    && make PG_CONFIG=/usr/lib/postgresql/17/bin/pg_config install \
    && rm -rf /tmp/pgvector

# 编译安装 scws（zhparser 依赖的中文分词库）
# scws 老代码未包含 <unistd.h>，在 GCC 14 下会因 implicit declaration 报错，这里显式放宽。
# scws 的 etc/Makefile.am 安装规则与 install-sh 不兼容，补一个空目标避免 make install 失败。
RUN git clone --depth 1 \
        "${GITHUB_MIRROR}https://github.com/amutu/scws.git" /tmp/scws \
    && cd /tmp/scws \
    && ([ -f configure ] || autoreconf -i) \
    && ./configure --prefix=/usr/local \
    && printf 'install-sysconfDATA:\n\t:\n' >> etc/Makefile \
    && make -j"$(nproc)" CFLAGS="-O2 -Wno-error=implicit-function-declaration -Wno-error=implicit-int" \
    && make install \
    && ldconfig \
    && rm -rf /tmp/scws

# 编译安装 zhparser（中文全文检索解析器）
RUN git clone --depth 1 \
        "${GITHUB_MIRROR}https://github.com/amutu/zhparser.git" /tmp/zhparser \
    && cd /tmp/zhparser \
    && make PG_CONFIG=/usr/lib/postgresql/17/bin/pg_config \
    && make PG_CONFIG=/usr/lib/postgresql/17/bin/pg_config install \
    && rm -rf /tmp/zhparser

# 清理编译期依赖，减小最终镜像
RUN apt-get purge -y build-essential postgresql-server-dev-17 git wget ca-certificates \
        flex bison autoconf automake libtool pkg-config \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*
