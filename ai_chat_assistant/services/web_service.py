# -*- coding: utf-8 -*-
"""Safe web search, page fetching, and live weather helpers for the AI chat."""
import copy
import ipaddress
import json
import logging
import re
import socket
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

_logger = logging.getLogger(__name__)

USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/125.0 Safari/537.36'
)
REQUEST_TIMEOUT = (8, 20)
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_SEARCH_RESULTS = 10
MAX_REDIRECTS = 5
MAX_TOOL_OUTPUT_CHARS = 16000
JINA_READER_BASE = 'https://r.jina.ai/'
JINA_DDG_URL = 'https://r.jina.ai/http://html.duckduckgo.com/html/'
SEARCH_CACHE_TTL = 300
SEARCH_CACHE_MAX = 64
_SEARCH_CACHE = {}
_SEARCH_CACHE_LOCK = threading.Lock()

QUESTION_PREFIX_PATTERNS = (
    r'^(?:tolong\s+)?(?:cari(?:kan)?|search(?:\s+for)?|look\s*up|googling|browsing|cek(?:kan)?)\s+',
    r'^(?:siapa(?:kah)?|siapakah|who\s+is|who\s+are|who\'s)\s+',
    r'^(?:apa\s+itu|apakah|what\s+is|what\s+are|what\'s)\s+',
    r'^(?:jelaskan|terangkan|ceritakan|describe|explain|tell\s+me\s+about)\s+(?:tentang|mengenai)?\s*',
    r'^(?:profil|biodata|biografi|profile|bio)\s+(?:dari|tentang)?\s*',
    r'^(?:tentang|mengenai|about)\s+',
    r'^(?:bagaimana|gimana|how\s+to|how\s+do\s+i)\s+',
)
QUERY_STOPWORDS = {
    'yang', 'dan', 'di', 'ke', 'dari', 'untuk', 'pada', 'dengan', 'dalam',
    'adalah', 'itu', 'ini', 'atau', 'juga', 'akan', 'bisa', 'dapat',
    'siapa', 'siapakah', 'apa', 'apakah', 'jelaskan', 'ceritakan', 'tentang',
    'profil', 'biodata', 'biografi', 'the', 'and', 'for', 'with', 'from',
    'about', 'who', 'what', 'when', 'where', 'why', 'how', 'is', 'are', 'was',
    'were', 'tell', 'me', 'explain', 'search', 'find', 'tolong', 'cari',
    'carikan', 'cek', 'cekkan', 'dong', 'sih', 'ya',
}
PERSON_QUERY_RE = re.compile(
    r'\b(siapa(?:kah)?|profil|biodata|biografi|who\s+is|who\'s|tell\s+me\s+about)\b',
    re.IGNORECASE,
)
DDG_BLOCK_MARKERS = (
    'bots use duckduckgo too',
    'select all squares containing a duck',
    'anomaly/images/challenge',
)
NEWS_QUERY_RE = re.compile(
    r'\b(berita|news|terbaru|terkini|terupdate|update|headline|viral|'
    r'peristiwa|kejadian|politik|ekonomi|olahraga|hiburan|selebriti|'
    r'teknologi|saham|ihsg|kurs|gempa|banjir|pemilu|pilkada|'
    r'presiden|menteri|timnas|liga|bola|hari\s+ini|saat\s+ini)\b',
    re.IGNORECASE,
)

WEATHER_CODES = {
    0: 'Cerah',
    1: 'Cerah berawan',
    2: 'Berawan sebagian',
    3: 'Mendung',
    45: 'Kabut',
    48: 'Kabut beku',
    51: 'Gerimis ringan',
    53: 'Gerimis sedang',
    55: 'Gerimis lebat',
    56: 'Gerimis berbeku ringan',
    57: 'Gerimis berbeku lebat',
    61: 'Hujan ringan',
    63: 'Hujan sedang',
    65: 'Hujan lebat',
    66: 'Hujan berbeku ringan',
    67: 'Hujan berbeku lebat',
    71: 'Salju ringan',
    73: 'Salju sedang',
    75: 'Salju lebat',
    77: 'Butir salju',
    80: 'Hujan lokal ringan',
    81: 'Hujan lokal sedang',
    82: 'Hujan lokal lebat',
    85: 'Hujan salju ringan',
    86: 'Hujan salju lebat',
    95: 'Badai petir',
    96: 'Badai petir dengan hujan es ringan',
    99: 'Badai petir dengan hujan es lebat',
}


class WebServiceError(Exception):
    """User-friendly web/weather error."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class WebService:
    """Keyless web search, page fetching, and Open-Meteo weather lookup."""

    def __init__(self, env=None):
        self.env = env

    # ------------------------------------------------------------------
    # URL safety (SSRF protection)
    # ------------------------------------------------------------------
    @staticmethod
    def validate_url(url):
        if not isinstance(url, str) or not url.strip():
            raise WebServiceError('URL kosong atau tidak valid.')
        url = url.strip()
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ('http', 'https'):
            raise WebServiceError('Hanya URL http:// dan https:// yang diizinkan.')
        if not parsed.hostname:
            raise WebServiceError('URL tidak memiliki host yang valid.')
        if parsed.username or parsed.password:
            raise WebServiceError('URL dengan kredensial pengguna tidak diizinkan.')
        host = parsed.hostname.lower().rstrip('.')
        if (
            host == 'localhost'
            or host.endswith('.localhost')
            or host.endswith('.local')
            or host.endswith('.internal')
            or host.endswith('.home.arpa')
        ):
            raise WebServiceError('Akses ke host lokal/internal tidak diizinkan.')
        try:
            port = parsed.port or (443 if parsed.scheme == 'https' else 80)
            infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
        except socket.gaierror:
            raise WebServiceError(f'Host "{host}" tidak dapat ditemukan.')
        except ValueError:
            raise WebServiceError('Port pada URL tidak valid.')
        if not infos:
            raise WebServiceError(f'Host "{host}" tidak dapat ditemukan.')
        for info in infos:
            address = str(info[4][0]).split('%')[0]
            try:
                ip = ipaddress.ip_address(address)
            except ValueError:
                continue
            if not ip.is_global:
                raise WebServiceError(
                    'Akses ke alamat jaringan lokal/privat tidak diizinkan.'
                )
        return url

    @staticmethod
    def _request(url, max_bytes=MAX_RESPONSE_BYTES, max_redirects=MAX_REDIRECTS, headers=None):
        current = WebService.validate_url(url)
        request_headers = {
            'User-Agent': USER_AGENT,
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.7',
            'Accept-Language': 'id-ID,id;q=0.9,en-US;q=0.7,en;q=0.6',
        }
        if headers:
            request_headers.update(headers)
        for _ in range(max_redirects + 1):
            try:
                response = requests.get(
                    current,
                    headers=request_headers,
                    timeout=REQUEST_TIMEOUT,
                    stream=True,
                    allow_redirects=False,
                )
            except requests.exceptions.Timeout:
                raise WebServiceError('Koneksi ke halaman web timeout.')
            except requests.exceptions.SSLError:
                raise WebServiceError('Sertifikat SSL halaman web tidak valid.')
            except requests.exceptions.ConnectionError:
                raise WebServiceError('Tidak dapat terhubung ke halaman web.')
            except requests.exceptions.RequestException as exc:
                _logger.info('Web request failed for %s: %s', current, exc)
                raise WebServiceError(f'Gagal mengakses halaman web: {exc}')

            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get('Location')
                response.close()
                if not location:
                    raise WebServiceError('Halaman mengembalikan redirect tanpa tujuan.')
                current = WebService.validate_url(urllib.parse.urljoin(current, location))
                continue

            if response.status_code in (401, 403, 404, 429):
                status = response.status_code
                response.close()
                raise WebServiceError(
                    f'Halaman menolak akses (HTTP {status}). Situs mungkin memblokir akses otomatis.'
                )
            if response.status_code >= 400:
                status = response.status_code
                response.close()
                raise WebServiceError(f'Halaman mengembalikan error HTTP {status}.')

            content_length = response.headers.get('Content-Length')
            if content_length:
                try:
                    if int(content_length) > max_bytes:
                        response.close()
                        raise WebServiceError(
                            'Ukuran halaman terlalu besar untuk dibaca (maksimal 2 MB).'
                        )
                except (TypeError, ValueError):
                    pass

            chunks = []
            total = 0
            try:
                for chunk in response.iter_content(chunk_size=8192):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        response.close()
                        raise WebServiceError(
                            'Ukuran halaman terlalu besar untuk dibaca (maksimal 2 MB).'
                        )
                    chunks.append(chunk)
            except WebServiceError:
                raise
            except requests.exceptions.RequestException as exc:
                response.close()
                raise WebServiceError(f'Gagal membaca halaman web: {exc}')
            content_type = response.headers.get('Content-Type') or ''
            encoding = response.encoding
            final_url = response.url or current
            response.close()
            return final_url, content_type, b''.join(chunks), encoding, ''

        raise WebServiceError('Terlalu banyak redirect saat mengakses halaman.')

    # ------------------------------------------------------------------
    # Text helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _clean_text(text, limit=2000):
        if not text:
            return ''
        value = BeautifulSoup(str(text), 'html.parser').get_text(' ', strip=True)
        value = re.sub(r'\s+', ' ', value).strip()
        if limit and len(value) > limit:
            return value[:limit].rstrip() + '...'
        return value

    @staticmethod
    def _html_to_text(content, source_url=''):
        soup = BeautifulSoup(content, 'html.parser')
        title = ''
        if soup.title and soup.title.string:
            title = re.sub(r'\s+', ' ', soup.title.string).strip()
        for tag in soup([
            'script', 'style', 'noscript', 'svg', 'canvas', 'iframe',
            'form', 'button', 'input', 'select', 'textarea', 'dialog',
            'nav', 'footer', 'aside', 'template',
        ]):
            tag.decompose()
        root = soup.find('article') or soup.find('main') or soup.body or soup
        raw_text = root.get_text('\n', strip=True)
        is_linkedin = 'linkedin.com' in (source_url or '').lower()
        linkedin_noise = (
            'login untuk melihat', 'baru bergabung di linkedin', 'bergabung sekarang',
            'dengan mengklik lanjutkan', 'perjanjian pengguna', 'kebijakan privasi',
            'kebijakan cookie', 'tampilkan koneksi bersama', 'lihat profil lengkap',
            'sign in to view', 'join now', 'user agreement', 'privacy policy',
            'cookie policy', 'continue to sign in', 'new to linkedin',
        )
        lines = []
        seen = set()
        for line in raw_text.splitlines():
            clean = re.sub(r'\s+', ' ', line).strip()
            if not clean:
                continue
            if is_linkedin:
                low = clean.lower()
                if low in ('atau', 'or', '·') or any(noise in low for noise in linkedin_noise):
                    continue
                if len(clean) < 4:
                    continue
            if clean in seen:
                continue
            seen.add(clean)
            lines.append(clean)
        return title, '\n'.join(lines)

    @staticmethod
    def _decode_text(content, encoding='', apparent=''):
        encodings = []
        for enc in (encoding, apparent, 'utf-8', 'cp1252', 'latin-1'):
            if enc and enc.lower() not in [e.lower() for e in encodings]:
                encodings.append(enc)
        for enc in encodings:
            try:
                return content.decode(enc)
            except (LookupError, UnicodeDecodeError):
                continue
        return content.decode('utf-8', errors='replace')

    # ------------------------------------------------------------------
    # Query intelligence, relevance filtering, cache, and DDG markdown
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_query(query):
        raw = WebService._clean_text(query, 400)
        value = raw.strip().strip('"').strip("'")
        value = value.strip(',.?!:;')
        for _ in range(4):
            changed = False
            for pattern in QUESTION_PREFIX_PATTERNS:
                updated = re.sub(pattern, '', value, count=1, flags=re.IGNORECASE).strip()
                if updated and updated != value:
                    value = updated
                    changed = True
            if not changed:
                break
        value = re.sub(
            r'^\s*(?:dong|ya|sih|kah|deh)\b[\s,:-]*', '', value, flags=re.IGNORECASE
        ).strip()
        value = re.sub(r'\s+', ' ', value).strip()
        return value or raw

    @staticmethod
    def _query_tokens(query):
        tokens = []
        for token in re.findall(r'[a-zA-Z0-9]+', (query or '').lower()):
            if len(token) < 2 or token in QUERY_STOPWORDS:
                continue
            if token not in tokens:
                tokens.append(token)
        return tokens

    @staticmethod
    def _relevance_score(item, tokens):
        if not tokens:
            return 1
        title = (item.get('title') or '').lower()
        snippet = (item.get('snippet') or '').lower()
        url = (item.get('url') or '').lower()
        score = 0
        for token in tokens:
            if token in title:
                score += 3
            elif token in snippet:
                score += 1
            elif token in url:
                score += 2
        return score

    def _filter_relevant(self, items, query, limit):
        tokens = self._query_tokens(query)
        seen = set()
        scored = []
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            url = (item.get('url') or '').strip()
            key = url.lower().rstrip('/')
            if not url.startswith(('http://', 'https://')) or not key or key in seen:
                continue
            score = self._relevance_score(item, tokens)
            if tokens and score <= 0:
                continue
            seen.add(key)
            entry = dict(item)
            entry['_score'] = score
            entry['_order'] = index
            scored.append(entry)
        scored.sort(key=lambda entry: (-entry['_score'], entry['_order']))
        results = []
        for entry in scored[:limit]:
            entry.pop('_score', None)
            entry.pop('_order', None)
            results.append(entry)
        return results







    @staticmethod
    def _cache_get(key):
        with _SEARCH_CACHE_LOCK:
            item = _SEARCH_CACHE.get(key)
            if item and time.monotonic() - item['ts'] <= SEARCH_CACHE_TTL:
                return copy.deepcopy(item['value'])
            if item:
                _SEARCH_CACHE.pop(key, None)
        return None

    @staticmethod
    def _cache_set(key, value):
        with _SEARCH_CACHE_LOCK:
            if len(_SEARCH_CACHE) >= SEARCH_CACHE_MAX:
                oldest = min(_SEARCH_CACHE, key=lambda k: _SEARCH_CACHE[k]['ts'])
                _SEARCH_CACHE.pop(oldest, None)
            _SEARCH_CACHE[key] = {'ts': time.monotonic(), 'value': copy.deepcopy(value)}

    # ------------------------------------------------------------------
    # Search providers
    # ------------------------------------------------------------------
    @staticmethod
    def _decode_ddg_url(url):
        value = (url or '').strip()
        parsed = urllib.parse.urlparse(value)
        host = (parsed.hostname or '').lower()
        if host.endswith('duckduckgo.com') and parsed.path.startswith('/l/'):
            params = urllib.parse.parse_qs(parsed.query)
            targets = params.get('uddg') or []
            if targets:
                target = targets[0].strip()
                if target.startswith(('http://', 'https://')):
                    return target
            return ''
        if parsed.scheme in ('http', 'https') and parsed.hostname:
            return value
        return ''

    @staticmethod
    def _strip_markdown(value):
        value = re.sub(r'!\[[^\]]*\]\([^)]*\)', ' ', value or '')
        value = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', value)
        value = value.replace('**', '').replace('__', '')
        return re.sub(r'\s+', ' ', value).strip()

    def _parse_ddg_markdown(self, content, max_results):
        results = []
        blocks = []
        current = None
        for raw_line in (content or '').splitlines():
            line = raw_line.strip()
            match = re.match(r'^##\s*\[(.+?)\]\(([^)\s]+)\)\s*$', line)
            if match:
                if current:
                    blocks.append(current)
                current = {'title': match.group(1), 'url': match.group(2), 'lines': []}
            elif current is not None:
                current['lines'].append(line)
        if current:
            blocks.append(current)
        for block in blocks:
            title = self._clean_text(block['title'].replace('**', ''), 240)
            url = self._decode_ddg_url(block['url'])
            if not title or not url:
                continue
            snippets = []
            for line in block['lines']:
                if not line or line.startswith('[!['):
                    continue
                cleaned = self._strip_markdown(line)
                if len(cleaned) < 25:
                    continue
                low = cleaned.lower()
                if low == url.lower() or low == block['url'].lower():
                    continue
                if re.fullmatch(r'[a-z0-9.-]+\.[a-z]{2,}(?:/[^\s]*)?', low):
                    continue
                if cleaned not in snippets:
                    snippets.append(cleaned)
            snippet = max(snippets, key=len)[:600] if snippets else ''
            results.append({
                'title': title,
                'url': url,
                'snippet': snippet,
                'source': 'DuckDuckGo',
            })
            if len(results) >= max_results:
                break
        return results

    def _search_bing_rss(self, query, max_results):
        response = requests.get(
            'https://www.bing.com/search',
            params={
                'q': query,
                'format': 'rss',
                'setlang': 'id-ID',
                'cc': 'ID',
                'count': max_results,
            },
            headers={'User-Agent': USER_AGENT, 'Accept-Language': 'id-ID,id;q=0.9,en;q=0.8'},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code != 200:
            raise WebServiceError(f'Bing search mengembalikan HTTP {response.status_code}.')
        try:
            root = ET.fromstring(response.content)
        except ET.ParseError:
            raise WebServiceError('Respons pencarian Bing tidak dapat dibaca.')
        results = []
        for item in root.findall('.//item'):
            title = self._clean_text(item.findtext('title') or '', 220)
            link = (item.findtext('link') or '').strip()
            snippet = self._clean_text(item.findtext('description') or '', 500)
            if title and link.startswith(('http://', 'https://')):
                results.append({
                    'title': title,
                    'url': link,
                    'snippet': snippet,
                    'source': 'Bing',
                })
            if len(results) >= max_results:
                break
        return results

    def _search_google_news(self, query, max_results):
        response = requests.get(
            'https://news.google.com/rss/search',
            params={'q': query, 'hl': 'id', 'gl': 'ID', 'ceid': 'ID:id'},
            headers={'User-Agent': USER_AGENT, 'Accept-Language': 'id-ID,id;q=0.9,en;q=0.8'},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code != 200:
            raise WebServiceError(f'Google News mengembalikan HTTP {response.status_code}.')
        try:
            root = ET.fromstring(response.content)
        except ET.ParseError:
            raise WebServiceError('Respons Google News tidak dapat dibaca.')
        results = []
        for item in root.findall('.//item'):
            title = self._clean_text(item.findtext('title') or '', 260)
            link = (item.findtext('link') or '').strip()
            source_node = item.find('{*}source')
            source_name = self._clean_text(source_node.text if source_node is not None else '', 80)
            published = (item.findtext('pubDate') or '').strip()[:120]
            description = self._clean_text(item.findtext('description') or '', 300)
            if title and link.startswith(('http://', 'https://')):
                results.append({
                    'title': title,
                    'url': link,
                    'snippet': description,
                    'source': source_name or 'Google News',
                    'published': published,
                })
            if len(results) >= max_results:
                break
        return results

    def _search_duckduckgo_instant(self, query, max_results):
        try:
            response = requests.get(
                'https://api.duckduckgo.com/',
                params={
                    'q': query,
                    'format': 'json',
                    'no_html': 1,
                    'skip_disambig': 1,
                },
                headers={'User-Agent': USER_AGENT},
                timeout=REQUEST_TIMEOUT,
            )
        except requests.exceptions.RequestException as exc:
            raise WebServiceError(f'Pencarian DuckDuckGo gagal: {exc}')
        if response.status_code != 200:
            raise WebServiceError(f'DuckDuckGo mengembalikan HTTP {response.status_code}.')
        try:
            data = response.json()
        except ValueError:
            raise WebServiceError('Respons DuckDuckGo tidak valid.')
        results = []
        abstract = self._clean_text(data.get('AbstractText') or '', 600)
        abstract_url = data.get('AbstractURL') or ''
        heading = self._clean_text(data.get('Heading') or query, 200)
        if abstract and abstract_url.startswith(('http://', 'https://')):
            results.append({
                'title': heading,
                'url': abstract_url,
                'snippet': abstract,
                'source': 'DuckDuckGo',
            })
        topics = list(data.get('RelatedTopics') or [])
        flat_topics = []
        for topic in topics:
            if isinstance(topic, dict) and topic.get('Topics'):
                flat_topics.extend(topic.get('Topics') or [])
            else:
                flat_topics.append(topic)
        for topic in flat_topics:
            if len(results) >= max_results:
                break
            if not isinstance(topic, dict):
                continue
            text = self._clean_text(topic.get('Text') or '', 400)
            url = topic.get('FirstURL') or ''
            if text and url.startswith(('http://', 'https://')):
                title = text.split(' - ')[0][:200]
                results.append({
                    'title': title,
                    'url': url,
                    'snippet': text,
                    'source': 'DuckDuckGo',
                })
        return results[:max_results]

    def _search_jina_duckduckgo(self, query, max_results):
        url = JINA_DDG_URL + '?q=' + urllib.parse.quote_plus(query)
        try:
            response = requests.get(
                url,
                headers={'User-Agent': USER_AGENT, 'Accept': 'text/plain'},
                timeout=(10, 35),
            )
        except requests.exceptions.RequestException as exc:
            raise WebServiceError(f'Pencarian web gagal: {exc}')
        if response.status_code != 200:
            raise WebServiceError(
                f'Pencarian DuckDuckGo mengembalikan HTTP {response.status_code}.'
            )
        content = response.text or ''
        lowered = content.lower()
        if any(marker in lowered for marker in DDG_BLOCK_MARKERS):
            raise WebServiceError('DuckDuckGo sedang membatasi akses otomatis (captcha).')
        results = self._parse_ddg_markdown(content, max_results)
        if not results:
            raise WebServiceError('DuckDuckGo tidak mengembalikan hasil pencarian.')
        return results

    @staticmethod
    def _query_variants(raw_query, normalized_query):
        variants = [normalized_query]
        words = normalized_query.split()
        looks_like_name = 1 < len(words) <= 4 and all(
            re.fullmatch(r"[A-Z][A-Za-z.'-]*", word) for word in words
        )
        low = normalized_query.lower()
        if any(word in low for word in ('linkedin', 'github', 'instagram', 'facebook')):
            return variants
        if PERSON_QUERY_RE.search(raw_query) or looks_like_name:
            variants.append(normalized_query + ' LinkedIn')
        return variants

    def search(self, query, max_results=6):
        raw_query = self._clean_text(query, 400)
        if not raw_query:
            raise WebServiceError('Kata kunci pencarian kosong.')
        try:
            max_results = int(max_results or 6)
        except (TypeError, ValueError):
            max_results = 6
        max_results = max(1, min(max_results, MAX_SEARCH_RESULTS))
        normalized = self._normalize_query(raw_query)
        cache_key = normalized.lower() + '|' + str(max_results)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        is_news = bool(NEWS_QUERY_RE.search(raw_query))
        errors = []
        all_results = []
        seen = set()
        variants = self._query_variants(raw_query, normalized)

        def add_items(items, query_for_filter):
            filtered = self._filter_relevant(items, query_for_filter, max_results)
            for item in filtered:
                key = (item.get('url') or '').strip().lower().rstrip('/')
                if not key or key in seen:
                    continue
                seen.add(key)
                all_results.append(item)
                if len(all_results) >= max_results:
                    break

        primary_results = []
        try:
            primary_results = self._search_jina_duckduckgo(variants[0], max_results * 2)
        except Exception as exc:
            _logger.info('DuckDuckGo markdown search failed for "%s": %s', raw_query, exc)
            errors.append(str(exc))
        add_items(primary_results, variants[0])

        if len(all_results) < 3 and len(variants) > 1:
            try:
                extra = self._search_jina_duckduckgo(variants[1], max_results)
                add_items(extra, variants[0])
            except Exception as exc:
                _logger.info('Profile search failed for "%s": %s', raw_query, exc)
                errors.append(str(exc))

        if (is_news or len(all_results) < 3) and len(all_results) < max_results:
            try:
                news_results = self._search_google_news(variants[0], max_results)
                add_items(news_results, variants[0])
            except Exception as exc:
                _logger.info('Google News search failed for "%s": %s', raw_query, exc)
                errors.append(str(exc))

        if len(all_results) < 2:
            try:
                bing_results = self._search_bing_rss(variants[0], max_results)
                add_items(bing_results, variants[0])
            except Exception as exc:
                _logger.info('Bing search failed for "%s": %s', raw_query, exc)
                errors.append(str(exc))

        if len(all_results) < max_results:
            try:
                instant_results = self._search_duckduckgo_instant(variants[0], max_results)
                add_items(instant_results, variants[0])
            except Exception as exc:
                _logger.info('DuckDuckGo instant failed for "%s": %s', raw_query, exc)
                errors.append(str(exc))

        result = {
            'ok': bool(all_results),
            'query': raw_query,
            'results': all_results[:max_results],
        }
        if normalized.lower() != raw_query.lower():
            result['normalized_query'] = normalized
        if not all_results:
            result['error'] = 'Tidak ada hasil pencarian yang relevan ditemukan.'
            if errors:
                result['details'] = errors[:3]
        else:
            self._cache_set(cache_key, result)
        return result

    # ------------------------------------------------------------------
    # Page fetching
    # ------------------------------------------------------------------
    def _fetch_via_jina(self, url, max_chars):
        reader_url = JINA_READER_BASE + url
        final_url, content_type, raw, encoding, apparent = self._request(reader_url)
        text = self._decode_text(raw, encoding, apparent).strip()
        if not text or len(text) < 80:
            raise WebServiceError('Halaman tidak memiliki teks yang dapat dibaca.')
        title = ''
        match = re.match(r'^Title:\s*(.+)$', text, flags=re.IGNORECASE | re.MULTILINE)
        if match:
            title = self._clean_text(match.group(1), 220)
        else:
            heading = re.search(r'^#\s+(.+)$', text, flags=re.MULTILINE)
            if heading:
                title = self._clean_text(heading.group(1).replace('**', ''), 220)
        if not title:
            title = urllib.parse.urlparse(final_url).hostname or 'Halaman web'
        truncated = len(text) > max_chars
        return {
            'ok': True,
            'url': url,
            'final_url': final_url,
            'title': title,
            'content_type': 'text/markdown',
            'content': text[:max_chars],
            'truncated': truncated,
            'source': 'Jina Reader',
        }

    def fetch_url(self, url, max_chars=8000):
        try:
            max_chars = int(max_chars or 8000)
        except (TypeError, ValueError):
            max_chars = 8000
        max_chars = max(500, min(max_chars, 20000))
        safe_url = self.validate_url(url)
        try:
            final_url, content_type, raw, encoding, apparent = self._request(safe_url)
        except WebServiceError:
            try:
                return self._fetch_via_jina(safe_url, max_chars)
            except Exception as jina_exc:
                _logger.info('Jina fallback failed for %s: %s', safe_url, jina_exc)
                raise
        ctype = (content_type or '').lower().split(';')[0].strip()
        path = urllib.parse.urlparse(final_url).path
        filename = urllib.parse.unquote(path.rsplit('/', 1)[-1]) or 'halaman'
        is_html = 'html' in ctype or 'xhtml' in ctype or (
            not ctype and not path.lower().endswith((
                '.pdf', '.docx', '.doc', '.xlsx', '.xls', '.pptx', '.ppt',
                '.csv', '.txt', '.json', '.xml', '.md',
            ))
        )
        if is_html:
            title, text = self._html_to_text(raw, source_url=final_url)
            if len(text) < 350:
                try:
                    return self._fetch_via_jina(final_url, max_chars)
                except Exception as jina_exc:
                    _logger.info('Jina fallback failed for %s: %s', final_url, jina_exc)
            if not text:
                raise WebServiceError('Halaman tidak memiliki teks yang dapat dibaca.')
            truncated = len(text) > max_chars
            return {
                'ok': True,
                'url': final_url,
                'title': title,
                'content_type': ctype or 'text/html',
                'content': text[:max_chars],
                'truncated': truncated,
                'source': 'Halaman web',
            }
        if ctype.startswith('text/') or ctype in (
            'application/json', 'application/xml', 'application/rss+xml',
            'application/atom+xml', 'application/javascript',
        ):
            text = self._decode_text(raw, encoding, apparent).strip()
            if len(text) > max_chars:
                text = text[:max_chars].rstrip() + '\n... [konten dipotong]'
            return {
                'ok': True,
                'url': final_url,
                'title': filename,
                'content_type': ctype or 'text/plain',
                'content': text,
                'truncated': len(text) > max_chars,
                'source': 'Halaman web',
            }
        # Documents (PDF/docx/xlsx/pptx/archive/etc.) are parsed using file_service.
        try:
            from . import file_service
            extraction = file_service.extract_content(raw, filename, ctype or None)
        except Exception as exc:
            raise WebServiceError(
                f'Konten bertipe {ctype or "biner"} tidak dapat diekstrak sebagai teks: {exc}'
            )
        text = (extraction.get('text') or '').strip()
        if not text:
            ctype_label = ctype or 'biner'
            raise WebServiceError(
                f'Halaman mengembalikan konten {ctype_label} yang tidak dapat dibaca sebagai teks.'
            )
        truncated = len(text) > max_chars
        info = extraction.get('info') or ''
        return {
            'ok': True,
            'url': final_url,
            'title': filename,
            'content_type': ctype or '',
            'content': text[:max_chars],
            'info': info,
            'truncated': truncated,
            'source': 'Dokumen web',
        }

    # ------------------------------------------------------------------
    # Weather (Open-Meteo, no API key required)
    # ------------------------------------------------------------------
    def get_weather(self, location, days=3):
        location = self._clean_text(location or '', 160)
        if not location:
            raise WebServiceError('Nama lokasi kosong.')
        try:
            days = int(days or 3)
        except (TypeError, ValueError):
            days = 3
        days = max(1, min(days, 7))
        geo_url = 'https://geocoding-api.open-meteo.com/v1/search'
        try:
            geo_resp = requests.get(
                geo_url,
                params={'name': location, 'count': 1, 'language': 'id', 'format': 'json'},
                headers={'User-Agent': USER_AGENT},
                timeout=REQUEST_TIMEOUT,
            )
        except requests.exceptions.RequestException as exc:
            raise WebServiceError(f'Layanan cuaca tidak dapat dihubungi: {exc}')
        if geo_resp.status_code != 200:
            raise WebServiceError(f'Layanan lokasi cuaca mengembalikan HTTP {geo_resp.status_code}.')
        try:
            geo_data = geo_resp.json()
        except ValueError:
            raise WebServiceError('Respons lokasi cuaca tidak valid.')
        places = geo_data.get('results') or []
        if not places:
            raise WebServiceError(
                f'Lokasi "{location}" tidak ditemukan. Coba gunakan nama kota yang lebih spesifik.'
            )
        place = places[0]
        latitude = place.get('latitude')
        longitude = place.get('longitude')
        if latitude is None or longitude is None:
            raise WebServiceError('Koordinat lokasi cuaca tidak tersedia.')
        forecast_url = 'https://api.open-meteo.com/v1/forecast'
        try:
            forecast_resp = requests.get(
                forecast_url,
                params={
                    'latitude': latitude,
                    'longitude': longitude,
                    'current': (
                        'temperature_2m,relative_humidity_2m,apparent_temperature,'
                        'precipitation,weather_code,cloud_cover,wind_speed_10m'
                    ),
                    'daily': (
                        'weather_code,temperature_2m_max,temperature_2m_min,'
                        'precipitation_probability_max,sunrise,sunset'
                    ),
                    'timezone': 'auto',
                    'forecast_days': days,
                },
                headers={'User-Agent': USER_AGENT},
                timeout=REQUEST_TIMEOUT,
            )
        except requests.exceptions.RequestException as exc:
            raise WebServiceError(f'Data prakiraan cuaca tidak dapat diambil: {exc}')
        if forecast_resp.status_code != 200:
            raise WebServiceError(f'Layanan cuaca mengembalikan HTTP {forecast_resp.status_code}.')
        try:
            forecast_data = forecast_resp.json()
        except ValueError:
            raise WebServiceError('Respons prakiraan cuaca tidak valid.')
        current = forecast_data.get('current') or {}
        daily = forecast_data.get('daily') or {}
        daily_items = []
        times = daily.get('time') or []
        for idx, date_value in enumerate(times):
            code = (daily.get('weather_code') or [None] * len(times))[idx]
            def _at(key):
                values = daily.get(key) or []
                return values[idx] if idx < len(values) else None
            daily_items.append({
                'date': date_value,
                'weather': WEATHER_CODES.get(code, f'Kode cuaca {code}'),
                'temp_max_c': _at('temperature_2m_max'),
                'temp_min_c': _at('temperature_2m_min'),
                'precipitation_probability_percent': _at('precipitation_probability_max'),
                'sunrise': _at('sunrise'),
                'sunset': _at('sunset'),
            })
        current_code = current.get('weather_code')
        location_info = {
            'name': place.get('name') or location,
            'admin1': place.get('admin1') or '',
            'country': place.get('country') or '',
            'latitude': latitude,
            'longitude': longitude,
            'timezone': forecast_data.get('timezone') or place.get('timezone') or '',
        }
        current_info = {
            'time': current.get('time') or '',
            'temperature_c': current.get('temperature_2m'),
            'feels_like_c': current.get('apparent_temperature'),
            'humidity_percent': current.get('relative_humidity_2m'),
            'precipitation_mm': current.get('precipitation'),
            'weather': WEATHER_CODES.get(current_code, f'Kode cuaca {current_code}'),
            'cloud_cover_percent': current.get('cloud_cover'),
            'wind_kmh': current.get('wind_speed_10m'),
        }
        return {
            'ok': True,
            'location': location_info,
            'current': current_info,
            'daily': daily_items,
            'source': 'Open-Meteo (open-meteo.com)',
        }

    # ------------------------------------------------------------------
    # Tool dispatch
    # ------------------------------------------------------------------
    def execute_tool(self, name, arguments, max_results=6, max_chars=8000):
        if isinstance(arguments, str):
            raw_args = arguments.strip()
            if raw_args:
                try:
                    args = json.loads(raw_args)
                except (TypeError, ValueError):
                    return {'ok': False, 'error': 'Argumen tool bukan JSON yang valid.'}
            else:
                args = {}
        elif isinstance(arguments, dict):
            args = arguments
        else:
            args = {}
        if not isinstance(args, dict):
            return {'ok': False, 'error': 'Format argumen tool tidak valid.'}
        try:
            if name == 'web_search':
                query = args.get('query') or ''
                limit = args.get('max_results') or max_results
                result = self.search(query, max_results=limit)
            elif name == 'fetch_url':
                url = args.get('url') or ''
                limit = args.get('max_chars') or max_chars
                result = self.fetch_url(url, max_chars=limit)
            elif name == 'get_weather':
                location = args.get('location') or ''
                days = args.get('days') or 3
                result = self.get_weather(location, days=days)
            else:
                return {'ok': False, 'error': f'Tool "{name}" tidak dikenal.'}
        except WebServiceError as exc:
            return {'ok': False, 'error': exc.message}
        except Exception as exc:  # noqa: BLE001
            _logger.exception('Unexpected web tool error (%s): %s', name, exc)
            return {'ok': False, 'error': f'Terjadi kesalahan saat menjalankan tool web: {exc}'}
        # Guard against oversized tool payloads sent back to the model.
        try:
            encoded = json.dumps(result, ensure_ascii=False)
        except Exception:
            return {'ok': False, 'error': 'Hasil tool tidak dapat diserialisasi.'}
        if len(encoded) > MAX_TOOL_OUTPUT_CHARS:
            if isinstance(result.get('results'), list):
                result = dict(result)
                trimmed = []
                length = 0
                for item in result['results']:
                    item_text = json.dumps(item, ensure_ascii=False)
                    if length + len(item_text) > MAX_TOOL_OUTPUT_CHARS - 100:
                        break
                    trimmed.append(item)
                    length += len(item_text)
                result['results'] = trimmed
                result['truncated'] = True
            else:
                result = dict(result)
                content = result.get('content') or ''
                result['content'] = content[:MAX_TOOL_OUTPUT_CHARS - 500]
                result['truncated'] = True
        return result
