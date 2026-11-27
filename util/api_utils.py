"""Pure helpers for the Movie API (no database / network imports, easy to test)."""
import hashlib
import re
import secrets
import string
from util.movie_display import clean_title, YEAR, LANGUAGES, QUALITIES


def movie_id_for(file_id: str) -> str:
    """Short, stable public id for a Telegram file (the raw file_id is never exposed)."""
    return hashlib.sha1(str(file_id).encode()).hexdigest()[:16]


KEY_PREFIX, KEY_SUFFIX = 'SHIV', 'MOVIE'
KEY_BODY_LEN = 15
KEY_ALPHABET = string.digits + '-_'                      # 15 random chars: digits plus - and _
KEY_RE_STRICT = re.compile(r'^SHIV[0-9_-]{15}MOVIE$')
# Older long formats (SHIV + 32 letters/digits + MOVIE|beta) keep working unless API_ACCEPT_LEGACY_KEYS=false
KEY_RE_LEGACY = re.compile(r'^SHIV[A-Za-z0-9]{32}(?:MOVIE|beta)$')


def generate_key() -> str:
    """SHIV + 15 random chars (digits, '-' , '_'; CSPRNG) + MOVIE  ->  e.g. SHIV482-193_7405261MOVIE (24 chars)"""
    return KEY_PREFIX + ''.join(secrets.choice(KEY_ALPHABET) for _ in range(KEY_BODY_LEN)) + KEY_SUFFIX


def key_hint(raw_key: str) -> str:
    """Last 4 random chars of the key body - safe to show in the bot."""
    body = raw_key[len(KEY_PREFIX):]
    for suf in (KEY_SUFFIX, 'beta'):
        if body.endswith(suf):
            body = body[:-len(suf)]
            break
    return body[-4:]


def key_format_ok(raw_key, accept_legacy=True) -> bool:
    """Cheap shape check done BEFORE any DB call (bad keys never reach the database)."""
    if not raw_key or len(raw_key) > 64:
        return False
    if KEY_RE_STRICT.match(raw_key):
        return True
    return bool(accept_legacy and KEY_RE_LEGACY.match(raw_key))


def hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode()).hexdigest()


def parse_movie(file_name, caption=None):
    """file name / caption -> (name, year|None, quality, [languages])"""
    file_name = re.sub(r'[\s._-]+(?:mkv|mp4|avi|webm|mov|m4v|flv|ts)$', '', file_name or '', flags=re.I)
    caption = re.sub(r'<[^>]+>', ' ', caption or '')
    name, year = clean_title(file_name, caption)
    if not name:
        name = ' '.join(re.sub(r'[._\-+]', ' ', file_name).split()) or 'Unknown'
    label = f'{file_name} {caption}'
    qualities = [q for q in QUALITIES if re.search(r'(?<!\w)' + q + r'(?!\w)', label, re.I)]
    if re.search(r'(?<!\w)(?:4k|uhd)(?!\w)', label, re.I) and '2160p' not in qualities:
        qualities.append('2160p')
    languages = [l for l in LANGUAGES if re.search(r'(?<!\w)' + l + r'(?!\w)', label, re.I)]
    quality = qualities[-1] if qualities else None
    return name.strip(), year, quality, languages


def human_size(num) -> str:
    num = float(num or 0)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if num < 1024 or unit == 'GB':
            return f'{num:.2f} {unit}' if unit != 'B' else f'{int(num)} B'
        num /= 1024


def name_tokens(name):
    """Lower-case words of a title (used for the indexed, prefix-based search)."""
    return sorted(set(re.findall(r'[^\W_]+', (name or '').casefold())))[:30]


def movie_doc(file_id, file_name, caption, file_size, file_type, mime_type):
    name, year, quality, languages = parse_movie(file_name, caption)
    return {
        '_id': movie_id_for(file_id),
        'file_id': file_id,
        'name': name,
        'name_lc': name.casefold(),
        'tokens': name_tokens(name),
        'year': year,
        'quality': quality,
        'languages': languages,
        'file_name': file_name,
        'file_size': int(file_size or 0),
        'file_type': file_type,
        'mime_type': mime_type,
    }
