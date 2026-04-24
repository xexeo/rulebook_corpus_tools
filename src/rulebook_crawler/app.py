from __future__ import annotations

import queue
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path

from .config import load_config, AppConfig
from .core import CrawlController
from .logging_setup import configure_logging
from .models import RuleTask, Stats
from .reporter import export_reports


MAX_LOG_LINES_PER_TICK = 80
MAX_TABLE_UPDATES_PER_TICK = 80


class RulebookCrawlerGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("1jour-1jeu Rulebook Crawler")
        self.root.geometry("1250x780")

        self.config_path = tk.StringVar(value="config.example.yaml")
        self.output_dir = tk.StringVar(value="./rulebooks")
        self.concurrency = tk.IntVar(value=10)

        self.controller: CrawlController | None = None
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.stats_queue: queue.Queue[Stats] = queue.Queue()
        self.task_queue: queue.Queue[tuple[RuleTask, str]] = queue.Queue()

        self.ui_log_path: Path | None = None

        self._build_ui()
        self.root.after(100, self._drain_queues)

    def _build_ui(self) -> None:
        top = ttk.Frame(self.root, padding=10)
        top.pack(fill=tk.X)

        ttk.Label(top, text="Config:").grid(row=0, column=0, sticky=tk.W)
        ttk.Entry(top, textvariable=self.config_path, width=72).grid(row=0, column=1, sticky=tk.EW, padx=5)
        ttk.Button(top, text="Choose...", command=self.choose_config).grid(row=0, column=2, padx=4)
        ttk.Button(top, text="Load", command=self.load_config).grid(row=0, column=3, padx=4)

        ttk.Label(top, text="Output:").grid(row=1, column=0, sticky=tk.W)
        ttk.Entry(top, textvariable=self.output_dir, width=72).grid(row=1, column=1, sticky=tk.EW, padx=5)
        ttk.Button(top, text="Choose...", command=self.choose_output).grid(row=1, column=2, padx=4)
        ttk.Button(top, text="Open", command=self.open_output).grid(row=1, column=3, padx=4)

        ttk.Label(top, text="Parallel downloads:").grid(row=2, column=0, sticky=tk.W)
        spin = ttk.Spinbox(top, from_=1, to=64, textvariable=self.concurrency, width=8, command=self.change_concurrency)
        spin.grid(row=2, column=1, sticky=tk.W, padx=5)
        spin.bind("<KeyRelease>", lambda _e: self.change_concurrency())

        buttons = ttk.Frame(top)
        buttons.grid(row=3, column=0, columnspan=4, sticky=tk.W, pady=(8, 0))

        ttk.Button(buttons, text="Start", command=self.start).pack(side=tk.LEFT, padx=3)
        ttk.Button(buttons, text="Retry Failed", command=self.retry_failed).pack(side=tk.LEFT, padx=3)
        ttk.Button(buttons, text="Pause", command=self.pause).pack(side=tk.LEFT, padx=3)
        ttk.Button(buttons, text="Resume", command=self.resume).pack(side=tk.LEFT, padx=3)
        ttk.Button(buttons, text="Stop", command=self.stop).pack(side=tk.LEFT, padx=3)
        ttk.Button(buttons, text="Export Reports", command=self.export_reports).pack(side=tk.LEFT, padx=3)

        top.columnconfigure(1, weight=1)

        stats = ttk.LabelFrame(self.root, text="Status", padding=10)
        stats.pack(fill=tk.X, padx=10, pady=5)

        self.stat_vars = {
            "current_page": tk.IntVar(value=0),
            "total_pages": tk.IntVar(value=0),
            "identified": tk.IntVar(value=0),
            "queued": tk.IntVar(value=0),
            "downloaded": tk.IntVar(value=0),
            "failed": tk.IntVar(value=0),
            "skipped": tk.IntVar(value=0),
            "duplicate": tk.IntVar(value=0),
            "active_downloads": tk.IntVar(value=0),
        }

        labels = [
            ("Page", "current_page"),
            ("Total", "total_pages"),
            ("Identified", "identified"),
            ("Queued", "queued"),
            ("Downloaded", "downloaded"),
            ("Failed", "failed"),
            ("Skipped", "skipped"),
            ("Duplicate", "duplicate"),
            ("Active", "active_downloads"),
        ]

        for i, (label, key) in enumerate(labels):
            ttk.Label(stats, text=f"{label}:").grid(row=0, column=i * 2, sticky=tk.W)
            ttk.Label(stats, textvariable=self.stat_vars[key], width=8).grid(
                row=0, column=i * 2 + 1, sticky=tk.W, padx=(2, 10)
            )

        self.page_progress = ttk.Progressbar(stats, maximum=1, mode="determinate")
        self.page_progress.grid(row=1, column=0, columnspan=18, sticky=tk.EW, pady=(8, 0))
        stats.columnconfigure(17, weight=1)

        panes = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        panes.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        table_frame = ttk.LabelFrame(panes, text="Download Queue and Status", padding=5)
        panes.add(table_frame, weight=2)

        columns = ("page", "language", "status", "title", "filename")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=12)

        for col in columns:
            self.tree.heading(col, text=col.title())

        self.tree.column("page", width=70, anchor=tk.E, stretch=False)
        self.tree.column("language", width=120, stretch=False)
        self.tree.column("status", width=120, stretch=False)
        self.tree.column("title", width=520, stretch=True)
        self.tree.column("filename", width=620, stretch=True)

        table_y = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.tree.yview)
        table_x = ttk.Scrollbar(table_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=table_y.set, xscrollcommand=table_x.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        table_y.grid(row=0, column=1, sticky="ns")
        table_x.grid(row=1, column=0, sticky="ew")

        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        log_frame = ttk.LabelFrame(panes, text="Log", padding=5)
        panes.add(log_frame, weight=1)

        self.log_text = tk.Text(log_frame, wrap=tk.WORD, height=12)
        log_scroll = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        log_scroll.grid(row=0, column=1, sticky="ns")

        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)

    def choose_config(self) -> None:
        selected = filedialog.askopenfilename(filetypes=[("YAML files", "*.yaml *.yml"), ("All files", "*.*")])
        if selected:
            self.config_path.set(selected)

    def choose_output(self) -> None:
        selected = filedialog.askdirectory()
        if selected:
            self.output_dir.set(selected)
            self._setup_ui_log_file()

    def open_output(self) -> None:
        import os
        import subprocess

        path = Path(self.output_dir.get())
        path.mkdir(parents=True, exist_ok=True)

        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def _setup_ui_log_file(self) -> None:
        log_dir = Path(self.output_dir.get()) / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.ui_log_path = log_dir / "gui.log"

    def load_config(self) -> AppConfig:
        cfg = load_config(self.config_path.get())
        cfg.output_dir = self.output_dir.get()
        cfg.download.initial_concurrency = int(self.concurrency.get())

        cfg.prepare_directories()
        self.output_dir.set(cfg.output_dir)
        self.concurrency.set(cfg.download.initial_concurrency)
        self._setup_ui_log_file()
        self._log(f"Loaded configuration from {self.config_path.get()}.")
        return cfg

    def _new_controller(self) -> CrawlController:
        cfg = self.load_config()
        logger = configure_logging(cfg.logs_path, cfg.logging.level)
        return CrawlController(
            cfg,
            log_callback=lambda msg: self.log_queue.put(msg),
            stats_callback=lambda stats: self.stats_queue.put(stats),
            task_callback=lambda task, status: self.task_queue.put((task, status)),
            logger=logger,
        )

    def start(self) -> None:
        if self.controller is not None:
            messagebox.showinfo("Already running", "The crawler is already running.")
            return

        self.controller = self._new_controller()
        self.controller.start(retry_failed_only=False)
        self._log("Started crawler.")

    def retry_failed(self) -> None:
        if self.controller is not None:
            messagebox.showinfo("Already running", "The crawler is already running.")
            return

        self.controller = self._new_controller()
        self.controller.start(retry_failed_only=True)
        self._log("Started retry of failed downloads.")

    def pause(self) -> None:
        if self.controller:
            self.controller.pause()

    def resume(self) -> None:
        if self.controller:
            self.controller.resume()

    def stop(self) -> None:
        if self.controller:
            self.controller.stop()
            self.controller = None
            self._log("Stopped.")

    def change_concurrency(self) -> None:
        if self.controller:
            try:
                self.controller.set_concurrency(int(self.concurrency.get()))
            except ValueError:
                pass

    def export_reports(self) -> None:
        try:
            cfg = self.load_config()
            from .database import RuleDatabase

            db = RuleDatabase(cfg.db_path)
            export_reports(db, cfg.reports_path, cfg.reports.formats)
            db.close()
            self._log(f"Reports exported to {cfg.reports_path}.")
        except Exception as exc:
            messagebox.showerror("Report error", str(exc))

    def _drain_queues(self) -> None:
        processed_logs = 0
        while processed_logs < MAX_LOG_LINES_PER_TICK:
            try:
                msg = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self._log(msg)
            processed_logs += 1

        # Stats are collapsible. Only the most recent one matters visually.
        latest_stats = None
        while True:
            try:
                latest_stats = self.stats_queue.get_nowait()
            except queue.Empty:
                break
        if latest_stats is not None:
            self._set_stats(latest_stats)

        processed_tasks = 0
        while processed_tasks < MAX_TABLE_UPDATES_PER_TICK:
            try:
                task, status = self.task_queue.get_nowait()
            except queue.Empty:
                break
            self._update_task_table(task, status)
            processed_tasks += 1

        self.root.after(100, self._drain_queues)

    def _set_stats(self, stats: Stats) -> None:
        for key, var in self.stat_vars.items():
            var.set(getattr(stats, key))

        total = max(1, stats.total_pages)
        self.page_progress.configure(maximum=total)
        self.page_progress["value"] = stats.current_page

    def _update_task_table(self, task: RuleTask, status: str) -> None:
        iid = task.selected_url
        values = (task.page, task.selected_language, status, task.title, task.filename)
        if self.tree.exists(iid):
            self.tree.item(iid, values=values)
        else:
            self.tree.insert("", tk.END, iid=iid, values=values)

    def _log(self, message: str) -> None:
        timestamp = time.strftime("%H:%M:%S")
        line = f"[{timestamp}] {message}"

        self.log_text.insert(tk.END, line + "\n")
        self.log_text.see(tk.END)

        try:
            if self.ui_log_path is None:
                self._setup_ui_log_file()
            assert self.ui_log_path is not None
            with self.ui_log_path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def on_close(self) -> None:
        if self.controller:
            self.controller.stop()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    app = RulebookCrawlerGUI(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
