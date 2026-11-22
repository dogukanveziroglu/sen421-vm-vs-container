#!/bin/bash
# Build the LXC golden image 9100, the LXC target 9101 (linked clone) and the Docker host CT 9201.
set -euo pipefail
. "$(dirname "$0")/env.sh"
mk_bench_user() { pve "pct exec $1 -- bash -c 'id bench >/dev/null 2>&1 || useradd -m -s /bin/bash bench; mkdir -p /home/bench/.ssh; cp /root/.ssh/authorized_keys /home/bench/.ssh/authorized_keys; chown -R bench:bench /home/bench/.ssh; chmod 700 /home/bench/.ssh; echo \"bench ALL=(ALL) NOPASSWD:ALL\" > /etc/sudoers.d/bench; chmod 440 /etc/sudoers.d/bench'"; }
add_cpuset() { pve "grep -q '^lxc.cgroup2.cpuset.cpus' /etc/pve/lxc/$1.conf || echo 'lxc.cgroup2.cpuset.cpus: $CPUSET' >> /etc/pve/lxc/$1.conf"; }
if ! pve "pct status 9100" >/dev/null 2>&1; then
  log "LXC: create 9100"
  pve "pct create 9100 $TPL --hostname sen421-lxc-tpl --pool sen421 --unprivileged 1 --features nesting=1 --cores 2 --memory 2048 --swap 0 \
    --rootfs local-lvm:8 --net0 name=eth0,bridge=vmbr0,ip=$LXC_IP/24,gw=$GW,hwaddr=BC:24:11:53:01:00,firewall=0 --nameserver $GW \
    --ssh-public-keys /root/sen421_bench.pub --ostype ubuntu"
fi
add_cpuset 9100
if ! pve "grep -q '^template: 1' /etc/pve/lxc/9100.conf"; then
  pve "pct start 9100" || true; sleep 5
  mk_bench_user 9100
  pve "pct push 9100 $W/sen421-runtime.tar.gz /tmp/sen421-runtime.tar.gz && pct push 9100 $W/sen421-api.service /tmp/sen421-api.service && pct push 9100 $W/install_app.sh /tmp/install_app.sh && pct exec 9100 -- sh /tmp/install_app.sh && pct exec 9100 -- rm -f /tmp/sen421-runtime.tar.gz"
  sudo ip neigh flush to "$LXC_IP" || true
  wait_http "http://$LXC_IP:8080/health" 120; log "LXC: app answers on the golden image"
  pve "pct shutdown 9100 --timeout 60 && pct template 9100"; log "LXC: 9100 is a template"
fi
if ! pve "pct status 9101" >/dev/null 2>&1; then
  pve "pct clone 9100 9101 --hostname sen421-lxc --pool sen421"
fi
add_cpuset 9101
pve "pct set 9101 --net0 name=eth0,bridge=vmbr0,ip=$LXC_IP/24,gw=$GW,hwaddr=BC:24:11:53:01:01,firewall=0 && pct start 9101" || true
sudo ip neigh flush to "$LXC_IP" || true
wait_http "http://$LXC_IP:8080/health" 120
curl -s "http://$LXC_IP:8080/info"; echo; log "LXC: 9101 ready"
if ! pve "pct status 9201" >/dev/null 2>&1; then
  log "Docker host: create 9201"
  pve "pct create 9201 $TPL --hostname sen421-docker --pool sen421 --unprivileged 1 --features nesting=1,keyctl=1 --cores 2 --memory 3072 --swap 0 \
    --rootfs local-lvm:16 --net0 name=eth0,bridge=vmbr0,ip=$DOCKER_IP/24,gw=$GW,hwaddr=BC:24:11:53:02:01,firewall=0 --nameserver $GW \
    --ssh-public-keys /root/sen421_bench.pub --ostype ubuntu"
fi
add_cpuset 9201
pve "pct start 9201" || true; sleep 5
mk_bench_user 9201
pve "pct exec 9201 -- bash -c 'command -v docker >/dev/null || { export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq docker.io >/dev/null; }; usermod -aG docker bench; docker version --format \"server {{.Server.Version}}\"'"
pve "pct exec 9201 -- docker image inspect sen421-api:1.0 >/dev/null 2>&1 || { pct push 9201 $W/sen421-api_1.0.docker.tar.gz /tmp/sen421-api.docker.tar.gz && pct exec 9201 -- sh -c 'gunzip -c /tmp/sen421-api.docker.tar.gz | docker load && rm -f /tmp/sen421-api.docker.tar.gz'; }"
pve "pct exec 9201 -- sh -c 'docker rm -f api-verify >/dev/null 2>&1; docker run -d --name api-verify --runtime=runc --network host --memory 2g --memory-swap 2g sen421-api:1.0'"
wait_http "http://$DOCKER_IP:8080/health" 90
curl -s "http://$DOCKER_IP:8080/info"; echo
pve "find /sys/fs/cgroup/lxc/9201 -maxdepth 7 -type d -name '*docker*' | head -5"
pve "pct exec 9201 -- docker rm -f api-verify"
log "LXC+Docker: done"
