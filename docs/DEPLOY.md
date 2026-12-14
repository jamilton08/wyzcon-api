# Putting the API on the server

For one small Ubuntu server with Docker and the Compose plugin installed, ports 22, 80 and 443
open, and a DNS record pointing the API's name (for example `api.wyzcon.com`) at it.

Everything here is run on the server as root, in order. These files have not been run in
Docker yet: the first `docker compose up` below is their first real run.

## 1. Let the server read the repo

The repo is private, so the server gets its own read-only key.

```bash
ssh-keygen -t ed25519 -f ~/.ssh/wyzcon_api_deploy -N "" -C "wyzcon-api server"
cat ~/.ssh/wyzcon_api_deploy.pub
```

Copy the line it prints. On GitHub open the repo, then Settings, Deploy keys, Add deploy key.
Paste it, name it "wyzcon-api server", leave "Allow write access" off.

```bash
GIT_SSH_COMMAND='ssh -i ~/.ssh/wyzcon_api_deploy -o IdentitiesOnly=yes' \
  git clone git@github.com:jamilton08/wyzcon-api.git /opt/wyzcon-api
cd /opt/wyzcon-api
git config core.sshCommand 'ssh -i ~/.ssh/wyzcon_api_deploy -o IdentitiesOnly=yes'
```

## 2. Settings and secrets

```bash
cd /opt/wyzcon-api
cp .env.example .env
sed -i "s|^SECRET_KEY=.*|SECRET_KEY=$(openssl rand -hex 32)|" .env
sed -i "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(openssl rand -hex 24)|" .env
sed -i "s|^SIGNUP_INVITE_CODE=.*|SIGNUP_INVITE_CODE=$(openssl rand -hex 6)|" .env
chmod 600 .env
nano .env
```

In the editor check three lines:

- `API_HOST` and `ALLOWED_HOSTS`: the API's name.
- `SITE_ORIGINS`: every address the site is served from, comma-separated, no trailing slash.
  Add `https://worlds.wyzcon.com` when that name exists.

The secrets stay on the server. Do not paste them anywhere. The invite code is the one thing
in this file you hand out: `grep SIGNUP_INVITE_CODE .env` shows it.

## 3. Start it

```bash
docker compose up -d --build
docker compose ps
docker compose logs web --tail 20
```

All four services should be "running" (the database and Redis "healthy"). The first start takes a few
minutes: it builds the app and Caddy fetches the HTTPS certificate. If the build stalls on a
2 GB server, check the swap file is on (`free -h`).

## 4. Check it

```bash
curl -s https://api.wyzcon.com/api/health/
```

Expect `{"ok": true}`. Then play a whole assignment against it. This makes two test teacher
accounts and deletes them at the end:

```bash
cd /opt/wyzcon-api
val() { grep -E "^$1=" .env | head -1 | cut -d= -f2-; }
origins="$(val SITE_ORIGINS)"
docker run --rm -v "$PWD/scripts:/s:ro" -e INVITE="$(val SIGNUP_INVITE_CODE)" -e ORIGIN="${origins%%,*}" \
  node:22-alpine node /s/e2e.mjs "https://$(val API_HOST)"
```

Every line should say PASS and the last line "All checks passed."

The same for a team assignment, over live websockets:

```bash
docker run --rm -v "$PWD/scripts:/s:ro" -e INVITE="$(val SIGNUP_INVITE_CODE)" -e ORIGIN="${origins%%,*}" \
  node:22-alpine node /s/e2e-teams.mjs "https://$(val API_HOST)"
```

## Email (password reset)

Password reset sends one email with a link. It needs a mail service that gives SMTP details
(a host, a port, a user name and a password or key), and the DNS records that service asks
for on the sending domain, so the mail is not treated as spam.

With Zoho Mail the port is 587, the user is the full mailbox address, and the password is an
app password made in Zoho's account security page. The host depends on the plan:
`smtp.zoho.com` on the free plan, `smtppro.zoho.com` on a paid one. The wrong one answers
"Access Restricted". `MAIL_FROM` has to be that mailbox or an address it may send as.

Put the details in `.env` on the server, never anywhere else:

```
EMAIL_HOST=...
EMAIL_PORT=587
EMAIL_HOST_USER=...
EMAIL_HOST_PASSWORD=...
MAIL_FROM=Wyzcon Worlds <no-reply@wyzcon.com>
```

then `docker compose up -d`. To check it, ask for a reset on the site's sign-in page with your
own account's email. `docker compose logs web --tail 30` shows an error if the service
refused the mail.

`SITE_URL` is where the link points. It defaults to the first address in `SITE_ORIGINS`; set
it when the site moves to its own name.

## Updating

```bash
cd /opt/wyzcon-api && git pull && docker compose up -d --build
```

Database changes are applied when the app starts.

## Backups

```bash
sh scripts/backup.sh
```

writes a compressed dump to `backups/` and keeps 14 days. To run it every night at 03:10 UTC,
and delete long-closed assignments once a week, run `crontab -e` and add:

```
10 3 * * *  cd /opt/wyzcon-api && sh scripts/backup.sh >> /var/log/wyzcon-backup.log 2>&1
40 3 * * 0  cd /opt/wyzcon-api && docker compose exec -T web python manage.py purge_closed >> /var/log/wyzcon-purge.log 2>&1
```

These copies sit on the same server, so they do not survive losing the server. Copying them
somewhere else is not set up yet. Vultr's automatic backups, if they are on, are a second copy
of the whole machine.

To restore a dump into an empty database:

```bash
gunzip -c backups/<file>.sql.gz | docker compose exec -T db psql -U wyzcon wyzcon
```

## Useful

```bash
docker compose logs -f web                       # start-up and errors (requests are not logged: a team token rides in the address)
docker compose exec web python manage.py shell   # a Python prompt inside the app
docker compose restart web
docker stats --no-stream                          # memory per container
```
