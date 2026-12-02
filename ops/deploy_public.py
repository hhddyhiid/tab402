#!/usr/bin/env python3
"""Deploy the Tab402 merchant API + dashboard to the Hong Kong host and wire nginx.

    python3 ops/deploy_public.py --domain tab402.amerb.com

What it uploads: `server/`, `web/`, `lib/`, `agent/` and `requirements.txt` (no contracts build, no
secrets/ — the keys are written into a root-only env file on the host). What it configures: a venv,
a systemd unit, and an nginx server block that proxies the domain to 127.0.0.1:8402.

The demo token is generated once and saved to `secrets/public-demo.json` locally, so the same link
keeps working across redeploys.
"""

from __future__ import annotations

import argparse
import io
import os
import json
import secrets
import sys
import tarfile
from pathlib import Path

import paramiko

ROOT = Path(__file__).resolve().parent.parent
HOST = os.environ.get("TAB402_HOST", "206.187.213.242")  # the host you deploy to, overridable
USER = "root"
KEY = "/workspace/.ssh/vps_206_ed25519"
SECRETS = ROOT / "secrets"
LOCAL_STATE = SECRETS / "public-demo.json"
REMOTE_DIR = "/opt/tab402"


def connect() -> paramiko.SSHClient:
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=22, username=USER, pkey=paramiko.Ed25519Key.from_private_key_file(KEY),
              timeout=25, banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)
    return c


def run(c: paramiko.SSHClient, cmd: str, timeout: int = 300) -> str:
    stdin, stdout, stderr = c.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode(errors="replace")
    err = stderr.read().decode(errors="replace")
    rc = stdout.channel.recv_exit_status()
    if rc != 0:
        raise RuntimeError(f"remote command failed ({rc}): {cmd}\n{out[-2000:]}\n{err[-2000:]}")
    return out


def bundle() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for part in ("server", "web", "lib", "agent", "requirements.txt"):
            tar.add(ROOT / part, arcname=part, filter=_skip)
    return buf.getvalue()


def _skip(info: tarfile.TarInfo):
    if "__pycache__" in info.name or info.name.endswith(".pyc"):
        return None
    return info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain", default="tab402.amerb.com")
    ap.add_argument("--port", type=int, default=8402)
    args = ap.parse_args()

    state = json.loads((SECRETS / "testnet-state.json").read_text())
    keys = json.loads((SECRETS / "testnet-keys.json").read_text())
    deployer = None
    for line in (SECRETS / "deployer.txt").read_text().splitlines():
        if "Private key" in line:
            deployer = line.split(":", 1)[1].strip()

    if LOCAL_STATE.exists():
        local = json.loads(LOCAL_STATE.read_text())
    else:
        local = {}
    token = local.get("token") or secrets.token_urlsafe(18)
    local.update({"domain": args.domain, "port": args.port, "token": token,
                  "url": f"https://{args.domain}"})
    LOCAL_STATE.write_text(json.dumps(local, indent=2))
    LOCAL_STATE.chmod(0o600)

    env = "\n".join(f"{k}={v}" for k, v in {
        "RPC_URL": state["rpc"],
        "CHAIN_ID": str(state["chainId"]),
        "NETWORK_NAME": f"qday-aevum-{state['chainId']}",
        "TAB_ADDRESS": state["tab"],
        "FACTORY_ADDRESS": state.get("factory", ""),
        "DEPLOY_BLOCK": str(max(0, int(state.get("deployBlock", 0)) - 1)),
        "MERCHANT_KEY": keys["merchant"],
        "AGENT_A_KEY": keys["agentA"],
        "AGENT_A_SESSION": str(state["agentA"]["sessionId"]),
        "AGENT_B_KEY": keys["agentB"],
        "AGENT_B_SESSION": str(state["agentB"]["sessionId"]),
        "DEMO_MODE": "1",
        "DEMO_ADMIN_TOKEN": token,
        "DEMO_PUBLIC_BUY": "1",
        "OWNER_KEY": deployer or "",
        "HOST": "127.0.0.1",
        "PORT": str(args.port),
    }.items()) + "\n"

    # Only Cloudflare may reach the origin. The geo map keys on $realip_remote_addr (the actual
    # socket peer), so a visitor who forges CF-Connecting-IP still cannot get in; localhost is
    # allowed so the host's own health check works.
    cf_ranges = (
        "173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18 "
        "108.162.192.0/18 190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17 "
        "162.158.0.0/15 104.16.0.0/13 104.24.0.0/14 172.64.0.0/13 131.0.72.0/22 "
        "2400:cb00::/32 2606:4700::/32 2803:f800::/32 2405:b500::/32 2405:8100::/32 "
        "2a06:98c0::/29 2c0f:f248::/32"
    ).split()
    geo = "# Cloudflare-only origin: the map keys on the socket peer, not on a client header.\n"
    geo += "geo $realip_remote_addr $cf_peer {\n    default 0;\n   127.0.0.1 1;\n   ::1 1;\n"
    geo += "".join(f"   {r} 1;\n" for r in cf_ranges) + "}\n\n"
    realip = "".join(f"        set_real_ip_from {r};\n" for r in ["127.0.0.1"] + cf_ranges)

    nginx = geo + f"""# Tab402 live demo ({args.domain}) -> merchant API on 127.0.0.1:{args.port}
server {{
    listen 80;
    listen [::]:80;
    server_name {args.domain};

    if ($cf_peer = 0) {{ return 403; }}

    client_max_body_size 2m;
    proxy_read_timeout 120s;
    proxy_send_timeout 120s;

    # the example paid API (ops/deploy_shop.py): a separate process that prices /shop/... through
    # the merchant SDK. It keeps the URI, so the path a client signs is the public one.
    location /shop/ {{
        proxy_pass http://127.0.0.1:8403;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        real_ip_header CF-Connecting-IP;
        real_ip_recursive on;
{realip}        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";
    }}

    location / {{
        proxy_pass http://127.0.0.1:{args.port};
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        # CF-Connecting-IP is only read because the peer was verified as Cloudflare above
        real_ip_header CF-Connecting-IP;
        real_ip_recursive on;
{realip}        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";
    }}
}}
"""

    unit = f"""[Unit]
Description=Tab402 merchant API and dashboard
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory={REMOTE_DIR}
EnvironmentFile={REMOTE_DIR}/.env
ExecStart={REMOTE_DIR}/venv/bin/python3 server/app.py
Restart=always
RestartSec=3
User=tab402
Group=tab402

[Install]
WantedBy=multi-user.target
"""

    print("packing…")
    data = bundle()
    print(f"uploading {len(data) / 1024:.0f} KiB…")
    c = connect()
    try:
        run(c, f"mkdir -p {REMOTE_DIR}")
        sftp = c.open_sftp()
        with sftp.file("/tmp/tab402-dist.tar.gz", "wb") as fh:
            fh.write(data)
        with sftp.file(f"{REMOTE_DIR}/.env", "w") as fh:
            fh.write(env)
        with sftp.file("/etc/systemd/system/tab402.service", "w") as fh:
            fh.write(unit)
        with sftp.file(f"/etc/nginx/sites-available/tab402.conf", "w") as fh:
            fh.write(nginx)
        sftp.close()

        print("unpacking…")
        run(c, f"tar -xzf /tmp/tab402-dist.tar.gz -C {REMOTE_DIR} && chmod 600 {REMOTE_DIR}/.env")
        # the key-holding service runs as its own user, never as root
        run(c, "id -u tab402 >/dev/null 2>&1 || useradd --system --home /opt/tab402 --shell /usr/sbin/nologin tab402")
        run(c, f"chown -R tab402:tab402 {REMOTE_DIR}")
        print("python env…")
        run(c, f"test -d {REMOTE_DIR}/venv || python3 -m venv {REMOTE_DIR}/venv", timeout=180)
        run(c, f"{REMOTE_DIR}/venv/bin/pip install -q --upgrade pip", timeout=300)
        run(c, f"{REMOTE_DIR}/venv/bin/pip install -q -r {REMOTE_DIR}/requirements.txt", timeout=600)
        print("services…")
        run(c, "ln -sf /etc/nginx/sites-available/tab402.conf /etc/nginx/sites-enabled/tab402.conf")
        run(c, "nginx -t")
        run(c, "systemctl daemon-reload && systemctl enable --now tab402.service && systemctl restart tab402.service")
        run(c, "systemctl reload nginx")
        print("waiting for the service…")
        run(c, f"for i in $(seq 1 30); do curl -fsS http://127.0.0.1:{args.port}/healthz && break; sleep 1; done")
        out = run(c, f"curl -s http://127.0.0.1:{args.port}/healthz; echo; systemctl is-active tab402")
        print(out)
    finally:
        c.close()

    print(f"\nlive: https://{args.domain}  (demo token in secrets/public-demo.json)")
    print(f"local check: http://{HOST}:{args.port}/healthz via the host only")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
