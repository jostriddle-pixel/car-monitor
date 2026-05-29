import hashlib
import logging
import time
from urllib.parse import quote, urlencode

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/124.0.0.0 Safari/537.36'
    ),
    'Accept-Language': 'de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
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
    kl_params: dict = {'categoryId': '216', 'adType': 'OFFER', 'action': 'find'}
    if keyword:
        kl_params['keywords'] = keyword
    if max_price:
        kl_params['maxPrice'] = max_price
    if year_from:
        kl_params['minRegistrationYear'] = year_from
    if year_to:
        kl_params['maxRegistrationYear'] = year_to
    kl_url = f'https://www.kleinanzeigen.de/s-anzeigen/autos/?{urlencode(kl_params)}'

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
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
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
                title_el = article.select_one('.ellipsis')
                price_el = article.select_one('strong.price-string')
                link_el = article.select_one('a[href]')
                if not (title_el and link_el):
                    continue
                href = link_el['href']
                if href.startswith('/'):
                    href = 'https://www.kleinanzeigen.de' + href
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
