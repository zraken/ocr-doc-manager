#!/usr/bin/env bash
# Records the current host environment to results/metrics/environment-<stamp>.json
# so every processing run can be tied to the hardware and software it ran on.
set -euo pipefail

cd "$(dirname "$0")/.."
mkdir -p results/metrics

stamp=$(date -u +%Y%m%dT%H%M%SZ)
out="results/metrics/environment-${stamp}.json"

python3 - "$out" <<'PY'
import json, os, platform, shutil, subprocess, sys

def sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=15).stdout.strip()
    except Exception:
        return ""

def meminfo():
    info = {}
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                key, _, rest = line.partition(":")
                if key in {"MemTotal", "MemAvailable", "SwapTotal"}:
                    info[key] = rest.strip()
    except FileNotFoundError:
        pass
    return info

payload = {
    "hostname": platform.node(),
    "platform": platform.platform(),
    "machine": platform.machine(),
    "python": platform.python_version(),
    "cpu_count": os.cpu_count(),
    "cpu_model": sh("lscpu | grep -m1 'Model name' | cut -d: -f2-").strip(),
    "memory": meminfo(),
    "disk": {k: v for k, v in zip(("total", "used", "free"), shutil.disk_usage("/"))},
    "docker": {
        "engine": sh("docker --version"),
        "compose": sh("docker compose version --short"),
        "storage_driver": sh("docker info --format '{{.Driver}}'"),
        "cgroup": sh("docker info --format '{{.CgroupVersion}}'"),
    },
    "gpu": {
        "dri_devices": sorted(os.listdir("/dev/dri")) if os.path.isdir("/dev/dri") else [],
        "nvidia_smi": sh("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader"),
    },
}

with open(sys.argv[1], "w") as fh:
    json.dump(payload, fh, indent=2)
print(sys.argv[1])
PY

echo "Wrote $out"
