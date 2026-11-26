"""
rating_options.py

Рейтинг топ-10 опционных серий Московской биржи (FORTS) за прошедшую неделю
по трём показателям:
    * объём торгов;
    * открытые позиции (open interest);
    * количество сделок.

Дополнительно строится суммарный рейтинг по всем трём показателям: считается
сумма мест серии в каждом из трёх рейтингов (меньше — лучше).

Источник данных: AlorPy (HTTP API Alor OpenAPI v2).

Что делает скрипт:
    1. Через HTTP API AlorPy получает список опционных инструментов MOEX/FORTS.
    2. Оставляет серии с экспирацией от 7 дней до 3 календарных месяцев.
    3. Для каждой серии (базовый актив + экспирация) определяет центральный
       страйк — ближайший к текущей цене базового актива.
    4. Оставляет только 5 страйков слева, центральный и 5 страйков справа.
       По остальным страйкам котировки, свечи и сделки не запрашиваются.
    5. Суммирует объём, открытый интерес и сделки по выбранным опционам серии.
    6. Выводит три отдельных рейтинга и итоговый суммарный рейтинг.

Примеры запуска:
    python rating_options.py
    python rating_options.py --days 7 --top 10 --workers 8
    python rating_options.py --strikes-left 5 --strikes-right 5
    python rating_options.py --max-options 200    # быстрый тест на части списка
    python rating_options.py --min-expiry-days 10 --max-expiry-months 2

Токен Alor:
    По умолчанию AlorPy берёт refresh-token из системного хранилища (keyring).
    Один раз его можно сохранить так:
        from AlorPy import AlorPy
        AlorPy('<refresh_token>')
    Либо передать токен параметром --token / переменной окружения
    ALOR_REFRESH_TOKEN (или ALOR_CLIENT_TOKEN, если ключа нет в keyring).

Примечания:
    * Объём торгов за неделю считается как сумма дневных объёмов свечей за
      последние N календарных дней (по умолчанию 7).
    * Количество сделок за неделю берётся из истории всех сделок Alor.
    * Открытый интерес — текущий снимок из котировок Alor. OI не является
      потоковым показателем за период, поэтому показывается на момент запуска.
    * Показатели серии считаются только по опционам выбранных страйков около
      центрального страйка, а не по всей серии.

Ограничения по умолчанию:
    * API Alor отдаёт очень длинный список опционов, включая старые серии.
      Скрипт по умолчанию просматривает первые 20 000 инструментов в порядке
      сортировки Alor (сначала самые объёмные). Для полного перебора укажите
      --max-options 0.
    * Недельная статистика (свечи + сделки) запрашивается по всем выбранным
      сериям и выбранным страйкам. При необходимости число серий можно
      ограничить параметром --candidate-limit.

Ограничение по экспирации:
    * По умолчанию рассматриваются только серии, до экспирации которых осталось
      не менее 7 дней и не более 3 календарных месяцев. Инструменты вне этого
      окна отбрасываются сразу после получения списка, поэтому для них не
      запрашиваются котировки, свечи и сделки. Окно можно изменить параметрами
      --min-expiry-days и --max-expiry-months.
"""

from __future__ import annotations

import argparse
import calendar
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from AlorPy import AlorPy

EXCHANGE = "MOEX"
MARKET = "FORTS"
OPTION_CFI = "O"
MSK = ZoneInfo("Europe/Moscow")

TRADING_STATUS_NORMAL = 17
DEFAULT_PAGE_SIZE = 1000
DEFAULT_QUOTES_BATCH = 50
DEFAULT_TOP = 10
DEFAULT_DAYS = 7
DEFAULT_WORKERS = 8
DEFAULT_PAUSE = 0.05
DEFAULT_MAX_OPTIONS = 20_000
DEFAULT_CANDIDATE_LIMIT = 0
DEFAULT_MIN_EXPIRY_DAYS = 7
DEFAULT_MAX_EXPIRY_MONTHS = 3
DEFAULT_STRIKES_LEFT = 5
DEFAULT_STRIKES_RIGHT = 5

logger = logging.getLogger("rating_options")


# ---------------------------------------------------------------------------
# Модели данных
# ---------------------------------------------------------------------------
@dataclass
class OptionInfo:
    """Опционный инструмент MOEX/FORTS."""

    short_name: str
    full_symbol: str
    underlying: str
    option_side: str
    strike: float | None
    expiration: datetime | None
    board: str
    trading_status: int | None
    liquidity_rating: float
    open_interest: float = 0.0
    session_volume: float = 0.0
    week_volume: float = 0.0
    week_trades: int = 0
    stats_loaded: bool = False

    @property
    def series_key(self) -> tuple[str, datetime | None]:
        return self.underlying, self.expiration


@dataclass
class SeriesStats:
    """Агрегированная опционная серия (базовый актив + экспирация).

    Показатели считаются только по опционам выбранных страйков около
    центрального страйка, а не по всей серии.
    """

    underlying: str
    expiration: datetime | None
    central_strike: float | None = None
    selected_strikes: tuple[float, ...] = ()
    contracts_total: int = 0
    contracts_used: int = 0
    liquidity_rating: float = 0.0
    session_volume: float = 0.0
    open_interest: float = 0.0
    week_volume: float = 0.0
    week_trades: int = 0
    stats_loaded: bool = False
    options: list[OptionInfo] = field(default_factory=list, repr=False)

    @property
    def name(self) -> str:
        return f"{self.underlying} {format_expiration(self.expiration)}"


@dataclass
class CombinedRow:
    """Строка суммарного рейтинга: места по трём показателям и их сумма."""

    series: SeriesStats
    place_volume: int
    place_open_interest: int
    place_trades: int

    @property
    def total_places(self) -> int:
        return self.place_volume + self.place_open_interest + self.place_trades


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------
def parse_dt(value: Any) -> datetime | None:
    """Разбор даты Alor (ISO 8601, иногда с 7 знаками после запятой)."""
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=MSK)
    return dt.astimezone(MSK)


def add_months(source: datetime, months: int) -> datetime:
    """Прибавляет календарные месяцы, сохраняя часовой пояс."""
    month_index = source.month - 1 + months
    year = source.year + month_index // 12
    month = month_index % 12 + 1
    day = min(source.day, calendar.monthrange(year, month)[1])
    return source.replace(year=year, month=month, day=day)


def expiration_window(now: datetime, min_days: int, max_months: int) -> tuple[datetime, datetime]:
    """Границы допустимой экспирации по календарным датам.

    Минимальная граница — начало дня now+min_days, максимальная — конец дня
    now+max_months. Так опцион, экспирирующийся ровно через 7 календарных дней,
    не отбрасывается из-за разницы во времени суток.
    """
    min_day = (now + timedelta(days=max(0, min_days))).date()
    max_day = add_months(now, max(0, max_months)).date()
    min_expiration = datetime.combine(min_day, datetime.min.time(), tzinfo=now.tzinfo)
    max_expiration = datetime.combine(max_day, datetime.max.time(), tzinfo=now.tzinfo)
    return min_expiration, max_expiration


def is_expiration_allowed(
    expiration: datetime | None,
    min_expiration: datetime,
    max_expiration: datetime,
) -> bool:
    if expiration is None:
        return False
    return min_expiration <= expiration <= max_expiration


def to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def to_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def chunked(items: list[Any], size: int) -> Iterable[list[Any]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


_request_pace_lock = threading.Lock()
_next_request_time = 0.0


def wait_for_request_slot(pause: float) -> None:
    """Глобальный ограничитель частоты HTTP-запросов для всех потоков."""
    if pause <= 0:
        return
    global _next_request_time
    with _request_pace_lock:
        now = time.monotonic()
        wait = max(0.0, _next_request_time - now)
        _next_request_time = max(now, _next_request_time) + pause
    if wait > 0:
        time.sleep(wait)


def api_call(
    action: str,
    func: Any,
    *args: Any,
    retries: int = 4,
    pause: float = DEFAULT_PAUSE,
    **kwargs: Any,
) -> Any:
    """Вызов HTTP-метода AlorPy с повторами.

    AlorPy возвращает None при сетевой/HTTP-ошибке, поэтому None считаем
    неуспешным результатом и пробуем ещё раз. Повтор с задержкой также
    помогает при ответе 429 Too Many Requests.
    """
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        wait_for_request_slot(pause)
        try:
            result = func(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - нужен общий перехват для повтора
            last_error = exc
            result = None
        if result is not None:
            return result
        if attempt < retries:
            time.sleep(1.0 * attempt)
    logger.warning("Не удалось выполнить запрос: %s (%s)", action, last_error or "пустой ответ")
    return None


def make_thread_safe(ap: AlorPy) -> None:
    """Сериализует обновление JWT-токена при работе из нескольких потоков."""
    lock = threading.Lock()
    original_get_jwt_token = ap.get_jwt_token

    def get_jwt_token() -> Any:
        with lock:
            return original_get_jwt_token()

    ap.get_jwt_token = get_jwt_token  # type: ignore[method-assign]


def create_provider(token: str | None = None) -> AlorPy:
    """Подключение к AlorPy.

    Сначала используется токен из keyring (штатный режим AlorPy). Если его нет,
    пробуем переменные окружения. Явно переданный --token имеет приоритет.
    """
    if token:
        return AlorPy(token)

    try:
        import keyring  # noqa: PLC0415 - необязательная зависимость

        if keyring.get_password("AlorPy", "refresh_token"):
            return AlorPy()
    except Exception:  # noqa: BLE001 - keyring может быть недоступен
        pass

    env_token = os.getenv("ALOR_REFRESH_TOKEN") or os.getenv("ALOR_CLIENT_TOKEN")
    return AlorPy(env_token) if env_token else AlorPy()


# ---------------------------------------------------------------------------
# Загрузка списка инструментов
# ---------------------------------------------------------------------------
def normalize_option(item: dict[str, Any]) -> OptionInfo | None:
    short_name = (
        item.get("shortname")
        or item.get("shortName")
        or item.get("description")
        or item.get("n")
    )
    if not short_name:
        return None

    full_symbol = item.get("symbol") or item.get("sym") or short_name
    expiration = parse_dt(
        item.get("endExpiration")
        or item.get("exp")
        or item.get("cancellation")
        or item.get("cncl")
    )
    return OptionInfo(
        short_name=str(short_name),
        full_symbol=str(full_symbol),
        underlying=str(item.get("underlyingSymbol") or item.get("usym") or "-"),
        option_side=str(item.get("optionSide") or item.get("osd") or "-"),
        strike=(
            to_float(item.get("strikePrice") or item.get("pxs"))
            if item.get("strikePrice") is not None or item.get("pxs") is not None
            else None
        ),
        expiration=expiration,
        board=str(item.get("board") or item.get("bd") or ""),
        trading_status=(
            to_int(item.get("tradingStatus") or item.get("st"))
            if item.get("tradingStatus") is not None or item.get("st") is not None
            else None
        ),
        liquidity_rating=to_float(item.get("rating") or item.get("rt")),
    )


def load_options(
    ap: AlorPy,
    page_size: int,
    pause: float,
    max_options: int = 0,
    min_expiration: datetime | None = None,
    max_expiration: datetime | None = None,
) -> list[OptionInfo]:
    """Загружает опционы MOEX/FORTS и сразу отбрасывает не попадающие в окно экспирации.

    Фильтрация выполняется до запросов котировок/свечей/сделок, поэтому по
    отфильтрованным инструментам дополнительные данные с сервера не тянутся.
    """
    options: list[OptionInfo] = []
    offset = 0
    loaded_total = 0
    skipped_by_expiration = 0

    while True:
        limit = page_size
        if max_options:
            limit = min(limit, max_options - loaded_total)
            if limit <= 0:
                break

        page = api_call(
            f"get_securities(offset={offset})",
            ap.get_securities,
            exchange=EXCHANGE,
            sector=MARKET,
            cficode=OPTION_CFI,
            limit=limit,
            offset=offset,
            format="Simple",
            pause=pause,
        )
        if not isinstance(page, list) or not page:
            break

        loaded_total += len(page)
        for item in page:
            option = normalize_option(item)
            if option is None:
                continue
            if (
                min_expiration is not None
                and max_expiration is not None
                and not is_expiration_allowed(option.expiration, min_expiration, max_expiration)
            ):
                skipped_by_expiration += 1
                continue
            options.append(option)

        offset += len(page)
        logger.info(
            "Просмотрено инструментов: %d; в окне экспирации: %d; отфильтровано: %d",
            loaded_total,
            len(options),
            skipped_by_expiration,
        )

        if len(page) < limit:
            break
        if max_options and loaded_total >= max_options:
            break

    return options


def filter_relevant(options: list[OptionInfo], period_start: datetime) -> list[OptionInfo]:
    """Оставляет торгуемые сейчас и недавно истёкшие (в пределах периода) серии."""
    result: list[OptionInfo] = []
    for option in options:
        if option.trading_status == TRADING_STATUS_NORMAL:
            result.append(option)
            continue
        if option.expiration is not None and option.expiration >= period_start:
            result.append(option)
    return result


# ---------------------------------------------------------------------------
# Котировки: открытый интерес и объём текущей сессии
# ---------------------------------------------------------------------------
def load_quotes_by_names(
    ap: AlorPy,
    names: list[str],
    batch_size: int,
    workers: int,
    pause: float,
) -> dict[str, dict[str, Any]]:
    """Пакетно загружает котировки по тикерам.

    Возвращает словарь, в котором котировка доступна и по description, и по
    symbol. Для опционов description — короткий тикер, для базового актива
    нужный ключ обычно symbol.
    """
    unique_names = list(dict.fromkeys(name for name in names if name))
    quotes: dict[str, dict[str, Any]] = {}

    def fetch_batch(batch: list[str]) -> list[dict[str, Any]]:
        symbols = ",".join(f"{EXCHANGE}:{name}" for name in batch)
        data = api_call(
            f"get_quotes({batch[0]}..{batch[-1]})",
            ap.get_quotes,
            symbols,
            format="Simple",
            pause=pause,
        )
        if data is None and len(batch) > 1:
            middle = len(batch) // 2
            return fetch_batch(batch[:middle]) + fetch_batch(batch[middle:])
        return data if isinstance(data, list) else []

    batches = list(chunked(unique_names, batch_size))
    if not batches:
        return quotes

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(fetch_batch, batch) for batch in batches]
        for future in as_completed(futures):
            for item in future.result() or []:
                key = item.get("description") or item.get("symbol")
                if key:
                    quotes[str(key)] = item
                if item.get("symbol"):
                    quotes[str(item["symbol"])] = item

    logger.info("Получено уникальных котировок: %d", len({id(v) for v in quotes.values()}))
    return quotes


def load_quotes(
    ap: AlorPy,
    options: list[OptionInfo],
    batch_size: int,
    workers: int,
    pause: float,
) -> dict[str, dict[str, Any]]:
    """Пакетно загружает котировки опционов."""
    return load_quotes_by_names(
        ap,
        [option.short_name for option in options],
        batch_size,
        workers,
        pause,
    )


def apply_quotes(options: list[OptionInfo], quotes: dict[str, dict[str, Any]]) -> None:
    for option in options:
        quote = quotes.get(option.short_name) or quotes.get(option.full_symbol)
        if not quote:
            continue
        option.open_interest = to_float(
            quote.get("open_interest", quote.get("openInterest"))
        )
        option.session_volume = to_float(quote.get("volume"))


def load_underlying_prices(
    ap: AlorPy,
    underlyings: list[str],
    batch_size: int,
    workers: int,
    pause: float,
) -> dict[str, float]:
    """Текущие цены базовых активов для определения центрального страйка."""
    quotes = load_quotes_by_names(ap, underlyings, batch_size, workers, pause)
    prices: dict[str, float] = {}
    for underlying in dict.fromkeys(underlyings):
        quote = quotes.get(underlying)
        if not quote:
            continue
        for field_name in ("last_price", "prev_close_price", "open_price", "close_price"):
            price = to_float(quote.get(field_name))
            if price > 0:
                prices[underlying] = price
                break
    logger.info("Получено цен базовых активов: %d из %d", len(prices), len(set(underlyings)))
    return prices


# ---------------------------------------------------------------------------
# Недельная статистика: объём и количество сделок
# ---------------------------------------------------------------------------
def count_current_session_trades(
    ap: AlorPy,
    symbol: str,
    dt_from: datetime,
    dt_to: datetime,
    pause: float,
) -> int:
    """Количество сделок текущей сессии (у get_all_trades нет поля total)."""
    total = 0
    offset = 0
    take = 50_000

    while True:
        batch = api_call(
            f"get_all_trades({symbol}, offset={offset})",
            ap.get_all_trades,
            EXCHANGE,
            symbol,
            seconds_from=int(dt_from.timestamp()),
            seconds_to=int(dt_to.timestamp()),
            offset=offset or None,
            take=take,
            format="Simple",
            pause=pause,
        )
        if isinstance(batch, dict):
            batch = batch.get("list")
        if not batch:
            break

        total += len(batch)
        if len(batch) < take:
            break
        offset += len(batch)
        if offset > 1_000_000:
            logger.warning("Слишком много сделок для %s, счётчик ограничен", symbol)
            break

    return total


def fetch_week_stats(
    ap: AlorPy,
    option: OptionInfo,
    period_start: datetime,
    period_end: datetime,
    today_start: datetime,
    pause: float,
) -> tuple[float, int, bool]:
    """Возвращает (объём за период, количество сделок за период, успех)."""
    seconds_from = int(period_start.timestamp())
    seconds_to = int(period_end.timestamp())

    bars = api_call(
        f"get_history({option.short_name})",
        ap.get_history,
        EXCHANGE,
        option.short_name,
        "D",
        seconds_from=seconds_from,
        seconds_to=seconds_to,
        format="Simple",
        pause=pause,
    )
    history: list[dict[str, Any]] = []
    ok = bars is not None
    if isinstance(bars, dict):
        history = bars.get("history") or []
    elif isinstance(bars, list):
        history = bars

    week_volume = sum(to_float(bar.get("volume")) for bar in history)

    trades = 0
    # История сделок Alor требует, чтобы to было меньше текущего дня.
    history_to = min(period_end, today_start - timedelta(seconds=1))
    if period_start <= history_to:
        trades_result = api_call(
            f"get_all_trades_history({option.short_name})",
            ap.get_all_trades_history,
            EXCHANGE,
            option.short_name,
            seconds_from=seconds_from,
            seconds_to=int(history_to.timestamp()),
            limit=1,
            format="Simple",
            pause=pause,
        )
        ok = ok or trades_result is not None
        if isinstance(trades_result, dict):
            trades += to_int(trades_result.get("total"))
        elif isinstance(trades_result, list):
            trades += len(trades_result)

    # Сегодняшние сделки берём из текущей сессии. Если объёма сегодня нет,
    # лишний запрос не делаем.
    current_from = max(period_start, today_start)
    if current_from <= period_end and option.session_volume > 0:
        trades += count_current_session_trades(
            ap, option.short_name, current_from, period_end, pause
        )

    return week_volume, trades, ok


def enrich_week_stats(
    ap: AlorPy,
    options: list[OptionInfo],
    period_start: datetime,
    period_end: datetime,
    today_start: datetime,
    workers: int,
    pause: float,
) -> None:
    def work(option: OptionInfo) -> None:
        week_volume, week_trades, ok = fetch_week_stats(
            ap, option, period_start, period_end, today_start, pause
        )
        option.week_volume = week_volume
        option.week_trades = week_trades
        option.stats_loaded = ok

    total = len(options)
    if not total:
        return

    logger.info("Загружаю недельную статистику по %d инструментам...", total)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(work, option): option for option in options}
        for index, future in enumerate(as_completed(futures), start=1):
            try:
                future.result()
            except Exception as exc:  # noqa: BLE001 - один инструмент не должен ломать отчёт
                logger.warning("Ошибка статистики %s: %s", futures[future].short_name, exc)
            if index % 50 == 0 or index == total:
                logger.info("Обработано %d/%d", index, total)


# ---------------------------------------------------------------------------
# Формирование серий и выбор страйков около центрального
# ---------------------------------------------------------------------------
def build_series(
    options: list[OptionInfo],
    underlying_prices: dict[str, float],
    strikes_left: int,
    strikes_right: int,
) -> tuple[list[SeriesStats], list[OptionInfo]]:
    """Группирует опционы в серии и оставляет страйки около центрального.

    Для каждой серии (базовый актив + экспирация) определяется центральный
    страйк — ближайший к текущей цене базового актива. Затем берутся
    strikes_left страйков слева, strikes_right справа и сам центральный страйк.
    Опционы остальных страйков в расчёт не включаются.
    """
    grouped: dict[tuple[str, datetime | None], list[OptionInfo]] = {}
    for option in options:
        grouped.setdefault(option.series_key, []).append(option)

    series_list: list[SeriesStats] = []
    selected_options: list[OptionInfo] = []
    series_without_price = 0

    ordered_groups = sorted(
        grouped.items(),
        key=lambda item: (
            item[0][0],
            item[0][1].timestamp() if item[0][1] is not None else 0.0,
        ),
    )

    for (underlying, expiration), group in ordered_groups:
        strikes = sorted({option.strike for option in group if option.strike is not None})
        if not strikes:
            continue

        price = underlying_prices.get(underlying)
        if price is not None and price > 0:
            central_index = min(
                range(len(strikes)),
                key=lambda index: abs(strikes[index] - price),
            )
        else:
            series_without_price += 1
            central_index = len(strikes) // 2

        start = max(0, central_index - max(0, strikes_left))
        end = min(len(strikes), central_index + max(0, strikes_right) + 1)
        selected_strikes = set(strikes[start:end])
        used_options = [
            option
            for option in group
            if option.strike is not None and option.strike in selected_strikes
        ]
        if not used_options:
            continue

        series = SeriesStats(
            underlying=underlying,
            expiration=expiration,
            central_strike=strikes[central_index],
            selected_strikes=tuple(sorted(selected_strikes)),
            contracts_total=len(group),
            contracts_used=len(used_options),
            options=used_options,
        )
        series_list.append(series)
        selected_options.extend(used_options)

    logger.info(
        "Серий: %d; опционов всего: %d; выбрано около центральных страйков: %d",
        len(series_list),
        len(options),
        len(selected_options),
    )
    if series_without_price:
        logger.warning(
            "Для %d серий не найдена цена базового актива — центральный страйк "
            "выбран как медианный",
            series_without_price,
        )
    return series_list, selected_options


def apply_series_quotes(series_list: list[SeriesStats]) -> None:
    """Суммирует текущие котировки опционов в показатели серии."""
    for series in series_list:
        series.open_interest = sum(option.open_interest for option in series.options)
        series.session_volume = sum(option.session_volume for option in series.options)
        series.liquidity_rating = sum(option.liquidity_rating for option in series.options)


def select_series_candidates(series_list: list[SeriesStats], limit: int) -> list[SeriesStats]:
    """При необходимости ограничивает число серий для дорогих недельных запросов."""
    if not limit or len(series_list) <= limit:
        return series_list
    return sorted(
        series_list,
        key=lambda series: max(
            series.open_interest,
            series.session_volume,
            series.liquidity_rating,
        ),
        reverse=True,
    )[:limit]


def refresh_series_week_stats(series_list: list[SeriesStats]) -> None:
    """Пересчитывает недельные суммы серии по её выбранным опционам."""
    for series in series_list:
        series.week_volume = sum(option.week_volume for option in series.options)
        series.week_trades = sum(option.week_trades for option in series.options)
        series.stats_loaded = any(option.stats_loaded for option in series.options)


def series_rank(series_list: list[SeriesStats], attribute: str) -> dict[int, int]:
    """Возвращает места серий по показателю: 1 — лучший результат."""
    ordered = sorted(
        series_list,
        key=lambda series: (
            getattr(series, attribute) or 0,
            series.underlying,
            format_expiration(series.expiration),
        ),
        reverse=True,
    )
    return {id(series): place for place, series in enumerate(ordered, start=1)}


def build_combined_rating(series_list: list[SeriesStats]) -> list[CombinedRow]:
    """Суммарный рейтинг: сумма мест по объёму, открытому интересу и сделкам."""
    eligible = [series for series in series_list if series.stats_loaded]
    places_volume = series_rank(eligible, "week_volume")
    places_open_interest = series_rank(eligible, "open_interest")
    places_trades = series_rank(eligible, "week_trades")

    rows = [
        CombinedRow(
            series=series,
            place_volume=places_volume[id(series)],
            place_open_interest=places_open_interest[id(series)],
            place_trades=places_trades[id(series)],
        )
        for series in eligible
    ]
    rows.sort(
        key=lambda row: (
            row.total_places,
            -row.series.week_volume,
            -row.series.open_interest,
            -row.series.week_trades,
        )
    )
    return rows


# ---------------------------------------------------------------------------
# Вывод
# ---------------------------------------------------------------------------
def format_number(value: float | int | None) -> str:
    if value is None:
        return "-"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.2f}".replace(",", " ").replace(".", ",")
    return f"{int(value):,}".replace(",", " ")


def format_strike(value: float | None) -> str:
    if value is None:
        return "-"
    if float(value).is_integer():
        return str(int(value))
    return f"{value:g}".replace(".", ",")


def format_expiration(value: datetime | None) -> str:
    return value.strftime("%d.%m.%Y") if value else "-"


def print_series_rating(title: str, series_list: list[SeriesStats], top: int) -> None:
    print()
    print(title)
    print("-" * len(title))

    headers = [
        "#",
        "Серия",
        "Экспирация",
        "Центр. страйк",
        "Страйков",
        "Опционов",
        "Объём за нед.",
        "Откр. позиции",
        "Сделки за нед.",
    ]
    table: list[list[str]] = [headers]
    for index, series in enumerate(series_list[:top], start=1):
        table.append(
            [
                str(index),
                series.underlying,
                format_expiration(series.expiration),
                format_strike(series.central_strike),
                str(len(series.selected_strikes)),
                str(series.contracts_used),
                format_number(series.week_volume),
                format_number(series.open_interest),
                format_number(series.week_trades),
            ]
        )

    if len(table) == 1:
        print("  нет данных")
        return

    widths = [max(len(str(row[i])) for row in table) for i in range(len(headers))]
    for row_index, row in enumerate(table):
        line = "  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row))
        print(line)
        if row_index == 0:
            print("  ".join("-" * width for width in widths))


def print_combined_rating(title: str, rows: list[CombinedRow], top: int) -> None:
    print()
    print(title)
    print("-" * len(title))

    headers = [
        "#",
        "Серия",
        "Экспирация",
        "Центр. страйк",
        "Сумма мест",
        "Место V",
        "Место OI",
        "Место T",
        "Объём за нед.",
        "Откр. позиции",
        "Сделки за нед.",
    ]
    table: list[list[str]] = [headers]
    for index, row in enumerate(rows[:top], start=1):
        series = row.series
        table.append(
            [
                str(index),
                series.underlying,
                format_expiration(series.expiration),
                format_strike(series.central_strike),
                str(row.total_places),
                str(row.place_volume),
                str(row.place_open_interest),
                str(row.place_trades),
                format_number(series.week_volume),
                format_number(series.open_interest),
                format_number(series.week_trades),
            ]
        )

    if len(table) == 1:
        print("  нет данных")
        return

    widths = [max(len(str(row[i])) for row in table) for i in range(len(headers))]
    for row_index, row in enumerate(table):
        line = "  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row))
        print(line)
        if row_index == 0:
            print("  ".join("-" * width for width in widths))


def top_by(items: list[Any], attribute: str, top: int) -> list[Any]:
    return sorted(
        items,
        key=lambda item: getattr(item, attribute) or 0,
        reverse=True,
    )[:top]


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Рейтинг опционных серий MOEX/FORTS по объёму, открытому интересу "
            "и сделкам за неделю, а также суммарный рейтинг по трём показателям."
        )
    )
    parser.add_argument("--token", help="refresh-token Alor (по умолчанию keyring/ALOR_REFRESH_TOKEN)")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS, help="глубина периода в календарных днях (по умолчанию 7)")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP, help="размер рейтинга (по умолчанию 10)")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="число потоков HTTP-запросов")
    parser.add_argument("--pause", type=float, default=DEFAULT_PAUSE, help="пауза между HTTP-запросами, сек")
    parser.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE, help="размер страницы get_securities")
    parser.add_argument("--quotes-batch", type=int, default=DEFAULT_QUOTES_BATCH, help="кол-во инструментов в одном запросе котировок")
    parser.add_argument(
        "--max-options",
        type=int,
        default=DEFAULT_MAX_OPTIONS,
        help="сколько первых инструментов Alor просматривать (0 = без ограничения)",
    )
    parser.add_argument(
        "--candidate-limit",
        type=int,
        default=DEFAULT_CANDIDATE_LIMIT,
        help="сколько серий проверять по недельной статистике (0 = все)",
    )
    parser.add_argument(
        "--strikes-left",
        type=int,
        default=DEFAULT_STRIKES_LEFT,
        help="сколько страйков слева от центрального учитывать (по умолчанию 5)",
    )
    parser.add_argument(
        "--strikes-right",
        type=int,
        default=DEFAULT_STRIKES_RIGHT,
        help="сколько страйков справа от центрального учитывать (по умолчанию 5)",
    )
    parser.add_argument(
        "--min-expiry-days",
        type=int,
        default=DEFAULT_MIN_EXPIRY_DAYS,
        help="минимальное число дней до экспирации (по умолчанию 7)",
    )
    parser.add_argument(
        "--max-expiry-months",
        type=int,
        default=DEFAULT_MAX_EXPIRY_MONTHS,
        help="максимальное число календарных месяцев до экспирации (по умолчанию 3)",
    )
    parser.add_argument("--debug", action="store_true", help="подробный лог")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("AlorPy").setLevel(logging.DEBUG if args.debug else logging.WARNING)

    period_end = datetime.now(MSK)
    period_start = period_end - timedelta(days=max(1, args.days))
    today_start = period_end.replace(hour=0, minute=0, second=0, microsecond=0)
    min_expiration, max_expiration = expiration_window(
        period_end,
        args.min_expiry_days,
        args.max_expiry_months,
    )

    print("Рейтинг опционных серий MOEX/FORTS")
    print(
        f"Период: {period_start:%d.%m.%Y %H:%M} - {period_end:%d.%m.%Y %H:%M} МСК"
    )
    print(
        f"Окно экспирации: {min_expiration:%d.%m.%Y} - "
        f"{max_expiration:%d.%m.%Y} МСК"
    )
    print("Источник: AlorPy HTTP API (Alor OpenAPI v2)")

    ap = create_provider(args.token)
    make_thread_safe(ap)

    try:
        options = load_options(
            ap,
            page_size=max(1, args.page_size),
            pause=args.pause,
            max_options=max(0, args.max_options),
            min_expiration=min_expiration,
            max_expiration=max_expiration,
        )
        logger.info("Опционных инструментов в окне экспирации: %d", len(options))

        options = filter_relevant(options, period_start)
        logger.info("Инструментов после фильтра по статусу/экспирации: %d", len(options))

        underlyings = sorted(
            {
                option.underlying
                for option in options
                if option.underlying and option.underlying != "-"
            }
        )
        underlying_prices = load_underlying_prices(
            ap,
            underlyings,
            batch_size=max(1, args.quotes_batch),
            workers=max(1, args.workers),
            pause=args.pause,
        )

        series_list, selected_options = build_series(
            options,
            underlying_prices,
            strikes_left=args.strikes_left,
            strikes_right=args.strikes_right,
        )
        logger.info("Опционов, выбранных для запроса котировок: %d", len(selected_options))

        quotes = load_quotes(
            ap,
            selected_options,
            batch_size=max(1, args.quotes_batch),
            workers=max(1, args.workers),
            pause=args.pause,
        )
        apply_quotes(selected_options, quotes)
        apply_series_quotes(series_list)

        series_total = len(series_list)
        candidates = select_series_candidates(series_list, args.candidate_limit)
        candidate_options = [
            option
            for series in candidates
            for option in series.options
        ]
        if len(candidates) < series_total:
            logger.info(
                "Недельная статистика ограничена %d сериями из %d",
                len(candidates),
                series_total,
            )

        enrich_week_stats(
            ap,
            candidate_options,
            period_start,
            period_end,
            today_start,
            workers=max(1, args.workers),
            pause=args.pause,
        )
        refresh_series_week_stats(series_list)

        with_stats = [series for series in series_list if series.stats_loaded]
        by_volume = top_by(with_stats, "week_volume", args.top)
        by_trades = top_by(with_stats, "week_trades", args.top)
        by_open_interest = top_by(series_list, "open_interest", args.top)
        combined = build_combined_rating(series_list)

        print()
        print(
            f"Серий в отчёте: {series_total}; "
            f"опционов в выбранных страйках: {len(selected_options)}; "
            f"серий с недельной статистикой: {len(with_stats)}; "
            f"кандидатов: {series_total}"
        )
        if len(candidates) < series_total:
            print(
                f"Внимание: недельная статистика запрошена только для {len(candidates)} "
                f"из {series_total} серий. Для полного перебора используйте "
                f"--candidate-limit 0."
            )

        print_series_rating(
            f"ТОП-{args.top} ОПЦИОННЫХ СЕРИЙ ПО ОБЪЁМУ ТОРГОВ ЗА ПЕРИОД",
            by_volume,
            args.top,
        )
        print_series_rating(
            f"ТОП-{args.top} ОПЦИОННЫХ СЕРИЙ ПО ОТКРЫТЫМ ПОЗИЦИЯМ",
            by_open_interest,
            args.top,
        )
        print_series_rating(
            f"ТОП-{args.top} ОПЦИОННЫХ СЕРИЙ ПО КОЛИЧЕСТВУ СДЕЛОК ЗА ПЕРИОД",
            by_trades,
            args.top,
        )
        print_combined_rating(
            f"ИТОГОВЫЙ (СУММАРНЫЙ) РЕЙТИНГ ТОП-{args.top} ОПЦИОННЫХ СЕРИЙ "
            f"ПО ТРЁМ ПАРАМЕТРАМ",
            combined,
            args.top,
        )

        print()
        print(
            "Примечание: показатели серии суммируются только по опционам "
            f"{args.strikes_left} страйков слева + центральный + "
            f"{args.strikes_right} страйков справа. "
            "Объём и сделки — за указанный период; открытый интерес — текущий "
            "снимок Alor на момент запуска."
        )
        print(
            "Суммарный рейтинг: сумма мест по объёму, открытому интересу и "
            "количеству сделок; меньше — лучше."
        )
        return 0
    finally:
        try:
            ap.close_web_socket()
        except Exception:  # noqa: BLE001 - WebSocket в этом скрипте не используется
            pass


if __name__ == "__main__":
    raise SystemExit(main())
