# Shared settings for the deploy and measurement scripts (sourced, not executed).
PVE=root@192.168.1.146
PVE_KEY="$HOME/.ssh/dogukan_main"
GUEST_KEY="$HOME/.ssh/sen421_bench"
GUEST_SSH_OPTS="-i $GUEST_KEY -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR"
BUNDLE="$HOME/PycharmProjects/sen421-vm-vs-container/.work/bundle"
W=/root/sen421-work
GW=192.168.1.1
VM_IP=192.168.1.201; LXC_IP=192.168.1.202; DOCKER_IP=192.168.1.203
VMPROV_IP=192.168.1.211; LXCPROV_IP=192.168.1.212
CPUSET=6,7
TPL=local:vztmpl/ubuntu-26.04-standard_26.04-1_amd64.tar.zst
pve() { ssh -i "$PVE_KEY" -o BatchMode=yes -o ConnectTimeout=10 "$PVE" "$@"; }
gssh() { ip=$1; shift; ssh $GUEST_SSH_OPTS "bench@$ip" "$@"; }
log() { echo "[$(date +%T)] $*"; }
wait_http() { url=$1; t=${2:-300}; end=$(( $(date +%s) + t )); while [ "$(date +%s)" -lt "$end" ]; do curl -fsS --max-time 2 -o /dev/null "$url" 2>/dev/null && return 0; sleep 1; done; echo "timeout waiting for $url" >&2; return 1; }
wait_ssh() { ip=$1; t=${2:-300}; end=$(( $(date +%s) + t )); while [ "$(date +%s)" -lt "$end" ]; do gssh "$ip" true 2>/dev/null && return 0; sleep 2; done; echo "timeout waiting for ssh $ip" >&2; return 1; }
