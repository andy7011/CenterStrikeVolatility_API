"""Проверка TLS до iss.moex.com и работоспособности общего CA-бандла.

Запуск:
    python scripts/check_moex_tls.py
"""
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import certifi
import requests

from infrastructure.api_utils import get_ca_bundle

# Чтобы русский текст не ломался при выводе в файл или в пайп на Windows Server
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

_URL = 'https://iss.moex.com/iss/statistics/engines/futures/markets/options/assets/RIZ6.json'
_EXTRA_CA_PATH = REPO_ROOT / 'infrastructure' / 'certs' / 'russian_trusted_root_ca.pem'


def main() -> int:
    print(f'Интерпретатор : {sys.executable}')
    print(f'Версия Python : {sys.version.split()[0]}')
    print(f'certifi       : {certifi.where()}')

    if not _EXTRA_CA_PATH.exists():
        print(f'Корень Минцифры: НЕ НАЙДЕН ({_EXTRA_CA_PATH})')
        print('Запустите scripts/setup_moex_certs.ps1, чтобы скачать его')
        return 1

    bundle = get_ca_bundle()
    print(f'verify        : {bundle}')

    try:
        response = requests.get(_URL, verify=bundle, timeout=30)
    except requests.exceptions.SSLError as error:
        print('ОШИБКА TLS: сертификат iss.moex.com не прошёл проверку')
        print(error)
        return 1
    except requests.exceptions.RequestException as error:
        print(f'ОШИБКА СЕТИ: {error}')
        return 1

    print(f'Ответ MOEX    : HTTP {response.status_code}, {len(response.content)} байт')
    if response.status_code != 200:
        return 1

    print('OK: TLS и запрос к iss.moex.com работают')
    return 0


if __name__ == '__main__':
    sys.exit(main())
