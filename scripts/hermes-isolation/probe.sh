#!/usr/bin/env bash
# Only run from a reviewed, disposable Linux staging directory.
set -euo pipefail
profile=drawer-hermes-probe-v3
if [[ $EUID == 0 || $(< /proc/sys/kernel/apparmor_restrict_unprivileged_userns) != 1 ]]; then
    echo "Expected an unprivileged operator and Ubuntu user namespace restrictions" >&2
    exit 1
fi
[[ $PWD =~ ^/[a-zA-Z0-9_./-]+$ && -f $profile && ! -L $profile ]]
mounts="$PWD:/opt/dh-qa-v3"
case ${1:-} in
    sandbox_probe.py|concurrent_check.py) ;;
    gateway_check.py)
        [[ ${2:-} =~ ^/[a-zA-Z0-9_./-]+$ && -S $2/api.sock && -f $2/jobs.json ]]
        mounts+=" $2:/tmp/qa-hub"
        ;;
    *) echo "Expected sandbox_probe.py, concurrent_check.py or gateway_check.py" >&2; exit 2 ;;
esac
[[ -f $1 && ! -L $1 ]]
sudo -n apparmor_parser -a -T "$profile"
trap 'sudo -n apparmor_parser -R "$profile"' EXIT
sudo -n systemd-run --quiet --wait --pipe --collect --unit="$profile" \
    -p DynamicUser=yes -p NoNewPrivileges=yes -p CapabilityBoundingSet= -p PrivateDevices=yes \
    -p PrivateNetwork=yes -p PrivateTmp=yes -p ProtectSystem=strict -p ProtectHome=yes \
    -p ProtectControlGroups=yes -p MemoryMax=820M -p CPUQuota=150% -p TasksMax=96 -p RuntimeMaxSec=150 \
    -p "BindReadOnlyPaths=$mounts" -p "AppArmorProfile=$profile" -p WorkingDirectory=/opt/dh-qa-v3 \
    -E PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B "$1"
