import ctypes
import sys
import tkinter as tk
import tkinter.font
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from openpyxl import load_workbook

from clock import DEFAULT_TIME_SPEED, SimClock
from excel_io import load_locations
from plate_recog.config import EXCEL_PATH
from plate_recog.storage import load_data

FONT_DIR = Path(__file__).resolve().parent / "fonts"
TIME_FORMAT = "%Y-%m-%d %H:%M"
SOON_MINUTES = 30
SPEEDS = (1, 10, 30, 60, 300)
GRADIENT = ("#b0001a", "#e2001a")
C = {"bg": "#ffffff", "card": "#ffffff", "text": "#1f1f1f", "muted": "#6b6b6b",
     "line": "#eeeeee", "accent": "#e2001a", "soft": "#fdecee", "accent_dark": "#b0001a",
     "side_active": "#8c0014", "side_text": "#ffe4e7", "side_alert": "#ffd84d"}
STATUS = {
    "Livrat": ("#15803d", "#f0fdf4"), "Finalizată": ("#15803d", "#f0fdf4"),
    "Întârziat": ("#b91c1c", "#fef2f2"), "Întârziată": ("#b91c1c", "#fef2f2"),
    "Sosește curând": ("#b45309", "#fffbeb"), "În drum": ("#334155", "#f8fafc"),
    "Programat": ("#374151", "#ffffff"), "Neplecată": ("#6b7280", "#ffffff"),
}


def load_font():
    if sys.platform == "win32":
        for file in FONT_DIR.glob("Inter-*.ttf"):
            ctypes.windll.gdi32.AddFontResourceExW(str(file), 0x10, 0)
    return "Inter" if "Inter" in tk.font.families() else "Segoe UI"


def read_excel(path):
    data = load_data(path)
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        if "Locatii" not in workbook.sheetnames:
            raise ValueError("Lipsește foaia Locatii.")
        data["locations"] = load_locations(workbook["Locatii"])
    finally:
        workbook.close()
    return data


def fmt(value):
    if isinstance(value, datetime):
        return value.strftime("%d.%m %H:%M")
    return "—" if value is None else str(value)


def countdown(stop, now):
    if stop["status"] == "arrived" or not isinstance(stop["eta"], datetime):
        return "—"
    minutes = round((stop["eta"] - now).total_seconds() / 60)
    hours, rest = divmod(abs(minutes), 60)
    text = f"{hours} h {rest} min" if hours else f"{rest} min"
    return f"în {text}" if minutes >= 0 else f"întârziere {text}"


def stop_status(stop, now):
    if stop["status"] == "arrived":
        return "Livrat"
    if not isinstance(stop["eta"], datetime):
        return "Programat"
    if stop["eta"] < now:
        return "Întârziat"
    return "Sosește curând" if (stop["eta"] - now).total_seconds() <= SOON_MINUTES * 60 else "Programat"


def trip_status(trip, stops, now):
    if stops and all(s["status"] == "arrived" for s in stops):
        return "Finalizată"
    if trip["departure_time"] is None or trip["departure_time"] > now:
        return "Neplecată"
    return "Întârziată" if any(stop_status(s, now) == "Întârziat" for s in stops) else "În drum"


class Table(tk.Frame):
    def __init__(self, parent, columns, height):
        super().__init__(parent, bg=C["line"], padx=1, pady=1)
        self.tree = ttk.Treeview(self, columns=[c for c, _ in columns], show="headings",
                                 height=height, selectmode="browse")
        for name, width in columns:
            self.tree.heading(name, text=name, anchor="w")
            self.tree.column(name, width=width, anchor="w")
        for status, (fg, bg) in STATUS.items():
            self.tree.tag_configure(status, foreground=fg, background=bg)
        self.tree.pack(fill="both", expand=True)

    def fill(self, rows):
        ids = [iid for iid, _, _ in rows]
        if list(self.tree.get_children()) != ids:
            self.tree.delete(*self.tree.get_children())
            for iid in ids:
                self.tree.insert("", "end", iid=iid)
        for iid, values, status in rows:
            self.tree.item(iid, values=[fmt(v) for v in values], tags=(status,))

    def selected(self):
        return next(iter(self.tree.selection()), None)


class Cards(tk.Frame):
    def __init__(self, parent, app, titles):
        super().__init__(parent, bg=C["bg"])
        self.values = {}
        for i, title in enumerate(titles):
            card = app.card(self)
            card.grid(row=0, column=i, sticky="nsew", padx=(0, 12))
            self.columnconfigure(i, weight=1)
            self.values[title] = app.label(card, "—", 20, True, bg="card")
            self.values[title].pack(anchor="w")
            app.label(card, title, 9, color="muted", bg="card").pack(anchor="w")

    def set(self, values):
        for title, value in zip(self.values, values):
            self.values[title].config(text=value)


class App:
    def __init__(self, root):
        self.root, self.clock, self.font = root, SimClock(), load_font()
        self.data = self.path = self.view = self.paused_speed = self.minute = None
        self.nav = {}
        root.title("Livrări")
        root.geometry("1200x780")
        root.configure(bg=C["bg"])
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Treeview", font=(self.font, 10), rowheight=30, borderwidth=0)
        style.configure("Treeview.Heading", font=(self.font, 9, "bold"), background=C["soft"],
                        foreground=C["muted"], relief="flat")
        style.map("Treeview", background=[("selected", "#fbd3d8")], foreground=[("selected", C["text"])])

        self.side = tk.Canvas(root, width=250, highlightthickness=0)
        self.side.pack(side="left", fill="y")
        self.side.bind("<Configure>", lambda _: self.draw_gradient())
        main = tk.Frame(root, bg=C["bg"], padx=26, pady=20)
        main.pack(side="left", fill="both", expand=True)

        self.side.create_text(22, 34, text="Livrări", anchor="w", fill="white", font=(self.font, 17, "bold"))
        self.side.create_window(22, 66, anchor="nw", width=206,
                                window=self.button(self.side, "Importă Excel…", self.import_excel, True))
        self.side.create_window(22, 112, anchor="nw", width=206,
                                window=self.button(self.side, "Reîncarcă", self.reload))
        self.file_text = self.side.create_text(22, 166, anchor="w", fill=C["side_text"],
                                               text="Niciun fișier", font=(self.font, 8))

        self.build_clock(main)
        self.title = self.label(main, "", 20, True)
        self.title.pack(anchor="w", pady=(20, 0))
        self.subtitle = self.label(main, "", color="muted")
        self.subtitle.pack(anchor="w", pady=(0, 14))
        self.depot_view, self.store_view = self.build_depot(main), self.build_store(main)

        if Path(EXCEL_PATH).exists():
            self.load(EXCEL_PATH)
        else:
            self.show(None)
        self.tick()

    def label(self, parent, text, size=10, bold=False, color="text", bg="bg", **kw):
        return tk.Label(parent, text=text, font=(self.font, size, "bold" if bold else "normal"),
                        fg=C.get(color, color), bg=C.get(bg, bg), **kw)

    def button(self, parent, text, command, primary=False):
        bg, fg = (C["accent"], "white") if primary else (C["soft"], C["accent"])
        return tk.Button(parent, text=text, command=command, relief="flat", bd=0, bg=bg, fg=fg,
                         activebackground=C["accent_dark"] if primary else "#f9d5da", activeforeground=fg,
                         font=(self.font, 10, "bold"), padx=12, pady=5, cursor="hand2")

    def card(self, parent):
        return tk.Frame(parent, bg=C["card"], highlightbackground=C["line"], highlightthickness=1,
                        padx=18, pady=12)

    def draw_gradient(self):
        self.side.delete("gradient")
        height = max(self.side.winfo_height(), 1)
        (r1, g1, b1), (r2, g2, b2) = [self.side.winfo_rgb(c) for c in GRADIENT]
        for y in range(0, height, 2):
            t = y / height
            color = "#%02x%02x%02x" % tuple(int(a + (b - a) * t) >> 8 for a, b in
                                            ((r1, r2), (g1, g2), (b1, b2)))
            self.side.create_rectangle(0, y, 250, y + 2, fill=color, width=0, tags="gradient")
        self.side.tag_lower("gradient")

    def build_nav(self):
        self.side.delete("nav")
        self.nav.clear()
        y = 196
        for i, view in enumerate([None, *self.stores()]):
            if i == 1:
                self.side.create_text(22, y + 18, anchor="w", text="MAGAZINE", fill=C["side_text"],
                                      font=(self.font, 8, "bold"), tags="nav")
                y += 34
            tag = f"nav-{view}"
            bg = self.side.create_rectangle(12, y, 238, y + 52, width=0, fill="", tags=("nav", tag))
            title = self.side.create_text(24, y + 17, anchor="w", fill="white", tags=("nav", tag),
                                          font=(self.font, 11, "bold"))
            detail = self.side.create_text(24, y + 36, anchor="w", tags=("nav", tag), font=(self.font, 9))
            self.side.tag_bind(tag, "<Button-1>", lambda _, v=view: self.show(v))
            self.side.tag_bind(tag, "<Enter>", lambda _: self.side.config(cursor="hand2"))
            self.side.tag_bind(tag, "<Leave>", lambda _: self.side.config(cursor=""))
            self.nav[view] = (bg, title, detail)
            y += 56

    def update_nav(self, now):
        for view, (bg, title, detail) in self.nav.items():
            if view is None:
                late = sum(trip_status(t, self.stops_of(t["trip_id"]), now) == "Întârziată"
                           for t in self.data["trips"])
                name, text = "Depozit", f"comenzi: {len(self.data['trips'])}"
            else:
                waiting = [s for s in self.deliveries(view) if s["status"] != "arrived"]
                late = sum(stop_status(s, now) == "Întârziat" for s in waiting)
                nxt = next((s["eta"] for s in waiting if isinstance(s["eta"], datetime)), None)
                name, text = self.place(view), f"următoarea {nxt:%H:%M}" if nxt else "nimic în așteptare"
            self.side.itemconfig(bg, fill=C["side_active"] if view == self.view else "")
            self.side.itemconfig(title, text=("! " if late else "") + name)
            self.side.itemconfig(detail, text=f"întârziate: {late}" if late else text,
                                 fill=C["side_alert"] if late else C["side_text"])

    def build_clock(self, parent):
        bar = self.card(parent)
        bar.pack(fill="x")
        self.label(bar, "ORA SIMULATĂ", 8, True, color="muted", bg="card").pack(anchor="w")
        self.clock_label = self.label(bar, "", 22, True, bg="card")
        self.clock_label.pack(anchor="w")
        row = tk.Frame(bar, bg=C["card"])
        row.pack(anchor="w", pady=(8, 0))
        self.pause_button = self.button(row, "Pauză", self.toggle_pause, True)
        self.pause_button.config(width=10)
        self.speed = tk.StringVar(value=f"{DEFAULT_TIME_SPEED:g}x")
        speed_box = ttk.Combobox(row, textvariable=self.speed, width=5, state="readonly",
                                 values=[f"{s}x" for s in SPEEDS], font=(self.font, 10))
        speed_box.bind("<<ComboboxSelected>>", lambda _: self.set_speed())
        widgets = [self.pause_button, speed_box,
                   self.button(row, "+15 min", lambda: self.changed(self.clock.advance(minutes=15))),
                   self.button(row, "+1 h", lambda: self.changed(self.clock.advance(minutes=60))),
                   self.button(row, "Setează ora…", self.ask_time),
                   self.button(row, "Ora reală", lambda: self.changed(self.clock.set_time(datetime.now())))]
        for widget in widgets:
            widget.pack(side="left", padx=(0, 6))

    def toggle_pause(self):
        if self.paused_speed is None:
            self.paused_speed = self.clock.speed
            self.clock.set_speed(0)
        else:
            self.clock.set_speed(self.paused_speed)
            self.paused_speed = None
        self.pause_button.config(text="Pornește" if self.paused_speed is not None else "Pauză")

    def set_speed(self):
        speed = float(self.speed.get().rstrip("x"))
        if self.paused_speed is None:
            self.clock.set_speed(speed)
        else:
            self.paused_speed = speed

    def ask_time(self):
        text = simpledialog.askstring("Ora simulată", "Data și ora (AAAA-LL-ZZ HH:MM):",
                                      initialvalue=self.clock.now().strftime(TIME_FORMAT))
        if text:
            try:
                self.changed(self.clock.set_time(datetime.strptime(text.strip(), TIME_FORMAT)))
            except ValueError:
                messagebox.showerror("Oră invalidă", "Folosește formatul AAAA-LL-ZZ HH:MM.")

    def changed(self, _=None):
        self.minute = None

    def tick(self):
        now = self.clock.now()
        self.clock_label.config(text=now.strftime("%d.%m.%Y   %H:%M:%S"))
        if now.replace(second=0, microsecond=0) != self.minute:
            self.minute = now.replace(second=0, microsecond=0)
            self.refresh()
        self.root.after(250, self.tick)


    def build_depot(self, parent):
        frame = tk.Frame(parent, bg=C["bg"])
        self.depot_cards = Cards(frame, self, ("Comenzi", "În drum", "Întârziate", "Finalizate"))
        self.depot_cards.pack(fill="x", pady=(0, 16))
        self.trips = Table(frame, [("Cursă", 90), ("Număr auto", 110), ("Plecare", 120),
                                   ("Traseu", 200), ("Livrate", 80), ("Status", 120)], 4)
        self.trips.pack(fill="x")
        self.trips.tree.bind("<<TreeviewSelect>>", lambda _: self.refresh_stops(self.clock.now()))
        self.stops_title = self.label(frame, "", 12, True)
        self.stops_title.pack(anchor="w", pady=(16, 6))
        self.stops = Table(frame, [("#", 40), ("Magazin", 200), ("ETA", 120), ("Timp rămas", 160),
                                   ("Sosire reală", 120), ("Status", 130)], 5)
        self.stops.pack(fill="both", expand=True)
        return frame

    def refresh_depot(self, now):
        rows = []
        for trip in self.data["trips"]:
            stops = self.stops_of(trip["trip_id"])
            status = trip_status(trip, stops, now)
            route = " → ".join(str(s["location"]).upper() for s in stops)
            done = sum(s["status"] == "arrived" for s in stops)
            rows.append((trip["trip_id"], (trip["trip_id"], trip["plate"], trip["departure_time"],
                                           route, f"{done}/{len(stops)}", status), status))
        self.trips.fill(rows)
        if rows and not self.trips.selected():
            self.trips.tree.selection_set(rows[0][0])
        statuses = [status for _, _, status in rows]
        self.depot_cards.set((len(rows), statuses.count("În drum") + statuses.count("Întârziată"),
                              statuses.count("Întârziată"), statuses.count("Finalizată")))
        self.refresh_stops(now)

    def refresh_stops(self, now):
        trip_id = self.trips.selected()
        self.stops_title.config(text=f"Opririle cursei {trip_id}" if trip_id else "")
        self.stops.fill([(str(s["stop_index"]), (s["stop_index"], self.place(s["location"]), s["eta"],
                                                 countdown(s, now), s["actual_arrival"], stop_status(s, now)),
                          stop_status(s, now)) for s in (self.stops_of(trip_id) if trip_id else [])])


    def build_store(self, parent):
        frame = tk.Frame(parent, bg=C["bg"])
        card = self.card(frame)
        card.pack(fill="x", pady=(0, 16))
        self.label(card, "URMĂTOAREA LIVRARE", 8, True, color="muted", bg="card").pack(anchor="w")
        self.next_label = self.label(card, "", 22, True, bg="card")
        self.next_label.pack(anchor="w")
        self.next_detail = self.label(card, "", color="muted", bg="card")
        self.next_detail.pack(anchor="w")
        self.store_cards = Cards(frame, self, ("În așteptare", "Sosesc curând", "Întârziate", "Primite"))
        self.store_cards.pack(fill="x", pady=(0, 16))
        self.deliveries_table = Table(frame, [("Cursă", 90), ("Număr auto", 110), ("ETA", 120),
                                              ("Timp rămas", 160), ("Sosire reală", 120), ("Status", 130)], 8)
        self.deliveries_table.pack(fill="both", expand=True)
        return frame

    def refresh_store(self, now):
        plates = {t["trip_id"]: t["plate"] for t in self.data["trips"]}
        stops = self.deliveries(self.view)
        statuses = [stop_status(s, now) for s in stops]
        self.store_cards.set((len(stops) - statuses.count("Livrat"), statuses.count("Sosește curând"),
                              statuses.count("Întârziat"), statuses.count("Livrat")))
        nxt = next((s for s in stops if s["status"] != "arrived" and isinstance(s["eta"], datetime)), None)
        self.next_label.config(text=f"{nxt['eta']:%H:%M}  ·  {countdown(nxt, now)}" if nxt
                               else "Nicio livrare în așteptare",
                               fg=STATUS[stop_status(nxt, now)][0] if nxt else C["text"])
        self.next_detail.config(text=f"Cursa {nxt['trip_id']} · mașina {plates[nxt['trip_id']]}" if nxt else "")
        self.deliveries_table.fill([(f"{s['trip_id']}-{s['stop_index']}", (
            s["trip_id"], plates.get(s["trip_id"], "—"), s["eta"], countdown(s, now),
            s["actual_arrival"], status), status) for s, status in zip(stops, statuses)])


    def place(self, code):
        location = self.data["locations"].get(code)
        return location.address if location and location.address else f"Magazin {str(code).upper()}"

    def stores(self):
        origins = {t["origin"] for t in self.data["trips"]}
        return [code for code in sorted(self.data["locations"]) if code not in origins]

    def stops_of(self, trip_id):
        return sorted((s for s in self.data["stops"] if s["trip_id"] == trip_id), key=lambda s: s["stop_index"])

    def deliveries(self, code):
        return sorted((s for s in self.data["stops"] if s["location"] == code),
                      key=lambda s: (not isinstance(s["eta"], datetime), str(s["eta"])))

    def show(self, view):
        self.view = view
        self.depot_view.pack_forget()
        self.store_view.pack_forget()
        (self.depot_view if view is None else self.store_view).pack(fill="both", expand=True)
        self.refresh()

    def refresh(self):
        if not self.data:
            self.title.config(text="Niciun fișier încărcat")
            self.subtitle.config(text="Apasă „Importă Excel…” din stânga.")
            return
        now = self.clock.now()
        self.update_nav(now)
        if self.view is None:
            self.title.config(text="Depozit")
            self.subtitle.config(text="Toate comenzile plecate din depozit")
            self.refresh_depot(now)
        else:
            self.title.config(text=self.place(self.view))
            self.subtitle.config(text="Comenzile care ajung la acest magazin")
            self.refresh_store(now)

    def import_excel(self):
        path = filedialog.askopenfilename(title="Alege fișierul cu comenzi",
                                          filetypes=[("Excel", "*.xlsx"), ("Toate", "*.*")])
        if path:
            self.load(path)

    def reload(self):
        self.load(self.path) if self.path else self.import_excel()

    def load(self, path):
        try:
            data = read_excel(path)
        except PermissionError:
            messagebox.showerror("Fișier blocat", f"{Path(path).name} este deschis în Excel.\n"
                                 "Salvează și închide fișierul în Excel, apoi apasă „Reîncarcă”.")
            return
        except (OSError, ValueError, KeyError, TypeError) as error:
            messagebox.showerror("Import eșuat", f"Nu am putut citi fișierul:\n{error}")
            return
        self.data, self.path = data, Path(path)
        self.side.itemconfig(self.file_text, text=f"{self.path.name} · încărcat la {datetime.now():%H:%M}")
        self.build_nav()
        self.show(self.view if self.view in self.stores() else None)


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
