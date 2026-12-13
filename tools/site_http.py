"""Сеть сборщика. Запросы с ключом и публичные ресурсы разделены."""
import json
import re
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Стандартная проверка сертификата и имени HTTPS. Не передаём запрос системному прокси.
_HTTPS = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
RIOT = {
    'europe.api.riotgames.com': ('/riot/account/v1/accounts/by-riot-id/', '/lol/match/v5/matches/'),
    'euw1.api.riotgames.com': ('/lol/league/v4/entries/by-puuid/', '/lol/champion-mastery/v4/champion-masteries/by-puuid/'),
}
PUBLIC = {
    'ddragon.leagueoflegends.com': ('/api/versions.json', '/cdn/'),
    'raw.communitydragon.org': ('/latest/plugins/',),
    'lolalytics.com': ('/lol/',),
}


def check_url(url, destinations):
    if re.search(r'[\s\\\x00-\x1f\x7f]', url):
        raise ValueError('Некорректный адрес')
    target = urllib.parse.urlsplit(url)
    if (target.scheme != 'https' or target.netloc not in destinations or target.fragment
            or not target.path.startswith(destinations[target.netloc])
            or '..' in urllib.parse.unquote(target.path).split('/')):
        raise ValueError('Неизвестный получатель запроса')


def read(request, limit):
    with _HTTPS.open(request, timeout=30) as response:
        if response.status != 200 or response.url != request.full_url:
            raise ValueError('Неожиданный источник ответа')
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError('Превышен предел ответа')
    return body


def riot_json(url, key):
    check_url(url, RIOT)
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', key):
        raise ValueError('Не задан ключ или неверный формат')
    request = urllib.request.Request(url, headers={'User-Agent': 'curl/8'})
    request.add_unredirected_header('X-Riot-Token', key)
    return json.loads(read(request, 16 * 1024 * 1024))


def public_bytes(url, limit=8 * 1024 * 1024):
    check_url(url, PUBLIC)
    request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    return read(request, limit)


def match_id(value):
    if not isinstance(value, str) or not re.fullmatch('EUW1_[0-9]{1,18}', value):
        raise ValueError('Некорректный номер матча')
    return value


def retry_after(error):
    value = error.headers.get('Retry-After', '')
    return min(120, int(value)) + 1 if re.fullmatch('[0-9]{1,6}', value) else 11
