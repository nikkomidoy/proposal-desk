# AWS setup (one time)

One EC2 server runs Docker Compose: Caddy (HTTPS), the app, a worker, a scheduler and Postgres. GitHub
Actions deploys every push to `main`. Expect roughly US$18 a month for the server, disk and IP address,
plus Claude usage.

It needs its own server: Caddy takes ports 80 and 443, so it cannot share one with another site
without changes.

## 1. Create the server

In the EC2 console, create a key pair (type ED25519) and download it. Then in CloudFormation: **Create
stack** → upload `deploy/cloudformation.yml` → pick the key pair → accept the IAM notice. Or:

```bash
aws cloudformation deploy --stack-name proposal-desk --region us-east-2 \
  --template-file deploy/cloudformation.yml --capabilities CAPABILITY_IAM \
  --parameter-overrides KeyName=YOUR_KEY_NAME
```

Note the `ServerIP` and `BackupBucket` outputs.

> Before updating this stack later, check the change set. If it says the server will be *replaced*
> (a newer Ubuntu image does that), the database disk goes with it.

## 2. Domain

Point an `A` record at `ServerIP`. Without a domain, use the IP with dashes plus `.sslip.io`, for
example `3-15-20-99.sslip.io`.

## 3. Configure the server

```bash
scp -i YOUR_KEY.pem deploy/.env.prod.example ubuntu@SERVER_IP:/srv/proposal-desk/deploy/.env.prod
```

```bash
ssh -i YOUR_KEY.pem ubuntu@SERVER_IP
```

On the server, fill in the file and protect it:

```bash
nano /srv/proposal-desk/deploy/.env.prod
```

```bash
chmod 600 /srv/proposal-desk/deploy/.env.prod
```

## 4. GitHub

Repository → Settings:

| Where | Name | Value |
|---|---|---|
| Environments | `production` | create it |
| Secrets → Actions | `SSH_HOST` | `ServerIP` |
| | `SSH_USER` | `ubuntu` |
| | `SSH_KEY` | contents of the key file |
| | `GHCR_TOKEN` | classic token with `read:packages` |
| Variables → Actions | `SITE_DOMAIN` | your domain |

Deploys are skipped until `SITE_DOMAIN` is set. Then run the **deploy** workflow, or push to `main`.

## 5. Create your login

On the server, after the first deploy:

```bash
cd /srv/proposal-desk && docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml exec web python manage.py createsuperuser
```

Use a strong password: this login can spend your Connects. Open your domain and press **Connect
Upwork**.

Upwork only sends sign-ins back to `localhost` addresses, not to hosted domains. So after you approve,
your browser shows a page it cannot reach. Copy that page's whole address and paste it into the app.
You only do this once, unless the sign-in expires or you revoke it.

## Backups

The database is copied to the backup bucket every night and kept for 14 copies. To restore the latest:

```bash
cd /srv/proposal-desk && docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml exec web python manage.py dbrestore
```

## Logs

```bash
cd /srv/proposal-desk && docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml logs --tail 100 web worker scheduler
```
