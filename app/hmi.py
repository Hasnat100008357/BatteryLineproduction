from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from typing import Callable, Dict, Optional

from dotenv import load_dotenv

from prod import Component, PowerBank, ProductionLine, Quality

load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)


COMPONENT_COLORS = {
    "cell": "#e82127",
    "nickel_strip": "#c52a30",
    "bms": "#9f252a",
    "enclosure": "#ed686d",
}
STATES = ("Productive", "Standby", "Scheduled Downtime", "Unscheduled Downtime")
COLORS = {
    "background": "#f4f4f4",
    "surface": "#ffffff",
    "text": "#171a20",
    "muted": "#697078",
    "border": "#e1e3e5",
    "red": "#e82127",
    "red_dark": "#b91d23",
    "green": "#287a51",
    "amber": "#9a6500",
}
STATION_DURATIONS = {
    "make": 0.55,
    "qc": 0.8,
    "bin": 0.4,
    "assembly": 1.0,
    "final_qc": 0.9,
    "packaging": 0.65,
    "ship": 0.4,
}


class ProductionWorker(ProductionLine, threading.Thread):
    """ProductionLine controlled by commands from the UI thread."""

    def __init__(self, events: queue.Queue, commands: queue.Queue, fault: threading.Event) -> None:
        threading.Thread.__init__(self, name="production-worker", daemon=True)
        ProductionLine.__init__(self)
        self.events = events
        self.commands = commands
        self.fault = fault
        self.running = False
        self.manual_downtime = False
        self.auto_downtime_until: Optional[float] = None
        self.stop_requested = False
        self.state = "Standby"
        self.total_rejects = 0
        self.active_station = "Standby"
        self.in_cycle = False

    def command(self, name: str) -> None:
        if name == "start" and not self.fault.is_set():
            self.running = True
        elif name == "stop":
            self.running = False
            if self.in_cycle:
                self.emit("stop_pending")
            else:
                self.emit("stopped")
        elif name == "reset" and not self.fault.is_set():
            self.running = False
            self.emit("notice", message="Alarm reset. Press START when the line is ready.")
        elif name == "downtime":
            self.manual_downtime = not self.manual_downtime
            self.emit("notice", message="Manual scheduled downtime {}.".format(
                "started" if self.manual_downtime else "ended"
            ))
        elif name == "quit":
            self.stop_requested = True

    def emit(self, kind: str, **payload: object) -> None:
        payload["type"] = kind
        self.events.put(payload)

    def _commands(self) -> None:
        while True:
            try:
                command = self.commands.get_nowait()
            except queue.Empty:
                return
            self.command(str(command))

    def _set_state(self, state: str, station: Optional[str] = None) -> None:
        if station is not None:
            self.active_station = station
            self.emit("station", station=station)
        if state != self.state:
            self.state = state
            self.emit("state", state=state, station=self.active_station)

    def _reject(self, item: object, station: str) -> None:
        self.total_rejects += 1
        self.emit(
            "reject",
            item=getattr(item, "serial", "unknown"),
            station=station,
            reason=getattr(item, "defect_reason", "Unspecified defect"),
            when=getattr(item, "defect_time", ""),
            rejects=self.total_rejects,
        )

    def _perform(
        self,
        station: str,
        product: str,
        duration: float,
        operation: Callable[[], object],
    ) -> object:
        self._set_state("Productive", station)
        started = time.monotonic()
        while True:
            self._commands()
            progress = min(1.0, (time.monotonic() - started) / duration)
            self.emit(
                "progress",
                station=station,
                product=product,
                progress=progress,
            )
            if progress >= 1.0:
                break
            time.sleep(min(0.08, duration * (1.0 - progress)))
        result = operation()
        return result

    def _make_bank(self) -> None:
        parts: Dict[str, Component] = {}
        for component_type in self.COMPONENT_TYPES:
            component_name = component_type.replace("_", " ")
            station = "Make: {}".format(component_type)
            while not self.bins[component_type]:
                component = self._perform(
                    station,
                    component_name,
                    STATION_DURATIONS["make"],
                    lambda: self.maker.process(component_type),
                )
                self.emit(
                    "station_result",
                    station=station,
                    product=component.serial,
                    result="COMPONENT CREATED",
                    accepted=True,
                )
                component = self._perform(
                    "QC: {}".format(component_type),
                    component.serial,
                    STATION_DURATIONS["qc"],
                    lambda: self.quality_control.process(component),
                )
                if component.quality is Quality.DEFECTIVE:
                    self.component_rejects += 1
                    self._reject(component, "Component QC")
                    self.emit(
                        "station_result",
                        station="QC: {}".format(component_type),
                        product=component.serial,
                        result="REJECTED - {}".format(component.defect_reason),
                        accepted=False,
                    )
                else:
                    self.bins[component_type].append(component)
                    self.emit(
                        "station_result",
                        station="QC: {}".format(component_type),
                        product=component.serial,
                        result="PASSED COMPONENT QC",
                        accepted=True,
                    )
            part = self._perform(
                "Bin: {}".format(component_type),
                self.bins[component_type][0].serial,
                STATION_DURATIONS["bin"],
                lambda: self.bins[component_type].popleft(),
            )
            parts[component_type] = part
            self.emit(
                "station_result",
                station="Bin: {}".format(component_type),
                product=part.serial,
                result="PICKED FOR ASSEMBLY KIT",
                accepted=True,
            )

        bank = self._perform(
            "Assembly / spot-weld",
            "4-part kit",
            STATION_DURATIONS["assembly"],
            lambda: self.assembly.process(parts),
        )
        if bank.quality is Quality.DEFECTIVE:
            self.power_bank_rejects += 1
            self._reject(bank, "Assembly")
            self.emit(
                "station_result",
                station="Assembly / spot-weld",
                product=bank.serial,
                result="REJECTED - {}".format(bank.defect_reason),
                accepted=False,
            )
        else:
            self.emit(
                "station_result",
                station="Assembly / spot-weld",
                product=bank.serial,
                result="ASSEMBLED",
                accepted=True,
            )
            bank = self._perform(
                "Final QC / load test",
                bank.serial,
                STATION_DURATIONS["final_qc"],
                lambda: self.final_inspection.process(bank),
            )
            if bank.quality is Quality.DEFECTIVE:
                self.power_bank_rejects += 1
                self._reject(bank, "Final QC")
                self.emit(
                    "station_result",
                    station="Final QC / load test",
                    product=bank.serial,
                    result="REJECTED - {}".format(bank.defect_reason),
                    accepted=False,
                )
            else:
                self.emit(
                    "station_result",
                    station="Final QC / load test",
                    product=bank.serial,
                    result="PASSED 2 A LOAD TEST",
                    accepted=True,
                )
                self._perform(
                    "Packaging",
                    bank.serial,
                    STATION_DURATIONS["packaging"],
                    lambda: self.packaging.process(bank),
                )
                self.emit(
                    "station_result",
                    station="Packaging",
                    product=bank.serial,
                    result="PACKAGED",
                    accepted=True,
                )
                self._perform(
                    "Ship",
                    bank.serial,
                    STATION_DURATIONS["ship"],
                    lambda: None,
                )
                self.emit(
                    "station_result",
                    station="Ship",
                    product=bank.serial,
                    result="SHIPPED",
                    accepted=True,
                )
                self.emit("shipped", shipped=len(self.packaging.shipped))
        self.emit(
            "metrics",
            assembled=self.assembly.processed,
            shipped=len(self.packaging.shipped),
            rejects=self.total_rejects,
            station=self.active_station,
        )
        if self.assembly.processed and self.assembly.processed % 5 == 0:
            self.auto_downtime_until = time.monotonic() + 10.0
            self.emit("notice", message="Preventive electrode inspection/calibration scheduled for 10 seconds.")

    def run(self) -> None:
        while not self.stop_requested:
            self._commands()
            if self.fault.is_set():
                self._set_state("Unscheduled Downtime", "Overheat cooldown")
                time.sleep(0.1)
                continue
            if self.manual_downtime:
                self._set_state("Scheduled Downtime", "Manual maintenance pause")
                time.sleep(0.1)
                continue
            if self.auto_downtime_until is not None:
                remaining = self.auto_downtime_until - time.monotonic()
                if remaining > 0:
                    self._set_state("Scheduled Downtime", "Electrode inspection")
                    self.emit("countdown", seconds=max(0, int(remaining + 0.99)))
                    time.sleep(0.2)
                    continue
                self.auto_downtime_until = None
                self.emit("notice", message="Preventive inspection complete. Production may resume.")
            if self.running:
                self.in_cycle = True
                self._make_bank()
                self.in_cycle = False
                time.sleep(0.25)
                if not self.running:
                    self._set_state("Standby", "Standby")
            else:
                self._set_state("Standby", "Standby")
                time.sleep(0.1)
        self.emit("state", state="Standby", station="Stopped")


class ThermalController(threading.Thread):
    def __init__(self, events: queue.Queue, productive: threading.Event, fault: threading.Event) -> None:
        super().__init__(name="thermal-controller", daemon=True)
        self.events = events
        self.productive = productive
        self.fault = fault
        self.cooling_boost = threading.Event()
        self.temperature = 24.0
        self.alarm_recovered = False
        self.stop_requested = False

    def run(self) -> None:
        while not self.stop_requested:
            if self.productive.is_set() and not self.fault.is_set():
                self.temperature += 0.18
            if self.fault.is_set() or self.cooling_boost.is_set():
                self.temperature = max(24.0, self.temperature - 0.65)
            if self.temperature >= 35.0 and not self.fault.is_set():
                self.temperature = 35.0
                self.fault.set()
                self.events.put({"type": "alarm", "message": "OVERHEAT: production halted at 35.0 C. Active cooldown engaged."})
            if self.fault.is_set() and self.temperature < 26.0 and not self.alarm_recovered:
                self.alarm_recovered = True
                self.events.put({"type": "recovered", "message": "Temperature is below 26.0 C. Reset the alarm to resume."})
            if not self.fault.is_set():
                self.alarm_recovered = False
            self.events.put({
                "type": "temperature",
                "temperature": round(self.temperature, 1),
                "cooling": self.fault.is_set() or self.cooling_boost.is_set(),
                "fault": self.fault.is_set(),
            })
            time.sleep(0.5)


class InfluxDBWriter(threading.Thread):
    """Write the latest HMI sample to InfluxDB and report connection status."""

    def __init__(self, samples: queue.Queue, events: queue.Queue) -> None:
        super().__init__(name="influx-writer", daemon=True)
        self.samples = samples
        self.events = events
        self.stop_requested = False

    def run(self) -> None:
        client = None
        last_status = ""

        def report(message: str) -> None:
            nonlocal last_status
            if message != last_status:
                self.events.put({"type": "telemetry_status", "message": message})
                last_status = message

        try:
            from influxdb_client import InfluxDBClient, Point, WritePrecision
            from influxdb_client.client.write_api import SYNCHRONOUS
        except ImportError as exc:
            report("InfluxDB telemetry unavailable: {}".format(exc))
            return

        token = os.environ.get("INFLUXDB_ADMIN_TOKEN")
        if not token:
            report("InfluxDB telemetry disabled: configure INFLUXDB_ADMIN_TOKEN in .env.")
            return

        try:
            org = os.environ.get("INFLUXDB_ORG", "lecture")
            bucket = os.environ.get("INFLUXDB_BUCKET", "factory")
            client = InfluxDBClient(
                url=os.environ.get("INFLUXDB_URL", "http://localhost:8086"),
                token=token,
                org=org,
                timeout=5000,
            )
            write_api = client.write_api(write_options=SYNCHRONOUS)
        except Exception as exc:
            report("InfluxDB connection failed: {}: {}".format(type(exc).__name__, exc))
            if client is not None:
                client.close()
            return

        latest = {
            "temperature": 24.0,
            "temp_limit": 35.0,
            "cooling_output": 0.0,
            "fault": False,
            "parts_total": 0,
            "rejects": 0,
            "state": "Standby",
        }
        next_write = time.monotonic()
        while not self.stop_requested:
            try:
                latest = self.samples.get(timeout=max(0.0, next_write - time.monotonic()))
                while True:
                    latest = self.samples.get_nowait()
            except queue.Empty:
                pass
            if time.monotonic() < next_write:
                continue
            try:
                point = Point("machine").tag("line", "A")
                for field_name in (
                    "temperature",
                    "temp_limit",
                    "cooling_output",
                    "fault",
                    "parts_total",
                    "rejects",
                    "state",
                ):
                    point = point.field(field_name, latest[field_name])
                write_api.write(
                    bucket=bucket,
                    org=org,
                    record=point,
                    write_precision=WritePrecision.S,
                )
                report("InfluxDB telemetry connected; writing Line A samples.")
            except Exception as exc:
                report("InfluxDB write failed: {}: {}".format(type(exc).__name__, exc))
            next_write = time.monotonic() + 1.0
        write_api.close()
        client.close()


class PowerBankHMI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        root.title("Lithium-Ion Power Bank | Production HMI")
        root.geometry("1360x940")
        root.minsize(1040, 740)
        self.events: queue.Queue = queue.Queue()
        self.commands: queue.Queue = queue.Queue()
        self.samples: queue.Queue = queue.Queue(maxsize=4)
        self.fault = threading.Event()
        self.productive = threading.Event()
        self.worker = ProductionWorker(self.events, self.commands, self.fault)
        self.thermal = ThermalController(self.events, self.productive, self.fault)
        self.writer = InfluxDBWriter(self.samples, self.events)
        self.state = "Standby"
        self.station = "Standby"
        self.temperature = 24.0
        self.assembled = 0
        self.shipped = 0
        self.rejects = 0
        self.cooling_manual = False
        self.manual_downtime_ui = False
        self.run_requested = False
        self.stop_pending_ui = False
        self.current_progress = 0.0
        self.current_product = "Waiting for line start"
        self.last_result = "READY"
        self.activity_entries = 0
        self._style()
        self._build()
        self.worker.start()
        self.thermal.start()
        self.writer.start()
        self.root.after(200, self._poll)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _style(self) -> None:
        self.root.configure(bg=COLORS["background"])
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "Treeview",
            background=COLORS["surface"],
            foreground=COLORS["text"],
            fieldbackground=COLORS["surface"],
            rowheight=30,
            borderwidth=0,
            font=("Helvetica", 10),
        )
        style.configure(
            "Treeview.Heading",
            background="#f1f1f1",
            foreground=COLORS["muted"],
            font=("Helvetica", 9, "bold"),
            relief="flat",
            padding=(10, 8),
        )
        style.map(
            "Treeview",
            background=[("selected", "#f9dfe0")],
            foreground=[("selected", COLORS["text"])],
        )
        style.map("Treeview.Heading", background=[("active", "#e8e8e8")])
        style.configure(
            "Line.Horizontal.TProgressbar",
            troughcolor="#ececee",
            background=COLORS["red"],
            bordercolor="#ececee",
            lightcolor=COLORS["red"],
            darkcolor=COLORS["red"],
            thickness=12,
        )

    def _build(self) -> None:
        self.root.configure(bg=COLORS["background"])
        tk.Frame(self.root, bg=COLORS["red"], height=5).pack(fill="x")
        header = tk.Frame(self.root, bg=COLORS["surface"], padx=24, pady=13)
        header.pack(fill="x")
        brand = tk.Frame(header, bg=COLORS["surface"])
        brand.pack(side="left")
        tk.Label(
            brand,
            text="A",
            fg=COLORS["surface"],
            bg=COLORS["red"],
            width=2,
            height=1,
            font=("Helvetica", 15, "bold"),
            padx=5,
            pady=3,
        ).pack(side="left", padx=(0, 12))
        titles = tk.Frame(brand, bg=COLORS["surface"])
        titles.pack(side="left")
        tk.Label(
            titles,
            text="BATTERY LINE",
            fg=COLORS["text"],
            bg=COLORS["surface"],
            font=("Helvetica", 19, "bold"),
        ).pack(anchor="w")
        tk.Label(
            titles,
            text="PRODUCTION CONTROL  /  LINE A",
            fg=COLORS["muted"],
            bg=COLORS["surface"],
            font=("Helvetica", 8, "bold"),
        ).pack(anchor="w", pady=(1, 0))
        self.state_label = tk.Label(
            header,
            text="STANDBY",
            fg=COLORS["muted"],
            bg="#f1f1f1",
            padx=13,
            pady=8,
            font=("Helvetica", 9, "bold"),
        )
        self.state_label.pack(side="right")

        self.alarm_banner = tk.Label(
            self.root,
            text="",
            fg="white",
            bg=COLORS["red_dark"],
            font=("Helvetica", 11, "bold"),
            pady=9,
        )
        self.alarm_banner.pack(fill="x", padx=22, pady=(10, 0))
        self.alarm_banner.pack_forget()

        controls = tk.Frame(
            self.root,
            bg=COLORS["surface"],
            padx=14,
            pady=11,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        controls.pack(fill="x", padx=22, pady=(14, 8))
        tk.Label(
            controls,
            text="LINE CONTROLS",
            fg=COLORS["muted"],
            bg=COLORS["surface"],
            font=("Helvetica", 8, "bold"),
        ).pack(side="left", padx=(2, 12))
        self.start_button = self._button(controls, "START LINE", COLORS["red"], self._start_line, width=15)
        self.stop_button = self._button(controls, "STOP AFTER UNIT", COLORS["text"], self._stop_line, width=17)
        self.reset_button = self._button(controls, "RESET ALARM", "#6b7076", self._reset_alarm, width=14)
        self.cool_button = self._button(controls, "COOLING BOOST  OFF", "#f4f4f4", self._toggle_cooling, foreground=COLORS["text"], outline=True)
        self.downtime_button = self._button(controls, "SCHEDULE DOWNTIME", "#f4f4f4", self._toggle_downtime, foreground=COLORS["text"], outline=True)

        metrics = tk.Frame(self.root, bg=COLORS["background"], padx=22, pady=5)
        metrics.pack(fill="x")
        self.metric_labels: Dict[str, tk.Label] = {}
        metric_specs = (
            ("SHIPPED", "shipped", COLORS["red"]),
            ("ASSEMBLED", "assembled", COLORS["text"]),
            ("TOTAL REJECTS", "rejects", COLORS["red"]),
            ("YIELD", "yield", COLORS["green"]),
            ("SPOT-WELDER", "temperature", COLORS["red"]),
        )
        for label, key, accent in metric_specs:
            panel = tk.Frame(
                metrics,
                bg=COLORS["surface"],
                padx=13,
                pady=9,
                highlightthickness=1,
                highlightbackground=COLORS["border"],
            )
            panel.pack(side="left", fill="x", expand=True, padx=(0, 7))
            tk.Frame(panel, bg=accent, height=3).pack(fill="x", pady=(0, 8))
            tk.Label(panel, text=label, fg=COLORS["muted"], bg=COLORS["surface"], font=("Helvetica", 8, "bold")).pack(anchor="w")
            value = tk.Label(panel, text="0", fg=COLORS["text"], bg=COLORS["surface"], font=("Helvetica", 19, "bold"))
            value.pack(anchor="w", pady=(2, 0))
            self.metric_labels[key] = value

        body = tk.Frame(self.root, bg=COLORS["background"], padx=22, pady=8)
        body.pack(fill="both", expand=True)
        pipeline_frame = tk.Frame(
            body,
            bg=COLORS["surface"],
            padx=13,
            pady=10,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        pipeline_frame.pack(fill="both", expand=True)
        pipeline_heading = tk.Frame(pipeline_frame, bg=COLORS["surface"])
        pipeline_heading.pack(fill="x", padx=3, pady=(0, 6))
        tk.Label(
            pipeline_heading,
            text="LIVE PRODUCTION FLOW",
            fg=COLORS["text"],
            bg=COLORS["surface"],
            font=("Helvetica", 10, "bold"),
        ).pack(side="left")
        self.station_label = tk.Label(
            pipeline_heading,
            text="STATION  /  STANDBY",
            fg=COLORS["red"],
            bg=COLORS["surface"],
            font=("Helvetica", 8, "bold"),
        )
        self.station_label.pack(side="right")
        self.operation_label = tk.Label(
            pipeline_frame,
            text="Waiting for line start",
            fg=COLORS["muted"],
            bg=COLORS["surface"],
            font=("Helvetica", 9, "bold"),
        )
        self.operation_label.pack(anchor="w", padx=4, pady=(0, 3))
        progress_row = tk.Frame(pipeline_frame, bg=COLORS["surface"])
        progress_row.pack(fill="x", padx=4, pady=(0, 5))
        self.progress = ttk.Progressbar(
            progress_row,
            style="Line.Horizontal.TProgressbar",
            maximum=100,
            mode="determinate",
        )
        self.progress.pack(side="left", fill="x", expand=True)
        self.progress_label = tk.Label(
            progress_row,
            text="0%",
            width=5,
            fg=COLORS["red_dark"],
            bg=COLORS["surface"],
            font=("Helvetica", 8, "bold"),
        )
        self.progress_label.pack(side="right", padx=(9, 0))
        self.canvas = tk.Canvas(pipeline_frame, height=205, bg=COLORS["surface"], highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _event: self._draw_pipeline())

        activity_frame = tk.Frame(
            body,
            bg=COLORS["surface"],
            padx=13,
            pady=9,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        activity_frame.pack(fill="both", expand=True, pady=(9, 0))
        tk.Label(
            activity_frame,
            text="LIVE STATION ACTIVITY",
            fg=COLORS["text"],
            bg=COLORS["surface"],
            font=("Helvetica", 10, "bold"),
        ).pack(anchor="w", padx=3, pady=(0, 6))
        self.activity = ttk.Treeview(
            activity_frame,
            columns=("time", "station", "item", "result"),
            show="headings",
            height=5,
        )
        for col, title, width in (
            ("time", "TIME", 82),
            ("station", "STATION", 215),
            ("item", "ITEM / KIT", 185),
            ("result", "OPERATION RESULT", 560),
        ):
            self.activity.heading(col, text=title)
            self.activity.column(col, width=width, anchor="w", stretch=col == "result")
        self.activity.tag_configure("accepted", foreground=COLORS["green"])
        self.activity.tag_configure("rejected", foreground=COLORS["red_dark"])
        self.activity.pack(fill="both", expand=True)

        log_frame = tk.Frame(
            body,
            bg=COLORS["surface"],
            padx=13,
            pady=9,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        log_frame.pack(fill="both", expand=True, pady=(9, 0))
        tk.Label(log_frame, text="REJECTION LOG", fg=COLORS["text"], bg=COLORS["surface"], font=("Helvetica", 10, "bold")).pack(anchor="w", padx=3, pady=(0, 6))
        self.log = ttk.Treeview(log_frame, columns=("item", "station", "reason"), show="headings", height=5)
        for col, title, width in (("item", "ITEM", 150), ("station", "STATION", 170), ("reason", "DEFECT REASON", 600)):
            self.log.heading(col, text=title)
            self.log.column(col, width=width, anchor="w")
        self.log.tag_configure("reject", foreground=COLORS["red_dark"])
        self.log.pack(fill="both", expand=True)
        self.status = tk.Label(
            self.root,
            text="READY  /  InfluxDB writes are best-effort",
            fg=COLORS["muted"],
            bg=COLORS["surface"],
            anchor="w",
            padx=23,
            pady=9,
            font=("Helvetica", 9),
        )
        self.status.pack(fill="x")
        self._sync_controls()
        self._draw_pipeline()

    @staticmethod
    def _button(
        parent: tk.Widget,
        text: str,
        color: str,
        command: object,
        foreground: str = "white",
        outline: bool = False,
        width: int = 0,
    ) -> tk.Button:
        button = tk.Button(
            parent,
            text=text,
            command=command,
            bg=color,
            fg=foreground,
            activebackground="#f9dfe0" if outline else COLORS["red_dark"] if color == COLORS["red"] else color,
            activeforeground=foreground,
            relief="solid" if outline else "flat",
            bd=1 if outline else 0,
            highlightthickness=0,
            padx=12,
            pady=10,
            width=width,
            font=("Helvetica", 9, "bold"),
            cursor="hand2",
        )
        hover_color = "#f9dfe0" if outline else COLORS["red_dark"] if color == COLORS["red"] else "#343941"
        button.bind("<Enter>", lambda _event: button.configure(bg=hover_color) if button["state"] == "normal" else None)
        button.bind("<Leave>", lambda _event: button.configure(bg=color) if button["state"] == "normal" else None)
        button.pack(side="left", padx=4)
        return button

    def _draw_pipeline(self) -> None:
        canvas = self.canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 850)
        labels = ("MAKE", "QC", "BIN", "ASSEMBLY", "FINAL QC", "PACK", "SHIP")
        margin = 118
        cell_width = (width - margin - 18) / len(labels)
        lane_y = [30, 66, 102, 138]
        active_node = None
        for index, (component, color) in enumerate(COMPONENT_COLORS.items()):
            y = lane_y[index]
            canvas.create_text(12, y + 13, text=component.replace("_", " ").upper(), fill=COLORS["text"], anchor="w", font=("Helvetica", 8, "bold"))
            for step in range(3):
                x = margin + step * cell_width
                stage = ("MAKE", "QC", "BIN")[step]
                station_component = self.station.partition(":")[2].strip().lower()
                active = self.station.upper().startswith(stage) and station_component == component
                self._pipeline_box(x, y, cell_width - 8, 26, stage, color, active)
                if active:
                    active_node = (x, y, cell_width - 8, 26)
                if step < 2:
                    canvas.create_line(x + cell_width - 8, y + 13, x + cell_width, y + 13, fill="#c6c9cc", arrow="last")
        converge_y = 170
        bin_center = margin + 2 * cell_width + (cell_width - 8) / 2
        assembly_x = margin + 3 * cell_width
        for index in range(4):
            canvas.create_line(bin_center, lane_y[index] + 26, assembly_x, converge_y, fill="#c6c9cc", arrow="last")
        x_positions = [margin + (i + 3) * cell_width for i in range(4)]
        colors = (COLORS["red"], COLORS["red"], COLORS["red"], COLORS["red"])
        for i, label in enumerate(labels[3:]):
            x = x_positions[i]
            active = (label == "ASSEMBLY" and "Assembly" in self.station) or (label == "FINAL QC" and "Final QC" in self.station) or (label == "PACK" and self.station == "Packaging") or (label == "SHIP" and self.station == "Ship")
            self._pipeline_box(x, converge_y, cell_width - 8, 30, label, colors[i], active)
            if active:
                active_node = (x, converge_y, cell_width - 8, 30)
            if i < 3:
                canvas.create_line(x + cell_width - 8, converge_y + 15, x + cell_width, converge_y + 15, fill="#c6c9cc", arrow="last")
        if active_node is not None and self.state == "Productive":
            x, y, node_width, node_height = active_node
            token_x = x + 7 + max(0.0, min(self.current_progress, 1.0)) * (node_width - 14)
            center_y = y + node_height / 2
            canvas.create_oval(
                token_x - 6,
                center_y - 6,
                token_x + 6,
                center_y + 6,
                fill=COLORS["red_dark"],
                outline=COLORS["surface"],
                width=2,
            )

    def _pipeline_box(self, x: float, y: float, width: float, height: float, label: str, color: str, active: bool) -> None:
        fill = color if active else COLORS["surface"]
        text = COLORS["surface"] if active else COLORS["muted"]
        outline = color if active else COLORS["border"]
        self.canvas.create_rectangle(x, y, x + width, y + height, fill=fill, outline=outline, width=2 if active else 1)
        self.canvas.create_text(x + width / 2, y + height / 2, text=label, fill=text, font=("Helvetica", 8, "bold"))

    def _sync_controls(self) -> None:
        can_start = not self.run_requested and not self.stop_pending_ui and not self.fault.is_set()
        can_stop = self.run_requested and not self.stop_pending_ui
        can_reset = self.fault.is_set() and self.temperature < 26.0
        self.start_button.configure(
            state="normal" if can_start else "disabled",
            bg=COLORS["red"] if can_start else "#efb8ba",
            fg="white",
        )
        self.stop_button.configure(
            text="STOPPING AFTER UNIT" if self.stop_pending_ui else "STOP AFTER UNIT",
            state="normal" if can_stop else "disabled",
            bg=COLORS["text"] if can_stop else "#d8d9db",
            fg="white" if can_stop else "#7b8086",
        )
        self.reset_button.configure(
            state="normal" if can_reset else "disabled",
            bg="#6b7076" if can_reset else "#d8d9db",
            fg="white" if can_reset else "#7b8086",
        )

    def _start_line(self) -> None:
        if self.fault.is_set():
            return
        self.run_requested = True
        self.stop_pending_ui = False
        self.commands.put("start")
        self.status.configure(text="START REQUESTED  /  Line is beginning its station sequence.")
        self._sync_controls()

    def _stop_line(self) -> None:
        if not self.run_requested or self.stop_pending_ui:
            return
        self.stop_pending_ui = True
        self.commands.put("stop")
        self.status.configure(text="STOP REQUESTED  /  Completing the current unit before stopping safely.")
        self._sync_controls()

    def _record_activity(self, station: str, product: str, result: str, accepted: bool) -> None:
        tag = "accepted" if accepted else "rejected"
        self.activity.insert(
            "",
            "end",
            values=(datetime.now().strftime("%H:%M:%S"), station, product, result),
            tags=(tag,),
        )
        entries = self.activity.get_children()
        if len(entries) > 40:
            self.activity.delete(entries[0])
        self.activity.yview_moveto(1.0)
        self.activity_entries += 1
        self.last_result = result

    def _toggle_cooling(self) -> None:
        self.cooling_manual = not self.cooling_manual
        if self.cooling_manual:
            self.thermal.cooling_boost.set()
        else:
            self.thermal.cooling_boost.clear()
        self.cool_button.configure(
            text="COOLING BOOST  {}".format("ON" if self.cooling_manual else "OFF"),
            bg="#f9dfe0" if self.cooling_manual else "#f4f4f4",
            fg=COLORS["red_dark"] if self.cooling_manual else COLORS["text"],
        )

    def _toggle_downtime(self) -> None:
        self.manual_downtime_ui = not self.manual_downtime_ui
        self.commands.put("downtime")
        self.downtime_button.configure(
            text="END SCHEDULED DOWNTIME" if self.manual_downtime_ui else "SCHEDULE DOWNTIME",
            bg="#f9dfe0" if self.manual_downtime_ui else "#f4f4f4",
            fg=COLORS["red_dark"] if self.manual_downtime_ui else COLORS["text"],
        )

    def _reset_alarm(self) -> None:
        if self.thermal.temperature < 26.0:
            self.fault.clear()
            self.thermal.alarm_recovered = False
            self.alarm_banner.pack_forget()
            self.commands.put("reset")
        else:
            self.status.configure(text="Reset blocked: cool the welder below 26.0 C first.")

    def _publish_sample(self, cooling: bool, fault: bool) -> None:
        sample = {
            "temperature": float(self.temperature),
            "temp_limit": 35.0,
            "cooling_output": 1.0 if cooling else 0.0,
            "fault": fault,
            "parts_total": self.assembled,
            "rejects": self.rejects,
            "state": self.state,
        }
        try:
            self.samples.put_nowait(sample)
        except queue.Full:
            try:
                self.samples.get_nowait()
                self.samples.put_nowait(sample)
            except queue.Empty:
                pass

    def _poll(self) -> None:
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            kind = event.get("type")
            if kind == "state":
                self.state = str(event["state"])
                self.station = str(event.get("station", self.station))
                self.state_label.configure(text=self.state.upper())
                state_color = {
                    "Productive": COLORS["green"],
                    "Standby": COLORS["muted"],
                    "Scheduled Downtime": COLORS["amber"],
                    "Unscheduled Downtime": COLORS["red"],
                }.get(self.state, COLORS["muted"])
                self.state_label.configure(fg=state_color, bg="#f1f1f1")
                self.station_label.configure(text="STATION  /  {}".format(self.station.upper()))
                self.productive.set() if self.state == "Productive" else self.productive.clear()
                if self.state == "Productive":
                    self.run_requested = True
                elif self.state == "Standby":
                    self.run_requested = False
                    self.stop_pending_ui = False
                    self.current_progress = 0.0
                    self.progress.configure(value=0)
                    self.progress_label.configure(text="0%")
                    self.operation_label.configure(text="Line stopped - ready for next start")
                self._draw_pipeline()
            elif kind == "station":
                self.station = str(event["station"])
                self.station_label.configure(text="STATION  /  {}".format(self.station.upper()))
                self.current_progress = 0.0
                self.progress.configure(value=0)
                self.progress_label.configure(text="0%")
                if self.state == "Productive":
                    self.operation_label.configure(
                        text="{}  /  {}".format(self.station.upper(), self.current_product.upper())
                    )
                self._draw_pipeline()
            elif kind == "progress":
                self.station = str(event["station"])
                self.current_product = str(event["product"])
                self.current_progress = float(event["progress"])
                self.station_label.configure(text="STATION  /  {}".format(self.station.upper()))
                self.operation_label.configure(
                    text="{}  /  {}".format(self.station.upper(), self.current_product.upper())
                )
                percent = int(self.current_progress * 100)
                self.progress.configure(value=percent)
                self.progress_label.configure(text="{}%".format(percent))
                self._draw_pipeline()
            elif kind == "station_result":
                station = str(event["station"])
                product = str(event["product"])
                result = str(event["result"])
                self._record_activity(station, product, result, bool(event["accepted"]))
                self.operation_label.configure(text="{}  /  {}".format(station.upper(), result))
                self.progress.configure(value=100)
                self.progress_label.configure(text="100%")
            elif kind == "stop_pending":
                self.stop_pending_ui = True
                self.status.configure(text="STOP REQUESTED  /  Completing the current unit before stopping safely.")
            elif kind == "stopped":
                self.run_requested = False
                self.stop_pending_ui = False
                self.station = "Standby"
                self.current_progress = 0.0
                self.progress.configure(value=0)
                self.progress_label.configure(text="0%")
                self.station_label.configure(text="STATION  /  STANDBY")
                self.operation_label.configure(text="Line stopped - ready for next start")
                self._draw_pipeline()
            elif kind == "temperature":
                self.temperature = float(event["temperature"])
                self.metric_labels["temperature"].configure(
                    text="{:.1f} C".format(self.temperature),
                    fg=COLORS["red"] if self.temperature >= 35.0 else COLORS["text"],
                )
                self._publish_sample(bool(event["cooling"]), bool(event["fault"]))
                self._sync_controls()
            elif kind == "metrics":
                self.assembled = int(event["assembled"])
                self.shipped = int(event["shipped"])
                self.rejects = int(event["rejects"])
                self.metric_labels["assembled"].configure(text=str(self.assembled))
                self.metric_labels["shipped"].configure(text=str(self.shipped))
                self.metric_labels["rejects"].configure(text=str(self.rejects))
                accepted = self.shipped
                denominator = accepted + self.rejects
                self.metric_labels["yield"].configure(text="{:.1f}%".format(100.0 * accepted / denominator if denominator else 0.0))
            elif kind == "reject":
                self.log.insert("", "end", values=(event["item"], event["station"], event["reason"]), tags=("reject",))
                self.log.yview_moveto(1.0)
                self.rejects = int(event["rejects"])
                self.metric_labels["rejects"].configure(text=str(self.rejects))
            elif kind == "alarm":
                self.alarm_banner.configure(text=str(event["message"]))
                self.alarm_banner.pack(fill="x", padx=18)
                self.state_label.configure(text="OVERHEAT", fg=COLORS["red"], bg="#f9dfe0")
                self.status.configure(text="FAULT: active cooling running; production is interlocked.")
                self._sync_controls()
            elif kind in ("notice", "recovered"):
                message = str(event.get("message", ""))
                self.status.configure(text=message)
                if kind == "recovered":
                    self.alarm_banner.configure(text=message, bg=COLORS["amber"])
            elif kind == "countdown":
                self.status.configure(text="Scheduled preventive downtime: {} seconds remaining".format(event["seconds"]))
            elif kind == "shipped":
                self.shipped = int(event["shipped"])
                self.metric_labels["shipped"].configure(text=str(self.shipped))
            elif kind == "telemetry_status":
                message = str(event["message"])
                self.status.configure(
                    text=message,
                    fg=COLORS["green"] if message.startswith("InfluxDB telemetry connected") else COLORS["red"],
                )
        self._sync_controls()
        self.root.after(200, self._poll)

    def close(self) -> None:
        self.commands.put("quit")
        self.thermal.stop_requested = True
        self.writer.stop_requested = True
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    PowerBankHMI(root)
    root.mainloop()


if __name__ == "__main__":
    main()