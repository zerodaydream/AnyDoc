# First deploy

From an empty server to a working site at `https://<PUBLIC_HOST>`. Allow about an hour, plus the first image build.

## 1. Accounts and keys (before the server)
- **Cloudflare R2**: create two private buckets, one for files (for example `everydoc-docs`) and one for backups (for
  example `everydoc-backups`). Create two API tokens with "Object Read & Write", each scoped to **one** bucket. Note
  the account id, and each token's access key id and secret access key.
- **Cloudflare Tunnel**: in Zero Trust, go to Networks > Tunnels and create a tunnel (type cloudflared). Copy its
  token. Add a public hostname: `<PUBLIC_HOST>` → service `HTTP`, URL `web:80`.
- **Supabase**: create the project. Under Authentication > URL Configuration, set Site URL to `https://<PUBLIC_HOST>`
  and add the same address to Redirect URLs. Turn on Google sign-in if it is used (D23). Copy the project URL, the
  anon key and the secret key.
- **Models**: a Gemini API key (and Groq, optional).
- **Optional**: a Sentry DSN for the server and one for the browser (D35), and a Resend key with the domain verified.

## 2. The server
Any Linux host with Docker Engine and the compose plugin. Tested shape: Oracle Cloud Ampere A1 (arm64, 4 OCPU,
24 GB) on Ubuntu. ClamAV needs about 1.2 GB of RAM for signatures. Speech and OCR models need several GB of disk.

```bash
# as an admin user
curl -fsSL https://get.docker.com | sh
sudo useradd -m -G docker deploy
sudo mkdir -p /opt/everydoc && sudo chown deploy /opt/everydoc
```

Inbound firewall: SSH only. The tunnel connects outwards, so no web port is opened, and the stack publishes none.

## 3. Code and settings
```bash
# as deploy
git clone <repo> /opt/everydoc && cd /opt/everydoc
git checkout <release commit>
cp env/prod/.env.example env/prod/.env && chmod 600 env/prod/.env
sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=$(git rev-parse --short HEAD)/" env/prod/.env
openssl rand -hex 24   # paste as POSTGRES_PASSWORD
openssl rand -hex 32   # paste as ADMIN_TOKEN, or leave it empty to turn /api/admin off
```
Fill in the rest of `env/prod/.env` from step 1. The backup bucket's token goes in `BACKUP_R2_ACCESS_KEY_ID` and
`BACKUP_R2_SECRET_ACCESS_KEY`.

## 4. Start
```bash
dc up -d --build      # first build: ~20 min on 4 cores; downloads ~2 GB
dc ps                 # migrate: exited (0); the rest running, api healthy
dc logs migrate       # if migrate failed: production_check_failed lines name each bad setting
```
The first upload of each kind downloads its models (embedding, moderation, speech ~520 MB, OCR). They stay in the
volumes after that.

## 5. Check
1. `https://<PUBLIC_HOST>` loads, and signing in works.
2. If sign-up is closed, invite yourself:
   `curl -X POST https://<PUBLIC_HOST>/api/admin/invites -H "X-Admin-Token: <ADMIN_TOKEN>" -H "Content-Type: application/json" -d '{"email":"you@example.com"}'`.
3. Upload a small PDF, ask a question, and open a citation.
4. Run a backup now, then list it:
   ```bash
   dc run --rm --no-deps worker python -m backend.backup run
   dc run --rm --no-deps worker python -m backend.backup list
   ```
5. Within the first week, do the restore drill in [restore.md](restore.md), so the backups have been proved.
6. If Sentry is set: `dc logs api | grep -i sentry` shows no errors, and a test event reaches the project.

## Known limits
- **Uploads over 100 MB.** Cloudflare's Free and Pro plans cap request bodies at 100 MB (413 above that). Tunnel
  traffic passes through the same proxy, so videos between 100 and 500 MB will very likely be refused at the edge
  until uploads are chunked or the plan changes. This has not been tried yet.
- R2 has no point-in-time copy of files. A database restored to yesterday may point at a file deleted since (account
  purge, retention). Such documents fail to open; nothing else breaks.
