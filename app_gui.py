"""Control Acces Depozite: recunoaștere numere de înmatriculare la porți și monitorizare ETA."""
import threading
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from clock import SimClock
from controller import FleetGateController
from plate_recog.config import PERMIS, OPERATOR, REFUZAT, DUPLICAT
from plate_recog.gate import is_active, is_waiting
from plate_recog.vision import preload as preload_ocr

# ── Design tokens ─────────────────────────────────────────────────────────────
APP_TITLE = "Control Acces Depozite"
COLORS = {
    "bg": "#0f172a", "surface": "#1e293b", "border": "#334155",
    "text": "#f1f5f9", "muted": "#94a3b8", "accent": "#38bdf8", "store": "#c084fc",
    "success": "#4ade80", "warning": "#fbbf24", "danger": "#f87171",
    # Text pe butoane/pătrate e alb: fiecare fundal de mai jos are contrast ≥ 4.5:1 cu #f1f5f9.
    "btn": "#334155", "btn_hover": "#475569",
    "btn_primary": "#0369a1", "btn_primary_hover": "#075985",
    "btn_danger": "#b91c1c", "btn_danger_hover": "#991b1b",
    "tile": "#273449", "tile_hover": "#334155", "tile_busy": "#1e3a8a",
    "tile_ok": "#15803d", "tile_err": "#b91c1c",
}
FONT_SIZES = {"display": 24, "clock": 20, "title": 15, "heading": 12, "body": 10, "small": 9, "icon": 28}
SP = {1: 8, 2: 16, 3: 24, 4: 32, 6: 48}  # grilă de 8px
RADIUS = 14  # colț rotunjit simulat pe Canvas
TILE_SIZE = 136
ACCENT_BAR = 4
ANIM = {"steps": 8, "frame_ms": 28, "hold_ms": 700, "blink_cycles": 4, "refuse_cycles": 3}

STATUS = {  # cheie -> (text chip, culoare)
    "idle": ("Liber", COLORS["muted"]),
    "busy": ("Procesare OCR…", COLORS["accent"]),
    "error": ("Eroare la scanare", COLORS["danger"]),
    PERMIS: ("Trecere permisă", COLORS["success"]),
    OPERATOR: ("Necesită operator", COLORS["warning"]),
    REFUZAT: ("Refuzat", COLORS["danger"]),
    DUPLICAT: ("Scanare duplicat", COLORS["danger"]),
}
CLOCK_SPEEDS = (1, 10, 30)  # viteze ceas simulat; 1 = timp real
GATE_LABELS = {"IN": ("Gate Intrare", "↓"), "OUT": ("Gate Ieșire", "↑")}
SECTIONS = {  # tip locație -> (titlu chenar, descriere, culoare)
    "depot": ("Depozite", "Puncte de plecare: aici se înregistrează plecarea cursei", "accent"),
    "store": ("Magazine", "Destinații de livrare: aici se confirmă sosirea față de ETA", "store"),
}
FAMILY = "TkDefaultFont"  # înlocuit în init_fonts()


# ── Helpers vizuale ───────────────────────────────────────────────────────────
def init_fonts():
    global FAMILY
    families = set(tkfont.families())
    FAMILY = "Segoe UI" if "Segoe UI" in families else tkfont.nametofont("TkDefaultFont").actual("family")


def font(size, bold=False):
    return (FAMILY, FONT_SIZES[size], "bold" if bold else "normal")


def blend(a, b, t):
    """Culoarea aflată la fracțiunea t (0..1) între hex-urile a și b."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def fade(a, b, steps=ANIM["steps"]):
    return [blend(a, b, i / steps) for i in range(1, steps + 1)]


def rounded_rect(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


def make_button(parent, text, command, kind="neutral", size="body"):
    bg, hover = {"neutral": ("btn", "btn_hover"), "primary": ("btn_primary", "btn_primary_hover"),
                 "danger": ("btn_danger", "btn_danger_hover")}[kind]
    bg, hover = COLORS[bg], COLORS[hover]
    pad = (SP[3], SP[2]) if size == "title" else (SP[2], SP[1])
    btn = tk.Button(parent, text=text, command=command, font=font(size, True), cursor="hand2",
                    bg=bg, fg=COLORS["text"], activebackground=hover, activeforeground=COLORS["text"],
                    relief="flat", bd=0, highlightthickness=0, padx=pad[0], pady=pad[1])
    btn.bind("<Enter>", lambda _: btn.config(bg=hover))
    btn.bind("<Leave>", lambda _: btn.config(bg=bg))
    return btn


def label(parent, text="", size="body", color="text", bold=False, bg="surface", **kw):
    return tk.Label(parent, text=text, font=font(size, bold), fg=COLORS[color], bg=COLORS[bg], **kw)


class Chip(tk.Label):
    """Etichetă de status: text colorat pe un fundal din aceeași nuanță, estompat."""

    def __init__(self, parent, bg="surface"):
        self._bg = COLORS[bg]
        super().__init__(parent, font=font("small", True), padx=SP[1], pady=2)

    def set(self, text, color):
        self.config(text=f"●  {text}", fg=color, bg=blend(self._bg, color, 0.16))


# ── Componente ────────────────────────────────────────────────────────────────
class GateTile(tk.Canvas):
    """Pătrat mare de poartă. Click / Enter / Space -> încărcare imagine."""

    def __init__(self, parent, direction, on_click):
        super().__init__(parent, width=TILE_SIZE, height=TILE_SIZE, bg=COLORS["surface"],
                         highlightthickness=0, cursor="hand2", takefocus=1)
        self.direction = direction
        self._on_click = on_click
        self._busy = False
        self._job = None
        self._fill = COLORS["tile"]
        title, arrow = GATE_LABELS[direction]
        c = TILE_SIZE / 2
        self._shape = rounded_rect(self, 1, 1, TILE_SIZE - 1, TILE_SIZE - 1, RADIUS,
                                   fill=self._fill, outline=COLORS["border"], width=1)
        self.create_text(c, 46, text=arrow, font=font("icon", True), fill=COLORS["text"])
        self.create_text(c, 86, text=title, font=font("heading", True), fill=COLORS["text"])
        self._state = self.create_text(c, 110, text="LIBER", font=font("small", True), fill=COLORS["muted"])

        self.bind("<Enter>", lambda _: self._idle() and self._paint(COLORS["tile_hover"]))
        self.bind("<Leave>", lambda _: self._idle() and self._paint(COLORS["tile"]))
        self.bind("<FocusIn>", lambda _: self.itemconfig(self._shape, outline=COLORS["accent"], width=2))
        self.bind("<FocusOut>", lambda _: self.itemconfig(self._shape, outline=COLORS["border"], width=1))
        for seq in ("<Button-1>", "<Return>", "<space>"):
            self.bind(seq, lambda _: self._busy or self._on_click(self))

    # stări publice
    def set_processing(self, on=True):
        if not on:
            return self.reset_visual()
        self._busy = True
        self._set_state("OCR ÎN CURS…")
        pulse = fade(COLORS["tile"], COLORS["tile_busy"], 16) + fade(COLORS["tile_busy"], COLORS["tile"], 16)
        self._loop(pulse)

    def flash_green_once(self):
        self._busy = False
        self._set_state("PERMIS")
        ok = COLORS["tile_ok"]
        hold = [ok] * (ANIM["hold_ms"] // ANIM["frame_ms"])
        self._run(fade(self._fill, ok) + hold + fade(ok, COLORS["tile"]), then=self.reset_visual)

    def blink_green(self, cycles=ANIM["blink_cycles"]):
        self._busy = False
        self._set_state("ÎN MARJA ETA")
        self._run(self._pulse(COLORS["tile_ok"]) * cycles, then=self.reset_visual)

    def blink_red_error(self, persistent=True):
        """persistent=True: pâlpâie până la override (reset_visual); altfel câteva cicluri."""
        self._busy = False
        self._set_state("OVERRIDE NECESAR" if persistent else "REFUZAT")
        if persistent:
            self._loop(self._pulse(COLORS["tile_err"]))
        else:
            self._run(self._pulse(COLORS["tile_err"]) * ANIM["refuse_cycles"], then=self.reset_visual)

    def reset_visual(self):
        self._cancel()
        self._busy = False
        self._set_state("LIBER", COLORS["muted"])
        self._paint(COLORS["tile"])

    # intern
    def _idle(self):
        return self._job is None and not self._busy

    def _pulse(self, color):
        return fade(COLORS["tile"], color) + fade(color, COLORS["tile"])

    def _set_state(self, text, color=None):
        self.itemconfig(self._state, text=text, fill=color or COLORS["text"])

    def _paint(self, color):
        self._fill = color
        self.itemconfig(self._shape, fill=color)

    def _cancel(self):
        if self._job:
            self.after_cancel(self._job)
            self._job = None

    def _run(self, frames, then=None):
        self._cancel()

        def step(i=0):
            if i == len(frames):
                self._job = None
                return then and then()
            self._paint(frames[i])
            self._job = self.after(ANIM["frame_ms"], step, i + 1)

        step()

    def _loop(self, frames):
        self._run(frames, then=lambda: self._loop(frames))


class DepotRowCard(tk.Frame):
    """Card de depozit: bară de accent pe stânga = status, info, acțiuni operator, două porți."""

    def __init__(self, parent, code, location, on_gate, on_override, on_reject, kind="depot"):
        super().__init__(parent, bg=COLORS["surface"], highlightthickness=1,
                         highlightbackground=COLORS["border"])
        self.code = code
        self.kind = kind
        self.scan_id = None
        self.pending_tile = None

        self._bar = tk.Frame(self, width=ACCENT_BAR, bg=COLORS["muted"])
        self._bar.pack(side="left", fill="y")
        body = tk.Frame(self, bg=COLORS["surface"], padx=SP[3], pady=SP[2])
        body.pack(side="left", fill="both", expand=True)
        body.columnconfigure(0, weight=1)

        info = tk.Frame(body, bg=COLORS["surface"])
        info.grid(row=0, column=0, sticky="nsew", padx=(0, SP[3]))
        head = tk.Frame(info, bg=COLORS["surface"])
        head.pack(anchor="w", fill="x")
        tk.Label(head, text=code.upper(), font=font("title", True), width=3, fg=COLORS["bg"],
                 bg=COLORS[SECTIONS[kind][2]], pady=2).pack(side="left")
        label(head, location.address or "Adresă necompletată", "heading", bold=True,
              anchor="w", justify="left").pack(side="left", padx=(SP[2], 0), fill="x")

        gps = (f"{location.latitude:.5f}, {location.longitude:.5f}"
               if location.latitude is not None and location.longitude is not None else "indisponibil")
        label(info, f"GPS  {gps}", "small", "muted").pack(anchor="w", pady=(SP[1], SP[2]))
        self._chip = Chip(info)
        self._chip.pack(anchor="w")
        self._detail = label(info, "", "small", "muted", anchor="w", justify="left", wraplength=420)
        self._detail.pack(anchor="w", fill="x", pady=(SP[1], 0))
        self._actions = tk.Frame(info, bg=COLORS["surface"])
        make_button(self._actions, "Override Manual", lambda: on_override(self), "primary").pack(side="left")
        make_button(self._actions, "Respinge", lambda: on_reject(self), "danger").pack(side="left", padx=(SP[1], 0))

        gates = tk.Frame(body, bg=COLORS["surface"])
        gates.grid(row=0, column=1, sticky="e")
        self.tiles = {d: GateTile(gates, d, lambda t: on_gate(self, t)) for d in ("IN", "OUT")}
        self.tiles["IN"].pack(side="left")
        self.tiles["OUT"].pack(side="left", padx=(SP[2], 0))
        info.bind("<Configure>", lambda e: self._detail.config(wraplength=max(e.width, 200)))
        self.set_status("idle")

    def set_status(self, key, detail=""):
        text, color = STATUS[key]
        self._chip.set(text, color)
        self._bar.config(bg=color)
        self._detail.config(text=detail)

    def show_override_controls(self, scan_id, tile):
        self.scan_id, self.pending_tile = scan_id, tile
        self._actions.pack(anchor="w", pady=(SP[2], 0))

    def hide_override_controls(self):
        self.scan_id, self.pending_tile = None, None
        self._actions.pack_forget()


class ScrollableList(tk.Frame):
    """Listă verticală cu scroll: rotița funcționează oriunde deasupra listei."""

    def __init__(self, parent):
        super().__init__(parent, bg=COLORS["bg"])
        self.canvas = tk.Canvas(self, bg=COLORS["bg"], highlightthickness=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview, style="Dark.Vertical.TScrollbar")
        self.inner = tk.Frame(self.canvas, bg=COLORS["bg"])
        window = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.inner.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(window, width=e.width))
        self.bind_all("<MouseWheel>", lambda e: self._scroll(e, -e.delta // 120 or (-1 if e.delta > 0 else 1)))
        self.bind_all("<Button-4>", lambda e: self._scroll(e, -1))  # Linux
        self.bind_all("<Button-5>", lambda e: self._scroll(e, 1))

    def _scroll(self, event, units):
        widget = self.winfo_containing(event.x_root, event.y_root)
        if widget is not None and str(widget).startswith(str(self.canvas)):
            self.canvas.yview_scroll(units, "units")

    def clear(self):
        for child in self.inner.winfo_children():
            child.destroy()
        self.canvas.yview_moveto(0)


# ── Aplicația ─────────────────────────────────────────────────────────────────
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        init_fonts()
        self.title(APP_TITLE)
        self.geometry("1200x780")
        self.minsize(920, 600)
        self.configure(bg=COLORS["bg"])
        style = ttk.Style(self)
        style.theme_use("clam")  # singura temă care respectă culorile pe Windows
        style.configure("Dark.Vertical.TScrollbar", background=COLORS["btn"], troughcolor=COLORS["bg"],
                        bordercolor=COLORS["bg"], lightcolor=COLORS["btn"], darkcolor=COLORS["btn"],
                        arrowcolor=COLORS["muted"], gripcount=0)
        style.map("Dark.Vertical.TScrollbar", background=[("active", COLORS["btn_hover"])])
        self.clock = SimClock(speed=CLOCK_SPEEDS[0])  # +5m/+15m/+1h sar înainte
        self.controller = None
        self.cards = {}
        self._next_eta = None

        self._build_header()
        self.content = tk.Frame(self, bg=COLORS["bg"])
        self.content.pack(fill="both", expand=True)
        self.start_screen = self._build_start_screen()
        self.dashboard = self._build_dashboard()
        self.start_screen.pack(fill="both", expand=True)
        self._tick()
        threading.Thread(target=preload_ocr, daemon=True).start()

    # layout
    def _build_header(self):
        header = tk.Frame(self, bg=COLORS["surface"], padx=SP[3], pady=SP[2])
        header.pack(fill="x")
        tk.Frame(self, bg=COLORS["border"], height=1).pack(fill="x")
        left = tk.Frame(header, bg=COLORS["surface"])
        left.pack(side="left")
        label(left, APP_TITLE, "title", bold=True).pack(anchor="w")
        self.file_label = label(left, "Niciun fișier încărcat", "small", "muted")
        self.file_label.pack(anchor="w")

        make_button(header, "Încarcă Excel", self.open_excel_dialog, "primary").pack(side="right")
        clock = tk.Frame(header, bg=COLORS["surface"], padx=SP[3])
        clock.pack(side="right")
        label(clock, "CEAS SISTEM", "small", "muted", bold=True).pack(anchor="e")
        self.clock_label = label(clock, "", "clock", bold=True)
        self.clock_label.pack(anchor="e")
        self.date_label = label(clock, "", "small", "muted")
        self.date_label.pack(anchor="e")

    def _build_start_screen(self):
        frame = tk.Frame(self.content, bg=COLORS["bg"])
        box = tk.Frame(frame, bg=COLORS["bg"])
        box.place(relx=0.5, rely=0.45, anchor="center")
        label(box, "▦", "display", "accent", bg="bg").pack()
        label(box, "Niciun fișier încărcat", "display", bold=True, bg="bg").pack(pady=(SP[1], SP[1]))
        label(box, "Deschide fișierul Excel cu cursele și locațiile\n"
                   "pentru a afișa porțile fiecărui depozit.",
              "heading", "muted", bg="bg", justify="center").pack(pady=(0, SP[4]))
        make_button(box, "Deschide Spreadsheet Excel", self.open_excel_dialog, "primary", "title").pack()
        return frame

    def _build_dashboard(self):
        frame = tk.Frame(self.content, bg=COLORS["bg"], padx=SP[3], pady=SP[2])
        bar = tk.Frame(frame, bg=COLORS["surface"], padx=SP[2], pady=SP[2],
                       highlightthickness=1, highlightbackground=COLORS["border"])
        bar.pack(fill="x", pady=(0, SP[2]))
        self.trips_chip = Chip(bar)
        self.trips_chip.pack(side="left")
        self.pending_chip = Chip(bar)
        self.pending_chip.pack(side="left", padx=(SP[1], 0))
        self.trip_banner = label(bar, "", "body", anchor="w")
        self.trip_banner.pack(side="left", padx=(SP[2], 0), fill="x", expand=True)

        sim = tk.Frame(bar, bg=COLORS["surface"])
        sim.pack(side="right")
        label(sim, "Simulare timp", "small", "muted", bold=True).pack(side="left", padx=(0, SP[1]))
        for text, minutes in (("+5m", 5), ("+15m", 15), ("+1h", 60)):
            make_button(sim, text, lambda m=minutes: self._advance_clock(m)).pack(side="left", padx=(0, SP[1]))
        self.speed_button = make_button(sim, "", self._cycle_clock_speed)
        self.speed_button.pack(side="left", padx=(0, SP[1]))
        self._show_clock_speed()
        make_button(sim, "Sync Cursa", self._sync_clock_to_trip, "primary").pack(side="left")

        self.depot_list = ScrollableList(frame)
        self.depot_list.pack(fill="both", expand=True)
        return frame

    # ceas
    def _tick(self):
        self._tick_once()
        self.after(1000, self._tick)

    def _advance_clock(self, minutes):
        self.clock.advance(minutes=minutes)
        self._tick_once()

    def _cycle_clock_speed(self):
        nxt = CLOCK_SPEEDS[(CLOCK_SPEEDS.index(self.clock.speed) + 1) % len(CLOCK_SPEEDS)]
        self.clock.set_speed(nxt)
        self._show_clock_speed()

    def _show_clock_speed(self):
        self.speed_button.config(text=f"Viteză {self.clock.speed:g}×")

    def _sync_clock_to_trip(self):
        if self._next_eta is None:
            messagebox.showinfo("Sync Cursa", "Nu există nicio oprire activă cu ETA calculat.", parent=self)
            return
        self.clock.set_time(self._next_eta)
        self._tick_once()

    def _tick_once(self):
        now = self.clock.now()
        self.clock_label.config(text=f"{now:%H:%M:%S}")
        self.date_label.config(text=f"{now:%d.%m.%Y}")

    # date
    def open_excel_dialog(self):
        path = filedialog.askopenfilename(parent=self, title="Alege fișierul Excel",
                                          filetypes=[("Excel", "*.xlsx *.xlsm"), ("Toate fișierele", "*.*")])
        if not path:
            return
        controller = FleetGateController(path, clock=self.clock)
        try:
            controller.locations()
            controller.data()
        except PermissionError:
            messagebox.showerror("Fișier blocat", f"{Path(path).name} este deschis în Excel.\n"
                                 "Închide fișierul în Excel și încearcă din nou.", parent=self)
            return
        except (OSError, ValueError, KeyError, TypeError) as error:
            messagebox.showerror("Import eșuat", f"Nu am putut citi fișierul:\n{error}", parent=self)
            return
        self.controller = controller
        self.file_label.config(text=f"{Path(path).name}  ·  încărcat la {datetime.now():%H:%M}")
        self.start_screen.pack_forget()
        self.dashboard.pack(fill="both", expand=True)
        self._render_depots()
        self._refresh_trip_banner()

    def _render_depots(self):
        self.depot_list.clear()
        self.cards = {}
        locations = self.controller.locations()
        if not locations:
            label(self.depot_list.inner, "Foaia Locatii nu conține niciun depozit.", "heading", "muted",
                  bg="bg").pack(pady=SP[6])
            return
        origins = {t["origin"] for t in self.controller.data()["trips"]}  # depozit = origine a unei curse
        groups = {"depot": [c for c in locations if c in origins], "store": [c for c in locations if c not in origins]}
        for kind, codes in groups.items():
            if not codes:
                continue
            title, hint, color = SECTIONS[kind]
            panel = tk.Frame(self.depot_list.inner, bg=COLORS["bg"], highlightthickness=2,
                             highlightbackground=COLORS[color], padx=SP[2], pady=SP[2])
            panel.pack(fill="x", pady=(0, SP[3]))
            head = tk.Frame(panel, bg=COLORS["bg"])
            head.pack(fill="x", pady=(0, SP[2]))
            label(head, f"{title}  ({len(codes)})", "title", color, bold=True, bg="bg").pack(side="left")
            label(head, hint, "small", "muted", bg="bg").pack(side="left", padx=(SP[2], 0))
            for code in codes:
                card = DepotRowCard(panel, code, locations[code], self.handle_gate_upload,
                                    self.handle_manual_override, self.handle_reject, kind)
                card.pack(fill="x", pady=(0, SP[1]))
                self.cards[code] = card

    def _refresh_trip_banner(self):
        try:
            data = self.controller.data()
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.trips_chip.set("Date indisponibile", COLORS["danger"])
            self.trip_banner.config(text=f"Nu pot citi fișierul: {error}")
            return
        active = [t for t in data["trips"] if is_active(t, data)]
        plates = {t["trip_id"]: t["plate"] for t in data["trips"]}
        upcoming = sorted((s for s in data["stops"] if is_waiting(s) and isinstance(s["eta"], datetime)),
                          key=lambda s: s["eta"])
        self.trips_chip.set("1 cursă activă" if len(active) == 1 else f"{len(active)} curse active", COLORS["success"] if active else COLORS["muted"])
        waiting = len(self.controller.pending())
        self.pending_chip.set(f"{waiting} la operator" if waiting else "Nimic la operator",
                              COLORS["warning"] if waiting else COLORS["muted"])
        if upcoming:
            nxt = upcoming[0]
            self._next_eta = nxt["eta"]
            self.trip_banner.config(text=f"Următoarea oprire:  {plates.get(nxt['trip_id'], '—')}  →  "
                                         f"{str(nxt['location']).upper()}   ·   ETA {nxt['eta']:%H:%M}")
        else:
            self._next_eta = None
            self.trip_banner.config(text="Nicio oprire în așteptare cu ETA calculat.")

    # porți
    def handle_gate_upload(self, card, tile):
        now = self.clock.now()  # ora scanării = momentul click-ului, nu după alegerea pozei
        paths = filedialog.askopenfilenames(parent=self, title=f"Imagine pentru {GATE_LABELS[tile.direction][0]}",
                                            filetypes=[("Imagini", "*.jpg *.jpeg *.png *.bmp"),
                                                       ("Toate fișierele", "*.*")])
        if not paths:
            return
        if card.pending_tile:  # o nouă scanare închide override-ul vechi rămas nerezolvat
            card.pending_tile.reset_visual()
            card.hide_override_controls()
        tile.set_processing(True)
        card.set_status("busy")
        def worker():
            try:
                scan = self.controller.scan(list(paths), card.code, now, tile.direction)
            except Exception as error:  # orice eroare din OCR trebuie raportată în UI, nu pierdută în thread
                self.after(0, self._on_scan_error, card, tile, error)
            else:
                self.after(0, self._on_scan_complete, card, tile, scan)

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_error(self, card, tile, error):
        tile.reset_visual()
        if isinstance(error, PermissionError):  # Excel ține fișierul blocat cât e deschis
            name = self.controller.excel_path.name
            card.set_status("error", f"{name} este deschis în Excel")
            messagebox.showerror("Fișier blocat", f"{name} este deschis în Excel, așa că nu poate fi citit.\n"
                                 "Închide fișierul în Excel și scanează din nou.", parent=self)
            return
        card.set_status("error", str(error))
        messagebox.showerror("Scanare eșuată", f"Scanarea nu a putut fi procesată:\n{error}", parent=self)

    def _on_scan_complete(self, card, tile, scan):
        d = scan.decision
        card.set_status(d.result, f"{d.plate or 'număr necitit'}  ·  {d.reason or '—'}")
        if d.result == PERMIS:
            tile.blink_green() if tile.direction == "OUT" and d.eta else tile.flash_green_once()
        elif d.result == OPERATOR:
            tile.blink_red_error()
            card.show_override_controls(scan.scan_id, tile)
        else:
            tile.blink_red_error(persistent=False)
        self._refresh_trip_banner()

    def handle_manual_override(self, card):
        scan = next(s for s in self.controller.scans if s.scan_id == card.scan_id)
        plate = self._ask_plate_dialog(scan.decision.plate or "")
        if plate is None:
            return
        try:
            d = self.controller.approve(card.scan_id, plate)
        except (ValueError, OSError) as error:
            messagebox.showerror("Override respins", str(error), parent=self)
            return
        tile = card.pending_tile
        card.hide_override_controls()
        tile.flash_green_once()
        card.set_status(PERMIS, f"{d.plate}  ·  {d.reason}")
        self._refresh_trip_banner()

    def handle_reject(self, card):
        d = self.controller.reject(card.scan_id)
        card.pending_tile.reset_visual()
        card.hide_override_controls()
        card.set_status(REFUZAT, f"{d.plate or '—'}  ·  {d.reason}")
        self._refresh_trip_banner()

    def _ask_plate_dialog(self, default=""):
        plate = simpledialog.askstring("Override manual",
                                       "Confirmă sau corectează numărul de înmatriculare:\n(ex. CJ12ABC)",
                                       initialvalue=default, parent=self)
        return plate.strip() if plate and plate.strip() else None


if __name__ == "__main__":
    App().mainloop()
