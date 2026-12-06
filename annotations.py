from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import cairo
from PIL import Image, ImageChops, ImageDraw, ImageFilter


def pil_to_cairo_surface(pil_img: Image.Image) -> cairo.ImageSurface:
    """Convert a PIL Image to a premultiplied Cairo ARGB32 ImageSurface."""
    rgba = pil_img.convert("RGBA")
    r, g, b, a = rgba.split()
    r = ImageChops.multiply(r, a)
    g = ImageChops.multiply(g, a)
    b = ImageChops.multiply(b, a)
    premul = Image.merge("RGBA", (r, g, b, a))
    data = bytearray(premul.tobytes("raw", "BGRA"))
    return cairo.ImageSurface.create_for_data(
        data, cairo.FORMAT_ARGB32, rgba.width, rgba.height
    )


def _point_to_segment_dist(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


@dataclass
class Annotation:
    color: Tuple[float, float, float, float] = (0.61, 0.36, 0.90, 1.0)
    width: float = 3.0
    has_shadow: bool = False

    def get_bounds(self) -> Tuple[float, float, float, float]:
        return (0.0, 0.0, 0.0, 0.0)

    def hit_test(self, x: float, y: float, tol: float = 8.0) -> bool:
        x1, y1, x2, y2 = self.get_bounds()
        return (x1 - tol) <= x <= (x2 + tol) and (y1 - tol) <= y <= (y2 + tol)

    def move(self, dx: float, dy: float) -> None:
        pass

    def get_handles(self) -> List[Tuple[str, float, float]]:
        x1, y1, x2, y2 = self.get_bounds()
        return [
            ("nw", x1, y1),
            ("ne", x2, y1),
            ("sw", x1, y2),
            ("se", x2, y2),
        ]

    def resize_handle(self, handle_id: str, x: float, y: float) -> None:
        pass

    def draw(
        self, ctx: cairo.Context, base_image: Optional[Image.Image] = None
    ) -> None:
        pass


@dataclass
class BoxAnnotation(Annotation):
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0

    def get_bounds(self) -> Tuple[float, float, float, float]:
        return (
            min(self.x1, self.x2),
            min(self.y1, self.y2),
            max(self.x1, self.x2),
            max(self.y1, self.y2),
        )

    def move(self, dx: float, dy: float) -> None:
        self.x1 += dx
        self.y1 += dy
        self.x2 += dx
        self.y2 += dy

    def resize_handle(self, handle_id: str, x: float, y: float) -> None:
        bx1, by1, bx2, by2 = self.get_bounds()
        if handle_id == "nw":
            bx1, by1 = x, y
        elif handle_id == "ne":
            bx2, by1 = x, y
        elif handle_id == "sw":
            bx1, by2 = x, y
        elif handle_id == "se":
            bx2, by2 = x, y
        self.x1, self.y1, self.x2, self.y2 = bx1, by1, bx2, by2

    def resize_handle_locked(
        self,
        handle_id: str,
        x: float,
        y: float,
        start_bounds: Tuple[float, float, float, float],
        aspect_ratio: float,
    ) -> None:
        sx1, sy1, sx2, sy2 = start_bounds
        ratio = max(0.05, aspect_ratio)
        if handle_id == "se":
            dx = max(8.0, x - sx1)
            dy = max(8.0, y - sy1)
            if dx / ratio >= dy:
                dy = dx / ratio
            else:
                dx = dy * ratio
            self.x1, self.y1, self.x2, self.y2 = sx1, sy1, sx1 + dx, sy1 + dy
        elif handle_id == "nw":
            dx = max(8.0, sx2 - x)
            dy = max(8.0, sy2 - y)
            if dx / ratio >= dy:
                dy = dx / ratio
            else:
                dx = dy * ratio
            self.x1, self.y1, self.x2, self.y2 = sx2 - dx, sy2 - dy, sx2, sy2
        elif handle_id == "ne":
            dx = max(8.0, x - sx1)
            dy = max(8.0, sy2 - y)
            if dx / ratio >= dy:
                dy = dx / ratio
            else:
                dx = dy * ratio
            self.x1, self.y1, self.x2, self.y2 = sx1, sy2 - dy, sx1 + dx, sy2
        elif handle_id == "sw":
            dx = max(8.0, sx2 - x)
            dy = max(8.0, y - sy1)
            if dx / ratio >= dy:
                dy = dx / ratio
            else:
                dx = dy * ratio
            self.x1, self.y1, self.x2, self.y2 = sx2 - dx, sy1, sx2, sy1 + dy


@dataclass
class RectAnnotation(BoxAnnotation):
    def draw(
        self, ctx: cairo.Context, base_image: Optional[Image.Image] = None
    ) -> None:
        x1, y1, x2, y2 = self.get_bounds()
        if self.has_shadow:
            ctx.save()
            ctx.set_source_rgba(0.05, 0.02, 0.12, 0.5)
            ctx.set_line_width(self.width + 2.0)
            ctx.rectangle(x1 + 3.0, y1 + 4.0, x2 - x1, y2 - y1)
            ctx.stroke()
            ctx.restore()
        ctx.save()
        ctx.set_source_rgba(*self.color)
        ctx.set_line_width(self.width)
        ctx.rectangle(x1, y1, x2 - x1, y2 - y1)
        ctx.stroke()
        ctx.restore()


@dataclass
class EllipseAnnotation(BoxAnnotation):
    def draw(
        self, ctx: cairo.Context, base_image: Optional[Image.Image] = None
    ) -> None:
        x1, y1, x2, y2 = self.get_bounds()
        w, h = x2 - x1, y2 - y1
        if w < 1 or h < 1:
            return
        if self.has_shadow:
            ctx.save()
            ctx.translate(x1 + w / 2.0 + 3.0, y1 + h / 2.0 + 4.0)
            ctx.scale(w / 2.0, h / 2.0)
            ctx.arc(0.0, 0.0, 1.0, 0.0, 2.0 * math.pi)
            ctx.restore()
            ctx.save()
            ctx.set_source_rgba(0.05, 0.02, 0.12, 0.5)
            ctx.set_line_width(self.width + 2.0)
            ctx.stroke()
            ctx.restore()
        ctx.save()
        ctx.translate(x1 + w / 2.0, y1 + h / 2.0)
        ctx.scale(w / 2.0, h / 2.0)
        ctx.arc(0.0, 0.0, 1.0, 0.0, 2.0 * math.pi)
        ctx.restore()
        ctx.save()
        ctx.set_source_rgba(*self.color)
        ctx.set_line_width(self.width)
        ctx.stroke()
        ctx.restore()


@dataclass
class LineAnnotation(Annotation):
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0

    def get_bounds(self) -> Tuple[float, float, float, float]:
        return (
            min(self.x1, self.x2),
            min(self.y1, self.y2),
            max(self.x1, self.x2),
            max(self.y1, self.y2),
        )

    def hit_test(self, x: float, y: float, tol: float = 8.0) -> bool:
        return _point_to_segment_dist(x, y, self.x1, self.y1, self.x2, self.y2) <= max(
            tol, self.width
        )

    def move(self, dx: float, dy: float) -> None:
        self.x1 += dx
        self.y1 += dy
        self.x2 += dx
        self.y2 += dy

    def get_handles(self) -> List[Tuple[str, float, float]]:
        return [("start", self.x1, self.y1), ("end", self.x2, self.y2)]

    def resize_handle(self, handle_id: str, x: float, y: float) -> None:
        if handle_id == "start":
            self.x1, self.y1 = x, y
        elif handle_id == "end":
            self.x2, self.y2 = x, y

    def draw(
        self, ctx: cairo.Context, base_image: Optional[Image.Image] = None
    ) -> None:
        if self.has_shadow:
            ctx.save()
            ctx.set_source_rgba(0.05, 0.02, 0.12, 0.5)
            ctx.set_line_width(self.width + 2.0)
            ctx.set_line_cap(cairo.LINE_CAP_ROUND)
            ctx.move_to(self.x1 + 3.0, self.y1 + 4.0)
            ctx.line_to(self.x2 + 3.0, self.y2 + 4.0)
            ctx.stroke()
            ctx.restore()
        ctx.save()
        ctx.set_source_rgba(*self.color)
        ctx.set_line_width(self.width)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.move_to(self.x1, self.y1)
        ctx.line_to(self.x2, self.y2)
        ctx.stroke()
        ctx.restore()


@dataclass
class ArrowAnnotation(LineAnnotation):
    def _draw_arrow_geom(
        self,
        ctx: cairo.Context,
        ox: float,
        oy: float,
        rgba: Tuple[float, float, float, float],
        lw: float,
    ) -> None:
        ctx.save()
        ctx.set_source_rgba(*rgba)
        ctx.set_line_width(lw)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.move_to(self.x1 + ox, self.y1 + oy)
        ctx.line_to(self.x2 + ox, self.y2 + oy)
        ctx.stroke()

        angle = math.atan2(self.y2 - self.y1, self.x2 - self.x1)
        head_len = max(12.0, self.width * 4.2)
        head_angle = math.pi / 6.0

        p1x = self.x2 + ox - head_len * math.cos(angle - head_angle)
        p1y = self.y2 + oy - head_len * math.sin(angle - head_angle)
        p2x = self.x2 + ox - head_len * math.cos(angle + head_angle)
        p2y = self.y2 + oy - head_len * math.sin(angle + head_angle)

        ctx.move_to(self.x2 + ox, self.y2 + oy)
        ctx.line_to(p1x, p1y)
        ctx.line_to(p2x, p2y)
        ctx.close_path()
        ctx.fill()
        ctx.restore()

    def draw(
        self, ctx: cairo.Context, base_image: Optional[Image.Image] = None
    ) -> None:
        if self.has_shadow:
            self._draw_arrow_geom(
                ctx, 3.0, 4.0, (0.05, 0.02, 0.12, 0.5), self.width + 2.0
            )
        self._draw_arrow_geom(ctx, 0.0, 0.0, self.color, self.width)


@dataclass
class FreehandAnnotation(Annotation):
    points: List[Tuple[float, float]] = field(default_factory=list)
    is_highlighter: bool = False

    def get_bounds(self) -> Tuple[float, float, float, float]:
        if not self.points:
            return (0.0, 0.0, 0.0, 0.0)
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        return (min(xs), min(ys), max(xs), max(ys))

    def hit_test(self, x: float, y: float, tol: float = 8.0) -> bool:
        if len(self.points) == 1:
            return math.hypot(x - self.points[0][0], y - self.points[0][1]) <= tol
        eff_tol = max(tol, self.width * (1.8 if self.is_highlighter else 0.8))
        for i in range(len(self.points) - 1):
            p1, p2 = self.points[i], self.points[i + 1]
            if _point_to_segment_dist(x, y, p1[0], p1[1], p2[0], p2[1]) <= eff_tol:
                return True
        return False

    def move(self, dx: float, dy: float) -> None:
        self.points = [(px + dx, py + dy) for px, py in self.points]

    def resize_handle(self, handle_id: str, x: float, y: float) -> None:
        if not self.points:
            return
        ox1, oy1, ox2, oy2 = self.get_bounds()
        nx1, ny1, nx2, ny2 = ox1, oy1, ox2, oy2
        if handle_id == "nw":
            nx1, ny1 = x, y
        elif handle_id == "ne":
            nx2, ny1 = x, y
        elif handle_id == "sw":
            nx1, ny2 = x, y
        elif handle_id == "se":
            nx2, ny2 = x, y

        old_w = ox2 - ox1
        old_h = oy2 - oy1
        new_w = nx2 - nx1
        new_h = ny2 - ny1
        if abs(new_w) < 4 or abs(new_h) < 4:
            return

        scaled = []
        for px, py in self.points:
            rx = (px - ox1) / old_w if old_w > 1e-3 else 0.5
            ry = (py - oy1) / old_h if old_h > 1e-3 else 0.5
            scaled.append((nx1 + rx * new_w, ny1 + ry * new_h))
        self.points = scaled

    def draw(
        self, ctx: cairo.Context, base_image: Optional[Image.Image] = None
    ) -> None:
        if len(self.points) < 2:
            return
        if self.has_shadow and not self.is_highlighter:
            ctx.save()
            ctx.set_source_rgba(0.05, 0.02, 0.12, 0.45)
            ctx.set_line_width(self.width + 2.0)
            ctx.set_line_cap(cairo.LINE_CAP_ROUND)
            ctx.set_line_join(cairo.LINE_JOIN_ROUND)
            ctx.move_to(self.points[0][0] + 3.0, self.points[0][1] + 4.0)
            for px, py in self.points[1:]:
                ctx.line_to(px + 3.0, py + 4.0)
            ctx.stroke()
            ctx.restore()

        ctx.save()
        r, g, b, a = self.color
        if self.is_highlighter:
            ctx.set_source_rgba(r, g, b, 0.35)
            ctx.set_line_width(max(14.0, self.width * 4.5))
        else:
            ctx.set_source_rgba(r, g, b, a)
            ctx.set_line_width(self.width)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.move_to(*self.points[0])
        for px, py in self.points[1:]:
            ctx.line_to(px, py)
        ctx.stroke()
        ctx.restore()


@dataclass
class PixelateAnnotation(BoxAnnotation):
    block_size: int = 12

    def draw(
        self, ctx: cairo.Context, base_image: Optional[Image.Image] = None
    ) -> None:
        if base_image is None:
            return
        x1, y1, x2, y2 = self.get_bounds()
        ix1 = max(0, int(round(x1)))
        iy1 = max(0, int(round(y1)))
        ix2 = min(base_image.width, int(round(x2)))
        iy2 = min(base_image.height, int(round(y2)))
        w, h = ix2 - ix1, iy2 - iy1
        if w < 2 or h < 2:
            return

        crop = base_image.crop((ix1, iy1, ix2, iy2))
        small_w = max(1, w // self.block_size)
        small_h = max(1, h // self.block_size)
        pixelated = crop.resize((small_w, small_h), Image.Resampling.BILINEAR).resize(
            (w, h), Image.Resampling.NEAREST
        )
        surf = pil_to_cairo_surface(pixelated)
        ctx.save()
        ctx.set_source_surface(surf, ix1, iy1)
        ctx.paint()
        ctx.restore()


@dataclass
class TextAnnotation(Annotation):
    x: float = 0.0
    y: float = 0.0
    text: str = ""
    font_size: float = 24.0
    bold: bool = True
    italic: bool = False
    underline: bool = False
    strikethrough: bool = False

    def get_bounds(self) -> Tuple[float, float, float, float]:
        est_w = max(36.0, len(self.text) * self.font_size * (0.62 if self.bold else 0.56))
        return (
            self.x,
            self.y - self.font_size,
            self.x + est_w,
            self.y + self.font_size * 0.3,
        )

    def move(self, dx: float, dy: float) -> None:
        self.x += dx
        self.y += dy

    def resize_handle(self, handle_id: str, x: float, y: float) -> None:
        bx1, by1, bx2, by2 = self.get_bounds()
        if handle_id in ("nw", "ne"):
            new_h = max(12.0, by2 - y)
        else:
            new_h = max(12.0, y - by1)
        self.font_size = max(10.0, min(180.0, new_h / 1.3))
        if handle_id in ("nw", "sw"):
            self.x = min(x, bx2 - 20.0)

    def _draw_text_pass(
        self, ctx: cairo.Context, ox: float, oy: float, rgba: Tuple[float, float, float, float]
    ) -> None:
        ctx.set_source_rgba(*rgba)
        ctx.move_to(self.x + ox, self.y + oy)
        ctx.show_text(self.text)

        if self.underline or self.strikethrough:
            ext = ctx.text_extents(self.text)
            text_w = max(ext.x_advance, ext.width)
            lw = max(1.5, self.font_size * 0.075)
            ctx.set_line_width(lw)
            if self.underline:
                uy = self.y + oy + self.font_size * 0.14
                ctx.move_to(self.x + ox, uy)
                ctx.line_to(self.x + ox + text_w, uy)
                ctx.stroke()
            if self.strikethrough:
                sy = self.y + oy - self.font_size * 0.30
                ctx.move_to(self.x + ox, sy)
                ctx.line_to(self.x + ox + text_w, sy)
                ctx.stroke()

    def draw(
        self, ctx: cairo.Context, base_image: Optional[Image.Image] = None
    ) -> None:
        if not self.text:
            return
        ctx.save()
        slant = cairo.FONT_SLANT_ITALIC if self.italic else cairo.FONT_SLANT_NORMAL
        weight = cairo.FONT_WEIGHT_BOLD if self.bold else cairo.FONT_WEIGHT_NORMAL
        ctx.select_font_face("Sans", slant, weight)
        ctx.set_font_size(self.font_size)

        if self.has_shadow:
            self._draw_text_pass(ctx, 2.5, 3.5, (0.04, 0.02, 0.10, 0.65))
        self._draw_text_pass(ctx, 0.0, 0.0, self.color)
        ctx.restore()


@dataclass
class CounterAnnotation(Annotation):
    x: float = 0.0
    y: float = 0.0
    number: int = 1
    radius: float = 16.0

    def get_bounds(self) -> Tuple[float, float, float, float]:
        return (
            self.x - self.radius,
            self.y - self.radius,
            self.x + self.radius,
            self.y + self.radius,
        )

    def hit_test(self, x: float, y: float, tol: float = 6.0) -> bool:
        return math.hypot(x - self.x, y - self.y) <= (self.radius + tol)

    def move(self, dx: float, dy: float) -> None:
        self.x += dx
        self.y += dy

    def resize_handle(self, handle_id: str, x: float, y: float) -> None:
        dist = math.hypot(x - self.x, y - self.y) / math.sqrt(2.0)
        self.radius = max(10.0, min(90.0, dist))

    def draw(
        self, ctx: cairo.Context, base_image: Optional[Image.Image] = None
    ) -> None:
        if self.has_shadow:
            ctx.save()
            ctx.arc(self.x + 3.0, self.y + 4.0, self.radius + 1.0, 0, 2 * math.pi)
            ctx.set_source_rgba(0.05, 0.02, 0.12, 0.5)
            ctx.fill()
            ctx.restore()

        ctx.save()
        ctx.arc(self.x, self.y, self.radius, 0, 2 * math.pi)
        ctx.set_source_rgba(*self.color)
        ctx.fill_preserve()
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.95)
        ctx.set_line_width(2.0)
        ctx.stroke()

        label = str(self.number)
        ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(self.radius * 1.1)
        ext = ctx.text_extents(label)
        ctx.set_source_rgba(1.0, 1.0, 1.0, 1.0)
        ctx.move_to(
            self.x - (ext.width / 2.0 + ext.x_bearing),
            self.y - (ext.height / 2.0 + ext.y_bearing),
        )
        ctx.show_text(label)
        ctx.restore()


@dataclass
class ImageAnnotation(BoxAnnotation):
    image: Optional[Image.Image] = None
    _surface: Optional[cairo.ImageSurface] = field(default=None, init=False, repr=False)

    def __deepcopy__(self, memo):
        return ImageAnnotation(
            color=self.color,
            width=self.width,
            has_shadow=self.has_shadow,
            x1=self.x1,
            y1=self.y1,
            x2=self.x2,
            y2=self.y2,
            image=self.image,
        )

    def draw(
        self, ctx: cairo.Context, base_image: Optional[Image.Image] = None
    ) -> None:
        if self.image is None:
            return
        x1, y1, x2, y2 = self.get_bounds()
        w, h = x2 - x1, y2 - y1
        if w < 2 or h < 2:
            return

        if self.has_shadow:
            ctx.save()
            for spread, alpha in ((8.0, 0.12), (5.0, 0.18), (2.0, 0.25)):
                ctx.set_source_rgba(0.04, 0.02, 0.10, alpha)
                ctx.rectangle(
                    x1 + 4.0 - spread / 2.0,
                    y1 + 6.0 - spread / 2.0,
                    w + spread,
                    h + spread,
                )
                ctx.fill()
            ctx.restore()

        if self._surface is None:
            self._surface = pil_to_cairo_surface(self.image)
        ctx.save()
        ctx.translate(x1, y1)
        ctx.scale(w / self.image.width, h / self.image.height)
        ctx.set_source_surface(self._surface, 0, 0)
        ctx.paint()
        ctx.restore()


def apply_torn_edge(img: Image.Image) -> Image.Image:
    rgba = img.convert("RGBA")
    w, h = rgba.size
    mask = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(mask)
    step = 10
    amp = 4
    for x in range(0, w, step):
        offset = amp if (x // step) % 2 == 0 else 0
        draw.polygon([(x, 0), (x + step, 0), (x + step // 2, offset)], fill=0)
        draw.polygon([(x, h), (x + step, h), (x + step // 2, h - offset)], fill=0)
    rgba.putalpha(mask)
    return rgba


def apply_drop_shadow(img: Image.Image, pad: int = 24) -> Image.Image:
    rgba = img.convert("RGBA")
    w, h = rgba.size
    out = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (w, h), (15, 10, 30, 140))
    shadow_layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    shadow_layer.paste(shadow, (pad, pad + 6), rgba.split()[3])
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=10))
    out = Image.alpha_composite(out, shadow_layer)
    out.paste(rgba, (pad, pad), rgba)
    return out


def render_composite(
    base_image: Image.Image,
    annotations: List[Annotation],
    drop_shadow: bool = False,
    torn_edge: bool = False,
) -> Image.Image:
    """Render the base image + all vector & pasted-image layers at 1:1 resolution."""
    base_rgba = base_image.convert("RGBA")
    surf = pil_to_cairo_surface(base_rgba)
    ctx = cairo.Context(surf)
    for ann in annotations:
        ann.draw(ctx, base_rgba)
    surf.flush()

    out = Image.frombuffer(
        "RGBA",
        (base_rgba.width, base_rgba.height),
        surf.get_data(),
        "raw",
        "BGRA",
        0,
        1,
    ).copy()

    if torn_edge:
        out = apply_torn_edge(out)
    if drop_shadow:
        out = apply_drop_shadow(out)
    return out
