"""Вызов существующей интеграции только по отдельному ручному запросу."""
import os
import re
import sys
import urllib.error
import urllib.request

from site_http import NoRedirect


def trigger(url, token):
    if (not re.fullmatch(r'https://api\.anthropic\.com/v1/claude_code/routines/[A-Za-z0-9_-]+/fire', url)
            or not re.fullmatch(r'[!-~]{1,4096}', token)):
        raise ValueError('Проверьте адрес и параметры интеграции')
    request = urllib.request.Request(url, data=b'{}', headers={
        'anthropic-beta': 'experimental-cc-routine-2026-04-01',
        'anthropic-version': '2023-06-01', 'Content-Type': 'application/json'})
    request.add_unredirected_header('Authorization', 'Bearer ' + token)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=30) as response:
        if response.url != url or not 200 <= response.status < 300:
            raise ValueError('Получен неожиданный ответ')
        return response.status


if __name__ == '__main__':
    try:
        status = trigger(os.environ['FIRE_URL'], os.environ['FIRE_TOKEN'])
    except urllib.error.HTTPError as error:
        sys.exit(f'Сервис вернул HTTP {error.code}')
    except Exception:
        sys.exit('Не удалось запустить ручное обновление Claude')
    print(f'Запрос принят, HTTP {status}')
