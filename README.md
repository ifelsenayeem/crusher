# A1 Sales – PDF sales dashboard

Upload the daily sales PDFs from the WhatsApp "Sale daily report group" and see them as one dashboard.

It reads three kinds of PDF, recognised by what's inside them (file names don't matter):

| Report | What the app takes from it |
|---|---|
| Clerk's daily sales sheet ("DD-MM-YYYY DAY SALES") | customer, vehicle, product, transporter, destination, invoice, DC, time, shift |
| Weighbridge software report, daily ("WEIGHMENT REPORT FROM d TO d") | whether the ticket exists, tonnes, cash or credit, cash ₹, permit |
| Weighbridge software report, monthly (same, a whole month) | fills in tickets missing from the daily reports, without counting any twice |

Every ticket is matched across the two reports by its ticket (SR) number. Where they disagree, the ticket shows up
under **Needs checking**, and the value someone picks there is used from then on.

Every file is also checked against the totals printed in the report itself, so a ticket that wasn't read
shows up straight away.

## Screens

- **Dashboard**: tonnes, cash ₹, credit, internal movements, daily chart, by product, customer, transporter, shift, destination and vehicle.
- **Needs checking**: differences between the two reports, with *Use clerk*, *Use software* or a value you type.
- **Tickets**: search every ticket by number, customer, vehicle or invoice.
- **Days**: which reports are loaded for each day, and which are missing.
- **Upload**: drop PDFs or a whole WhatsApp export `.zip`. Uploading the same file twice does nothing. A new file for a day replaces that day.
- **Download Excel**: every ticket for the dates you picked, plus totals by customer, product and day.

Internal movements (boulders, "not assigned", test weighs under 1 t, cancelled trips) are shown separately and left out of sales.

---

## Installing on your server

You need a Linux server with Docker, and ideally a domain or sub-domain (e.g. `sales.yourcompany.in`) pointing at it.

```sh
# 1. Copy the folder to the server, e.g. /opt/a1sales, then:
cd /opt/a1sales

# 2. Settings: users and a secret key
cp .env.example .env
openssl rand -hex 32          # paste the result as SECRET_KEY in .env
nano .env                     # set APP_USERS=name:password,name2:password2

# 3. Folder for the database and PDFs (the app runs as user 1000)
mkdir -p data && sudo chown 1000:1000 data

# 4. Start it
docker compose up -d --build
docker compose logs -f        # should say "Uvicorn running on http://0.0.0.0:8000"
```

The app now listens on `127.0.0.1:8000`, on the server only. Put HTTPS in front of it so passwords aren't sent in the clear.
The simplest way is [Caddy](https://caddyserver.com/docs/install), which gets the certificate by itself:

```sh
sudo apt install caddy                          # see caddyserver.com for other systems
sudo cp Caddyfile.example /etc/caddy/Caddyfile  # change sales.yourcompany.in to your domain
sudo systemctl reload caddy
```

Then open `https://sales.yourcompany.in`, log in, go to **Upload** and drop in the WhatsApp export zip.

*No domain yet?* Try it through an SSH tunnel from your Mac: `ssh -L 8000:127.0.0.1:8000 you@server`, then open
<http://localhost:8000>. Set `COOKIE_SECURE=0` in `.env` while you do this, and back to `1` once HTTPS is set up.

### Backups

Everything lives in `data/` (the database `a1sales.db` and every uploaded PDF). Back it up daily:

```sh
crontab -e
15 2 * * * /opt/a1sales/backup.sh >> /opt/a1sales/backups/log.txt 2>&1
```

Backups go to `backups/` and are kept for 30 days. Copy them off the server now and then.

### Updating

Replace the `app/` folder (and `requirements.txt`) with the new version, then `docker compose up -d --build`. Data is kept.

### Users

Users are the `APP_USERS` list in `.env`. Edit it and run `docker compose up -d` to apply. Everyone can upload, check and view.
Each correction records who made it.

---

## How it works (for whoever maintains it)

```
app/parsers.py   reads the three PDF layouts (pdfplumber). Clerk sheet: the table. Software report: words placed by column position.
app/ingest.py    stores a file: skip exact duplicates, replace a day, monthly fills only gaps. Opens .zip files.
app/tickets.py   merges the two reports per ticket, finds differences, applies corrections, builds the dashboard numbers.
app/main.py      web API + login (FastAPI). Static screens in app/static (plain JS + Chart.js, no build step).
app/db.py        SQLite schema.
```

Checking a folder of PDFs without the web app:

```sh
python -m app.check_pdfs /path/to/folder
```

Things to know:

- The clerk's heading date is sometimes wrong (a 25 Nov sheet headed 26 Nov), so a sheet's day is taken from its trucks' times.
- Some clerk sheets print a grand total that doesn't match their own rows. The app keeps the rows and flags the sheet on **Days**.
- Tickets only in the monthly report have no date of their own. The app estimates it from the ticket number and says so.
- If the weighbridge software changes its printout, `_COLS` in `parsers.py` (column positions) may need adjusting. The printed-total check will show it.
