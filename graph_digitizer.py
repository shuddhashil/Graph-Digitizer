"""
Graph Digitizer — alternative to GetData Graph Digitizer.

Features
--------
* Mouse wheel: zoom in/out (centered on cursor).
* Right-click or middle-click drag: pan the image.
* Multiple datasets ("Curve 1", "Curve 2", ...) — each with its own color.
* Keyboard shortcuts (see Help menu or list below).
* Linear or log10 X / Y axes (set independently).
* Log-axis calibration validation (rejects zero/negative values).
* Export current dataset, or all datasets, as CSV or JSON.
* Sort-by-X option on export (checkbox in toolbar).
* Full multi-level undo/redo (Ctrl+Z / Ctrl+Y) — covers points, calibration, datasets.
* Real-time cursor data-coordinates display in status bar.
* Zoom percentage label.

Keyboard shortcuts
------------------
  O or Ctrl+O     Open image
  Ctrl+S          Export active dataset to CSV
  Ctrl+Shift+S    Export all datasets to CSV
  Ctrl+Shift+J    Export all datasets to JSON
  Ctrl+L          Add a new dataset (curve)
  Ctrl+W          Delete active dataset
  L               Set axis limits (guided: Xmin → Xmax → Ymin → Ymax)
  P or Space      Pick points mode
  Esc             Exit current mode / cancel limits sequence
  U or Ctrl+Z     Undo (multi-level)
  Ctrl+Y          Redo
  Tab             Cycle to next dataset
  + / -           Zoom in / out
  0               Reset zoom to 100%
  F1              Show shortcut help

Dependencies
------------
    pip install pillow
"""

import copy
import csv
import json
import math
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageTk


# Distinct palette for new datasets.
PALETTE = [
    "#ef4444", "#22c55e", "#3b82f6", "#f59e0b", "#a855f7",
    "#ec4899", "#14b8a6", "#f97316", "#06b6d4", "#84cc16",
]


# ---------- coordinate transform ---------------------------------------------

class Calibration:
    """Maps canvas pixel coords -> data coords using two ref points per axis."""

    def __init__(self):
        self.x1 = self.x2 = None  # each: (pixel_x, pixel_y, data_value)
        self.y1 = self.y2 = None
        self.log_x = False
        self.log_y = False

    def ready(self):
        return all(p is not None for p in (self.x1, self.x2, self.y1, self.y2))

    def pixel_to_data(self, px, py):
        if not self.ready():
            return None

        x_span = self.x2[0] - self.x1[0]
        y_span = self.y2[1] - self.y1[1]
        if x_span == 0 or y_span == 0:
            return None

        tx = (px - self.x1[0]) / x_span
        x1v = math.log10(self.x1[2]) if self.log_x else self.x1[2]
        x2v = math.log10(self.x2[2]) if self.log_x else self.x2[2]
        x_val = x1v + tx * (x2v - x1v)
        if self.log_x:
            x_val = 10 ** x_val

        ty = (py - self.y1[1]) / y_span
        y1v = math.log10(self.y1[2]) if self.log_y else self.y1[2]
        y2v = math.log10(self.y2[2]) if self.log_y else self.y2[2]
        y_val = y1v + ty * (y2v - y1v)
        if self.log_y:
            y_val = 10 ** y_val

        return (x_val, y_val)


class Dataset:
    def __init__(self, name, color):
        self.name = name
        self.color = color
        self.points = []  # list of (px, py) in ORIGINAL image coords


class CalibrationReviewDialog(simpledialog.Dialog):
    """Modal dialog for reviewing and correcting the four calibration values."""

    FIELD_SPECS = (
        ("x1", "X min"),
        ("x2", "X max"),
        ("y1", "Y min"),
        ("y2", "Y max"),
    )

    def __init__(self, parent, values, log_x=False, log_y=False):
        self.values = values
        self.log_x = log_x
        self.log_y = log_y
        self.entries = {}
        self._parsed_values = None
        super().__init__(parent, "Confirm calibration values")

    def body(self, master):
        ttk.Label(
            master,
            text="Review the axis values. Edit any wrong number, then click Apply.",
            wraplength=360,
            justify="left",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

        first_entry = None
        for row, (key, label) in enumerate(self.FIELD_SPECS, start=1):
            ttk.Label(master, text=f"{label}:").grid(row=row, column=0, sticky="e", padx=(0, 8), pady=3)
            entry = ttk.Entry(master, width=22)
            entry.insert(0, f"{self.values[key]:.12g}")
            entry.grid(row=row, column=1, sticky="w", pady=3)
            self.entries[key] = entry
            if first_entry is None:
                first_entry = entry

        ttk.Label(
            master,
            text="This changes only the typed values, not the clicked marker positions.",
            foreground="#666",
            wraplength=360,
            justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))
        return first_entry

    def buttonbox(self):
        box = ttk.Frame(self)
        apply_btn = ttk.Button(box, text="Apply", width=10, command=self.ok, default=tk.ACTIVE)
        apply_btn.pack(side=tk.LEFT, padx=5, pady=5)
        cancel_btn = ttk.Button(box, text="Cancel", width=10, command=self.cancel)
        cancel_btn.pack(side=tk.LEFT, padx=5, pady=5)
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)
        box.pack()

    def validate(self):
        parsed = {}
        for key, label in self.FIELD_SPECS:
            raw = self.entries[key].get().strip()
            try:
                parsed[key] = float(raw)
            except ValueError:
                messagebox.showerror("Invalid value", f"{label} must be a number.", parent=self)
                self.entries[key].focus_set()
                return False

        if self.log_x and (parsed["x1"] <= 0 or parsed["x2"] <= 0):
            messagebox.showerror(
                "Invalid value",
                "Log X axis requires positive X min and X max values.",
                parent=self,
            )
            return False
        if self.log_y and (parsed["y1"] <= 0 or parsed["y2"] <= 0):
            messagebox.showerror(
                "Invalid value",
                "Log Y axis requires positive Y min and Y max values.",
                parent=self,
            )
            return False

        self._parsed_values = parsed
        return True

    def apply(self):
        self.result = self._parsed_values


# ---------- main app ---------------------------------------------------------

class DigitizerApp:
    MODES = ("idle", "x1", "x2", "y1", "y2", "pick")
    CALIB_STEPS = {
        "x1": "X min",
        "x2": "X max",
        "y1": "Y min",
        "y2": "Y max",
    }

    def __init__(self, root):
        self.root = root
        root.title("Graph Digitizer")
        root.geometry("1180x760")

        self.image = None
        self.tk_image = None
        self.zoom = 1.0
        self.calib = Calibration()
        self.datasets = [Dataset("Curve 1", PALETTE[0])]
        self.active_idx = 0
        self.mode = "idle"
        self._limits_flow = False   # True while inside the Set Limits sequence
        self._panning = False
        self._zoom_job = None      # after() id for quality-redraw after zoom settles
        self._zoom_anchor = None   # unused now, kept for compat
        self._img_item = None      # persistent canvas image item (avoid delete/create)
        self._resize_job = None    # after() id for debounced resize redraw
        self._last_canvas_size = (0, 0)
        self._undo_stack = []      # list of state snapshots
        self._redo_stack = []

        self._build_ui()
        self._bind_shortcuts()
        self._refresh_dataset_list()

    # ---- UI -----------------------------------------------------------------

    def _build_ui(self):
        menubar = tk.Menu(self.root)
        filem = tk.Menu(menubar, tearoff=0)
        filem.add_command(label="Open Image...        O", command=self.open_image)
        filem.add_separator()
        filem.add_command(label="Export Active CSV...        Ctrl+S", command=self.export_active_csv)
        filem.add_command(label="Export All CSV...        Ctrl+Shift+S", command=self.export_all_csv)
        filem.add_command(label="Export All JSON...        Ctrl+Shift+J", command=self.export_all_json)
        filem.add_separator()
        filem.add_command(label="Quit", command=self.root.quit)
        menubar.add_cascade(label="File", menu=filem)
        helpm = tk.Menu(menubar, tearoff=0)
        helpm.add_command(label="Keyboard shortcuts        F1", command=self.show_help)
        menubar.add_cascade(label="Help", menu=helpm)
        self.root.config(menu=menubar)

        # left toolbar
        tool = ttk.Frame(self.root, padding=6)
        tool.pack(side=tk.LEFT, fill=tk.Y)

        ttk.Label(tool, text="Calibration", font=("", 10, "bold")).pack(anchor="w")
        ttk.Button(tool, text="Set Limits   [L]", command=self.start_set_limits).pack(fill=tk.X, pady=1)
        self.calib_status_label = ttk.Label(
            tool, text="● X min  ● X max  ● Y min  ● Y max",
            foreground="#888", font=("", 8), wraplength=130, justify="left")
        self.calib_status_label.pack(anchor="w", pady=(2, 0))

        self.log_x_var = tk.BooleanVar()
        self.log_y_var = tk.BooleanVar()
        ttk.Checkbutton(tool, text="Log X", variable=self.log_x_var,
                        command=self._sync_log).pack(anchor="w", pady=(6, 0))
        ttk.Checkbutton(tool, text="Log Y", variable=self.log_y_var,
                        command=self._sync_log).pack(anchor="w")

        ttk.Separator(tool).pack(fill=tk.X, pady=8)
        ttk.Label(tool, text="Datasets", font=("", 10, "bold")).pack(anchor="w")
        self.dataset_listbox = tk.Listbox(tool, height=6, exportselection=False, activestyle="dotbox")
        self.dataset_listbox.pack(fill=tk.X)
        self.dataset_listbox.bind("<<ListboxSelect>>", self._on_dataset_select)

        row1 = ttk.Frame(tool); row1.pack(fill=tk.X, pady=2)
        ttk.Button(row1, text="+ Add  Ctrl+L", command=self.add_dataset).pack(side=tk.LEFT, expand=True, fill=tk.X)
        row2 = ttk.Frame(tool); row2.pack(fill=tk.X, pady=1)
        ttk.Button(row2, text="Rename", command=self.rename_dataset).pack(side=tk.LEFT, expand=True, fill=tk.X)
        ttk.Button(row2, text="Color", command=self.change_color).pack(side=tk.LEFT, expand=True, fill=tk.X)
        ttk.Button(tool, text="Delete   Ctrl+W", command=self.remove_dataset).pack(fill=tk.X, pady=1)

        ttk.Separator(tool).pack(fill=tk.X, pady=8)
        ttk.Label(tool, text="Digitize", font=("", 10, "bold")).pack(anchor="w")
        ttk.Button(tool, text="Pick Points   [P]", command=lambda: self.set_mode("pick")).pack(fill=tk.X, pady=1)
        ttk.Button(tool, text="Undo Last   [U]", command=self.undo_point).pack(fill=tk.X, pady=1)
        ttk.Button(tool, text="Clear Active", command=self.clear_active_points).pack(fill=tk.X, pady=1)
        self.connect_pts_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(tool, text="Connect points", variable=self.connect_pts_var,
                        command=self._redraw_image).pack(anchor="w", pady=(4, 0))
        self.line_style_var = tk.StringVar(value="straight")
        style_frame = ttk.Frame(tool)
        style_frame.pack(anchor="w", padx=(12, 0))
        ttk.Radiobutton(style_frame, text="Straight", variable=self.line_style_var,
                        value="straight", command=self._redraw_image).pack(anchor="w")
        ttk.Radiobutton(style_frame, text="Curved", variable=self.line_style_var,
                        value="curved", command=self._redraw_image).pack(anchor="w")

        ttk.Separator(tool).pack(fill=tk.X, pady=8)
        ttk.Label(tool, text="View", font=("", 10, "bold")).pack(anchor="w")
        zframe = ttk.Frame(tool); zframe.pack(fill=tk.X)
        ttk.Button(zframe, text="-", width=3, command=lambda: self.set_zoom(self.zoom / 1.25)).pack(side=tk.LEFT)
        ttk.Button(zframe, text="100%", width=5, command=lambda: self.set_zoom(1.0)).pack(side=tk.LEFT, padx=2)
        ttk.Button(zframe, text="+", width=3, command=lambda: self.set_zoom(self.zoom * 1.25)).pack(side=tk.LEFT)
        self.zoom_label = ttk.Label(tool, text="Zoom: 100%", foreground="#555", font=("", 8))
        self.zoom_label.pack(anchor="w")
        ttk.Label(tool, text="Wheel = zoom\nRight-drag = pan",
                  foreground="#666", font=("", 8)).pack(anchor="w", pady=(2, 0))

        ttk.Separator(tool).pack(fill=tk.X, pady=8)
        ttk.Label(tool, text="Export options", font=("", 9, "bold")).pack(anchor="w")
        self.sort_x_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(tool, text="Sort by X on export", variable=self.sort_x_var).pack(anchor="w")

        ttk.Separator(tool).pack(fill=tk.X, pady=8)
        self.mode_label = ttk.Label(tool, text="Mode: idle", foreground="#444")
        self.mode_label.pack(anchor="w")

        # right side
        right = ttk.Frame(self.root)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        canvas_wrap = ttk.Frame(right)
        canvas_wrap.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.hbar = ttk.Scrollbar(canvas_wrap, orient=tk.HORIZONTAL)
        self.vbar = ttk.Scrollbar(canvas_wrap, orient=tk.VERTICAL)
        self.canvas = tk.Canvas(canvas_wrap, bg="#222",
                                xscrollcommand=self.hbar.set,
                                yscrollcommand=self.vbar.set,
                                cursor="crosshair", highlightthickness=0)
        self.hbar.config(command=self.canvas.xview)
        self.vbar.config(command=self.canvas.yview)
        self.vbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.hbar.pack(side=tk.BOTTOM, fill=tk.X)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # status bar: real-time cursor data coordinates
        self.coord_label = ttk.Label(right, text="  x: —   y: —",
                                     font=("Courier", 9), foreground="#555",
                                     relief="sunken", anchor="w")
        self.coord_label.pack(side=tk.TOP, fill=tk.X, padx=0, pady=(0, 1))

        # mouse bindings
        self.canvas.bind("<Button-1>", self.on_left_click)
        self.canvas.bind("<ButtonPress-3>", self.on_pan_start)
        self.canvas.bind("<B3-Motion>", self.on_pan_move)
        self.canvas.bind("<ButtonRelease-3>", self.on_pan_end)
        self.canvas.bind("<ButtonPress-2>", self.on_pan_start)
        self.canvas.bind("<B2-Motion>", self.on_pan_move)
        self.canvas.bind("<ButtonRelease-2>", self.on_pan_end)
        self.canvas.bind("<MouseWheel>", self.on_mousewheel)
        self.canvas.bind("<Button-4>", self.on_mousewheel)
        self.canvas.bind("<Button-5>", self.on_mousewheel)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind("<Motion>", self._on_mouse_motion)

        # bottom data panel — compact, bordered, scrollable
        bottom = ttk.LabelFrame(right, text="Extracted Points", padding=(6, 4))
        bottom.pack(side=tk.BOTTOM, anchor="w", padx=6, pady=4)

        self.points_label = ttk.Label(bottom, text="Active: Curve 1  (0 pts)",
                                      font=("", 8), foreground="#444")
        self.points_label.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 3))

        self.tree = ttk.Treeview(bottom, columns=("x", "y"), show="headings",
                                 height=5, selectmode="extended")
        self.tree.heading("x", text="X"); self.tree.heading("y", text="Y")
        self.tree.column("x", width=150, minwidth=80, anchor="e", stretch=False)
        self.tree.column("y", width=150, minwidth=80, anchor="e", stretch=False)
        self.tree.grid(row=1, column=0, sticky="nsew")

        tv_sb = ttk.Scrollbar(bottom, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=tv_sb.set)
        tv_sb.grid(row=1, column=1, sticky="ns")

        # Copy support: Ctrl+C copies selected rows; right-click context menu
        self.tree.bind("<Control-c>", lambda e: self._copy_selected_points())
        self.tree.bind("<Control-C>", lambda e: self._copy_selected_points())
        self.tree.bind("<Button-3>", self._show_table_context_menu)

        self._table_ctx_menu = tk.Menu(self.root, tearoff=0)
        self._table_ctx_menu.add_command(label="Copy selected rows  Ctrl+C",
                                         command=self._copy_selected_points)
        self._table_ctx_menu.add_command(label="Copy all rows",
                                         command=self._copy_all_points)

        ttk.Label(bottom, text="Ctrl+C = copy selected  |  right-click for more",
                  foreground="#888", font=("", 7)).grid(row=2, column=0, sticky="w", pady=(2, 0))

    def _bind_shortcuts(self):
        r = self.root
        r.bind("<o>", lambda e: self.open_image())
        r.bind("<O>", lambda e: self.open_image())
        r.bind("<Control-o>", lambda e: self.open_image())
        r.bind("<Control-s>", lambda e: self.export_active_csv())
        r.bind("<Control-S>", lambda e: self.export_all_csv())
        r.bind("<Control-l>", lambda e: self.add_dataset())
        r.bind("<Control-L>", lambda e: self.add_dataset())
        r.bind("<Control-w>", lambda e: self.remove_dataset())
        r.bind("<Control-W>", lambda e: self.remove_dataset())
        r.bind("<Tab>", self._on_tab)
        r.bind("<l>", lambda e: self.start_set_limits())
        r.bind("<L>", lambda e: self.start_set_limits())
        r.bind("<p>", lambda e: self.set_mode("pick"))
        r.bind("<P>", lambda e: self.set_mode("pick"))
        r.bind("<space>", lambda e: self.set_mode("pick"))
        r.bind("<Escape>", lambda e: self.set_mode("idle"))
        r.bind("<u>", lambda e: self.undo_action())
        r.bind("<U>", lambda e: self.undo_action())
        r.bind("<Control-z>", lambda e: self.undo_action())
        r.bind("<Control-y>", lambda e: self.redo_action())
        r.bind("<Control-Z>", lambda e: self.redo_action())
        r.bind("<Control-J>", lambda e: self.export_all_json())
        r.bind("<plus>", lambda e: self.set_zoom(self.zoom * 1.25))
        r.bind("<equal>", lambda e: self.set_zoom(self.zoom * 1.25))
        r.bind("<minus>", lambda e: self.set_zoom(self.zoom / 1.25))
        r.bind("<Key-0>", lambda e: self.set_zoom(1.0))
        r.bind("<F1>", lambda e: self.show_help())

    def _on_tab(self, event):
        if not self.datasets:
            return "break"
        self.active_idx = (self.active_idx + 1) % len(self.datasets)
        self._refresh_dataset_list()
        self.refresh_points_table()
        self._redraw_image()
        return "break"

    def show_help(self):
        msg = (
            "File\n"
            "  O / Ctrl+O          Open image\n"
            "  Ctrl+S              Export active dataset (CSV)\n"
            "  Ctrl+Shift+S        Export all datasets (CSV)\n"
            "  Ctrl+Shift+J        Export all datasets (JSON)\n\n"
            "Datasets\n"
            "  Ctrl+L              Add new dataset\n"
            "  Ctrl+W              Delete active dataset\n"
            "  Tab                 Cycle datasets\n\n"
            "Calibrate / Digitize\n"
            "  L                   Set axis limits (Xmin→Xmax→Ymin→Ymax)\n"
            "  P or Space          Pick points\n"
            "  U / Ctrl+Z          Undo (multi-level)\n"
            "  Ctrl+Y              Redo\n"
            "  Esc                 Cancel / Idle mode\n\n"
            "View\n"
            "  Mouse wheel         Zoom (centered on cursor)\n"
            "  Right-drag          Pan\n"
            "  + / -               Zoom in / out\n"
            "  0                   Reset zoom"
        )
        messagebox.showinfo("Keyboard shortcuts", msg)

    # ---- helpers -------------------------------------------------------------

    @property
    def active_dataset(self):
        return self.datasets[self.active_idx]

    def _sync_log(self):
        self.calib.log_x = self.log_x_var.get()
        self.calib.log_y = self.log_y_var.get()
        self.refresh_points_table()

    def _calib_step_label(self, mode=None):
        """Return the user-facing label for the active calibration step."""
        return self.CALIB_STEPS.get(mode or self.mode, "")

    def _calib_value_map(self):
        """Return the four typed calibration values keyed by calibration step."""
        return {
            "x1": self.calib.x1[2],
            "x2": self.calib.x2[2],
            "y1": self.calib.y1[2],
            "y2": self.calib.y2[2],
        }

    def _apply_calib_values(self, values):
        """Replace only the data values, keeping the clicked pixel locations."""
        for key, value in values.items():
            ref = getattr(self.calib, key)
            if ref is not None:
                setattr(self.calib, key, (ref[0], ref[1], value))

    def _review_calibration_values(self):
        """Show editable confirmation dialog after all four calibration points are set."""
        if not self.calib.ready():
            return False

        old_values = self._calib_value_map()
        dlg = CalibrationReviewDialog(
            self.root,
            old_values,
            log_x=self.calib.log_x,
            log_y=self.calib.log_y,
        )
        if dlg.result is None:
            return False

        if any(dlg.result[key] != old_values[key] for key in old_values):
            self._push_undo()
            self._apply_calib_values(dlg.result)
            self._update_calib_status()
            self._redraw_image()
            self.refresh_points_table()
        return True

    def _hide_cursor_hint(self):
        if hasattr(self, "canvas"):
            self.canvas.delete("cursor_hint")

    def _show_cursor_hint(self, event):
        """Draw a small floating label beside the mouse during Set Limits."""
        self.canvas.delete("cursor_hint")
        if self.mode not in self.CALIB_STEPS or self.image is None:
            return

        label = self._calib_step_label()
        cx = self.canvas.canvasx(event.x)
        cy = self.canvas.canvasy(event.y)
        x = cx + 16
        y = cy + 16

        text_id = self.canvas.create_text(
            x + 8, y + 5, text=f"Set {label}", anchor="nw",
            fill="#111827", font=("", 10, "bold"),
            tags=("cursor_hint",),
        )
        bbox = self.canvas.bbox(text_id)
        if bbox:
            pad_x, pad_y = 6, 4
            rect_id = self.canvas.create_rectangle(
                bbox[0] - pad_x, bbox[1] - pad_y, bbox[2] + pad_x, bbox[3] + pad_y,
                fill="#fef3c7", outline="#111827", width=1,
                tags=("cursor_hint",),
            )
            self.canvas.tag_raise(text_id, rect_id)

    def set_mode(self, mode):
        if mode not in self.MODES:
            return
        if self.image is None and mode != "idle":
            messagebox.showinfo("No image", "Open an image first.")
            return
        # Cancels the limits flow if user escapes or switches to another mode
        if mode not in ("x1", "x2", "y1", "y2"):
            self._limits_flow = False
        self.mode = mode
        _labels = {
            "x1": "Step 1/4 — Set X min",
            "x2": "Step 2/4 — Set X max",
            "y1": "Step 3/4 — Set Y min",
            "y2": "Step 4/4 — Set Y max",
            "pick": "Mode: pick points",
            "idle": "Mode: idle",
        }
        self.mode_label.config(text=_labels.get(mode, f"Mode: {mode}"))
        # Remove any stale floating hint. A fresh one is drawn on the next mouse move.
        self._hide_cursor_hint()
        # Redraw so other-dataset visibility updates immediately on mode change
        if self.image is not None:
            self._redraw_image()

    def start_set_limits(self):
        """Begin the guided X-min → X-max → Y-min → Y-max calibration sequence."""
        if self.image is None:
            messagebox.showinfo("No image", "Open an image first.")
            return
        self._limits_flow = True
        self.set_mode("x1")
        self._redraw_image()

    def _update_calib_status(self):
        """Refresh the tick/dot indicators under the Set Limits button."""
        def dot(p):
            return "✔" if p is not None else "●"
        self.calib_status_label.config(
            text=(f"{dot(self.calib.x1)} X min  {dot(self.calib.x2)} X max  "
                  f"{dot(self.calib.y1)} Y min  {dot(self.calib.y2)} Y max"))

    def set_zoom(self, z):
        if self.image is None:
            return
        self.zoom = max(0.1, min(z, 12.0))
        self.zoom_label.config(text=f"Zoom: {self.zoom*100:.0f}%")
        # Button zoom: redraw immediately (no anchor needed, user isn't scrolling)
        if self._zoom_job:
            self.root.after_cancel(self._zoom_job)
            self._zoom_job = None
            self._zoom_anchor = None
        self._redraw_image()

    # ---- undo / redo ---------------------------------------------------------

    def _snapshot(self):
        """Return a deep snapshot of all mutable state."""
        return {
            "datasets": [(ds.name, ds.color, list(ds.points)) for ds in self.datasets],
            "active_idx": self.active_idx,
            "calib": copy.deepcopy(self.calib),
        }

    def _push_undo(self):
        self._undo_stack.append(self._snapshot())
        self._redo_stack.clear()
        if len(self._undo_stack) > 50:
            self._undo_stack.pop(0)

    def _restore(self, snap):
        self.datasets = []
        for name, color, pts in snap["datasets"]:
            ds = Dataset(name, color)
            ds.points = pts
            self.datasets.append(ds)
        self.active_idx = min(snap["active_idx"], len(self.datasets) - 1)
        self.calib = snap["calib"]
        self.log_x_var.set(self.calib.log_x)
        self.log_y_var.set(self.calib.log_y)
        self._refresh_dataset_list()
        self._redraw_image()
        self.refresh_points_table()

    def undo_action(self):
        if not self._undo_stack:
            return
        self._redo_stack.append(self._snapshot())
        self._restore(self._undo_stack.pop())

    def redo_action(self):
        if not self._redo_stack:
            return
        self._undo_stack.append(self._snapshot())
        self._restore(self._redo_stack.pop())

    # ---- real-time coordinate display ----------------------------------------

    def _on_mouse_motion(self, event):
        if self.image is None:
            self.coord_label.config(text="  x: —   y: —")
            self._hide_cursor_hint()
            return

        cx = self.canvas.canvasx(event.x)
        cy = self.canvas.canvasy(event.y)
        px, py = cx / self.zoom, cy / self.zoom

        if self.mode in self.CALIB_STEPS:
            label = self._calib_step_label()
            self._show_cursor_hint(event)
            self.coord_label.config(text=f"  Setting: {label}   image px: {px:.1f}, {py:.1f}")
            return

        self._hide_cursor_hint()
        if not self.calib.ready():
            self.coord_label.config(text="  x: —   y: —")
            return
        d = self.calib.pixel_to_data(px, py)
        if d:
            self.coord_label.config(text=f"  x: {d[0]:.6g}   y: {d[1]:.6g}")
        else:
            self.coord_label.config(text="  x: —   y: —")

    # ---- file handling -------------------------------------------------------

    def open_image(self):
        path = filedialog.askopenfilename(
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff"), ("All", "*.*")])
        if not path:
            return
        self.image = Image.open(path).convert("RGB")
        self.zoom = 1.0
        self._img_item = None   # force full canvas rebuild for new image
        self.calib = Calibration()
        self.log_x_var.set(False); self.log_y_var.set(False)
        self.datasets = [Dataset("Curve 1", PALETTE[0])]
        self.active_idx = 0
        self._refresh_dataset_list()
        self._update_calib_status()
        self._redraw_image()
        self.refresh_points_table()

    def export_active_csv(self):
        if not self.calib.ready():
            messagebox.showwarning("Not calibrated", "Set X1, X2, Y1, Y2 first."); return
        ds = self.active_dataset
        if not ds.points:
            messagebox.showinfo("Empty", f"No points in '{ds.name}'."); return
        path = filedialog.asksaveasfilename(defaultextension=".csv",
                                            initialfile=f"{ds.name}.csv",
                                            filetypes=[("CSV", "*.csv")])
        if not path: return
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["x", "y"])
            rows = []
            for px, py in ds.points:
                d = self.calib.pixel_to_data(px, py)
                if d: rows.append(d)
            if self.sort_x_var.get():
                rows.sort(key=lambda r: r[0])
            for d in rows:
                w.writerow([d[0], d[1]])
        messagebox.showinfo("Exported", f"Wrote {len(ds.points)} points to:\n{path}")

    def export_all_csv(self):
        if not self.calib.ready():
            messagebox.showwarning("Not calibrated", "Set X1, X2, Y1, Y2 first."); return
        total = sum(len(d.points) for d in self.datasets)
        if total == 0:
            messagebox.showinfo("Empty", "No points in any dataset."); return
        path = filedialog.asksaveasfilename(defaultextension=".csv",
                                            initialfile="all_datasets.csv",
                                            filetypes=[("CSV", "*.csv")])
        if not path: return
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["dataset", "x", "y"])
            for ds in self.datasets:
                rows = []
                for px, py in ds.points:
                    d = self.calib.pixel_to_data(px, py)
                    if d: rows.append((ds.name, d[0], d[1]))
                if self.sort_x_var.get():
                    rows.sort(key=lambda r: r[1])
                for row in rows:
                    w.writerow(row)
        messagebox.showinfo("Exported", f"Wrote {total} points across {len(self.datasets)} datasets.")

    def export_all_json(self):
        if not self.calib.ready():
            messagebox.showwarning("Not calibrated", "Set X1, X2, Y1, Y2 first."); return
        total = sum(len(d.points) for d in self.datasets)
        if total == 0:
            messagebox.showinfo("Empty", "No points in any dataset."); return
        path = filedialog.asksaveasfilename(defaultextension=".json",
                                            initialfile="all_datasets.json",
                                            filetypes=[("JSON", "*.json")])
        if not path: return
        output = []
        for ds in self.datasets:
            rows = []
            for px, py in ds.points:
                d = self.calib.pixel_to_data(px, py)
                if d: rows.append({"x": d[0], "y": d[1]})
            if self.sort_x_var.get():
                rows.sort(key=lambda r: r["x"])
            output.append({"name": ds.name, "color": ds.color, "data": rows})
        with open(path, "w") as f:
            json.dump(output, f, indent=2)
        messagebox.showinfo("Exported", f"Wrote {total} points across {len(self.datasets)} datasets to JSON.")

    # ---- datasets ------------------------------------------------------------

    def add_dataset(self):
        self._push_undo()
        n = len(self.datasets) + 1
        color = PALETTE[(n - 1) % len(PALETTE)]
        self.datasets.append(Dataset(f"Curve {n}", color))
        self.active_idx = len(self.datasets) - 1
        self._refresh_dataset_list()
        self.refresh_points_table()
        self._redraw_image()
        if self.image is not None and self.calib.ready():
            self.set_mode("pick")

    def remove_dataset(self):
        if len(self.datasets) <= 1:
            messagebox.showinfo("Cannot remove", "At least one dataset is required."); return
        if not messagebox.askyesno("Delete dataset", f"Delete '{self.active_dataset.name}'?"):
            return
        self._push_undo()
        del self.datasets[self.active_idx]
        self.active_idx = max(0, self.active_idx - 1)
        self._refresh_dataset_list()
        self.refresh_points_table()
        self._redraw_image()

    def rename_dataset(self):
        name = simpledialog.askstring("Rename dataset", "New name:",
                                      initialvalue=self.active_dataset.name, parent=self.root)
        if name:
            self._push_undo()
            self.active_dataset.name = name.strip() or self.active_dataset.name
            self._refresh_dataset_list()
            self.refresh_points_table()

    def change_color(self):
        c = colorchooser.askcolor(initialcolor=self.active_dataset.color, parent=self.root)
        if c and c[1]:
            self._push_undo()
            self.active_dataset.color = c[1]
            self._refresh_dataset_list()
            self._redraw_image()

    def _on_dataset_select(self, event):
        sel = self.dataset_listbox.curselection()
        if sel:
            self.active_idx = sel[0]
            self.refresh_points_table()
            self._redraw_image()

    def _refresh_dataset_list(self):
        self.dataset_listbox.delete(0, tk.END)
        for i, ds in enumerate(self.datasets):
            self.dataset_listbox.insert(tk.END, f"{ds.name}  ({len(ds.points)})")
            self.dataset_listbox.itemconfig(i, fg=ds.color)
        self.dataset_listbox.selection_clear(0, tk.END)
        self.dataset_listbox.selection_set(self.active_idx)

    # ---- drawing -------------------------------------------------------------

    def _render_viewport(self, resample):
        """Render only the visible portion of the image at the current zoom.

        Crops the original image to (viewport + padding), then resizes only
        that crop. This makes the per-frame cost depend on viewport size
        instead of zoomed-image size, so zooming stays fast even at very
        high zoom levels.
        """
        if self.image is None:
            return

        iw, ih = self.image.size
        nw, nh = max(1, int(iw * self.zoom)), max(1, int(ih * self.zoom))

        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())

        # Visible region in canvas coords (== zoomed-image coords)
        vx0 = self.canvas.canvasx(0)
        vy0 = self.canvas.canvasy(0)
        vx1 = vx0 + cw
        vy1 = vy0 + ch

        # Generous padding so small pans don't immediately need a re-render.
        pad_x = max(200, cw // 2)
        pad_y = max(200, ch // 2)
        vx0p = max(0.0, vx0 - pad_x)
        vy0p = max(0.0, vy0 - pad_y)
        vx1p = min(float(nw), vx1 + pad_x)
        vy1p = min(float(nh), vy1 + pad_y)

        if vx1p <= vx0p or vy1p <= vy0p:
            # Image entirely off-screen; just keep scrollregion correct.
            self.canvas.config(scrollregion=(0, 0, nw, nh))
            return

        # Convert visible region to original-image coords for cropping
        sx0 = max(0, int(math.floor(vx0p / self.zoom)))
        sy0 = max(0, int(math.floor(vy0p / self.zoom)))
        sx1 = min(iw, int(math.ceil(vx1p / self.zoom)))
        sy1 = min(ih, int(math.ceil(vy1p / self.zoom)))
        if sx1 <= sx0 or sy1 <= sy0:
            return

        crop = self.image.crop((sx0, sy0, sx1, sy1))

        # Target tile size in canvas coords
        tw = max(1, int(round((sx1 - sx0) * self.zoom)))
        th = max(1, int(round((sy1 - sy0) * self.zoom)))

        disp = crop.resize((tw, th), resample)
        new_photo = ImageTk.PhotoImage(disp)

        place_x = sx0 * self.zoom
        place_y = sy0 * self.zoom

        if self._img_item is None:
            self.canvas.delete("all")
            self._img_item = self.canvas.create_image(
                place_x, place_y, anchor="nw", image=new_photo, tags="bg")
        else:
            self.canvas.itemconfig(self._img_item, image=new_photo)
            self.canvas.coords(self._img_item, place_x, place_y)

        self.tk_image = new_photo           # keep reference alive
        self.canvas.config(scrollregion=(0, 0, nw, nh))

    def _redraw_image(self, resample=None):
        """Full quality redraw — used at open time and after zoom settles."""
        if self.image is None: return
        if resample is None:
            resample = Image.LANCZOS if self.zoom < 1.0 else Image.BILINEAR
        self._render_viewport(resample)
        self.canvas.delete("overlay")
        self._draw_overlays()

    def _catmull_rom_coords(self, points, n_samples=20):
        """Return a flat list of canvas coords for a smooth centripetal
        Catmull-Rom spline passing through all given (px, py) image points.

        Uses centripetal parameterisation (alpha=0.5) via the Barry-Goldman
        algorithm, which prevents the overshooting and self-intersections that
        uniform parameterisation produces when points are unevenly spaced.
        Segment sample count is adaptive so longer segments stay smooth.
        """
        if len(points) < 2:
            return []
        pts = [(px * self.zoom, py * self.zoom) for px, py in points]
        ALPHA = 0.5  # centripetal; use 1.0 for chordal

        def _knot(ti, pi, pj):
            d = ((pj[0] - pi[0]) ** 2 + (pj[1] - pi[1]) ** 2) ** 0.5
            return ti + max(d ** ALPHA, 1e-10)

        def _lerp(ax, ay, bx, by, ta, tb, t):
            if abs(tb - ta) < 1e-14:
                return ax, ay
            f = (t - ta) / (tb - ta)
            return ax + f * (bx - ax), ay + f * (by - ay)

        # Phantom endpoints by reflection — gives natural (non-zero) tangents
        # at the start and end without duplicating a point (avoids t_i == t_j).
        p_start = (2 * pts[0][0] - pts[1][0],  2 * pts[0][1] - pts[1][1])
        p_end   = (2 * pts[-1][0] - pts[-2][0], 2 * pts[-1][1] - pts[-2][1])
        padded  = [p_start] + pts + [p_end]

        coords = []
        for i in range(1, len(padded) - 2):
            p0, p1, p2, p3 = padded[i-1], padded[i], padded[i+1], padded[i+2]
            t0 = 0.0
            t1 = _knot(t0, p0, p1)
            t2 = _knot(t1, p1, p2)
            t3 = _knot(t2, p2, p3)
            # Adaptive samples: at least n_samples, more for longer segments
            seg_len = ((p2[0] - p1[0]) ** 2 + (p2[1] - p1[1]) ** 2) ** 0.5
            n = max(n_samples, int(seg_len / 4))
            for k in range(n):
                t = t1 + (t2 - t1) * k / n
                A1x, A1y = _lerp(p0[0], p0[1], p1[0], p1[1], t0, t1, t)
                A2x, A2y = _lerp(p1[0], p1[1], p2[0], p2[1], t1, t2, t)
                A3x, A3y = _lerp(p2[0], p2[1], p3[0], p3[1], t2, t3, t)
                B1x, B1y = _lerp(A1x, A1y, A2x, A2y, t0, t2, t)
                B2x, B2y = _lerp(A2x, A2y, A3x, A3y, t1, t3, t)
                Cx, Cy   = _lerp(B1x, B1y, B2x, B2y, t1, t2, t)
                coords.extend([Cx, Cy])
        # Close with the exact final point
        coords.extend([pts[-1][0], pts[-1][1]])
        return coords

    def _draw_overlays(self):
        self.canvas.delete("overlay")   # clear old markers/points only
        def mark(p, color, label):
            if p is None: return
            x, y = p[0] * self.zoom, p[1] * self.zoom
            r = 7
            self.canvas.create_oval(x-r, y-r, x+r, y+r, outline=color,
                                    width=2, tags="overlay")
            self.canvas.create_line(x-r-5, y, x+r+5, y, fill=color, tags="overlay")
            self.canvas.create_line(x, y-r-5, x, y+r+5, fill=color, tags="overlay")
            self.canvas.create_text(x+11, y-11, text=label, fill=color, anchor="w",
                                    font=("", 9, "bold"), tags="overlay")
        mark(self.calib.x1, "#22d3ee", "X min")
        mark(self.calib.x2, "#22d3ee", "X max")
        mark(self.calib.y1, "#fbbf24", "Y min")
        mark(self.calib.y2, "#fbbf24", "Y max")


        for i, ds in enumerate(self.datasets):
            # While picking, only show the active dataset to reduce clutter
            if self.mode == "pick" and i != self.active_idx:
                continue
            r = 5 if i == self.active_idx else 3
            outline = "#ffffff" if i == self.active_idx else ds.color
            # Draw connecting lines first so dots render on top
            if self.connect_pts_var.get() and len(ds.points) > 1:
                lw = 2 if i == self.active_idx else 1.5
                if self.line_style_var.get() == "curved":
                    coords = self._catmull_rom_coords(ds.points)
                else:
                    coords = []
                    for (px, py) in ds.points:
                        coords.extend([px * self.zoom, py * self.zoom])
                self.canvas.create_line(*coords, fill=ds.color, width=lw,
                                        joinstyle=tk.ROUND, capstyle=tk.ROUND,
                                        tags="overlay")
            for (px, py) in ds.points:
                x, y = px * self.zoom, py * self.zoom
                self.canvas.create_oval(x-r, y-r, x+r, y+r,
                                        fill=ds.color, outline=outline,
                                        width=1 if i == self.active_idx else 0,
                                        tags="overlay")


    # ---- mouse: click / pan / zoom ------------------------------------------

    def on_left_click(self, event):
        if self.image is None: return
        if self._panning: return
        cx = self.canvas.canvasx(event.x)
        cy = self.canvas.canvasy(event.y)
        px, py = cx / self.zoom, cy / self.zoom

        if self.mode in self.CALIB_STEPS:
            label = self._calib_step_label()
            axis = "X" if self.mode in ("x1", "x2") else "Y"
            prompt = f"Enter the {label} {axis}-axis value for this point:"
            val = simpledialog.askfloat(f"Set {label}", prompt, parent=self.root)
            if val is None: return
            # Log-axis validation: reject zero/negative values
            is_x = self.mode in ("x1", "x2")
            if (is_x and self.calib.log_x) or (not is_x and self.calib.log_y):
                if val <= 0:
                    axis_name = "X" if is_x else "Y"
                    messagebox.showerror(
                        "Invalid value",
                        f"Log {axis_name} axis requires a positive value (got {val}).\n"
                        f"Disable Log {axis_name} or enter a value > 0.")
                    return
            self._push_undo()
            ref = (px, py, val)
            setattr(self.calib, self.mode, ref)
            self._update_calib_status()
            # Auto-advance through the Set Limits sequence
            if self._limits_flow:
                _next = {"x1": "x2", "x2": "y1", "y1": "y2", "y2": None}
                nxt = _next[self.mode]
                if nxt:
                    self.set_mode(nxt)
                else:
                    self._limits_flow = False
                    self.set_mode("idle")
                    self._review_calibration_values()
            else:
                self.set_mode("idle")
            self._redraw_image()
            self.refresh_points_table()

        elif self.mode == "pick":
            if not self.calib.ready():
                messagebox.showwarning("Not calibrated",
                                       "Set X1, X2, Y1, Y2 before picking points.")
                self.set_mode("idle"); return
            self._push_undo()
            self.active_dataset.points.append((px, py))
            self._refresh_dataset_list()
            self._redraw_image()
            self.refresh_points_table()

    def on_pan_start(self, event):
        if self.image is None: return
        self._panning = True
        self.canvas.scan_mark(event.x, event.y)
        self.canvas.config(cursor="fleur")

    def on_pan_move(self, event):
        if self._panning:
            self.canvas.scan_dragto(event.x, event.y, gain=1)

    def on_pan_end(self, event):
        self._panning = False
        self.canvas.config(cursor="crosshair" if self.image else "")
        # After panning, the rendered tile may be off-center relative to the
        # new viewport. Re-render so it stays covered.
        if self.image is not None:
            self._redraw_image()

    def on_mousewheel(self, event):
        if self.image is None: return
        delta = getattr(event, "delta", 0)
        if delta:
            factor = 1.1 if delta > 0 else 1 / 1.1
        elif getattr(event, "num", None) == 4:
            factor = 1.1
        elif getattr(event, "num", None) == 5:
            factor = 1 / 1.1
        else:
            return
        self._live_zoom(event.x, event.y, factor)

    def _on_canvas_resize(self, event):
        # Skip when image isn't loaded or size didn't actually change.
        if self.image is None:
            return
        size = (event.width, event.height)
        if size == self._last_canvas_size:
            return
        self._last_canvas_size = size
        # Debounce: re-render once the resize settles.
        if self._resize_job:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(100, self._do_resize_redraw)

    def _do_resize_redraw(self):
        self._resize_job = None
        self._redraw_image()

    def _live_zoom(self, wx, wy, factor):
        """Called on every wheel tick.
        Redraws the visible viewport with NEAREST so zoom feels instant
        regardless of zoom level.  Schedules a quality (BILINEAR/LANCZOS)
        redraw 280 ms after the wheel stops."""
        cx = self.canvas.canvasx(wx); cy = self.canvas.canvasy(wy)
        img_x, img_y = cx / self.zoom, cy / self.zoom

        new_zoom = max(0.1, min(self.zoom * factor, 12.0))
        if abs(new_zoom - self.zoom) < 1e-6: return
        self.zoom = new_zoom
        self.zoom_label.config(text=f"Zoom: {self.zoom*100:.0f}%")

        # Update scrollregion + scroll offset BEFORE rendering so the
        # viewport math reads the correct visible area.
        w, h = self.image.size
        nw, nh = max(1, int(w * self.zoom)), max(1, int(h * self.zoom))
        self.canvas.config(scrollregion=(0, 0, nw, nh))

        # --- keep the same image point under cursor ---
        new_cx = img_x * self.zoom; new_cy = img_y * self.zoom
        if nw > 0: self.canvas.xview_moveto(max(0.0, (new_cx - wx) / nw))
        if nh > 0: self.canvas.yview_moveto(max(0.0, (new_cy - wy) / nh))

        # --- viewport-only redraw with NEAREST = O(viewport), not O(image*zoom^2) ---
        self._render_viewport(Image.NEAREST)
        self.canvas.delete("overlay")   # hide markers during live zoom

        # --- schedule quality redraw when wheel goes idle ---
        if self._zoom_job:
            self.root.after_cancel(self._zoom_job)
        self._zoom_job = self.root.after(280, self._settle_zoom)

    def _settle_zoom(self):
        """Quality redraw + restore overlays after zoom wheel stops."""
        self._zoom_job = None
        self._redraw_image()        # BILINEAR / LANCZOS + overlays

    # ---- table ---------------------------------------------------------------

    def refresh_points_table(self):
        self.tree.delete(*self.tree.get_children())
        ds = self.active_dataset
        self.points_label.config(text=f"Active: {ds.name}  ({len(ds.points)} pts)")
        if not self.calib.ready(): return
        for px, py in ds.points:
            d = self.calib.pixel_to_data(px, py)
            if d:
                self.tree.insert("", "end", values=(f"{d[0]:.6g}", f"{d[1]:.6g}"))

    def _copy_selected_points(self):
        selected = self.tree.selection()
        if not selected:
            return
        rows = ["\t".join(self.tree.item(iid, "values")) for iid in selected]
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(rows))

    def _copy_all_points(self):
        all_iids = self.tree.get_children()
        if not all_iids:
            return
        rows = ["\t".join(self.tree.item(iid, "values")) for iid in all_iids]
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(rows))

    def _show_table_context_menu(self, event):
        # Select the row under cursor first
        iid = self.tree.identify_row(event.y)
        if iid and iid not in self.tree.selection():
            self.tree.selection_set(iid)
        self._table_ctx_menu.tk_popup(event.x_root, event.y_root)

    def undo_point(self):
        """Legacy single-point undo — now delegates to full undo stack."""
        self.undo_action()

    def clear_active_points(self):
        ds = self.active_dataset
        if not ds.points: return
        if messagebox.askyesno("Clear", f"Clear all points in '{ds.name}'?"):
            self._push_undo()
            ds.points.clear()
            self._refresh_dataset_list()
            self._redraw_image()
            self.refresh_points_table()


if __name__ == "__main__":
    root = tk.Tk()
    DigitizerApp(root)
    root.mainloop()