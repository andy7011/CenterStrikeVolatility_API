"""
Уровни поддержки/сопротивления — Python-порт Pine Script индикатора "Уровни".
Ручной запуск окна
     Можно запустить без дашборда:
     python chart_line.py --ticker RIZ6
     Дополнительно:
     python chart_line.py --ticker SiZ6 --timeframe M15 --poll 3
     python chart_line.py --ticker RIZ6 --source Close/Open --channel-width 10 --max-levels 25 --min-strength 1
Что исправлено по сравнению с Examples/indicators.py:
  * ширина канала считается по последним 300 барам (highest(300)/lowest(300));
  * пивоты определяются строго, без ложных срабатываний на плато;
  * кластеризация, сила уровня и удаление перекрытий повторяют
    get_sr_vals() / check_sr() / find_loc() из Pine;
  * mid округляется до шага цены (tick_size), а не до 2 знаков;
  * маркеры ставятся по времени бара, а не по индексу DataFrame;
  * параметры Source, ширина канала, макс. уровней и мин. сила настраиваются.

Публичный API:
    calculate_sr_levels(df, settings=None, **overrides) -> pd.DataFrame
    draw_sr_levels(chart, bars, sr_df, settings=None, **overrides)
    plot_sr_levels(df, settings=None, chart=None, **overrides) -> (chart, sr_df)

Live-режим и Plotly/Dash:
    LiveSRLevels()                       — кэш уровней с пересчётом по новому бару
    get_live_sr_levels(cache_key, df, ...) — глобальный live-кэш по ключу
    add_sr_levels_to_plotly(fig, df_all, ...) — добавить уровни в Plotly-график
    build_candles_figure(df, ...)        — готовый Plotly-график свечей с уровнями

Отдельное окно LightweightCharts по CSV (для Dash-колбэка):
    load_bars_csv(path)                  — чтение баров из data/Finam/*.txt
    resolve_bars_csv(ticker)             — поиск файла баров тикера
    run_live_chart_window(ticker, ...)   — окно с автоперечитыванием уровней
    show_sr_chart_window(ticker, ...)    — показать/обновить окно из Dash
    close_sr_chart_window()              — закрыть окно

Маркеры сделок базового актива:
    Окно каждые poll_interval секунд дочитывает новые сделки базового актива
    из архива data/Finam/Finam_Stream_Trades_ALL.csv (TradesTailReader) и
    рисует их на графике: покупка — зелёный треугольник остриём вверх,
    продажа — красный треугольник остриём вниз. Чтение инкрементальное
    (tail), только по завершённым строкам, поэтому не конфликтует с
    дозаписью файла другим процессом.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

try:
    import plotly.graph_objects as go
except ImportError:  # Plotly нужен только для Dash/Plotly-функций
    go = None

if TYPE_CHECKING:  # Импорт только для аннотаций, webview в рантайме не нужен
    from FinLabPy.Plot.LightweightCharts import Chart


SOURCE_HIGH_LOW = 'High/Low'
SOURCE_CLOSE_OPEN = 'Close/Open'


# Начальные параметры (значения по умолчанию соответствуют заданию и Pine).
DEFAULT_SETTINGS: Dict[str, Any] = {
    # Период поиска точек разворота (Pine: 4-30).
    'prd': 10,
    # Источник точек разворота: 'High/Low' или 'Close/Open'.
    'source': SOURCE_HIGH_LOW,
    # Максимальное количество точек разворота (Pine: 5-50).
    'max_num_pp': 20,
    # Максимальная ширина канала, %.
    'channel_width_pct': 10.0,
    # Максимальное количество уровней (Pine: 1-25).
    'max_num_sr': 25,
    # Минимальная сила уровня (Pine: 1-10).
    'min_strength': 1,
    # Оформление уровней.
    'linestyle': 'Solid',          # 'Solid' | 'Dotted' | 'Dashed'
    'linewidth': 1,                # 1..4
    'resistance_color': '#FF5252',
    'support_color': '#69FF69',
    # Показывать точки разворота.
    'show_pp': False,
    # Показывать подписи цен у уровней (как label в Pine).
    'show_price_labels': True,
    # Шаг цены (аналог syminfo.mintick). None — определить по данным.
    'tick_size': None,
    # Сколько уровней рисовать. None — все найденные.
    # В оригинальном Pine жёстко рисуется не более 10 уровней.
    'max_draw_lines': None,
}

_LINE_STYLES = {
    'Solid': 'solid',
    'Dotted': 'dotted',
    'Dashed': 'dashed',
}

# Plotly использует другие имена стилей линий.
_PLOTLY_LINE_STYLES = {
    'Solid': 'solid',
    'Dotted': 'dot',
    'Dashed': 'dash',
}


# ---------------------------------------------------------------------------
# Настройки
# ---------------------------------------------------------------------------

def _merge_settings(settings: Optional[Dict[str, Any]] = None,
                    overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = dict(DEFAULT_SETTINGS)
    if settings:
        cfg.update(settings)
    if overrides:
        cfg.update(overrides)
    _validate_settings(cfg)
    return cfg


def _validate_settings(cfg: Dict[str, Any]) -> None:
    if cfg['source'] not in (SOURCE_HIGH_LOW, SOURCE_CLOSE_OPEN):
        raise ValueError(
            f"source должен быть '{SOURCE_HIGH_LOW}' или '{SOURCE_CLOSE_OPEN}', "
            f"получено: {cfg['source']!r}"
        )
    if not 4 <= int(cfg['prd']) <= 30:
        raise ValueError(f"prd должен быть в диапазоне 4..30, получено: {cfg['prd']}")
    if not 5 <= int(cfg['max_num_pp']) <= 50:
        raise ValueError(
            f"max_num_pp должен быть в диапазоне 5..50, получено: {cfg['max_num_pp']}"
        )
    if float(cfg['channel_width_pct']) < 1:
        raise ValueError(
            f"channel_width_pct должен быть >= 1, получено: {cfg['channel_width_pct']}"
        )
    if not 1 <= int(cfg['max_num_sr']) <= 25:
        raise ValueError(
            f"max_num_sr должен быть в диапазоне 1..25, получено: {cfg['max_num_sr']}"
        )
    if not 1 <= int(cfg['min_strength']) <= 10:
        raise ValueError(
            f"min_strength должен быть в диапазоне 1..10, получено: {cfg['min_strength']}"
        )
    if cfg['linestyle'] not in _LINE_STYLES:
        raise ValueError(
            f"linestyle должен быть одним из {list(_LINE_STYLES)}, "
            f"получено: {cfg['linestyle']!r}"
        )
    if not 1 <= int(cfg['linewidth']) <= 4:
        raise ValueError(
            f"linewidth должен быть в диапазоне 1..4, получено: {cfg['linewidth']}"
        )
    if cfg['tick_size'] is not None and float(cfg['tick_size']) <= 0:
        raise ValueError(f"tick_size должен быть > 0, получено: {cfg['tick_size']}")
    if cfg['max_draw_lines'] is not None and int(cfg['max_draw_lines']) < 1:
        raise ValueError(
            f"max_draw_lines должен быть >= 1 или None, получено: {cfg['max_draw_lines']}"
        )


# ---------------------------------------------------------------------------
# Пивоты
# ---------------------------------------------------------------------------

def _require_columns(df: pd.DataFrame, columns: Tuple[str, ...]) -> None:
    missing = [col for col in columns if col not in df.columns]
    if missing:
        raise ValueError(f"В DataFrame отсутствуют колонки: {missing}")


def _pivot_sources(df: pd.DataFrame, source: str) -> Tuple[np.ndarray, np.ndarray]:
    """src1/src2 из Pine в зависимости от ppsrc."""
    if source == SOURCE_HIGH_LOW:
        _require_columns(df, ('high', 'low'))
        return (df['high'].to_numpy(dtype=float),
                df['low'].to_numpy(dtype=float))

    if source == SOURCE_CLOSE_OPEN:
        _require_columns(df, ('open', 'close'))
        close = df['close'].to_numpy(dtype=float)
        open_ = df['open'].to_numpy(dtype=float)
        return np.maximum(close, open_), np.minimum(close, open_)

    raise ValueError(f"Неизвестный source: {source!r}")


def find_pivot_points(df: pd.DataFrame,
                      prd: int = 10,
                      source: str = SOURCE_HIGH_LOW
                      ) -> Tuple[pd.Series, pd.Series]:
    """
    Аналог Pine:
        pivothigh(src1, prd, prd)
        pivotlow(src2, prd, prd)

    Пивот — значение, строго большее (меньшее) всех prd баров слева и справа.
    """
    src_high, src_low = _pivot_sources(df, source)
    n = len(df)
    ph = np.full(n, np.nan)
    pl = np.full(n, np.nan)

    for i in range(prd, n - prd):
        if src_high[i] > src_high[i - prd:i].max() and \
                src_high[i] > src_high[i + 1:i + prd + 1].max():
            ph[i] = src_high[i]

        if src_low[i] < src_low[i - prd:i].min() and \
                src_low[i] < src_low[i + 1:i + prd + 1].min():
            pl[i] = src_low[i]

    return pd.Series(ph, index=df.index), pd.Series(pl, index=df.index)


# ---------------------------------------------------------------------------
# Шаг цены
# ---------------------------------------------------------------------------

def _decimal_tick_size(values) -> float:
    decimals = 0
    for value in values[:1000]:
        text = f"{float(value):.10f}".rstrip('0')
        if '.' in text:
            decimals = max(decimals, len(text.split('.')[1]))
    return 10.0 ** (-decimals) if decimals > 0 else 1.0


def _infer_tick_size(df: pd.DataFrame) -> float:
    """
    Определяет шаг цены по данным OHLC.

    Использует НОД минимальных разностей между уникальными ценами,
    поэтому для фьючерсов (например, RIZ6 с шагом 10) шаг определяется
    корректнее, чем только по количеству знаков после запятой.
    Для более точного результата передайте tick_size явно.
    """
    arrays = []
    for col in ('open', 'high', 'low', 'close'):
        if col in df.columns:
            arrays.append(df[col].dropna().to_numpy(dtype=float))

    if not arrays:
        return 1.0

    values = np.unique(np.concatenate(arrays))
    values = values[np.isfinite(values)]
    if values.size < 2:
        return _decimal_tick_size(values)

    diffs = np.diff(values)
    diffs = diffs[diffs > 1e-12]
    if diffs.size == 0:
        return 1.0

    scale = 1_000_000_000
    ints = np.rint(diffs * scale).astype(np.int64)
    ints = ints[ints > 0]
    if ints.size == 0:
        return 1.0

    tick = float(np.gcd.reduce(ints)) / scale
    decimal_tick = _decimal_tick_size(values)
    # Защита от «дробного шума»: шаг не должен быть мельче точности цен.
    if decimal_tick > 0 and tick < decimal_tick / 10.0:
        tick = decimal_tick
    return tick


def _round_it(value: float, tick: float) -> float:
    """Pine: round(value / syminfo.mintick) * syminfo.mintick."""
    if tick is None or tick <= 0:
        return float(value)
    scaled = value / tick
    # Pine round() округляет половину от нуля, а не "к чётному" как Python round().
    rounded = np.floor(scaled + 0.5) if scaled >= 0 else np.ceil(scaled - 0.5)
    return round(float(rounded * tick), 10)


# ---------------------------------------------------------------------------
# Алгоритм уровней (порт Pine)
# ---------------------------------------------------------------------------

def _get_sr_band(pivotvals: List[float], ind: int, cwidth: float) -> Tuple[float, float, int]:
    """Pine get_sr_vals()."""
    lo = pivotvals[ind]
    hi = lo
    numpp = 0

    for cpp in pivotvals:
        wdth = hi - cpp if cpp <= lo else cpp - lo
        if wdth <= cwidth:
            lo = cpp if cpp <= lo else lo
            hi = cpp if cpp > lo else hi
            numpp += 1

    return hi, lo, numpp


def _find_loc(strengths: List[int], strength: int) -> int:
    """Pine find_loc(): позиция вставки в массив, отсортированный по убыванию силы."""
    ret = len(strengths)
    for i in range(len(strengths) - 1, -1, -1):
        if strength <= strengths[i]:
            break
        ret = i
    return ret


def _check_sr(up: List[float], dn: List[float], strengths: List[int],
              hi: float, lo: float, strength: int) -> bool:
    """Pine check_sr(): удаляет перекрывающийся уровень с меньшей силой."""
    if not up:
        return True

    for i in range(len(up)):
        if lo <= up[i] <= hi or lo <= dn[i] <= hi:
            if strength >= strengths[i]:
                strengths.pop(i)
                up.pop(i)
                dn.pop(i)
                return True
            return False
    return True


def calculate_sr_levels(df: pd.DataFrame,
                        settings: Optional[Dict[str, Any]] = None,
                        **overrides: Any) -> pd.DataFrame:
    """
    Рассчитывает уровни поддержки/сопротивления на конец переданных данных.

    :param df: DataFrame с колонками high/low (+ open/close для 'Close/Open').
    :param settings: словарь настроек (см. DEFAULT_SETTINGS).
    :param overrides: любые настройки из DEFAULT_SETTINGS как именованные аргументы.
    :return: DataFrame с колонками mid, strength, is_resistance.
    """
    cfg = _merge_settings(settings, overrides)
    _require_columns(df, ('high', 'low', 'close'))

    prd = int(cfg['prd'])
    max_num_pp = int(cfg['max_num_pp'])
    max_num_sr = int(cfg['max_num_sr'])
    min_strength = int(cfg['min_strength'])

    ph, pl = find_pivot_points(df, prd, cfg['source'])
    ph_values = ph.to_numpy()
    pl_values = pl.to_numpy()

    # Pine: array.unshift + pop — новые точки первыми, не больше max_num_pp.
    pivotvals: List[float] = []
    for i in range(len(df)):
        if not np.isnan(ph_values[i]) or not np.isnan(pl_values[i]):
            pivotvals.insert(0, ph_values[i] if not np.isnan(ph_values[i]) else pl_values[i])
            if len(pivotvals) > max_num_pp:
                pivotvals.pop()

    if not pivotvals:
        return pd.DataFrame(columns=['mid', 'strength', 'is_resistance'])

    # Pine: cwidth = (highest(300) - lowest(300)) * ChannelW / 100.
    window = df.iloc[max(0, len(df) - 300):]
    cwidth = ((window['high'].max() - window['low'].min())
              * float(cfg['channel_width_pct']) / 100.0)

    tick = cfg['tick_size']
    tick = _infer_tick_size(df) if tick is None else float(tick)

    up: List[float] = []
    dn: List[float] = []
    strengths: List[int] = []

    for x in range(len(pivotvals)):
        hi, lo, strength = _get_sr_band(pivotvals, x, cwidth)
        if not _check_sr(up, dn, strengths, hi, lo, strength):
            continue

        loc = _find_loc(strengths, strength)
        if loc < max_num_sr and strength >= min_strength:
            strengths.insert(loc, strength)
            up.insert(loc, hi)
            dn.insert(loc, lo)

            if len(strengths) > max_num_sr:
                strengths.pop()
                up.pop()
                dn.pop()

    last_close = float(df['close'].iloc[-1])

    result = []
    for hi, lo, strength in zip(up, dn, strengths):
        mid = _round_it((hi + lo) / 2.0, tick)
        result.append({
            'mid': mid,
            'strength': strength,
            'is_resistance': mid >= last_close,
        })

    return pd.DataFrame(result, columns=['mid', 'strength', 'is_resistance'])


# ---------------------------------------------------------------------------
# Отрисовка
# ---------------------------------------------------------------------------

def _bar_times(bars: pd.DataFrame) -> List[Any]:
    """Возвращает время баров из той же колонки, что использует chart.set()."""
    if 'date' in bars.columns:
        values = bars['date'].to_numpy()
    elif 'datetime' in bars.columns:
        values = bars['datetime'].to_numpy()
    elif 'time' in bars.columns:
        values = bars['time'].to_numpy()
    elif isinstance(bars.index, pd.DatetimeIndex):
        values = bars.index.to_numpy()
    else:
        raise ValueError(
            "Не удалось определить время баров: нужна колонка 'date'/'time' "
            "или DatetimeIndex."
        )

    if np.issubdtype(values.dtype, np.datetime64):
        return [pd.Timestamp(value) for value in values]
    return list(values)


def _add_markers_aligned(chart: Chart, markers: List[Dict[str, Any]]) -> List[str]:
    """
    Добавляет маркеры и приводит их время к единицам данных графика.

    В старых сборках FinLabPy candle_data хранилась в миллисекундах,
    а marker_list() переводит время в секунды. Сейчас библиотека использует
    секунды, но проверка оставлена как защита от несовпадения единиц.
    """
    marker_ids = chart.marker_list(markers)
    if not marker_ids:
        return marker_ids

    candle_data = getattr(chart, 'candle_data', None)
    if candle_data is None or candle_data.empty or 'time' not in candle_data.columns:
        return marker_ids

    try:
        chart_time = abs(float(candle_data['time'].iloc[0]))
        marker_time = abs(float(chart.markers[marker_ids[0]]['time']))
    except (KeyError, TypeError, ValueError):
        return marker_ids

    if chart_time == 0 or marker_time == 0:
        return marker_ids

    ratio = chart_time / marker_time
    if 100.0 <= ratio <= 10000.0:
        for marker_id in marker_ids:
            chart.markers[marker_id]['time'] = int(
                round(chart.markers[marker_id]['time'] * ratio)
            )
        chart._update_markers()

    return marker_ids


def _draw_pivot_markers_lwc(chart: Chart, bars: pd.DataFrame,
                            cfg: Dict[str, Any]) -> None:
    """Маркеры H/L на LightweightCharts (аналог plotshape в Pine)."""
    if not cfg['show_pp']:
        return

    times = _bar_times(bars)
    ph, pl = find_pivot_points(bars, int(cfg['prd']), cfg['source'])
    ph_values = ph.to_numpy()
    pl_values = pl.to_numpy()

    markers = []
    for i in range(len(bars)):
        if np.isfinite(ph_values[i]):
            markers.append({
                'time': times[i],
                'position': 'above',
                'shape': 'arrow_down',
                'color': cfg['resistance_color'],
                'text': 'H',
            })
        elif np.isfinite(pl_values[i]):
            markers.append({
                'time': times[i],
                'position': 'below',
                'shape': 'arrow_up',
                'color': cfg['support_color'],
                'text': 'L',
            })

    if markers:
        _add_markers_aligned(chart, markers)


def draw_sr_levels(chart: Chart,
                   bars: pd.DataFrame,
                   sr_df: pd.DataFrame,
                   settings: Optional[Dict[str, Any]] = None,
                   **overrides: Any) -> List[Any]:
    """
    Рисует уровни и (опционально) точки разворота.

    :param chart: объект Chart.
    :param bars: DataFrame с барами (те же данные, что переданы в chart.set()).
    :param sr_df: результат calculate_sr_levels().
    :return: список созданных Line.
    """
    cfg = _merge_settings(settings, overrides)

    if sr_df is None or sr_df.empty:
        print('No S/R levels found.')
        return []

    times = _bar_times(bars)

    levels = sr_df
    if cfg['max_draw_lines'] is not None:
        levels = levels.head(int(cfg['max_draw_lines']))

    style = _LINE_STYLES[cfg['linestyle']]
    width = int(cfg['linewidth'])
    show_price_labels = bool(cfg['show_price_labels'])
    lines = []

    for i, (_, row) in enumerate(levels.iterrows()):
        color = (cfg['resistance_color'] if bool(row['is_resistance'])
                 else cfg['support_color'])
        mid = float(row['mid'])
        name = f'Lvl{i}'

        line_df = pd.DataFrame({
            'date': times,
            name: [mid] * len(bars),
        })
        line = chart.create_line(
            name=name,
            color=color,
            style=style,
            width=width,
            # price_line/price_label показывают цену уровня на шкале
            # (аналог подписи у линии в Pine).
            price_line=show_price_labels,
            price_label=show_price_labels,
        )
        line.set(line_df)
        lines.append(line)

    _draw_pivot_markers_lwc(chart, bars, cfg)
    return lines


def draw_sr_levels_hlines(chart: Chart,
                          bars: pd.DataFrame,
                          sr_df: pd.DataFrame,
                          settings: Optional[Dict[str, Any]] = None,
                          **overrides: Any) -> List[Any]:
    """
    Рисует уровни горизонтальными линиями с ценовой подписью на шкале.

    В отличие от line-серий, HorizontalLine в LightweightCharts показывает
    цену уровня на правой шкале (аналог label в Pine) и не засоряет легенду.
    Возвращает список HorizontalLine.
    """
    cfg = _merge_settings(settings, overrides)

    if sr_df is None or sr_df.empty:
        print('No S/R levels found.')
        return []

    levels = sr_df
    if cfg['max_draw_lines'] is not None:
        levels = levels.head(int(cfg['max_draw_lines']))

    style = _LINE_STYLES[cfg['linestyle']]
    width = int(cfg['linewidth'])
    decimals = max((_value_decimals(mid) for mid in levels['mid']), default=2)
    drawings = []

    for _, row in levels.iterrows():
        mid = float(row['mid'])
        is_resistance = bool(row['is_resistance'])
        color = (cfg['resistance_color'] if is_resistance
                 else cfg['support_color'])
        drawings.append(chart.horizontal_line(
            price=mid,
            color=color,
            width=width,
            style=style,
            text=_format_price(mid, decimals),
            axis_label_visible=bool(cfg['show_price_labels']),
        ))

    _draw_pivot_markers_lwc(chart, bars, cfg)
    return drawings


# ---------------------------------------------------------------------------
# Live-режим: пересчёт только при появлении нового бара
# ---------------------------------------------------------------------------

def _last_bar_datetime(df: pd.DataFrame) -> Any:
    """Время последнего бара (или длина DataFrame, если времени нет)."""
    for col in ('datetime', 'date', 'time'):
        if col in df.columns:
            return df[col].iloc[-1]
    if isinstance(df.index, pd.DatetimeIndex):
        return df.index[-1]
    return len(df)


_LEVEL_SETTING_KEYS = (
    'prd', 'source', 'max_num_pp', 'channel_width_pct',
    'max_num_sr', 'min_strength', 'tick_size',
)


def _settings_key(cfg: Dict[str, Any]) -> Tuple[Tuple[str, str], ...]:
    """Ключ только по параметрам, влияющим на расчёт уровней."""
    return tuple((key, repr(cfg.get(key))) for key in _LEVEL_SETTING_KEYS)


class LiveSRLevels:
    """
    Кэш S/R-уровней для live-режима.

    Пока время последнего бара не изменилось (обновляется только незавершённый
    бар), уровни не пересчитываются: новые подтверждённые пивоты в этот момент
    появиться не могут. При появлении нового бара выполняется полный пересчёт.

    Цвет (is_resistance) обновляется на каждом вызове по текущему close,
    как set_lx() в Pine.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_dt: Any = None
        self._bars_count: Optional[int] = None
        self._settings_key: Optional[Tuple[Tuple[str, str], ...]] = None
        self._levels: Optional[pd.DataFrame] = None

    def reset(self) -> None:
        with self._lock:
            self._last_dt = None
            self._bars_count = None
            self._settings_key = None
            self._levels = None

    def update(self, df: pd.DataFrame,
               settings: Optional[Dict[str, Any]] = None,
               **overrides: Any) -> pd.DataFrame:
        cfg = _merge_settings(settings, overrides)
        empty = pd.DataFrame(columns=['mid', 'strength', 'is_resistance'])
        if df is None or df.empty:
            return empty

        last_dt = _last_bar_datetime(df)
        settings_key = _settings_key(cfg)

        with self._lock:
            cache_valid = (
                self._levels is not None
                and self._settings_key == settings_key
                and self._last_dt == last_dt
                and self._bars_count == len(df)
            )
            if cache_valid:
                levels = self._levels.copy()
                # Как set_lx() в Pine: цвет уровня зависит от текущего close.
                levels['is_resistance'] = (
                    levels['mid'] >= float(df['close'].iloc[-1])
                )
                return levels

            levels = calculate_sr_levels(df, cfg)
            self._levels = levels.copy()
            self._last_dt = last_dt
            self._bars_count = len(df)
            self._settings_key = settings_key
            return levels


_LIVE_LEVELS: Dict[str, LiveSRLevels] = {}
_LIVE_LEVELS_LOCK = threading.Lock()


def get_live_sr_levels(cache_key: Optional[str],
                       df: pd.DataFrame,
                       settings: Optional[Dict[str, Any]] = None,
                       **overrides: Any) -> pd.DataFrame:
    """Возвращает уровни из глобального live-кэша по ключу (обычно тикер)."""
    if cache_key is None:
        return LiveSRLevels().update(df, settings, **overrides)

    with _LIVE_LEVELS_LOCK:
        live = _LIVE_LEVELS.get(cache_key)
        if live is None:
            live = LiveSRLevels()
            _LIVE_LEVELS[cache_key] = live
    return live.update(df, settings, **overrides)


def reset_live_sr_levels(cache_key: Optional[str] = None) -> None:
    """Сбрасывает live-кэш уровней (все или по одному ключу)."""
    with _LIVE_LEVELS_LOCK:
        if cache_key is None:
            _LIVE_LEVELS.clear()
        else:
            _LIVE_LEVELS.pop(cache_key, None)


# ---------------------------------------------------------------------------
# Plotly / Dash
# ---------------------------------------------------------------------------

def _require_plotly() -> None:
    if go is None:
        raise ImportError(
            "Для Plotly-функций установите plotly: pip install plotly"
        )


def _value_decimals(value: float) -> int:
    text = f"{float(value):.10f}".rstrip('0')
    return len(text.split('.')[1]) if '.' in text else 0


def _format_price(value: float, decimals: int) -> str:
    return f"{float(value):.{max(0, int(decimals))}f}"


def _plotly_time_values(df: pd.DataFrame, time_col: str) -> Any:
    if time_col in df.columns:
        return df[time_col]
    return df.index


def _add_pivot_markers_plotly(fig: Any, df: pd.DataFrame,
                              cfg: Dict[str, Any], time_col: str) -> None:
    """Маркеры H/L на Plotly-графике (аналог plotshape в Pine)."""
    _require_plotly()
    if 'high' not in df.columns or 'low' not in df.columns:
        return

    ph, pl = find_pivot_points(df, int(cfg['prd']), cfg['source'])
    ph_values = ph.to_numpy()
    pl_values = pl.to_numpy()
    high_mask = np.isfinite(ph_values)
    # Pine: ph ? ph : pl — при одновременном H/L приоритет у H.
    low_mask = np.isfinite(pl_values) & ~high_mask

    times = np.asarray(_plotly_time_values(df, time_col))
    highs = df['high'].to_numpy(dtype=float)
    lows = df['low'].to_numpy(dtype=float)

    # secondary_y передаём только для фигур с двумя осями.
    extra = {}
    if getattr(fig.layout, 'yaxis2', None) is not None:
        extra['secondary_y'] = False

    if high_mask.any():
        fig.add_trace(go.Scatter(
            x=times[high_mask],
            y=highs[high_mask],
            mode='markers+text',
            marker=dict(symbol='triangle-down', size=9,
                        color=cfg['resistance_color']),
            text=['H'] * int(high_mask.sum()),
            textposition='top center',
            textfont=dict(color=cfg['resistance_color'], size=9),
            name='Pivot High',
            showlegend=False,
            hoverinfo='skip',
        ), **extra)

    if low_mask.any():
        fig.add_trace(go.Scatter(
            x=times[low_mask],
            y=lows[low_mask],
            mode='markers+text',
            marker=dict(symbol='triangle-up', size=9,
                        color=cfg['support_color']),
            text=['L'] * int(low_mask.sum()),
            textposition='bottom center',
            textfont=dict(color=cfg['support_color'], size=9),
            name='Pivot Low',
            showlegend=False,
            hoverinfo='skip',
        ), **extra)


def add_sr_levels_to_plotly(
    fig: Any,
    df_all: pd.DataFrame,
    settings: Optional[Dict[str, Any]] = None,
    *,
    levels: Optional[pd.DataFrame] = None,
    cache_key: Optional[str] = None,
    time_col: str = 'datetime',
    show_labels: Optional[bool] = None,
    label_x: float = 1.0,
    label_margin: int = 70,
    max_draw_lines: Optional[int] = None,
    **overrides: Any,
) -> pd.DataFrame:
    """
    Добавляет уровни S/R на существующий Plotly-график.

    Уровни считаются по всему df_all (обычно все M15-бары без limit_time),
    поэтому история за пределами видимого окна тоже участвует в расчёте.

    :param fig: Plotly Figure (в т.ч. созданная через make_subplots).
    :param df_all: все бары (high/low/close обязательны).
    :param settings: настройки из DEFAULT_SETTINGS.
    :param levels: готовый результат calculate_sr_levels(); если задан,
                   пересчёт не выполняется.
    :param cache_key: ключ live-кэша (например, тикер). Если задан, уровни
                      пересчитываются только при появлении нового бара.
    :param time_col: колонка времени для маркеров H/L.
    :param show_labels: подписи цен у уровней (по умолчанию из настроек).
    :param label_x: x-позиция подписи в paper-координатах (1.0 — правый край).
    :param label_margin: правый отступ, чтобы подписи не обрезались.
    :param max_draw_lines: ограничение числа рисуемых уровней.
    :return: DataFrame использованных уровней.
    """
    _require_plotly()
    cfg = _merge_settings(settings, overrides)
    empty = pd.DataFrame(columns=['mid', 'strength', 'is_resistance'])

    if df_all is None or df_all.empty:
        return empty

    if levels is None:
        if cache_key is not None:
            levels = get_live_sr_levels(cache_key, df_all, cfg)
        else:
            levels = calculate_sr_levels(df_all, cfg)

    if levels is None or levels.empty:
        return empty

    levels = levels.copy()
    limit = max_draw_lines if max_draw_lines is not None else cfg['max_draw_lines']
    if limit is not None:
        levels = levels.head(int(limit))

    if show_labels is None:
        show_labels = bool(cfg['show_price_labels'])

    style = _PLOTLY_LINE_STYLES[cfg['linestyle']]
    width = int(cfg['linewidth'])
    decimals = max((_value_decimals(mid) for mid in levels['mid']), default=2)

    for _, row in levels.iterrows():
        mid = float(row['mid'])
        is_resistance = bool(row['is_resistance'])
        color = (cfg['resistance_color'] if is_resistance
                 else cfg['support_color'])

        fig.add_shape(
            type='line',
            xref='paper', x0=0, x1=1,
            yref='y', y0=mid, y1=mid,
            line=dict(color=color, width=width, dash=style),
            layer='above',
        )

        if show_labels:
            fig.add_annotation(
                xref='paper', x=label_x, xanchor='left',
                yref='y', y=mid,
                text=_format_price(mid, decimals),
                showarrow=False,
                font=dict(color='white' if is_resistance else 'black',
                          size=10),
                bgcolor=color,
                bordercolor=color,
                borderpad=2,
                opacity=0.9,
                xshift=2,
            )

    if show_labels and label_margin:
        # Не затираем остальные отступы, меняем только правый.
        fig.update_layout(margin=dict(r=int(label_margin)))

    if cfg['show_pp']:
        _add_pivot_markers_plotly(fig, df_all, cfg, time_col)

    return levels


def build_candles_figure(
    df: pd.DataFrame,
    settings: Optional[Dict[str, Any]] = None,
    *,
    time_col: str = 'datetime',
    **overrides: Any,
) -> Any:
    """Готовый Plotly-график свечей с уровнями S/R (для автономной проверки)."""
    _require_plotly()
    from plotly.subplots import make_subplots

    fig = make_subplots(specs=[[{'secondary_y': True}]])
    fig.add_trace(
        go.Candlestick(
            x=_plotly_time_values(df, time_col),
            open=df['open'], high=df['high'],
            low=df['low'], close=df['close'],
            name='Candles',
            increasing_line=dict(width=1),
            decreasing_line=dict(width=1),
        ),
        secondary_y=False,
    )
    add_sr_levels_to_plotly(fig, df, settings, time_col=time_col, **overrides)
    fig.update_layout(
        plot_bgcolor='rgb(30, 30, 30)',
        paper_bgcolor='rgb(30, 30, 30)',
        font_color='white',
        margin=dict(l=3, r=70, t=0, b=0),
    )
    return fig


def _get_chart_class():
    """Ленивый импорт LightweightCharts (чтобы Dash/Plotly не требовал webview)."""
    try:
        from FinLabPy.Plot.LightweightCharts import Chart as chart_cls
    except ImportError as exc:
        raise ImportError(
            'Для LightweightCharts не установлены зависимости FinLabPy/Plot '
            '(webview). Используйте add_sr_levels_to_plotly() для Dash/Plotly.'
        ) from exc
    return chart_cls


def plot_sr_levels(df: pd.DataFrame,
                   settings: Optional[Dict[str, Any]] = None,
                   chart: Optional[Chart] = None,
                   **overrides: Any) -> Tuple[Chart, pd.DataFrame]:
    """Создаёт график, считает и рисует уровни. Возвращает (chart, sr_df)."""
    if chart is None:
        chart = _get_chart_class()()
    chart.set(df)

    sr_df = calculate_sr_levels(df, settings, **overrides)
    draw_sr_levels(chart, df, sr_df, settings, **overrides)
    return chart, sr_df


# ---------------------------------------------------------------------------
# Отдельное окно LightweightCharts с барами из CSV (live-обновление)
# ---------------------------------------------------------------------------

CHART_DATA_DIR = Path(__file__).resolve().parent / 'data' / 'Finam'

# Архив сделок всех инструментов (включая базовые активы). Формат: ';'-CSV,
# UTF-8. Сделки базового актива отличаются пустым option_base/option_type, а
# тикер равен коду фьючерса (RIZ6, SiZ6, ...). Операция: 'Купля' / 'Продажа'.
CHART_TRADES_CSV = CHART_DATA_DIR / 'Finam_Stream_Trades_ALL.csv'


def _normalize_ticker(ticker: str) -> str:
    return str(ticker).strip().upper().replace('SPBFUT.', '')


def _display_ticker(ticker: str) -> str:
    """Тикер для заголовка/watermark с сохранением регистра."""
    return str(ticker).strip().replace('SPBFUT.', '')


def resolve_bars_csv(ticker: str,
                     data_dir: Optional[Union[str, Path]] = None,
                     time_frame: str = 'M15') -> Path:
    """Ищет файл баров data/Finam/SPBFUT.<тикер>_<tf>.txt."""
    base = Path(data_dir) if data_dir else CHART_DATA_DIR
    name = _normalize_ticker(ticker)
    candidates = [
        base / f'SPBFUT.{name}_{time_frame}.txt',
        base / f'{name}_{time_frame}.txt',
    ]
    for path in candidates:
        if path.exists():
            return path
    # Регистронезависимый поиск по папке
    if base.is_dir():
        suffix = f'_{time_frame}.txt'.lower()
        for path in sorted(base.iterdir()):
            lower = path.name.lower()
            if lower.endswith(suffix) and name.lower() in lower:
                return path
    return candidates[0]


def load_bars_csv(path: Union[str, Path]
                  ) -> Tuple[Optional[pd.DataFrame], Optional[Tuple[int, int]]]:
    """
    Читает бары из CSV/TXT (табуляция или ';') и возвращает (df, signature).

    signature = (mtime_ns, size) — позволяет не перечитывать неизменённый файл.
    Если файл отсутствует/пуст/повреждён, возвращает (None, signature).
    Для LightweightCharts колонка времени называется 'date'.
    """
    path = Path(path)
    try:
        stat = path.stat()
    except OSError:
        return None, None
    signature = (stat.st_mtime_ns, stat.st_size)

    try:
        df = pd.read_csv(path, sep='\t', encoding='utf-8-sig',
                         on_bad_lines='skip')
        if len(df.columns) < 5:
            df = pd.read_csv(path, sep=';', encoding='utf-8-sig',
                             on_bad_lines='skip')
        if len(df.columns) < 5:
            df = pd.read_csv(path, sep=r'\s+', engine='python',
                             encoding='utf-8-sig', on_bad_lines='skip')
    except Exception:
        return None, signature

    df.columns = [str(col).strip().lower() for col in df.columns]
    dt_col = next((col for col in ('datetime', 'date', 'time')
                   if col in df.columns), None)
    if dt_col is None:
        return None, signature

    dt = df[dt_col]
    parsed = pd.to_datetime(dt, format='%d.%m.%Y %H:%M', errors='coerce')
    if parsed.isna().all():
        parsed = pd.to_datetime(dt, dayfirst=True, errors='coerce')
    if parsed.isna().all():
        parsed = pd.to_datetime(dt, errors='coerce')

    for col in ('open', 'high', 'low', 'close', 'volume'):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors='coerce')

    df = df.assign(date=parsed)
    required = ['date', 'open', 'high', 'low', 'close']
    if any(col not in df.columns for col in required):
        return None, signature
    df = df.dropna(subset=required)
    if df.empty:
        return None, signature

    df = (df.sort_values('date')
            .drop_duplicates('date', keep='last')
            .reset_index(drop=True))
    columns = required + (['volume'] if 'volume' in df.columns else [])
    return df[columns], signature


# ---------------------------------------------------------------------------
# Сделки базового актива из Finam_Stream_Trades_ALL.csv (маркеры покупки/продажи)
# ---------------------------------------------------------------------------

# Колонки архива сделок (порядок как в файле и в DashBoardOptionsVolatility).
TRADES_COLUMNS = (
    'datetime', 'trade_id', 'order_id', 'option_base', 'ticker',
    'option_type', 'strike', 'expdate', 'operation', 'volume',
    'price', 'value', 'volatility',
)

# Значения колонки operation (кириллица) -> сторона сделки.
_BUY_OPERATIONS = frozenset({'Купля', 'Покупка'})
_SELL_OPERATIONS = frozenset({'Продажа', 'Продаж'})

# Оформление маркеров (треугольники).
BUY_MARKER_COLOR = '#00C853'    # зелёный, остриём вверх
SELL_MARKER_COLOR = '#FF1744'   # красный, остриём вниз


def _snap_to_bar(ts: pd.Timestamp, bar_ns: np.ndarray) -> Optional[int]:
    """
    Привязывает время сделки к времени содержащего её бара.

    Сделки приходят с секундной точностью, а бары стоят на границах
    таймфрейма, поэтому штатный timeToCoordinate() по времени сделки вернул бы
    null. Берём последний бар с временем <= времени сделки (для сделок после
    последнего бара — последний бар).
    """
    if bar_ns.size == 0:
        return None
    idx = int(np.searchsorted(bar_ns, ts.value, side='right')) - 1
    if idx < 0:
        idx = 0
    return int(bar_ns[idx] // 10 ** 9)


def _trades_base_markers(df_trades: pd.DataFrame,
                         ticker: str,
                         bar_ns: Optional[np.ndarray] = None
                         ) -> List[Dict[str, Any]]:
    """Преобразует сделки базового актива в список маркеров для графика."""
    if df_trades is None or df_trades.empty:
        return []

    dt = pd.to_datetime(df_trades['datetime'], format='%d.%m.%Y %H:%M:%S',
                        errors='coerce')
    price = pd.to_numeric(df_trades['price'], errors='coerce')
    operation = df_trades['operation'].astype(str).str.strip()

    markers: List[Dict[str, Any]] = []
    for ts, op, px in zip(dt.to_numpy(), operation.to_numpy(),
                          price.to_numpy(dtype=float)):
        if pd.isna(ts) or not np.isfinite(px):
            continue
        if op in _BUY_OPERATIONS:
            side, color = 'buy', BUY_MARKER_COLOR
        elif op in _SELL_OPERATIONS:
            side, color = 'sell', SELL_MARKER_COLOR
        else:
            continue

        ts = pd.Timestamp(ts)
        if bar_ns is not None and bar_ns.size:
            time_sec = _snap_to_bar(ts, bar_ns)
            if time_sec is None:
                continue
        else:
            # LightweightCharts ожидает UTCTimestamp в секундах; то же
            # преобразование, что и для баров (naive -> UTC, как astype('int64')).
            time_sec = int(ts.value // 10 ** 9)

        markers.append({
            'time': time_sec,
            'price': float(px),
            'side': side,
            'color': color,
        })
    return markers


class TradesTailReader:
    """
    Инкрементальное (tail) чтение архива сделок без блокировки писателя.

    Файл дописывается другим процессом (DashBoardOptionsVolatility) построчно
    через `open(..., 'a')`, поэтому здесь:
      * читаем только новые байты от сохранённого смещения (offset);
      * обрабатываем лишь строки, завершённые '\\n' — неполная последняя
        строка остаётся непрочитанной до следующего опроса;
      * при усечении/перезаписи файла (size < offset) чтение начинается заново;
      * ошибки доступа (файл занят) тихо пропускаются до следующего опроса.

    Возвращает только новые сделки выбранного базового актива, дедуплицируя
    их по trade_id.
    """

    def __init__(self, path: Union[str, Path], ticker: str) -> None:
        self.path = Path(path)
        self.ticker = _normalize_ticker(ticker)
        self._offset = 0
        self._header: Optional[List[str]] = None
        self._seen: set = set()
        self._columns_ok = False

    def _parse_header(self, line: str) -> None:
        self._header = [col.strip().lower()
                        for col in line.split(';')]
        required = {'datetime', 'ticker', 'operation', 'price'}
        self._columns_ok = required.issubset(set(self._header))

    def _parse_line(self, line: str) -> Optional[Dict[str, Any]]:
        if not self._columns_ok or self._header is None:
            return None
        parts = line.split(';')
        if len(parts) < len(self._header):
            # Строка ещё дописывается либо повреждена — пропускаем.
            return None
        row = dict(zip(self._header, parts))

        if _normalize_ticker(row.get('ticker', '')) != self.ticker:
            return None

        trade_id = row.get('trade_id', '')
        if trade_id:
            if trade_id in self._seen:
                return None
            self._seen.add(trade_id)

        return row

    def poll(self) -> List[Dict[str, Any]]:
        """Возвращает новые сделки базового актива (список dict)."""
        try:
            size = self.path.stat().st_size
        except OSError:
            return []

        if size < self._offset:
            # Файл усечён/перезаписан — читаем с начала.
            self._offset = 0
            self._header = None
            self._columns_ok = False

        if size == self._offset:
            return []

        try:
            with open(self.path, 'rb') as f:
                f.seek(self._offset)
                chunk = f.read()
        except (OSError, PermissionError):
            return []

        last_nl = chunk.rfind(b'\n')
        if last_nl == -1:
            # Нет ни одной завершённой строки.
            return []

        complete = chunk[:last_nl + 1]
        self._offset += len(complete)

        text = complete.decode('utf-8', errors='replace')
        if self._header is None:
            text = text.lstrip('\ufeff')

        trades: List[Dict[str, Any]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            if self._header is None:
                self._parse_header(line)
                continue
            row = self._parse_line(line)
            if row is not None:
                trades.append(row)
        return trades


# JS-примитив для рисования настоящих треугольных маркеров (в LightweightCharts
# штатные маркеры поддерживают только стрелки/круг/квадрат, без треугольника).
_TRIANGLE_MARKER_PRIMITIVE_JS = r"""
window.__csMakeTriangleMarkers = function() {
  if (window.__csTrianglePrim) return window.__csTrianglePrim;

  function View(source) { this._source = source; }
  View.prototype.update = function() {};
  View.prototype.renderer = function() { return new Renderer(this._source); };

  function Renderer(source) { this._source = source; }
  Renderer.prototype.draw = function(target) {
    var src = this._source;
    if (!src || !src._points || !src._points.length) return;
    if (!src.chart || !src.series) return;
    var ts = src.chart.timeScale();
    var series = src.series;
    target.useBitmapCoordinateSpace(function(scope) {
      var ctx = scope.context;
      var hpr = scope.horizontalPixelRatio;
      var vpr = scope.verticalPixelRatio;
      var size = src._size;
      var half = size * 0.85;
      for (var i = 0; i < src._points.length; i++) {
        var m = src._points[i];
        var x, y;
        try {
          x = ts.timeToCoordinate(m.time);
          y = series.priceToCoordinate(m.price);
        } catch (e) {
          continue;
        }
        if (x === null || x === undefined || y === null || y === undefined) continue;
        var X = x * hpr, Y = y * vpr;
        var h = size * vpr;
        var w = half * hpr;
        ctx.beginPath();
        if (m.side === 'buy') {
          // зелёный треугольник остриём вверх
          ctx.moveTo(X, Y - h);
          ctx.lineTo(X - w, Y);
          ctx.lineTo(X + w, Y);
        } else {
          // красный треугольник остриём вниз
          ctx.moveTo(X, Y + h);
          ctx.lineTo(X - w, Y);
          ctx.lineTo(X + w, Y);
        }
        ctx.closePath();
        ctx.fillStyle = m.color;
        ctx.fill();
        ctx.lineWidth = Math.max(1, vpr);
        ctx.strokeStyle = 'rgba(0, 0, 0, 0.55)';
        ctx.stroke();
      }
    });
  };

  var prim = {
    _points: [],
    _size: 11,
    chart: null,
    series: null,
    _requestUpdate: null,
    attached: function(args) {
      this.chart = args.chart;
      this.series = args.series;
      this._requestUpdate = args.requestUpdate;
    },
    detached: function() {},
    paneViews: function() {
      if (!this._view) this._view = new View(this);
      return [this._view];
    },
    updateAllViews: function() {},
    setMarkers: function(points) {
      this._points = points || [];
      if (this._requestUpdate) this._requestUpdate();
    }
  };
  window.__csTrianglePrim = prim;
  return prim;
};
"""


def _attach_triangle_markers(chart) -> None:
    """Создаёт и подключает примитив треугольных маркеров к серии свечей."""
    chart.run_script(_TRIANGLE_MARKER_PRIMITIVE_JS)
    # attached() библиотека вызывает только с {chart, requestUpdate}, без series,
    # поэтому ссылку на серию задаём вручную (нужна для priceToCoordinate()).
    chart.run_script(
        f'window.__csTrianglePrim = window.__csMakeTriangleMarkers();'
        f'{chart.id}.series.attachPrimitive(window.__csTrianglePrim);'
        f'window.__csTrianglePrim.series = {chart.id}.series;'
        f'window.__csTrianglePrim.chart = {chart.id}.chart;'
    )


def _update_triangle_markers(chart, markers: List[Dict[str, Any]]) -> None:
    """Передаёт маркеры в примитив (перерисовка без пересоздания серии)."""
    payload = json.dumps(markers, ensure_ascii=False)
    chart.run_script(f'window.__csTrianglePrim.setMarkers({payload});')


def _chart_process_alive(chart_cls) -> bool:
    wv = getattr(chart_cls, 'WV', None)
    process = getattr(wv, 'wv_process', None) if wv is not None else None
    return process is not None and process.is_alive()


def _delete_chart_line_safe(line: Any) -> None:
    """
    Безопасное удаление линии уровня.

    Штатный Line.delete() в FinLabPy делает legend.div.removeChild(row) без
    проверки parentNode; если строки легенды уже нет, JS-поток падает.
    Здесь removeChild вызывается только при наличии parentNode.
    """
    chart = getattr(line, '_chart', None)
    line_id = getattr(line, 'id', None)
    if chart is None or line_id is None:
        return

    if line in chart._lines:
        chart._lines.remove(line)

    line.run_script(f"""
        {line_id}legendItem = {chart.id}.legend._lines.find((item) => item.series == {line_id}.series);
        {chart.id}.legend._lines = {chart.id}.legend._lines.filter((item) => item != {line_id}legendItem);
        if ({line_id}legendItem && {line_id}legendItem.row && {line_id}legendItem.row.parentNode) {{
            {line_id}legendItem.row.parentNode.removeChild({line_id}legendItem.row);
        }}
        try {{ {chart.id}.chart.removeSeries({line_id}.series); }} catch (e) {{}}
        delete {line_id}legendItem;
        delete {line_id};
    """)


def _clear_chart_levels(chart, lines: List[Any]) -> None:
    """Удаляет старые линии уровней и маркеры перед перерисовкой."""
    for item in lines:
        try:
            if hasattr(item, '_chart'):
                # Line-серия (FinLabPy Line.delete() может падать в JS).
                _delete_chart_line_safe(item)
            else:
                # HorizontalLine: detach() без проблем с легендой.
                item.delete()
        except Exception:
            pass
    markers = getattr(chart, 'markers', None)
    if markers:
        markers.clear()
        try:
            chart._update_markers()
        except Exception:
            pass


def run_live_chart_window(
    ticker: str,
    csv_path: Optional[Union[str, Path]] = None,
    settings: Optional[Dict[str, Any]] = None,
    *,
    time_frame: str = 'M15',
    data_dir: Optional[Union[str, Path]] = None,
    poll_interval: float = 2.0,
    width: int = 1400,
    height: int = 850,
    fit_on_start: bool = True,
    stop_file: Optional[Union[str, Path]] = None,
    trades_path: Optional[Union[str, Path]] = None,
) -> None:
    """
    Открывает отдельное окно LightweightCharts и обновляет его по мере
    изменения CSV с барами.

    Уровни пересчитываются при каждом изменении файла (mtime/size),
    поэтому достаточно дописывать новые бары в CSV.

    Дополнительно окно каждые `poll_interval` секунд дочитывает новые сделки
    базового актива из архива Finam_Stream_Trades_ALL.csv и рисует на графике
    маркеры покупки (зелёный треугольник остриём вверх) и продажи (красный
    треугольник остриём вниз).

    :param stop_file: если файл существует, окно закрывается (используется
                      менеджером Dash для корректной остановки процесса).
    :param trades_path: путь к архиву сделок; по умолчанию
                        data/Finam/Finam_Stream_Trades_ALL.csv.
    """
    chart_cls = _get_chart_class()
    cfg = _merge_settings(settings)
    path = Path(csv_path) if csv_path else resolve_bars_csv(
        ticker, data_dir, time_frame)
    stop_path = Path(stop_file) if stop_file else None
    trades_file = Path(trades_path) if trades_path else CHART_TRADES_CSV

    chart = chart_cls(
        width=width,
        height=height,
        title=f'{_display_ticker(ticker)} {time_frame} — Уровни',
    )

    # Чтение сделок базового актива для маркеров покупки/продажи.
    trades_reader = TradesTailReader(trades_file, ticker)
    trades_rows: List[Dict[str, Any]] = []
    markers_attached = False
    markers_dirty = False

    lines: List[Any] = []
    last_signature = None
    started = False

    def _rebuild_markers(df_bars: pd.DataFrame) -> None:
        nonlocal markers_dirty
        if not markers_attached or not trades_rows:
            return
        bar_ns = None
        if df_bars is not None and not df_bars.empty:
            times = _bar_times(df_bars)
            bar_ns = np.array([pd.Timestamp(t).value for t in times],
                              dtype=np.int64)
        markers = _trades_base_markers(
            pd.DataFrame(trades_rows, columns=TRADES_COLUMNS),
            ticker, bar_ns=bar_ns)
        _update_triangle_markers(chart, markers)
        buys = sum(1 for m in markers if m['side'] == 'buy')
        print(f'[Маркеры] {ticker}: всего {len(markers)} '
              f'(покупка {buys}, продажа {len(markers) - buys}), '
              f'баров {0 if bar_ns is None else bar_ns.size}', flush=True)
        markers_dirty = False

    try:
        while True:
            if stop_path is not None and stop_path.exists():
                break
            if started and not _chart_process_alive(chart_cls):
                break
            df, signature = load_bars_csv(path)

            if df is not None and not df.empty and signature != last_signature:
                chart.set(df)
                _clear_chart_levels(chart, lines)
                levels = calculate_sr_levels(df, cfg)
                lines = draw_sr_levels_hlines(chart, df, levels, cfg)
                chart.watermark(f'{_display_ticker(ticker)} {time_frame}',
                                font_size=32)

                if not started:
                    # Примитив треугольных маркеров подключаем после set(),
                    # чтобы серия свечей уже существовала.
                    _attach_triangle_markers(chart)
                    markers_attached = True
                    chart.show(block=False)
                    if fit_on_start:
                        chart.fit()
                    started = True
                last_signature = signature
                # Времена баров могли сдвинуться — пересобираем маркеры.
                _rebuild_markers(df)

            # Периодическое чтение новых сделок (без блокировки писателя).
            new_trades = trades_reader.poll()
            if new_trades:
                trades_rows.extend(new_trades)
                markers_dirty = True
            if markers_dirty:
                _rebuild_markers(df)

            if started and not _chart_process_alive(chart_cls):
                break

            time.sleep(max(0.5, float(poll_interval)))
    except KeyboardInterrupt:
        pass
    finally:
        try:
            chart.exit()
        except Exception:
            pass


# --- Менеджер отдельного процесса-окна (запуск из Dash-колбэка) --------------

_CHART_SCRIPT = Path(__file__).resolve()


class SRChartWindow:
    """
    Фоновый менеджер отдельного процесса chart_line.py.

    Dash-процесс не создаёт webview: окно запускается как отдельный
    `python chart_line.py --ticker ...`. Поэтому spawn-процесс pywebview
    импортирует лёгкий chart_line.py, а не весь дашборд.

    Дочерний процесс сам опрашивает CSV и пересчитывает уровни. Остановка —
    через stop-файл (graceful), при необходимости — kill дерева процессов.
    """

    def __init__(self, poll_interval: float = 2.0) -> None:
        self._poll_interval = max(0.5, float(poll_interval))
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._ticker: Optional[str] = None
        self._path: Optional[Path] = None
        self._time_frame = 'M15'
        self._settings: Dict[str, Any] = {}
        self._force = False
        self._closed_by_user = False
        self._error: Optional[str] = None

        self._proc: Optional[subprocess.Popen] = None
        self._proc_ticker: Optional[str] = None
        self._proc_stop_file: Optional[Path] = None
        self._log_file = None

    def request(self, ticker: str, csv_path: Union[str, Path],
                settings: Optional[Dict[str, Any]] = None, *,
                time_frame: str = 'M15', force: bool = False) -> bool:
        ticker = _normalize_ticker(ticker)
        path = Path(csv_path)

        with self._lock:
            if self._closed_by_user and self._ticker != ticker:
                self._closed_by_user = False
            if self._closed_by_user and self._ticker == ticker and not force:
                # Окно этого тикера уже закрыли вручную — не переоткрываем.
                return False

            self._ticker = ticker
            self._path = path
            self._time_frame = str(time_frame)
            self._settings = dict(settings or {})
            if force:
                self._force = True

            if self._thread is None or not self._thread.is_alive():
                self._closed_by_user = False
                self._error = None
                self._stop.clear()
                self._thread = threading.Thread(
                    target=self._run,
                    daemon=True,
                    name='SRChartWindow',
                )
                self._thread.start()
            else:
                self._wake.set()
            return True

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            stop_file = self._proc_stop_file
        self._stop.set()
        self._wake.set()

        # Сигналим дочернему процессу даже если менеджер сейчас занят.
        if stop_file is not None:
            try:
                stop_file.touch()
            except Exception:
                pass

        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=15)
        with self._lock:
            if self._thread is thread:
                self._thread = None

    def is_running(self) -> bool:
        with self._lock:
            return (self._thread is not None and self._thread.is_alive()
                    and self._proc is not None
                    and self._proc.poll() is None)

    @property
    def last_error(self) -> Optional[str]:
        with self._lock:
            return self._error

    def _wait(self) -> None:
        self._wake.wait(timeout=self._poll_interval)
        self._wake.clear()

    def _proc_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                with self._lock:
                    ticker = self._ticker
                    path = self._path
                    time_frame = self._time_frame
                    settings = dict(self._settings)
                    force = self._force
                    self._force = False

                if ticker is None or path is None:
                    self._wait()
                    continue

                if self._proc_alive():
                    if self._proc_ticker == ticker:
                        self._wait()
                        continue
                    self._stop_process()
                elif (self._proc is not None
                      and self._proc_ticker == ticker
                      and not force):
                    # Окно закрыли вручную — не переоткрываем этот тикер.
                    with self._lock:
                        self._closed_by_user = True
                    self._wait()
                    continue
                else:
                    self._stop_process()

                self._start_process(ticker, path, time_frame, settings)
                self._wait()
        except Exception as exc:
            with self._lock:
                self._error = f'{type(exc).__name__}: {exc}'
            logger.exception('Ошибка менеджера окна S/R-уровней')
        finally:
            self._stop_process()
            with self._lock:
                self._thread = None

    def _start_process(self, ticker: str, path: Path,
                       time_frame: str, settings: Dict[str, Any]) -> None:
        stop_file = path.parent / f'.sr_chart_stop_{ticker}.txt'
        try:
            stop_file.unlink()
        except FileNotFoundError:
            pass
        except Exception:
            pass

        cmd = [
            sys.executable, str(_CHART_SCRIPT),
            '--ticker', ticker,
            '--timeframe', str(time_frame),
            '--csv', str(path),
            '--stop-file', str(stop_file),
        ]
        if settings:
            source = settings.get('source')
            if source:
                cmd += ['--source', str(source)]
            if settings.get('channel_width_pct') is not None:
                cmd += ['--channel-width', str(settings['channel_width_pct'])]
            if settings.get('max_num_sr') is not None:
                cmd += ['--max-levels', str(settings['max_num_sr'])]
            if settings.get('min_strength') is not None:
                cmd += ['--min-strength', str(settings['min_strength'])]
            if settings.get('show_pp'):
                cmd += ['--show-pp']

        log_path = path.parent / 'sr_chart.log'
        try:
            self._log_file = open(log_path, 'a', encoding='utf-8', buffering=1)
        except Exception:
            self._log_file = None

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        self._proc = subprocess.Popen(
            cmd,
            cwd=str(_CHART_SCRIPT.parent),
            stdout=(self._log_file if self._log_file is not None
                    else subprocess.DEVNULL),
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )
        self._proc_ticker = ticker
        self._proc_stop_file = stop_file

    def _stop_process(self) -> None:
        proc = self._proc
        stop_file = self._proc_stop_file
        if proc is None:
            return

        if stop_file is not None:
            try:
                stop_file.touch()
            except Exception:
                pass

        if proc.poll() is None:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                # Дочерний webview-процесс мог остаться — убиваем дерево.
                if os.name == 'nt':
                    try:
                        subprocess.run(
                            ['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            check=False,
                        )
                    except Exception:
                        pass
                else:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                try:
                    proc.wait(timeout=3)
                except Exception:
                    pass

        if stop_file is not None:
            try:
                stop_file.unlink()
            except Exception:
                pass

        if self._log_file is not None:
            try:
                self._log_file.close()
            except Exception:
                pass
            self._log_file = None

        self._proc = None
        self._proc_ticker = None
        self._proc_stop_file = None


_SR_CHART_WINDOW = SRChartWindow()


def show_sr_chart_window(
    ticker: str,
    csv_path: Optional[Union[str, Path]] = None,
    settings: Optional[Dict[str, Any]] = None,
    *,
    time_frame: str = 'M15',
    data_dir: Optional[Union[str, Path]] = None,
    force: bool = False,
) -> bool:
    """
    Показывает/обновляет отдельное окно с графиком базового актива и уровнями.

    Идемпотентна: повторные вызовы из Dash-колбэка не создают новые окна.
    :return: True, если окно открыто/обновлено.
    """
    path = (Path(csv_path) if csv_path
            else resolve_bars_csv(ticker, data_dir, time_frame))
    if not path.exists():
        return False
    return _SR_CHART_WINDOW.request(
        ticker, path, settings, time_frame=time_frame, force=force)


def close_sr_chart_window() -> None:
    """Закрывает отдельное окно графика уровней (если открыто)."""
    _SR_CHART_WINDOW.stop()


def is_sr_chart_window_running() -> bool:
    return _SR_CHART_WINDOW.is_running()


def get_sr_chart_window_error() -> Optional[str]:
    return _SR_CHART_WINDOW.last_error


# ---------------------------------------------------------------------------
# Демонстрация / CLI
# ---------------------------------------------------------------------------

def _default_csv_path() -> Path:
    return (Path(__file__).parent / 'FinLabPy' / 'Plot' / 'LightweightCharts'
            / 'Examples' / 'ohlcv.csv')


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='S/R-уровни на графике LightweightCharts')
    parser.add_argument('--ticker', help='Тикер базового актива, например RIZ6')
    parser.add_argument('--csv', help='Путь к файлу баров')
    parser.add_argument('--timeframe', default='M15',
                        help='Таймфрейм (по умолчанию M15)')
    parser.add_argument('--data-dir', default=None,
                        help='Папка data/Finam')
    parser.add_argument('--poll', type=float, default=2.0,
                        help='Период опроса CSV, сек')
    parser.add_argument('--source', default=SOURCE_HIGH_LOW,
                        choices=[SOURCE_HIGH_LOW, SOURCE_CLOSE_OPEN])
    parser.add_argument('--channel-width', type=float, default=10.0)
    parser.add_argument('--max-levels', type=int, default=25)
    parser.add_argument('--min-strength', type=int, default=1)
    parser.add_argument('--show-pp', action='store_true')
    parser.add_argument('--stop-file', default=None,
                        help='Файл-сигнал для корректного закрытия окна')
    return parser


def main() -> None:
    args = _build_arg_parser().parse_args()

    # Режим отдельного окна по CSV (вызывается из Dash-колбэка).
    if args.ticker or args.csv:
        ticker = args.ticker or Path(args.csv).stem
        settings = {
            'source': args.source,
            'channel_width_pct': args.channel_width,
            'max_num_sr': args.max_levels,
            'min_strength': args.min_strength,
            'show_pp': args.show_pp,
        }
        run_live_chart_window(
            ticker=ticker,
            csv_path=args.csv,
            settings=settings,
            time_frame=args.timeframe,
            data_dir=args.data_dir,
            poll_interval=args.poll,
            stop_file=args.stop_file,
        )
        # Окно закрыто: выходим, не дожидаясь очистки multiprocessing-очередей.
        os._exit(0)

    # Автономная демонстрация на Examples/ohlcv.csv.
    csv_path = _default_csv_path()
    if not csv_path.exists():
        raise FileNotFoundError(
            f'Не найден файл с барами: {csv_path}. '
            'Передайте свой DataFrame в calculate_sr_levels()/plot_sr_levels() '
            'или запустите: python chart_line.py --ticker RIZ6'
        )

    df = pd.read_csv(csv_path)

    # Начальные параметры можно менять здесь или передавать в функции.
    settings = {
        'source': 'High/Low',        # 'High/Low' | 'Close/Open'
        'channel_width_pct': 10,     # максимальная ширина канала, %
        'max_num_sr': 25,            # максимальное количество уровней, 1..25
        'min_strength': 1,           # минимальная сила уровня, 1..10

        # Остальные параметры Pine (необязательные).
        'prd': 10,
        'max_num_pp': 20,
        'show_pp': True,
    }

    chart, sr_df = plot_sr_levels(df, settings)

    print(f'Баров: {len(df)}')
    print(f'Найдено уровней: {len(sr_df)}')
    if not sr_df.empty:
        print(sr_df.to_string(index=False))

    chart.show(block=True)


if __name__ == '__main__':
    main()

