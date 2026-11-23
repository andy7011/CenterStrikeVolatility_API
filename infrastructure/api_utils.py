import tempfile
from pathlib import Path

import certifi
import requests

_CERTS_DIR = Path(__file__).resolve().parent / 'certs'
# Корневой сертификат НУЦ Минцифры, которым подписан сертификат iss.moex.com.
# В бандле certifi его нет, поэтому без него requests не может проверить TLS Мосбиржи.
_EXTRA_CA_PATH = _CERTS_DIR / 'russian_trusted_root_ca.pem'
# Склейка certifi и корня Минцифры, используется как verify для requests
_CA_BUNDLE_PATH = _CERTS_DIR / 'combined_ca.pem'

_session = None


def _bundle_is_outdated(bundle_path: Path) -> bool:
    bundle_time = bundle_path.stat().st_mtime
    sources = (Path(certifi.where()), _EXTRA_CA_PATH)
    return any(source.stat().st_mtime > bundle_time for source in sources)


def _write_bundle(bundle_path: Path) -> Path:
    certifi_ca = Path(certifi.where()).read_text(encoding='utf-8')
    extra_ca = _EXTRA_CA_PATH.read_text(encoding='utf-8')
    bundle_path.write_text(f'{certifi_ca}\n{extra_ca}', encoding='utf-8')
    return bundle_path


# Набор доверенных CA: обычные корни из certifi плюс корень НУЦ Минцифры.
# Если дополнительного корня нет, возвращает True - поведение как у обычного requests
def get_ca_bundle():
    if not _EXTRA_CA_PATH.exists():
        return True
    if _CA_BUNDLE_PATH.exists() and not _bundle_is_outdated(_CA_BUNDLE_PATH):
        return str(_CA_BUNDLE_PATH)
    try:
        return str(_write_bundle(_CA_BUNDLE_PATH))
    except OSError:
        # Каталог проекта может быть доступен только для чтения - собираем бандл во временном каталоге
        return str(_write_bundle(Path(tempfile.gettempdir()) / _CA_BUNDLE_PATH.name))


def get_session() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
        _session.verify = get_ca_bundle()
    return _session


def get_object_from_json_endpoint(url, method='GET', params={}):
    response = get_session().request(method, url, params=params)
    # print(response.status_code)
    # print(response.text)
    response_data = None
    if response.status_code == 200:
        response_data = response.json()
    else:
        raise Exception(f"Error: {response.status_code}")
    return response_data
