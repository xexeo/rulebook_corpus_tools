from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .bgg_enricher import load_config, enrich_bgg


MAX_LOG_LINES_PER_TICK = 80
MAX_TABLE_UPDATES_PER_TICK = 80


class BggEnricherGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("BGG Enricher for Rulebook Corpus")
        self.root.geometry("1200x760")

        self.config_path = tk.StringVar(value="config.corpus.example.yaml")
        self.corpus_dir = tk.StringVar(value="./corpus")
        self.rulebooks_dir = tk.StringVar(value="./rulebooks")
        self.force_refresh = tk.BooleanVar(value=False)

        self.running = False
        self.worker: threading.Thread | None = None

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.progress_queue: queue.Queue[tuple[int, int, str, str]] = queue.Queue()
        self.gui_log_path: Path | None = None

        self._build_ui()
        self.root.after(100, self._drain_queues)

    def _build_ui(self) -> None:
        top = ttk.Frame(self.root, padding=10)
        top.pack(fill=tk.X)

        ttk.Label(top, text="Config:").grid(row=0, column=0, sticky=tk.W)
        ttk.Entry(top, textvariable=self.config_path, width=80).grid(row=0, column=1, sticky=tk.EW, padx=5)
        ttk.Button(top, text="Choose...", command=self.choose_config).grid(row=0, column=2, padx=4)

        ttk.Label(top, text="Corpus dir:").grid(row=1, column=0, sticky=tk.W)
        ttk.Entry(top, textvariable=self.corpus_dir, width=80).grid(row=1, column=1, sticky=tk.EW, padx=5)
        ttk.Button(top, text="Choose...", command=self.choose_corpus).grid(row=1, column=2, padx=4)

        ttk.Label(top, text="Rulebooks dir:").grid(row=2, column=0, sticky=tk.W)
        ttk.Entry(top, textvariable=self.rulebooks_dir, width=80).grid(row=2, column=1, sticky=tk.EW, padx=5)
        ttk.Button(top, text="Choose...", command=self.choose_rulebooks).grid(row=2, column=2, padx=4)

        ttk.Checkbutton(top, text="Force refresh BGG cache", variable=self.force_refresh).grid(row=3, column=1, sticky=tk.W, padx=5)

        buttons = ttk.Frame(top)
        buttons.grid(row=4, column=0, columnspan=3, sticky=tk.W, pady=(8, 0))
        ttk.Button(buttons, text="Start BGG Enrichment", command=self.start).pack(side=tk.LEFT, padx=3)
        ttk.Button(buttons, text="Open Corpus", command=self.open_corpus).pack(side=tk.LEFT, padx=3)

        top.columnconfigure(1, weight=1)

        status = ttk.LabelFrame(self.root, text="Status", padding=10)
        status.pack(fill=tk.X, padx=10, pady=5)

        self.current_var = tk.IntVar(value=0)
        self.total_var = tk.IntVar(value=0)
        self.title_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="idle")

        ttk.Label(status, text="Current:").grid(row=0, column=0, sticky=tk.W)
        ttk.Label(status, textvariable=self.current_var, width=8).grid(row=0, column=1, sticky=tk.W)
        ttk.Label(status, text="Total:").grid(row=0, column=2, sticky=tk.W)
        ttk.Label(status, textvariable=self.total_var, width=8).grid(row=0, column=3, sticky=tk.W)
        ttk.Label(status, text="Status:").grid(row=0, column=4, sticky=tk.W)
        ttk.Label(status, textvariable=self.status_var, width=24).grid(row=0, column=5, sticky=tk.W)
        ttk.Label(status, text="Title:").grid(row=1, column=0, sticky=tk.W)
        ttk.Label(status, textvariable=self.title_var).grid(row=1, column=1, columnspan=5, sticky=tk.W)

        self.progress = ttk.Progressbar(status, maximum=1, mode="determinate")
        self.progress.grid(row=2, column=0, columnspan=6, sticky=tk.EW, pady=(8, 0))
        status.columnconfigure(5, weight=1)

        panes = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        panes.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        table_frame = ttk.LabelFrame(panes, text="BGG Matching Progress", padding=5)
        panes.add(table_frame, weight=2)

        columns = ("index", "total", "status", "title")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings")
        for col in columns:
            self.tree.heading(col, text=col.title())
        self.tree.column("index", width=80, anchor=tk.E, stretch=False)
        self.tree.column("total", width=80, anchor=tk.E, stretch=False)
        self.tree.column("status", width=150, stretch=False)
        self.tree.column("title", width=900, stretch=True)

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
        log_y = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_y.set)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        log_y.grid(row=0, column=1, sticky="ns")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)

    def choose_config(self) -> None:
        p = filedialog.askopenfilename(filetypes=[("YAML files", "*.yaml *.yml"), ("All files", "*.*")])
        if p:
            self.config_path.set(p)

    def choose_corpus(self) -> None:
        p = filedialog.askdirectory()
        if p:
            self.corpus_dir.set(p)
            self._setup_log_path()

    def choose_rulebooks(self) -> None:
        p = filedialog.askdirectory()
        if p:
            self.rulebooks_dir.set(p)

    def open_corpus(self) -> None:
        import os
        import subprocess
        path = Path(self.corpus_dir.get())
        path.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def _setup_log_path(self) -> None:
        log_dir = Path(self.corpus_dir.get()) / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.gui_log_path = log_dir / "bgg_gui.log"

    def start(self) -> None:
        if self.running:
            messagebox.showinfo("Already running", "BGG enrichment is already running.")
            return

        self._setup_log_path()
        self.running = True
        self.status_var.set("running")

        self.worker = threading.Thread(target=self._worker, name="bgg-enricher", daemon=True)
        self.worker.start()
        self._log("Started BGG enrichment.")

    def _worker(self) -> None:
        try:
            cfg = load_config(self.config_path.get())
            cfg["corpus_dir"] = self.corpus_dir.get()
            cfg["rulebooks_dir"] = self.rulebooks_dir.get()
            cfg["bgg"]["force_refresh"] = bool(self.force_refresh.get())

            enrich_bgg(
                cfg,
                log=lambda msg: self.log_queue.put(msg),
                progress=lambda i, total, title, status: self.progress_queue.put((i, total, title, status)),
            )
            self.log_queue.put("BGG enrichment finished.")
        except Exception as exc:
            self.log_queue.put(f"ERROR: {exc}")
        finally:
            self.running = False
            self.progress_queue.put((self.current_var.get(), max(1, self.total_var.get()), self.title_var.get(), "finished"))

    def _drain_queues(self) -> None:
        n = 0
        while n < MAX_LOG_LINES_PER_TICK:
            try:
                msg = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self._log(msg)
            n += 1

        m = 0
        while m < MAX_TABLE_UPDATES_PER_TICK:
            try:
                i, total, title, status = self.progress_queue.get_nowait()
            except queue.Empty:
                break
            self._update_progress(i, total, title, status)
            m += 1

        self.root.after(100, self._drain_queues)

    def _update_progress(self, i: int, total: int, title: str, status: str) -> None:
        self.current_var.set(i)
        self.total_var.set(total)
        self.title_var.set(title)
        self.status_var.set(status)
        self.progress.configure(maximum=max(1, total))
        self.progress["value"] = i

        iid = str(i)
        values = (i, total, status, title)
        if self.tree.exists(iid):
            self.tree.item(iid, values=values)
        else:
            self.tree.insert("", tk.END, iid=iid, values=values)

    def _log(self, msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        self.log_text.insert(tk.END, line + "\n")
        self.log_text.see(tk.END)
        try:
            if self.gui_log_path is None:
                self._setup_log_path()
            assert self.gui_log_path is not None
            with self.gui_log_path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def on_close(self) -> None:
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    app = BggEnricherGUI(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
