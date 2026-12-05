#!/usr/bin/env bash
# Installs what the server needs: Docker Engine, the Compose plugin and Git. Nothing else.
# Run once on a fresh server:   sudo bash install-prereqs.sh        (add --yes to skip questions)
set -euo pipefail
YES=0; [ "${1:-}" = "--yes" ] && YES=1
ask() { [ $YES -eq 1 ] && return 0; read -r -p "$1 [y/N] " a; [[ "$a" =~ ^[Yy] ]]; }

if [ "$(id -u)" -ne 0 ]; then echo "Please run with sudo: sudo bash install-prereqs.sh"; exit 1; fi
. /etc/os-release
case "$ID:${VERSION_ID%%.*}" in
  rocky:9|rocky:10|rhel:9|rhel:10|almalinux:9|almalinux:10) FAMILY=rhel ;;
  ubuntu:22|ubuntu:24) FAMILY=ubuntu ;;
  *) echo "This script supports Rocky Linux 9 or 10 and Ubuntu 22.04 or 24.04. Found: $PRETTY_NAME"; exit 1 ;;
esac
echo "System: $PRETTY_NAME"

if [ "$FAMILY" = rhel ]; then
  CONFLICTS=$(rpm -qa --qf '%{NAME}\n' podman-docker buildah docker docker-client docker-common 2>/dev/null | grep -v 'not installed' || true)
  if [ -n "$CONFLICTS" ]; then
    echo "These packages clash with Docker Engine and will be removed:"; echo "$CONFLICTS"
    ask "Remove them?" || { echo "Stopped. Nothing changed."; exit 1; }
    dnf -y remove $CONFLICTS
  fi
  dnf -y install dnf-plugins-core git
  if ! dnf repolist | grep -q docker-ce; then
    dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo \
      || dnf config-manager addrepo --from-repofile=https://download.docker.com/linux/rhel/docker-ce.repo
  fi
  dnf -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  if [ "${VERSION_ID%%.*}" -ge 10 ]; then
    # Rocky/RHEL 10 don't install the iptables command or the xt_addrtype kernel module by default, and
    # Docker needs both for container networking. firewalld only notices iptables after a restart.
    dnf -y install iptables-nft kernel-modules-extra
    if ! modprobe xt_addrtype 2>/dev/null; then
      echo "Note: the xt_addrtype module didn't load. If Docker fails to start below, reboot (sudo reboot)"
      echo "      so the running kernel matches the installed modules, then run this script again."
    fi
    echo xt_addrtype > /etc/modules-load.d/incident-monitor-docker.conf
    if systemctl is-active --quiet firewalld; then systemctl restart firewalld; fi
  fi
  systemctl is-active --quiet firewalld && echo "firewalld is running (no ports opened; use open-firewall.sh)." \
    || echo "Note: firewalld isn't running. Start it with: sudo systemctl enable --now firewalld"
  echo "SELinux: $(getenforce 2>/dev/null || echo unknown). It stays as it is; the containers are labelled with :z."
else
  CONFLICTS=$(dpkg-query -W -f='${binary:Package} ${Status}\n' docker.io docker-compose docker-compose-v2 podman-docker containerd runc 2>/dev/null | awk '/install ok installed/{print $1}' || true)
  if [ -n "$CONFLICTS" ]; then
    echo "These packages clash with Docker Engine and will be removed:"; echo "$CONFLICTS"
    ask "Remove them?" || { echo "Stopped. Nothing changed."; exit 1; }
    apt-get -y remove $CONFLICTS
  fi
  apt-get update
  apt-get -y install ca-certificates curl git
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME:-$VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update
  apt-get -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  ufw status 2>/dev/null | grep -q active && echo "ufw is active (no ports opened; use open-firewall.sh)." \
    || echo "Note: ufw isn't active. See INSTALL.md about the firewall."
fi

systemctl reset-failed docker 2>/dev/null || true
if ! systemctl enable --now docker; then
  echo
  echo "Docker didn't start. Its own reason:"
  journalctl -u docker.service --no-pager -n 200 2>/dev/null | grep -iE "failed to start daemon|level=(error|fatal)" | tail -3
  echo
  echo "See the Docker rows of the troubleshooting table in INSTALL.md, or send that line to whoever maintains this."
  exit 1
fi

USERNAME="${SUDO_USER:-}"
if [ -n "$USERNAME" ] && ! id -nG "$USERNAME" | grep -qw docker; then
  echo
  echo "Optional: let $USERNAME run Docker without sudo by joining the 'docker' group."
  echo "Warning: that group can control the whole server, the same as root."
  if [ $YES -eq 0 ] && ask "Add $USERNAME to the docker group?"; then
    usermod -aG docker "$USERNAME"; echo "Done. Sign out and back in for it to take effect."
  else
    echo "Skipped. The other scripts will use sudo when they need Docker."
  fi
fi

echo; echo "Checking:"
docker version --format 'Docker Engine {{.Server.Version}}: OK'
docker compose version
git --version
echo; echo "Ready. Next: bash setup.sh"
