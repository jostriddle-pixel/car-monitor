import hashlib
import logging
import time
from urllib.parse import quote, urlencode

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# Shared headers for AutoScout24 and Kleinanzeigen (no bot protection)
HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/124.0.0.0 Safari/537.36'
    ),
    'Accept-Language': 'de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
}

# Mobile.de uses Akamai Bot Manager which checks for a realistic header fingerprint
# AND requires the Akamai cookies that are set on the homepage before any search.
MOBILE_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/124.0.0.0 Safari/537.36'
    ),
    'Accept': (
        'text/html,application/xhtml+xml,application/xml;q=0.9,'
        'image/avif,image/webp,image/apng,*/*;q=0.8,'
        'application/signed-exchange;v=b3;q=0.7'
    ),
    'Accept-Language': 'de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7',
    'Accept-Encoding': 'gzip, deflate, br',
    'Connection': 'keep-alive',
    'Upgrade-Insecure-Requests': '1',
    'Cache-Control': 'max-age=0',
    'DNT': '1',
    'Sec-Fetch-Dest': 'document',
    'Sec-Fetch-Mode': 'navigate',
    'Sec-Fetch-Site': 'none',   # overridden to same-origin on the search request
    'Sec-Fetch-User': '?1',
    'sec-ch-ua': '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
    'sec-ch-ua-mobile': '?0',
    'sec-ch-ua-platform': '"Windows"',
}

# Site-specific code mappings
AS24_FUEL = {'petrol': 'B', 'diesel': 'D', 'electric': 'E', 'hybrid': 'H'}
AS24_GEAR = {'automatic': 'A', 'manual': 'M'}

MOBILE_FUEL = {
    'petrol': 'PETROL',
    'diesel': 'DIESEL',
    'electric': 'ELECTRIC',
    'hybrid': 'HYBRID_PETROL',
}
MOBILE_GEAR = {'automatic': 'AUTOMATIC_GEAR', 'manual': 'MANUAL_GEAR'}


def build_urls(config):
    """Return a dict of {site_name: url} for the three target sites."""
    brand = config.get('brand', '').strip().lower().replace(' ', '-')
    model = config.get('model', '').strip().lower().replace(' ', '-')
    year_from = config.get('year_from')
    year_to = config.get('year_to')
    max_price = config.get('max_price')
    max_km = config.get('max_km')
    fuel = (config.get('fuel') or '').lower()
    gearbox = (config.get('gearbox') or '').lower()

    # --- AutoScout24 ---
    as24_params = {}
    if year_from:
        as24_params['fregfrom'] = year_from
    if year_to:
        as24_params['fregto'] = year_to
    if max_price:
        as24_params['priceto'] = max_price
    if max_km:
        as24_params['kmto'] = max_km
    if fuel and fuel in AS24_FUEL:
        as24_params['fuel'] = AS24_FUEL[fuel]
    if gearbox and gearbox in AS24_GEAR:
        as24_params['gear'] = AS24_GEAR[gearbox]
    as24_params['sort'] = 'age'
    as24_params['desc'] = '1'

    path_parts = [p for p in [brand, model] if p]
    as24_path = '/lst/' + '/'.join(path_parts) if path_parts else '/lst'
    as24_url = f'https://www.autoscout24.de{as24_path}?{urlencode(as24_params)}'

    # --- Mobile.de ---
    mobile_params = {'isSearchRequest': 'true', 'dam': '0'}
    keyword = ' '.join(p.replace('-', ' ') for p in path_parts)
    if keyword:
        mobile_params['q'] = keyword
    if max_price:
        mobile_params['pmax'] = max_price
    if max_km:
        mobile_params['ml'] = f'{max_km}A'
    if year_from:
        mobile_params['fr'] = f'{year_from}/01'
    if year_to:
        mobile_params['to'] = f'{year_to}/12'
    if fuel and fuel in MOBILE_FUEL:
        mobile_params['ft'] = MOBILE_FUEL[fuel]
    if gearbox and gearbox in MOBILE_GEAR:
        mobile_params['tr'] = MOBILE_GEAR[gearbox]
    mobile_url = f'https://suchen.mobile.de/fahrzeuge/search.html?{urlencode(mobile_params)}'

    # --- Kleinanzeigen ---
    # Uses a path-based search format: /s-{filters}/{keyword}/k0c216
    # Filters are joined with '+' inside the s- segment; the keyword is a
    # separate path segment.  The query-param approach returns 400.
    kl_filters = []
    if max_price:
        kl_filters.append(f'preis::{max_price}')
    if year_from:
        kl_filters.append(f'autos.ez_von:{year_from}')
    if year_to:
        kl_filters.append(f'autos.ez_bis:{year_to}')

    kl_keyword_slug = keyword.replace(' ', '-').lower() if keyword else 'autos'

    if kl_filters:
        kl_url = (
            f'https://www.kleinanzeigen.de'
            f'/s-{"+".join(kl_filters)}/{kl_keyword_slug}/k0c216'
        )
    else:
        kl_url = f'https://www.kleinanzeigen.de/s-{kl_keyword_slug}/k0c216'

    return {
        'autoscout24': as24_url,
        'mobile': mobile_url,
        'kleinanzeigen': kl_url,
    }


def _listing_id(url: str) -> str:
    """Stable ID derived from the listing URL so duplicates across runs are detected."""
    return hashlib.md5(url.encode()).hexdigest()


def _scrape_autoscout24(url: str) -> list[dict]:
    listings = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, 'html.parser')

        for article in soup.select('article[data-guid]'):
            try:
                title_el = article.select_one('h2')
                price_el = article.select_one("[data-testid='price-label']")
                link_el = article.select_one('a[href]')
                if not (title_el and link_el):
                    continue
                href = link_el['href']
                if href.startswith('/'):
                    href = 'https://www.autoscout24.de' + href
                listings.append({
                    'title': title_el.get_text(strip=True),
                    'price': price_el.get_text(strip=True) if price_el else 'N/A',
                    'url': href,
                    'id': _listing_id(href),
                })
            except Exception as e:
                logger.warning('AutoScout24 article parse error: %s', e)
    except Exception as e:
        logger.error('AutoScout24 scrape error: %s', e)
    return listings


def _scrape_mobile(url: str) -> list[dict]:
    listings = []

    # Mobile.de's Akamai protection checks two things:
    # 1. A realistic header fingerprint (MOBILE_HEADERS)
    # 2. The Akamai cookies (_abck, bm_s, …) that are only issued on the
    #    homepage — the search endpoint returns 403 without them.
    session = requests.Session()
    session.headers.update(MOBILE_HEADERS)

    try:
        # Warm up on suchen.mobile.de (same origin as the search endpoint) so
        # the Akamai cookies are scoped to the right subdomain and the
        # subsequent request is genuinely same-origin.
        session.get('https://suchen.mobile.de/', timeout=15)
        time.sleep(1)  # brief pause so the warm-up looks human
    except Exception as e:
        logger.debug('Mobile.de warm-up failed (continuing): %s', e)

    try:
        resp = session.get(
            url,
            headers={
                'Referer': 'https://suchen.mobile.de/',
                'Sec-Fetch-Site': 'same-origin',  # accurate: both requests are suchen.mobile.de
            },
            timeout=15,
        )
        resp.raise_for_status()

        # Akamai serves a JS-challenge interstitial even on HTTP 200 when it
        # determines the TLS fingerprint is not a real browser.  Pure-HTTP
        # requests cannot solve this; a headless browser (e.g. Playwright) is
        # required for reliable Mobile.de scraping.
        if 'sec-if-cpt-container' in resp.text:
            logger.warning(
                'Mobile.de returned an Akamai JS challenge page — '
                'scraping requires a headless browser (e.g. Playwright). '
                'Skipping Mobile.de for this run.'
            )
            return listings

        soup = BeautifulSoup(resp.text, 'html.parser')

        for item in soup.select('.cBox-body--resultitem'):
            try:
                title_el = item.select_one('.h3')
                price_el = item.select_one('.mde-price-row')
                link_el = item.select_one('a[href]')
                if not (title_el and link_el):
                    continue
                href = link_el['href']
                if href.startswith('/'):
                    href = 'https://suchen.mobile.de' + href
                listings.append({
                    'title': title_el.get_text(strip=True),
                    'price': price_el.get_text(strip=True) if price_el else 'N/A',
                    'url': href,
                    'id': _listing_id(href),
                })
            except Exception as e:
                logger.warning('Mobile.de item parse error: %s', e)
    except Exception as e:
        logger.error('Mobile.de scrape error: %s', e)

    return listings


def _scrape_kleinanzeigen(url: str) -> list[dict]:
    listings = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, 'html.parser')

        for article in soup.select('article.aditem'):
            try:
                # .ellipsis is the <a> tag that holds both the title text and
                # the listing href — use it for both rather than a separate
                # link_el.  article.select_one('a[href]') would return the
                # image thumbnail link first, whose text node is the numeric
                # gallery counter ("19"), causing "invalid literal for int()"
                # if that text were ever passed to int().
                title_el = article.select_one('.ellipsis')
                price_el = article.select_one('.aditem-main--middle--price-shipping--price')
                if not title_el:
                    continue
                href = title_el.get('href', '')
                if href.startswith('/'):
                    href = 'https://www.kleinanzeigen.de' + href
                if not href:
                    continue
                listings.append({
                    'title': title_el.get_text(strip=True),
                    'price': price_el.get_text(strip=True) if price_el else 'N/A',
                    'url': href,
                    'id': _listing_id(href),
                })
            except Exception as e:
                logger.warning('Kleinanzeigen article parse error: %s', e)
    except Exception as e:
        logger.error('Kleinanzeigen scrape error: %s', e)
    return listings


_SCRAPERS = [
    ('autoscout24', _scrape_autoscout24),
    ('mobile', _scrape_mobile),
    ('kleinanzeigen', _scrape_kleinanzeigen),
]


def scrape_all(config: dict) -> list[dict]:
    """Scrape all three sites and return a combined list of listings."""
    urls = build_urls(config)
    all_listings = []

    for i, (name, fn) in enumerate(_SCRAPERS):
        url = urls[name]
        logger.info('Scraping %s: %s', name, url)
        all_listings.extend(fn(url))
        # Polite delay between sites; skip after the last one
        if i < len(_SCRAPERS) - 1:
            time.sleep(3)

    return all_listings
