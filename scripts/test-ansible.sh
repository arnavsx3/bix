#!/usr/bin/env bash
# Runs the golden AMI playbook twice against a local Amazon Linux 2023
# container and fails if the second run changes anything. Free, no AWS.
#
# A container has no systemd, so tasks that start or enable services are
# skipped (see bix_in_container). Packer covers those on a real instance.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
name=bix-ansible-test
image=amazonlinux:2023

cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; }
trap cleanup EXIT
cleanup

docker run -d --name "$name" "$image" sleep infinity >/dev/null
# Ansible needs Python on the target; the AMI has it, the container image
# does not.
docker exec "$name" dnf -q -y install python3 sudo >/dev/null

cd "$root/ansible"
ansible-galaxy collection install -r requirements.yml >/dev/null

run() {
  ansible-playbook playbooks/golden-ami.yml -i "$name," -c community.docker.docker "$@"
}

echo "== first run"
run

echo "== second run (must change nothing)"
out=$(run) || { echo "$out"; exit 1; }
echo "$out" | tail -n 5
if ! echo "$out" | grep -Eq "$name +: ok=[0-9]+ +changed=0 "; then
  echo "$out" | grep -E "^(TASK|changed)" | grep -B1 "^changed" >&2
  echo "FAIL: second run changed something (tasks above)" >&2
  exit 1
fi

echo "== app imports in the container"
docker exec "$name" /opt/bix/venv/bin/python -c "import bix_app.main; print('ok')"
echo "== tools write-env needs at boot"
docker exec "$name" aws --version
docker exec "$name" curl --version | head -n 1
echo "PASS"
