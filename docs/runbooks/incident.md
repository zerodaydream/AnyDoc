# Incident checklist

Work down the list. Write down times and what you did as you go: it becomes the incident log.

## 1. What is broken?
```bash
dc ps                                            # anything restarting or unhealthy?
dc logs --since 15m api worker | grep -E '"level": "(ERROR|CRITICAL)"'
df -h /var/lib/docker && free -h                 # disk and memory
```
Check Sentry (`everydoc-server`, `everydoc-frontend`) for new error types, and the Cloudflare dashboard for tunnel
health.

## 2. Common causes
| Symptom | Likely cause | Action |
|---|---|---|
| Site unreachable, containers fine | Tunnel down | `dc logs cloudflared`; check the tunnel in Cloudflare; `dc restart cloudflared` |
| `api` restarting | Failed startup check, model check or database | `dc logs api` (`production_check_failed`, `llm_check`) |
| Uploads stuck "processing" | Worker down, or clamd still loading | `dc logs worker clamav`; jobs retry for up to ~13 min |
| Uploads refused with 413 | File over Cloudflare's 100 MB edge cap | Known limit ([first-deploy.md](first-deploy.md)) |
| Answers fail | Model provider outage or key | `dc logs api | grep llm`; switch `LLM_PROVIDER`, or wait |
| Disk full | Old images, or Postgres growth | `docker image prune`; [update-and-rollback.md](update-and-rollback.md) housekeeping |
| Out of memory, OOM kills | ClamAV reload plus heavy jobs | Lower `WORKER_CONCURRENCY`; `dmesg | grep -i oom` |
| No `backup_done` log for a day | Backup failing | `dc logs worker | grep backup`; run one by hand ([restore.md](restore.md)) |

## 3. Take the site offline (if needed)
`dc stop cloudflared` stops all traffic and keeps every container and all data. `dc start cloudflared` brings it
back.

## 4. Suspected breach or data exposure
1. Take the site offline (step 3).
2. Rotate every secret that may be exposed ([rotate-keys.md](rotate-keys.md)). If unsure, rotate them all.
3. Keep the evidence: `dc logs --no-color > incident-$(date +%F).log` (logs carry ids and counts, not document text).
4. Find the scope: which owners and which documents. `audit_log` holds owner-scoped actions.
5. The owner decides on user notice, and on any legal duty to report (time limits may apply under privacy law).

## 5. Afterwards
Write a short note: what happened, when, impact, cause, fix, and what will stop it happening again. Add a test or a
check for the cause where one fits.
