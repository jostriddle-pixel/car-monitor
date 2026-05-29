import logging
import os
import smtplib
import ssl
import threading
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from apscheduler.schedulers.background import BackgroundScheduler

logger = logging.getLogger(__name__)

# Single scheduler instance shared across the whole process
scheduler = BackgroundScheduler(daemon=True)
_started = False


# ---------------------------------------------------------------------------
# DB helpers (lazy-imported from app to avoid circular imports at module load)
# ---------------------------------------------------------------------------

def _get_all_configs() -> list[dict]:
    from app import db_lock, get_db
    with db_lock:
        conn = get_db()
        rows = conn.execute('SELECT * FROM searches').fetchall()
        conn.close()
    return [dict(r) for r in rows]


def _get_seen_ids(search_id: int) -> set[str]:
    from app import db_lock, get_db
    with db_lock:
        conn = get_db()
        rows = conn.execute(
            'SELECT listing_id FROM seen_listings WHERE search_id = ?', (search_id,)
        ).fetchall()
        conn.close()
    return {r['listing_id'] for r in rows}


def _save_seen_ids(search_id: int, listing_ids: list[str]) -> None:
    from app import db_lock, get_db
    with db_lock:
        conn = get_db()
        conn.executemany(
            'INSERT OR IGNORE INTO seen_listings (search_id, listing_id) VALUES (?, ?)',
            [(search_id, lid) for lid in listing_ids],
        )
        conn.commit()
        conn.close()


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------

def _send_email(to: str, subject: str, body_html: str, unsubscribe_url: str) -> None:
    gmail_user = os.environ.get('GMAIL_USER')
    gmail_pw = os.environ.get('GMAIL_APP_PW')

    if not gmail_user or not gmail_pw:
        logger.warning('GMAIL_USER / GMAIL_APP_PW not set — skipping email to %s', to)
        return

    msg = MIMEMultipart('alternative')
    msg['Subject'] = subject
    msg['From'] = gmail_user
    msg['To'] = to

    full_html = f'''<!DOCTYPE html>
<html><body style="font-family:sans-serif;color:#222;max-width:600px;margin:auto">
{body_html}
<hr style="margin-top:32px;border:none;border-top:1px solid #ddd">
<p style="font-size:12px;color:#888">
  Don't want these alerts?
  <a href="{unsubscribe_url}" style="color:#888">Unsubscribe</a>
</p>
</body></html>'''

    msg.attach(MIMEText(full_html, 'html'))

    try:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL('smtp.gmail.com', 465, context=ctx) as server:
            server.login(gmail_user, gmail_pw)
            server.sendmail(gmail_user, to, msg.as_string())
        logger.info('Email sent to %s', to)
    except Exception as e:
        logger.error('Failed to send email to %s: %s', to, e)


# ---------------------------------------------------------------------------
# Job logic
# ---------------------------------------------------------------------------

def _run_check(config: dict) -> None:
    """Fetch new listings for one search config, email the user, update seen list."""
    from scraper import scrape_all

    search_id = config['id']
    logger.info('Checking search_id=%s (%s)', search_id, config.get('email'))

    try:
        listings = scrape_all(config)
    except Exception as e:
        logger.error('scrape_all failed for search_id=%s: %s', search_id, e)
        return

    seen_ids = _get_seen_ids(search_id)
    new_listings = [l for l in listings if l['id'] not in seen_ids]

    if not new_listings:
        logger.info('No new listings for search_id=%s', search_id)
        return

    logger.info('%d new listing(s) for search_id=%s', len(new_listings), search_id)

    items_html = ''.join(
        f'<li style="margin-bottom:8px">'
        f'<a href="{l["url"]}" style="color:#2563eb;font-weight:600">{l["title"]}</a>'
        f' &mdash; <strong>{l["price"]}</strong></li>'
        for l in new_listings
    )
    car_name = ' '.join(
        filter(None, [config.get('brand'), config.get('model')])
    ) or 'your search'
    body = (
        f'<h2 style="color:#111">🚗 New listings for {car_name}</h2>'
        f'<ul style="padding-left:20px;line-height:1.6">{items_html}</ul>'
    )

    base_url = os.environ.get('BASE_URL', 'http://localhost:5000').rstrip('/')
    unsubscribe_url = f'{base_url}/unsubscribe/{config["unsubscribe_token"]}'
    subject = f'New car listings: {car_name}'

    _send_email(config['email'], subject, body, unsubscribe_url)
    _save_seen_ids(search_id, [l['id'] for l in new_listings])


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def add_search_job(config: dict) -> None:
    """Register a recurring job and trigger the first check immediately."""
    job_id = f'search_{config["id"]}'

    # Fire the first check right away in a daemon thread so the HTTP response
    # is not blocked while scraping.
    t = threading.Thread(target=_run_check, args=(config,), daemon=True)
    t.start()

    scheduler.add_job(
        _run_check,
        'interval',
        hours=max(1, config.get('interval_hours') or 2),
        args=[config],
        id=job_id,
        replace_existing=True,
    )
    logger.info('Scheduled job %s every %s h', job_id, config.get('interval_hours'))


def remove_search_job(search_id: int) -> None:
    """Remove a job when the user unsubscribes."""
    job_id = f'search_{search_id}'
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)
        logger.info('Removed job %s', job_id)


def start_scheduler() -> None:
    """Load persisted search configs and start the background scheduler.

    Called once at app startup; safe to call from gunicorn workers because
    APScheduler checks whether the scheduler is already running.
    """
    global _started
    if _started:
        return
    _started = True

    configs = _get_all_configs()
    for config in configs:
        job_id = f'search_{config["id"]}'
        scheduler.add_job(
            _run_check,
            'interval',
            hours=max(1, config.get('interval_hours') or 2),
            args=[config],
            id=job_id,
            replace_existing=True,
        )
        logger.info('Loaded existing job %s on startup', job_id)

    scheduler.start()
    logger.info('Scheduler started with %d job(s)', len(configs))
