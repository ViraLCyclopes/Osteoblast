"""Convert JWE2, PZ1 and PZ2 MS2 models to JWE3, with a look before you leap.

    python gui.py

Scan a folder to see what each model needs, then convert.  Nothing is written
over the input: conversions go to a separate output folder.
"""

from __future__ import annotations

import os
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from convert import backend_for, gather  # noqa: E402
from core import convert as core_convert  # noqa: E402
from core.settings import SETTINGS  # noqa: E402


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Osteoblast | JWE2, Planet Zoo & Planet Zoo 2 to JWE3")
        self.geometry("1000x600")
        self.files: list[str] = []
        self._build()
        self.after(100, self._check_setup)

    def _build(self) -> None:
        top = ttk.Frame(self, padding=(8, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Input").grid(row=0, column=0, sticky="w")
        self.input_var = tk.StringVar(value=SETTINGS.last_input or "")
        ttk.Entry(top, textvariable=self.input_var, width=74).grid(row=0, column=1, padx=4)
        ttk.Button(top, text="Folder...", command=self.pick_input_dir).grid(row=0, column=2)
        ttk.Button(top, text="File...", command=self.pick_input_file).grid(row=0, column=3, padx=(4, 0))

        ttk.Label(top, text="Output").grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.output_var = tk.StringVar(value=SETTINGS.last_output or "")
        ttk.Entry(top, textvariable=self.output_var, width=74).grid(row=1, column=1, padx=4, pady=(4, 0))
        ttk.Button(top, text="Folder...", command=self.pick_output).grid(row=1, column=2, pady=(4, 0))

        ttk.Label(top, text="PZ1 model").grid(row=2, column=0, sticky="w")
        self.model_choice = ttk.Combobox(top, state="readonly", width=70)
        self.model_choice.grid(row=2, column=1, padx=4, pady=4)
        actions = ttk.Frame(self, padding=(8, 0))
        actions.pack(fill="x")
        ttk.Button(actions, text="Scan", command=self.scan).pack(side="left")
        self.convert_button = ttk.Button(actions, text="Convert",
                                         command=self.start, state="disabled")
        self.convert_button.pack(side="left", padx=6)
        ttk.Button(actions, text="Settings...", command=self.settings).pack(side="left")
        self.status = ttk.Label(actions, text="")
        self.status.pack(side="right")

        columns = ("ver", "models", "stale", "bounds", "state")
        self.tree = ttk.Treeview(self, columns=columns, show="tree headings")
        self.tree.heading("#0", text="Model")
        for key, title, width in (("ver", "v", 44), ("models", "Models", 60),
                                  ("stale", "Bone 255", 70),
                                  ("bounds", "Bad bounds", 80),
                                  ("state", "Result", 260)):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor="w")
        self.tree.column("#0", width=380)
        self.tree.pack(fill="both", expand=True, padx=8, pady=8)

        legend = ttk.Label(self, padding=(8, 0), foreground="#555", wraplength=960,
                           text="Bone 255 = root bones still using JWE2's parent "
                                "sentinel; carried into JWE3 they read as bone 255 "
                                "and the model renders rotated 180 degrees.  "
                                "Bad bounds = collision-only models keeping JWE2's "
                                "empty-AABB values, which JWE3 tests placement "
                                "against.  Both are fixed on conversion.")
        legend.pack(fill="x", pady=(0, 8))

    # -- setup -----------------------------------------------------------
    def _check_setup(self) -> None:
        problems = SETTINGS.problems()
        if problems:
            messagebox.showwarning("Setup", "\n\n".join(problems))
            self.settings()

    def settings(self) -> None:
        window = tk.Toplevel(self)
        window.title("Settings")
        window.transient(self)
        window.grab_set()
        ttk.Label(window, text="cobra-tools folder (holds ovl_tool_cmd.py)").grid(
            row=0, column=0, sticky="w", padx=8, pady=6)
        variable = tk.StringVar(value=SETTINGS.cobra_dir or "")
        ttk.Entry(window, textvariable=variable, width=70).grid(row=0, column=1, padx=4)

        def browse() -> None:
            chosen = filedialog.askdirectory()
            if chosen:
                variable.set(chosen)

        ttk.Button(window, text="...", width=3, command=browse).grid(row=0, column=2, padx=(0, 8))
        ttk.Label(window, wraplength=560, foreground="#555",
                  text="The kit keeps several cobra-tools copies and only one is "
                       "current. A stale copy will corrupt JWE3 model archives, so "
                       "point this at the authoritative checkout.").grid(
            row=1, column=0, columnspan=3, sticky="w", padx=8)

        def save() -> None:
            SETTINGS.cobra_dir = variable.get().strip() or None
            SETTINGS.save()
            window.destroy()

        row = ttk.Frame(window, padding=8)
        row.grid(row=2, column=0, columnspan=3, sticky="e")
        ttk.Button(row, text="Save", command=save).pack(side="right")
        ttk.Button(row, text="Cancel", command=window.destroy).pack(side="right", padx=6)

    # -- input -----------------------------------------------------------
    def pick_input_dir(self) -> None:
        chosen = filedialog.askdirectory(title="Folder of source .ms2 models")
        if chosen:
            self.input_var.set(chosen)

    def pick_input_file(self) -> None:
        chosen = filedialog.askopenfilename(filetypes=[("MS2 model", "*.ms2")])
        if chosen:
            self.input_var.set(chosen)

    def pick_output(self) -> None:
        chosen = filedialog.askdirectory(title="Where converted models go")
        if chosen:
            self.output_var.set(chosen)

    # -- scan / convert --------------------------------------------------
    def scan(self) -> None:
        target = self.input_var.get().strip()
        if not target or not os.path.exists(target):
            messagebox.showwarning("Scan", "Pick an input file or folder first.")
            return
        self.tree.delete(*self.tree.get_children())
        self.model_choice.configure(values=["All models"])
        self.model_choice.current(0)
        self.files = gather(target)
        if not self.files:
            self.status.config(text="no .ms2 found")
            return
        self.status.config(text="scanning %d..." % len(self.files))
        self.update_idletasks()
        convertible = 0
        base = target if os.path.isdir(target) else os.path.dirname(target)
        for path in self.files:
            name = os.path.relpath(path, base)
            try:
                info = core_convert.inspect(path)
            except Exception as error:  # noqa: BLE001
                self.tree.insert("", "end", text=name,
                                 values=("?", "?", "?", "?", "unreadable: %s" % error))
                continue
            label, backend = backend_for(info["version"])
            if len(self.files) == 1 and label == "Planet Zoo":
                self.model_choice.configure(values=["All models", *info["model_names"]])
            ready = backend is not None
            convertible += ready
            self.tree.insert("", "end", text=name, values=(
                info["version"], info["models"], info["stale_parents"],
                info["bad_bounds"],
                f"{label} ready" if ready else "unsupported - skipped"))
        self.status.config(text="%d of %d convertible" % (convertible, len(self.files)))
        self.convert_button.config(state="normal" if convertible else "disabled")
        SETTINGS.last_input = target
        SETTINGS.save()

    def start(self) -> None:
        output = self.output_var.get().strip()
        if not output:
            messagebox.showwarning("Convert", "Pick an output folder first.")
            return
        target = self.input_var.get().strip()
        if os.path.abspath(output) == os.path.abspath(target):
            messagebox.showerror("Convert", "Output must differ from input - the "
                                            "source models are never overwritten.")
            return
        SETTINGS.last_output = output
        SETTINGS.save()
        self.convert_button.config(state="disabled")
        model = self.model_choice.get() if self.model_choice.current() > 0 else None
        threading.Thread(target=self._worker, args=(target, output, model), daemon=True).start()

    def _worker(self, target: str, output: str, model: str | None) -> None:
        base = target if os.path.isdir(target) else os.path.dirname(target)
        done = failed = 0
        for item, path in zip(self.tree.get_children(), self.files):
            relative = os.path.relpath(path, base)
            try:
                info = core_convert.inspect(path)
                _, backend = backend_for(info["version"])
                if backend is None:
                    continue
                options = {"source_model": model} if model else {}
                report = backend.convert(path, os.path.join(output, relative), **options)
                message = ("converted - %d parent(s) fixed, %d bounds zeroed"
                           % (report.get("fixed_parents", report.get("widened_parents", 0)),
                              report.get("zeroed_bounds", 0)))
                done += 1
            except Exception as error:  # noqa: BLE001
                message = "FAILED: %s" % error
                failed += 1
            self.after(0, lambda i=item, m=message: self._set_state(i, m))
        self.after(0, lambda: self._finished(done, failed))

    def _set_state(self, item: str, message: str) -> None:
        values = list(self.tree.item(item, "values"))
        values[-1] = message
        self.tree.item(item, values=values)

    def _finished(self, done: int, failed: int) -> None:
        self.status.config(text="converted %d, failed %d" % (done, failed))
        self.convert_button.config(state="normal")
        if failed:
            messagebox.showwarning(
                "Convert", "%d model(s) failed. Each was re-read after writing; "
                           "a failure means the check caught something, so those "
                           "files should not be shipped." % failed)


if __name__ == "__main__":
    App().mainloop()
