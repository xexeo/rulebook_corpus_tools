from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import yaml

from .corpus_builder import load_config, build_corpus


MAX_LOG_LINES_PER_TICK = 80


class CorpusBuilderGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Rulebook Corpus Builder")
        self.root.geometry("1180x800")

        self.running = False
        self.worker: threading.Thread | None = None
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.gui_log_path: Path | None = None

        self.config_path = tk.StringVar(value="config.corpus.example.yaml")
        self.rulebooks_dir = tk.StringVar(value="./rulebooks")
        self.corpus_dir = tk.StringVar(value="./corpus")

        self.corpus_name = tk.StringVar(value="Game Rulebook Analysis Corpus")
        self.corpus_version = tk.StringVar(value="0.1.0-local")
        self.built_by = tk.StringVar(value="")
        self.institution = tk.StringVar(value="")
        self.contact_email = tk.StringVar(value="")
        self.crawl_date = tk.StringVar(value="")
        self.build_date = tk.StringVar(value=date.today().isoformat())
        self.source_description = tk.StringVar(value="Local crawl of public rulebook pages.")
        self.intended_release = tk.StringVar(value="local_private_plus_public_metadata")
        self.metadata_license = tk.StringVar(value="CC BY 4.0 suggested for original metadata and annotations")

        self.private_enabled = tk.BooleanVar(value=True)
        self.file_strategy = tk.StringVar(value="copy")
        self.include_pdf = tk.BooleanVar(value=True)
        self.include_txt = tk.BooleanVar(value=True)
        self.include_metadata_json = tk.BooleanVar(value=True)
        self.include_database_copy = tk.BooleanVar(value=True)

        self.include_source_urls = tk.BooleanVar(value=True)
        self.include_hashes = tk.BooleanVar(value=True)
        self.include_filenames = tk.BooleanVar(value=False)
        self.include_verbatim_headings = tk.BooleanVar(value=False)
        self.takedown_email = tk.StringVar(value="")

        self.text_enabled = tk.BooleanVar(value=True)
        self.write_txt = tk.BooleanVar(value=True)
        self.extract_if_missing = tk.BooleanVar(value=False)
        self.max_pages_if_extracting = tk.StringVar(value="")

        self.write_rule_features = tk.BooleanVar(value=True)
        self.write_section_structure = tk.BooleanVar(value=True)
        self.write_mechanics_seed = tk.BooleanVar(value=True)
        self.write_annotation_template = tk.BooleanVar(value=True)
        self.write_aggregate_features = tk.BooleanVar(value=True)

        self.notes_text: tk.Text | None = None
        self.log_text: tk.Text | None = None

        self._build_ui()
        self.root.after(100, self._drain_log_queue)

    def _build_ui(self) -> None:
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        paths = ttk.Frame(notebook, padding=10)
        metadata = ttk.Frame(notebook, padding=10)
        release = ttk.Frame(notebook, padding=10)
        processing = ttk.Frame(notebook, padding=10)
        build = ttk.Frame(notebook, padding=10)

        notebook.add(paths, text="Paths")
        notebook.add(metadata, text="Corpus Metadata")
        notebook.add(release, text="Release / Public-Private")
        notebook.add(processing, text="Processing")
        notebook.add(build, text="Build & Log")

        self._build_paths_tab(paths)
        self._build_metadata_tab(metadata)
        self._build_release_tab(release)
        self._build_processing_tab(processing)
        self._build_build_tab(build)

    def _build_paths_tab(self, tab: ttk.Frame) -> None:
        self._path_row(tab, 0, "Config YAML:", self.config_path, self.choose_config)
        self._path_row(tab, 1, "Rulebooks dir:", self.rulebooks_dir, self.choose_rulebooks)
        self._path_row(tab, 2, "Corpus output dir:", self.corpus_dir, self.choose_corpus)

        ttk.Button(tab, text="Load Config", command=self.load_config_into_form).grid(row=3, column=1, sticky=tk.W, pady=10)
        ttk.Button(tab, text="Save Config As...", command=self.save_config_as).grid(row=3, column=1, sticky=tk.W, padx=110, pady=10)

        help_text = (
            "The rulebooks directory is the crawler output directory. It should contain rules.db and downloads/.\n"
            "The corpus output directory will receive private/, derived/, public/, docs/, and logs/."
        )
        ttk.Label(tab, text=help_text, wraplength=920, justify=tk.LEFT).grid(row=4, column=0, columnspan=3, sticky=tk.W, pady=10)
        tab.columnconfigure(1, weight=1)

    def _path_row(self, parent: ttk.Frame, row: int, label: str, var: tk.StringVar, command) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=4)
        ttk.Entry(parent, textvariable=var, width=90).grid(row=row, column=1, sticky=tk.EW, padx=5, pady=4)
        ttk.Button(parent, text="Choose...", command=command).grid(row=row, column=2, padx=5, pady=4)

    def _build_metadata_tab(self, tab: ttk.Frame) -> None:
        rows = [
            ("Corpus name:", self.corpus_name),
            ("Version:", self.corpus_version),
            ("Built by:", self.built_by),
            ("Institution / group:", self.institution),
            ("Contact email:", self.contact_email),
            ("Crawl date:", self.crawl_date),
            ("Build date:", self.build_date),
            ("Source description:", self.source_description),
            ("Intended release:", self.intended_release),
            ("Metadata / annotation license:", self.metadata_license),
        ]

        for i, (label, var) in enumerate(rows):
            ttk.Label(tab, text=label).grid(row=i, column=0, sticky=tk.W, pady=4)
            ttk.Entry(tab, textvariable=var, width=90).grid(row=i, column=1, sticky=tk.EW, padx=5, pady=4)

        ttk.Label(tab, text="Notes:").grid(row=len(rows), column=0, sticky=tk.NW, pady=4)
        self.notes_text = tk.Text(tab, height=8, wrap=tk.WORD)
        self.notes_text.grid(row=len(rows), column=1, sticky="nsew", padx=5, pady=4)

        scrollbar = ttk.Scrollbar(tab, orient=tk.VERTICAL, command=self.notes_text.yview)
        self.notes_text.configure(yscrollcommand=scrollbar.set)
        scrollbar.grid(row=len(rows), column=2, sticky="ns")

        tab.columnconfigure(1, weight=1)
        tab.rowconfigure(len(rows), weight=1)

    def _build_release_tab(self, tab: ttk.Frame) -> None:
        private_box = ttk.LabelFrame(tab, text="Private layer", padding=10)
        private_box.pack(fill=tk.X, pady=5)

        ttk.Checkbutton(private_box, text="Create private layer", variable=self.private_enabled).grid(row=0, column=0, sticky=tk.W)
        ttk.Label(private_box, text="File strategy:").grid(row=1, column=0, sticky=tk.W)
        ttk.Combobox(
            private_box,
            textvariable=self.file_strategy,
            values=["copy", "hardlink", "symlink", "manifest_only"],
            state="readonly",
            width=18,
        ).grid(row=1, column=1, sticky=tk.W, padx=5)

        ttk.Checkbutton(private_box, text="Include PDFs", variable=self.include_pdf).grid(row=2, column=0, sticky=tk.W)
        ttk.Checkbutton(private_box, text="Include extracted TXT", variable=self.include_txt).grid(row=2, column=1, sticky=tk.W)
        ttk.Checkbutton(private_box, text="Include sidecar JSON", variable=self.include_metadata_json).grid(row=3, column=0, sticky=tk.W)
        ttk.Checkbutton(private_box, text="Include rules.db copy", variable=self.include_database_copy).grid(row=3, column=1, sticky=tk.W)

        public_box = ttk.LabelFrame(tab, text="Public layer", padding=10)
        public_box.pack(fill=tk.X, pady=5)

        ttk.Checkbutton(public_box, text="Include source URLs", variable=self.include_source_urls).grid(row=0, column=0, sticky=tk.W)
        ttk.Checkbutton(public_box, text="Include hashes", variable=self.include_hashes).grid(row=0, column=1, sticky=tk.W)
        ttk.Checkbutton(public_box, text="Include original filenames", variable=self.include_filenames).grid(row=1, column=0, sticky=tk.W)
        ttk.Checkbutton(public_box, text="Include verbatim headings", variable=self.include_verbatim_headings).grid(row=1, column=1, sticky=tk.W)

        ttk.Label(public_box, text="Takedown email:").grid(row=2, column=0, sticky=tk.W, pady=4)
        ttk.Entry(public_box, textvariable=self.takedown_email, width=60).grid(row=2, column=1, sticky=tk.W, padx=5)

        warning = (
            "Recommended public release: public/ and docs/ only. "
            "The private layer may contain copyrighted PDFs and extracted full text."
        )
        ttk.Label(tab, text=warning, wraplength=920, justify=tk.LEFT).pack(fill=tk.X, pady=12)

    def _build_processing_tab(self, tab: ttk.Frame) -> None:
        text_box = ttk.LabelFrame(tab, text="Text processing", padding=10)
        text_box.pack(fill=tk.X, pady=5)

        ttk.Checkbutton(text_box, text="Use text extraction features", variable=self.text_enabled).grid(row=0, column=0, sticky=tk.W)
        ttk.Checkbutton(text_box, text="Write TXT when available", variable=self.write_txt).grid(row=0, column=1, sticky=tk.W)
        ttk.Checkbutton(text_box, text="Extract text if missing", variable=self.extract_if_missing).grid(row=1, column=0, sticky=tk.W)
        ttk.Label(text_box, text="Max pages if extracting:").grid(row=1, column=1, sticky=tk.W)
        ttk.Entry(text_box, textvariable=self.max_pages_if_extracting, width=10).grid(row=1, column=2, sticky=tk.W, padx=5)

        derived_box = ttk.LabelFrame(tab, text="Derived files", padding=10)
        derived_box.pack(fill=tk.X, pady=5)

        ttk.Checkbutton(derived_box, text="Rule features", variable=self.write_rule_features).grid(row=0, column=0, sticky=tk.W)
        ttk.Checkbutton(derived_box, text="Section structure", variable=self.write_section_structure).grid(row=0, column=1, sticky=tk.W)
        ttk.Checkbutton(derived_box, text="Mechanics seed", variable=self.write_mechanics_seed).grid(row=1, column=0, sticky=tk.W)
        ttk.Checkbutton(derived_box, text="Annotation template", variable=self.write_annotation_template).grid(row=1, column=1, sticky=tk.W)
        ttk.Checkbutton(derived_box, text="Aggregate features", variable=self.write_aggregate_features).grid(row=2, column=0, sticky=tk.W)

        explanation = (
            "The generated mechanic and section labels are heuristic seeds. "
            "They should be reviewed before being treated as ground truth."
        )
        ttk.Label(tab, text=explanation, wraplength=920, justify=tk.LEFT).pack(fill=tk.X, pady=12)

    def _build_build_tab(self, tab: ttk.Frame) -> None:
        buttons = ttk.Frame(tab)
        buttons.pack(fill=tk.X, pady=5)

        ttk.Button(buttons, text="Build Corpus", command=self.start_build).pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Save Config", command=self.save_config).pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Open Corpus Folder", command=self.open_corpus_folder).pack(side=tk.LEFT, padx=4)

        self.status_var = tk.StringVar(value="idle")
        ttk.Label(buttons, text="Status:").pack(side=tk.LEFT, padx=(30, 4))
        ttk.Label(buttons, textvariable=self.status_var).pack(side=tk.LEFT)

        log_frame = ttk.LabelFrame(tab, text="Log", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True, pady=8)

        self.log_text = tk.Text(log_frame, wrap=tk.WORD, height=24)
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

    def choose_rulebooks(self) -> None:
        p = filedialog.askdirectory()
        if p:
            self.rulebooks_dir.set(p)

    def choose_corpus(self) -> None:
        p = filedialog.askdirectory()
        if p:
            self.corpus_dir.set(p)
            self._setup_log_path()

    def open_corpus_folder(self) -> None:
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
        self.gui_log_path = log_dir / "corpus_builder_gui.log"

    def load_config_into_form(self) -> None:
        try:
            cfg = load_config(self.config_path.get())
            self._apply_config_to_form(cfg)
            self._log(f"Loaded config from {self.config_path.get()}.")
        except Exception as exc:
            messagebox.showerror("Configuration error", str(exc))

    def _apply_config_to_form(self, cfg: dict) -> None:
        self.rulebooks_dir.set(cfg.get("rulebooks_dir", "./rulebooks"))
        self.corpus_dir.set(cfg.get("corpus_dir", "./corpus"))

        meta = cfg.get("corpus_metadata", {})
        self.corpus_name.set(meta.get("corpus_name", self.corpus_name.get()))
        self.corpus_version.set(meta.get("corpus_version", self.corpus_version.get()))
        self.built_by.set(meta.get("built_by", ""))
        self.institution.set(meta.get("institution", ""))
        self.contact_email.set(meta.get("contact_email", ""))
        self.crawl_date.set(meta.get("crawl_date", ""))
        self.build_date.set(meta.get("build_date", date.today().isoformat()))
        self.source_description.set(meta.get("source_description", self.source_description.get()))
        self.intended_release.set(meta.get("intended_release", self.intended_release.get()))
        self.metadata_license.set(meta.get("license_for_original_metadata", self.metadata_license.get()))
        if self.notes_text is not None:
            self.notes_text.delete("1.0", tk.END)
            self.notes_text.insert("1.0", meta.get("notes", ""))

        private = cfg.get("private", {})
        self.private_enabled.set(bool(private.get("enabled", True)))
        self.file_strategy.set(private.get("file_strategy", "copy"))
        self.include_pdf.set(bool(private.get("include_pdf", True)))
        self.include_txt.set(bool(private.get("include_txt", True)))
        self.include_metadata_json.set(bool(private.get("include_metadata_json", True)))
        self.include_database_copy.set(bool(private.get("include_database_copy", True)))

        public = cfg.get("public", {})
        self.include_source_urls.set(bool(public.get("include_source_urls", True)))
        self.include_hashes.set(bool(public.get("include_hashes", True)))
        self.include_filenames.set(bool(public.get("include_filenames", False)))
        self.include_verbatim_headings.set(bool(public.get("include_verbatim_headings", False)))
        self.takedown_email.set(public.get("takedown_email", ""))

        text = cfg.get("text_analysis", {})
        self.text_enabled.set(bool(text.get("use_existing_txt", True)))
        self.extract_if_missing.set(bool(text.get("extract_text_if_missing", False)))
        maxp = text.get("max_pages_if_extracting")
        self.max_pages_if_extracting.set("" if maxp is None else str(maxp))

        derived = cfg.get("derived", {})
        self.write_rule_features.set(bool(derived.get("write_rule_features", True)))
        self.write_section_structure.set(bool(derived.get("write_section_structure", True)))
        self.write_mechanics_seed.set(bool(derived.get("write_mechanics_seed", True)))
        self.write_annotation_template.set(bool(derived.get("write_annotation_template", True)))
        self.write_aggregate_features.set(bool(derived.get("write_aggregate_features", True)))

    def _form_to_config(self) -> dict:
        base_cfg = load_config(self.config_path.get()) if Path(self.config_path.get()).exists() else load_config(None)

        base_cfg["rulebooks_dir"] = self.rulebooks_dir.get()
        base_cfg["corpus_dir"] = self.corpus_dir.get()
        base_cfg["corpus_metadata"] = {
            "corpus_name": self.corpus_name.get(),
            "corpus_version": self.corpus_version.get(),
            "built_by": self.built_by.get(),
            "institution": self.institution.get(),
            "contact_email": self.contact_email.get(),
            "build_date": self.build_date.get(),
            "crawl_date": self.crawl_date.get(),
            "source_description": self.source_description.get(),
            "intended_release": self.intended_release.get(),
            "license_for_original_metadata": self.metadata_license.get(),
            "notes": self.notes_text.get("1.0", tk.END).strip() if self.notes_text else "",
        }

        base_cfg["private"].update({
            "enabled": bool(self.private_enabled.get()),
            "file_strategy": self.file_strategy.get(),
            "include_pdf": bool(self.include_pdf.get()),
            "include_txt": bool(self.include_txt.get()),
            "include_metadata_json": bool(self.include_metadata_json.get()),
            "include_database_copy": bool(self.include_database_copy.get()),
        })

        base_cfg["public"].update({
            "include_source_urls": bool(self.include_source_urls.get()),
            "include_hashes": bool(self.include_hashes.get()),
            "include_filenames": bool(self.include_filenames.get()),
            "include_verbatim_headings": bool(self.include_verbatim_headings.get()),
            "takedown_email": self.takedown_email.get() or self.contact_email.get(),
        })

        max_pages_raw = self.max_pages_if_extracting.get().strip()
        max_pages = int(max_pages_raw) if max_pages_raw else None

        base_cfg["text_analysis"].update({
            "use_existing_txt": bool(self.text_enabled.get()),
            "write_txt": bool(self.write_txt.get()),
            "extract_text_if_missing": bool(self.extract_if_missing.get()),
            "max_pages_if_extracting": max_pages,
        })

        base_cfg["derived"].update({
            "write_rule_features": bool(self.write_rule_features.get()),
            "write_section_structure": bool(self.write_section_structure.get()),
            "write_mechanics_seed": bool(self.write_mechanics_seed.get()),
            "write_annotation_template": bool(self.write_annotation_template.get()),
            "write_aggregate_features": bool(self.write_aggregate_features.get()),
        })

        return base_cfg

    def save_config(self) -> None:
        try:
            cfg = self._form_to_config()
            p = Path(self.config_path.get())
            p.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
            self._log(f"Saved config to {p}.")
        except Exception as exc:
            messagebox.showerror("Save error", str(exc))

    def save_config_as(self) -> None:
        p = filedialog.asksaveasfilename(defaultextension=".yaml", filetypes=[("YAML files", "*.yaml *.yml")])
        if p:
            self.config_path.set(p)
            self.save_config()

    def start_build(self) -> None:
        if self.running:
            messagebox.showinfo("Already running", "The corpus builder is already running.")
            return

        self._setup_log_path()
        self.running = True
        self.status_var.set("running")
        self.worker = threading.Thread(target=self._worker, name="corpus-builder", daemon=True)
        self.worker.start()
        self._log("Started corpus construction.")

    def _worker(self) -> None:
        try:
            cfg = self._form_to_config()
            self.log_queue.put(f"Building corpus at {cfg['corpus_dir']} from {cfg['rulebooks_dir']}.")
            build_corpus(cfg)
            self.log_queue.put("Corpus construction finished.")
        except Exception as exc:
            self.log_queue.put(f"ERROR: {exc}")
        finally:
            self.running = False
            self.log_queue.put("__STATUS_IDLE__")

    def _drain_log_queue(self) -> None:
        n = 0
        while n < MAX_LOG_LINES_PER_TICK:
            try:
                msg = self.log_queue.get_nowait()
            except queue.Empty:
                break
            if msg == "__STATUS_IDLE__":
                self.status_var.set("idle")
            else:
                self._log(msg)
            n += 1
        self.root.after(100, self._drain_log_queue)

    def _log(self, msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        if self.log_text is not None:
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
    app = CorpusBuilderGUI(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
