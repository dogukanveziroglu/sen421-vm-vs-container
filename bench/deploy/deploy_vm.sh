#!/bin/bash
# Build the VM golden image 9000 (Ubuntu 26.04 cloud image + runtime) and the VM target 9001 (linked clone).
set -euo pipefail
. "$(dirname "$0")/env.sh"
if ! pve "qm status 9000" >/dev/null 2>&1; then
  log "VM: create 9000"
  pve "qm create 9000 --name sen421-vm-tpl --pool sen421 --ostype l26 --machine q35 --cpu host --cores 2 --affinity $CPUSET \
    --memory 2048 --balloon 0 --allow-ksm 0 --scsihw virtio-scsi-single \
    --scsi0 local-lvm:0,import-from=$W/ubuntu-26.04-server-cloudimg-amd64.img,iothread=1,discard=on \
    --ide2 local-lvm:cloudinit --boot order=scsi0 --serial0 socket --vga serial0 \
    --net0 virtio=BC:24:11:53:00:00,bridge=vmbr0,firewall=0 --ipconfig0 ip=$VM_IP/24,gw=$GW --nameserver $GW \
    --ciuser bench --sshkeys /root/sen421_bench.pub --ciupgrade 0 && qm disk resize 9000 scsi0 8G"
fi
if ! pve "qm config 9000 | grep -q '^template: 1'"; then
  pve "qm start 9000" || true
  sudo ip neigh flush to "$VM_IP" || true
  wait_ssh "$VM_IP" 600; log "VM: ssh up"
  scp $GUEST_SSH_OPTS "$BUNDLE/sen421-runtime.tar.gz" "$BUNDLE/sen421-api.service" "$BUNDLE/install_app.sh" "bench@$VM_IP:/tmp/"
  gssh "$VM_IP" "sudo cloud-init status --wait >/dev/null 2>&1 || true; sudo sh /tmp/install_app.sh"
  wait_http "http://$VM_IP:8080/health" 120; log "VM: app answers on the golden image"
  gssh "$VM_IP" "sudo cloud-init clean --logs --seed; sudo truncate -s 0 /etc/machine-id; sudo rm -f /etc/ssh/ssh_host_* /tmp/sen421-runtime.tar.gz; sync; sudo systemctl poweroff" || true
  for i in $(seq 1 90); do pve "qm status 9000" | grep -q stopped && break; sleep 2; done
  pve "qm template 9000"; log "VM: 9000 is a template"
fi
if ! pve "qm status 9001" >/dev/null 2>&1; then
  pve "qm clone 9000 9001 --name sen421-vm --pool sen421 && qm set 9001 --net0 virtio=BC:24:11:53:00:01,bridge=vmbr0,firewall=0 --ipconfig0 ip=$VM_IP/24,gw=$GW"
fi
pve "qm start 9001" || true
sudo ip neigh flush to "$VM_IP" || true
wait_http "http://$VM_IP:8080/health" 600
curl -s "http://$VM_IP:8080/info"; echo
log "VM: done"
