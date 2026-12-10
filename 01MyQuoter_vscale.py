import tkinter as tk
import json
import os

# ---------- Конфигурация ----------
CONFIG_FILE = os.path.basename(__file__).split("_")[0] + ".json"   # файл исходных данных
RELOAD_MS = 2000                  # период проверки файла, мс

CONFIG_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(CONFIG_DIR, CONFIG_FILE)

REQUIRED_KEYS = ("PROFIT_OPEN", "PROFIT_CLOSE", "DIFF_POSITION",
                 "DIFF_THEOR", "DIFF_SPREAD", "MODE_TRADE")


def load_config(path=CONFIG_PATH):
    """Читает JSON и возвращает словарь значений.
    Проверяет обязательные ключи и валидирует режим."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    missing = [k for k in REQUIRED_KEYS if k not in data]
    if missing:
        raise KeyError(f"В {path} нет ключей: {', '.join(missing)}")
    if data["MODE_TRADE"] not in ("Open", "Close"):
        raise ValueError(f"MODE_TRADE должен быть 'Open' или 'Close', "
                         f"а не {data['MODE_TRADE']!r}")
    # Галки Th/Sp опциональны (старые файлы без них): по умолчанию включены.
    data.setdefault("THEOR_FLAG", True)
    data.setdefault("SPREAD_FLAG", True)
    return data


def read_config_safely(path=CONFIG_PATH):
    """Читает конфиг, возвращая None при любой ошибке (файл пишется,
    отсутствует, битый JSON) — чтобы цикл перезагрузки не падал.
    OSError ловит и PermissionError [WinError 32]: при атомарной записи
    (os.replace) читатель может поймать момент, когда файл занят."""
    try:
        return load_config(path)
    except FileNotFoundError:
        print(f"Конфиг не найден: {path}")
    except json.JSONDecodeError as e:
        print(f"Битый JSON в {path}: {e}")
    except OSError as e:
        print(f"Файл {path} недоступен (занят/сбой): {e}")
    except (KeyError, ValueError) as e:
        print(f"Ошибка конфига: {e}")
    return None


# Первый запуск: без конфига окно не открываем — данные обязаны быть.
CFG = load_config()

MODE_TRADE = CFG["MODE_TRADE"]


class SkewScale(tk.Canvas):
    """Вертикальная шкала-индикатор со значениями из конфига и
    динамической перезагрузкой. Секторы снизу вверх: красный, жёлтый,
    зелёный (красный — внизу, зелёный — вверху). Все исходные значения
    хранятся в экземпляре, производные (границы шкалы, зоны) считаются
    заново при каждой отрисовке. Названия отметок рисуются слева от
    шкалы, значения — справа."""

    MIN_LABEL_GAP = 6.0   # мин. зазор между подписями соседних отметок, px

    def __init__(self, parent, cfg, **kwargs):
        super().__init__(parent, **kwargs)
        self.apply_config(cfg)
        self.bind("<Configure>", lambda e: self._draw())

    # ---------- Обновление данных ----------
    def apply_config(self, cfg):
        """Принимает словарь конфига и сохраняет исходные значения.
        Производные величины (границы шкалы, зоны, отметки) не хранятся,
        а пересчитываются в _recompute() при каждой отрисовке — поэтому
        границы min/max всегда соответствуют последним значениям."""
        self.mode = cfg["MODE_TRADE"]
        self.profit_open = cfg["PROFIT_OPEN"]
        self.profit_close = cfg["PROFIT_CLOSE"]
        self.diff_position = cfg["DIFF_POSITION"]
        self.diff_theor = cfg["DIFF_THEOR"]
        self.diff_spread = cfg["DIFF_SPREAD"]
        # Sel.profit — половина ширины рабочей зоны (пишет 01MyQuoter.py).
        # Для старых файлов без ключа берём 1.0, чтобы отрисовка не падала.
        self.sel_profit = cfg.get("SEL_PROFIT", 1.0)
        # Галки Th/Sp: выключенная величина не участвует в выборе маркера
        # (но отображается на шкале как обычно).
        self.theor_flag = bool(cfg.get("THEOR_FLAG", True))
        self.spread_flag = bool(cfg.get("SPREAD_FLAG", True))
        self._draw()

    def _recompute(self):
        """Пересчитывает производные величины из текущих значений:
        границы шкалы, зоны и отметки. Вызывается при каждой отрисовке,
        поэтому любое изменение значений сразу отражается на границах.

        Границы рабочей зоны вокруг центра Diff.eff.position:
          красная зона заканчивается в Diff_POSITION - Sel.profit,
          зелёная начинается в Diff_POSITION + Sel.profit.
        Границы шкалы берутся по всем отображаемым величинам (включая
        Diff.spread и границы рабочей зоны), и наружу от полученных границ
        добавляется запас 10% от размаха шкалы:
          lo = min(Profit open, Profit close, Diff.position, Diff.theor,
                   Diff.spread,
                   Diff.position - Sel.profit, Diff.position + Sel.profit)
          hi = max(тех же величин)
          margin = (hi - lo) * 0.10
          min = lo - margin,  max = hi + margin
        Запас добавляется именно наружу (в минус — ниже, в плюс — выше),
        поэтому все отметки гарантированно попадают в границы шкалы."""
        zone_low = self.diff_position - self.sel_profit
        zone_high = self.diff_position + self.sel_profit
        candidates = (
            self.profit_open,
            self.profit_close,
            self.diff_position,
            self.diff_theor,
            self.diff_spread,
            self.diff_position - self.sel_profit,
            self.diff_position + self.sel_profit,
        )
        lo, hi = min(candidates), max(candidates)
        # Запас 10% от размаха; при вырожденной шкале (все значения равны)
        # берём фиксированный ненулевой запас, чтобы не делить на ноль.
        margin = (hi - lo) * 0.10 if hi - lo > 1e-9 else 1.0
        self.scale_min = round(lo - margin, 2)
        self.scale_max = round(hi + margin, 2)
        # Защита от вырожденной шкалы (все величины равны 0): даём ненулевой
        # размах, чтобы не делить на ноль при расчёте координат.
        if self.scale_max - self.scale_min < 1e-9:
            self.scale_min, self.scale_max = -1.0, 1.0

        self.zones = [
            (self.scale_min, zone_low, "#f44336"),
            (zone_low, zone_high,      "#ffeb3b"),
            (zone_high, self.scale_max, "#4caf50"),
        ]
        # Отметки: (значение, название, значение-строка, тип).
        #   edge   — ноль на шкале;
        #   profit — Profit open / Profit close;
        #   pos    — Diff.eff.position (центр рабочей зоны);
        #   var    — Th/Sp (Diff.theor / Diff.spread).
        self.key_points = [
            (self.profit_open,   "Open",  self.fmt_val(self.profit_open), "profit"),
            (self.diff_theor,    "Th",    self.fmt_val(self.diff_theor),  "var"),
            (self.diff_spread,   "Sp",    self.fmt_val(self.diff_spread), "var"),
            (self.diff_position, "Pos",   self.fmt_val(self.diff_position), "pos"),
            (self.profit_close,  "Close", self.fmt_val(self.profit_close), "profit"),
        ]
        # Ноль показываем только если он попадает в границы шкалы.
        if self.scale_min <= 0.0 <= self.scale_max:
            self.key_points.append((0.0, "", "0", "edge"))

    @staticmethod
    def fmt_val(v):
        """Ноль — просто '0', остальные — со знаком и двумя знаками."""
        return "0" if abs(v) < 1e-9 else f"{v:+.2f}"

    # ---------- Логика маркера ----------
    def _arrow_target(self):
        """Open -> min(Profit open, Th, Sp); Close -> max(Profit close, Th, Sp).
        Выключенная галка (Th или Sp) исключает свою величину из выбора:
        берётся min/max только по включённым величинам и Profit."""
        if self.mode == "Open":
            vals = {"Open": self.profit_open}
            picker = min
        else:
            vals = {"Close": self.profit_close}
            picker = max
        if self.theor_flag:
            vals["Th"] = self.diff_theor
        if self.spread_flag:
            vals["Sp"] = self.diff_spread
        name = picker(vals, key=vals.get)
        return name, vals[name]

    # ---------- Раскладка подписей ----------
    @staticmethod
    def _text_height(size=10):
        """Высота строки в пикселях для расстановки подписей по вертикали."""
        return size * 1.25

    def _layout_marks(self, y0, y1):
        """Возвращает отметки, отсортированные по значению (сверху — больше),
        и уровень (смещение по горизонтали) подписи каждой — чтобы соседние
        подписи не наезжали по вертикали."""
        span = self.scale_max - self.scale_min
        marks = sorted(self.key_points, key=lambda m: -m[0])

        def ypos(v):
            return y1 - (v - self.scale_min) / span * (y1 - y0)

        levels = []
        prev_bottom = None
        prev_lvl = 0
        half = self._text_height(10) / 2
        for v, name, value, kind in marks:
            y = ypos(v)
            lvl = 0
            if prev_bottom is not None and y - half < prev_bottom + self.MIN_LABEL_GAP:
                lvl = prev_lvl + 1
            levels.append(lvl)
            prev_bottom = y + half
            prev_lvl = lvl
        return marks, levels

    # ---------- Отрисовка ----------
    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 80 or h < 120:
            return
        self.delete("all")

        # Производные величины (границы min/max, зоны, отметки) считаем
        # заново при каждой отрисовке — из последних значений.
        self._recompute()

        y0, y1 = 14, h - 14          # y0 — верх (max), y1 — низ (min)
        cx = w / 2
        band_w = 23
        bl, br = cx - band_w / 2, cx + band_w / 2
        span = self.scale_max - self.scale_min

        def Y(v):
            # Большее значение — выше (меньше y).
            return y1 - (v - self.scale_min) / span * (y1 - y0)

        # --- Секторы (снизу вверх: красный, жёлтый, зелёный) ---
        for v0, v1, color in self.zones:
            ya, yb = Y(v0), Y(v1)
            self.create_rectangle(bl, min(ya, yb), br, max(ya, yb),
                                  fill=color, outline=color)
        # --- Контур шкалы ---
        self.create_rectangle(bl, y0, br, y1, outline="#555", width=2)

        # --- Отметки и подписи (названия слева, значения справа) ---
        marks, levels = self._layout_marks(y0, y1)
        tick_left = 14
        tick_right = 14
        level_step = 34

        for (v, name, value, kind), lvl in zip(marks, levels):
            y = Y(v)
            if kind == "edge":
                self.create_line(bl, y, br, y, fill="gray", width=2)
            elif kind == "pos":
                self.create_line(bl - 4, y, br + 4, y, fill="black", width=4)
            elif kind == "profit":
                self.create_line(bl - 4, y, br + 4, y, fill="#1565c0", width=3)
            else:  # var (Th/Sp)
                self.create_line(bl - 2, y, br + 2, y,
                                 fill="#444", width=2, dash=(4, 2))

            if not name and not value:
                continue
            x_name = bl - tick_left - lvl * level_step
            x_val = br + tick_right + lvl * level_step
            # Соединительные линии от шкалы к подписям
            if name:
                self.create_line(bl, y, x_name + 5, y, fill="#bbb")
                self.create_text(x_name, y, text=name, anchor="e",
                                 font=("Arial", 10, "bold" if kind == "pos" else "normal"),
                                 fill="black" if kind == "pos" else "#333")
            if value:
                self.create_line(br, y, x_val - 5, y, fill="#bbb")
                self.create_text(x_val, y, text=value, anchor="w",
                                 font=("Arial", 9, "bold" if kind == "pos" else "normal"),
                                 fill="black")

        # --- Маркер целевого значения (по режиму и галкам Th/Sp) ---
        _, tval = self._arrow_target()
        ty = Y(tval)
        tri = 9
        self.create_polygon(br, ty, br + tri + 4, ty - tri, br + tri + 4, ty + tri,
                            fill="black")


class App:
    """Окно с циклом динамической перезагрузки конфига."""

    def __init__(self, root):
        self.root = root
        root.title(os.path.splitext(CONFIG_FILE)[0] + "_vscale")
        root.geometry("220x620")

        self.scale = SkewScale(root, CFG, bg="white", highlightthickness=0)
        self.scale.pack(fill="both", expand=True)

        self._last_cfg = CFG          # последние успешно прочитанные данные
        self._poll_config()

    def _poll_config(self):
        """Периодическая проверка файла конфига. Перепланирование — в finally:
        цепочка root.after не должна обрываться ни при какой ошибке чтения или
        отрисовки, иначе показания «застывают» на последних значениях."""
        try:
            cfg = read_config_safely()
            if cfg is not None and cfg != self._last_cfg:
                self.scale.apply_config(cfg)
                self._last_cfg = cfg   # фиксируем только после успешной отрисовки
                print("Конфиг перезагружен:", cfg)
        except Exception as e:
            print(f"Ошибка цикла перезагрузки: {e}")
        finally:
            # файл может появиться позже, даже если его не было при старте
            self.root.after(RELOAD_MS, self._poll_config)


def demo():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    demo()
