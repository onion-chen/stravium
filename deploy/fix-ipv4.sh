#!/usr/bin/env bash
# IPv4 优先修复：VM 无 IPv6 路由时，podman 会因镜像源域名解析到 AAAA 而拉取失败。
# 用法：SUDO_PW='你的sudo密码' bash fix-ipv4.sh
# 说明：/etc/gai.conf 的修改可长期保留（IPv4 优先）；/etc/hosts 中的镜像源 IPv4 固定是临时的，
#      拉完镜像可按需删除（Cloudflare 类 CDN 的 IPv4 可能变化）。
set -e
PW="${SUDO_PW:?need SUDO_PW}"
sudo_sh() { echo "$PW" | sudo -S bash -c "$1"; }

# 1) gai.conf：IPv4 优先（可逆，建议保留）
sudo_sh "test -f /etc/gai.conf || touch /etc/gai.conf; grep -q 'precedence ::ffff:0:0/96' /etc/gai.conf || echo 'precedence ::ffff:0:0/96 100' >> /etc/gai.conf"

# 2) 临时固定镜像源到 IPv4（示例；按实际 A 记录调整，拉完可移除）
# sudo_sh "grep -q 'docker.1ms.run' /etc/hosts || echo '125.38.4.104 docker.1ms.run' >> /etc/hosts"
# sudo_sh "grep -q 'image-mirror.r2.daocloud.vip' /etc/hosts || echo '104.21.24.221 image-mirror.r2.daocloud.vip' >> /etc/hosts"

tail -1 /etc/gai.conf
