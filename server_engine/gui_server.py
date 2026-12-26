from __future__ import annotations

from server_engine.server_base import BomberServerBase

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from typing import Optional, Any
import tempfile
import copy
from dataclasses import asdict
import yaml

from common.config_reader import resource_path
from common.item_dictionary import ItemType, get_item_name
from common.logger import get_logger
from common.player_constants import DEFAULT_DEATH_PENALTY
from cfg.value_limits import ValueLimitError
from game_engine.session_parser import (
    COMBO_WEIGHT_LABELS, ScoringType, Session, SessionPlayer,
    parse_death_penalty, parse_plant_cooldown, parse_reset_plant_cooldown_on_switch,
)
from game_engine.shop_pricing import (
    MARKET_FIELDS, SHOP_ITEMS, MarketParameters, MarketType,
    encode_banned_items, parse_banned_items, parse_market_increment,
)
from game_engine.spawn_points import SpawnType

DEFAULT_RANDOM_PARAMS = {
    "width": 64,
    "height": 45,
    "feature_sizes": [20, 5],
    "threshold": 0.1,
    "min_treasure": 10,
    "max_treasure": 40,
    "min_tools": 5,
    "max_tools": 20,
    "max_rooms": 5,
    "room_chance": 0.1,
}

# Reference window size at which the responsive scale equals 1.0. Every font,
# padding and dialog dimension is derived from how the live window compares to
# this design size.
DESIGN_WIDTH = 1280
DESIGN_HEIGHT = 800

# How far the UI is allowed to shrink/grow relative to the design size. A wide
# range is what actually makes the layout feel responsive across resolutions.
MIN_SCALE = 0.6
MAX_SCALE = 1.6

# Smallest scale change worth a full restyle pass (avoids churn during drags).
SCALE_EPSILON = 0.015

# Smallest absolute font sizes, so things stay legible when the window is tiny.
MIN_BASE_FONT = 11

# Target pixel size of the map-list row icons at scale 1.0; scaled with the
# responsive scale like everything else.
ICON_BASE_PX = 22

# Font hierarchy expressed as multiples of the base font, so the proportions
# hold at every scale instead of drifting like fixed +/- offsets would.
FONT_RATIOS = {
    "title": 1.4,
    "large": 1.12,
    "small": 0.82,
    "log": 0.78,
}


class TkBomberServer(BomberServerBase):
    """
    Simple cross-platform Tkinter GUI.

    This class should only handle presentation and admin input.
    Game/shop/lobby logic should stay in BomberServerBase.

    Layout:
        - Top: header + controls
        - Middle: status cards
        - Lower middle: players / scoreboard
        - Bottom: actual log file tail
    """

    def __init__(
        self,
        cfg: str,
        session_setup: str,
        headless: bool,
        map_path: Optional[str],
        log_path: str = "logs/server.log",
        font_size: int = 24,
        ui_scale: float = 1.0,
        use_lights: bool = False,
    ) -> None:
        self._quit_requested = False
        self._start_requested = False
        self._stop_server_requested = False

        self.icon_dir = resource_path("assets/server")
        # Original full-resolution icons, kept so we can re-derive scaled copies.
        self.icon_sources: dict[str, tk.PhotoImage] = {}
        # Currently displayed (scale-adjusted) icons used by the buttons.
        self.icons: dict[str, tk.PhotoImage] = {}

        self.log_path = Path(log_path)
        self.font_size = font_size
        self.ui_scale = ui_scale
        self.header_button_width = 14
        self.dialog_button_width = 16

        self.session_path = Path(session_setup)
        self.runtime_session_path = (
            Path(tempfile.gettempdir()) / "lanibombers_runtime_session.yaml"
        )
        self.session_config: dict[str, Any] = {}

        self.root: Optional[tk.Tk] = None

        self.base_font: Optional[tkfont.Font] = None
        self.title_font: Optional[tkfont.Font] = None
        self.large_font: Optional[tkfont.Font] = None
        self.small_font: Optional[tkfont.Font] = None
        self.log_font: Optional[tkfont.Font] = None
        self._style: Optional[ttk.Style] = None
        self._responsive_scale = 1.0
        self._resize_after_id: Optional[str] = None

        # Palette. Change these if you want another flavor.
        self.bg = "#eef2f7"
        self.header_bg = "#1f4e79"
        self.header_fg = "#ffffff"

        self.panel_bg = "#ffffff"
        self.panel_border = "#c7d1dd"

        self.text_fg = "#1f2933"
        self.muted_fg = "#5f6b7a"

        self.accent = "#2563eb"
        self.accent_hover = "#1d4ed8"

        self.start_bg = "#15803d"
        self.start_hover = "#166534"

        self.quit_bg = "#b91c1c"
        self.quit_hover = "#991b1b"

        self.log_bg = "#f8fafc"
        self.selection_bg = "#bfdbfe"

        self._quit_requested = False
        self._start_requested = False

        self.state_var: Optional[tk.StringVar] = None
        self.players_var: Optional[tk.StringVar] = None
        self.rounds_var: Optional[tk.StringVar] = None
        self.ping_var: Optional[tk.StringVar] = None
        self.footer_var: Optional[tk.StringVar] = None

        self.players_canvas: Optional[tk.Canvas] = None
        self.players_rows: Optional[ttk.Frame] = None
        self._player_rows_key: tuple | None = None
        self.log_text: Optional[tk.Text] = None
        self.start_button: Optional[ttk.Button] = None
        self.session_button: Optional[ttk.Button] = None
        self.quit_button: Optional[ttk.Button] = None

        super().__init__(
            cfg,
            session_setup,
            headless,
            map_path,
            log=lambda _text: None,
            use_lights=use_lights,
        )

        try:
            self.session_config = self._load_session_config_dict(self.session_path)
        except ValueLimitError as exc:
            get_logger().warning("Ignored session configuration: %s", exc)
            self.session_config = self._default_session_config_dict()
        self.debug_prints = False

    ##################
    # UI lifecycle hooks
    ##################

    def ui_start(self) -> None:
        self.root = tk.Tk()
        self.root.title("Lanibombers Server")

        self._setup_global_tk_scaling()
        self._setup_fonts()

        self.root.configure(bg=self.bg)

        # Start at a usable desktop size; the layout responds to later resizing.
        self.root.geometry("1280x800")
        self.root.minsize(900, 600)

        self.root.protocol("WM_DELETE_WINDOW", self._on_quit)

        self._load_icons()
        self._build_widgets()
        self.root.bind("<Configure>", self._on_root_configure)

    def _maximize_root_window(self) -> None:
        if self.root is None:
            return

        # Windows usually supports this.
        try:
            self.root.state("zoomed")
            return
        except tk.TclError:
            pass

        # Many Linux window managers support this.
        try:
            self.root.attributes("-zoomed", True)
            return
        except tk.TclError:
            pass

    def _set_dialog_geometry(self, win: tk.Toplevel, *, min_width: int, min_height: int) -> None:
        """Size and place a dialog relative to the current main window.

        The minimum sizes are given at design scale and grown with the live
        responsive scale, so a dialog opened over a large (big-font) window has
        room for its content. The dialog is then centered over the main window
        so it always "belongs" to the resized parent.
        """
        assert self.root is not None
        self.root.update_idletasks()

        scale = self._responsive_scale
        min_width = round(min_width * scale)
        min_height = round(min_height * scale)

        max_width = max(1, self.root.winfo_screenwidth() - 80)
        max_height = max(1, self.root.winfo_screenheight() - 80)

        parent_width = self.root.winfo_width()
        parent_height = self.root.winfo_height()

        width = min(max_width, max(min_width, round(parent_width * 0.9)))
        height = min(max_height, max(min_height, round(parent_height * 0.9)))

        # Center over the main window, kept on-screen.
        parent_x = self.root.winfo_rootx()
        parent_y = self.root.winfo_rooty()
        x = max(0, min(parent_x + (parent_width - width) // 2, max_width - width))
        y = max(0, min(parent_y + (parent_height - height) // 2, max_height - height))

        win.geometry(f"{width}x{height}+{x}+{y}")
        win.minsize(min(width, min_width), min(height, min_height))

    def _on_root_configure(self, event: tk.Event) -> None:
        if self.root is None or event.widget is not self.root:
            return

        if self._resize_after_id is not None:
            self.root.after_cancel(self._resize_after_id)
        self._resize_after_id = self.root.after(75, self._update_responsive_scale)

    def _compute_responsive_scale(self) -> float:
        """Scale derived from how the live window compares to the design size.

        Using ``min`` of the two ratios keeps content from overflowing the
        shorter axis, then we clamp so fonts never collapse or explode.
        """
        assert self.root is not None
        width_ratio = self.root.winfo_width() / DESIGN_WIDTH
        height_ratio = self.root.winfo_height() / DESIGN_HEIGHT
        scale = min(width_ratio, height_ratio)
        return max(MIN_SCALE, min(scale, MAX_SCALE))

    def _scaled_font_sizes(self, scale: float) -> dict[str, int]:
        base = max(MIN_BASE_FONT, round(self.font_size * scale))
        return {
            "base": base,
            "title": max(14, round(base * FONT_RATIOS["title"])),
            "large": max(12, round(base * FONT_RATIOS["large"])),
            "small": max(9, round(base * FONT_RATIOS["small"])),
            "log": max(9, round(base * FONT_RATIOS["log"])),
        }

    def _apply_scale(self, scale: float) -> None:
        """Resize every font and padding to the given scale.

        Fonts are shared ``tkfont.Font`` objects, so reconfiguring them here
        also updates any open dialog live, not just the main window.
        """
        assert self.base_font is not None
        assert self.title_font is not None
        assert self.large_font is not None
        assert self.small_font is not None
        assert self.log_font is not None

        sizes = self._scaled_font_sizes(scale)
        self.base_font.configure(size=sizes["base"])
        self.title_font.configure(size=sizes["title"])
        self.large_font.configure(size=sizes["large"])
        self.small_font.configure(size=sizes["small"])
        self.log_font.configure(size=sizes["log"])

        if self._style is not None:
            def pad(x: int, y: int) -> tuple[int, int]:
                return (max(2, round(x * scale)), max(2, round(y * scale)))

            self._style.configure("TButton", padding=pad(18, 10))
            for style_name in (
                "Session.TButton",
                "Start.TButton",
                "Quit.TButton",
                "HeaderButton.TButton",
            ):
                self._style.configure(style_name, padding=pad(22, 12))
            for style_name in ("Dialog.TButton", "DialogButton.TButton"):
                self._style.configure(style_name, padding=pad(18, 10))
            self._style.configure("TEntry", padding=pad(10, 8))
            self._style.configure("TCombobox", padding=pad(10, 8))
            for style_name in ("Icon.TButton", "IconDanger.TButton"):
                self._style.configure(style_name, padding=pad(3, 3))

        # Character-width is already font-relative; only pull it in when the
        # window is small so the three header buttons don't crowd the title.
        button_width = 10 if scale < 0.85 else self.header_button_width
        for button in (self.start_button, self.session_button, self.quit_button):
            if button is not None:
                button.configure(width=button_width)

    def _update_responsive_scale(self) -> None:
        self._resize_after_id = None
        if self.root is None:
            return

        scale = self._compute_responsive_scale()
        if abs(scale - self._responsive_scale) < SCALE_EPSILON:
            return

        self._responsive_scale = scale
        self._apply_scale(scale)

    def ui_stop(self) -> None:
        if self.root is None:
            return

        try:
            self.root.destroy()
        except tk.TclError:
            pass
        finally:
            self.root = None

    def ui_tick(self) -> None:
        if self.root is None:
            return

        self._update_status()
        self._update_players()
        self._update_log_tail()
        self._update_controls()

        try:
            self.root.update_idletasks()
            self.root.update()
        except tk.TclError:
            self._quit_requested = True

    def ui_should_quit(self) -> bool:
        return self._quit_requested

    def ui_start_requested(self) -> bool:
        if not self._start_requested:
            return False

        self._start_requested = False
        return True

    def ui_show_scores(self) -> None:
        # Scoreboard is already visible in the player list.
        return

    def ui_show_end_message(self) -> None:
        return

    def ui_stop_server_requested(self) -> bool:
        if not self._stop_server_requested:
            return False

        self._stop_server_requested = False
        return True

    def ui_fatal_error(self, message: str) -> None:
        get_logger().error(message)
        if self.root is not None:
            messagebox.showerror("Server error", message, parent=self.root)

    ##################
    # widget construction
    ##################

    def _setup_global_tk_scaling(self) -> None:
        assert self.root is not None

        # Makes Tk's internal/default widgets and dialogs larger.
        self.root.tk.call("tk", "scaling", self.ui_scale)

        # Make named Tk fonts large too. This helps ttk internals and dialogs.
        named_fonts = [
            "TkDefaultFont",
            "TkTextFont",
            "TkHeadingFont",
            "TkMenuFont",
            "TkTooltipFont",
            "TkFixedFont",
            "TkCaptionFont",
            "TkSmallCaptionFont",
            "TkIconFont",
        ]

        for name in named_fonts:
            try:
                font = tkfont.nametofont(name)
            except tk.TclError:
                continue

            actual = font.actual()
            old_size = int(actual.get("size", self.font_size))

            if old_size < 0:
                old_size = abs(old_size)

            font.configure(size=max(self.font_size, old_size))

    def _resolve_font_family(
        self,
        candidates: list[str],
        *,
        default_named: str,
        fallback: str,
    ) -> str:
        """Return the first available family, preferring scalable (antialiased)
        ones. Falls back to the platform's default named font (always a nice
        antialiased family) and finally to ``fallback``.
        """
        try:
            available = set(tkfont.families())
        except tk.TclError:
            available = set()

        for family in candidates:
            if family in available:
                return family

        try:
            return tkfont.nametofont(default_named).actual("family")
        except tk.TclError:
            return fallback

    def _setup_fonts(self) -> None:
        # Pick scalable (TrueType/OpenType) families. Tk antialiases these
        # automatically; the old "helvetica"/"courier" aliases resolved to
        # non-antialiased X11 core bitmap fonts on Linux, which looked jagged.
        font_family = self._resolve_font_family(
            [
                "Segoe UI",        # Windows
                "Helvetica Neue",  # macOS
                "Noto Sans",
                "DejaVu Sans",
                "Liberation Sans",
                "Arial",
            ],
            default_named="TkDefaultFont",
            fallback="helvetica",
        )
        log_font_family = self._resolve_font_family(
            [
                "Cascadia Mono",   # Windows 11
                "Consolas",        # Windows
                "Menlo",           # macOS
                "DejaVu Sans Mono",
                "Liberation Mono",
                "Noto Sans Mono",
                "Courier New",
            ],
            default_named="TkFixedFont",
            fallback="courier",
        )

        # Initial sizes come from the same proportional table the resize handler
        # uses, so startup and resize stay perfectly consistent.
        sizes = self._scaled_font_sizes(self._responsive_scale)

        self.base_font = tkfont.Font(family=font_family, size=sizes["base"])
        self.title_font = tkfont.Font(
            family=font_family,
            size=sizes["title"],
            weight="bold",
        )
        self.large_font = tkfont.Font(
            family=font_family,
            size=sizes["large"],
            weight="bold",
        )
        self.small_font = tkfont.Font(
            family=font_family,
            size=sizes["small"],
        )
        self.log_font = tkfont.Font(
            family=log_font_family,
            size=sizes["log"],
        )

        style = ttk.Style()
        self._style = style

        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            ".",
            font=self.base_font,
            background=self.bg,
            foreground=self.text_fg,
        )

        style.configure(
            "TFrame",
            background=self.bg,
        )

        style.configure(
            "Header.TFrame",
            background=self.header_bg,
        )

        style.configure(
            "TLabel",
            font=self.base_font,
            background=self.bg,
            foreground=self.text_fg,
        )

        style.configure(
            "Title.TLabel",
            font=self.title_font,
            background=self.header_bg,
            foreground=self.header_fg,
        )

        style.configure(
            "Footer.TLabel",
            font=self.small_font,
            background=self.bg,
            foreground=self.muted_fg,
        )

        style.configure(
            "Card.TFrame",
            background=self.panel_bg,
            relief="solid",
            borderwidth=1,
        )

        style.configure(
            "CardTitle.TLabel",
            font=self.small_font,
            background=self.panel_bg,
            foreground=self.muted_fg,
        )

        style.configure(
            "CardValue.TLabel",
            font=self.large_font,
            background=self.panel_bg,
            foreground=self.text_fg,
        )

        style.configure(
            "Panel.TLabelframe",
            background=self.bg,
            foreground=self.text_fg,
            borderwidth=1,
            relief="solid",
        )

        style.configure(
            "Panel.TLabelframe.Label",
            font=self.large_font,
            background=self.bg,
            foreground=self.header_bg,
        )

        style.configure(
            "TButton",
            font=self.base_font,
            padding=(18, 10),
        )

        # Neutral blue header/action button.
        style.configure(
            "Session.TButton",
            font=self.large_font,
            padding=(22, 12),
            background=self.accent,
            foreground="#ffffff",
            bordercolor=self.accent,
            lightcolor=self.accent,
            darkcolor=self.accent,
            focusthickness=1,
            focuscolor=self.accent,
        )
        style.map(
            "Session.TButton",
            background=[
                ("disabled", "#9ca3af"),
                ("pressed", self.accent_hover),
                ("active", self.accent_hover),
                ("!disabled", self.accent),
            ],
            foreground=[
                ("disabled", "#e5e7eb"),
                ("!disabled", "#ffffff"),
            ],
            bordercolor=[
                ("disabled", "#9ca3af"),
                ("pressed", self.accent_hover),
                ("active", self.accent_hover),
                ("!disabled", self.accent),
            ],
            lightcolor=[
                ("disabled", "#9ca3af"),
                ("pressed", self.accent_hover),
                ("active", self.accent_hover),
                ("!disabled", self.accent),
            ],
            darkcolor=[
                ("disabled", "#9ca3af"),
                ("pressed", self.accent_hover),
                ("active", self.accent_hover),
                ("!disabled", self.accent),
            ],
        )

        # Green start/apply button.
        style.configure(
            "Start.TButton",
            font=self.large_font,
            padding=(22, 12),
            background=self.start_bg,
            foreground="#ffffff",
            bordercolor=self.start_bg,
            lightcolor=self.start_bg,
            darkcolor=self.start_bg,
            focusthickness=1,
            focuscolor=self.start_bg,
        )
        style.map(
            "Start.TButton",
            background=[
                ("disabled", "#9ca3af"),
                ("pressed", self.start_hover),
                ("active", self.start_hover),
                ("!disabled", self.start_bg),
            ],
            foreground=[
                ("disabled", "#e5e7eb"),
                ("!disabled", "#ffffff"),
            ],
            bordercolor=[
                ("disabled", "#9ca3af"),
                ("pressed", self.start_hover),
                ("active", self.start_hover),
                ("!disabled", self.start_bg),
            ],
            lightcolor=[
                ("disabled", "#9ca3af"),
                ("pressed", self.start_hover),
                ("active", self.start_hover),
                ("!disabled", self.start_bg),
            ],
            darkcolor=[
                ("disabled", "#9ca3af"),
                ("pressed", self.start_hover),
                ("active", self.start_hover),
                ("!disabled", self.start_bg),
            ],
        )

        # Red quit button.
        style.configure(
            "Quit.TButton",
            font=self.large_font,
            padding=(22, 12),
            background=self.quit_bg,
            foreground="#ffffff",
            bordercolor=self.quit_bg,
            lightcolor=self.quit_bg,
            darkcolor=self.quit_bg,
            focusthickness=1,
            focuscolor=self.quit_bg,
        )
        style.map(
            "Quit.TButton",
            background=[
                ("pressed", self.quit_hover),
                ("active", self.quit_hover),
                ("!disabled", self.quit_bg),
            ],
            foreground=[
                ("!disabled", "#ffffff"),
            ],
            bordercolor=[
                ("pressed", self.quit_hover),
                ("active", self.quit_hover),
                ("!disabled", self.quit_bg),
            ],
            lightcolor=[
                ("pressed", self.quit_hover),
                ("active", self.quit_hover),
                ("!disabled", self.quit_bg),
            ],
            darkcolor=[
                ("pressed", self.quit_hover),
                ("active", self.quit_hover),
                ("!disabled", self.quit_bg),
            ],
        )

        # Neutral dialog button.
        style.configure(
            "Dialog.TButton",
            font=self.base_font,
            padding=(18, 10),
            background="#e5e7eb",
            foreground=self.text_fg,
            bordercolor="#cbd5e1",
            lightcolor="#e5e7eb",
            darkcolor="#cbd5e1",
        )
        style.map(
            "Dialog.TButton",
            background=[
                ("pressed", "#cbd5e1"),
                ("active", "#d1d5db"),
                ("!disabled", "#e5e7eb"),
            ],
            foreground=[
                ("!disabled", self.text_fg),
            ],
            bordercolor=[
                ("pressed", "#94a3b8"),
                ("active", "#94a3b8"),
                ("!disabled", "#cbd5e1"),
            ],
        )

        style.configure(
            "TEntry",
            font=self.base_font,
            padding=(10, 8),
        )

        style.configure(
            "TCombobox",
            font=self.base_font,
            padding=(10, 8),
        )

        style.configure(
            "TCheckbutton",
            font=self.base_font,
            background=self.bg,
            foreground=self.text_fg,
        )

        style.configure(
            "Dialog.TFrame",
            background=self.bg,
        )

        style.configure(
            "DialogTitle.TLabel",
            font=self.title_font,
            background=self.bg,
            foreground=self.header_bg,
        )

        style.configure(
            "HeaderButton.TButton",
            font=self.large_font,
            padding=(22, 12),
            background=self.accent,
            foreground="#ffffff",
            bordercolor=self.accent,
            focusthickness=2,
            focuscolor=self.accent,
        )
        style.map(
            "HeaderButton.TButton",
            background=[
                ("disabled", "#9ca3af"),
                ("active", self.accent_hover),
                ("pressed", self.accent_hover),
            ],
            foreground=[
                ("disabled", "#e5e7eb"),
                ("active", "#ffffff"),
                ("pressed", "#ffffff"),
            ],
        )

        style.configure(
            "DialogButton.TButton",
            font=self.base_font,
            padding=(18, 10),
        )

        style.configure(
            "Icon.TButton",
            padding=(3, 3),
            background="#374151",
            foreground="#ffffff",
            bordercolor="#374151",
            lightcolor="#374151",
            darkcolor="#374151",
        )
        style.map(
            "Icon.TButton",
            background=[
                ("pressed", "#111827"),
                ("active", "#1f2937"),
                ("!disabled", "#374151"),
            ],
            bordercolor=[
                ("pressed", "#111827"),
                ("active", "#1f2937"),
                ("!disabled", "#374151"),
            ],
            lightcolor=[
                ("pressed", "#111827"),
                ("active", "#1f2937"),
                ("!disabled", "#374151"),
            ],
            darkcolor=[
                ("pressed", "#111827"),
                ("active", "#1f2937"),
                ("!disabled", "#374151"),
            ],
        )

        style.configure(
            "IconDanger.TButton",
            padding=(3, 3),
            background=self.quit_bg,
            foreground="#ffffff",
            bordercolor=self.quit_bg,
            lightcolor=self.quit_bg,
            darkcolor=self.quit_bg,
        )
        style.map(
            "IconDanger.TButton",
            background=[
                ("pressed", self.quit_hover),
                ("active", self.quit_hover),
                ("!disabled", self.quit_bg),
            ],
            bordercolor=[
                ("pressed", self.quit_hover),
                ("active", self.quit_hover),
                ("!disabled", self.quit_bg),
            ],
            lightcolor=[
                ("pressed", self.quit_hover),
                ("active", self.quit_hover),
                ("!disabled", self.quit_bg),
            ],
            darkcolor=[
                ("pressed", self.quit_hover),
                ("active", self.quit_hover),
                ("!disabled", self.quit_bg),
            ],
        )

    def _build_widgets(self) -> None:
        assert self.root is not None

        self.state_var = tk.StringVar(value="-")
        self.players_var = tk.StringVar(value="0")
        self.rounds_var = tk.StringVar(value="0")
        self.ping_var = tk.StringVar(value="-")
        self.footer_var = tk.StringVar(value="")

        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)

        header = ttk.Frame(outer, style="Header.TFrame", padding=(14, 10))
        header.pack(fill=tk.X)

        title = ttk.Label(
            header,
            text="LANIBOMBERS SERVER",
            style="Title.TLabel",
        )
        title.pack(side=tk.LEFT)

        button_row = ttk.Frame(header, style="Header.TFrame")
        button_row.pack(side=tk.RIGHT)

        self.start_button = ttk.Button(
            button_row,
            text="Start game",
            command=self._on_start,
            style="Start.TButton",
            width=self.header_button_width,
        )
        self.start_button.pack(side=tk.LEFT, padx=(0, 12))

        self.session_button = ttk.Button(
            button_row,
            text="Session",
            command=self._open_session_editor,
            style="Session.TButton",
            width=self.header_button_width,
        )
        self.session_button.pack(side=tk.LEFT, padx=(0, 12))

        self.quit_button = ttk.Button(
            button_row,
            text="Quit",
            command=self._on_stop_or_quit,
            style="Quit.TButton",
            width=self.header_button_width,
        )
        self.quit_button.pack(side=tk.LEFT, padx=(0, 12))

        status = ttk.Frame(outer)
        status.pack(fill=tk.X, pady=(12, 10))

        self._make_status_card(status, "State", self.state_var).grid(
            row=0, column=0, sticky="nsew", padx=(0, 12)
        )
        self._make_status_card(status, "Players", self.players_var).grid(
            row=0, column=1, sticky="nsew", padx=(0, 12)
        )
        self._make_status_card(status, "Rounds left", self.rounds_var).grid(
            row=0, column=2, sticky="nsew", padx=(0, 12)
        )
        self._make_status_card(status, "Ping / Pong", self.ping_var).grid(
            row=0, column=3, sticky="nsew"
        )

        for col in range(4):
            status.columnconfigure(col, weight=1)

        main = ttk.PanedWindow(outer, orient=tk.VERTICAL)
        main.pack(fill=tk.BOTH, expand=True)

        players_frame = ttk.LabelFrame(
            main,
            text="Players / Scoreboard",
            padding=10,
            style="Panel.TLabelframe",
        )
        log_frame = ttk.LabelFrame(
            main,
            text=f"Log file: {self.log_path}",
            padding=10,
            style="Panel.TLabelframe",
        )

        main.add(players_frame, weight=1)
        main.add(log_frame, weight=3)

        canvas = tk.Canvas(
            players_frame,
            height=8 * self.base_font.metrics("linespace"),
            bg=self.panel_bg,
            highlightthickness=1,
            highlightbackground=self.panel_border,
            borderwidth=0,
        )
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar = ttk.Scrollbar(players_frame, orient=tk.VERTICAL, command=canvas.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.configure(yscrollcommand=scrollbar.set)

        rows = ttk.Frame(canvas)
        rows_window = canvas.create_window((0, 0), window=rows, anchor="nw")
        rows.bind(
            "<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.bind(
            "<Configure>", lambda event: canvas.itemconfigure(rows_window, width=event.width)
        )
        rows.columnconfigure(0, weight=1)
        self.players_canvas = canvas
        self.players_rows = rows

        self.log_text = tk.Text(
            log_frame,
            height=12,
            wrap=tk.WORD,
            font=self.log_font,
            state=tk.DISABLED,
            bg=self.log_bg,
            fg=self.text_fg,
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=self.panel_border,
            borderwidth=0,
            padx=12,
            pady=10,
            insertbackground=self.text_fg,
        )
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        log_scroll = ttk.Scrollbar(
            log_frame,
            orient=tk.VERTICAL,
            command=self.log_text.yview,
        )
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.log_text.config(yscrollcommand=log_scroll.set)

        footer = ttk.Label(
            outer,
            textvariable=self.footer_var,
            anchor="w",
            padding=(0, 8, 0, 0),
            style="Footer.TLabel",
        )
        footer.pack(fill=tk.X)

    def _make_status_card(
        self,
        parent: ttk.Frame,
        title: str,
        variable: tk.StringVar,
    ) -> ttk.Frame:
        card = ttk.Frame(parent, padding=(12, 8), style="Card.TFrame")

        title_label = ttk.Label(
            card,
            text=title,
            style="CardTitle.TLabel",
        )
        title_label.pack(anchor="w")

        value_label = ttk.Label(
            card,
            textvariable=variable,
            style="CardValue.TLabel",
        )
        value_label.pack(anchor="w", pady=(4, 0))

        return card

    ##################
    # session editor
    ##################

    def _load_session_config_dict(self, path: Path) -> dict[str, Any]:
        if not path.exists():
            return self._default_session_config_dict()

        try:
            with path.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
        except (OSError, yaml.YAMLError):
            return self._default_session_config_dict()

        if not isinstance(data, dict):
            return self._default_session_config_dict()

        return self._normalize_session_config_dict(data)

    def _default_session_config_dict(self) -> dict[str, Any]:
        return {
            "starting_money": getattr(self.session, "starting_money", 500),
            "floating_market": self.session.floating_market,
            "market_increment": self.session.market_increment,
            "banned_items": encode_banned_items(self.session.banned_items),
            **asdict(self.session.market_parameters),
            "damage_multiplier": getattr(self.session, "damage_multiplier", 1.0),
            "speed_multiplier": getattr(self.session, "speed_multiplier", 1.0),
            "spawn_type": SpawnType(getattr(self.session, "spawn_type", SpawnType.EDGES)),
            "scoring_type": self.session.scoring_type,
            "count_monster_kills": self.session.count_monster_kills,
            **{key: getattr(self.session, key) for key in COMBO_WEIGHT_LABELS},
            "round_time": int(getattr(self.session, "round_time", 60)),
            "plant_cooldown": self.session.plant_cooldown,
            "reset_plant_cooldown_on_switch": self.session.reset_plant_cooldown_on_switch,
            "money_inject": int(getattr(self.session, "money_inject", 500)),
            "death_penalty": self.session.death_penalty,
            "maps": [],
        }

    def _normalize_session_config_dict(self, data: dict[str, Any]) -> dict[str, Any]:
        config = copy.deepcopy(data)

        config.setdefault("starting_money", 500)
        config.setdefault("damage_multiplier", 1.0)
        config.setdefault("speed_multiplier", 1.0)
        config.setdefault("spawn_type", SpawnType.EDGES)
        config.setdefault("scoring_type", ScoringType.SURVIVAL)
        config.setdefault("round_time", 60)
        config.setdefault("money_inject", 500)
        config.setdefault("maps", [])

        config["starting_money"] = int(config["starting_money"])
        config["floating_market"] = MarketType.from_config(
            config.get("floating_market", MarketType.STATIC)
        )
        config.update(asdict(MarketParameters.from_config(config)))
        config["market_increment"] = parse_market_increment(config.get("market_increment", 1))
        if "banned_items" in config:
            config["banned_items"] = encode_banned_items(parse_banned_items(config))
        config["damage_multiplier"] = float(config["damage_multiplier"])
        config["speed_multiplier"] = float(config["speed_multiplier"])
        spawn_type = config["spawn_type"]
        if isinstance(spawn_type, str):
            spawn_type = spawn_type.removeprefix("SpawnType.")
            config["spawn_type"] = SpawnType[spawn_type]
        else:
            config["spawn_type"] = SpawnType(spawn_type)
        config["scoring_type"] = ScoringType(config["scoring_type"])
        config["count_monster_kills"] = bool(config.get("count_monster_kills", True))
        for key in COMBO_WEIGHT_LABELS:
            config[key] = float(config.get(key, 1.0))
        config["round_time"] = int(config["round_time"])
        config["plant_cooldown"] = parse_plant_cooldown(config.get("plant_cooldown", 0.0))
        config["reset_plant_cooldown_on_switch"] = parse_reset_plant_cooldown_on_switch(
            config.get("reset_plant_cooldown_on_switch", False)
        )
        config["money_inject"] = int(config["money_inject"])
        config["death_penalty"] = parse_death_penalty(config.get("death_penalty", DEFAULT_DEATH_PENALTY))

        if not isinstance(config["maps"], list):
            config["maps"] = []

        return config

    def _open_session_editor(self) -> None:
        if self.root is None:
            return

        state = self.state_machine.get_state()
        if state.name != "STOPPED":
            return

        win = tk.Toplevel(self.root)
        win.title("Session Setup")
        self._set_dialog_geometry(win, min_width=960, min_height=820)
        win.transient(self.root)
        win.grab_set()
        win.configure(bg=self.bg)

        try:
            win.tk.call("tk", "scaling", self.ui_scale)
        except tk.TclError:
            pass

        container = ttk.Frame(win, padding=24, style="Dialog.TFrame")
        container.pack(fill=tk.BOTH, expand=True)

        title = ttk.Label(
            container,
            text="Session Setup",
            style="DialogTitle.TLabel",
        )
        title.pack(anchor="w", pady=(0, 16))

        content_area = ttk.Frame(container, style="Dialog.TFrame")
        content_area.pack(fill=tk.BOTH, expand=True)

        content_canvas = tk.Canvas(
            content_area,
            bg=self.bg,
            highlightthickness=0,
            borderwidth=0,
        )
        content_scrollbar = ttk.Scrollbar(
            content_area,
            orient=tk.VERTICAL,
            command=content_canvas.yview,
        )
        content_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        content_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        content_canvas.configure(yscrollcommand=content_scrollbar.set)

        scroll_content = ttk.Frame(content_canvas, style="Dialog.TFrame")
        content_window = content_canvas.create_window((0, 0), window=scroll_content, anchor="nw")

        def update_content_scroll_region(_event: object | None = None) -> None:
            content_canvas.configure(scrollregion=content_canvas.bbox("all"))

        def update_content_width(event: tk.Event) -> None:
            content_canvas.itemconfigure(content_window, width=event.width)

        def scroll_session_content(event: tk.Event) -> str:
            if event.delta:
                content_canvas.yview_scroll(-(event.delta // 120), "units")
            return "break"

        scroll_content.bind("<Configure>", update_content_scroll_region)
        content_canvas.bind("<Configure>", update_content_width)
        win.bind("<MouseWheel>", scroll_session_content)
        win.bind("<Button-4>", lambda _event: content_canvas.yview_scroll(-1, "units"))
        win.bind("<Button-5>", lambda _event: content_canvas.yview_scroll(1, "units"))

        form = ttk.Frame(scroll_content, style="Dialog.TFrame")
        form.pack(fill=tk.X)

        starting_money_var = tk.StringVar(
            value=str(self.session_config.get("starting_money", 500))
        )
        markets = {market.to_string(): market for market in MarketType}
        market_var = tk.StringVar(value=self.session_config["floating_market"].to_string())
        damage_multiplier_var = tk.StringVar(
            value=str(self.session_config.get("damage_multiplier", 1.0))
        )
        speed_multiplier_var = tk.StringVar(
            value=str(self.session_config.get("speed_multiplier", 1.0))
        )
        spawn_type_var = tk.StringVar(
            value=self.session_config.get("spawn_type", SpawnType.EDGES).to_string()
        )
        scoring_types = {scoring_type.to_string(): scoring_type for scoring_type in ScoringType}
        scoring_type_var = tk.StringVar(
            value=self.session_config.get("scoring_type", ScoringType.SURVIVAL).to_string()
        )
        round_time_var = tk.StringVar(
            value=str(self.session_config.get("round_time", 60))
        )
        plant_cooldown_var = tk.StringVar(value=str(self.session_config["plant_cooldown"]))
        reset_plant_cooldown_var = tk.BooleanVar(
            value=self.session_config["reset_plant_cooldown_on_switch"]
        )
        money_inject_var = tk.StringVar(
            value=str(self.session_config.get("money_inject", 500))
        )

        self._session_editor_row(form, 0, "Starting money", starting_money_var)
        market_form = ttk.Frame(form)
        market_form.grid(row=1, column=0, columnspan=2, sticky="ew")
        market_form.columnconfigure(1, weight=1)
        ttk.Label(market_form, text="Market type").grid(
            row=0, column=0, sticky="w", pady=8, padx=(0, 16)
        )
        ttk.Combobox(
            market_form, textvariable=market_var, values=list(markets),
            state="readonly", width=20, font=self.base_font,
        ).grid(row=0, column=1, sticky="ew", pady=8)
        market_vars = {}
        market_rows = {}
        for row, (market, fields) in enumerate(MARKET_FIELDS.items(), start=1):
            panel = ttk.Frame(market_form)
            panel.grid(row=row, column=0, columnspan=2, sticky="ew")
            panel.columnconfigure(1, weight=1)
            market_rows[market] = panel
            for index, (key, label) in enumerate(fields.items()):
                if isinstance(self.session_config[key], bool):
                    value = tk.BooleanVar(value=self.session_config[key])
                    ttk.Checkbutton(panel, text=label, variable=value).grid(
                        row=index, column=1, sticky="w", pady=8
                    )
                else:
                    value = tk.StringVar(value=str(self.session_config[key]))
                    self._session_editor_row(panel, index, label, value)
                market_vars[key] = value

        def update_market_visibility(*_args: str) -> None:
            for market, panel in market_rows.items():
                if markets[market_var.get()] == market:
                    panel.grid()
                else:
                    panel.grid_remove()

        market_var.trace_add("write", update_market_visibility)
        update_market_visibility()

        self._session_editor_row(form, 2, "Damage multiplier", damage_multiplier_var)
        self._session_editor_row(form, 3, "Speed multiplier", speed_multiplier_var)

        ttk.Label(form, text="Spawn type").grid(
            row=4,
            column=0,
            sticky="w",
            pady=8,
            padx=(0, 16),
        )
        spawn_combo = ttk.Combobox(
            form,
            textvariable=spawn_type_var,
            values=[spawn_type.to_string() for spawn_type in SpawnType],
            state="readonly",
            width=20,
            font=self.base_font,
        )
        spawn_combo.grid(row=4, column=1, sticky="ew", pady=8)

        ttk.Label(form, text="Scoring type").grid(
            row=5, column=0, sticky="w", pady=8, padx=(0, 16)
        )
        ttk.Combobox(
            form,
            textvariable=scoring_type_var,
            values=list(scoring_types),
            state="readonly",
            width=20,
            font=self.base_font,
        ).grid(row=5, column=1, sticky="ew", pady=8)

        count_monster_kills_var = tk.BooleanVar(
            value=self.session_config.get("count_monster_kills", True)
        )
        ttk.Checkbutton(
            form, text="Count monster kills", variable=count_monster_kills_var
        ).grid(row=6, column=1, sticky="w", pady=8)

        weight_form = ttk.Frame(form)
        weight_form.grid(row=7, column=0, columnspan=2, sticky="ew")
        weight_form.columnconfigure(1, weight=1)
        weight_vars = {}
        for row, (key, label) in enumerate(COMBO_WEIGHT_LABELS.items()):
            value = tk.StringVar(value=str(self.session_config.get(key, 1.0)))
            weight_vars[key] = value
            self._session_editor_row(weight_form, row, label, value)

        def update_combo_weight_visibility(*_args: str) -> None:
            if scoring_types[scoring_type_var.get()] == ScoringType.COMBO:
                weight_form.grid()
            else:
                weight_form.grid_remove()

        scoring_type_var.trace_add("write", update_combo_weight_visibility)
        update_combo_weight_visibility()

        self._session_editor_row(form, 8, "Round time", round_time_var)
        self._session_editor_row(form, 9, "Money after each round", money_inject_var)
        fraction = self.session_config["death_penalty"]
        death_penalty_enabled = tk.BooleanVar(value=fraction is not None)
        death_penalty_var = tk.StringVar(value=str(DEFAULT_DEATH_PENALTY if fraction is None else fraction))
        ttk.Checkbutton(
            form, text="Death penalty", variable=death_penalty_enabled
        ).grid(row=10, column=1, sticky="w", pady=8)
        penalty_form = ttk.Frame(form)
        penalty_form.grid(row=11, column=0, columnspan=2, sticky="ew")
        penalty_form.columnconfigure(1, weight=1)
        self._session_editor_row(penalty_form, 0, "Money kept on death (0–1)", death_penalty_var)

        def update_death_penalty_visibility(*_args: str) -> None:
            if death_penalty_enabled.get():
                penalty_form.grid()
            else:
                penalty_form.grid_remove()

        death_penalty_enabled.trace_add("write", update_death_penalty_visibility)
        update_death_penalty_visibility()

        banned_items = set(parse_banned_items(self.session_config))

        def open_banned_items() -> None:
            dialog = tk.Toplevel(win)
            dialog.title("Ban weapons")
            dialog.transient(win)
            rows = ttk.Frame(dialog, padding=16)
            rows.pack(fill=tk.BOTH, expand=True)

            def toggle(item: ItemType, button: ttk.Button) -> None:
                banned_items.symmetric_difference_update({item})
                button.configure(text="Unban" if item in banned_items else "Ban")

            for index, item in enumerate(SHOP_ITEMS):
                row, column = divmod(index, 2)
                ttk.Label(rows, text=get_item_name(item)).grid(
                    row=row, column=column * 2, padx=(12, 8), sticky="w"
                )
                button = ttk.Button(rows, text="Unban" if item in banned_items else "Ban")
                button.configure(command=lambda item=item, button=button: toggle(item, button))
                button.grid(row=row, column=column * 2 + 1, pady=2, sticky="ew")
            ttk.Button(dialog, text="Done", command=dialog.destroy).pack(pady=(0, 12))
            dialog.grab_set()
            dialog.wait_window()
            win.grab_set()

        ttk.Button(form, text="Ban weapons", command=open_banned_items).grid(
            row=12, column=1, sticky="w", pady=8
        )
        self._session_editor_row(form, 13, "Plant cooldown (s)", plant_cooldown_var)
        ttk.Checkbutton(
            form, text="Reset plant cooldown on weapon switch", variable=reset_plant_cooldown_var
        ).grid(row=14, column=1, sticky="w", pady=8)

        form.columnconfigure(1, weight=1)

        maps_getter, maps_setter = self._build_maps_editor(
            parent=scroll_content,
            initial_maps=self.session_config.get("maps", []),
        )

        button_row = ttk.Frame(container)
        button_row.pack(fill=tk.X, pady=(10, 0))

        status_var = tk.StringVar(value="")
        status_label = ttk.Label(
            container,
            textvariable=status_var,
            style="Footer.TLabel",
            anchor="w",
        )
        status_label.pack(fill=tk.X, pady=(8, 0))

        def collect_config() -> Optional[dict[str, Any]]:
            try:
                maps = maps_getter()

                config = {
                    "starting_money": int(starting_money_var.get()),
                    "floating_market": markets[market_var.get()],
                    "banned_items": encode_banned_items(banned_items),
                    **{key: value.get() for key, value in market_vars.items()},
                    "damage_multiplier": float(damage_multiplier_var.get()),
                    "speed_multiplier": float(speed_multiplier_var.get()),
                    "spawn_type": SpawnType.from_string(spawn_type_var.get()),
                    "scoring_type": scoring_types[scoring_type_var.get()],
                    "count_monster_kills": count_monster_kills_var.get(),
                    **{key: float(value.get()) for key, value in weight_vars.items()},
                    "round_time": int(round_time_var.get()),
                    "plant_cooldown": plant_cooldown_var.get(),
                    "reset_plant_cooldown_on_switch": reset_plant_cooldown_var.get(),
                    "money_inject": int(money_inject_var.get()),
                    "death_penalty": float(death_penalty_var.get()) if death_penalty_enabled.get() else None,
                    "maps": maps,
                }
                return self._normalize_session_config_dict(config)

            except Exception:
                status_var.set("Invalid session setup.")
                return None

        def apply_clicked() -> None:
            config = collect_config()
            if config is None:
                return

            if self._apply_session_config(config):
                status_var.set("Applied session changes in memory.")
                self.footer_var.set("Session changes applied in memory.")

        def save_clicked() -> None:
            config = collect_config()
            if config is None:
                return

            filename = self._ask_filename_big(
                title="Save session YAML",
                mode="save",
                initialdir=self.session_path.parent,
                initialfile="session.yaml",
                patterns=("*.yaml", "*.yml"),
                default_extension=".yaml",
            )
            if not filename:
                return

            try:
                self._write_session_config(Path(filename), config)
            except OSError as exc:
                messagebox.showerror("Save failed", str(exc), parent=win)
                return

            status_var.set(f"Saved to {filename}")

        def load_clicked() -> None:
            filename = self._ask_filename_big(
                title="Load session YAML",
                mode="open",
                initialdir=self.session_path.parent,
                patterns=("*.yaml", "*.yml"),
            )
            if not filename:
                return

            try:
                config = self._load_session_config_dict(Path(filename))
            except ValueLimitError as exc:
                get_logger().warning("Ignored session configuration: %s", exc)
                return

            self.session_config = config
            banned_items.clear()
            banned_items.update(parse_banned_items(config))

            starting_money_var.set(str(config["starting_money"]))
            market_var.set(config["floating_market"].to_string())
            for key, value in market_vars.items():
                value.set(config[key])
            damage_multiplier_var.set(str(config["damage_multiplier"]))
            speed_multiplier_var.set(str(config["speed_multiplier"]))
            spawn_type_var.set(config["spawn_type"].to_string())
            scoring_type_var.set(config["scoring_type"].to_string())
            count_monster_kills_var.set(config["count_monster_kills"])
            for key, value in weight_vars.items():
                value.set(str(config[key]))
            round_time_var.set(str(config["round_time"]))
            plant_cooldown_var.set(str(config["plant_cooldown"]))
            reset_plant_cooldown_var.set(config["reset_plant_cooldown_on_switch"])
            money_inject_var.set(str(config["money_inject"]))
            fraction = config["death_penalty"]
            death_penalty_var.set(str(DEFAULT_DEATH_PENALTY if fraction is None else fraction))
            death_penalty_enabled.set(fraction is not None)

            maps_setter(config.get("maps", []))

            if self._apply_session_config(config):
                status_var.set(f"Loaded and applied {filename}")

        def apply_ok_clicked() -> None:
            apply_clicked()
            if status_var.get().startswith("Applied"):
                win.destroy()

        apply_button = ttk.Button(
            button_row,
            text="Apply",
            command=apply_ok_clicked,
            style="Start.TButton",
            width=self.dialog_button_width,
        )
        apply_button.pack(side=tk.LEFT, padx=(0, 12))

        save_button = ttk.Button(
            button_row,
            text="Save As...",
            command=save_clicked,
            style="Dialog.TButton",
            width=self.dialog_button_width,
        )
        save_button.pack(side=tk.LEFT, padx=(0, 12))

        load_button = ttk.Button(
            button_row,
            text="Load YAML...",
            command=load_clicked,
            style="Dialog.TButton",
            width=self.dialog_button_width,
        )
        load_button.pack(side=tk.LEFT, padx=(0, 12))

        close_button = ttk.Button(
            button_row,
            text="Cancel",
            command=win.destroy,
            style="Dialog.TButton",
            width=self.dialog_button_width,
        )
        close_button.pack(side=tk.RIGHT)

    def _session_editor_row(
        self,
        parent: ttk.Frame,
        row: int,
        label: str,
        variable: tk.StringVar,
    ) -> None:
        ttk.Label(parent, text=label).grid(
            row=row,
            column=0,
            sticky="w",
            pady=8,
            padx=(0, 16),
        )

        entry = ttk.Entry(
            parent,
            textvariable=variable,
            font=self.base_font,
        )
        entry.grid(row=row, column=1, sticky="ew", pady=8)

    def _session_editor_bool_row(
        self,
        parent: ttk.Frame,
        row: int,
        label: str,
        variable: tk.StringVar,
    ) -> None:
        ttk.Label(parent, text=label).grid(
            row=row,
            column=0,
            sticky="w",
            pady=8,
            padx=(0, 16),
        )

        combo = ttk.Combobox(
            parent,
            textvariable=variable,
            values=["No", "Yes"],
            state="readonly",
            width=20,
            font=self.base_font,
        )
        combo.grid(row=row, column=1, sticky="ew", pady=8)

    def _discover_map_files_for_editor(self) -> list[str]:
        """
        Discover available map files for the Tk session editor.

        Random Map comes first, followed by .MNE and .MNL files.
        """
        maps_dir = resource_path("assets/maps")

        files = sorted(p.name for p in maps_dir.glob("*.MNE"))
        files.extend(sorted(p.name for p in maps_dir.glob("*.MNL")))

        return ["RANDOM", *files]

    def _map_display_name(self, file_name: str) -> str:
        if file_name == "RANDOM":
            return "Random Map"
        return file_name

    def _normalize_random_params(self, data: dict[str, Any]) -> dict[str, Any]:
        params = copy.deepcopy(DEFAULT_RANDOM_PARAMS)

        for key in params:
            if key in data:
                params[key] = data[key]

        if "feature_size" in data and "feature_sizes" not in data:
            params["feature_sizes"] = [data["feature_size"]]

        feature_sizes = params.get("feature_sizes", [20, 5])
        if not isinstance(feature_sizes, list):
            feature_sizes = [int(feature_sizes)]

        if len(feature_sizes) == 0:
            feature_sizes = [20]

        params["feature_sizes"] = [int(v) for v in feature_sizes]

        params["width"] = int(params["width"])
        params["height"] = int(params["height"])
        params["threshold"] = float(params["threshold"])
        params["min_treasure"] = int(params["min_treasure"])
        params["max_treasure"] = int(params["max_treasure"])
        params["min_tools"] = int(params["min_tools"])
        params["max_tools"] = int(params["max_tools"])
        params["max_rooms"] = int(params["max_rooms"])
        params["room_chance"] = float(params["room_chance"])

        return params

    def _normalize_map_entry_for_editor(self, entry: Any) -> dict[str, Any]:
        """
        Internal editor representation:
            {"file": "foo.MNE"}
            {"file": "RANDOM", "random_params": {...}}
        """
        if isinstance(entry, str):
            return {"file": entry}

        if isinstance(entry, dict):
            file_name = str(entry.get("file", "RANDOM"))

            if file_name == "RANDOM":
                return {
                    "file": "RANDOM",
                    "random_params": self._normalize_random_params(entry),
                }

            return {"file": file_name}

        return {"file": "RANDOM", "random_params": copy.deepcopy(DEFAULT_RANDOM_PARAMS)}

    def _map_entry_to_yaml_value(self, entry: dict[str, Any]) -> Any:
        """
        Convert editor map entry back to session.yaml format.

        Normal map:
            "foo.MNE"

        Random map:
            {"file": "RANDOM", ...random params...}
        """
        file_name = entry.get("file", "RANDOM")

        if file_name == "RANDOM":
            params = self._normalize_random_params(entry.get("random_params", {}))
            return {"file": "RANDOM", **params}

        return file_name

    def _map_entry_summary(self, entry: dict[str, Any]) -> str:
        file_name = entry.get("file", "RANDOM")

        if file_name != "RANDOM":
            return ""

        params = self._normalize_random_params(entry.get("random_params", {}))
        feature_sizes = params.get("feature_sizes", [])

        if len(feature_sizes) >= 2:
            feature_text = f"{feature_sizes[0]}, {feature_sizes[1]}"
        elif len(feature_sizes) == 1:
            feature_text = str(feature_sizes[0])
        else:
            feature_text = "-"

        return (
            f"{params['width']}x{params['height']}  "
            f"features={feature_text}  "
            f"threshold={params['threshold']:.2f}  "
            f"rooms={params['max_rooms']}"
        )

    def _open_map_entry_editor(
        self,
        entry: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        if self.root is None:
            return None

        map_files = self._discover_map_files_for_editor()

        result: dict[str, Optional[dict[str, Any]]] = {"entry": None}

        win = tk.Toplevel(self.root)
        win.title("Edit map")
        self._set_dialog_geometry(win, min_width=650, min_height=480)
        win.transient(self.root)
        win.grab_set()
        win.configure(bg=self.bg)

        container = ttk.Frame(win, padding=24, style="Dialog.TFrame")
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            container,
            text="Edit Map",
            style="DialogTitle.TLabel",
        ).pack(anchor="w", pady=(0, 16))

        form = ttk.Frame(container)
        form.pack(fill=tk.X)

        current_file = str(entry.get("file", "RANDOM"))
        if current_file not in map_files:
            current_file = "RANDOM"

        map_name_to_file = {self._map_display_name(name): name for name in map_files}
        file_to_map_name = {name: self._map_display_name(name) for name in map_files}

        map_var = tk.StringVar(value=file_to_map_name[current_file])

        ttk.Label(form, text="Map").grid(
            row=0,
            column=0,
            sticky="w",
            pady=8,
            padx=(0, 16),
        )

        map_combo = ttk.Combobox(
            form,
            textvariable=map_var,
            values=[file_to_map_name[name] for name in map_files],
            state="readonly",
            width=30,
            height=10,
            font=self.base_font,
        )
        map_combo.grid(row=0, column=1, sticky="ew", pady=8)

        params = self._normalize_random_params(entry.get("random_params", {}))

        width_var = tk.StringVar(value=str(params["width"]))
        height_var = tk.StringVar(value=str(params["height"]))

        feature_sizes = params.get("feature_sizes", [20, 5])
        feature_1_var = tk.StringVar(value=str(feature_sizes[0] if len(feature_sizes) > 0 else 20))
        feature_2_var = tk.StringVar(value=str(feature_sizes[1] if len(feature_sizes) > 1 else 0))

        threshold_var = tk.StringVar(value=str(params["threshold"]))
        min_treasure_var = tk.StringVar(value=str(params["min_treasure"]))
        max_treasure_var = tk.StringVar(value=str(params["max_treasure"]))
        min_tools_var = tk.StringVar(value=str(params["min_tools"]))
        max_tools_var = tk.StringVar(value=str(params["max_tools"]))
        max_rooms_var = tk.StringVar(value=str(params["max_rooms"]))
        room_chance_var = tk.StringVar(value=str(params["room_chance"]))

        random_frame = ttk.LabelFrame(
            container,
            text="Random Map Options",
            padding=12,
            style="Panel.TLabelframe",
        )

        self._session_editor_row(random_frame, 0, "Width", width_var)
        self._session_editor_row(random_frame, 1, "Height", height_var)
        self._session_editor_row(random_frame, 2, "Feature Size 1", feature_1_var)
        self._session_editor_row(random_frame, 3, "Feature Size 2", feature_2_var)
        self._session_editor_row(random_frame, 4, "Threshold", threshold_var)
        self._session_editor_row(random_frame, 5, "Min Treasure", min_treasure_var)
        self._session_editor_row(random_frame, 6, "Max Treasure", max_treasure_var)
        self._session_editor_row(random_frame, 7, "Min Tools", min_tools_var)
        self._session_editor_row(random_frame, 8, "Max Tools", max_tools_var)
        self._session_editor_row(random_frame, 9, "Max Rooms", max_rooms_var)
        self._session_editor_row(random_frame, 10, "Room Chance", room_chance_var)

        random_frame.columnconfigure(1, weight=1)
        form.columnconfigure(1, weight=1)

        def update_random_options_visibility(*_args: object) -> None:
            selected_file = map_name_to_file.get(map_var.get(), "RANDOM")

            if selected_file == "RANDOM":
                if not random_frame.winfo_ismapped():
                    random_frame.pack(fill=tk.BOTH, expand=True, pady=(20, 12))
            else:
                if random_frame.winfo_ismapped():
                    random_frame.pack_forget()

        map_combo.bind("<<ComboboxSelected>>", update_random_options_visibility)
        update_random_options_visibility()

        status_var = tk.StringVar(value="")
        status_label = ttk.Label(
            container,
            textvariable=status_var,
            style="Footer.TLabel",
            anchor="w",
        )
        status_label.pack(fill=tk.X, pady=(8, 0))

        def collect_entry() -> Optional[dict[str, Any]]:
            selected_file = map_name_to_file.get(map_var.get(), "RANDOM")

            if selected_file != "RANDOM":
                return {"file": selected_file}

            try:
                feature_1 = int(feature_1_var.get())
                feature_2 = int(feature_2_var.get())

                feature_sizes = [feature_1]
                if feature_2 > 0:
                    feature_sizes.append(feature_2)

                random_params = {
                    "width": int(width_var.get()),
                    "height": int(height_var.get()),
                    "feature_sizes": feature_sizes,
                    "threshold": float(threshold_var.get()),
                    "min_treasure": int(min_treasure_var.get()),
                    "max_treasure": int(max_treasure_var.get()),
                    "min_tools": int(min_tools_var.get()),
                    "max_tools": int(max_tools_var.get()),
                    "max_rooms": int(max_rooms_var.get()),
                    "room_chance": float(room_chance_var.get()),
                }

                return {
                    "file": "RANDOM",
                    "random_params": self._normalize_random_params(random_params),
                }

            except Exception:
                status_var.set("Invalid random map values.")
                return None

        def save_and_close() -> None:
            edited = collect_entry()
            if edited is None:
                return

            result["entry"] = edited
            win.destroy()

        def cancel() -> None:
            result["entry"] = None
            win.destroy()

        button_row = ttk.Frame(container)
        button_row.pack(fill=tk.X, pady=(16, 0))

        ttk.Button(
            button_row,
            text="Save",
            command=save_and_close,
            style="Start.TButton",
            width=self.dialog_button_width,
        ).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Button(
            button_row,
            text="Cancel",
            command=cancel,
            style="Dialog.TButton",
            width=self.dialog_button_width,
        ).pack(side=tk.RIGHT)

        # Closing the edit-map window should save the map edit.
        win.protocol("WM_DELETE_WINDOW", save_and_close)

        win.wait_window()

        return result["entry"]

    def _load_icons(self) -> None:
        self._load_icon("add", "add.png")
        self._load_icon("copy", "copy.png")
        self._load_icon("down", "down.png")
        self._load_icon("edit", "edit.png")
        self._load_icon("remove", "remove.png")
        self._load_icon("up", "up.png")

    def _load_icon(self, name: str, filename: str) -> None:
        if self.root is None:
            return

        path = self.icon_dir / filename

        try:
            icon = tk.PhotoImage(file=str(path))
        except tk.TclError:
            # Missing/bad icon: fall back to text button.
            return

        self.icon_sources[name] = icon
        self.icons[name] = self._scaled_photo(icon, self._target_icon_px(self._responsive_scale))

    def _target_icon_px(self, scale: float) -> int:
        return max(10, round(ICON_BASE_PX * scale))

    def _scaled_photo(self, source: tk.PhotoImage, target_px: int) -> tk.PhotoImage:
        """Approximate ``target_px`` from ``source`` using Tk's integer-only
        ``zoom``/``subsample``. A small zoom-then-subsample combo lets us hit
        sizes between the coarse whole-number subsample steps.
        """
        size = max(1, source.width())

        if target_px >= size:
            factor = max(1, round(target_px / size))
            return source.zoom(factor, factor)

        best: Optional[tuple[float, int, int]] = None
        for zoom in (1, 2, 3):
            shrink = max(1, round(size * zoom / target_px))
            result_px = size * zoom / shrink
            error = abs(result_px - target_px)
            if best is None or error < best[0]:
                best = (error, zoom, shrink)

        assert best is not None
        _, zoom, shrink = best

        image = source
        if zoom > 1:
            image = image.zoom(zoom, zoom)
        if shrink > 1:
            image = image.subsample(shrink, shrink)
        return image

    def _rescale_icons(self, scale: float) -> None:
        """Rebuild the displayed icons for the given scale.

        Called when the maps editor is built so its row buttons match the
        current window size, like the fonts and paddings around them.
        """
        target_px = self._target_icon_px(scale)
        for name, source in self.icon_sources.items():
            self.icons[name] = self._scaled_photo(source, target_px)

    def _icon_button(
        self,
        parent: ttk.Frame,
        icon_name: str,
        fallback_text: str,
        command,
        *,
        style: str = "Dialog.TButton",
        width: int = 8,
    ) -> ttk.Button:
        icon = self.icons.get(icon_name)

        if icon is not None:
            return ttk.Button(
                parent,
                image=icon,
                command=command,
                style=style,
            )

        return ttk.Button(
            parent,
            text=fallback_text,
            command=command,
            style=style,
            width=width,
        )

    def _build_maps_editor(
        self,
        parent: ttk.Frame,
        initial_maps: list[Any],
    ):
        # Size the row icons to the current window before any button is built.
        self._rescale_icons(self._responsive_scale)

        map_entries: list[dict[str, Any]] = [
            self._normalize_map_entry_for_editor(entry) for entry in initial_maps
        ]

        if not map_entries:
            map_files = self._discover_map_files_for_editor()
            first = map_files[0] if map_files else "RANDOM"
            map_entries.append(self._normalize_map_entry_for_editor(first))

        maps_frame = ttk.LabelFrame(
            parent,
            text="Maps",
            padding=8,
            style="Panel.TLabelframe",
        )
        maps_frame.pack(fill=tk.X, pady=(12, 8))

        top_row = ttk.Frame(maps_frame)
        top_row.pack(fill=tk.X, pady=(0, 6))

        add_button = self._icon_button(
            top_row,
            "add",
            "Add map",
            command=lambda: None,
            style="Icon.TButton",
            width=self.dialog_button_width,
        )
        add_button.pack(side=tk.LEFT)

        canvas = tk.Canvas(
            maps_frame,
            bg=self.panel_bg,
            highlightthickness=1,
            highlightbackground=self.panel_border,
            borderwidth=0,
        )
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(
            maps_frame,
            orient=tk.VERTICAL,
            command=canvas.yview,
        )
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.configure(yscrollcommand=scrollbar.set)

        rows_frame = ttk.Frame(canvas)
        rows_window = canvas.create_window((0, 0), window=rows_frame, anchor="nw")

        def update_scroll_region(_event: object | None = None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))

        def update_window_width(event: tk.Event) -> None:
            canvas.itemconfigure(rows_window, width=event.width)

        rows_frame.bind("<Configure>", update_scroll_region)
        canvas.bind("<Configure>", update_window_width)

        def refresh_rows() -> None:
            for child in rows_frame.winfo_children():
                child.destroy()

            for index, entry in enumerate(map_entries):
                row = ttk.Frame(rows_frame, padding=(6, 4))
                row.pack(fill=tk.X, pady=(0, 3))

                number = ttk.Label(
                    row,
                    text=f"{index + 1:>2}.",
                    width=4,
                )
                number.pack(side=tk.LEFT, padx=(0, 8))

                name = ttk.Label(
                    row,
                    text=self._map_display_name(entry.get("file", "RANDOM")),
                    font=self.large_font,
                    width=22,
                )
                name.pack(side=tk.LEFT, padx=(0, 12))

                summary = ttk.Label(
                    row,
                    text=self._map_entry_summary(entry),
                    style="Footer.TLabel",
                )
                summary.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 12))

                edit_button = self._icon_button(
                    row,
                    "edit",
                    "Edit",
                    command=lambda i=index: edit_map(i),
                    style="Icon.TButton",
                    width=8,
                )
                edit_button.pack(side=tk.LEFT, padx=(0, 6))

                duplicate_button = self._icon_button(
                    row,
                    "copy",
                    "Copy",
                    command=lambda i=index: duplicate_map(i),
                    style="Icon.TButton",
                    width=8,
                )
                duplicate_button.pack(side=tk.LEFT, padx=(0, 6))

                up_button = self._icon_button(
                    row,
                    "up",
                    "Up",
                    command=lambda i=index: move_map(i, -1),
                    style="Icon.TButton",
                    width=6,
                )
                up_button.pack(side=tk.LEFT, padx=(0, 6))

                down_button = self._icon_button(
                    row,
                    "down",
                    "Down",
                    command=lambda i=index: move_map(i, 1),
                    style="Icon.TButton",
                    width=6,
                )
                down_button.pack(side=tk.LEFT, padx=(0, 6))

                remove_button = self._icon_button(
                    row,
                    "remove",
                    "Remove",
                    command=lambda i=index: remove_map(i),
                    style="IconDanger.TButton",
                    width=10,
                )
                remove_button.pack(side=tk.LEFT)

            rows_frame.update_idletasks()
            row_count = len(map_entries)
            row_height = max(1, (rows_frame.winfo_reqheight() + row_count - 1) // row_count)
            visible_rows = min(row_count, 8)
            canvas.configure(height=min(rows_frame.winfo_reqheight() + 2, visible_rows * row_height + 2))
            update_scroll_region()

        def add_map() -> None:
            if map_entries:
                new_entry = copy.deepcopy(map_entries[-1])
            else:
                map_files = self._discover_map_files_for_editor()
                first = map_files[0] if map_files else "RANDOM"
                new_entry = self._normalize_map_entry_for_editor(first)

            map_entries.append(new_entry)
            refresh_rows()
            edit_map(len(map_entries) - 1)

        def duplicate_map(index: int) -> None:
            if index < 0 or index >= len(map_entries):
                return

            map_entries.insert(index + 1, copy.deepcopy(map_entries[index]))
            refresh_rows()

        def remove_map(index: int) -> None:
            if index < 0 or index >= len(map_entries):
                return

            map_entries.pop(index)

            if not map_entries:
                map_files = self._discover_map_files_for_editor()
                first = map_files[0] if map_files else "RANDOM"
                map_entries.append(self._normalize_map_entry_for_editor(first))

            refresh_rows()

        def move_map(index: int, direction: int) -> None:
            new_index = index + direction

            if index < 0 or index >= len(map_entries):
                return

            if new_index < 0 or new_index >= len(map_entries):
                return

            map_entries[index], map_entries[new_index] = (
                map_entries[new_index],
                map_entries[index],
            )
            refresh_rows()

        def edit_map(index: int) -> None:
            if index < 0 or index >= len(map_entries):
                return

            edited = self._open_map_entry_editor(map_entries[index])
            if edited is None:
                return

            map_entries[index] = edited
            refresh_rows()

        def get_maps() -> list[Any]:
            return [self._map_entry_to_yaml_value(entry) for entry in map_entries]

        def set_maps(new_maps: list[Any]) -> None:
            map_entries.clear()
            map_entries.extend(
                self._normalize_map_entry_for_editor(entry) for entry in new_maps
            )

            if not map_entries:
                map_files = self._discover_map_files_for_editor()
                first = map_files[0] if map_files else "RANDOM"
                map_entries.append(self._normalize_map_entry_for_editor(first))

            refresh_rows()

        add_button.config(command=add_map)

        refresh_rows()

        return get_maps, set_maps

    def _apply_session_config(self, config: dict[str, Any]) -> bool:
        """
        Apply config to the live server by rebuilding self.session from a temporary YAML.

        This does not modify cfg/session.yaml.
        """
        config = self._normalize_session_config_dict(config)

        try:
            self._write_session_config(self.runtime_session_path, config)
        except OSError as exc:
            if self.root is not None:
                messagebox.showerror("Session apply failed", str(exc), parent=self.root)
            return False

        try:
            new_session = Session.parse_session(str(self.runtime_session_path))
        except ValueLimitError as exc:
            self.log(f"Ignored session configuration: {exc}")
            return False

        if not new_session.valid:
            if self.root is not None:
                messagebox.showerror(
                    "Session apply failed",
                    "The edited session did not parse as a valid session.",
                    parent=self.root,
                )
            return False

        self.session = new_session
        self.session_config = copy.deepcopy(config)

        try:
            self.rounds_left = self.session.rounds_left()
        except Exception:
            self.rounds_left = 0

        return True

    def _write_session_config(self, path: Path, config: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)

        with path.open("w", encoding="utf-8") as f:
            serializable_config = self._normalize_session_config_dict(config)
            serializable_config["spawn_type"] = int(serializable_config["spawn_type"])
            serializable_config["floating_market"] = int(serializable_config["floating_market"])
            serializable_config["scoring_type"] = int(serializable_config["scoring_type"])
            yaml.dump(
                serializable_config,
                f,
                default_flow_style=False,
                sort_keys=False,
            )

    ##################
    # callbacks
    ##################

    def _on_start(self) -> None:
        self._start_requested = True

    def _on_quit(self) -> None:
        self._quit_requested = True

    def _on_stop_or_quit(self) -> None:
        state = self.state_machine.get_state()

        if state.name == "STOPPED":
            self._quit_requested = True
        else:
            self._stop_server_requested = True

    ##################
    # updates
    ##################

    def _update_status(self) -> None:
        if (
            self.state_var is None
            or self.players_var is None
            or self.rounds_var is None
            or self.ping_var is None
            or self.footer_var is None
        ):
            return

        state = self.state_machine.get_state()

        self.state_var.set(state.name)
        self.players_var.set(str(len(self.players) + len(self.pending_players)))
        self.rounds_var.set(str(self.rounds_left))

        if self.average_ping >= 0:
            avg_ms = self.average_ping / 1e6
            ping_text = f"{self.ping_count}/{self.pong_count}, {avg_ms:.2f} ms"
        else:
            ping_text = f"{self.ping_count}/{self.pong_count}, avg -"

        self.ping_var.set(ping_text)
        self.footer_var.set(self._footer_text())

    def _update_players(self) -> None:
        canvas, rows = self.players_canvas, self.players_rows
        if canvas is None or rows is None:
            return

        players = sorted(self.players, key=lambda player: player.score, reverse=True)
        spectators = list(self.pending_players.values())
        players.extend(spectators)
        rows_key = tuple((p.id, p.name, p.score, p.money, p in spectators) for p in players)
        if rows_key == self._player_rows_key:
            return
        self._player_rows_key = rows_key

        old_top = canvas.yview()[0]
        for child in rows.winfo_children():
            child.destroy()

        if not players:
            ttk.Label(rows, text="No players connected").grid(sticky="w")
            return

        for index, player in enumerate(players):
            if player in spectators:
                line = f"    {player.name:<18} spectating"
            else:
                line = (
                    f"{index + 1:>2}. {player.name:<18} "
                    f"score={player.score:<4} money={player.money:<4}"
                )
            ttk.Label(rows, text=line, font=self.base_font).grid(
                row=index, column=0, sticky="w", padx=4
            )
            button = ttk.Button(rows, text="Kick")
            button.configure(
                command=lambda target=player, control=button: self._kick_player(target, control)
            )
            button.grid(row=index, column=1, sticky="e", padx=4)

        rows.update_idletasks()
        canvas.yview_moveto(old_top)

    def _kick_player(self, player: SessionPlayer, button: ttk.Button) -> None:
        if self.kick_player(player):
            button.state(["disabled"])

    def _update_log_tail(self) -> None:
        if self.log_text is None:
            return

        lines = self._read_log_tail(max_lines=200)
        text = "\n".join(lines)

        self.log_text.config(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.insert(tk.END, text)
        self.log_text.see(tk.END)
        self.log_text.config(state=tk.DISABLED)

    def _read_log_tail(self, max_lines: int) -> list[str]:
        if max_lines <= 0:
            return []

        if not self.log_path.exists():
            return [f"No log file: {self.log_path}"]

        try:
            with self.log_path.open("r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError as exc:
            return [f"Could not read log file: {exc}"]

        return [line.rstrip("\n") for line in lines[-max_lines:]]

    def _update_controls(self) -> None:
        if (
            self.start_button is None
            or self.session_button is None
            or self.quit_button is None
        ):
            return

        state = self.state_machine.get_state()

        if state.name == "STOPPED":
            self.start_button.config(
                text="Start server",
                state=tk.NORMAL,
                style="Start.TButton",
            )
            self.session_button.config(state=tk.NORMAL)
            self.quit_button.config(
                text="Quit",
                state=tk.NORMAL,
                style="Quit.TButton",
            )

        elif state.name == "LOBBY":
            self.start_button.config(
                text="Start game",
                state=tk.NORMAL if len(self.players) > 0 else tk.DISABLED,
                style="Start.TButton",
            )
            self.session_button.config(state=tk.DISABLED)
            self.quit_button.config(
                text="Stop",
                state=tk.NORMAL,
                style="Quit.TButton",
            )

        else:
            self.start_button.config(
                text="Start game",
                state=tk.DISABLED,
                style="Start.TButton",
            )
            self.session_button.config(state=tk.DISABLED)
            self.quit_button.config(
                text="Stop",
                state=tk.NORMAL,
                style="Quit.TButton",
            )

    def _footer_text(self) -> str:
        state = self.state_machine.get_state()

        if state.name == "STOPPED":
            return "Server stopped. Edit the session or click Start server."

        if state.name == "LOBBY":
            if len(self.players) > 0:
                return "Ready. Click Start game to begin, or Stop to close the server."
            return "Server running. Waiting for players..."

        if state.name == "SHOP":
            return "Shop running... Click Stop to return to stopped state."

        if state.name == "GAME":
            return "Game running... Click Stop to return to stopped state."

        if state.name == "END":
            return "Session ending..."

        return ""

    def _ask_filename_big(
        self,
        *,
        title: str,
        mode: str,
        initialdir: Optional[Path] = None,
        initialfile: str = "",
        patterns: tuple[str, ...] = ("*.yaml", "*.yml"),
        default_extension: str = ".yaml",
    ) -> Optional[str]:
        """
        Big Tk file picker.

        mode:
            "open" -> user selects existing file
            "save" -> user chooses/enters output filename
        """
        if self.root is None:
            return None

        if mode not in ("open", "save"):
            raise ValueError("mode must be 'open' or 'save'")

        current_dir = Path(initialdir or Path.cwd()).expanduser().resolve()
        selected: dict[str, Optional[str]] = {"path": None}

        win = tk.Toplevel(self.root)
        win.title(title)
        self._set_dialog_geometry(win, min_width=650, min_height=480)
        win.transient(self.root)
        win.grab_set()
        win.configure(bg=self.bg)

        container = ttk.Frame(win, padding=24, style="Dialog.TFrame")
        container.pack(fill=tk.BOTH, expand=True)

        path_var = tk.StringVar(value=str(current_dir))
        filename_var = tk.StringVar(value=initialfile)

        ttk.Label(
            container,
            text=title,
            style="DialogTitle.TLabel",
        ).pack(anchor="w", pady=(0, 16))

        ttk.Label(
            container,
            textvariable=path_var,
            style="Footer.TLabel",
        ).pack(anchor="w", pady=(0, 12))

        list_frame = ttk.Frame(container)
        list_frame.pack(fill=tk.BOTH, expand=True)

        files_list = tk.Listbox(
            list_frame,
            font=self.base_font,
            bg=self.panel_bg,
            fg=self.text_fg,
            selectbackground=self.selection_bg,
            selectforeground="#000000",
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=self.panel_border,
            borderwidth=0,
        )
        files_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        scroll = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=files_list.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        files_list.config(yscrollcommand=scroll.set)

        filename_row = ttk.Frame(container)
        filename_row.pack(fill=tk.X, pady=(16, 0))

        ttk.Label(filename_row, text="Filename").pack(side=tk.LEFT, padx=(0, 12))

        filename_entry = ttk.Entry(
            filename_row,
            textvariable=filename_var,
            font=self.base_font,
        )
        filename_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)

        entries: list[Path] = []

        def refresh() -> None:
            nonlocal current_dir, entries

            path_var.set(str(current_dir))
            files_list.delete(0, tk.END)

            try:
                dirs = sorted(
                    [p for p in current_dir.iterdir() if p.is_dir()],
                    key=lambda p: p.name.lower(),
                )

                file_candidates: list[Path] = []
                for pattern in patterns:
                    file_candidates.extend(current_dir.glob(pattern))

                files = sorted(set(file_candidates), key=lambda p: p.name.lower())

            except OSError:
                dirs = []
                files = []

            entries = dirs + files

            for p in entries:
                prefix = "[DIR] " if p.is_dir() else "      "
                files_list.insert(tk.END, prefix + p.name)

        def go_up() -> None:
            nonlocal current_dir

            parent = current_dir.parent
            if parent != current_dir:
                current_dir = parent
                refresh()

        def use_selected() -> None:
            nonlocal current_dir

            selection = files_list.curselection()
            if not selection:
                return

            p = entries[selection[0]]

            if p.is_dir():
                current_dir = p
                refresh()
                return

            filename_var.set(p.name)

            if mode == "open":
                selected["path"] = str(p)
                win.destroy()

        def confirm() -> None:
            name = filename_var.get().strip()

            if not name:
                return

            path = Path(name)

            if not path.is_absolute():
                path = current_dir / path

            if mode == "open":
                if not path.exists() or not path.is_file():
                    return

            if mode == "save":
                if path.suffix == "" and default_extension:
                    path = path.with_suffix(default_extension)

            selected["path"] = str(path)
            win.destroy()

        def cancel() -> None:
            selected["path"] = None
            win.destroy()

        files_list.bind("<Double-Button-1>", lambda _event: use_selected())
        files_list.bind("<Return>", lambda _event: use_selected())
        filename_entry.bind("<Return>", lambda _event: confirm())

        button_row = ttk.Frame(container)
        button_row.pack(fill=tk.X, pady=(16, 0))

        ttk.Button(
            button_row,
            text="Up",
            command=go_up,
            style="Dialog.TButton",
            width=self.dialog_button_width,
        ).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Button(
            button_row,
            text="Open" if mode == "open" else "Save",
            command=confirm,
            style="Start.TButton",
            width=self.dialog_button_width,
        ).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Button(
            button_row,
            text="Cancel",
            command=cancel,
            style="Dialog.TButton",
            width=self.dialog_button_width,
        ).pack(side=tk.RIGHT)

        refresh()

        if mode == "save":
            filename_entry.focus_set()
            filename_entry.selection_range(0, tk.END)

        win.wait_window()
        return selected["path"]
