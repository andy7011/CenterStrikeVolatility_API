import tkinter as tk
from math import cos, sin, radians
import json
import os

# ---------- Конфигурация ----------
CONFIG_FILE = "01MyQuoter.json"   # файл исходных данных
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
    return data


def read_config_safely(path=CONFIG_PATH):
    """Читает конфиг, возвращая None при любой ошибке (файл пишется,
    отсутствует, битый JSON) — чтобы цикл перезагрузки не падал."""
    try:
        return load_config(path)
    except FileNotFoundError:
        print(f"Конфиг не найден: {path}")
    except json.JSONDecodeError as e:
        print(f"Битый JSON в {path}: {e}")
    except (KeyError, ValueError) as e:
        print(f"Ошибка конфига: {e}")
    return None


# Первый запуск: без конфига окно не открываем — данные обязаны быть.
CFG = load_config()

MODE_TRADE = CFG["MODE_TRADE"]


class Speedometer(tk.Canvas):
    """Спидометр со значениями из конфига и динамической перезагрузкой.
    Все исходные значения хранятся в экземпляре, производные
    (масштаб, зоны, риски) пересчитываются при каждом обновлении."""

    def __init__(self, parent, cfg, **kwargs):
        super().__init__(parent, **kwargs)
        self.apply_config(cfg)
        self.bind("<Configure>", lambda e: self._draw())

    # ---------- Обновление данных ----------
    def apply_config(self, cfg):
        """Принимает словарь конфига, пересчитывает производные величины."""
        self.mode = cfg["MODE_TRADE"]
        self.profit_open = cfg["PROFIT_OPEN"]
        self.profit_close = cfg["PROFIT_CLOSE"]
        self.diff_position = cfg["DIFF_POSITION"]
        self.diff_theor = cfg["DIFF_THEOR"]
        self.diff_spread = cfg["DIFF_SPREAD"]

        self.scale_half = round(
            max(abs(self.profit_open), abs(self.profit_close)) * 1.2, 2)
        self.scale_min = -self.scale_half
        self.scale_max = self.scale_half

        self.zones = [
            (self.scale_min,    self.profit_open,  "#f44336"),
            (self.profit_open,  self.profit_close, "#ffeb3b"),
            (self.profit_close, self.scale_max,    "#4caf50"),
        ]
        self.key_points = [
            (self.scale_min,     "",    "",                     "edge"),
            (self.profit_open,   "",    "",                     "threshold"),
            (self.diff_position, "Pos", self.fmt_val(self.diff_position), "var"),
            (0.0,                "",    "0",                    "edge"),
            (self.diff_spread,   "Sp",  self.fmt_val(self.diff_spread),   "var"),
            (self.diff_theor,    "Th",  self.fmt_val(self.diff_theor),    "var"),
            (self.profit_close,  "",    "",                     "threshold"),
            (self.scale_max,     "",    "",                     "edge"),
        ]
        self._draw()

    @staticmethod
    def fmt_val(v):
        """Ноль — просто '0', остальные — со знаком и двумя знаками."""
        return "0" if abs(v) < 1e-9 else f"{v:+.2f}"

    # ---------- Геометрия ----------
    def _dir(self, v):
        norm = (v - self.scale_min) / (self.scale_max - self.scale_min)
        b = radians(135 + norm * 270)
        return cos(b), sin(b)

    def _point(self, v, r):
        c, s = self._dir(v)
        return (self._cx + r * c, self._cy + r * s)

    def _sector(self, v0, v1, r_out, r_in, step_deg=2):
        span_deg = abs(v1 - v0) / (self.scale_max - self.scale_min) * 270
        n = max(2, int(span_deg / step_deg))
        outer = [self._point(v0 + (v1 - v0) * i / n, r_out) for i in range(n + 1)]
        inner = [self._point(v1 - (v1 - v0) * i / n, r_in) for i in range(n + 1)]
        pts = []
        for x, y in outer + inner:
            pts.extend((x, y))
        return pts

    # ---------- Логика стрелки ----------
    def _arrow_target(self):
        """Open -> min(Profit open, Th, Sp); Close -> max(Profit close, Th, Sp)."""
        if self.mode == "Open":
            vals = {"Open": self.profit_open,
                    "Th": self.diff_theor, "Sp": self.diff_spread}
            name = min(vals, key=vals.get)
        else:
            vals = {"Close": self.profit_close,
                    "Th": self.diff_theor, "Sp": self.diff_spread}
            name = max(vals, key=vals.get)
        return name, vals[name]

    # ---------- Отрисовка ----------
    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 60 or h < 60:
            return
        self.delete("all")

        self._cx = w / 2
        R = min((w - 120) / 2, (h - 85) / 1.6)
        self._cy = R + 46
        ring_w = max(10, R * 0.16)
        r_out, r_in = R + ring_w / 2, R - ring_w / 2

        # --- Зоны ---
        for v0, v1, color in self.zones:
            self.create_polygon(self._sector(v0, v1, r_out, r_in),
                                fill=color, outline=color)

        # --- Риски ---
        for v, name, value, kind in self.key_points:
            if kind == "threshold":
                x1, y1 = self._point(v, r_out + 4)
                x2, y2 = self._point(v, r_in)
                self.create_line(x1, y1, x2, y2, fill="black", width=3)
            elif kind == "var":
                if name == "Pos":
                    x1, y1 = self._point(v, r_out + 2)
                    x2, y2 = self._point(v, r_in - 6)
                    self.create_line(x1, y1, x2, y2, fill="black", width=3)
                else:
                    x1, y1 = self._point(v, r_out + 2)
                    x2, y2 = self._point(v, r_in - 6)
                    self.create_line(x1, y1, x2, y2,
                                     fill="#444", width=2, dash=(4, 2))
            else:  # edge
                x1, y1 = self._point(v, r_out)
                x2, y2 = self._point(v, r_in - 18)
                self.create_line(x1, y1, x2, y2, fill="gray", width=2)

        # --- Подписи ---
        r_lab0 = r_out + 24
        level_step = 40
        min_ang = min(15.0, max(10.0, 46.0 * 57.3 / max(r_lab0, 1.0)))

        levels = {}
        prev_v, prev_lvl = None, 0
        for idx in sorted(range(len(self.key_points)),
                          key=lambda i: self.key_points[i][0]):
            v = self.key_points[idx][0]
            lvl = 0
            if prev_v is not None:
                gap = (v - prev_v) / (self.scale_max - self.scale_min) * 270
                if gap < min_ang:
                    lvl = prev_lvl + 1
            levels[idx] = lvl
            prev_v, prev_lvl = v, lvl

        for idx, (v, name, value, kind) in enumerate(self.key_points):
            if not name and not value:
                continue
            x, y = self._point(v, r_lab0 + levels[idx] * level_step)
            bold = name == "Pos"
            if name:
                self.create_text(x, y - 9, text=name,
                                 font=("Arial", 10, "bold" if bold else "normal"),
                                 fill="black" if bold else "#333")
            self.create_text(x, y + 9, text=value,
                             font=("Arial", 9, "bold" if bold else "normal"),
                             fill="black")

        # --- Стрелка ---
        name, val = self._arrow_target()
        c, s = self._dir(val)
        r_tip, r_base = r_in - 8, r_in - 28
        tip = (self._cx + r_tip * c, self._cy + r_tip * s)
        base = (self._cx + r_base * c, self._cy + r_base * s)
        self.create_line(self._cx, self._cy, base[0], base[1],
                         fill="black", width=5)
        self.create_polygon(tip[0], tip[1],
                            base[0] - s * 6, base[1] + c * 6,
                            base[0] + s * 6, base[1] - c * 6,
                            fill="black")
        self.create_oval(self._cx - 10, self._cy - 10,
                         self._cx + 10, self._cy + 10,
                         fill="white", outline="black", width=3)

        # Подпись стрелки: значение сверху, название режима под ним
        self.create_text(self._cx, self._cy + R * 0.42,
                         text=self.fmt_val(val),
                         font=("Arial", 16, "bold"))
        self.create_text(self._cx, self._cy + R * 0.68,
                         text=name,
                         font=("Arial", 11, "bold"))


class App:
    """Окно с циклом динамической перезагрузки конфига."""

    def __init__(self, root):
        self.root = root
        root.title("Profit Speedometer")
        root.geometry("400x340")

        self.speedo = Speedometer(root, CFG, bg="white", highlightthickness=0)
        self.speedo.pack(fill="both", expand=True, padx=1, pady=1)

        self._last_cfg = CFG          # последние успешно прочитанные данные
        self._poll_config()

    def _poll_config(self):
        """Периодическая проверка файла конфига."""
        cfg = read_config_safely()
        if cfg is not None and cfg != self._last_cfg:
            self._last_cfg = cfg
            self.speedo.apply_config(cfg)
            print("Конфиг перезагружен:", cfg)
        # файл может появиться позже, даже если его не было при старте
        self.root.after(RELOAD_MS, self._poll_config)


def demo():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    demo()
