"""Ограничения для чтения ответов и файлов. Для LCU используется отдельный транспорт."""
import json
import zlib
from http.client import HTTPException
from math import isfinite
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


PUBLIC_HOSTS = frozenset({
    "ddragon.leagueoflegends.com", "a1.lolalytics.com", "lolalytics.com",
    "lol.fandom.com", "lolpros.gg", "www.lolpros.gg",
})
CATALOG_BYTES = 8_000_000
IMAGE_BYTES = 4_000_000


class IncompleteResponse(ValueError):
    """Источник прервал передачу до конца ответа."""


def read_limited(stream, limit):
    """Учитываем также ответы без Content-Length и превышение ровно на один байт."""
    length = getattr(stream, "length", None)
    if isinstance(length, int) and length > limit:
        raise ValueError("Превышен допустимый размер данных")
    try:
        data = stream.read(limit + 1)
    except HTTPException as error:
        raise OSError("Неполный ответ сервера") from error
    if len(data) > limit:
        raise ValueError("Превышен допустимый размер данных")
    if isinstance(length, int) and length != len(data):
        raise IncompleteResponse("Неполный ответ источника данных")
    return data


def read_encoded(stream, limit):
    """Ограничиваем и объём передачи, и распакованный ответ."""
    encoding = getattr(stream, "headers", {}).get("Content-Encoding", "identity").strip().lower()
    if encoding == "identity":
        return read_limited(stream, limit)
    if encoding != "gzip":
        raise ValueError("Неизвестное сжатие ответа")
    body = read_limited(stream, limit)
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = decoder.decompress(body, limit + 1)
    except zlib.error as error:
        raise ValueError("Повреждённый ответ gzip") from error
    if len(data) > limit or decoder.unused_data:
        raise ValueError("Слишком большой ответ gzip или лишние данные")
    if not decoder.eof:
        raise IncompleteResponse("Неполный ответ gzip")
    return data


def _number(value):
    result = float(value)
    if not isfinite(result):
        raise ValueError("Некорректное число")
    return result


def parse_json(data):
    try:
        result = json.loads(data, parse_constant=_number, parse_float=_number)
    except RecursionError:
        raise ValueError("Слишком глубокая вложенность JSON") from None
    # Допустимая глубина декодера зависит от версии Python и размера стека.
    # Ограничиваем число вложенных контейнеров независимо от этих настроек.
    stack = [iter((result,))]
    while stack:
        for obj in stack[-1]:
            if type(obj) in (dict, list):
                if len(stack) > 64:
                    raise ValueError("Слишком глубокая вложенность JSON")
                stack.append(iter(obj.values() if type(obj) is dict else obj))
                break
        else:
            stack.pop()
    return result


def public_host(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.netloc not in PUBLIC_HOSTS or parts.fragment
            or "\\" in url or any(ord(c) < 33 for c in url)):
        raise ValueError("Недопустимый адрес источника данных")
    return parts.netloc


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Штатный обработчик перед переходом считывает тело ответа без ограничения.
        return None


def urlopen(request, *, timeout):
    """Только открытые данные. Не допускаем авторизацию, файлы и смену сайта."""
    source = public_host(request.full_url).removeprefix("www.")
    if request.get_method() != "GET" or request.data is not None or request.has_header("Authorization"):
        raise ValueError("Только чтение открытых данных")
    opener = build_opener(_NoRedirect())
    for _ in range(4):
        try:
            return opener.open(request, timeout=timeout)
        except HTTPError as error:
            with error:
                target = error.headers.get("Location")
                if error.code not in {301, 302, 303, 307, 308} or not target:
                    raise
                target = urljoin(request.full_url, target)
                if public_host(target).removeprefix("www.") != source:
                    raise ValueError("Перенаправление на другой сайт запрещено") from None
                request = Request(target, headers={"User-Agent": "LoL Helper"})
        except HTTPException as error:
            raise OSError("Нет ответа источника данных") from error
    raise ValueError("Слишком много перенаправлений")
