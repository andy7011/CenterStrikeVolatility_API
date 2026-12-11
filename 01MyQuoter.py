# -*- coding: utf-8 -*-
"""
MyQuoter.py — котировщик опционной пары (Opener) на FinamPy + FinLabPy + Alor.

Схема работы:
1. Первоначально выставляются ОБЕ лимитные заявки — на продажу и на покупку.
   Каждая котируется с профитом expected_profit в единицах волатильности
   относительно противоположной стороны стакана другой ноги:
       нога на продажу: target_iv = iv(ask другой ноги) + sign(свой тип) * profit
       нога на покупку: target_iv = iv(bid другой ноги) + sign(свой тип) * profit
   sign(CALL)=+1, sign(PUT)=-1. Правило единое для пар Call-Put, Put-Call,
   Put-Put и Call-Call.
2. Заявка, исполнившаяся первой, — первичная. Встречная заявка выставляется
   по sec.target — встречной стороне стакана другой ноги (покупка по ask,
   продажа по bid). Это предложение существует в стакане, поэтому сделка
   исполняется мгновенно: target первичной ноги рассчитан от IV sec.target
   с учётом профита, так что пара фиксирует прибыль по построению.
3. Частичные исполнения поддержаны: встречная заявка выставляется на разницу
   (исполнено первичной минус исполнено встречной), size — целые лоты.
4. Пороговые параметры (profit, timeout, indent, theor) поток движка читает
   на каждой итерации — их можно менять на ходу из GUI.
5. Diff.spread — разница IV середин спреда ask/bid обеих ног (середина —
   среднее IV сторон по котировкам). Если собственная заявка стоит на
   best ask/bid ноги («заражение» середины), значение невалидно — движок
   и GUI используют последнее валидное (заморозка). Галки Th и Sp
   независимы и работают во всех режимах (Open/Close/Auto): каждая
   добавляет в выборку свою величину (Th — Diff.theor, Sp — Diff.spread).
   В режиме Open берётся наименьшее из включённых величин (Профит, Th, Sp),
   в режиме Close — наибольшее.
6. Режим Auto: сигнал режима вычисляется от реальной Diff.eff.position и
   Sel.profit с учётом галок Th/Sp своего режима. Пороги симметричны
   относительно Diff.eff.position — по половине Sel.profit в каждую сторону
   (переключение на середине профита). Open включается, если величина
   Diff.theor/Diff.spread с включённой галкой Th/Sp рядом с Profit open стала
   меньше (Diff.eff.position - Sel.profit / 2); Close — если величина с
   включённой галкой Th/Sp рядом с Profit close стала больше
   (Diff.eff.position + Sel.profit / 2). Зона Waiting [P - Sel/2, P + Sel/2]
   всегда отцентрована на P и имеет ширину Sel.profit. При обеих включённых
   галках Th и Sp берётся величина с наибольшим абсолютным значением.
   Отключённая галка исключает свою величину из проверки своего режима.
   Промежуточная зона — Waiting: жёлтый светодиод, заявки не выставляются,
   движок ждёт сработки условия и из Waiting возвращается в торговлю,
   не завершаясь.
7. Лимит гарантийного обеспечения (GM,%): при превышении limit_gm
   запрещены заявки, увеличивающие абсолютное значение позиции по опциону
   (разрешаются только сокращающие её) — с уведомлением в окне сообщений.
   Текущий GM считается из _account_data (данные стрима _on_account_info).
8. Diff.eff.position — разница эффективных IV ног (eff_iv). eff_iv считается
   по FIFO оставшихся лотов: стартовая позиция — клиринговая (Qвх, IV
   клиринга), сделки текущей сессии закрывают самые старые лоты, остаток
   открывает новый лот. Итоговая IV — средневзвешенная IV оставшихся лотов.
   Для отсутствующей в портфеле ноги берётся IV теоретической цены, поэтому
   Diff.eff.position доступен и до открытия позиции. Значение обновляется
   после каждой сделки.
"""

# OpenBLAS/OpenMP: по одному потоку на процесс. Иначе numpy резервирует
# буфер под все логические ядра (~32 МБ на ядро), и при запуске нескольких
# экземпляров котировщика очередной падает с
# "OpenBLAS error: Memory allocation still failed after 10 retries".
# Устанавливать до импорта numpy/pandas/scipy.
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')

import logging
# logging.basicConfig(level=logging.WARNING)  # уровень логгирования
import traceback
import math
import json
import os
import pandas as pd
from collections import deque
from threading import Thread, Lock
import re
from datetime import date, datetime, time, timedelta
from queue import Empty, Queue
from time import sleep, monotonic
from zoneinfo import ZoneInfo

import numpy as np
import tkinter as tk
from scipy.optimize import brentq
from scipy.stats import norm
from tkinter import ttk
from google.type.decimal_pb2 import Decimal

from AlorPy import AlorPy
from FinamPy import FinamPy
from FinamPy.grpc.accounts_service_pb2 import GetAccountRequest, GetAccountResponse
from FinamPy.grpc.marketdata_service_pb2 import (SubscribeQuoteResponse,
                                                 SubscribeOrderBookResponse,
                                                 SubscribeLatestTradesResponse)
from FinamPy.grpc.orders_service_pb2 import (Order, OrderState, OrderType,
                                             OrderStatus, CancelOrderRequest, OrdersRequest)
import FinamPy.grpc.side_pb2 as side

from FinLabPy.Schedule.MOEX import Futures  # Расписание торгов срочного рынка
from infrastructure.api_utils import get_session
from moex_api import get_option_board, get_option_expirations
from app.supported_base_asset import MAP
from calculate_open_data_price_iv import calculate_open_data_open_price_open_iv

# ----------------------------------------------------------------------------
# Константы и глобальное состояние
# ----------------------------------------------------------------------------
CALL = 'C'
PUT = 'P'
r = 0  # безрисковая ставка
MSK = ZoneInfo('Europe/Moscow')
ISS = 'https://iss.moex.com/iss'
CLEARING_TIME = time(23, 50)  # клиринговая сессия mark-to-market в ЕТС
EFF_IV_ZERO_TTL = 15.0  # сек: сколько держать последнюю eff_iv при Q=0

BUY_NUM = 1   # числовое значение направления покупки в _on_order
SELL_NUM = 2  # числовое значение направления продажи в _on_order

app_instance = None
account_id = '1218884'

filename = os.path.splitext(os.path.basename(__file__))[0]
file_type = filename[4:10]  # 'Quoter'
print(file_type)

dataname_sell = ''
dataname_buy = ''
base_asset_ticker = ''

# --- пороговые параметры, изменяемые на ходу из GUI ---
expected_profit_open = -3.0   # профит режима Open, п.п. волатильности
expected_profit_close = -1.0  # профит режима Close, п.п. волатильности
expected_profit = expected_profit_open  # активный профит (по радиокнопке Open/Close)
select_profit = 1.0     # Sel.profit: значение из Spinbox рядом с базовым активом
# Мёртвая зона Sel.profit: значения |Sel.profit| < SEL_PROFIT_DEADZONE не
# применяются — притягиваются к границе. При Sel.profit около нуля зона Waiting
# (Diff.eff.position ± Sel/2) схлопывается и сигнал Auto начинает дребезжать;
# запрет близких к нулю значений убирает эту причину. Стандартный tk.Spinbox
# не поддерживает разрывный диапазон from_/to, поэтому проверка — в обработчике.
SEL_PROFIT_DEADZONE = 0.2
lot_count = 1           # число циклов пар
limit_gm = 50.0         # лимит гарантийного обеспечения (GM), %: при превышении
                        # запрещены заявки, увеличивающие абсолютную позицию по опционам
basket_size = 1         # лотов в каждой заявке
timeout = 1             # пауза цикла, сек
indent = 0              # сдвиг лимитной цены в шагах цены (продажа: '-', покупка: '+')
theor_flag_open = True    # флаг Theor режима Open (по умолчанию включён)
theor_flag_close = True   # флаг Theor режима Close (по умолчанию включён)
theor_flag = theor_flag_open  # активный флаг Theor (по радиокнопке Open/Close)
# --- флаг источника разницы для таргет-цен (Th/Sp, взаимоисключающие) ---
spread_flag_open = True   # галка Sp режима Open: правило «не хуже середины спреда»
spread_flag_close = True  # галка Sp режима Close
spread_flag = spread_flag_open  # активный флаг Sp (по радиокнопке Open/Close)
# --- Diff.spread: разница IV середин спреда ask/bid (п.п. IV) ---
# Середина — среднее IV сторон ((ask_iv + bid_iv) / 2). Если собственная
# заявка ноги стоит на best ask/bid, середина «заражена» — значение
# невалидно (None), используется последнее валидное.
# diff_spread_current вместе с diff_theor_current — источник сигнала Auto
# (см. auto_signal_mode): при «заражении» сигнал берёт последнее валидное.
diff_spread_current = None
diff_spread_last_valid = None
diff_spread_frozen = False  # True — сейчас показываем замороженное значение

# --- режим работы (радиокнопки Open/Close/Auto) ---
# Сигнал Auto вычисляется от Diff.eff.position и Sel.profit с учётом галок
# Th/Sp (см. auto_signal_mode). Пороги симметричны: Open — величина
# Diff.theor/Diff.spread с включённой галкой Th/Sp рядом с Profit open
# меньше (Diff.eff.position - Sel.profit / 2); Close — величина с включённой
# галкой рядом с Profit close больше (Diff.eff.position + Sel.profit / 2);
# иначе — Waiting. При обеих включённых галках берётся наибольшая по
# абсолютному значению величина.
radio_mode = 'Open'   # режим, выбранный радиокнопкой ('Open'/'Close'/'Auto')
diff_theor_current = None  # актуальный Diff.theor (обновляют GUI и движок)
diff_position_current = None  # актуальный Diff.eff.position (для записи в JSON)
legs_swapped = False  # True — опционы продажи/покупки переставлены местами (режим Close)
applied_mode = None   # фактически применённый режим ('Open'/'Close'), None — ещё не применялся
initial_profit_pending = False  # True — после смены ног нужно задать стартовые Profit open/close
last_manual_mode = 'Open'  # последний ручной режим ('Open'/'Close') — для возврата из Auto
_auto_flags_warned = False  # True — уже предупреждали о выключенных галках в Auto
# --- возврат Profit в рынок в Auto (ограничение времени поджатия) ---
# Поджатие таргет-цен (tighten_auto_profit) уводит Profit за рынок при развороте.
# Возврат Profit к рыночному значению Th/Sp (см. follow_auto_profit) срабатывает,
# если после последней успешной сделки прошло больше PROFIT_REVERT_NO_TRADE_SEC
# ИЛИ после последней заявки внутри спреда — больше PROFIT_REVERT_NO_QUOTE_SEC.
PROFIT_REVERT_NO_TRADE_SEC = 60.0   # нет успешной сделки дольше — вернуть Profit в рынок
PROFIT_REVERT_NO_QUOTE_SEC = 30.0   # нет заявки в спреде дольше — вернуть Profit в рынок
_last_trade_time = monotonic()           # monotonic() последней успешной пары (сделки)
_last_in_spread_quote_time = monotonic()  # monotonic() последней заявки внутри спреда

# --- данные ---
expiration_dates = []
sell_tickers_call = []
sell_tickers_put = []
dataname_base_asset_ticker_old = ''
dataname_guid_sell_old = ''
dataname_guid_buy_old = ''
subscriptions_dict = {}
options_data = {}

new_quotes = {}
order_dict = {}
trade_dict = {}

_account_data = [{
    'positions': {},
    'cash': {},
    'equity': 0.0,
    'unrealized_profit': 0.0,
    'portfolio_type': ''
}]

# --- состояние движка ---
running = False
trade_counter = 0
msg_queue = Queue()

_order_seq = 0

engine = None

# Каталог data/Finam с CSV-файлами
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR_FINAM = os.path.join(BASE_DIR, "data", "Finam")
TRADES_CSV = os.path.join(DATA_DIR_FINAM, "Finam_Stream_Trades_ALL.csv")

# JSON исходных данных для индикатора: сюда движок и GUI
# динамически пишут текущие значения (профиты, разницы, режим торговли).
QUOTER_JSON = os.path.join(BASE_DIR, f'{filename}.json')

TRADES_COLUMNS = ['datetime', 'trade_id', 'order_id', 'option_base', 'ticker',
                  'option_type', 'strike', 'expdate', 'operation', 'volume',
                  'price', 'value', 'volatility']

# Период обновления кэша активных сделок (мс). Раньше CSV перечитывался
# в обработчике каждой сделки — лишний расход памяти и диска.
TRADES_REFRESH_MS = 15_000

_trades_lock = Lock()
_trades_df_cache = pd.DataFrame(columns=TRADES_COLUMNS)  # активные сделки: CSV + свежие из потока
_stream_trades = []                                      # сделки из потока, ещё не попавшие в CSV
_no_trades_warned = set()


def next_client_order_id():
    """Уникальный client_order_id НЕ ДЛИНЕЕ 20 символов (ограничение Finam):
    имя файла (до 10) + младшие 32 бита мс (8 hex) + счётчик (2 цифры)."""
    global _order_seq
    _order_seq += 1
    ms = int(datetime.now().timestamp() * 1000)
    return f'{filename[:10]}{ms & 0xFFFFFFFF:08X}{_order_seq % 100:02d}'


# Последний записанный режим для JSON: индикатор принимает только
# 'Open'/'Close', поэтому Waiting/Auto без сработки не должен оставлять файл
# без корректного значения — используем последнее осмысленное.
_json_mode_last = 'Open'
_json_lock = Lock()   # запись из потоков движка и GUI — сериализуем


def _json_mode():
    """Режим торговли для файла JSON: 'Open' или 'Close'.
    applied_mode — фактически действующий режим; в Auto без сработки
    (Waiting) берём сигнал auto_signal_mode; если и его нет — последний
    записанный, чтобы индикатор всегда получал допустимое значение."""
    global _json_mode_last
    if applied_mode in ('Open', 'Close'):
        _json_mode_last = applied_mode
    elif radio_mode in ('Open', 'Close'):
        _json_mode_last = radio_mode
    else:
        signal = auto_signal_mode()
        if signal is not None:
            _json_mode_last = 'Close' if signal else 'Open'
    return _json_mode_last


def _json_flags():
    """Активные галки Th/Sp для записанного режима (Open/Close):
    (theor, spread). Индикатор исключает выключенную величину из выбора
    max/min для стрелки. Для режима из _json_mode берётся его набор флагов."""
    if _json_mode() == 'Close':
        return bool(theor_flag_close), bool(spread_flag_close)
    return bool(theor_flag_open), bool(spread_flag_open)


def write_quoter_json():
    """Динамически записать исходные данные для индикатора
    в {filename}.json: профиты, разницы, Sel.profit, режим торговли и активные
    галки Th/Sp. Значения читаются из глобального состояния движка/GUI. Запись
    атомарная (через временный файл), чтобы читатель не поймал частично
    записанный JSON."""
    theor_flag, spread_flag = _json_flags()
    data = {
        'PROFIT_OPEN': round(float(expected_profit_open), 2),
        'PROFIT_CLOSE': round(float(expected_profit_close), 2),
        # Индикатор делает арифметику над значениями — при отсутствии данных
        # пишем 0.0, а не null, чтобы отрисовка не падала.
        'DIFF_POSITION': round(float(diff_position_current), 2)
                         if diff_position_current is not None else 0.0,
        'DIFF_THEOR': round(float(diff_theor_current), 2)
                      if diff_theor_current is not None else 0.0,
        'DIFF_SPREAD': round(float(auto_spread_value()), 2)
                       if auto_spread_value() is not None else 0.0,
        # Sel.profit: половина ширины рабочей зоны. Индикатор строит границы
        # красной (Diff.eff.position - Sel.profit) и зелёной
        # (Diff.eff.position + Sel.profit) зон по этому значению.
        'SEL_PROFIT': round(float(select_profit), 2),
        'MODE_TRADE': _json_mode(),
        # Галки Th/Sp: выключенная величина не учитывается стрелкой
        # индикатора при выборе max/min.
        'THEOR_FLAG': theor_flag,
        'SPREAD_FLAG': spread_flag,
    }
    tmp_path = QUOTER_JSON + '.tmp'
    try:
        with _json_lock:
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
            os.replace(tmp_path, QUOTER_JSON)
    except Exception as e:
        logger.error(f'Ошибка записи {QUOTER_JSON}: {e}')
    return data


# ----------------------------------------------------------------------------
# Обработчики стрим-подписок Finam
# ----------------------------------------------------------------------------
def utc_to_msk_datetime(dt, tzinfo=False):
    """Перевод времени из UTC в московское"""
    dt_utc = datetime.fromtimestamp(dt.timestamp())
    return dt_utc


def _on_account_info(account_response):
    """Обработчик информации об аккаунте из стрим-подписки"""
    data = _account_data[0]

    if not account_response:
        return
    if not hasattr(account_response, 'positions'):
        return

    if hasattr(account_response, 'account_id'):
        data['account_id'] = account_response.account_id
    if hasattr(account_response, 'status'):
        data['status'] = account_response.status

    if hasattr(account_response, 'equity') and account_response.equity:
        data['equity'] = float(account_response.equity.value) if account_response.equity.value else 0.0
    if hasattr(account_response, 'unrealized_profit') and account_response.unrealized_profit:
        data['unrealized_profit'] = float(
            account_response.unrealized_profit.value) if account_response.unrealized_profit.value else 0.0

    data['cash'] = {}
    if hasattr(account_response, 'cash'):
        for money_item in account_response.cash:
            currency = money_item.currency_code if money_item.currency_code else 'RUB'
            amount = float(money_item.units) + float(money_item.nanos) / 1_000_000_000 if money_item.units else 0.0
            data['cash'][currency] = {'balance': amount, 'blocked': 0.0, 'free': amount}

    if hasattr(account_response, 'portfolio_forts') and account_response.HasField('portfolio_forts'):
        data['portfolio_type'] = 'FORTS'
        forts = account_response.portfolio_forts
        data['margin'] = {
            'available_cash': float(forts.available_cash.value) if forts.available_cash else 0.0,
            'money_reserved': float(forts.money_reserved.value) if forts.money_reserved else 0.0,
        }
        data['cash']['RUB'] = {
            'balance': float(forts.available_cash.value) if forts.available_cash else 0.0,
            'blocked': float(forts.money_reserved.value) if forts.money_reserved else 0.0,
            'free': float(forts.available_cash.value) if forts.available_cash else 0.0,
        }
    elif hasattr(account_response, 'portfolio_mc') and account_response.HasField('portfolio_mc'):
        data['portfolio_type'] = 'MC'
        mc = account_response.portfolio_mc
        data['margin'] = {
            'available_cash': float(mc.available_cash.value) if mc.available_cash else 0.0,
            'initial_margin': float(mc.initial_margin.value) if mc.initial_margin else 0.0,
            'maintenance_margin': float(mc.maintenance_margin.value) if mc.maintenance_margin else 0.0,
        }
    elif hasattr(account_response, 'portfolio_mct') and account_response.HasField('portfolio_mct'):
        data['portfolio_type'] = 'MCT'
        mct = account_response.portfolio_mct
        data['margin'] = {
            'available_cash': float(mct.available_cash.value) if mct.available_cash else 0.0,
            'initial_margin': float(mct.initial_margin.value) if mct.initial_margin else 0.0,
            'maintenance_margin': float(mct.maintenance_margin.value) if mct.maintenance_margin else 0.0,
        }

    data['positions'] = {}
    for position in account_response.positions:
        try:
            symbol = position.symbol if hasattr(position, 'symbol') else 'UNKNOWN'
            quantity = 0.0
            if hasattr(position, 'quantity') and position.quantity and position.quantity.value:
                quantity = float(position.quantity.value)
            current_price = 0.0
            if hasattr(position, 'current_price') and position.current_price and position.current_price.value:
                current_price = float(position.current_price.value)
            average_price = 0.0
            if hasattr(position, 'average_price') and position.average_price and position.average_price.value:
                average_price = float(position.average_price.value)
            maintenance_margin = 0.0
            if hasattr(position, 'maintenance_margin') and position.maintenance_margin and position.maintenance_margin.value:
                maintenance_margin = float(position.maintenance_margin.value)
            daily_pnl = 0.0
            if hasattr(position, 'daily_pnl') and position.daily_pnl and position.daily_pnl.value:
                daily_pnl = float(position.daily_pnl.value)
            unrealized_pnl = 0.0
            if hasattr(position, 'unrealized_pnl') and position.unrealized_pnl and position.unrealized_pnl.value:
                unrealized_pnl = float(position.unrealized_pnl.value)
            data['positions'][symbol] = {
                'quantity': quantity,
                'current_price': current_price,
                'average_price': average_price,
                'maintenance_margin': maintenance_margin,
                'daily_pnl': daily_pnl,
                'unrealized_pnl': unrealized_pnl,
            }
        except Exception as e:
            logger.error(f'Ошибка при парсинге позиции: {e}')


def _to_float(v):
    """Числовое поле proto-Decimal: значение приходит строкой, пустое -> 0.0."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _side_name(side_value):
    """Человекочитаемое направление заявки/сделки."""
    return {side.SIDE_BUY: 'BUY', side.SIDE_SELL: 'SELL'}.get(side_value, str(side_value))


def _status_name(status):
    """Имя статуса заявки (ORDER_STATUS_NEW и т.п.) для компактного лога."""
    try:
        return OrderStatus.Name(status)
    except Exception:
        return str(status)


_ACTIVE_ORDER_STATUSES = {OrderStatus.ORDER_STATUS_NEW,
                          OrderStatus.ORDER_STATUS_PARTIALLY_FILLED,
                          OrderStatus.ORDER_STATUS_PENDING_NEW,
                          OrderStatus.ORDER_STATUS_WAIT}
# Заявки, уже виденные в этой сессии в активном статусе: их терминальные
# события (FILLED/CANCELED) пишем в лог. Стартовый пул старых заявок приходит
# сразу в терминальном статусе — он в лог не попадает.
_own_orders_seen = set()


def _on_order(order):
    coid = str(order.order.client_order_id)
    own = coid.startswith(filename)
    if own:
        order_id = order.order_id
        active = order.status in _ACTIVE_ORDER_STATUSES
        if active or order_id in _own_orders_seen:
            _own_orders_seen.add(order_id)
            logger.info(f'Заявка order_id: {order_id}, статус: {_status_name(order.status)}, '
                        f'{order.order.symbol} {_side_name(order.order.side)} '
                        f'{_to_float(order.order.quantity.value):g} '
                        f'@ {_to_float(order.order.limit_price.value):g}, '
                        f'исполнено {_to_float(order.executed_quantity.value):g}'
                        f'/{_to_float(order.initial_quantity.value):g}, '
                        f'client_order_id: {coid}')
    order_dict[order.order.symbol] = {
        'order_id': order.order_id,
        'exec_id': order.exec_id,
        'status': order.status,
        'account_id': order.order.account_id,
        'quantity': _to_float(order.order.quantity.value),
        'side': order.order.side,
        'type': order.order.type,
        'time_in_force': order.order.time_in_force,
        'limit_price': _to_float(order.order.limit_price.value),
        'client_order_id': order.order.client_order_id,
        'transact_at': order.transact_at,
        'initial_quantity': _to_float(order.initial_quantity.value),
        'executed_quantity': _to_float(order.executed_quantity.value),
        'remaining_quantity': _to_float(order.remaining_quantity.value),
    }


def _on_trade(trade):
    """Накопительная запись сделок: по каждой заявке собираем все частичные
    исполнения (size — целые лоты) и средневзвешенную цену.
    Дедуп по trade_id: при переподключении стрима / историческом снапшоте
    сделки приходят повторно — без дедупа filled_qty раздувался и цикл
    добирал лишние лоты."""
    order_id = trade.order_id
    size = int(trade.size.value)
    price = float(trade.price.value)

    o = order_dict_order(order_id)
    own = o is not None and str(o.get('client_order_id', '')).startswith(filename)
    if own:
        logger.info(f'Сделка trade_id: {trade.trade_id}, заявка {order_id}: '
                    f'{_side_name(trade.side)} {size} @ {price:g}')
        if app_instance is not None:
            msg_queue.put(('msg', f'Сделка: заявка {order_id}: '
                                  f'{_side_name(trade.side)} {size} лотов по {price}'))

    entry = trade_dict.get(order_id)
    if entry is None:
        entry = {'trades': [], 'filled_qty': 0, 'price_sum': 0.0, 'last_price': price,
                 'last_timestamp': trade.timestamp, 'trade_ids': set()}
        trade_dict[order_id] = entry

    trade_id = trade.trade_id
    if trade_id in entry['trade_ids']:
        return
    entry['trade_ids'].add(trade_id)

    entry['trades'].append({
        'trade_id': trade.trade_id,
        'timestamp': trade.timestamp,
        'side': trade.side,
        'size': size,
        'price': price,
    })
    entry['filled_qty'] += size
    entry['price_sum'] += price * size
    entry['last_price'] = price
    entry['last_timestamp'] = trade.timestamp

    _register_trade(trade, size, price)
    # Diff.eff.position пересчитываем сразу после каждой сделки, не дожидаясь
    # планового обновления панели
    msg_queue.put(('refresh_eff', None))


def fill_info(order_id):
    """(накопленный объём, средневзвешенная цена) по заявке или None.
    Объём берём из order_dict (executed_quantity из стрима заявок) — это
    авторитетный источник: стрим сделок может терять события или доставлять
    их с задержкой, из-за чего циклы не завершались и позиции набирались
    сверх lot_count. Средневзвешенная цена — из накопленных сделок (trade_dict),
    а при их отсутствии — из лимитной цены заявки."""
    o = order_dict_order(order_id)
    if o is None:
        return None
    filled = int(o['executed_quantity'])
    if filled <= 0:
        return None
    entry = trade_dict.get(order_id)
    if entry and entry['filled_qty'] > 0:
        return filled, entry['price_sum'] / entry['filled_qty']
    return filled, o['limit_price'] or 0.0


def order_dict_order(order_id):
    """Заявка из order_dict по order_id или None."""
    for o in order_dict.values():
        if o.get('order_id') == order_id:
            return o
    return None


# ----------------------------------------------------------------------------
# Подписки на котировки
# ----------------------------------------------------------------------------
def _on_new_quotes(quote: SubscribeQuoteResponse):
    """Единый обработчик котировок для всех инструментов.
    Обновление инкрементальное: пустые поля (0 / None) не затирают
    предыдущие значения — частичный тик не обнуляет last_price."""
    if len(quote.quote) > 0:
        quote_data = quote.quote[0]
        symbol = quote_data.symbol
        description = symbol.split('@')[0] if '@' in symbol else symbol

        ask = float(quote_data.ask.value) if quote_data.ask and quote_data.ask.value else 0.0
        ask_size = float(quote_data.ask_size.value) if quote_data.ask_size and quote_data.ask_size.value else 0.0
        bid = float(quote_data.bid.value) if quote_data.bid and quote_data.bid.value else 0.0
        bid_size = float(quote_data.bid_size.value) if quote_data.bid_size and quote_data.bid_size.value else 0.0
        last_price = float(quote_data.last.value) if quote_data.last and quote_data.last.value else 0.0

        implied_volatility = None
        theoretical_price = None
        if quote_data.HasField('option'):
            option_data = quote_data.option
            if option_data.implied_volatility and option_data.implied_volatility.value:
                implied_volatility = float(option_data.implied_volatility.value)
            if option_data.theoretical_price and option_data.theoretical_price.value:
                theoretical_price = float(option_data.theoretical_price.value)

        if description in new_quotes:
            entry = new_quotes[description]
            if implied_volatility is not None:
                entry['implied_volatility'] = implied_volatility
            if theoretical_price is not None:
                entry['theoretical_price'] = theoretical_price
            if ask:
                entry['ask'] = ask
                entry['ask_vol'] = ask_size
            if bid:
                entry['bid'] = bid
                entry['bid_vol'] = bid_size
            if last_price:
                entry['last_price'] = last_price
        else:
            if implied_volatility is None:
                implied_volatility = 0.0
            if theoretical_price is None:
                theoretical_price = 0.0
            if ask == 0.0 and bid == 0.0 and last_price == 0.0:
                logger.warning(f'Пропущен некорректный ответ для нового тикера {description}')
                return
            new_quotes[description] = {
                'ask': ask,
                'ask_vol': ask_size,
                'bid': bid,
                'bid_vol': bid_size,
                'last_price': last_price,
                'implied_volatility': implied_volatility,
                'theoretical_price': theoretical_price
            }


def subscribe_instrument(dataname):
    """Подписка на котировки инструмента через Финам"""
    try:
        finam_board, ticker = fp_provider.dataname_to_finam_board_ticker(dataname)
        mic = fp_provider.get_mic(finam_board, ticker)

        thread_name = f'QuoteThread_{ticker}'
        quote_thread = Thread(target=fp_provider.subscribe_quote_thread,
                              name=thread_name,
                              args=((f'{ticker}@{mic}',),))
        quote_thread.daemon = True
        quote_thread.start()

        subscriptions_dict[dataname] = {
            'ticker': ticker,
            'mic': mic,
            'thread': quote_thread,
            'thread_name': thread_name
        }
        logger.info(f'Подписка на котировки {dataname} ({ticker}@{mic}) создана')
        return True
    except Exception as e:
        logger.error(f'Ошибка подписки на {dataname}: {e}')
        return False


def unsubscribe_instrument(dataname):
    """Отписка от котировок конкретного инструмента"""
    if dataname in subscriptions_dict:
        try:
            del subscriptions_dict[dataname]
            logger.info(f'Отписка от котировок {dataname} выполнена')
            return True
        except Exception as e:
            logger.error(f'Ошибка отписки от {dataname}: {e}')
            return False
    return False


def unsubscribe_all():
    """Отписка от всех котировок (вызывается при выходе)"""
    for dataname in list(subscriptions_dict.keys()):
        unsubscribe_instrument(dataname)
    logger.info('Отписка от всех котировок завершена')
    subscriptions_dict.clear()


# ----------------------------------------------------------------------------
# Данные опционов (Alor) и расчёты
# ----------------------------------------------------------------------------
def get_option_data_alor(dataname):
    """Получаем данные по опциону из Alor, сохраняем в options_data[dataname].

    Сетевые ошибки Alor (обрыв соединения, таймаут, SSL) не должны ронять
    вызывающий поток: функция вызывается прямо из Tkinter-колбэка выбора ноги,
    и необработанное исключение замораживало GUI с traceback в консоли.
    При сбое пишем в лог и возвращаем накопленные данные без этой ноги."""
    global options_data
    try:
        alor_board, symbol = ap_provider.dataname_to_alor_board_symbol(dataname)
        exchange = ap_provider.get_exchange(alor_board, symbol)
        si = ap_provider.get_symbol_info(exchange, symbol)
    except Exception as e:
        logger.error(f'Не удалось получить данные Alor по {dataname}: {e}')
        if app_instance is not None:
            app_instance.add_message(
                f'Нет данных Alor по {dataname.split(".")[-1]} (сбой соединения): {e}')
        return options_data
    if not isinstance(si, dict):
        logger.error(f'Alor get_symbol_info вернул не словарь: {si!r} для {exchange}/{symbol}')
        if app_instance is not None:
            app_instance.add_message(
                f'Нет данных Alor по {dataname.split(".")[-1]} (пустой ответ)')
        return options_data

    options_data[dataname] = {
        'ticker': si['shortname'],
        'theorPrice': si['theorPrice'],
        'volatility': float(si['volatility']),
        'strikePrice': float(si['strikePrice']),
        'endExpiration': si['endExpiration'],
        'base_asset_ticker': si['underlyingSymbol'],
        'optionSide': si['optionSide'],
        'lot_size': si['lotsize'],
        'minstep': si['minstep'],
        'decimals': si['decimals']
    }
    logger.info(f'Данные Alor по {dataname}: {options_data[dataname]}')
    return options_data


def _parse_expiration(end_expiration):
    """Парсинг endExpiration из Alor в datetime. Доли секунды обрезаем до 6 знаков:
    Alor присылает 7 ("2026-11-19T00:00:00.0000000"), а %f принимает максимум 6."""
    if isinstance(end_expiration, datetime):
        return end_expiration
    s = str(end_expiration).strip()
    s = re.sub(r'(\.\d{6})\d+', r'\1', s)   # .0000000 -> .000000
    for fmt in ('%Y-%m-%dT%H:%M:%S.%f%z', '%Y-%m-%dT%H:%M:%S%z',
                '%Y-%m-%dT%H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S',
                '%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise ValueError(f'Не удалось распознать дату экспирации: {end_expiration}')


def get_option_data_for_calc_price(dataname):
    """(S, K, T, opt_type) для Блэка–Шоулза: S — цена базового актива из потока
    котировок, K — страйк, T — время до экспирации в долях года.
    T считается как в DashBoardOptionsVolatility: целые календарные дни
    до даты экспирации, год = 365 дней. Это выравнивает пространство IV
    с Алором и дашбордом (ранее T считалось по секундам до 00:00 даты,
    что завышало IV примерно на 0.7–1.7 п.п. в течение сессии)."""
    info = options_data[dataname]
    K = info['strikePrice']
    opt_type = CALL if info['optionSide'] == 'Call' else PUT
    exp_dt = _parse_expiration(info['endExpiration'])
    today = datetime.now(exp_dt.tzinfo).date() if exp_dt.tzinfo else datetime.now().date()
    days = (exp_dt.date() - today).days
    T = max(days / 365, 1 / (365 * 24 * 3600))
    # Цена базового актива: подписка на БА создана в on_base_asset_change
    q = new_quotes.get(base_asset_ticker)
    S = q['last_price'] if q and q.get('last_price') else None
    if S is None:
        raise ValueError(f'Нет цены базового актива {base_asset_ticker} для {dataname}')
    return S, K, T, opt_type


# Вычисление стоимости опциона по формуле Black-Scholes
def option_price(S, sigma, K, T, r: float, opt_type):
    d1 = (math.log(S / K) + (r + .5 * sigma ** 2) * T) / (sigma * T ** .5)
    d2 = d1 - sigma * T ** 0.5
    price = 0
    if opt_type == CALL:
        n1 = norm.cdf(d1)
        n2 = norm.cdf(d2)
        DF = math.exp(-r * T)
        price = S * n1 - K * DF * n2
    elif opt_type == PUT:
        n1 = norm.cdf(-d1)
        n2 = norm.cdf(-d2)
        DF = math.exp(-r * T)
        price = K * DF * n2 - S * n1
    return price


def _newton_vol(S, K, T, price, r, sigma0, opt_type):
    """IV (десятичная) общим солвером: Ньютон от стартового приближения,
    при неудаче — fallback на brentq. Возвращает None, если IV не существует
    (цена дешевле внутренней стоимости) или не найдена ни одним методом."""
    if S <= 0 or K <= 0 or T <= 0 or price <= 0:
        return None
    intrinsic = max(0.0, S - K) if opt_type == CALL else max(0.0, K - S)
    if price < intrinsic:                      # IV не существует
        return None
    tolerance = 0.000001
    max_iterations = 100
    sigma = sigma0 if (sigma0 and sigma0 > 0) else 0.2
    sigma = max(sigma, 1e-5)
    sqT = math.sqrt(T)
    log_Sk = math.log(S / K)
    for _ in range(max_iterations):
        d1 = (log_Sk + (r + 0.5 * sigma ** 2) * T) / (sigma * sqT)
        d2 = d1 - sigma * sqT
        if opt_type == CALL:
            fx = S * norm.cdf(d1) - K * math.exp(-r * T) * norm.cdf(d2) - price
        else:
            fx = K * math.exp(-r * T) * norm.cdf(-d2) - S * norm.cdf(-d1) - price
        if abs(fx) < 1e-8:                     # сошлись по цене модели
            return sigma
        vega = S * sqT * math.exp(-0.5 * d1 ** 2) / math.sqrt(2 * math.pi)
        if abs(vega) < 1e-12:                  # вега вырождена — шаг бесполезен
            break
        sigma_new = sigma - fx / vega
        if sigma_new <= 0 or not math.isfinite(sigma_new):
            break                              # шаг унёс в отрицательную IV
        if abs(sigma_new - sigma) < tolerance:
            return sigma_new
        sigma = sigma_new
    try:
        return brentq(lambda s: option_price(S, s, K, T, r, opt_type) - price,
                      1e-5, 10.0)
    except ValueError:
        return None


# Расчет IV Метод Ньютона для опциона CALL
def newton_vol_call(S, K, T, C, r, sigma):
    return _newton_vol(S, K, T, C, r, sigma, CALL)


# Расчет IV Метод Ньютона для опциона PUT
def newton_vol_put(S, K, T, P, r, sigma):
    return _newton_vol(S, K, T, P, r, sigma, PUT)


def round_step(price, step, decimals):
    """Округление цены вниз к шагу цены (как в 03MyCloser)."""
    return int(round((price // step) * step, decimals))


def _expiration_of(dataname):
    """datetime экспирации опциона или None, если распознать не удалось."""
    try:
        return _parse_expiration(options_data[dataname]['endExpiration'])
    except (KeyError, TypeError, ValueError):
        return None


def diff_iv(iv_a, iv_b, dataname_a, dataname_b):
    """Разница IV (в п.п.): из волатильности «дальней» ноги вычитается
    волатильность «ближней» ноги — независимо от того, какая нога продана,
    а какая куплена (call или put). Правило порядка ног:
      1) дальше опцион с БОЛЬШИМ страйком;
      2) при равных страйках (календарный спрэд, ноги разных серий) дальше
         опцион СТАРШЕЙ серии (с более поздней датой экспирации).
    Если порядок определить не удалось (нет данных/одинаковые серии),
    возвращается iv_a - iv_b."""
    k_a = options_data.get(dataname_a, {}).get('strikePrice')
    k_b = options_data.get(dataname_b, {}).get('strikePrice')
    if k_a is not None and k_b is not None and k_a != k_b:
        return iv_a - iv_b if k_a > k_b else iv_b - iv_a
    exp_a, exp_b = _expiration_of(dataname_a), _expiration_of(dataname_b)
    if exp_a is not None and exp_b is not None and exp_a.date() != exp_b.date():
        return iv_a - iv_b if exp_a.date() > exp_b.date() else iv_b - iv_a
    return iv_a - iv_b


def leg_mid_iv(m):
    """IV середины спреда ноги: среднее IV сторон ask/bid.
    m — кортеж leg_market: (ask, bid, ask_iv, bid_iv, theor_iv)."""
    return (m[2] + m[3]) / 2


def update_diff_spread(m_a, name_a, m_b, name_b, legs=None, store=True):
    """Diff.spread — разница IV середин спреда ask/bid двух ног (п.п. IV),
    порядок вычитания — тот же, что у diff_iv (дальняя нога минус ближняя).
    Порядок аргументов произвольный: знак определяется name_a/name_b, а не
    позицией в вызове. Это принципиально для initial_offset, который
    считается для КАЖДОЙ ноги отдельно: при прежней сигнатуре (m_sell, m_buy
    + глобальные dataname_sell/dataname_buy) для ноги BUY середины приходили
    в обратном порядке и знак Diff.spread инвертировался. В Open это давало
    min(profit, diff_theor, -|Diff.spread|) — отрицательный «профит» и цель
    ниже рынка (вплоть до цены 0).
    Середина «заражена», если собственная ЖИВАЯ заявка ноги стоит на best
    ask (sell-нога) или best bid (buy-нога): тогда значение невалидно
    (current = None), используется последнее валидное (заморозка).
    Исполненная/снятая заявка заражения не даёт: проверка order_alive —
    иначе рынок, вернувшийся к цене исполненной заявки, замораживал бы
    показатель, хотя ask/bid в этой цене теперь чужие.
    legs — словарь ног движка (для детекции своей заявки) или None
    (предрасчёт без активных заявок); нога ищется по name_a/name_b.
    store — пополнять ли diff_spread_last_valid. False для внутренних
    вызовов initial_offset и предрасчёта: их середина может быть «заражена»
    (детекция без ног не срабатывает), и без store=False последнее валидное
    значение перезаписывалось бы отравленным до того, как заморозка
    сработает в update_diff_spread из compute_targets.
    Возвращает (значение, заморожено): значение — None при первом
    «заражении», когда ещё нет последнего валидного."""
    global diff_spread_current, diff_spread_last_valid, diff_spread_frozen
    frozen = False
    for m, dataname in ((m_a, name_a), (m_b, name_b)):
        leg = None
        if legs is not None:
            if dataname == dataname_sell:
                leg = legs.get('sell')
            elif dataname == dataname_buy:
                leg = legs.get('buy')
        if leg is not None and leg.get('order_id') is not None \
                and leg.get('price_old') is not None and order_alive(leg['order_id']):
            # Своя заявка в лучшей цене: sell-нога стоит на ask,
            # buy-нога — на bid
            if (leg['side'] == side.SIDE_SELL and m[0] == leg['price_old']) \
                    or (leg['side'] == side.SIDE_BUY and m[1] == leg['price_old']):
                frozen = True
    diff_spread_frozen = frozen
    if frozen:
        diff_spread_current = None
        return diff_spread_last_valid, True
    diff_spread = diff_iv(leg_mid_iv(m_a), leg_mid_iv(m_b), name_a, name_b)
    diff_spread_current = diff_spread
    if store:
        diff_spread_last_valid = diff_spread
    return diff_spread, False


def opt_type_of(dataname):
    return CALL if options_data[dataname]['optionSide'] == 'Call' else PUT


def sign_of(opt_type):
    """Знак оффсета: CALL +1, PUT -1."""
    return 1 if opt_type == CALL else -1


def _sigma_of(dataname):
    """Рабочая IV инструмента: из потока котировок, иначе из Alor."""
    ticker = options_data[dataname]['ticker']
    q = new_quotes.get(ticker)
    if q and q.get('implied_volatility'):
        return q['implied_volatility'] / 100
    return options_data[dataname]['volatility'] / 100


def leg_market(dataname):
    """(ask, bid, ask_iv, bid_iv, theor_iv) по ноге или None, если котировок нет."""
    ticker = options_data[dataname]['ticker']
    q = new_quotes.get(ticker)
    if q is None or not q.get('ask') or not q.get('bid'):
        return None
    S, K, T, opt_type = get_option_data_for_calc_price(dataname)
    sigma = _sigma_of(dataname)
    newton = newton_vol_call if opt_type == CALL else newton_vol_put
    ask, bid = q['ask'], q['bid']
    ask_iv = newton(S, K, T, ask, r, sigma) * 100
    bid_iv = newton(S, K, T, bid, r, sigma) * 100
    # Теоретическая IV: сначала биржевая implied_volatility из потока Финам
    # (приходит в _on_new_quotes). Метод Ньютона от теоретической цены —
    # fallback: для глубоких страйков вега мала и Ньютон может расходиться,
    # а смешивание источников для разных ног искажает Diff.theor.
    theor_iv = q.get('implied_volatility') or 0.0
    if theor_iv <= 0:
        theor_price = q.get('theoretical_price') or 0.0
        if theor_price <= 0:
            # Fallback: теоретическая цена из Алор (theorPrice)
            theor_price = options_data.get(dataname, {}).get('theorPrice') or 0.0
        if theor_price > 0:
            theor_iv = newton(S, K, T, theor_price, r, sigma) * 100
    return ask, bid, ask_iv, bid_iv, theor_iv


def leg_iv(dataname, price):
    """IV по цене сделки ноги (метод Ньютона) или ValueError, если не рассчитана."""
    S, K, T, opt_type = get_option_data_for_calc_price(dataname)
    sigma = _sigma_of(dataname)
    newton = newton_vol_call if opt_type == CALL else newton_vol_put
    iv = newton(S, K, T, price, r, sigma)
    if iv is None:
        raise ValueError(f'IV не рассчитана для {dataname} по цене {price}')
    return iv * 100


def positions_quantity(dataname):
    """Количество лотов позиции по тикеру опциона (со знаком)."""
    ticker = dataname.split('.')[1]
    for symbol in _account_data[0]['positions']:
        if ticker == symbol.split('@')[0]:
            try:
                return int(float(_account_data[0]['positions'][symbol]['quantity']))
            except (IndexError, TypeError, ValueError):
                return 0
    return 0


def current_gm():
    """Текущее гарантийное обеспечение GM, % — из хранилища _account_data[0].
    Данные аккаунта обновляются в стрим-потоке _on_account_info."""
    data = _account_data[0]
    equity = data.get('equity') or 0.0
    margin = data.get('margin') or {}

    # GM: для FORTS берём готовый процент из cash['RUB']['GM'],
    # иначе считаем из обеспечения (money_reserved / maintenance_margin) к Equity
    cash_rub = (data.get('cash') or {}).get('RUB') or {}
    gm = cash_rub.get('GM')
    if gm is None:
        go = margin.get('money_reserved') or margin.get('maintenance_margin') or 0.0
        gm = (go / equity) * 100 if equity else 0.0
    return gm


# Ограничение частоты уведомлений о запрете заявок по GM: движок опрашивает
# исполнения/переквоты часто, и без этого окно сообщений забивалось бы копиями.
_gm_block_notice_at = {}
GM_BLOCK_NOTICE_INTERVAL = 5.0  # сек между повторами уведомления по одному опциону


def gm_blocks_order(side_dir, dataname, quantity):
    """True — заявку выставлять нельзя: GM выше limit_gm, а заявка
    увеличивает абсолютное значение позиции по опциону. При превышении лимита
    разрешаются только заявки, сокращающие абсолютную позицию."""
    gm = current_gm()
    if gm <= limit_gm:
        return False
    pos = positions_quantity(dataname)
    delta = quantity if side_dir == side.SIDE_BUY else -quantity
    if abs(pos + delta) <= abs(pos):
        return False   # сокращение позиции — заявка разрешена
    now = monotonic()
    ticker = dataname.split('.')[-1]
    if now - _gm_block_notice_at.get(ticker, 0.0) < GM_BLOCK_NOTICE_INTERVAL:
        return True
    _gm_block_notice_at[ticker] = now
    msg_queue.put(('msg',
                   f'Заявка {_side_name(side_dir)} {ticker} x{quantity} запрещена: '
                   f'GM {gm:.1f}% выше лимита {limit_gm:g}% — разрешены только '
                   f'заявки, сокращающие абсолютное значение позиции'))
    return True


class Entry:
    """Позиция в инвентаре FIFO: количество (со знаком) и значение (цена/IV)."""
    __slots__ = ('quantity', 'price')

    def __init__(self, quantity, price):
        self.quantity = quantity
        self.price = price


class FIFO:
    """Учёт позиций по FIFO: входы закрывают противоположные по знаку записи
    инвентаря, остаток хранится в self.inventory (deque из Entry)."""

    def __init__(self, entries):
        self.inventory = deque()
        for e in entries:
            q, p = e.quantity, e.price
            if q == 0 or p is None or (isinstance(p, float) and math.isnan(p)):
                continue
            if q > 0:
                while q > 0 and self.inventory and self.inventory[0].quantity < 0:
                    first = self.inventory[0]
                    if first.quantity + q <= 0:
                        q += first.quantity
                        self.inventory.popleft()
                    else:
                        first.quantity += q
                        q = 0
                if q > 0:
                    self.inventory.append(Entry(q, p))
            else:
                while q < 0 and self.inventory and self.inventory[0].quantity > 0:
                    first = self.inventory[0]
                    if first.quantity + q >= 0:
                        first.quantity += q
                        q = 0
                    else:
                        q += first.quantity
                        self.inventory.popleft()
                if q < 0:
                    self.inventory.append(Entry(q, p))


def _normalize_trades_df(df):
    df = df.copy()
    if df.empty:
        return df
    df['datetime'] = pd.to_datetime(df['datetime'], format='%d.%m.%Y %H:%M:%S', errors='coerce')
    for column in ['strike', 'volume', 'price', 'value', 'volatility']:
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors='coerce')
    return df


def refresh_trades():
    """Перечитывает CSV в кэш активных сделок и добавляет сделки из потока,
    которых в файле ещё нет (дедупликация по trade_id). При ошибке чтения
    (файл занят записью другой программы) оставляет прежний кэш."""
    global _trades_df_cache
    try:
        df = pd.read_csv(TRADES_CSV, sep=';', encoding='utf-8')
    except FileNotFoundError:
        df = pd.DataFrame(columns=TRADES_COLUMNS)
    except (PermissionError, OSError) as e:
        logger.warning(f'CSV занят, используем прежний кэш: {e}')
        return
    except Exception as e:
        logger.error(f'Ошибка чтения {TRADES_CSV}: {e}')
        return
    df = _normalize_trades_df(df)
    with _trades_lock:
        known = set(df['trade_id'].astype(str)) if 'trade_id' in df.columns else set()
        fresh = [r for r in _stream_trades if str(r['trade_id']) not in known]
        _stream_trades.clear()          # добавленные сейчас или отфильтрованные — больше не нужны
        if fresh:
            extra = _normalize_trades_df(pd.DataFrame(fresh, columns=TRADES_COLUMNS))
            if not extra.empty:
                df = pd.concat([df, extra], ignore_index=True)
        _trades_df_cache = df
    logger.debug(f'История сделок обновлена: {len(_trades_df_cache)} записей')


def get_trades_df():
    """DataFrame сделок: содержимое CSV + свежие сделки из потока."""
    with _trades_lock:
        df = _trades_df_cache.copy()
        if _stream_trades:
            known = set(df['trade_id'].astype(str)) if 'trade_id' in df.columns else set()
            fresh = [r for r in _stream_trades if str(r['trade_id']) not in known]
            if fresh:
                extra = _normalize_trades_df(pd.DataFrame(fresh, columns=TRADES_COLUMNS))
                if not extra.empty:
                    df = pd.concat([df, extra], ignore_index=True)
    return df


def get_trades_all_df():
    """Полная история — тот же источник (CSV ведёт внешняя программа)."""
    return get_trades_df()


# ----------------------------------------------------------------------------
# Эффективная IV позиции (FIFO: клиринговый лот + сделки текущей сессии)
# ----------------------------------------------------------------------------
_settlement_cache = {}  # ticker -> (expires_at, settle_date, settle_price)
_underlying_settle_cache = {}  # (ticker, date) -> цена клиринга базового актива
_eff_iv_source = {}  # dataname -> (источник, детали) eff_iv
_eff_iv_cache = {}  # dataname -> (monotonic, eff_iv) последняя валидная
_pos_log = {}  # dataname -> последняя залогированная позиция


def _note_position(dataname, pos):
    # Записать позицию при её изменении (диагностика в логе)
    if _pos_log.get(dataname) != pos:
        _pos_log[dataname] = pos
        logger.info(f'позиция {dataname}: {pos:g}')


def _note_eff_source(dataname, source, details=''):
    """Записать eff_iv при смене источника или деталей (диагностика)."""
    key = (source, details)
    if _eff_iv_source.get(dataname) != key:
        _eff_iv_source[dataname] = key
        logger.info(f'eff_iv {dataname}: источник {source}{details}')


def _cache_eff_iv(dataname, iv):
    """Запомнить последнюю валидную eff_iv ноги."""
    if iv and iv > 0:
        _eff_iv_cache[dataname] = (monotonic(), float(iv))


def _cached_eff_iv(dataname):
    """Последняя валидная eff_iv, если она ещё не устарела."""
    item = _eff_iv_cache.get(dataname)
    if item is not None and monotonic() - item[0] <= EFF_IV_ZERO_TTL:
        return item[1]
    return None


def _get_json(url, params, timeout=15):
    """GET-запрос к MOEX ISS с таймаутом."""
    response = get_session().get(url, params=params, timeout=timeout)
    response.raise_for_status()
    return response.json()


def _iss_history(url, columns, params):
    """Последняя страница истории MOEX ISS (ISS отдаёт её страницами по 100)."""
    request_params = {
        'iss.meta': 'off',
        'iss.only': 'history,history.cursor',
        f'history.columns': columns,
        **params,
    }
    response = _get_json(url, request_params)
    data = response['history']
    rows = [dict(zip(data['columns'], row)) for row in data['data']]

    cursor = response.get('history.cursor', {}).get('data', [[0, 0, 100]])[0]
    total, page_size = int(cursor[1]), int(cursor[2])
    if total > page_size:  # нужны последние строки, а не первая страница
        request_params['start'] = max(0, total - page_size)
        response = _get_json(url, request_params)
        data = response['history']
        rows = [dict(zip(data['columns'], row)) for row in data['data']]
    return rows


def _last_settlement(secid, market, now=None):
    """Дата и расчётная цена последнего завершённого клиринга."""
    now = (now or datetime.now(MSK)).astimezone(MSK)
    last_day = now.date() if now.time() >= CLEARING_TIME else now.date() - timedelta(days=1)
    url = f'{ISS}/history/engines/futures/markets/{market}/securities/{secid}.json'
    rows = _iss_history(url, 'TRADEDATE,SETTLEPRICE', {
        'from': (last_day - timedelta(days=365)).isoformat(),
        'till': last_day.isoformat(),
    })
    rows = [
        row for row in rows
        if row.get('SETTLEPRICE') not in (None, '')
        and date.fromisoformat(row['TRADEDATE']) <= last_day
    ]
    if not rows:
        raise LookupError(f'Нет расчётной цены для {secid} ({market})')
    row = max(rows, key=lambda item: item['TRADEDATE'])
    return date.fromisoformat(row['TRADEDATE']), float(row['SETTLEPRICE'])


def settlement_info(ticker):
    """Дата и цена последнего клиринга; кэш до следующего клиринга (23:50)."""
    now = datetime.now(MSK)
    cached = _settlement_cache.get(ticker)
    if cached is not None and cached[0] > now:
        return cached[1], cached[2]
    try:
        settle_date, settle_price = _last_settlement(ticker, 'options', now)
    except Exception as e:
        logger.warning(f'Не удалось получить расчётную цену {ticker}: {e}')
        _settlement_cache[ticker] = (now + timedelta(minutes=5), None, None)
        return None, None
    clear_today = datetime.combine(now.date(), CLEARING_TIME, tzinfo=MSK)
    expires = clear_today if now < clear_today else clear_today + timedelta(days=1)
    _settlement_cache[ticker] = (expires, settle_date, settle_price)
    return settle_date, settle_price


def underlying_settlement(base_ticker, target_date):
    """Цена клиринга базового актива на дату клиринга опциона."""
    if not base_ticker:
        return None
    base_ticker = str(base_ticker).split('@')[0]
    key = (base_ticker, target_date)
    if key in _underlying_settle_cache:
        return _underlying_settle_cache[key]
    try:
        now = datetime.combine(target_date, time(23, 55), tzinfo=MSK)
        settle_date, settle_price = _last_settlement(base_ticker, 'forts', now)
        price = settle_price if settle_date == target_date else None
    except Exception as e:
        logger.warning(f'Не удалось получить цену клиринга БА {base_ticker} на {target_date}: {e}')
        price = None
    _underlying_settle_cache[key] = price
    return price


def clearing_iv(dataname, settle_date, settle_price):
    """IV опциона по цене клиринга на момент клиринга."""
    if not settle_price or settle_price <= 0:
        return None
    info = options_data[dataname]
    K = float(info['strikePrice'])
    exp_dt = _parse_expiration(info['endExpiration'])
    days = (exp_dt.date() - settle_date).days
    T = max(days / 365, 1 / (365 * 24 * 3600))
    opt_type = CALL if info['optionSide'] == 'Call' else PUT
    S = underlying_settlement(info.get('base_asset_ticker'), settle_date)
    if not S:
        # Нет цены клиринга БА — честно уходим в fallback, чтобы не
        # подмешивать текущую S и не получать «плавающую» eff_iv
        return None
    sigma0 = float(info.get('volatility') or 50.0) / 100
    try:
        iv = (newton_vol_call if opt_type == CALL else newton_vol_put)(
            S, K, T, settle_price, r, sigma0)
    except Exception:
        return None
    return iv * 100 if iv and iv > 0 else None


def session_trades(ticker, cutoff):
    """Сделки текущей торговой сессии по тикеру (после последнего клиринга)."""
    df = get_trades_df()
    if df.empty or 'ticker' not in df.columns:
        return []
    df = df[df['ticker'] == ticker].copy()
    if df.empty:
        return []
    df = df[df['datetime'] > cutoff]
    if 'trade_id' in df.columns:
        df['trade_id'] = df['trade_id'].astype(str)
        df = df.sort_values(['datetime', 'trade_id'])
    else:
        df = df.sort_values('datetime')
    trades = []
    for _, row in df.iterrows():
        try:
            quantity = float(row['volume'])
            price = float(row['price'])
        except (TypeError, ValueError):
            continue
        if not math.isfinite(quantity) or not math.isfinite(price):
            continue
        if row['operation'] == 'Продажа':
            quantity = -quantity
        try:
            volatility = float(row['volatility'])
        except (TypeError, ValueError):
            volatility = 0.0
        if not math.isfinite(volatility) or volatility <= 0:
            volatility = 0.0
        trades.append({'quantity': quantity, 'price': price, 'volatility': volatility})
    return trades


def theoretical_iv(dataname):
    """IV теоретической цены отсутствующей в портфеле ноги.

    Сначала берём биржевую implied_volatility из потока Финам
    (_on_new_quotes): она приходит всегда и не зависит от стакана, тогда как
    leg_market требует обе стороны ask и bid и при пустой стороне возвращает
    None. Затем — IV из leg_market (теоретическая цена через Ньютон), и лишь
    в последнюю очередь — снапшот volatility из справки Алор."""
    ticker = options_data.get(dataname, {}).get('ticker')
    q = new_quotes.get(ticker) if ticker else None
    if q and q.get('implied_volatility') and q['implied_volatility'] > 0:
        return float(q['implied_volatility'])
    try:
        m = leg_market(dataname)
        if m is not None and m[4] and m[4] > 0:
            return float(m[4])
    except Exception:
        pass
    try:
        return float(options_data[dataname]['volatility'])
    except (KeyError, TypeError, ValueError):
        return 0.0


def journal_iv(dataname, pos, qty_in=None):
    """IV позиции, открытой в текущей сессии, по журналу сделок."""
    ticker = dataname.split('.')[1]
    try:
        open_dt, open_price, iv = calculate_open_data_open_price_open_iv(
            ticker, pos, df=get_trades_df())
        if iv and iv > 0:
            details = f', Q={pos:g}, OpenIV={iv:.2f}'
            if qty_in is not None:
                details += f', Qвх={qty_in:g}'
            if open_dt is not None:
                details += f', OpenDate={open_dt}'
            if open_price is not None:
                details += f', OpenPrice={open_price:g}'
            _note_eff_source(dataname, 'journal', details)
            _cache_eff_iv(dataname, iv)
            return float(iv)
    except Exception as e:
        logger.warning(f'Не удалось вычислить OpenIV для {ticker}: {e}')
    _note_eff_source(dataname, 'theoretical (journal failed)', f', Q={pos:g}')
    return theoretical_iv(dataname)


def _trade_iv(dataname, trade, iv_clr=None):
    """IV сделки из журнала; при отсутствии — клиринговая или текущая."""
    iv = trade['volatility']
    if iv and iv > 0:
        return iv
    if iv_clr is not None and iv_clr > 0:
        return iv_clr
    try:
        iv = leg_iv(dataname, trade['price'])
        return float(iv) if iv and iv > 0 else theoretical_iv(dataname)
    except Exception:
        return theoretical_iv(dataname)


def fifo_remaining_iv(dataname, qty_in, iv_clr, trades, pos):
    """IV оставшихся лотов по FIFO.

    Стартовая позиция — клиринговая (qty_in, iv_clr). Сделки текущей сессии
    закрывают самые старые лоты; если сделка больше позиции, остаток
    открывает новый лот в противоположную сторону. В конце IV оставшихся
    лотов усредняется по их количеству.

    :return: (eff_iv, lots) или (None, lots) при расхождении с pos.
    """
    lots = deque()
    if qty_in and iv_clr is not None and iv_clr > 0:
        lots.append({'quantity': qty_in, 'iv': iv_clr,
                     'price': None, 'source': 'clearing'})
    for trade in trades:
        q = trade['quantity']
        if not q:
            continue
        # Сделка противоположна текущей позиции — закрываем старые лоты.
        while q and lots and (lots[0]['quantity'] > 0) != (q > 0):
            lot = lots[0]
            closed = min(abs(q), abs(lot['quantity']))
            if lot['quantity'] > 0:
                lot['quantity'] -= closed
                q += closed
            else:
                lot['quantity'] += closed
                q -= closed
            if abs(lot['quantity']) < 1e-9:
                lots.popleft()
        # Остаток сделки открывает новый лот (добавление или переворот).
        if abs(q) > 1e-9:
            lots.append({'quantity': q,
                         'iv': _trade_iv(dataname, trade, iv_clr),
                         'price': trade['price'], 'source': 'trade'})
    total = sum(lot['quantity'] for lot in lots)
    if abs(total) < 1e-9 or abs(total - pos) > 1e-6:
        return None, lots
    numerator = sum(lot['quantity'] * lot['iv'] for lot in lots)
    eff_iv = numerator / total
    return (eff_iv if eff_iv > 0 else None), lots


def _lots_details(lots):
    """Краткое описание оставшихся лотов для лога."""
    parts = []
    for lot in lots:
        price = f" @{lot['price']:g}" if lot['price'] is not None else ''
        parts.append(f"{lot['quantity']:g}×{lot['iv']:.2f}{price} ({lot['source']})")
    return ', '.join(parts)


def effective_iv_safe(dataname, pos):
    """Эффективная IV ноги по FIFO оставшихся лотов.

    - позиция отсутствует -> актуальная IV (theoretical_iv: биржевая
      implied_volatility из потока Финам, затем теоретическая цена, затем
      снапшот Алор); кэш — только если актуальной IV нет;
    - есть позиция -> клиринговый лот (Qвх, IVкл) + сделки текущей сессии;
      сделки закрывают самые старые лоты, остаток открывает новый лот;
      eff_iv = средневзвешенная IV оставшихся лотов.
    """
    if not dataname or dataname not in options_data:
        return 0.0
    if not pos:
        # Отсутствующая позиция: всегда берём актуальную IV без задержки —
        # иначе ещё EFF_IV_ZERO_TTL секунд отдавалась бы IV закрытой позиции.
        iv = theoretical_iv(dataname)
        if iv and iv > 0:
            _note_eff_source(dataname, 'theoretical (no position)', f', Q={pos:g}')
            return iv
        cached = _cached_eff_iv(dataname)
        if cached is not None:
            _note_eff_source(dataname, 'cached (Q=0)', f', IV={cached:.2f}')
            return cached
        return iv

    ticker = dataname.split('.')[1]
    settle_date, settle_price = settlement_info(ticker)
    if settle_date is None:
        return journal_iv(dataname, pos)

    cutoff = datetime.combine(settle_date, CLEARING_TIME)  # как datetime в CSV (МСК, naive)
    trades = session_trades(ticker, cutoff)
    qty_in = pos - sum(trade['quantity'] for trade in trades)

    iv_clr = clearing_iv(dataname, settle_date, settle_price)
    if iv_clr is None and abs(qty_in) > 1e-9:
        if not settle_price:
            return journal_iv(dataname, pos, qty_in)
        _note_eff_source(dataname, 'fallback (clearing IV is None)',
                         f', Q={pos:g}, Qвх={qty_in:g}')
        # Редкий fallback: пересчёт по эффективной цене текущей моделью
        effective_price = (
            qty_in * settle_price + sum(trade['quantity'] * trade['price'] for trade in trades)
        ) / pos
        try:
            iv = leg_iv(dataname, effective_price)
            return float(iv) if iv and iv > 0 else theoretical_iv(dataname)
        except Exception as e:
            logger.warning(f'Не удалось вычислить eff_iv для {dataname}: {e}')
            return theoretical_iv(dataname)

    eff_iv, lots = fifo_remaining_iv(dataname, qty_in, iv_clr, trades, pos)
    if eff_iv is not None and eff_iv > 0:
        _cache_eff_iv(dataname, eff_iv)
        details = f', Q={pos:g}, Qвх={qty_in:g}, сделок={len(trades)}'
        if iv_clr is not None:
            details += f', Pкл={settle_price:g}, IVкл={iv_clr:.2f}'
        details += f', лотов={len(lots)} [{_lots_details(lots)}], eff_iv={eff_iv:.2f}'
        _note_eff_source(dataname, 'fifo', details)
        return eff_iv

    _note_eff_source(dataname, 'theoretical (fifo failed)', f', Q={pos:g}')
    return theoretical_iv(dataname)


def effective_position_diff():
    """(Diff.eff.position, eff_iv sell, eff_iv buy, обе позиции реальны).

    Для отсутствующей в портфеле ноги берётся IV теоретической цены, поэтому
    Diff.eff.position можно оценить ещё до появления позиции.
    """
    global diff_position_current
    if not dataname_sell or not dataname_buy:
        return None, 0.0, 0.0, False
    pos_sell = positions_quantity(dataname_sell)
    pos_buy = positions_quantity(dataname_buy)
    _note_position(dataname_sell, pos_sell)
    _note_position(dataname_buy, pos_buy)
    eff_sell = effective_iv_safe(dataname_sell, pos_sell)
    eff_buy = effective_iv_safe(dataname_buy, pos_buy)
    if not eff_sell or not eff_buy:
        return None, eff_sell, eff_buy, False
    diff = diff_iv(eff_sell, eff_buy, dataname_sell, dataname_buy)
    diff_position_current = diff   # для записи в JSON индикатора
    return diff, eff_sell, eff_buy, bool(pos_sell and pos_buy)


def _trade_datetime(ts):
    """Время сделки в формате CSV ('д.м.ГГГГ ЧЧ:ММ:СС')."""
    if hasattr(ts, 'seconds'):
        return datetime.fromtimestamp(ts.seconds + getattr(ts, 'nanos', 0) / 1e9) \
            .strftime('%d.%m.%Y %H:%M:%S')
    if isinstance(ts, datetime):
        return ts.strftime('%d.%m.%Y %H:%M:%S')
    return datetime.now().strftime('%d.%m.%Y %H:%M:%S')


def _register_trade(trade, size, price):
    """Сделка из потока Finam -> в кэш активных сделок + перечитывание CSV."""
    try:
        symbol = next((sym for sym, o in order_dict.items()
                       if o.get('order_id') == trade.order_id), None)
        if not symbol:
            # Сделка может прийти раньше заявки или по заявке, которой нет
            # в order_dict (например, ручной). В AccountTrade есть symbol.
            symbol = getattr(trade, 'symbol', '') or ''
        ticker = symbol.split('@')[0] if symbol else ''
        dataname = next((d for d, v in options_data.items() if v['ticker'] == ticker), None)
        info = options_data.get(dataname, {})
        vol = None
        if dataname is not None:
            try:
                vol = round(leg_iv(dataname, price), 2)
            except Exception:
                vol = None
        expdate = ''
        if info.get('endExpiration'):
            try:
                expdate = _parse_expiration(info['endExpiration']).strftime('%d.%m.%Y')
            except ValueError:
                pass
        row = {
            'datetime': _trade_datetime(trade.timestamp),
            'trade_id': str(trade.trade_id),
            'order_id': str(trade.order_id),
            'option_base': info.get('base_asset_ticker', ''),
            'ticker': ticker,
            'option_type': 'C' if info.get('optionSide', '') == 'Call'
                           else ('P' if info.get('optionSide', '') == 'Put' else ''),
            'strike': info.get('strikePrice', ''),
            'expdate': expdate,
            'operation': 'Купля' if trade.side == side.SIDE_BUY else 'Продажа',
            'volume': size,
            'price': price,
            'value': price * size,
            'volatility': vol if vol is not None else 0.0,
        }
        with _trades_lock:
            _stream_trades.append(row)
        # Кэш CSV не перечитываем на каждую сделку: файл подхватит
        # плановое обновление по таймеру (TRADES_REFRESH_MS).
    except Exception as e:
        logger.error(f'Ошибка регистрации сделки в истории: {e}')

# ----------------------------------------------------------------------------
# Блок 5. Заявки и утилиты состояния
# ----------------------------------------------------------------------------
def place_order(side_dir, symbol, quantity, limit_price):
    try:
        st = fp_provider.call_function(
            fp_provider.orders_stub.PlaceOrder,
            Order(account_id=account_id, symbol=symbol,
                  quantity=Decimal(value=str(quantity)), side=side_dir,
                  type=OrderType.ORDER_TYPE_LIMIT,
                  limit_price=Decimal(value=str(limit_price)),
                  client_order_id=next_client_order_id()))
        if st is None:
            logger.error('PlaceOrder вернул None')
            return None
        logger.info(f'Заявка {st.order_id} статус {st.status}')
        return st.order_id
    except Exception as e:
        logger.error(f'Ошибка размещения заявки: {e}')
        return None


def get_cancel_order(account_id_, order_id):
    st = fp_provider.call_function(fp_provider.orders_stub.CancelOrder,
                                   CancelOrderRequest(account_id=account_id_, order_id=order_id))
    if st is None:
        # Биржа отклонила отмену (например, заявка уже исполнена/снята) —
        # это не ошибка учёта, просто нечего отменять.
        logger.info(f'Отмена заявки {order_id} отклонена биржей (вероятно, уже неактивна)')
        return None
    logger.info(f'Отмена заявки {order_id}, статус {st.status}')
    return st.status


def order_alive(order_id):
    """True, если заявку ещё имеет смысл отменять (активна или данных о ней нет)."""
    o = order_dict_order(order_id)
    if o is None:
        return True   # данных нет — пробуем отменить (безопаснее)
    return (o['remaining_quantity'] > 0
            and o['status'] in (OrderStatus.ORDER_STATUS_NEW,
                                OrderStatus.ORDER_STATUS_PARTIALLY_FILLED,
                                OrderStatus.ORDER_STATUS_PENDING_NEW,
                                OrderStatus.ORDER_STATUS_WAIT))


def active_order(symbol, side_dir):
    """Активная заявка: статус NEW или PARTIALLY_FILLED (или на пути к ним),
    объём не исполнен полностью."""
    o = order_dict.get(symbol)
    if o is None or o['side'] != side_dir or o['remaining_quantity'] <= 0:
        return None
    if o['status'] in (OrderStatus.ORDER_STATUS_NEW,
                       OrderStatus.ORDER_STATUS_PARTIALLY_FILLED,
                       OrderStatus.ORDER_STATUS_PENDING_NEW,
                       OrderStatus.ORDER_STATUS_WAIT):
        return o
    return None


def cancel_active(symbol, side_dir):
    o = active_order(symbol, side_dir)
    if o:
        try:
            get_cancel_order(account_id, o['order_id'])
            return o['order_id']
        except Exception as e:
            logger.error(f'Ошибка отмены заявки: {e}')
    return None


def build_legs():
    """Словарь ног {'sell': {...}, 'buy': {...}}. Доступ по ключам:
    legs['sell'], legs['buy'] — НЕ распаковывать в переменные, ключи станут строками."""
    if dataname_sell not in options_data or dataname_buy not in options_data:
        raise ValueError(f'Нет данных опционов: sell={dataname_sell!r}, buy={dataname_buy!r}')
    legs = {}
    for name, dataname in (('sell', dataname_sell), ('buy', dataname_buy)):
        info = options_data[dataname]
        legs[name] = {
            'dataname': dataname,
            'symbol': f"{info['ticker']}@RTSX",
            'side': side.SIDE_SELL if name == 'sell' else side.SIDE_BUY,
            'step': int(float(info['minstep'])),
            'decimals': int(info['decimals']),
            'opt_type': opt_type_of(dataname),
            'order_id': None,
            'order_ids': [],
            'price_old': None,
            'qty_placed': 0,
            'logged': 0,
        }
    return legs


# ----------------------------------------------------------------------------
# Блок 6. Движок: обе заявки → встречная от исполненной IV
# ----------------------------------------------------------------------------
def effective_profit(diff_theor, diff_spread=None, mode=None, profit=None,
                     theor=None, spread=None):
    """Профит для расчёта таргет-цен, п.п. IV. Галки Th и Sp независимы:
    Th добавляет в выборку Diff.theor, Sp — Diff.spread (при «заражении»
    середины — последнее валидное значение; недоступное в выборку не
    попадает). Правило выбора: Open — наименьшее из выборки (Профит, Th, Sp),
    Close — наибольшее; Waiting — выбранный Профит. Аргументы mode/profit/
    theor/spread по умолчанию берутся из глобального состояния движка;
    предрасчёт передаёт их явно — из набора выбранного режима."""
    if mode is None:
        mode = applied_mode
    if profit is None:
        profit = expected_profit
    if theor is None:
        theor = theor_flag
    if spread is None:
        spread = spread_flag
    values = [profit]
    if theor and diff_theor is not None:
        values.append(diff_theor)
    if spread:
        d = diff_spread if diff_spread is not None else diff_spread_last_valid
        if d is not None:
            values.append(d)
    if mode == 'Close':
        return max(values)
    if mode == 'Open':
        return min(values)
    return profit



def initial_offset(own, other, own_side, legs=None, mode=None, profit=None,
                   theor=None, spread=None, diff_spread=None):
    """Оффсет в п.п. IV для фазы обеих заявок. Применяется правило выбора
    (см. effective_profit): независимые галки — Th добавляет в выборку
    Diff.theor, Sp — Diff.spread (при заражении — последнее валидное);
    Open — наименьшее из выборки, Close — наибольшее. Аргументы mode/profit/
    theor/spread по умолчанию берутся из глобального состояния движка
    (applied_mode / expected_profit / theor_flag / spread_flag) — так движок
    вызывает функцию без явных аргументов; предрасчёт передаёт их явно —
    из набора выбранного режима.
    diff_spread — готовое значение Diff.spread, посчитанное ОДИН раз на пару
    (compute_targets / предрасчёт) и передаваемое обеим ногам. Пересчёт
    внутри функции давал для ноги BUY инвертированный знак. Если не передано
    (прямой вызов), значение считается здесь с явными именами ног —
    от порядка аргументов знак не зависит."""
    if mode is None:
        mode = applied_mode
    if profit is None:
        profit = expected_profit
    if theor is None:
        theor = theor_flag
    if spread is None:
        spread = spread_flag
    s = sign_of(opt_type_of(own))
    if theor or spread:
        m_own, m_other = leg_market(own), leg_market(other)
        if m_own is None or m_other is None:
            return s * profit
        diff_theor = diff_iv(m_own[4], m_other[4], own, other)
        if spread and diff_spread is None:
            diff_spread = update_diff_spread(m_own, own, m_other, other,
                                             legs, store=False)[0]
        return s * effective_profit(diff_theor, diff_spread, mode, profit, theor, spread)
    return s * profit



def tighten_auto_profit(profit, mode=None):
    """Поджатие таргет-цен (только Auto): после успешной пары Profit open
    опускается до фактического Profit сделки, если текущий Profit open выше,
    а Profit close поднимается до него, если текущий Profit close ниже.
    Так котировщик выставляет заявки по лучшим ценам. mode — режим, в котором
    котировалась пара (снимок на момент расчёта таргетов). Результат
    ограничивается жёсткой границей P ∓ Sel (clamp_profit), поэтому Profit
    open не уйдёт выше P - Sel, а Profit close — ниже P + Sel (Profit остаётся
    снаружи запрещённой зоны [P - Sel, P + Sel]).
    Возвращает ('Open'|'Close', новое значение) или None, если изменений нет."""
    global expected_profit, expected_profit_open, expected_profit_close
    if mode is None:
        mode = applied_mode
    if profit is None or active_mode(None) != 'Auto' or mode is None:
        return None
    profit = max(-20.0, min(20.0, round(profit, 2)))
    profit = round(clamp_profit(mode, profit), 2)
    if mode == 'Open' and expected_profit_open > profit:
        expected_profit_open = profit
        expected_profit = profit          # активный Profit режима Open
        return 'Open', profit
    if mode == 'Close' and expected_profit_close < profit:
        expected_profit_close = profit
        expected_profit = profit          # активный Profit режима Close
        return 'Close', profit
    return None


class QuoterEngine:
    def __init__(self, legs):
        self.legs = legs
        # Счётчик продолжается с прошлого запуска («Старт» после «Стоп»),
        # чтобы суммарно исполнить не больше lot_count циклов. Обнуляется
        # только при смене инструмента ноги (см. on_instrument_changed).
        self.counter = trade_counter
        # Profit последней успешной пары — для поджатия таргет-цен в Auto
        self.last_pair_profit = None
        self.last_pair_mode = None
        # Время последнего обновления панели таргетов в состоянии ожидания
        self._last_panel_time = 0.0

    def say(self, text): msg_queue.put(('msg', str(text)))
    def set_led(self, color): msg_queue.put(('led', color))
    def set_status(self, text): msg_queue.put(('status', text))

    def session_active(self):
        try:
            return schedule.trade_session(datetime.now(ZoneInfo('Europe/Moscow'))) is not None
        except Exception:
            return True

    def wait_session(self):
        market_dt = datetime.now(ZoneInfo('Europe/Moscow'))
        attempt = 0
        while attempt < 10 and running:
            session = schedule.trade_session(market_dt)
            if session is None:
                self.say('Ожидание начала торговой сессии...')
                sleep(3)
                market_dt = datetime.now(ZoneInfo('Europe/Moscow'))
                attempt += 1
            else:
                self.say(f'Торговая сессия: {session.time_begin} - {session.time_end}')
                return True
        return False

    def refresh_signal_values(self):
        """Обновить Diff.theor, Diff.spread и Diff.eff.position вне торговых
        фаз (Waiting, пауза между циклами). Обязательно для сигнала Auto:
        в Waiting compute_targets не вызывается, а предрасчёт GUI обновляет
        значения только при остановленном движке — без этого обновления
        сигнал застыл бы на момент ухода в Waiting и условие никогда не
        сработало бы.
        Заявок в Waiting нет (cleanup сделан), «заражение» невозможно —
        серединам разрешаем пополнять last_valid."""
        m_sell, m_buy = leg_market(dataname_sell), leg_market(dataname_buy)
        if m_sell is None or m_buy is None:
            return
        global diff_theor_current
        diff_theor_current = diff_iv(m_sell[4], m_buy[4], dataname_sell, dataname_buy)
        update_diff_spread(m_sell, dataname_sell, m_buy, dataname_buy,
                           self.legs)   # store=True — свежий last_valid
        effective_position_diff()   # обновить diff_position_current для сигнала
        write_quoter_json()   # обновить файл индикатора

    def refresh_targets_panel(self, min_interval=0.9):
        """Пересчитать и показать таргет-цены БЕЗ выставления заявок.
        Нужен в состояниях ожидания Auto (Waiting, ожидание применения режима,
        исчерпанные циклы), где run_pair() не вызывается: иначе панель
        SELL/BUY замирала на последних значениях, хотя котировки меняются.
        emit_panel только публикует снимок в GUI — заявки не трогаются.
        min_interval — не чаще одного пересчёта в N секунд (ветка ожидания
        применения режима крутится с шагом 0.2 с)."""
        now = monotonic()
        if now - self._last_panel_time < min_interval:
            return
        self._last_panel_time = now
        try:
            tg = self.compute_targets()
        except Exception as e:
            logger.warning(f'Предрасчёт таргетов пропущен: {e}')
            return
        if tg is not None:
            self.emit_panel(tg)

    def wait_signal(self):
        """Ожидание выхода из промежуточной зоны Auto (Waiting): пока ни
        условие Open (величина Diff.theor/Diff.spread с включённой галкой
        Th/Sp ниже (Diff.eff.position - Sel.profit / 2)), ни условие Close
        (выше (Diff.eff.position + Sel.profit / 2)) не выполнено, заявки
        не выставляются. Пороги симметричны относительно Diff.eff.position
        (по половине Sel.profit в каждую сторону).
        На каждой итерации обновляет Diff.theor/Diff.spread и
        Diff.eff.position (refresh_signal_values). Вызывается из run() на
        старте, при уходе в Waiting из торговых циклов и при ожидании новой
        торговой задачи."""
        self.refresh_signal_values()
        if not auto_waiting():
            return
        set_trading_mode_label('Waiting')
        self.set_led('yellow')    # Waiting: движок работает, заявки не выставляются
        self.say('Auto: Waiting — Diff.theor/Diff.spread в промежуточной зоне '
                 '(Diff.eff.position ± Sel.profit / 2), ожидание')
        self.refresh_targets_panel()   # сразу показать текущие цели
        while running and auto_waiting():
            self.refresh_signal_values()
            self.refresh_targets_panel()   # цели следуют за котировками
            sleep(1)
        if not running or auto_waiting():
            return
        # Ждём, пока GUI (check_auto_signal -> set_mode) применит режим:
        # пересоберёт ноги и обнулит счётчик, иначе движок начнёт торговлю
        # ногами и счётчиком прошлого режима (GUI опрашивает сигнал раз в 2 сек
        # + дебаунс). Если сигнал успел вернуться в Waiting — выходим: run()
        # снова вызовет wait_signal, и движок продолжит ждать, а не начнёт
        # пару вслепую.
        while running and not auto_waiting() and auto_mode_pending():
            sleep(0.1)
        if running and active_mode(None) == 'Auto' and not auto_waiting() \
                and not auto_mode_pending():
            self.say(f'Auto: сработало условие — режим {applied_mode}')

    def idle_auto(self):
        """Auto: число циклов текущей торговой задачи исполнено. Движок
        остаётся жив (finish() не вызывается): при смене сигнала GUI применит
        новый режим и обнулит счётчик пар — циклы продолжатся в нём.
        Пока ждём, обновляем Diff.theor/Diff.spread, чтобы переход в Waiting
        распознавался сразу, а не по застывшим значениям."""
        self.set_led('yellow')
        self.say(f'Auto: исполнено {self.counter} из {lot_count} пар — '
                 f'ожидание смены сигнала')
        self.refresh_targets_panel()   # сразу показать текущие цели
        while running and self.counter >= lot_count:
            if auto_waiting():
                self.wait_signal()   # счётчик обнулит set_mode при сработке условия
                continue
            if active_mode(None) != 'Auto':
                return
            self.refresh_signal_values()
            self.refresh_targets_panel()   # цели следуют за котировками
            sleep(1)

    def cleanup(self):
        cancelled = False
        for leg in self.legs.values():
            if leg['order_id'] is not None and order_alive(leg['order_id']):
                try:
                    get_cancel_order(account_id, leg['order_id'])
                    cancelled = True
                    self.say(f'Заявка {leg["symbol"]} снята: {leg["order_id"]}')
                except Exception as e:
                    logger.error(f'Ошибка отмены заявки: {e}')
            leg['order_id'] = None
            leg['price_old'] = None
            leg['qty_placed'] = 0
        if cancelled:
            # Активных заявок не осталось — жёлтый до следующей постановки
            self.set_led('yellow')

    def leg_filled(self, leg):
        """Суммарное исполнение по всем заявкам ноги: (лоты, средневзвешенная цена)."""
        total, price_sum = 0, 0.0
        for oid in leg['order_ids']:
            fi = fill_info(oid)
            if fi:
                total += fi[0]
                price_sum += fi[0] * fi[1]
        return (total, price_sum / total) if total > 0 else None

    def log_new_trades(self):
        for leg_name, leg in self.legs.items():
            for oid in leg['order_ids']:
                entry = trade_dict.get(oid)
                if not entry:
                    continue
                while len(entry['trades']) > leg.get('logged', 0):
                    t = entry['trades'][leg['logged']]
                    leg['logged'] += 1
                    self.say(f"Сделка {leg_name.upper()} {leg['symbol']}: "
                             f"{t['side']} {t['size']} лотов по {t['price']}")

    def compute_targets(self):
        m_sell, m_buy = leg_market(dataname_sell), leg_market(dataname_buy)
        if m_sell is None or m_buy is None:
            return None
        ask_sell, bid_sell, ask_iv_sell, bid_iv_sell, theor_iv_sell = m_sell
        ask_buy, bid_buy, ask_iv_buy, bid_iv_buy, theor_iv_buy = m_buy
        # Diff.spread считаем ОДИН раз в фиксированном порядке (sell, buy) и
        # передаём обеим ногам: обе должны использовать одну и ту же величину
        # и один и тот же effective_profit. Пересчёт внутри initial_offset
        # давал для ноги BUY инвертированный знак.
        diff_spread, frozen = update_diff_spread(m_sell, dataname_sell,
                                                 m_buy, dataname_buy,
                                                 self.legs)
        # Разница теоретических IV: из IV «дальней» ноги вычитается IV «ближней»
        # (больше страйк; при равных страйках — старше серия). Считается до
        # оффсетов: нужна следящему за рынком Profit (follow_auto_profit).
        diff_theor = diff_iv(theor_iv_sell, theor_iv_buy, dataname_sell, dataname_buy)
        global diff_theor_current
        diff_theor_current = diff_theor   # для авто-переключения Open/Close в Auto
        # Auto: Profit действующего режима следует за рыночным значением Th/Sp.
        # Поджатие применяется сразу, возврат в рынок при развороте — по
        # таймауту и с ограничением порогом P ∓ Sel.profit (см. follow_auto_profit).
        # Порог clamp считается от актуальной Diff.eff.position — освежаем её.
        effective_position_diff()
        reverted = follow_auto_profit(diff_theor, diff_spread)
        if reverted is not None:
            rev_mode, rev_value = reverted
            msg_queue.put(('profit', (rev_mode, rev_value)))
            self.say(f'Profit {rev_mode} -> {rev_value:.2f} (следование за рынком)')
        write_quoter_json()   # обновить файл индикатора
        # Продажа котируется от ask покупаемой ноги, покупка — от bid продаваемой
        off_sell = initial_offset(dataname_sell, dataname_buy, 'sell', self.legs,
                                  diff_spread=diff_spread)
        off_buy = initial_offset(dataname_buy, dataname_sell, 'buy', self.legs,
                                 diff_spread=diff_spread)
        # sec.target — встречная сторона стакана другой ноги: предложение
        # существует, поэтому встречная сделка гарантированно исполнится.
        sec_target_sell = ask_buy          # sec.target продающей ноги — ask BUY ноги
        sec_target_buy = bid_sell          # sec.target покупающей ноги — bid SELL ноги
        tiv_sell = ask_iv_buy + off_sell
        tiv_buy = bid_iv_sell + off_buy
        sell_leg, buy_leg = self.legs['sell'], self.legs['buy']
        Ss, Ks, Ts, _ = get_option_data_for_calc_price(dataname_sell)
        Sb, Kb, Tb, _ = get_option_data_for_calc_price(dataname_buy)
        # Diff.select: реально применяемый профит; независимые галки:
        # Th добавляет в выборку Diff.theor, Sp — Diff.spread (при заражении —
        # последнее валидное); в Open берётся наименьшее из включённых
        # величин (Профит, Th, Sp), в Close — наибольшее; без галок — Профит
        diff_select = round(effective_profit(diff_theor, diff_spread), 2)
        tp_sell = round_step(option_price(Ss, tiv_sell / 100, Ks, Ts, r, sell_leg['opt_type']),
                             sell_leg['step'], sell_leg['decimals'])
        tp_buy = round_step(option_price(Sb, tiv_buy / 100, Kb, Tb, r, buy_leg['opt_type']),
                            buy_leg['step'], buy_leg['decimals'])
        return {'sell_ask': ask_sell, 'sell_bid': bid_sell, 'buy_ask': ask_buy, 'buy_bid': bid_buy,
                'target_price_sell': tp_sell, 'target_iv_sell': tiv_sell,
                'target_price_buy': tp_buy, 'target_iv_buy': tiv_buy,
                'sec_target_sell': sec_target_sell, 'sec_target_buy': sec_target_buy,
                'diff': round(diff_theor, 2),
                'diff_spread': round(diff_spread, 2) if diff_spread is not None else None,
                'diff_spread_frozen': frozen,
                'diff_select': diff_select}

    def maintain_leg(self, leg_name, tg, qty):
        """Реквот ноги фазы 1. Решение принимаем по собственному учёту
        (leg['order_id'], leg['price_old']), а не по order_dict — иначе можно
        снять свежевыставленную заявку, пока событие по ней ещё в пути."""
        leg = self.legs[leg_name]
        limit_price = tg['target_price_sell'] if leg_name == 'sell' else tg['target_price_buy']
        limit_price += -leg['step'] * indent if leg_name == 'sell' else leg['step'] * indent
        market_ref = tg['sell_ask'] if leg_name == 'sell' else tg['buy_bid']

        fi = self.leg_filled(leg)                    # исполнение проверяем ДО отмены
        if fi is not None:
            return 'filled' if fi[0] >= qty else 'partial'

        if limit_price > market_ref if leg_name == 'sell' else limit_price < market_ref:
            if leg['order_id'] is not None:          # вне спреда — снимаем и ждём
                self.cancel_leg(leg_name)
            return 'skip'

        if leg['order_id'] is not None:
            if leg['price_old'] == limit_price and leg['qty_placed'] == qty:
                return 'keep'                        # цена не изменилась — не трогаем
            self.cancel_leg(leg_name)                # цена изменилась — переквот
            new_id = self._requote(leg, qty, limit_price, leg_name)
            return 'placed' if new_id is not None else 'error'

        # Приём "потерянной" заявки: своя нет, а в order_dict активная наша есть
        active = active_order(leg['symbol'], leg['side'])
        if active is not None and str(active['client_order_id']).startswith(filename):
            leg['order_id'] = active['order_id']
            leg['price_old'] = float(active['limit_price'])
            leg['qty_placed'] = int(float(active['remaining_quantity']))
            leg['order_ids'].append(leg['order_id'])
            self.say(f"Найдена активная заявка {leg_name.upper()} {leg['order_id']}")
            return 'keep'

        new_id = self._requote(leg, qty, limit_price, leg_name)
        return 'placed' if new_id is not None else 'error'

    def _requote(self, leg, qty, limit_price, leg_name):
        if not running:
            return None
        # Ограничиваем объём остатком до целевого qty: старая заявка могла
        # частично/полностью исполниться до переквота — без этого каждая
        # переквотовка добирала бы полный basket_size сверх плана.
        placed_total = sum(
            fi[0] for fi in (fill_info(oid) for oid in leg['order_ids']) if fi)
        need = qty - placed_total
        if need <= 0:
            return None
        if gm_blocks_order(leg['side'], leg['dataname'], need):
            return None
        new_id = place_order(leg['side'], leg['symbol'], need, limit_price)
        if new_id is None:
            self.set_led('red')
            self.say(f'НЕ выставлена заявка {leg_name.upper()} {leg["symbol"]}: '
                     f'{limit_price} x{need} — причина в консоли')
            return None
        leg['order_id'] = new_id
        leg['order_ids'].append(new_id)
        leg['price_old'] = limit_price
        leg['qty_placed'] = need
        # Заявка выставлена внутри спреда (maintain_leg проверил цену против
        # market_ref до вызова) — фиксируем время для возврата Profit в рынок
        global _last_in_spread_quote_time
        _last_in_spread_quote_time = monotonic()
        self.set_led('lightgreen')
        self.say(f"Заявка {leg_name.upper()} {leg['symbol']}: {limit_price} x{need}")
        return new_id

    def cancel_leg(self, leg_name):
        leg = self.legs[leg_name]
        cancelled = False
        if leg['order_id'] is not None and order_alive(leg['order_id']):
            try:
                get_cancel_order(account_id, leg['order_id'])
                cancelled = True
                self.say(f'Заявка {leg_name.upper()} снята: {leg["order_id"]}')
            except Exception as e:
                logger.error(f'Ошибка отмены заявки: {e}')
        if cancelled:
            # Заявки больше нет — котировщик снова ждёт (жёлтый). Если
            # следом выставляется новая заявка, _requote вернёт зелёный.
            self.set_led('yellow')
        leg['order_id'] = None
        leg['price_old'] = None
        leg['qty_placed'] = 0

    def run(self):
        global running, trade_counter
        running = True
        self.set_led('yellow')
        self.set_status('Running')
        if not self.wait_session():
            self.finish()
            return
        set_trading_mode_label(effective_mode(None) or 'Waiting')
        try:
            # Внешний цикл: движок НЕ завершается при уходе сигнала в Waiting
            # (промежуточная зона Auto) и при исчерпании числа циклов в Auto —
            # он ждёт новую торговую задачу. Раньше run() был линейным (два
            # while подряд), поэтому первый же возврат run_pair() без
            # исполненной пары (Waiting) или проверка self.counter < lot_count
            # со старым счётчиком уводили в finish(): заявки не выставлялись,
            # светодиод серый, хотя режим уже применён.
            while running:
                if auto_waiting():
                    self.wait_signal()
                    continue
                if auto_mode_pending():
                    # Сигнал сработал, но GUI ещё не применил режим (опрос раз
                    # в 2 сек + дебаунс): торговать ногами прошлого режима
                    # нельзя. Значения освежаем, чтобы сработка/возврат в
                    # Waiting не потерялись, если GUI задержится.
                    self.refresh_signal_values()
                    self.refresh_targets_panel()   # цели следуют за котировками
                    sleep(0.2)
                    continue
                if self.counter >= lot_count:
                    if active_mode(None) != 'Auto':
                        break
                    self.idle_auto()   # Auto: ждём смены сигнала/числа циклов
                    continue
                try:
                    done = self.run_pair()
                except Exception as e:
                    logger.error(f'Ошибка в цикле пары: {e}')
                    logger.error(traceback.format_exc())
                    self.say(f'Ошибка в цикле пары: {e}')
                    self.cleanup()
                    break
                if not running:
                    break
                if not done:
                    continue      # пара не исполнена (Waiting/смена режима) — ждём сигнал
                self.counter += 1
                trade_counter = self.counter
                msg_queue.put(('counter', self.counter))
                self.say(f'Пара N{self.counter} из {lot_count} исполнена')
                # Успешная пара: отметка времени для таймаута возврата Profit
                global _last_trade_time
                _last_trade_time = monotonic()
                # Поджатие таргет-цен (только Auto): следующая пара должна
                # котироваться по Profit последней успешной сделки
                tightened = tighten_auto_profit(self.last_pair_profit,
                                                self.last_pair_mode)
                if tightened is not None:
                    profit_mode, profit_value = tightened
                    msg_queue.put(('profit', (profit_mode, profit_value)))
                    self.say(f'Поджатие таргет-цен: Profit {profit_mode} = '
                             f'{profit_value:.2f}')
                sleep(timeout)
        except Exception as e:
            logger.error(f'Ошибка в цикле движка: {e}')
            logger.error(traceback.format_exc())
            self.say(f'Ошибка в цикле движка: {e}')
        finally:
            self.finish()

    def finish(self):
        self.cleanup()
        self.set_led('lightgray')
        self.set_status('Stopped')

    def run_pair(self):
        """Фаза 1: обе заявки. Первая исполненная — первичная. Исполнения
        опрашиваются с шагом poll_step, чтобы встречная заявка ушла в стакан
        немедленно, пока встречное предложение ещё стоит в книге."""
        qty = basket_size
        poll_step = 0.1  # шаг опроса исполнений, сек
        self.last_pair_profit = None   # Profit новой пары определит compute_targets
        self.last_pair_mode = None     # режим, в котором котируется новая пара
        for leg in self.legs.values():
            leg['order_id'] = None
            leg['order_ids'] = []
            leg['price_old'] = None
            leg['qty_placed'] = 0
            leg['logged'] = 0
        self.say(f'--- Цикл: sell {dataname_sell} / buy {dataname_buy}, {qty} лотов ---')
        last_key = None
        while running:
            if auto_waiting():           # Auto: промежуточная зона — снять заявки и ждать
                self.cleanup()
                self.wait_signal()
                return False
            if not self.session_active():
                self.say('Вне торговой сессии — заявки сняты, ждём')
                self.cleanup()
                sleep(timeout)
                continue
            try:
                tg = self.compute_targets()
            except Exception as e:
                logger.warning(f'compute_targets пропущен: {e}')
                tg = None
            if tg is not None:
                self.emit_panel(tg)
                # Profit, по которому рассчитаны и выставлены текущие таргеты
                self.last_pair_profit = tg['diff_select']
                self.last_pair_mode = applied_mode
                key = (tg['target_price_sell'], tg['target_price_buy'])
                if key != last_key:
                    self.say(f"Target SELL {tg['target_price_sell']} ({tg['target_iv_sell']:.2f}%) "
                    f"BUY {tg['target_price_buy']} ({tg['target_iv_buy']:.2f}%) "
                    f"Profit {tg['diff_select']}")
                    last_key = key
                self.maintain_leg('sell', tg, qty)
                self.maintain_leg('buy', tg, qty)
            # Быстрый опрос исполнений внутри интервала timeout: переквот — раз в
            # timeout, обнаружение сделки — каждые poll_step
            for _ in range(max(int(timeout / poll_step), 1)):
                self.log_new_trades()
                fs, fb = self.leg_filled(self.legs['sell']), self.leg_filled(self.legs['buy'])
                fsq, fbq = fs[0] if fs else 0, fb[0] if fb else 0
                if fsq >= qty and fbq >= qty:
                    return True  # обе исполнились — пара готова
                if fsq > 0 or fbq > 0:
                    lead = 'sell' if fsq >= fbq else 'buy'
                    self.say('Первичная нога исполнена — встречная заявка по sec.target')
                    return self.run_balance(qty)
                sleep(poll_step)
        return False

    def run_balance(self, qty):
        """Фаза 2: встречная заявка на разницу исполненных лотов по sec.target —
        встречной стороне стакана другой ноги (покупка по ask, продажа по bid).
        Предложение существует в стакане, поэтому сделка исполняется мгновенно,
        а прибыль пары зафиксирована target'ом первичной ноги (рассчитан от IV
        sec.target с учётом профита). Заявка переквотится вслед за стаканом."""
        poll_step = 0.1
        while running:
            if auto_waiting():           # Auto: промежуточная зона — снять заявки и ждать
                self.cleanup()
                self.wait_signal()
                return False
            if not self.session_active():
                self.cleanup()
                sleep(timeout)
                continue
            self.log_new_trades()
            fs, fb = self.leg_filled(self.legs['sell']), self.leg_filled(self.legs['buy'])
            fsq, fbq = fs[0] if fs else 0, fb[0] if fb else 0
            if fsq >= qty and fbq >= qty:
                return True
            lead = 'sell' if fsq >= fbq else 'buy'
            lag = 'buy' if lead == 'sell' else 'sell'
            lead_q, lag_q = (fsq, fbq) if lead == 'sell' else (fbq, fsq)
            lag_leg = self.legs[lag]
            m = leg_market(lag_leg['dataname'])
            if m is None:
                sleep(poll_step)
                continue
            # sec.target — встречная сторона стакана встречной ноги: покупаем
            # по ask, продаём по bid. Предложение есть — исполнение мгновенное.
            limit_price = m[0] if lag == 'buy' else m[1]

            # need — с учётом ещё не исполненного остатка уже стоящей встречной
            # заявки: иначе переквот перевыставлял бы полный объём заново
            # (исполненная часть дублировалась) и позиции росли сверх плана.
            pending = 0
            if lag_leg['order_id'] is not None:
                o = order_dict_order(lag_leg['order_id'])
                if o is not None and o.get('remaining_quantity'):
                    pending = int(o['remaining_quantity'])
            need = max(lead_q - lag_q - pending, 0)

            # Переквот по цене, даже когда need == 0: пассивная заявка фазы 1
            # должна стать агрессивной (sec.target), иначе вторичная сделка
            # может не исполниться вовсе.
            if lag_leg['order_id'] is not None:
                if lag_leg['price_old'] == limit_price:
                    sleep(poll_step)
                    continue  # цена совпадает с sec.target — ждём исполнения
                self.cancel_leg(lag)  # переквот встречной заявки на sec.target
            else:
                active = active_order(lag_leg['symbol'], lag_leg['side'])
                if active is not None and str(active['client_order_id']).startswith(filename):
                    leg_price = float(active['limit_price'])
                    leg_rem = int(float(active['remaining_quantity']))
                    if leg_price == limit_price:
                        # своя заявка уже по sec.target — принимаем на учёт
                        lag_leg['order_id'] = active['order_id']
                        lag_leg['order_ids'].append(lag_leg['order_id'])
                        lag_leg['price_old'] = leg_price
                        lag_leg['qty_placed'] = leg_rem
                        self.say(f"Найдена активная заявка {lag.upper()} {lag_leg['order_id']}")
                        continue
                    # цена устарела — снимаем и перевыставляем по sec.target
                    if order_alive(active['order_id']):
                        try:
                            get_cancel_order(account_id, active['order_id'])
                            self.set_led('yellow')   # заявки нет — ждём
                            self.say(f'Заявка {lag.upper()} снята: {active["order_id"]}')
                        except Exception as e:
                            logger.error(f'Ошибка отмены заявки: {e}')
                    continue
                if need <= 0:
                    sleep(poll_step)
                    continue

            if not running:
                break
            if need <= 0:
                sleep(poll_step)
                continue
            if gm_blocks_order(lag_leg['side'], lag_leg['dataname'], need):
                sleep(poll_step)
                continue
            new_id = place_order(lag_leg['side'], lag_leg['symbol'], need, limit_price)
            if new_id is not None:
                lag_leg['order_id'] = new_id
                lag_leg['order_ids'].append(new_id)
                lag_leg['price_old'] = limit_price
                lag_leg['qty_placed'] = need
                # Встречная заявка по sec.target — внутри спреда, фиксируем время
                global _last_in_spread_quote_time
                _last_in_spread_quote_time = monotonic()
                self.set_led('lightgreen')
                self.say(f"Встречная заявка {lag.upper()} {lag_leg['symbol']}: "
                         f"{limit_price} x{need} (sec.target)")
            sleep(poll_step)
        return False

    def emit_panel(self, tg):
        # Diff.eff.position: разница eff_iv ног; для отсутствующей ноги
        # берётся IV теоретической цены
        diff_pos, eff_sell, eff_buy, pos_real = effective_position_diff()
        write_quoter_json()   # обновить файл индикатора
        msg_queue.put(('panel', {
            'sell': f"SELL: {tg['target_price_sell']} ({tg['target_iv_sell']:.2f}%) "
                    f"-> sec.target {tg['sec_target_sell']}",
            'buy': f"BUY: {tg['target_price_buy']} ({tg['target_iv_buy']:.2f}%) "
                   f"-> sec.target {tg['sec_target_buy']}",
            'diff_pos': diff_pos, 'diff_theor': tg['diff'],
            'pos_real': pos_real,
            'eff_sell': eff_sell, 'eff_buy': eff_buy,
            'diff_spread': tg['diff_spread'], 'diff_spread_frozen': tg['diff_spread_frozen'],
            'diff_select': tg['diff_select']}))


# ----------------------------------------------------------------------------
# Блок 7. GUI и запуск
# ----------------------------------------------------------------------------
def on_base_asset_change(event, app):
    global base_asset_ticker, dataname_base_asset_ticker_old, expiration_dates
    base_asset_ticker = app.combobox_base_asset.get()
    dataname = 'SPBFUT.' + base_asset_ticker
    if dataname_base_asset_ticker_old and dataname_base_asset_ticker_old in subscriptions_dict:
        unsubscribe_instrument(dataname_base_asset_ticker_old)
    app.add_message(f'Подписка на базовый актив {base_asset_ticker}')
    subscribe_instrument(dataname)
    sleep(1)
    expirations = get_option_expirations(base_asset_ticker)
    expiration_dates = [d.split('-')[2] + '.' + d.split('-')[1] + '.' + d.split('-')[0]
                        for d in sorted(set(e['expiration_date'] for e in expirations),
                                        key=lambda x: datetime.strptime(x, '%Y-%m-%d'))]
    app.combobox_expire['values'] = list(expiration_dates)
    app.combobox_expire.set(expiration_dates[0])
    dataname_base_asset_ticker_old = dataname


def on_expiration_date_change(event, app):
    global sell_tickers_call, sell_tickers_put
    formatted = datetime.strptime(app.combobox_expire.get(), '%d.%m.%Y').strftime('%Y-%m-%d')
    data = get_option_board(base_asset_ticker, formatted)
    app.add_message(f'Доска опционов {base_asset_ticker}, экспирация {formatted}')
    sell_tickers_call = [o['SECID'] for o in data['C']]
    sell_tickers_put = [o['SECID'] for o in data['P']]


def get_option_type_sell(app):
    values = sell_tickers_call if app.option_type_sell.get() == 'C' else sell_tickers_put
    app.combobox_sell['values'] = list(values)
    app.combobox_sell.set(values[0])


def get_option_type_buy(app):
    values = sell_tickers_put if app.option_type_buy.get() == 'P' else sell_tickers_call
    app.combobox_buy['values'] = list(values)
    app.combobox_buy.set(values[0])


def update_option_pos_labels(app):
    """Обновить подписи рядом с 'Опцион продажи/покупки': тикер и позиция.
    Пример: 'RI90000BW6B, pos: -8'."""
    for dataname, label in ((dataname_sell, app.option_sell_pos_label),
                            (dataname_buy, app.option_buy_pos_label)):
        try:
            ticker = dataname.split('.')[1] if dataname else ''
            pos = positions_quantity(dataname) if dataname else 0
            label.config(text=f' {ticker}, pos: {pos}' if ticker else '')
        except (IndexError, TypeError, ValueError):
            label.config(text='')


def on_instrument_changed(app):
    """Сброс счётчика исполненных пар при смене любого из инструментов ноги.
    При РУЧНОМ режиме Close число циклов пересчитывается заново — по
    наименьшему абсолютному количеству опционов в одной из ног портфеля.
    В Auto число циклов не трогаем: ноги там переставляются самим сигналом
    (set_mode -> swap_legs), и выбранное оператором значение должно
    сохраниться."""
    global trade_counter, lot_count
    trade_counter = 0
    msg_queue.put(('counter', 0))
    if active_mode(app) == 'Close':
        lot_count = default_lot_count_close()
        app.spinbox_lot_count_var.set(str(lot_count))
        app.add_message(f'Счётчик пар сброшен, число циклов: {lot_count}')
    else:
        app.add_message('Счётчик пар сброшен')


def selected_sell(app):
    global dataname_sell, dataname_guid_sell_old, initial_profit_pending
    ticker = app.combobox_sell.get()
    if 'SPBOPT.' + ticker == dataname_sell:
        return
    dataname_sell = 'SPBOPT.' + ticker
    initial_profit_pending = True   # после смены ноги пересчитать стартовые Profit
    if dataname_guid_sell_old and dataname_guid_sell_old in subscriptions_dict:
        unsubscribe_instrument(dataname_guid_sell_old)
    if subscribe_instrument(dataname_sell):
        get_option_data_alor(dataname_sell)
        dataname_guid_sell_old = dataname_sell
        app.add_message(f'Нога SELL: {ticker}')
    on_instrument_changed(app)
    update_option_pos_labels(app)
    values = preview_targets(app, verbose=True)
    if install_initial_profits(app, values):
        preview_targets(app, verbose=False)   # таргеты уже по новым Profit


def selected_buy(app):
    global dataname_buy, dataname_guid_buy_old, initial_profit_pending
    ticker = app.combobox_buy.get()
    if 'SPBOPT.' + ticker == dataname_buy:
        return
    dataname_buy = 'SPBOPT.' + ticker
    initial_profit_pending = True   # после смены ноги пересчитать стартовые Profit
    if dataname_guid_buy_old and dataname_guid_buy_old in subscriptions_dict:
        unsubscribe_instrument(dataname_guid_buy_old)
    if subscribe_instrument(dataname_buy):
        get_option_data_alor(dataname_buy)
        dataname_guid_buy_old = dataname_buy
        app.add_message(f'Нога BUY: {ticker}')
    on_instrument_changed(app)
    update_option_pos_labels(app)
    values = preview_targets(app, verbose=True)
    if install_initial_profits(app, values):
        preview_targets(app, verbose=False)   # таргеты уже по новым Profit


def preview_targets(app, verbose=False):
    try:
        return _preview_targets_impl(app, verbose)
    except Exception:
        app.add_message('Предрасчёт недоступен:\n' + traceback.format_exc())


def _preview_targets_impl(app, verbose=False):
    """Предварительный расчёт целевых цен и IV обеих ног без выставления заявок."""
    if not dataname_sell or not dataname_buy:
        return
    if dataname_sell not in options_data or dataname_buy not in options_data:
        return
    m_sell, m_buy = leg_market(dataname_sell), leg_market(dataname_buy)
    if m_sell is None or m_buy is None:
        return
    ask_sell, bid_sell, ask_iv_sell, bid_iv_sell, theor_iv_sell = m_sell
    ask_buy, bid_buy, ask_iv_buy, bid_iv_buy, theor_iv_buy = m_buy

    # Разница теоретических IV: из IV «дальней» ноги вычитается IV «ближней»
    # (больше страйк; при равных страйках — старше серия). Считается до
    # оффсетов: в Auto от неё зависит применяемый режим предрасчёта.
    diff_theor = diff_iv(theor_iv_sell, theor_iv_buy, dataname_sell, dataname_buy)
    global diff_theor_current
    diff_theor_current = diff_theor   # для авто-переключения Open/Close в Auto

    # Diff.eff.position: разница eff_iv ног; для отсутствующей ноги
    # берётся IV теоретической цены. Обновляет diff_position_current —
    # нужна для сигнала Auto (auto_signal_mode).
    diff_pos, eff_sell, eff_buy, pos_real = effective_position_diff()

    # Режим, профит и флаги предрасчёта — как у движка в текущий момент:
    # по выбранной радиокнопке; в Auto — по применённому сигналу, а до
    # первой сработки — по текущему сигналу (Diff.eff.position и Sel.profit
    # против включённых галками Diff.theor/Diff.spread); None — Waiting.
    if radio_mode in ('Open', 'Close'):
        sel_mode = radio_mode
    elif applied_mode is not None:
        sel_mode = applied_mode
    else:
        signal = auto_signal_mode()
        sel_mode = None if signal is None else ('Open' if not signal else 'Close')
    if sel_mode == 'Close':
        sel_profit = expected_profit_close
        sel_th, sel_sp = theor_flag_close, spread_flag_close
    elif sel_mode == 'Open':
        sel_profit = expected_profit_open
        sel_th, sel_sp = theor_flag_open, spread_flag_open
    else:
        sel_profit, sel_th, sel_sp = expected_profit, theor_flag, spread_flag

    # Diff.spread: разница IV середин спреда ask/bid (предрасчёт без заявок —
    # «заражение» невозможно, в last_valid не пишем). Считается ОДИН раз до
    # смещений, чтобы обе ноги использовали одно и то же значение.
    diff_spread, frozen = update_diff_spread(m_sell, dataname_sell,
                                             m_buy, dataname_buy,
                                             None, store=False)

    off_sell = initial_offset(dataname_sell, dataname_buy, 'sell', None,
                              sel_mode, sel_profit, sel_th, sel_sp,
                              diff_spread=diff_spread)
    off_buy = initial_offset(dataname_buy, dataname_sell, 'buy', None,
                             sel_mode, sel_profit, sel_th, sel_sp,
                             diff_spread=diff_spread)
    tiv_sell = ask_iv_buy + off_sell
    tiv_buy = bid_iv_sell + off_buy

    legs = build_legs()
    sell_leg, buy_leg = legs['sell'], legs['buy']      # доступ по ключам, НЕ распаковка словаря
    Ss, Ks, Ts, _ = get_option_data_for_calc_price(dataname_sell)
    Sb, Kb, Tb, _ = get_option_data_for_calc_price(dataname_buy)
    tp_sell = round_step(option_price(Ss, tiv_sell / 100, Ks, Ts, r, sell_leg['opt_type']),
                         sell_leg['step'], sell_leg['decimals'])
    tp_buy = round_step(option_price(Sb, tiv_buy / 100, Kb, Tb, r, buy_leg['opt_type']),
                        buy_leg['step'], buy_leg['decimals'])
    tp_sell -= sell_leg['step'] * indent    # как в maintain_leg — предрасчёт = реальным заявкам
    tp_buy += buy_leg['step'] * indent

    # Diff.spread посчитан выше (до смещений) — здесь только Diff.select.
    # Diff.select: реально применяемый профит; независимые галки:
    # Th добавляет в выборку Diff.theor, Sp — Diff.spread (при заражении —
    # последнее валидное); в Open берётся наименьшее из включённых
    # величин (Профит, Th, Sp), в Close — наибольшее; без галок — Профит
    diff_select = round(effective_profit(diff_theor, diff_spread, sel_mode,
                                         sel_profit, sel_th, sel_sp), 2)

    # Diff.eff.position уже пересчитана выше (перед выбором sel_mode);
    # diff_pos/eff_sell/eff_buy/pos_real берём из того же вызова.
    write_quoter_json()   # обновить файл индикатора

    msg_queue.put(('panel', {
        'sell': f"SELL: {tp_sell} ({tiv_sell:.2f}%) -> sec.target {ask_buy}",
        'buy': f"BUY: {tp_buy} ({tiv_buy:.2f}%) -> sec.target {bid_sell}",
        'diff_pos': diff_pos,
        'pos_real': pos_real,
        'eff_sell': eff_sell, 'eff_buy': eff_buy,
        'diff_theor': round(diff_theor, 2),
        'diff_spread': round(diff_spread, 2) if diff_spread is not None else None,
        'diff_spread_frozen': frozen,
        'diff_select': diff_select}))

    if verbose:
        s = sign_of(sell_leg['opt_type'])
        diff_market = round(s * (bid_iv_sell - ask_iv_buy), 2)
        app.add_message('')
        app.add_message(f'Профит: {sel_profit:g} | Режим: {sel_mode or "Waiting"} | '
                        f'Theor: {sel_th} | Spread: {sel_sp} | Indent: {indent}')
        app.add_message(f'SELL {dataname_sell.split(".")[1]}: ask {ask_sell:g} ({ask_iv_sell:.2f}%) '
                        f'bid {bid_sell:g} ({bid_iv_sell:.2f}%))')
        app.add_message(f'target {tp_sell} ({tiv_sell:.2f}%) -> sec.target {ask_buy}')
        app.add_message(f'BUY  {dataname_buy.split(".")[1]}: ask {ask_buy:g} ({ask_iv_buy:.2f}%) '
                        f'bid {bid_buy:g} ({bid_iv_buy:.2f}%))')
        app.add_message(f'target {tp_buy} ({tiv_buy:.2f}%) -> sec.target {bid_sell}')
        app.add_message(f'Diff.select {diff_select:g} | '
                        f'Diff.theor {round(diff_theor, 2)} | '
                        f'Diff.spread {round(diff_spread, 2) if diff_spread is not None else "—"}'
                        + (' (заморожен)' if frozen else ''))
        app.add_message(
            f'Diff.market {diff_market} | Diff.eff.pos {round(diff_pos, 2) if diff_pos is not None else "—"} '
            f'(eff IV sell {eff_sell:.2f}, buy {eff_buy:.2f})')

    # Текущие Diff-величины — для стартовых Profit open/close после выбора ног
    return {'diff_pos': diff_pos, 'diff_theor': diff_theor,
            'diff_spread': diff_spread}


def active_mode(app):
    """Режим, выбранный радиокнопкой: 'Open', 'Close' или 'Auto'.
    app=None — читать из глобальной копии radio_mode (движок без GUI)."""
    return app.mode_var.get() if app is not None else radio_mode


def effective_mode(app):
    """Действующий режим 'Open'/'Close'. В Auto определяется сигналом
    auto_signal_mode (Diff.eff.position и Sel.profit против включённых
    галками Th/Sp величин Diff.theor/Diff.spread): Open при уходе величины
    ниже (Diff.eff.position - Sel.profit / 2), Close — выше
    (Diff.eff.position + Sel.profit / 2); иначе None (Waiting)."""
    mode = active_mode(app)
    if mode == 'Auto':
        signal = auto_signal_mode()
        if signal is None:
            return None
        return 'Open' if not signal else 'Close'
    return mode


def difference_position_real():
    """Diff.eff.position по реальным открытым позициям обеих ног.
    Возвращает (значение, True) только когда по обеим ногам есть ненулевые
    позиции; иначе (None, False) — реального значения нет и предустановку
    переворота делать нельзя."""
    diff_pos, eff_sell, eff_buy, pos_real = effective_position_diff()
    if not pos_real or diff_pos is None:
        return None, False
    return diff_pos, True


def profit_bounds(diff_pos, diff_theor, diff_spread):
    """Стартовые границы Profit open / Profit close по текущим Diff-величинам.

    Profit open  = min(Diff.eff.position - Sel.profit, Diff.theor, Diff.spread);
    Profit close = max(Diff.eff.position + Sel.profit, Diff.theor, Diff.spread).
    Недоступные (None) величины в выборку не попадают. Возвращает
    (open, close), округлённые до 0.01 и ограниченные диапазоном -20…20,
    или None, если нет ни одной доступной величины."""
    open_values = []
    close_values = []
    if diff_pos is not None:
        open_values.append(diff_pos - select_profit)
        close_values.append(diff_pos + select_profit)
    for value in (diff_theor, diff_spread):
        if value is not None:
            open_values.append(value)
            close_values.append(value)
    if not open_values:
        return None

    def clamp(value):
        return max(-20.0, min(20.0, round(value, 2)))

    return clamp(min(open_values)), clamp(max(close_values))


def install_initial_profits(app, values=None):
    """Задать стартовые Profit open / Profit close после установки обеих ног.

    values — результат предрасчёта preview_targets (diff_pos/diff_theor/
    diff_spread); без успешного предрасчёта функция ждёт данных. Срабатывает
    один раз на новую пару ног (initial_profit_pending), пишет значения в
    глобальные параметры и в Spinbox. Если данных ещё нет — ожидание
    остаётся, следующий предрасчёт повторит попытку."""
    global expected_profit, expected_profit_open, expected_profit_close
    global initial_profit_pending
    if not initial_profit_pending or not dataname_sell or not dataname_buy:
        return False
    if values is None:
        return False
    diff_pos = values.get('diff_pos')
    diff_theor = values.get('diff_theor')
    diff_spread = values.get('diff_spread')
    bounds = profit_bounds(diff_pos, diff_theor, diff_spread)
    if bounds is None:
        return False
    new_open, new_close = bounds
    # Жёсткая граница P ∓ Sel: стартовые Profit не выходят за неё
    new_open = round(clamp_profit('Open', new_open), 2)
    new_close = round(clamp_profit('Close', new_close), 2)
    expected_profit_open = new_open
    expected_profit_close = new_close
    app.spinbox_profit_open_var.set(f'{new_open:.2f}')
    app.spinbox_profit_close_var.set(f'{new_close:.2f}')
    # Активный Profit — из набора действующего режима (в Auto/Waiting
    # оставляем прежний: пороги уже обновлены).
    mode = applied_mode if applied_mode is not None else effective_mode(app)
    if mode == 'Open':
        expected_profit = new_open
    elif mode == 'Close':
        expected_profit = new_close
    initial_profit_pending = False

    def fmt(value):
        return '—' if value is None else f'{value:.2f}'

    app.add_message(
        f'Стартовые Profit: open = {new_open:.2f}, close = {new_close:.2f} '
        f'(Diff.eff.position {fmt(diff_pos)}, Diff.theor {fmt(diff_theor)}, '
        f'Diff.spread {fmt(diff_spread)}, Sel.profit {select_profit:.1f})')
    return True


def apply_reversal_preset(app, diff_pos=None, real_pos=False):
    """Предустановка переворота по реальной Diff.eff.position.

    В режиме Open задаём Profit close как максимум из Diff.eff.position +
    Sel.profit, Diff.theor и Diff.spread; в режиме Close — Profit open как
    минимум из Diff.eff.position - Sel.profit, Diff.theor и Diff.spread.
    Значение пересчитывается при каждом обновлении Diff.eff.position (после
    новых сделок) и заменяет Profit противоположного режима, который будет
    использован для таргет-цен при перевороте ног. diff_pos/real_pos могут
    быть переданы уже рассчитанными (панель движка), иначе Diff.eff.position
    вычисляется по текущим позициям."""
    global expected_profit_open, expected_profit_close
    if diff_pos is None:
        diff_pos, real_pos = difference_position_real()
    if not real_pos or diff_pos is None:
        return
    mode = applied_mode if applied_mode is not None else effective_mode(app)
    if mode not in ('Open', 'Close'):
        return
    bounds = profit_bounds(diff_pos, diff_theor_current, auto_spread_value())
    if bounds is None:
        return
    open_value, close_value = bounds
    if mode == 'Open':
        value = round(clamp_profit('Close', close_value), 2)
        if abs(expected_profit_close - value) < 0.005:
            return
        expected_profit_close = value
        app.spinbox_profit_close_var.set(f'{value:.2f}')
        app.add_message(f'Предустановка переворота (Close): Profit close = '
                        f'max(Diff.eff.position {diff_pos:.2f} + Sel.profit '
                        f'{select_profit:.1f}, Diff.theor, Diff.spread) = '
                        f'{value:.2f}')
    else:
        value = round(clamp_profit('Open', open_value), 2)
        if abs(expected_profit_open - value) < 0.005:
            return
        expected_profit_open = value
        app.spinbox_profit_open_var.set(f'{value:.2f}')
        app.add_message(f'Предустановка переворота (Open): Profit open = '
                        f'min(Diff.eff.position {diff_pos:.2f} - Sel.profit '
                        f'{select_profit:.1f}, Diff.theor, Diff.spread) = '
                        f'{value:.2f}')


def auto_spread_value():
    """Diff.spread для сигнала Auto: текущее значение, а при «заражении»
    или отсутствии — последнее валидное (как в effective_profit)."""
    return diff_spread_current if diff_spread_current is not None else diff_spread_last_valid


def auto_signal_value(theor_enabled, spread_enabled):
    """Diff-величина для сигнала Auto с учётом галок Th/Sp своего режима:
    Th включает Diff.theor, Sp — Diff.spread (при «заражении» середины —
    последнее валидное). Отключённая галка исключает свою величину.
    Если включены ОБЕ галки, берётся величина с наибольшим абсолютным
    значением (по условию режима Auto); при одной галке — её значение.
    Возвращает None, если ни одна включённая величина недоступна."""
    values = []
    if theor_enabled and diff_theor_current is not None:
        values.append(diff_theor_current)
    if spread_enabled:
        d = auto_spread_value()
        if d is not None:
            values.append(d)
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return max(values, key=abs)


def auto_signal_mode():
    """Режим для Auto по реальной Diff.eff.position и Sel.profit.

    Пороги симметричны относительно Diff.eff.position (положение портфеля) —
    по половине Sel.profit в каждую сторону (переключение на середине профита):
      Open  — если величина Diff.theor/Diff.spread с включённой галкой
              Th/Sp рядом с Profit open стала МЕНЬШЕ
              (Diff.eff.position - Sel.profit / 2);
      Close — если величина с включённой галкой Th/Sp рядом с Profit close
              стала БОЛЬШЕ (Diff.eff.position + Sel.profit / 2).
    Зона Waiting [P - Sel/2, P + Sel/2] всегда отцентрована на P и имеет
    ширину Sel.profit (расстояния до обоих порогов равны Sel/2 и не зависят
    от P — в отличие от прежней формулы (P ± Sel.profit) / 2).
    Для режима берётся одна величина (см. auto_signal_value): при обеих
    включённых галках — наибольшая по абсолютному значению. Отключённая
    галка исключает свою величину из проверки своего режима.
    Возвращает False (Open), True (Close) или None (Waiting). Конфликт
    (Open и Close выполнены одновременно) разрешается в пользу Open: сначала
    проверяется Open. Если Diff.eff.position недоступна (нет данных/
    котировок) — пороги вычислить нельзя, движок ждёт (None)."""
    if diff_position_current is None:
        return None
    open_threshold = diff_position_current - select_profit / 2
    close_threshold = diff_position_current + select_profit / 2
    open_value = auto_signal_value(theor_flag_open, spread_flag_open)
    close_value = auto_signal_value(theor_flag_close, spread_flag_close)
    if open_value is not None and open_value < open_threshold:
        return False          # Open
    if close_value is not None and close_value > close_threshold:
        return True           # Close
    return None               # ожидание


def auto_waiting():
    """True — режим Auto и ни одно из условий Open/Close не выполнено
    (движок ждёт)."""
    return active_mode(None) == 'Auto' and auto_signal_mode() is None


def auto_flags_ok():
    """True — Auto разрешён: хотя бы одна галка Th/Sp включена в КАЖДОМ наборе
    (Open и Close). Если в каком-то наборе обе галки выключены, соответствующий
    режим не сработает никогда (auto_signal_value вернёт None) — сигнал Auto
    застрянет в Waiting. Такой набор запрещён."""
    return (bool(theor_flag_open) or bool(spread_flag_open)) and \
           (bool(theor_flag_close) or bool(spread_flag_close))


def auto_mode_pending():
    """True — режим Auto, сигнал уже сработал (Open/Close), но GUI ещё не
    применил его (applied_mode отличается от сигнала). Движку нельзя торговать
    ногами прошлого режима, поэтому он ждёт применения.

    С учётом дебаунса смена режима приходит с задержкой, поэтому эта проверка
    важнее прежней (applied_mode is None): сигнал может успеть смениться с
    Close на Open, пока applied_mode всё ещё равен 'Close'."""
    if active_mode(None) != 'Auto':
        return False
    signal = auto_signal_mode()
    if signal is None:
        return False   # Waiting обрабатывается отдельно (auto_waiting)
    target = 'Open' if not signal else 'Close'
    return applied_mode != target


def auto_market_profit(mode, diff_theor=None, diff_spread=None):
    """Рыночное значение Profit для режима: Open — минимум из ВКЛЮЧЁННЫХ
    галками Th/Sp величин, Close — максимум (условие наличия галки).
    None, если ни одна включённая величина недоступна."""
    if mode == 'Open':
        theor, spread = theor_flag_open, spread_flag_open
    elif mode == 'Close':
        theor, spread = theor_flag_close, spread_flag_close
    else:
        return None
    values = []
    if theor and diff_theor is not None:
        values.append(diff_theor)
    if spread:
        d = diff_spread if diff_spread is not None else diff_spread_last_valid
        if d is not None:
            values.append(d)
    if not values:
        return None
    return min(values) if mode == 'Open' else max(values)


def auto_profit_clamp(mode):
    """Граница Profit: Open — P - Sel.profit, Close — P + Sel.profit (граница
    запрещённой зоны; Profit держится снаружи неё). None, если
    Diff.eff.position недоступна (границу вычислить нельзя)."""
    if diff_position_current is None:
        return None
    if mode == 'Open':
        return diff_position_current - select_profit
    return diff_position_current + select_profit


def clamp_profit(mode, value):
    """Жёсткий инвариант Profit (только Auto): Profit open не выше P - Sel.profit,
    Profit close не ниже P + Sel.profit — Profit остаётся СНАРУЖИ запрещённой
    зоны [P - Sel, P + Sel], на стороне, противоположной рынку (Th/Sp). Именно
    эта сторона не даёт Profit «сползти» внутрь зоны вслед за Th/Sp.
    Вне Auto и при неизвестной Diff.eff.position значение не меняется.
    Применяется ВСЕМИ писателями Profit (tighten_auto_profit, profit_bounds/
    preset, follow_auto_profit, selected_profit, reclamp_profits)."""
    if mode not in ('Open', 'Close') or active_mode(None) != 'Auto':
        return value
    boundary = auto_profit_clamp(mode)
    if boundary is None:
        return value
    return min(value, boundary) if mode == 'Open' else max(value, boundary)


def profit_within_bound(mode, value):
    """True — Profit не нарушает границу P ∓ Sel (только Auto; вне Auto и при
    неизвестной Diff.eff.position — всегда True). Open: значение не выше
    P - Sel, Close: не ниже P + Sel (Profit снаружи запрещённой зоны)."""
    if mode not in ('Open', 'Close') or active_mode(None) != 'Auto':
        return True
    boundary = auto_profit_clamp(mode)
    if boundary is None:
        return True
    return value <= boundary if mode == 'Open' else value >= boundary


def reclamp_profits(app=None):
    """Пересчитать границы P ∓ Sel и подтянуть Profit open/close к ним.

    Вызывается при изменении Sel.profit в процессе котирования: границы
    зависят от Sel (Open: P - Sel, Close: P + Sel), поэтому смена Sel двигает
    их, и уже сохранённые Profit могли оказаться вне новых границ. Оба режима
    приводятся к новым границам немедленно (не дожидаясь follow_auto_profit),
    чтобы таргет-цены оставались в рынке. Вне Auto ничего не меняет.
    Возвращает список изменений [(mode, новое значение), ...]."""
    global expected_profit, expected_profit_open, expected_profit_close
    if active_mode(None) != 'Auto':
        return []
    changed = []
    for mode, attr in (('Open', 'expected_profit_open'),
                       ('Close', 'expected_profit_close')):
        current = globals()[attr]
        fixed = round(clamp_profit(mode, current), 2)
        if abs(fixed - current) < 0.005:
            continue
        globals()[attr] = fixed
        if mode == applied_mode:
            expected_profit = fixed
        changed.append((mode, fixed))
        if app is not None:
            var = (app.spinbox_profit_open_var if mode == 'Open'
                   else app.spinbox_profit_close_var)
            var.set(f'{fixed:.2f}')
            app.add_message(f'Sel.profit изменён — граница P ∓ Sel сдвинулась: '
                            f'Profit {mode} → {fixed:.2f}')
    return changed


def auto_profit_revert_due(now=None):
    """True — пора возвращать Profit в рынок: прошло больше
    PROFIT_REVERT_NO_TRADE_SEC после последней успешной сделки ИЛИ больше
    PROFIT_REVERT_NO_QUOTE_SEC после последней заявки внутри спреда."""
    now = monotonic() if now is None else now
    return (now - _last_trade_time > PROFIT_REVERT_NO_TRADE_SEC) or \
           (now - _last_in_spread_quote_time > PROFIT_REVERT_NO_QUOTE_SEC)


def follow_auto_profit(diff_theor=None, diff_spread=None, now=None):
    """Auto: Profit действующего режима следует за рыночным значением Th/Sp.

    Двустороннее следование (в процессе котирования):
      * улучшение (движение в нашу сторону, т.е. поджатие) — применяется сразу;
      * ухудшение (разворот рынка, цель вне спреда) — только по таймауту
        возврата (auto_profit_revert_due: 60 с без сделки или 30 с без заявки
        в спреде).
    Граница P ∓ Sel — жёсткий инвариант: если текущий Profit её нарушает
    (его туда мог столкнуть tighten_auto_profit или preset), возврат к границе
    применяется СРАЗУ, не дожидаясь таймаута.
    Возврат ограничен порогом auto_profit_clamp (P - Sel для Open, P + Sel для
    Close). Возвращает (mode, новое значение) или None, если изменений нет."""
    global expected_profit, expected_profit_open, expected_profit_close
    mode = applied_mode
    if active_mode(None) != 'Auto' or mode not in ('Open', 'Close'):
        return None
    current = expected_profit_open if mode == 'Open' else expected_profit_close
    # Нарушение границы — исправляем немедленно, независимо от рынка и таймаута
    if not profit_within_bound(mode, current):
        fixed = round(clamp_profit(mode, current), 2)
        if mode == 'Open':
            expected_profit_open = fixed
        else:
            expected_profit_close = fixed
        expected_profit = fixed
        return mode, fixed
    m = auto_market_profit(mode, diff_theor, diff_spread)
    if m is None:
        return None
    target = round(clamp_profit(mode, m), 2)
    target = max(-20.0, min(20.0, target))
    if abs(target - current) < 0.005:
        return None
    # Open: улучшение = ниже; Close: улучшение = выше
    improvement = (target < current) if mode == 'Open' else (target > current)
    if not improvement and not auto_profit_revert_due(now):
        return None   # разворот, но таймаут возврата ещё не истёк
    if mode == 'Open':
        expected_profit_open = target
    else:
        expected_profit_close = target
    expected_profit = target
    return mode, target


def selected_profit(app, var=None, rewrite=True):
    """Применить значение из поля Профит (Open или Close): записывает в
    expected_profit_open / expected_profit_close; если редактируется поле
    действующего режима — и в активный expected_profit. var — StringVar
    конкретного поля; без var берётся поле действующего режима. rewrite=True —
    нормализовать текст в поле и сообщить в лог (Return, FocusOut, стрелки
    спинбокса). При посимвольном вводе (KeyRelease) rewrite=False: поле НЕ
    перезаписывается, иначе введённая десятичная точка затиралась бы.
    Запятая принимается как разделитель (русская раскладка)."""
    global expected_profit, expected_profit_open, expected_profit_close
    open_var = app.spinbox_profit_open_var
    if var is None:
        var = open_var if effective_mode(app) == 'Open' else app.spinbox_profit_close_var
    is_open = (var is open_var)
    mode = effective_mode(app)
    text = var.get().strip().replace(',', '.')
    try:
        value = float(text)
        if -20.0 <= value <= 20.0:
            value = round(value, 2)
            # В Auto граница P ∓ Sel — жёсткий инвариант: ручной ввод тоже
            # ограничивается (Open не выше P - Sel, Close не ниже P + Sel)
            clamped = round(clamp_profit('Open' if is_open else 'Close', value), 2)
            if clamped != value:
                app.add_message(f'Профит {"Open" if is_open else "Close"}: значение '
                                f'{value:.2f} ограничено границей P ∓ Sel → {clamped:.2f}')
                value = clamped
            if is_open:
                expected_profit_open = value
            else:
                expected_profit_close = value
            if mode == ('Open' if is_open else 'Close'):
                expected_profit = value
            if rewrite:
                var.set(f'{value:.2f}')
                app.add_message(f'Профит {"Open" if is_open else "Close"} (IV): {value:.2f}')
                preview_targets(app, verbose=True)
        elif rewrite:
            app.add_message('Ошибка: значение вне диапазона -20.0 … 20.0')
    except ValueError:
        if rewrite:
            app.add_message('Ошибка: введите корректное числовое значение')


def toggle_flags(app, theor_var, spread_var, is_open):
    """Галки Th и Sp независимы: каждая включается и выключается отдельно,
    в любом сочетании. Применяет флаги того набора (Open/Close), которому
    принадлежат галки; если набор принадлежит действующему режиму —
    обновляет и активные theor_flag / spread_flag."""
    mode = effective_mode(app)
    theor = bool(theor_var.get())
    spread = bool(spread_var.get())
    if is_open:
        global theor_flag_open, spread_flag_open
        theor_flag_open, spread_flag_open = theor, spread
    else:
        global theor_flag_close, spread_flag_close
        theor_flag_close, spread_flag_close = theor, spread
    if mode == ('Open' if is_open else 'Close'):
        global theor_flag, spread_flag
        theor_flag, spread_flag = theor, spread
    app.add_message(f'Флаги {"Open" if is_open else "Close"}: '
                    f'Th (Diff.theor) {theor} | Sp (Diff.spread) {spread}')
    write_quoter_json()   # сразу обновить галки в файле индикатора


def toggle_theor(app, var):
    """Синхронизация активных флагов Th/Sp с галками GUI перед стартом движка.
    Восстанавливает theor_flag/spread_flag по набору (Open/Close), которому
    принадлежит переданная галка: без неё start_quoter падал с NameError
    (функция была удалена вместе со старой логикой, вызовы остались)."""
    is_open = (var is app.theor_var_open)
    if is_open:
        global theor_flag_open, spread_flag_open, theor_flag, spread_flag
        theor_flag_open = bool(app.theor_var_open.get())
        spread_flag_open = bool(app.spread_var_open.get())
        mode_open = (effective_mode(app) == 'Open')
        if mode_open:
            theor_flag, spread_flag = theor_flag_open, spread_flag_open
    else:
        global theor_flag_close, spread_flag_close
        theor_flag_close = bool(app.theor_var_close.get())
        spread_flag_close = bool(app.spread_var_close.get())
        if effective_mode(app) == 'Close':
            theor_flag, spread_flag = theor_flag_close, spread_flag_close
    app.add_message(f'Флаги {"Open" if is_open else "Close"}: '
                    f'Th {theor_flag_open if is_open else theor_flag_close} | '
                    f'Sp {spread_flag_open if is_open else spread_flag_close}')


def option_type_by_dataname(dataname):
    """Тип опциона ('C'/'P') для ноги по данным опциона или по спискам доски.
    Нужен при перестановке ног: радиокнопки Call/Put должны показывать тип
    нового инструмента, а не тип, выбранный для прежней ноги.
    Возвращает None, если тип определить не удалось."""
    if not dataname:
        return None
    info = options_data.get(dataname)
    if info:
        side = info.get('optionSide')
        if side in ('Call', 'Put'):
            return CALL if side == 'Call' else PUT
    ticker = dataname.split('.')[-1]
    if ticker in sell_tickers_call:
        return CALL
    if ticker in sell_tickers_put:
        return PUT
    return None


def swap_legs(app):
    """Переставить опционы продажи и покупки местами со всеми подписками,
    данными и надписями панели управления."""
    global dataname_sell, dataname_buy, dataname_guid_sell_old, dataname_guid_buy_old
    dataname_sell, dataname_buy = dataname_buy, dataname_sell
    dataname_guid_sell_old, dataname_guid_buy_old = dataname_guid_buy_old, dataname_guid_sell_old
    ticker_sell, ticker_buy = dataname_sell.split('.')[1], dataname_buy.split('.')[1]
    # Тип опциона берём у самого инструмента, а не у прежнего положения
    # радиокнопки: после перестановки Call/Put должен показывать тип новой
    # ноги, иначе радиокнопка и выбранный инструмент расходятся. Если данных
    # по ноге ещё нет, новый инструмент унаследовал тип противоположной ноги.
    type_sell = option_type_by_dataname(dataname_sell)
    type_buy = option_type_by_dataname(dataname_buy)
    if type_sell is None:
        type_sell = app.option_type_buy.get()
    if type_buy is None:
        type_buy = app.option_type_sell.get()
    app.option_type_sell.set(type_sell)
    app.option_type_buy.set(type_buy)
    # Комбобоксы: значения списков Call/Put у sell и buy различаются только
    # при разном типе опционов — заполняем каждый своим списком по его типу
    app.combobox_sell['values'] = list(sell_tickers_put if type_sell == 'P'
                                       else sell_tickers_call)
    app.combobox_sell.set(ticker_sell)
    app.combobox_buy['values'] = list(sell_tickers_put if type_buy == 'P'
                                      else sell_tickers_call)
    app.combobox_buy.set(ticker_buy)
    app.add_message(f'Ноги переставлены: SELL {ticker_sell} <-> BUY {ticker_buy}')
    on_instrument_changed(app)
    update_option_pos_labels(app)
    preview_targets(app, verbose=True)


def default_lot_count_close():
    """Число циклов для режима Close по умолчанию: число полных пар опционов
    в портфеле — минимум из абсолютных позиций двух ног (напр. -8 и 39 -> 8).
    При отсутствии позиций возвращает 1."""
    pos_sell, pos_buy = positions_quantity(dataname_sell), positions_quantity(dataname_buy)
    pairs = min(abs(pos_sell), abs(pos_buy))
    return max(pairs, 1)


def set_trading_mode_label(mode_text):
    """Индикация действующего режима торговли в строке счётчика пар."""
    msg_queue.put(('mode', mode_text))


def set_mode(app, mode):
    """Применить режим: активирует набор Профит/Theor; при переходе
    Open <-> Close переставляет опционы продажи/покупки местами и обнуляет
    счётчик пар. mode=None — промежуточная зона Auto (Waiting): ничего не
    котируем и ждём сработки условия Open/Close. Повторный выбор того же
    режима ничего не меняет.

    Число циклов пересчитывается только при РУЧНОМ переключении режима
    (Close — по минимуму абсолютных позиций ног, Open — 1). В Auto режим
    применяется сигналом, и число циклов, выбранное оператором, сохраняется:
    иначе каждый переход Waiting -> Open сбрасывал бы его в 1.

    Порядок операций важен: applied_mode — это флаг готовности для движка
    (см. QuoterEngine.wait_signal), поэтому он публикуется последним, после
    сброса счётчика и пересборки ног. Если выставить его раньше, движок
    успевает проверить self.counter < lot_count со старым счётчиком (или
    начать пару со старыми ногами) и молча завершается: светодиод серый,
    сделок нет."""
    global expected_profit, theor_flag, spread_flag, lot_count, legs_swapped, applied_mode
    global trade_counter
    if mode == applied_mode:
        return
    if mode is None:
        applied_mode = None
        set_trading_mode_label('Waiting')
        if engine is not None:
            engine.cleanup()    # выходим из торговли — снимаем активные заявки
        app.add_message('Auto: Waiting — Diff.theor/Diff.spread в промежуточной '
                        'зоне (Diff.eff.position ± Sel.profit / 2), движок ждёт')
        return
    # В Auto число циклов не сбрасываем: возврат в Open из Close/Waiting
    # должен сохранять последнее состояние, выбранное оператором/сигналом.
    auto_applied = (active_mode(app) == 'Auto')
    mode_open = (mode == 'Open')
    expected_profit = expected_profit_open if mode_open else expected_profit_close
    theor_flag = theor_flag_open if mode_open else theor_flag_close
    spread_flag = spread_flag_open if mode_open else spread_flag_close
    # Close закрывает позиции портфеля: число циклов по умолчанию — число
    # полных пар (минимум абсолютных позиций ног). Open начинает новые пары.
    # В Auto НЕ трогаем число циклов: в частности, возврат в Open из Close или
    # Waiting сохраняет последнее состояние, а не сбрасывает его в 1.
    if not auto_applied:
        lot_count = 1 if mode_open else default_lot_count_close()
        app.spinbox_lot_count_var.set(str(lot_count))
    if mode == 'Close' and not legs_swapped:
        swap_legs(app)          # Close: продаём то, что куплено (бывший BUY)
        legs_swapped = True
    elif mode == 'Open' and legs_swapped:
        swap_legs(app)          # Open: возврат к исходному выбору
        legs_swapped = False
    # Смена режима — новая торговая задача: счётчик пар в ноль
    trade_counter = 0
    msg_queue.put(('counter', 0))
    if engine is not None:
        engine.counter = 0
        # Активный движок переключаем на ноги нового режима:
        # снимаем заявки старого направления и пересобираем ноги
        engine.cleanup()
        engine.legs = build_legs()
    # Публикуем режим последним: до этой строки движок ждёт в wait_signal
    applied_mode = mode
    # Новая торговая задача — таймеры возврата Profit в рынок считаем заново
    global _last_trade_time, _last_in_spread_quote_time
    _last_trade_time = monotonic()
    _last_in_spread_quote_time = monotonic()
    set_trading_mode_label(mode)
    app.add_message(f'Режим: {mode} | Профит: {expected_profit:g} | '
                    f'Theor: {theor_flag} | Spread: {spread_flag}')
    # Переворот уже произошёл — сразу пересчитываем Profit противоположного
    # режима по реальной Diff.eff.position
    apply_reversal_preset(app)


def on_mode_change(app):
    """Переключение радиокнопки режима Open/Close/Auto: запоминает выбор
    для движка и применяет действующий режим (в Auto — по сигналу
    Diff.eff.position/Sel.profit с учётом галок Th/Sp, включая Waiting
    в промежуточной зоне). Переход в Auto запрещён, если хотя бы в одном
    наборе (Open или Close) обе галки Th/Sp выключены: сигнал такого набора
    не сработает, и Auto застрянет в Waiting. В ручных режимах движок
    работает по Profit open/close независимо от галок."""
    global radio_mode, last_manual_mode
    mode = app.mode_var.get()
    if mode == 'Auto' and not auto_flags_ok():
        # Возвращаем радиокнопку в последний ручной режим — Auto не применяем
        app.mode_var.set(last_manual_mode)
        radio_mode = last_manual_mode
        app.add_message('Auto запрещён: в наборе Open или Close обе галки Th/Sp '
                        'выключены — включите хотя бы одну галку (Th или Sp) '
                        'в каждом наборе')
        set_mode(app, last_manual_mode)
        return
    radio_mode = mode
    if mode in ('Open', 'Close'):
        last_manual_mode = mode
    set_mode(app, effective_mode(app))


def check_auto_signal(app):
    """Режим Auto (опрос раз в 2 сек из GUI): следит за Diff.theor и
    Diff.spread и переключает Open/Close автоматически; в промежуточной
    зоне — Waiting. В ручных режимах применяет выбранный режим, если он
    ещё не применён (set_mode с уже применённым режимом — no-op).
    Раньше здесь applied_mode сбрасывался в None каждые 2 секунды — из-за
    этого effective_profit получал mode=None и возвращал сырой Профит,
    правило max/min (Close/Open) в движке не работало, хотя предрасчёт
    (по radio_mode) показывал корректный Diff.select.

    Если галки выключили УЖЕ в Auto (переключение сюда было разрешено),
    Auto не сбрасываем: движок остаётся в Waiting. Пишем предупреждение
    один раз, чтобы оператор понимал причину стоянки."""
    global radio_mode, _auto_flags_warned
    mode = active_mode(app)
    if mode != 'Auto':
        set_mode(app, mode)
        return
    radio_mode = 'Auto'
    if not auto_flags_ok():
        if not _auto_flags_warned:
            _auto_flags_warned = True
            app.add_message('Auto: в наборе Open или Close обе галки Th/Sp '
                            'выключены — сигнал не сработает, движок в Waiting. '
                            'Включите хотя бы одну галку (Th или Sp) в каждом наборе')
    else:
        _auto_flags_warned = False
    set_mode(app, effective_mode(app))


def selected_select_profit(app):
    """Применить значение Sel.profit из поля рядом с базовым активом.
    Значения в мёртвой зоне |Sel.profit| < SEL_PROFIT_DEADZONE недопустимы:
    притягиваются к ближайшей границе (±SEL_PROFIT_DEADZONE), чтобы зона
    Waiting не схлопывалась и сигнал Auto не дребезжал у нуля. Ноль и близкие
    к нему значения притягиваются к +SEL_PROFIT_DEADZONE."""
    global select_profit
    text = app.spinbox_select_profit_var.get().strip().replace(',', '.')
    try:
        value = float(text)
    except ValueError:
        return
    if -20.0 <= value <= 20.0:
        if -SEL_PROFIT_DEADZONE < value < SEL_PROFIT_DEADZONE:
            # Мёртвая зона: притягиваем к границе по знаку (0 -> +DEADZONE)
            value = SEL_PROFIT_DEADZONE if value >= 0 else -SEL_PROFIT_DEADZONE
            app.add_message(f'Sel.profit в мёртвой зоне — притянут к границе '
                            f'{value:+.1f} (допустимо |Sel.profit| ≥ '
                            f'{SEL_PROFIT_DEADZONE:g})')
        select_profit = round(value, 1)
        app.spinbox_select_profit_var.set(f'{select_profit:.1f}')
        app.add_message(f'Sel.profit: {select_profit:.1f}')
        # Sel.profit двигает границы P ∓ Sel — подтягиваем Profit open/close
        # к новым границам немедленно (в Auto), затем обновляем предустановку
        reclamp_profits(app)
        # Sel.profit участвует в предустановке переворота — обновляем сразу
        apply_reversal_preset(app)
        write_quoter_json()   # сразу обновить Sel.profit в файле индикатора


def selected_lot_count(app):
    global lot_count
    try:
        lot_count = int(app.spinbox_lot_count_var.get())
        app.add_message(f'Число циклов: {lot_count}')
    except ValueError:
        pass


def selected_limit_gm(app):
    """Применить лимит гарантийного обеспечения (GM) из спинбокса."""
    global limit_gm
    try:
        value = int(app.spinbox_limit_gm_var.get())
    except ValueError:
        return
    limit_gm = max(1, min(100, value))
    app.spinbox_limit_gm_var.set(str(int(limit_gm)))
    app.add_message(f'Лимит GM: {limit_gm:g}% (факт {current_gm():.1f}%)')


def selected_basket_size(app):
    global basket_size
    try:
        basket_size = int(app.spinbox_basket_size.get())
        app.add_message(f'Лотов в заявке: {basket_size}')
    except ValueError:
        pass


def selected_timeout(app):
    global timeout
    try:
        timeout = int(app.spinbox_timeout.get())
        app.add_message(f'Timeout: {timeout}')
    except ValueError:
        pass


def selected_indent(app):
    global indent
    indent = int(app.spinbox_indent_var.get())
    app.add_message(f'Indent (шагов цены): {indent}')


# --- цвета строк «Продажа» / «Покупка» в панели ---
SELL_COLOR = '#8B0000'  # тёмно-красный
BUY_COLOR = '#006400'   # тёмно-зелёный

# --- звуковые сигналы: смена режима в Auto и исполнение пары опционов ---
# winsound есть только в Windows; импорт не должен ронять скрипт на других ОС
try:
    import winsound
except ImportError:
    winsound = None

AUTO_SIGNAL_PREFIX = 'Auto: сработало условие'  # сообщение, по которому играем звук
AUTO_SIGNAL_WAV = os.path.join('assets', 'Windows Proximity Notification.wav')  # смена режима в Auto
PAIR_SIGNAL_PREFIX = 'Пара N'   # сообщение движка об успешном исполнении пары опционов
PAIR_SIGNAL_WAV = os.path.join('assets', 'Speech On.wav')  # сигнал «Пар исполнено»
AUTO_SIGNAL_MIN_INTERVAL = 2.0  # не чаще одного сигнала в N секунд
_last_auto_signal_time = 0.0


def play_sound_file(wav):
    """Проиграть .wav из папки скрипта (абсолютный путь — как есть), не блокируя GUI.

    Если файл не найден или не читается — системный звук Windows, чтобы сигнал
    не пропадал."""
    if winsound is None:
        return
    path = wav if os.path.isabs(wav) else os.path.join(BASE_DIR, wav)
    try:
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        return
    except RuntimeError as e:
        logger.warning(f'Не удалось проиграть {path}: {e}')
    winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)


def play_auto_signal():
    """Проиграть сигнал смены режима торговли в Auto (движок сам переключился
    на Open/Close: Diff.theor/Diff.spread вышли из промежуточной зоны).

    Повторы чаще AUTO_SIGNAL_MIN_INTERVAL гасятся: сообщение о сработке
    может прийти несколько раз подряд при дребезге сигнала."""
    global _last_auto_signal_time
    if winsound is None:
        return
    now = monotonic()
    if now - _last_auto_signal_time < AUTO_SIGNAL_MIN_INTERVAL:
        return
    _last_auto_signal_time = now
    play_sound_file(AUTO_SIGNAL_WAV)


def play_pair_signal():
    """Проиграть сигнал успешного исполнения пары опционов (счётчик «Пар исполнено»)."""
    play_sound_file(PAIR_SIGNAL_WAV)


class App:
    """GUI котировщика. Все обращения из торгового потока идут через msg_queue,
    рабочий цикл движка живёт в отдельном потоке."""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title(f'{filename} — опционный котировщик')
        self.root.geometry('800x605')

        # Панели разделены подвижной границей: ширину каждой задаёт оператор,
        # перетаскивая разделитель мышью
        self.paned = tk.PanedWindow(self.root, orient=tk.HORIZONTAL,
                                    sashwidth=6, sashrelief=tk.RAISED, bd=0)
        self.paned.pack(fill=tk.BOTH, expand=True)

        # Левая панель: управление
        frame_left = tk.Frame(self.paned)
        self.paned.add(frame_left, minsize=220, width=220, padx=5, pady=5)

        # Правая панель: журнал сообщений
        frame_right = tk.Frame(self.paned)
        self.paned.add(frame_right, minsize=250, padx=5, pady=5)
        self.message_text = tk.Text(frame_right, width=76)
        self.message_text.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        scroll = tk.Scrollbar(frame_right, command=self.message_text.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.message_text.config(yscrollcommand=scroll.set)

        # Статус и светодиод — в одну линию
        frame_status = tk.Frame(frame_left)
        frame_status.pack(fill=tk.X)
        self.status_label = tk.Label(frame_status, text='Status: Stopped', width=18, anchor='w')
        self.status_label.pack(side=tk.LEFT)
        self.led_label = tk.Label(frame_status, text='  ', bg='lightgray', width=3, relief=tk.GROOVE)
        self.led_label.pack(side=tk.LEFT, padx=5)

        # Счётчик пар и действующий режим торговли — одной строкой ниже
        frame_counter = tk.Frame(frame_left)
        frame_counter.pack(fill=tk.X)
        self.counter_label = tk.Label(frame_counter, text='Пар исполнено: 0', anchor='w')
        self.counter_label.pack(side=tk.LEFT)
        self.mode_label = tk.Label(frame_counter, text='Режим: —', anchor='w')
        self.mode_label.pack(side=tk.LEFT, padx=(10, 0))

        # Панель таргетов и разниц
        self.target_label_sell = tk.Label(frame_left, text='SELL: ', anchor='w', width=45)
        self.target_label_sell.pack(fill=tk.X)
        self.target_label_buy = tk.Label(frame_left, text='BUY: ', anchor='w', width=45)
        self.target_label_buy.pack(fill=tk.X)
        self.difference_pos_label = tk.Label(frame_left, text='Diff.eff.pos: ',
                                             anchor='w', width=45)
        self.difference_pos_label.pack(fill=tk.X)
        self.difference_theor_label = tk.Label(frame_left, text='Diff.theor: ',
                                               anchor='w', width=45)
        self.difference_theor_label.pack(fill=tk.X)
        self.difference_spread_label = tk.Label(frame_left, text='Diff.spread: ',
                                                anchor='w', width=45)
        self.difference_spread_label.pack(fill=tk.X)

        # Базовый актив и Sel.profit — в одной строке
        frame_base_asset_title = tk.Frame(frame_left)
        frame_base_asset_title.pack(fill=tk.X)
        tk.Label(frame_base_asset_title, text='Базовый актив:').pack(side=tk.LEFT)
        tk.Label(frame_base_asset_title, text='Sel.profit').pack(side=tk.RIGHT)

        frame_base_asset = tk.Frame(frame_left)
        frame_base_asset.pack(fill=tk.X)
        self.combobox_base_asset = ttk.Combobox(frame_base_asset, values=list(MAP.keys()), width=7)
        self.combobox_base_asset.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.combobox_base_asset.bind('<<ComboboxSelected>>',
                                      lambda event: on_base_asset_change(event, self))
        self.spinbox_select_profit_var = tk.StringVar(value=f'{select_profit:.1f}')
        self.spinbox_select_profit = tk.Spinbox(frame_base_asset, from_=-20.0, to=20.0,
                                                increment=0.1, format='%.1f', width=5,
                                                textvariable=self.spinbox_select_profit_var,
                                                command=lambda: selected_select_profit(self))
        self.spinbox_select_profit.pack(side=tk.RIGHT, padx=(5, 0))
        self.spinbox_select_profit.bind('<Return>',
                                        lambda event: selected_select_profit(self))
        self.spinbox_select_profit.bind('<FocusOut>',
                                        lambda event: selected_select_profit(self))

        # Дата экспирации
        tk.Label(frame_left, text='Дата экспирации:').pack(anchor='w')
        self.combobox_expire = ttk.Combobox(frame_left, values=[], width=12)
        self.combobox_expire.pack(fill=tk.X)
        self.combobox_expire.bind('<<ComboboxSelected>>',
                                  lambda event: on_expiration_date_change(event, self))

        # Опцион продажи
        frame_opt_sell_title = tk.Frame(frame_left)
        frame_opt_sell_title.pack(fill=tk.X)
        tk.Label(frame_opt_sell_title, text='Продажа:', fg=SELL_COLOR).pack(side=tk.LEFT)
        self.option_sell_pos_label = tk.Label(frame_opt_sell_title, text='', anchor='w',
                                              fg=SELL_COLOR)
        self.option_sell_pos_label.pack(side=tk.LEFT)
        frame_opt_sell = tk.Frame(frame_left)
        frame_opt_sell.pack(fill=tk.X)
        self.option_type_sell = tk.StringVar(value='C')
        tk.Radiobutton(frame_opt_sell, text='Call', variable=self.option_type_sell, value='C',
                       command=lambda: get_option_type_sell(self)).pack(side=tk.LEFT)
        tk.Radiobutton(frame_opt_sell, text='Put', variable=self.option_type_sell, value='P',
                       command=lambda: get_option_type_sell(self)).pack(side=tk.LEFT)
        self.combobox_sell = ttk.Combobox(frame_left, values=[], width=14)
        self.combobox_sell.pack(fill=tk.X)
        self.combobox_sell.bind('<<ComboboxSelected>>', lambda event: selected_sell(self))

        # Опцион покупки
        frame_opt_buy_title = tk.Frame(frame_left)
        frame_opt_buy_title.pack(fill=tk.X)
        tk.Label(frame_opt_buy_title, text='Покупка:', fg=BUY_COLOR).pack(side=tk.LEFT)
        self.option_buy_pos_label = tk.Label(frame_opt_buy_title, text='', anchor='w',
                                             fg=BUY_COLOR)
        self.option_buy_pos_label.pack(side=tk.LEFT)
        frame_opt_buy = tk.Frame(frame_left)
        frame_opt_buy.pack(fill=tk.X)
        self.option_type_buy = tk.StringVar(value='P')
        tk.Radiobutton(frame_opt_buy, text='Call', variable=self.option_type_buy, value='C',
                       command=lambda: get_option_type_buy(self)).pack(side=tk.LEFT)
        tk.Radiobutton(frame_opt_buy, text='Put', variable=self.option_type_buy, value='P',
                       command=lambda: get_option_type_buy(self)).pack(side=tk.LEFT)
        self.combobox_buy = ttk.Combobox(frame_left, values=[], width=14)
        self.combobox_buy.pack(fill=tk.X)
        self.combobox_buy.bind('<<ComboboxSelected>>', lambda event: selected_buy(self))

        # Профит и флаг Theor: два набора — для режима Open и для режима Close
        frame_profit_open = tk.Frame(frame_left)
        frame_profit_open.pack(fill=tk.X)
        tk.Label(frame_profit_open, text='Profit open:').pack(side=tk.LEFT)
        self.spinbox_profit_open_var = tk.StringVar(value=f'{expected_profit_open:.2f}')
        self.spinbox_profit_open = tk.Spinbox(frame_profit_open, from_=-20.0, to=20.0, increment=0.01,
                                              format='%.2f',
                                              textvariable=self.spinbox_profit_open_var, width=5,
                                              command=lambda: selected_profit(self, self.spinbox_profit_open_var))
        self.spinbox_profit_open.pack(side=tk.LEFT, padx=5)
        self.spinbox_profit_open.bind('<Return>', lambda e: selected_profit(self, self.spinbox_profit_open_var))
        self.spinbox_profit_open.bind('<FocusOut>', lambda e: selected_profit(self, self.spinbox_profit_open_var))
        self.spinbox_profit_open.bind('<KeyRelease>',
                                      lambda e: selected_profit(self, self.spinbox_profit_open_var, rewrite=False))  # при вводе поле не трогаем
        self.theor_var_open = tk.BooleanVar(value=theor_flag_open)
        self.spread_var_open = tk.BooleanVar(value=spread_flag_open)
        tk.Checkbutton(frame_profit_open, text='Th', variable=self.theor_var_open,
                       command=lambda: toggle_flags(self, self.theor_var_open,
                                                self.spread_var_open, True)).pack(side=tk.LEFT, padx=5)
        tk.Checkbutton(frame_profit_open, text='Sp', variable=self.spread_var_open,
                       command=lambda: toggle_flags(self, self.theor_var_open,
                                                self.spread_var_open, True)).pack(side=tk.LEFT, padx=2)

        frame_profit_close = tk.Frame(frame_left)
        frame_profit_close.pack(fill=tk.X)
        tk.Label(frame_profit_close, text='Profit close:').pack(side=tk.LEFT)
        self.spinbox_profit_close_var = tk.StringVar(value=f'{expected_profit_close:.2f}')
        self.spinbox_profit_close = tk.Spinbox(frame_profit_close, from_=-20.0, to=20.0, increment=0.01,
                                               format='%.2f',
                                               textvariable=self.spinbox_profit_close_var, width=5,
                                               command=lambda: selected_profit(self, self.spinbox_profit_close_var))
        self.spinbox_profit_close.pack(side=tk.LEFT, padx=5)
        self.spinbox_profit_close.bind('<Return>', lambda e: selected_profit(self, self.spinbox_profit_close_var))
        self.spinbox_profit_close.bind('<FocusOut>', lambda e: selected_profit(self, self.spinbox_profit_close_var))
        self.spinbox_profit_close.bind('<KeyRelease>',
                                       lambda e: selected_profit(self, self.spinbox_profit_close_var, rewrite=False))  # при вводе поле не трогаем
        self.theor_var_close = tk.BooleanVar(value=theor_flag_close)
        self.spread_var_close = tk.BooleanVar(value=spread_flag_close)
        tk.Checkbutton(frame_profit_close, text='Th', variable=self.theor_var_close,
                       command=lambda: toggle_flags(self, self.theor_var_close,
                                                 self.spread_var_close, False)).pack(side=tk.LEFT, padx=5)
        tk.Checkbutton(frame_profit_close, text='Sp', variable=self.spread_var_close,
                       command=lambda: toggle_flags(self, self.theor_var_close,
                                                 self.spread_var_close, False)).pack(side=tk.LEFT, padx=2)

        # Число циклов
        self.spinbox_lot_count_var = tk.StringVar(value=str(lot_count))
        frame_lot = tk.Frame(frame_left)
        frame_lot.pack(fill=tk.X)
        tk.Label(frame_lot, text='Число циклов:').pack(side=tk.LEFT)
        self.spinbox_lot_count = tk.Spinbox(frame_lot, from_=1, to=100, increment=1,
                                            textvariable=self.spinbox_lot_count_var, width=4,
                                            command=lambda: selected_lot_count(self))
        self.spinbox_lot_count.pack(side=tk.LEFT)
        # Лимит гарантийного обеспечения (GM) — на одной линии с числом циклов
        tk.Label(frame_lot, text='GM,%:').pack(side=tk.LEFT, padx=(6, 1))
        self.spinbox_limit_gm_var = tk.StringVar(value=str(int(limit_gm)))
        self.spinbox_limit_gm = tk.Spinbox(frame_lot, from_=1, to=100, increment=1,
                                           textvariable=self.spinbox_limit_gm_var, width=4,
                                           command=lambda: selected_limit_gm(self))
        self.spinbox_limit_gm.pack(side=tk.LEFT)
        self.spinbox_limit_gm.bind('<Return>', lambda event: selected_limit_gm(self))
        self.spinbox_limit_gm.bind('<FocusOut>', lambda event: selected_limit_gm(self))

        # Размер заявки
        self.spinbox_basket_size_var = tk.StringVar(value=str(basket_size))
        frame_basket = tk.Frame(frame_left)
        frame_basket.pack(fill=tk.X)
        tk.Label(frame_basket, text='Лотов в заявке:').pack(side=tk.LEFT)
        self.spinbox_basket_size = tk.Spinbox(frame_basket, from_=1, to=100, increment=1,
                                              textvariable=self.spinbox_basket_size_var, width=5,
                                              command=lambda: selected_basket_size(self))
        self.spinbox_basket_size.pack(side=tk.LEFT)

        # Timeout
        self.spinbox_timeout_var = tk.StringVar(value=str(timeout))
        frame_timeout = tk.Frame(frame_left)
        frame_timeout.pack(fill=tk.X)
        tk.Label(frame_timeout, text='Timeout, сек:').pack(side=tk.LEFT)
        self.spinbox_timeout = tk.Spinbox(frame_timeout, from_=1, to=60, increment=1,
                                          textvariable=self.spinbox_timeout_var, width=5,
                                          command=lambda: selected_timeout(self))
        self.spinbox_timeout.pack(side=tk.LEFT)

        # Indent
        self.spinbox_indent_var = tk.StringVar(value=str(indent))
        frame_indent = tk.Frame(frame_left)
        frame_indent.pack(fill=tk.X)
        tk.Label(frame_indent, text='Indent, шагов:').pack(side=tk.LEFT)
        self.spinbox_indent = tk.Spinbox(frame_indent, from_=0, to=20, increment=1,
                                         textvariable=self.spinbox_indent_var, width=5,
                                         command=lambda: selected_indent(self))
        self.spinbox_indent.pack(side=tk.LEFT)

        # Кнопки
        frame_buttons = tk.Frame(frame_left)
        frame_buttons.pack(fill=tk.X, pady=10)
        tk.Button(frame_buttons, text='Старт', width=10, command=self.start_quoter).pack(side=tk.LEFT, padx=2, expand=True)
        tk.Button(frame_buttons, text='Стоп', width=10, command=self.stop_quoter).pack(side=tk.LEFT, padx=2, expand=True)

        frame_exit = tk.Frame(frame_left)
        frame_exit.pack(fill=tk.X)
        tk.Button(frame_exit, text='Выход', width=10, command=self.exit).pack()

        # Режим работы: Open/Close — переключает активный набор Профит/Theor
        self.mode_var = tk.StringVar(value='Open')
        frame_mode = tk.Frame(frame_left)
        frame_mode.pack(fill=tk.X)
        for text in ('Open', 'Close', 'Auto'):
            tk.Radiobutton(frame_mode, text=text, value=text,
                           variable=self.mode_var,
                           command=lambda: on_mode_change(self)).pack(side=tk.LEFT, expand=True)

        self.quoter_thread = None
        self.root.after(100, self._poll_messages)
        self._refresh_csv()  # первое обновление после запуска GUI
        self._schedule_preview()

    def _schedule_preview(self):
        # Тело обёрнуто в try/except/finally: любое исключение внутри
        # (check_auto_signal -> set_mode -> build_legs/swap_legs и т.п.) не
        # должно обрывать цепочку фоновых обновлений. Таймер перезаводим
        # ВСЕГДА, в finally, иначе Auto перестанет переключаться, а движок
        # навсегда зависнет в ветке ожидания применения режима.
        try:
            check_auto_signal(self)  # режим Auto: переключение по сигналу
            # (Diff.eff.position и Sel.profit против включённых галками Diff.theor/Diff.spread)
            if not running and dataname_sell and dataname_buy:
                # Предустановка переворота: в ручном режиме и Auto на стоянке
                # панель движка не обновляется, поэтому пересчитываем здесь
                apply_reversal_preset(self)
                values = preview_targets(self, verbose=False)
                # Стартовые Profit после выбора обеих ног: если данных ещё не
                # было, повторяем на каждом предрасчёте до успешного применения
                if install_initial_profits(self, values):
                    preview_targets(self, verbose=False)  # таргеты по новым Profit
            # Динамическая запись исходных данных для индикатора
            write_quoter_json()
        except Exception as e:
            logger.error(f'Ошибка фонового обновления (_schedule_preview): {e}')
            logger.error(traceback.format_exc())
        finally:
            # Таймер перезаводим всегда — даже после исключения
            self.root.after(2000, self._schedule_preview)

    def add_message(self, text):
        msg_queue.put(('msg', str(text)))

    def _refresh_eff_position(self):
        """Пересчитать и показать Diff.eff.position (после сделки/обновления)."""
        if not dataname_sell or not dataname_buy:
            return
        diff_pos, eff_sell, eff_buy, pos_real = effective_position_diff()
        if diff_pos is None:
            return
        self.difference_pos_label.config(
            text=f'Diff.eff.position, % : {diff_pos:.2f}')
        apply_reversal_preset(self, diff_pos, pos_real)

    def _refresh_csv(self):
        try:
            refresh_trades()
            update_option_pos_labels(self)  # позиция меняется по мере исполнения сделок
        except Exception as e:
            logger.error(f'Ошибка обновления кэша сделок: {e}')
        finally:
            # Таймер перезаводим всегда, иначе цепочка обновлений оборвётся
            self.root.after(TRADES_REFRESH_MS, self._refresh_csv)

    def _poll_messages(self):
        # Обработку каждого сообщения оборачиваем отдельно: битый снимок
        # панели не должен уносить весь цикл. Таймер перезаводим в finally —
        # иначе обновление GUI (и предустановка Profit из 'panel') оборвётся
        # навсегда после первого исключения.
        try:
            while True:
                try:
                    kind, value = msg_queue.get_nowait()
                except Empty:
                    break
                try:
                    self._handle_message(kind, value)
                except Exception as e:
                    logger.error(f'Ошибка обработки сообщения GUI ({kind}): {e}')
                    logger.error(traceback.format_exc())
        finally:
            self.root.after(100, self._poll_messages)

    def _handle_message(self, kind, value):
        if kind == 'msg':
            self.message_text.insert('end', value + '\n')
            self.message_text.see('end')
            if str(value).startswith(AUTO_SIGNAL_PREFIX):
                play_auto_signal()
            elif str(value).startswith(PAIR_SIGNAL_PREFIX):
                play_pair_signal()
        elif kind == 'led':
            self.led_label.config(bg=value)
        elif kind == 'status':
            self.status_label.config(text=f'Status: {value}')
        elif kind == 'counter':
            self.counter_label.config(text=f'Пар исполнено: {value}')
        elif kind == 'mode':
            self.mode_label.config(text=f'Режим: {value}')
        elif kind == 'profit':
            # Поджатие таргет-цен в Auto: показать новое значение Profit
            profit_mode, profit_value = value
            (self.spinbox_profit_open_var if profit_mode == 'Open'
             else self.spinbox_profit_close_var).set(f'{profit_value:.2f}')
        elif kind == 'refresh_eff':
            self._refresh_eff_position()
        elif kind == 'panel':
            self.target_label_sell.config(text=value['sell'])
            self.target_label_buy.config(text=value['buy'])
            dp = value.get('diff_pos')
            self.difference_pos_label.config(
                text='Diff.eff.position, % : ' + (f'{dp:.2f}' if dp is not None else '—'))
            self.difference_theor_label.config(
                text=f'Diff.theor, % : {value["diff_theor"]:.2f}')
            ds = value.get('diff_spread')
            self.difference_spread_label.config(
                text='Diff.spread, % : ' + (f'{ds:.2f}' if ds is not None else '—')
                + (' (заморожен)' if value.get('diff_spread_frozen') else ''))
            # Предустановка переворота: Profit противоположного режима
            # пересчитывается по свежей Diff.eff.position
            apply_reversal_preset(self, value.get('diff_pos'),
                                  value.get('pos_real', False))
            # Стартовые Profit после смены ног (если ещё не применились)
            install_initial_profits(self, value)

    def start_quoter(self):
        global engine
        if running:
            return
        if not dataname_sell or not dataname_buy \
                or dataname_sell not in options_data or dataname_buy not in options_data:
            self.add_message('Выберите оба опциона пары')
            return
        selected_profit(self, self.spinbox_profit_open_var, rewrite=False)
        selected_profit(self, self.spinbox_profit_close_var, rewrite=False)
        toggle_theor(self, self.theor_var_open)
        toggle_theor(self, self.theor_var_close)
        # Проверка Auto — ПОСЛЕ синхронизации флагов с галками GUI
        if active_mode(self) == 'Auto' and not auto_flags_ok():
            self.add_message('Старт в Auto запрещён: в наборе Open или Close обе '
                             'галки Th/Sp выключены — включите хотя бы одну галку '
                             '(Th или Sp) в каждом наборе')
            return
        selected_timeout(self)
        selected_indent(self)
        selected_basket_size(self)
        selected_lot_count(self)
        selected_limit_gm(self)
        # Старт — новая торговая задача: таймеры возврата Profit в рынок заново
        global _last_trade_time, _last_in_spread_quote_time
        _last_trade_time = monotonic()
        _last_in_spread_quote_time = monotonic()
        engine = QuoterEngine(build_legs())
        self.quoter_thread = Thread(target=engine.run, name='QuoterThread', daemon=True)
        self.quoter_thread.start()
        self.add_message('Котировщик запущен')

    def stop_quoter(self):
        global running
        running = False
        self.add_message('Стоп: останавливаем цикл и снимаем активные заявки')
        if engine is not None:
            engine.cleanup()

    def exit(self):
        global running
        running = False
        if engine is not None:
            engine.cleanup()
        unsubscribe_all()
        try:
            fp_provider.on_order.unsubscribe(_on_order)
            fp_provider.on_trade.unsubscribe(_on_trade)
            fp_provider.on_quote.unsubscribe(_on_new_quotes)
        except Exception as e:
            logger.error(f'Ошибка отписки от событий: {e}')
        fp_provider.close_channel()
        ap_provider.close_web_socket()
        sleep(2)
        if self.quoter_thread:
            self.quoter_thread.join(timeout=5)
        self.root.destroy()


# ----------------------------------------------------------------------------
# Bootstrap
# ----------------------------------------------------------------------------
logger = logging.getLogger(filename)
logging.basicConfig(
    level=logging.INFO,  # Уровень логируемых событий NOTSET/DEBUG/INFO/WARNING/ERROR/CRITICAL
    format='%(asctime)s %(levelname)s %(message)s',
    handlers=[logging.StreamHandler(),
              logging.FileHandler(f'{filename}.log', encoding='utf-8')])

schedule = Futures()
fp_provider = FinamPy()  # Подключаемся ко всем торговым счетам
ap_provider = AlorPy()  # Подключаемся ко всем торговым счетам
# Подписываемся на события
fp_provider.on_quote.subscribe(_on_new_quotes)  # Подписываемся на котировки
fp_provider.on_order.subscribe(_on_order)      # Подписываемся на заявки
fp_provider.on_trade.subscribe(_on_trade)      # Подписываемся на сделки
Thread(target=fp_provider.subscribe_orders_thread,
       name='SubscriptionOrdersThread').start()
Thread(target=fp_provider.subscribe_trades_thread,
       name='SubscriptionTradesThread').start()
# Подписка на информацию по аккаунту
if not fp_provider.account_ids:
    fp_provider.account_ids = list(fp_provider.token_details().account_ids)
if fp_provider.account_ids:
    account_id = fp_provider.account_ids[0]
    fp_provider.on_account_info.subscribe(_on_account_info)
    Thread(target=fp_provider.subscribe_account_thread,
           name='AccountThread', args=(account_id,)).start()
refresh_trades()
sleep(5)  # Ждем 5 секунд

if __name__ == "__main__":
    app = App()
    app_instance = app
    app.root.mainloop()
