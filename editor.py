from __future__ import annotations

import copy
import io
import math
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk
from PIL import Image

try:
    from .annotations import (
        Annotation,
        ArrowAnnotation,
        BoxAnnotation,
        CounterAnnotation,
        EllipseAnnotation,
        FreehandAnnotation,
        ImageAnnotation,
        LineAnnotation,
        PixelateAnnotation,
        RectAnnotation,
        TextAnnotation,
        pil_to_cairo_surface,
        render_composite,
    )
    from .settings import APP_NAME, get_save_path, load_config
except ImportError:
    from annotations import (
        Annotation,
        ArrowAnnotation,
        BoxAnnotation,
        CounterAnnotation,
        EllipseAnnotation,
        FreehandAnnotation,
        ImageAnnotation,
        LineAnnotation,
        PixelateAnnotation,
        RectAnnotation,
        TextAnnotation,
        pil_to_cairo_surface,
        render_composite,
    )
    from settings import APP_NAME, get_save_path, load_config


class EditorWindow(Adw.ApplicationWindow):
    def __init__(
        self,
        application=None,
        image: Optional[Image.Image] = None,
        *,
        app=None,
        image_path=None,
        **kwargs,
    ) -> None:
        super().__init__(application=application or app, **kwargs)
        self.set_title(APP_NAME)
        self.image_path = image_path

        if image is None and image_path is not None:
            image = Image.open(image_path)
        self.base_image: Image.Image = image.convert("RGBA")
        self._base_surface: cairo.ImageSurface = pil_to_cairo_surface(self.base_image)

        self.annotations: List[Annotation] = []
        self.undo_stack: List[Tuple[Image.Image, List[Annotation]]] = []
        self.redo_stack: List[Tuple[Image.Image, List[Annotation]]] = []

        self.active_tool: str = "select"
        self.selected_index: Optional[int] = None
        self.current_draft: Optional[Annotation] = None
        self.crop_rect: Optional[Tuple[float, float, float, float]] = None

        self.drop_shadow: bool = False
        self.torn_edge: bool = False
        self.counter_next: int = 1
        self._syncing_shadow_btn: bool = False

        # Zoom & Pan state
        self.zoom: float = 1.0
        self._auto_fit_pending: bool = True
        self._space_held: bool = False
        self._pan_start_h: float = 0.0
        self._pan_start_v: float = 0.0

        # Drag & Shift-lock state
        self._drag_mode: Optional[str] = None
        self._drag_handle: Optional[str] = None
        self._last_img_pt: Tuple[float, float] = (0.0, 0.0)
        self._drag_snapshot_taken: bool = False
        self._shift_held: bool = False
        self._resize_start_bounds: Optional[Tuple[float, float, float, float]] = None
        self._resize_aspect_ratio: Optional[float] = None

        self.tool_buttons: dict[str, Gtk.ToggleButton] = {}

        self.set_default_size(
            min(1280, max(900, self.base_image.width + 140)),
            min(840, max(620, self.base_image.height + 160)),
        )
        self._build_ui()
        self._setup_shortcuts()

    # ------------------------------------------------------------------ UI
    def _make_rail_icon(self, icon_dir: Path, name: str, fallback: str) -> Gtk.Widget:
        svg_path = icon_dir / f"{name}.svg"
        if svg_path.exists():
            img = Gtk.Image.new_from_file(str(svg_path))
            img.set_pixel_size(19)
            return img
        return Gtk.Image.new_from_icon_name(fallback)

    def _build_ui(self) -> None:
        self.toast_overlay = Adw.ToastOverlay()
        toolbar_view = Adw.ToolbarView()

        header = Adw.HeaderBar()

        # Undo / Redo
        undo_btn = Gtk.Button.new_from_icon_name("edit-undo-symbolic")
        undo_btn.set_tooltip_text("Undo (Ctrl+Z)")
        undo_btn.connect("clicked", lambda *_: self.undo())
        header.pack_start(undo_btn)

        redo_btn = Gtk.Button.new_from_icon_name("edit-redo-symbolic")
        redo_btn.set_tooltip_text("Redo (Ctrl+Y)")
        redo_btn.connect("clicked", lambda *_: self.redo())
        header.pack_start(redo_btn)

        # Color & Stroke Width from saved config
        cfg = load_config()
        rgba = Gdk.RGBA()
        rgba.parse(cfg["default_color"])
        self.color_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.color_btn.set_rgba(rgba)
        self.color_btn.set_tooltip_text("Annotation Color")
        self.color_btn.connect("notify::rgba", self._on_style_changed)
        header.pack_start(self.color_btn)

        self.width_spin = Gtk.SpinButton.new_with_range(1, 20, 1)
        self.width_spin.set_value(cfg["default_line_width"])
        self.width_spin.set_tooltip_text("Stroke Width")
        self.width_spin.connect("value-changed", self._on_style_changed)
        header.pack_start(self.width_spin)

        # Zoom Controls
        zoom_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        zoom_box.add_css_class("linked")

        zoom_out_btn = Gtk.Button.new_from_icon_name("zoom-out-symbolic")
        zoom_out_btn.set_tooltip_text("Zoom Out (Ctrl+-)")
        zoom_out_btn.connect("clicked", lambda *_: self.step_zoom(1 / 1.25))

        self.zoom_fit_btn = Gtk.Button(label="100%")
        self.zoom_fit_btn.set_tooltip_text("Fit to Window (Ctrl+0)")
        self.zoom_fit_btn.connect("clicked", lambda *_: self.fit_to_window())

        zoom_in_btn = Gtk.Button.new_from_icon_name("zoom-in-symbolic")
        zoom_in_btn.set_tooltip_text("Zoom In (Ctrl++)")
        zoom_in_btn.connect("clicked", lambda *_: self.step_zoom(1.25))

        zoom_100_btn = Gtk.Button(label="1:1")
        zoom_100_btn.set_tooltip_text("Actual Size 100% (Ctrl+1)")
        zoom_100_btn.connect("clicked", lambda *_: self.set_zoom(1.0))

        zoom_box.append(zoom_out_btn)
        zoom_box.append(self.zoom_fit_btn)
        zoom_box.append(zoom_in_btn)
        zoom_box.append(zoom_100_btn)
        header.pack_start(zoom_box)

        # Save / Copy on right
        save_as_btn = Gtk.Button.new_from_icon_name("document-save-as-symbolic")
        save_as_btn.set_tooltip_text("Save As...")
        save_as_btn.connect("clicked", lambda *_: self.save_as())
        header.pack_end(save_as_btn)

        save_btn = Gtk.Button.new_from_icon_name("document-save-symbolic")
        save_btn.set_tooltip_text("Save Directly (Ctrl+S)")
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", lambda *_: self.save_direct())
        header.pack_end(save_btn)

        copy_btn = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
        copy_btn.set_tooltip_text("Copy to Clipboard (Ctrl+C)")
        copy_btn.connect("clicked", lambda *_: self.copy_to_clipboard())
        header.pack_end(copy_btn)

        toolbar_view.add_top_bar(header)

        # Body: Left tool rail + Scrolled Canvas
        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)

        rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        rail.set_margin_top(8)
        rail.set_margin_bottom(8)
        rail.set_margin_start(6)
        rail.set_margin_end(6)

        tools = [
            ("select", "edit-select-symbolic", "Select / Move / Resize (V) — Double-click Text to edit"),
            ("pan", "input-touchpad-symbolic", "Hand / Pan Canvas (H or hold Space)"),
            ("pen", "document-edit-symbolic", "Freehand Pen"),
            ("arrow", "go-top-symbolic", "Arrow (Hold Shift for 45° snap)"),
            ("line", "list-remove-symbolic", "Line (Hold Shift for 45° snap)"),
            ("rect", "checkbox-symbolic", "Rectangle (Hold Shift for Square)"),
            ("ellipse", "radio-symbolic", "Circle / Ellipse (Hold Shift for Circle)"),
            ("highlight", "format-text-highlight-symbolic", "Highlighter"),
            ("text", "insert-text-symbolic", "Text (Double-click in Select mode to edit)"),
            ("counter", "view-list-ordered-symbolic", "Step Counter"),
            ("pixelate", "view-grid-symbolic", "Pixelate / Obfuscate"),
            ("crop", "edit-cut-symbolic", "Crop Image"),
        ]

        icon_dir = Path(__file__).resolve().parent / "tool_icons"
        first_btn: Optional[Gtk.ToggleButton] = None
        for tool_id, icon_name, tip in tools:
            btn = Gtk.ToggleButton()
            btn.set_child(self._make_rail_icon(icon_dir, tool_id, icon_name))
            btn.set_tooltip_text(tip)
            if first_btn is None:
                first_btn = btn
                btn.set_active(True)
            else:
                btn.set_group(first_btn)
            btn.connect("toggled", self._on_tool_toggled, tool_id)
            self.tool_buttons[tool_id] = btn
            rail.append(btn)

        # Divider between drawing tools and canvas actions/effects
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        sep.set_margin_top(4)
        sep.set_margin_bottom(4)
        rail.append(sep)

        # Paste Image under Crop Image
        paste_btn = Gtk.Button()
        paste_btn.set_child(self._make_rail_icon(icon_dir, "paste", "edit-paste-symbolic"))
        paste_btn.set_tooltip_text("Paste Image from Clipboard (Ctrl+V)")
        paste_btn.connect("clicked", lambda *_: self.paste_image_from_clipboard())
        rail.append(paste_btn)

        # Shadow under Paste (per-object if selected, else whole image)
        self.shadow_btn = Gtk.ToggleButton()
        self.shadow_btn.set_child(self._make_rail_icon(icon_dir, "shadow", "preferences-desktop-effects-symbolic"))
        self.shadow_btn.set_tooltip_text("Toggle Drop Shadow (Selected Object or Full Image)")
        self.shadow_btn.connect("toggled", self._on_shadow_toggled)
        rail.append(self.shadow_btn)

        # Torn Edge at bottom under Shadow
        self.torn_btn = Gtk.ToggleButton()
        self.torn_btn.set_child(self._make_rail_icon(icon_dir, "torn", "edit-cut-symbolic"))
        self.torn_btn.set_tooltip_text("Toggle Torn-Edge Border on Export")
        self.torn_btn.connect("toggled", self._on_torn_toggled)
        rail.append(self.torn_btn)

        body.append(rail)
        body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        # Scrolled Window + DrawingArea
        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_hexpand(True)
        self.scrolled.set_vexpand(True)

        self.canvas = Gtk.DrawingArea()
        self.canvas.set_halign(Gtk.Align.CENTER)
        self.canvas.set_valign(Gtk.Align.CENTER)
        self.canvas.set_draw_func(self._on_draw)
        self._update_canvas_size()

        self.scrolled.set_child(self.canvas)
        body.append(self.scrolled)

        # Panning Gestures
        mid_pan = Gtk.GestureDrag()
        mid_pan.set_button(2)
        mid_pan.connect("drag-begin", self._on_pan_begin)
        mid_pan.connect("drag-update", self._on_pan_update)
        mid_pan.connect("drag-end", self._on_pan_end)
        self.scrolled.add_controller(mid_pan)

        left_pan = Gtk.GestureDrag()
        left_pan.set_button(1)
        left_pan.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        left_pan.connect("drag-begin", self._on_left_pan_begin)
        left_pan.connect("drag-update", self._on_left_pan_update)
        left_pan.connect("drag-end", self._on_pan_end)
        self.scrolled.add_controller(left_pan)

        # Ctrl + Scroll Wheel Zoom
        scroll_ctrl = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL
        )
        scroll_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll_ctrl.connect("scroll", self._on_scroll_zoom)
        self.scrolled.add_controller(scroll_ctrl)

        # Double-Click to Edit Text Objects
        dbl_click = Gtk.GestureClick()
        dbl_click.set_button(1)
        dbl_click.connect("pressed", self._on_canvas_click)
        self.canvas.add_controller(dbl_click)

        # Canvas Drawing & Object Manipulation Gesture
        canvas_drag = Gtk.GestureDrag()
        canvas_drag.set_button(1)
        canvas_drag.connect("drag-begin", self._on_canvas_drag_begin)
        canvas_drag.connect("drag-update", self._on_canvas_drag_update)
        canvas_drag.connect("drag-end", self._on_canvas_drag_end)
        self.canvas.add_controller(canvas_drag)

        toolbar_view.set_content(body)
        self.toast_overlay.set_child(toolbar_view)
        self.set_content(self.toast_overlay)

        GLib.idle_add(self._initial_auto_fit)

    def _setup_shortcuts(self) -> None:
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        key_ctrl.connect("key-released", self._on_key_released)
        self.add_controller(key_ctrl)

    # ------------------------------------------------------------ Zoom & Pan
    def _initial_auto_fit(self) -> bool:
        if not self._auto_fit_pending:
            return False
        w = self.scrolled.get_width()
        h = self.scrolled.get_height()
        if w > 50 and h > 50:
            self._auto_fit_pending = False
            self.fit_to_window()
            return False
        return True

    def _update_canvas_size(self) -> None:
        w = max(1, int(round(self.base_image.width * self.zoom)))
        h = max(1, int(round(self.base_image.height * self.zoom)))
        self.canvas.set_content_width(w)
        self.canvas.set_content_height(h)
        if hasattr(self, "zoom_fit_btn"):
            self.zoom_fit_btn.set_label(f"{int(round(self.zoom * 100))}%")
        self.canvas.queue_draw()

    def set_zoom(self, new_zoom: float) -> None:
        self.zoom = max(0.1, min(8.0, new_zoom))
        self._update_canvas_size()

    def step_zoom(self, factor: float) -> None:
        self.set_zoom(self.zoom * factor)

    def fit_to_window(self) -> None:
        vw = max(100, self.scrolled.get_width() - 32)
        vh = max(100, self.scrolled.get_height() - 32)
        scale = min(vw / self.base_image.width, vh / self.base_image.height, 1.0)
        self.set_zoom(scale)

    def _on_scroll_zoom(self, controller, dx: float, dy: float) -> bool:
        state = controller.get_current_event_state()
        if state & Gdk.ModifierType.CONTROL_MASK:
            if dy < 0:
                self.step_zoom(1.15)
            elif dy > 0:
                self.step_zoom(1 / 1.15)
            return True
        return False

    def _on_pan_begin(self, gesture, x: float, y: float) -> None:
        self._pan_start_h = self.scrolled.get_hadjustment().get_value()
        self._pan_start_v = self.scrolled.get_vadjustment().get_value()
        self.scrolled.set_cursor(Gdk.Cursor.new_from_name("grabbing", None))

    def _on_pan_update(self, gesture, offset_x: float, offset_y: float) -> None:
        self.scrolled.get_hadjustment().set_value(self._pan_start_h - offset_x)
        self.scrolled.get_vadjustment().set_value(self._pan_start_v - offset_y)

    def _on_pan_end(self, gesture, offset_x: float, offset_y: float) -> None:
        self._update_cursor()

    def _on_left_pan_begin(self, gesture, x: float, y: float) -> None:
        if self.active_tool == "pan" or self._space_held:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._on_pan_begin(gesture, x, y)
        else:
            gesture.set_state(Gtk.EventSequenceState.DENIED)

    def _on_left_pan_update(self, gesture, offset_x: float, offset_y: float) -> None:
        if self.active_tool == "pan" or self._space_held:
            self._on_pan_update(gesture, offset_x, offset_y)

    def _update_cursor(self) -> None:
        if self.active_tool == "pan" or self._space_held:
            self.scrolled.set_cursor(Gdk.Cursor.new_from_name("grab", None))
        elif self.active_tool == "select":
            self.scrolled.set_cursor(Gdk.Cursor.new_from_name("default", None))
        else:
            self.scrolled.set_cursor(Gdk.Cursor.new_from_name("crosshair", None))

    # --------------------------------------------------------- Tool & Style
    def _sync_shadow_button(self) -> None:
        if not hasattr(self, "shadow_btn"):
            return
        self._syncing_shadow_btn = True
        if self.selected_index is not None and 0 <= self.selected_index < len(
            self.annotations
        ):
            self.shadow_btn.set_active(self.annotations[self.selected_index].has_shadow)
        else:
            self.shadow_btn.set_active(self.drop_shadow)
        self._syncing_shadow_btn = False

    def _on_tool_toggled(self, btn: Gtk.ToggleButton, tool_id: str) -> None:
        if btn.get_active():
            self.active_tool = tool_id
            if tool_id != "select":
                self.selected_index = None
                self._sync_shadow_button()
            self._update_cursor()
            self.canvas.queue_draw()

    def _select_tool(self, tool_id: str) -> None:
        btn = self.tool_buttons.get(tool_id)
        if btn:
            btn.set_active(True)

    def _current_color(self) -> Tuple[float, float, float, float]:
        c = self.color_btn.get_rgba()
        return (c.red, c.green, c.blue, c.alpha)

    def _current_width(self) -> float:
        return float(self.width_spin.get_value())

    def _on_style_changed(self, *_) -> None:
        if self.selected_index is not None and 0 <= self.selected_index < len(
            self.annotations
        ):
            ann = self.annotations[self.selected_index]
            ann.color = self._current_color()
            ann.width = self._current_width()
            self.canvas.queue_draw()

    def _on_shadow_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing_shadow_btn:
            return
        active = btn.get_active()
        if self.selected_index is not None and 0 <= self.selected_index < len(
            self.annotations
        ):
            self._push_undo()
            self.annotations[self.selected_index].has_shadow = active
            self.canvas.queue_draw()
            self._toast(f"Object shadow {'enabled' if active else 'disabled'}")
        else:
            self.drop_shadow = active
            self._toast(f"Image drop shadow {'enabled' if active else 'disabled'}")

    def _on_torn_toggled(self, btn: Gtk.ToggleButton) -> None:
        self.torn_edge = btn.get_active()
        self._toast(f"Torn edge {'enabled' if self.torn_edge else 'disabled'}")

    # ------------------------------------------------------------ Undo/Redo
    def _push_undo(self) -> None:
        self.undo_stack.append(
            (self.base_image.copy(), copy.deepcopy(self.annotations))
        )
        if len(self.undo_stack) > 40:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    def undo(self) -> None:
        if not self.undo_stack:
            return
        self.redo_stack.append(
            (self.base_image.copy(), copy.deepcopy(self.annotations))
        )
        self.base_image, self.annotations = self.undo_stack.pop()
        self._base_surface = pil_to_cairo_surface(self.base_image)
        self.selected_index = None
        self._sync_shadow_button()
        self._update_canvas_size()

    def redo(self) -> None:
        if not self.redo_stack:
            return
        self.undo_stack.append(
            (self.base_image.copy(), copy.deepcopy(self.annotations))
        )
        self.base_image, self.annotations = self.redo_stack.pop()
        self._base_surface = pil_to_cairo_surface(self.base_image)
        self.selected_index = None
        self._sync_shadow_button()
        self._update_canvas_size()

    # ----------------------------------------------------------- Coordinates
    def _to_img(self, cx: float, cy: float) -> Tuple[float, float]:
        return (cx / self.zoom, cy / self.zoom)

    def _hit_handle(self, ix: float, iy: float) -> Optional[str]:
        if self.selected_index is None or self.selected_index >= len(self.annotations):
            return None
        ann = self.annotations[self.selected_index]
        tol = 9.0 / self.zoom
        for handle_id, hx, hy in ann.get_handles():
            if abs(ix - hx) <= tol and abs(iy - hy) <= tol:
                return handle_id
        return None

    # ------------------------------------------------------- Canvas Drawing
    def _on_draw(self, area, ctx: cairo.Context, width: int, height: int) -> None:
        ctx.save()
        ctx.scale(self.zoom, self.zoom)

        ctx.set_source_surface(self._base_surface, 0, 0)
        ctx.paint()

        for ann in self.annotations:
            ann.draw(ctx, self.base_image)

        if self.current_draft is not None:
            self.current_draft.draw(ctx, self.base_image)

        if self.crop_rect is not None:
            x1, y1, x2, y2 = self.crop_rect
            rx, ry = min(x1, x2), min(y1, y2)
            rw, rh = abs(x2 - x1), abs(y2 - y1)
            ctx.save()
            ctx.set_source_rgba(0.61, 0.36, 0.90, 0.2)
            ctx.rectangle(rx, ry, rw, rh)
            ctx.fill()
            ctx.set_source_rgba(0.85, 0.70, 1.0, 1.0)
            ctx.set_line_width(2.0 / self.zoom)
            ctx.set_dash([6.0 / self.zoom, 4.0 / self.zoom])
            ctx.rectangle(rx, ry, rw, rh)
            ctx.stroke()
            ctx.restore()

        if self.selected_index is not None and 0 <= self.selected_index < len(
            self.annotations
        ):
            ann = self.annotations[self.selected_index]
            if not isinstance(ann, LineAnnotation):
                bx1, by1, bx2, by2 = ann.get_bounds()
                ctx.save()
                ctx.set_source_rgba(0.75, 0.52, 1.0, 0.95)
                ctx.set_line_width(1.5 / self.zoom)
                ctx.set_dash([5.0 / self.zoom, 4.0 / self.zoom])
                ctx.rectangle(bx1, by1, bx2 - bx1, by2 - by1)
                ctx.stroke()
                ctx.restore()

            hs = 5.5 / self.zoom
            for _, hx, hy in ann.get_handles():
                ctx.save()
                ctx.rectangle(hx - hs, hy - hs, hs * 2, hs * 2)
                ctx.set_source_rgba(1.0, 1.0, 1.0, 1.0)
                ctx.fill_preserve()
                ctx.set_source_rgba(0.55, 0.25, 0.90, 1.0)
                ctx.set_line_width(1.8 / self.zoom)
                ctx.stroke()
                ctx.restore()

        ctx.restore()

    # ---------------------------------------------------- Canvas Interaction
    def _on_canvas_click(self, gesture, n_press: int, x: float, y: float) -> None:
        if n_press == 2 and self.active_tool == "select" and not self._space_held:
            ix, iy = self._to_img(x, y)
            tol = 8.0 / self.zoom
            for idx in range(len(self.annotations) - 1, -1, -1):
                ann = self.annotations[idx]
                if isinstance(ann, TextAnnotation) and ann.hit_test(ix, iy, tol=tol):
                    self.selected_index = idx
                    self._drag_mode = None
                    self._sync_shadow_button()
                    self.canvas.queue_draw()
                    self._prompt_text(ann.x, ann.y, existing=ann)
                    return

    def _on_canvas_drag_begin(self, gesture, start_x: float, start_y: float) -> None:
        if self.active_tool == "pan" or self._space_held:
            return

        ix, iy = self._to_img(start_x, start_y)
        self._last_img_pt = (ix, iy)
        self._drag_mode = None
        self._drag_handle = None
        self._drag_snapshot_taken = False

        if self.active_tool == "select":
            handle = self._hit_handle(ix, iy)
            if handle is not None:
                self._drag_mode = "resize"
                self._drag_handle = handle
                ann = self.annotations[self.selected_index]
                self._resize_start_bounds = ann.get_bounds()
                if (
                    isinstance(ann, ImageAnnotation)
                    and ann.image is not None
                    and ann.image.height > 0
                ):
                    self._resize_aspect_ratio = ann.image.width / ann.image.height
                else:
                    bx1, by1, bx2, by2 = self._resize_start_bounds
                    self._resize_aspect_ratio = max(1.0, bx2 - bx1) / max(1.0, by2 - by1)
                return

            tol = 8.0 / self.zoom
            hit_idx = None
            for idx in range(len(self.annotations) - 1, -1, -1):
                if self.annotations[idx].hit_test(ix, iy, tol=tol):
                    hit_idx = idx
                    break

            self.selected_index = hit_idx
            self._sync_shadow_button()
            if hit_idx is not None:
                self._drag_mode = "move"
            self.canvas.queue_draw()
            return

        color = self._current_color()
        width = self._current_width()

        if self.active_tool == "text":
            self._prompt_text(ix, iy)
            return

        if self.active_tool == "counter":
            self._push_undo()
            ann = CounterAnnotation(
                color=color, width=width, x=ix, y=iy, number=self.counter_next
            )
            self.counter_next += 1
            self.annotations.append(ann)
            self.selected_index = len(self.annotations) - 1
            self._sync_shadow_button()
            self.canvas.queue_draw()
            return

        if self.active_tool == "crop":
            self._drag_mode = "crop"
            self.crop_rect = (ix, iy, ix, iy)
            return

        self._drag_mode = "draw"
        if self.active_tool == "rect":
            self.current_draft = RectAnnotation(
                color=color, width=width, x1=ix, y1=iy, x2=ix, y2=iy
            )
        elif self.active_tool == "ellipse":
            self.current_draft = EllipseAnnotation(
                color=color, width=width, x1=ix, y1=iy, x2=ix, y2=iy
            )
        elif self.active_tool == "line":
            self.current_draft = LineAnnotation(
                color=color, width=width, x1=ix, y1=iy, x2=ix, y2=iy
            )
        elif self.active_tool == "arrow":
            self.current_draft = ArrowAnnotation(
                color=color, width=width, x1=ix, y1=iy, x2=ix, y2=iy
            )
        elif self.active_tool == "pen":
            self.current_draft = FreehandAnnotation(
                color=color, width=width, points=[(ix, iy)], is_highlighter=False
            )
        elif self.active_tool == "highlight":
            self.current_draft = FreehandAnnotation(
                color=color, width=width, points=[(ix, iy)], is_highlighter=True
            )
        elif self.active_tool == "pixelate":
            self.current_draft = PixelateAnnotation(
                color=color, width=width, x1=ix, y1=iy, x2=ix, y2=iy
            )

    def _on_canvas_drag_update(self, gesture, offset_x: float, offset_y: float) -> None:
        ok, sx, sy = gesture.get_start_point()
        if not ok or self._drag_mode is None:
            return
        ix, iy = self._to_img(sx + offset_x, sy + offset_y)
        shift = self._shift_held or bool(
            gesture.get_current_event_state() & Gdk.ModifierType.SHIFT_MASK
        )

        if self._drag_mode == "move" and self.selected_index is not None:
            if not self._drag_snapshot_taken:
                self._push_undo()
                self._drag_snapshot_taken = True
            dx = ix - self._last_img_pt[0]
            dy = iy - self._last_img_pt[1]
            self.annotations[self.selected_index].move(dx, dy)
            self._last_img_pt = (ix, iy)
            self.canvas.queue_draw()
            return

        if (
            self._drag_mode == "resize"
            and self.selected_index is not None
            and self._drag_handle is not None
        ):
            if not self._drag_snapshot_taken:
                self._push_undo()
                self._drag_snapshot_taken = True
            ann = self.annotations[self.selected_index]
            if (
                shift
                and isinstance(ann, BoxAnnotation)
                and self._resize_start_bounds is not None
                and self._resize_aspect_ratio is not None
            ):
                ann.resize_handle_locked(
                    self._drag_handle,
                    ix,
                    iy,
                    self._resize_start_bounds,
                    self._resize_aspect_ratio,
                )
            else:
                ann.resize_handle(self._drag_handle, ix, iy)
            self.canvas.queue_draw()
            return

        if self._drag_mode == "crop" and self.crop_rect is not None:
            x1, y1, _, _ = self.crop_rect
            self.crop_rect = (x1, y1, ix, iy)
            self.canvas.queue_draw()
            return

        if self._drag_mode == "draw" and self.current_draft is not None:
            if isinstance(self.current_draft, FreehandAnnotation):
                self.current_draft.points.append((ix, iy))
            elif shift and isinstance(self.current_draft, (RectAnnotation, EllipseAnnotation)):
                dx = ix - self.current_draft.x1
                dy = iy - self.current_draft.y1
                side = max(abs(dx), abs(dy))
                self.current_draft.x2 = self.current_draft.x1 + math.copysign(side, dx or 1.0)
                self.current_draft.y2 = self.current_draft.y1 + math.copysign(side, dy or 1.0)
            elif shift and isinstance(self.current_draft, LineAnnotation):
                dx = ix - self.current_draft.x1
                dy = iy - self.current_draft.y1
                dist = math.hypot(dx, dy)
                angle = round(math.atan2(dy, dx) / (math.pi / 4.0)) * (math.pi / 4.0)
                self.current_draft.x2 = self.current_draft.x1 + dist * math.cos(angle)
                self.current_draft.y2 = self.current_draft.y1 + dist * math.sin(angle)
            elif hasattr(self.current_draft, "x2"):
                self.current_draft.x2 = ix
                self.current_draft.y2 = iy
            self.canvas.queue_draw()

    def _on_canvas_drag_end(self, gesture, offset_x: float, offset_y: float) -> None:
        if self._drag_mode == "crop" and self.crop_rect is not None:
            x1, y1, x2, y2 = self.crop_rect
            self.crop_rect = None
            ix1 = max(0, int(round(min(x1, x2))))
            iy1 = max(0, int(round(min(y1, y2))))
            ix2 = min(self.base_image.width, int(round(max(x1, x2))))
            iy2 = min(self.base_image.height, int(round(max(y1, y2))))
            if (ix2 - ix1) >= 10 and (iy2 - iy1) >= 10:
                self._push_undo()
                self.base_image = self.base_image.crop((ix1, iy1, ix2, iy2))
                for ann in self.annotations:
                    ann.move(-ix1, -iy1)
                self._base_surface = pil_to_cairo_surface(self.base_image)
                self._update_canvas_size()
                self._toast(f"Cropped to {self.base_image.width}×{self.base_image.height}")
            else:
                self.canvas.queue_draw()

        elif self._drag_mode == "draw" and self.current_draft is not None:
            x1, y1, x2, y2 = self.current_draft.get_bounds()
            if (x2 - x1) >= 2 or (y2 - y1) >= 2:
                self._push_undo()
                self.annotations.append(self.current_draft)
                self.selected_index = len(self.annotations) - 1
                self._sync_shadow_button()
            self.current_draft = None
            self.canvas.queue_draw()

        self._drag_mode = None
        self._drag_handle = None
        self._drag_snapshot_taken = False

    # ----------------------------------------------------------- Text Prompt
    def _prompt_text(
        self, ix: float, iy: float, existing: Optional[TextAnnotation] = None
    ) -> None:
        win = Gtk.Window(
            transient_for=self,
            modal=True,
            title="Edit Text" if existing else "Add Text",
        )
        win.set_default_size(390, 155)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(14)
        box.set_margin_bottom(14)
        box.set_margin_start(14)
        box.set_margin_end(14)

        entry = Gtk.Entry()
        entry.set_placeholder_text("Type annotation text and press Enter...")
        if existing:
            entry.set_text(existing.text)
            entry.set_position(-1)
        box.append(entry)

        # Formatting row: Font Size + Bold / Italic / Underline / Strike
        fmt_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        fmt_row.set_valign(Gtk.Align.CENTER)

        size_lbl = Gtk.Label(label="Size:")
        size_spin = Gtk.SpinButton.new_with_range(8, 200, 2)
        size_spin.set_value(
            existing.font_size if existing else max(20.0, self._current_width() * 7.0)
        )
        fmt_row.append(size_lbl)
        fmt_row.append(size_spin)

        style_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        style_box.add_css_class("linked")
        style_box.set_hexpand(True)
        style_box.set_halign(Gtk.Align.END)

        def _make_style_toggle(markup: str, tip: str, active: bool) -> Gtk.ToggleButton:
            b = Gtk.ToggleButton()
            lbl = Gtk.Label()
            lbl.set_markup(markup)
            b.set_child(lbl)
            b.set_tooltip_text(tip)
            b.set_active(active)
            return b

        bold_btn = _make_style_toggle("<b>B</b>", "Bold", existing.bold if existing else True)
        italic_btn = _make_style_toggle("<i>I</i>", "Italic", existing.italic if existing else False)
        under_btn = _make_style_toggle("<u>U</u>", "Underline", existing.underline if existing else False)
        strike_btn = _make_style_toggle("<s>S</s>", "Strikethrough", existing.strikethrough if existing else False)

        for b in (bold_btn, italic_btn, under_btn, strike_btn):
            style_box.append(b)
        fmt_row.append(style_box)
        box.append(fmt_row)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_row.set_halign(Gtk.Align.END)

        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda *_: win.close())
        ok_btn = Gtk.Button(label="Save" if existing else "Add")
        ok_btn.add_css_class("suggested-action")

        def commit(*_):
            txt = entry.get_text().strip()
            if txt:
                self._push_undo()
                if existing is not None:
                    existing.text = txt
                    existing.font_size = float(size_spin.get_value())
                    existing.bold = bold_btn.get_active()
                    existing.italic = italic_btn.get_active()
                    existing.underline = under_btn.get_active()
                    existing.strikethrough = strike_btn.get_active()
                else:
                    ann = TextAnnotation(
                        color=self._current_color(),
                        width=self._current_width(),
                        x=ix,
                        y=iy,
                        text=txt,
                        font_size=float(size_spin.get_value()),
                        bold=bold_btn.get_active(),
                        italic=italic_btn.get_active(),
                        underline=under_btn.get_active(),
                        strikethrough=strike_btn.get_active(),
                    )
                    self.annotations.append(ann)
                    self.selected_index = len(self.annotations) - 1
                    self._sync_shadow_button()
                self.canvas.queue_draw()
            win.close()

        ok_btn.connect("clicked", commit)
        entry.connect("activate", commit)

        btn_row.append(cancel_btn)
        btn_row.append(ok_btn)
        box.append(btn_row)
        win.set_child(box)
        win.present()

    # ---------------------------------------------------- Paste Image (Ctrl+V)
    def paste_image_from_clipboard(self) -> None:
        pasted: Optional[Image.Image] = None
        for mime in ("image/png", "image/jpeg", "image/bmp", "image/webp"):
            try:
                res = subprocess.run(
                    ["wl-paste", "--no-newline", "--type", mime],
                    capture_output=True,
                    timeout=2,
                )
                if res.returncode == 0 and res.stdout:
                    pasted = Image.open(io.BytesIO(res.stdout)).convert("RGBA")
                    break
            except Exception:
                continue

        if pasted is None:
            self._toast("No image found in clipboard")
            return

        hadj = self.scrolled.get_hadjustment()
        vadj = self.scrolled.get_vadjustment()
        cx = (hadj.get_value() + hadj.get_page_size() / 2.0) / self.zoom
        cy = (vadj.get_value() + vadj.get_page_size() / 2.0) / self.zoom
        cx = max(0.0, min(float(self.base_image.width), cx))
        cy = max(0.0, min(float(self.base_image.height), cy))

        pw, ph = float(pasted.width), float(pasted.height)
        max_w = self.base_image.width * 0.8
        max_h = self.base_image.height * 0.8
        if pw > max_w or ph > max_h:
            scale = min(max_w / pw, max_h / ph)
            pw *= scale
            ph *= scale

        self._push_undo()
        ann = ImageAnnotation(
            x1=cx - pw / 2.0,
            y1=cy - ph / 2.0,
            x2=cx + pw / 2.0,
            y2=cy + ph / 2.0,
            image=pasted,
        )
        self.annotations.append(ann)
        self._select_tool("select")
        self.selected_index = len(self.annotations) - 1
        self._sync_shadow_button()
        self.canvas.queue_draw()
        self._toast("Pasted image — hold Shift while resizing to lock aspect ratio")

    # ------------------------------------------------------------- Keyboard
    def _on_key_pressed(self, ctrl, keyval: int, keycode: int, state) -> bool:
        ctrl_mod = bool(state & Gdk.ModifierType.CONTROL_MASK)

        if keyval in (Gdk.KEY_Shift_L, Gdk.KEY_Shift_R):
            self._shift_held = True
            return False

        if keyval == Gdk.KEY_space and not ctrl_mod:
            if not self._space_held:
                self._space_held = True
                self._update_cursor()
            return True

        if ctrl_mod:
            if keyval in (Gdk.KEY_z, Gdk.KEY_Z):
                self.undo()
                return True
            if keyval in (Gdk.KEY_y, Gdk.KEY_Y):
                self.redo()
                return True
            if keyval in (Gdk.KEY_c, Gdk.KEY_C):
                self.copy_to_clipboard()
                return True
            if keyval in (Gdk.KEY_s, Gdk.KEY_S):
                self.save_direct()
                return True
            if keyval in (Gdk.KEY_v, Gdk.KEY_V):
                self.paste_image_from_clipboard()
                return True
            if keyval in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
                self.step_zoom(1.25)
                return True
            if keyval in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
                self.step_zoom(1 / 1.25)
                return True
            if keyval in (Gdk.KEY_0, Gdk.KEY_KP_0):
                self.fit_to_window()
                return True
            if keyval in (Gdk.KEY_1, Gdk.KEY_KP_1):
                self.set_zoom(1.0)
                return True
            return False

        if keyval in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
            if self.selected_index is not None and 0 <= self.selected_index < len(
                self.annotations
            ):
                self._push_undo()
                self.annotations.pop(self.selected_index)
                self.selected_index = None
                self._sync_shadow_button()
                self.canvas.queue_draw()
                return True

        if keyval in (Gdk.KEY_v, Gdk.KEY_V):
            self._select_tool("select")
            return True
        if keyval in (Gdk.KEY_h, Gdk.KEY_H):
            self._select_tool("pan")
            return True

        return False

    def _on_key_released(self, ctrl, keyval: int, keycode: int, state) -> None:
        if keyval in (Gdk.KEY_Shift_L, Gdk.KEY_Shift_R):
            self._shift_held = False
        if keyval == Gdk.KEY_space:
            self._space_held = False
            self._update_cursor()

    # --------------------------------------------------------- Export / Save
    def _export_image(self) -> Image.Image:
        return render_composite(
            self.base_image,
            self.annotations,
            drop_shadow=self.drop_shadow,
            torn_edge=self.torn_edge,
        )

    def copy_to_clipboard(self) -> None:
        img = self._export_image()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        try:
            subprocess.run(
                ["wl-copy", "--type", "image/png"],
                input=buf.getvalue(),
                check=True,
                timeout=3,
            )
            self._toast("Copied full-resolution image to clipboard")
        except Exception as exc:
            self._toast(f"Copy failed: {exc}")

    def save_direct(self) -> None:
        path = get_save_path()
        self._export_image().save(path, format="PNG")
        self._toast(f"Saved to {path.name}")

    def save_as(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_initial_name(get_save_path().name)
        dialog.save(self, None, self._on_save_as_done)

    def _on_save_as_done(self, dialog, result) -> None:
        try:
            gfile = dialog.save_finish(result)
            if gfile:
                path = gfile.get_path()
                if path:
                    self._export_image().save(path, format="PNG")
                    self._toast(f"Saved to {path}")
        except GLib.Error:
            pass

    def _toast(self, message: str) -> None:
        self.toast_overlay.add_toast(Adw.Toast.new(message))
