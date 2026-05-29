import os
import sqlite3
import uuid
from datetime import datetime
from threading import Lock

from dotenv import load_dotenv
from flask import Flask, redirect, render_template, request, url_for

load_dotenv()

app = Flask(__name__)

DB_PATH = os.path.join(os.path.dirname(__file__), 'car_monitor.db')
db_lock = Lock()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db_lock:
        conn = get_db()
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS searches (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                email             TEXT    NOT NULL,
                brand             TEXT,
                model             TEXT,
                fuel              TEXT,
                gearbox           TEXT,
                year_from         INTEGER,
                year_to           INTEGER,
                max_price         INTEGER,
                max_km            INTEGER,
                interval_hours    INTEGER NOT NULL DEFAULT 2,
                unsubscribe_token TEXT    NOT NULL UNIQUE,
                created_at        TEXT    NOT NULL
            );

            CREATE TABLE IF NOT EXISTS seen_listings (
                search_id  INTEGER NOT NULL,
                listing_id TEXT    NOT NULL,
                PRIMARY KEY (search_id, listing_id),
                FOREIGN KEY (search_id) REFERENCES searches(id) ON DELETE CASCADE
            );
        ''')
        conn.commit()
        conn.close()


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/subscribe', methods=['POST'])
def subscribe():
    from scheduler import add_search_job

    email = request.form.get('email', '').strip()
    if not email:
        return render_template('index.html', error='Email address is required.')

    token = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()

    config = {
        'email': email,
        'brand': request.form.get('brand', '').strip(),
        'model': request.form.get('model', '').strip(),
        'fuel': request.form.get('fuel', '').strip(),
        'gearbox': request.form.get('gearbox', '').strip(),
        'year_from': request.form.get('year_from') or None,
        'year_to': request.form.get('year_to') or None,
        'max_price': request.form.get('max_price') or None,
        'max_km': request.form.get('max_km') or None,
        'interval_hours': max(1, int(request.form.get('interval_hours') or 2)),
        'unsubscribe_token': token,
        'created_at': now,
    }

    with db_lock:
        conn = get_db()
        cur = conn.execute(
            '''INSERT INTO searches
               (email, brand, model, fuel, gearbox, year_from, year_to,
                max_price, max_km, interval_hours, unsubscribe_token, created_at)
               VALUES
               (:email, :brand, :model, :fuel, :gearbox, :year_from, :year_to,
                :max_price, :max_km, :interval_hours, :unsubscribe_token, :created_at)''',
            config,
        )
        config['id'] = cur.lastrowid
        conn.commit()
        conn.close()

    # Add to the running scheduler; first check fires immediately in a background thread
    add_search_job(config)

    unsubscribe_url = url_for('unsubscribe', token=token, _external=True)
    return render_template('index.html', success=True, unsubscribe_url=unsubscribe_url, email=email)


@app.route('/unsubscribe/<token>')
def unsubscribe(token):
    from scheduler import remove_search_job

    with db_lock:
        conn = get_db()
        row = conn.execute(
            'SELECT id FROM searches WHERE unsubscribe_token = ?', (token,)
        ).fetchone()
        if row:
            search_id = row['id']
            conn.execute('DELETE FROM searches WHERE id = ?', (search_id,))
            conn.commit()
            conn.close()
            remove_search_job(search_id)
            return render_template('index.html', unsubscribed=True)
        conn.close()

    return render_template('index.html', error='Invalid or already used unsubscribe link.')


# Initialise DB and start the scheduler when the module is loaded.
# This covers both `python app.py` and `gunicorn app:app`.
init_db()

from scheduler import start_scheduler  # noqa: E402 — must come after init_db
start_scheduler()

if __name__ == '__main__':
    # use_reloader=False prevents a second scheduler from spawning during dev
    app.run(debug=True, use_reloader=False)
