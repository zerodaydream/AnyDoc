# Demo on one small server (4 vCPU, 8 GB)

The production stack plus `docker-compose.demo.yml`, which only changes resources: one job at a time, Postgres
sized for 8 GB, memory caps per service, and a 100 MB upload cap (Cloudflare's limit). Same images, code and schema
as production, so moving to a bigger server is a change of host, not of code. First set up the server and accounts
as in [first-deploy.md](first-deploy.md) steps 1–3, using `env/demo/.env` in place of `env/prod/.env`.

```bash
alias dc='docker compose -f docker-compose.prod.yml -f docker-compose.demo.yml --env-file env/demo/.env'
```

## 1. Settings
`env/demo/.env` (from `scripts/provision_env.py`) also needs the stack's own values:
```
PUBLIC_HOST=app.everydocai.com
IMAGE_TAG=<git rev-parse --short HEAD>
POSTGRES_PASSWORD=<openssl rand -hex 24>
```
The tunnel's public hostname is `app.everydocai.com` → `http://web:80`. In Supabase, the Site URL and Redirect URLs
are `https://app.everydocai.com`. The stack sets `APP_ENV=production`, so the startup safety checks run on the demo
too.

## 2. Swap (once per server)
A safety net so a peak slows the server instead of killing a job. It is not extra RAM: if swap is used often, the
server is too small.
```bash
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-everydoc.conf && sudo sysctl --system
```

## 3. Start
```bash
dc up -d --build    # first build ~20 min; services come back by themselves after a reboot
dc ps               # migrate: exited (0); the rest running, api healthy
```

## 4. Measure, then set the limits
The memory caps in `docker-compose.demo.yml` are first guesses. Replace them with measured peaks:
1. `scripts/ops/measure_stack.sh everydoc-demo` in one terminal.
2. Upload one file of each kind and ask a question about each: PDF, scanned PDF, DOCX, PPTX, XLSX, CSV, XML, an
   image, a HEIC photo, a recording (~10 min) and a video (under 100 MB).
3. Ctrl-C prints each container's peak memory and CPU, and the host's RAM and swap.
4. Set each `mem_limit` to its peak + 25%, then `dc up -d`.

Read the result: if `api` + `worker` + `clamav` + `postgres` peaks add up to more than about 7 GB, or swap was used
during normal use, 8 GB is not enough for the full product. Move to a 16 GB server; nothing else changes.

## Power: stop and start the VM
`uv run python scripts/ops/vm_power.py` opens a local page (127.0.0.1 only) with **Stop everything** and **Start**.
Stop is Oracle's SOFTSTOP: the OS shuts down cleanly, so the containers (`restart: unless-stopped`) come back on
Start. With the VM off, nothing calls Gemini, Groq, Tavily or Resend; files in R2 stay. It signs Oracle API calls with
`~/.oci/config` (no OCI CLI). Options: `--name` (instance display name, default `everydoc-demo`), `--profile`.

## Limits on this setup
- Files over 100 MB are refused (`MAX_VIDEO_MB=100`; the rest are 100 MB already). Larger files need direct-to-R2
  uploads.
- One document is processed at a time; others wait in the queue. A long video can keep the queue busy for a while.
- A service that goes over its cap is killed and restarted by Docker. Whether a job it was running is picked up again
  has not been tried: check the document's status, and use Retry on it if it failed. `dc logs worker` shows why.
