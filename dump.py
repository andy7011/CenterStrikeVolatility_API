import json
import random
import time
from datetime import datetime

import requests

# Конфигурация
URL = 'https://option-volatility-dashboard.ru/dump_model'
MAX_RETRIES = 10
# Путь к файлу для сохранения дампа
DUMP_FILE = 'dump_model.txt'


def delay(base_delay=1, retry_count=None, max_delay=180, jitter=True):
    """Вычисляет время задержки перед повторным запросом."""
    if retry_count is None:
        retry_count = float('inf')

    delay_time = min(base_delay * (2 ** retry_count), max_delay)

    if jitter:
        delay_time *= random.uniform(1, 1.5)

    return delay_time


def get_object_from_json_endpoint(url, method='GET', params={},
                                  connect_timeout=5, read_timeout=60, max_retries=MAX_RETRIES):
    """Получает объект из JSON endpoint. После max_retries неудач — исключение."""
    retry_count = 0
    while True:
        try:
            response = requests.request(method, url, params=params,
                                        timeout=(connect_timeout, read_timeout))
            if response.status_code == 200:
                return response.json()
            raise Exception(f"Error: {response.status_code}")
        except requests.exceptions.RequestException as e:
            retry_count += 1
            if retry_count > max_retries:
                raise  # отдаст ошибку в my_function, она её поймает и напечатает
            wait_time = delay(base_delay=1.5, max_delay=read_timeout, retry_count=retry_count)
            print(f"Ошибка запроса ({retry_count}/{max_retries}): {str(e)}. "
                  f"Повторная попытка через {wait_time:.1f} секунд...")
            time.sleep(wait_time)


def my_function():
    """Однократно снимает дамп модели и записывает его в текстовый файл."""
    try:
        model_from_api = get_object_from_json_endpoint(URL)

        base_asset_list = model_from_api[0]  # список базовых активов
        option_list = model_from_api[1]  # список опционов

        print(f"Дата и время: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"Получено базовых активов: {len(base_asset_list)}")
        print(f"Получено опционов: {len(option_list)}")

        with open(DUMP_FILE, 'w', encoding='utf-8') as f:
            f.write(json.dumps(model_from_api, ensure_ascii=False, indent=2, default=str))

        print(f"Дамп модели сохранён в файл: {DUMP_FILE}")

    except Exception as e:
        print(f"Ошибка в функции my_function: {str(e)}")


if __name__ == '__main__':
    my_function()
