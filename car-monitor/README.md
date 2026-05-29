# Car Monitor

Watches AutoScout24, Mobile.de, and Kleinanzeigen for new car listings matching your criteria and emails you when something new appears.

## Quick start

```bash
git clone <repo-url>
cd car-monitor
pip install -r requirements.txt
cp .env.example .env   # then fill in your credentials
python app.py
```

Open http://localhost:5000, fill in the form, and click **Start monitoring**.

## Environment variables

| Variable      | Description                                      |
|---------------|--------------------------------------------------|
| `GMAIL_USER`  | The Gmail address alerts are sent *from*         |
| `GMAIL_APP_PW`| A Gmail App Password (see below)                 |
| `BASE_URL`    | Public root URL of your app (for unsubscribe links). Default: `http://localhost:5000` |

Create a `.env` file in the project root (never commit it):

```
GMAIL_USER=you@gmail.com
GMAIL_APP_PW=xxxx xxxx xxxx xxxx
BASE_URL=https://your-app.onrender.com
```

## Getting a Gmail App Password

Regular Gmail passwords do not work with SMTP. You need an *App Password*:

1. Go to your Google Account → **Security**.
2. Make sure **2-Step Verification** is turned on.
3. Search for **App passwords** (or visit https://myaccount.google.com/apppasswords).
4. Choose **Mail** / **Other (custom name)**, enter "Car Monitor", click **Generate**.
5. Copy the 16-character password (spaces don't matter) into `GMAIL_APP_PW`.

## Deploy to Render

1. Push the repo to GitHub.
2. In the Render dashboard → **New Web Service** → connect your repo.
3. Set the **Start command**: `gunicorn app:app`
4. Under **Environment**, add:
   - `GMAIL_USER`
   - `GMAIL_APP_PW`
   - `BASE_URL` (e.g. `https://car-monitor.onrender.com`)
5. Click **Deploy**.

The SQLite database is stored as `car_monitor.db` in the working directory. On Render's free tier this file lives on an ephemeral disk — for persistence, use a [Render Disk](https://render.com/docs/disks) or swap SQLite for a Postgres add-on.

## Project structure

```
car-monitor/
├── app.py          Flask routes, DB initialisation, startup
├── scraper.py      URL builders and per-site parsers
├── scheduler.py    APScheduler jobs, email dispatch
├── templates/
│   └── index.html  Single-page form UI
├── requirements.txt
├── .env.example
└── .gitignore
```
