"""Reusable widgets: font picker, text-style editor, crawl preview."""

from __future__ import annotations

import os
import time
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap, QOpenGLContext, QOffscreenSurface
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
                               QGroupBox, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox,
                               QToolButton, QToolTip, QVBoxLayout, QWidget, QWidgetAction, QStyle)

from .. import fonts
from . import theme
from ..look import Look, TextStyle


class ColorPicker(QPushButton):
    """Opaque RGB color with a swatch and editable hex value in the built-in picker."""
    changed = Signal(object)

    def __init__(self, parent=None, title="Font color"):
        super().__init__(parent)
        self.title = title
        self.set_value((1.0,1.0,1.0))
        self.clicked.connect(self._choose)

    def value(self):
        return self._color

    def set_value(self, value):
        self._color = tuple(value)
        color = QColor.fromRgbF(*self._color)
        swatch = QPixmap(18,18);swatch.fill(color)
        self.setIcon(QIcon(swatch))
        self.setText(color.name().upper())
        self.setAccessibleName(self.title + ' ' + color.name().upper())

    def _choose(self):
        color = QColorDialog.getColor(QColor.fromRgbF(*self._color),self,self.title,QColorDialog.DontUseNativeDialog)
        if color.isValid():
            self.set_value((color.redF(),color.greenF(),color.blueF()))
            self.changed.emit(self.value())


# --------------------------------------------------------------------------- #
# Font picker
# --------------------------------------------------------------------------- #

class FontPicker(QWidget):
    """Family + style combos backed by the installed-font scan, or a file."""

    changed = Signal(str)   # "Family:Style" or a path

    _families: Optional[Dict[str, List[fonts.FontFace]]] = None

    def __init__(self, parent=None):
        super().__init__(parent)
        if FontPicker._families is None:
            FontPicker._families = fonts.families()
        self.family = QComboBox()
        self.family.setAccessibleName('Font family')
        self.family.setToolTip('Font family, such as Arial or Libre Baskerville')
        self.family.setEditable(True)
        self.family.setInsertPolicy(QComboBox.NoInsert)
        self.family.addItems(sorted(self._families.keys(), key=str.lower))
        self.style = QComboBox()
        self.style.setAccessibleName('Font style / weight')
        self.style.setToolTip('Typeface style or weight, such as Regular, Bold or Italic')
        # Otherwise each combo is as wide as its longest font name and the row overflows.
        for combo, chars in ((self.family, 12), (self.style, 7)):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(chars)
        self.browse = QToolButton()
        self.browse.setText("…")
        self.browse.setToolTip("Choose a font file")
        self._path: Optional[str] = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.family, 3)
        lay.addWidget(self.style, 2)
        lay.addWidget(self.browse)

        self.family.currentTextChanged.connect(self._family_changed)
        self.style.currentTextChanged.connect(lambda _: self._emit())
        self.browse.clicked.connect(self._browse)

    def _family_changed(self, fam: str):
        self.style.blockSignals(True)
        self.style.clear()
        faces = self._families.get(fam) or []
        self.style.addItems([f.style for f in faces])
        # Prefer a book weight when switching family.
        for pref in ("Regular", "Medium", "Book", "Roman"):
            i = self.style.findText(pref)
            if i >= 0:
                self.style.setCurrentIndex(i)
                break
        self.style.blockSignals(False)
        self._path = None
        self._emit()

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Font file", "", "Fonts (*.ttf *.otf *.ttc)")
        if path:
            self.set_value(path)
            self._emit()

    def _emit(self):
        self.changed.emit(self.value())

    def value(self) -> str:
        if self._path:
            return self._path
        return f"{self.family.currentText()}:{self.style.currentText()}"

    def set_value(self, spec: str):
        self.blockSignals(True)
        self.family.blockSignals(True)
        self.style.blockSignals(True)
        if os.path.isfile(spec):
            self._path = spec
            self.family.setEditText(os.path.basename(spec))
            self.style.clear()
        else:
            self._path = None
            fam, _, sty = spec.partition(":")
            face = fonts.resolve(spec)
            if face:
                fam, sty = face.family, face.style
            i = self.family.findText(fam, Qt.MatchFixedString)
            if i >= 0:
                self.family.setCurrentIndex(i)
            else:
                self.family.setEditText(fam)
            self.style.clear()
            self.style.addItems([f.style for f in self._families.get(self.family.currentText(), [])])
            j = self.style.findText(sty, Qt.MatchFixedString)
            self.style.setCurrentIndex(j if j >= 0 else 0)
        self.style.blockSignals(False)
        self.family.blockSignals(False)
        self.blockSignals(False)


# --------------------------------------------------------------------------- #
# Text style editor
# --------------------------------------------------------------------------- #

def default_look(project):
    """Built-in defaults scaled to the current delivery resolution."""
    look = Look()
    look.resize(project.look.width, project.look.height)
    return look


def resettable(control, default, label, setter=None):
    """Wrap a control with an individual reset action; defaults stay dynamic."""
    wrapper = QWidget()
    row = QHBoxLayout(wrapper)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    row.addWidget(control, 1)
    button = QToolButton()
    button.setIcon(button.style().standardIcon(QStyle.SP_BrowserReload))
    button.setAccessibleName(f"Reset {label} to default")
    button.setToolTip(f"Reset {label} to the built-in default for this output resolution")
    button.clicked.connect(lambda: (setter or (control.setChecked if isinstance(control, QCheckBox)
                                               else control.setValue))(default()))
    control.reset_button = button
    row.addWidget(button)
    return wrapper


class StyleEditor(QGroupBox):
    changed = Signal()

    def __init__(self, title: str, style: TextStyle, parent=None, defaults=None):
        super().__init__(title, parent)
        self.style = style
        self.defaults = defaults or TextStyle
        self.font = FontPicker()
        self.color = ColorPicker()
        self.size = _spin(8, 400, " px")
        self.leading = _spin(0, 600, " px")
        self.tracking = _dspin(-20, 60, 0.5, " px")
        self.upper = QCheckBox("Uppercase")
        self.italic = QCheckBox("Italic")

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 6, 0, 2)
        column.setSpacing(6)
        metrics = QFormLayout()
        metrics.addRow("Font / weight", resettable(self.font, lambda: self.defaults().font, "font", self._reset_font))
        metrics.addRow("Font color", resettable(self.color, lambda: self.defaults().color, "font color", self._set_color))
        metrics.addRow("Font size", resettable(self.size, lambda: self.defaults().size, "font size"))
        metrics.addRow("Line spacing", resettable(self.leading, lambda: self.defaults().leading, "line spacing"))
        self.leading.setToolTip("Distance between text baselines, in output pixels.\n"
                                "Larger values spread lines apart; this is not extra padding.\n"
                                "Fit runtime may scale vertical spacing.")
        column.addLayout(metrics)
        self.advanced = QWidget()
        advanced_layout = QFormLayout(self.advanced)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.addRow("Letter spacing", resettable(self.tracking, lambda: self.defaults().tracking, "letter spacing"))
        flags = QHBoxLayout()
        flags.addWidget(resettable(self.upper, lambda: self.defaults().uppercase, "uppercase"))
        flags.addWidget(resettable(self.italic, lambda: self.defaults().italic, "italic"))
        flags.addStretch(1)
        advanced_layout.addRow(flags)
        column.addWidget(self.advanced)
        self.advanced.hide()

        self.load(style)
        self.color.changed.connect(self._set_color)
        self.font.changed.connect(self._apply)
        self.size.valueChanged.connect(self._apply)
        self.leading.valueChanged.connect(self._apply)
        self.tracking.valueChanged.connect(self._apply)
        self.upper.toggled.connect(self._apply)
        self.italic.toggled.connect(self._apply)

    def _set_color(self, value):
        self.style.color = tuple(value)
        self.color.set_value(value)
        self.changed.emit()

    def _reset_font(self, value):
        self.style.font = value
        self.font.set_value(value)
        self.changed.emit()

    def load(self, style: TextStyle):
        self.style = style
        for w in (self.size, self.leading, self.tracking, self.upper, self.italic):
            w.blockSignals(True)
        self.color.set_value(style.color)
        self.font.set_value(style.font)
        self.size.setValue(style.size)
        self.leading.setValue(style.leading)
        self.tracking.setValue(style.tracking)
        self.upper.setChecked(style.uppercase)
        self.italic.setChecked(style.italic)
        for w in (self.size, self.leading, self.tracking, self.upper, self.italic):
            w.blockSignals(False)

    def _apply(self, *_):
        self.style.font = self.font.value()
        self.style.size = self.size.value()
        self.style.leading = self.leading.value()
        self.style.tracking = self.tracking.value()
        self.style.uppercase = self.upper.isChecked()
        self.style.italic = self.italic.isChecked()
        self.changed.emit()


def _spin(lo: int, hi: int, suffix: str = "") -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    return s


def _dspin(lo: float, hi: float, step: float, suffix: str = "") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setDecimals(2)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    return s


# --------------------------------------------------------------------------- #
# Preview
# --------------------------------------------------------------------------- #

def pil_to_qimage(img: Image.Image) -> QImage:
    if img.mode == "L":
        data = img.tobytes()
        return QImage(data, img.width, img.height, img.width, QImage.Format_Grayscale8).copy()
    if img.mode != "RGB":
        img = img.convert("RGB")
    data = img.tobytes()
    return QImage(data, img.width, img.height, img.width * 3, QImage.Format_RGB888).copy()


def framing_guide_rect(frame: QRectF, ratio: float) -> QRectF:
    """Largest centered rectangle of the requested aspect ratio inside the frame."""
    width = min(frame.width(), frame.height() * ratio)
    height = width / ratio
    return QRectF(frame.center().x() - width / 2, frame.center().y() - height / 2, width, height)


class _FrameViewMixin:
    """Shows the delivery frame at a given frame number, scaled to fit.

    Logos are live objects: click one to select it, drag to move it. The view
    only reports what happened (logo_selected / logo_moved, in delivery px);
    the owner stores the offset and rebuilds.
    """

    credit_selected = Signal(int, str, int, bool)
    selection_changed = Signal(object)
    group_moved = Signal(object, int, int)
    logo_scaled = Signal(str, float)
    logo_selected = Signal(str)          # label, or "" when the selection is cleared
    logo_moved = Signal(str, int, int)   # label, dx, dy to add to its offset
    nudge = Signal(int)                  # arrow keys: frames to step
    section = Signal(int)                # up/down: previous (-1) / next (+1) section

    MARGIN = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 180)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.review_boxes = []
        self.hit_regions = []
        self.logos: list = []            # layout.LogoItem, in content px
        self.selected = ""
        self.selection = set()
        self._resizing = False
        self._resize_factor = 1.0
        self._press: Optional[QPointF] = None
        self._drag = (0, 0)              # delivery px, shown until the rebuild lands
        self._guides: list = []          # ("v", x) / ("h", content y) snap lines, delivery px
        self.strip: Optional[QImage] = None   # whole crawl at preview scale
        self.scale = 0.25
        self.frame = 0
        self.speed = 10
        self.head = 0
        self.width_px = 3840
        self.height_px = 2160
        self.panels: List[Tuple[int, int]] = []
        self.show_cuts = False
        self.show_title_safe = False
        self.ratio_guides = []
        self.show_safe = False           # 90% action-safe box
        self.snap_grid = False
        self.grid_spacing = 100
        self.guide_x = []
        self.guide_y = []
        self.show_centre = False         # the column centre line
        self.centre_x = 1920
        self.busy = False                # a rebuild is pending: what's shown is stale

    def set_strip(self, strip: Optional[QImage], scale: float, width_px: int, height_px: int,
                  speed: int, head: int, panels: List[Tuple[int, int]]):
        self.strip, self.scale = strip, scale
        self.width_px, self.height_px = width_px, height_px
        self.speed, self.head, self.panels = speed, head, panels
        self.update()

    def set_frame(self, f: int):
        self.frame = f
        self.update()

    def set_busy(self, on: bool):
        if on != self.busy:
            self.busy = on
            self.update()

    def set_logos(self, logos):
        """New layout: positions are authoritative again, so drop any drag ghost."""
        self.logos = list(logos)
        self.selection.intersection_update(lg.label for lg in self.logos)
        self._resizing = False
        self._resize_factor = 1.0
        self._drag = (0, 0)
        if self.selected and not any(lg.label == self.selected for lg in self.logos):
            self.selected = ""
            self.logo_selected.emit("")
        self.update()

    def select_logo(self, label: str):
        self.selection = {label} if label else set()
        if label != self.selected:
            self.selected = label
            self._drag = (0, 0)
            self.logo_selected.emit(label)
            self.update()

    def sizeHint(self) -> QSize:
        return QSize(960, 540)

    # ---- geometry ----------------------------------------------------------

    def _geom(self):
        """(ox, oy, w, h, k, content_top): frame rect on screen, display px per
        delivery px, and the content's top in delivery px from the frame top."""
        aspect = self.width_px / self.height_px
        m = self.MARGIN
        w = max(1, self.width() - 2 * m)
        h = int(w / aspect)
        if h > self.height() - 2 * m:
            h = max(1, self.height() - 2 * m)
            w = int(h * aspect)
        ox, oy = (self.width() - w) // 2, (self.height() - h) // 2
        k = h / self.height_px
        content_top = self.height_px - (self.frame - self.head) * self.speed
        return ox, oy, w, h, k, content_top

    def logo_rect(self, lg, offset=(0, 0)) -> QRectF:
        ox, oy, _, _, k, content_top = self._geom()
        return QRectF(ox + (lg.x + offset[0]) * k, oy + (content_top + lg.y + offset[1]) * k, lg.w * k, lg.h * k)

    def logo_at(self, pos):
        for lg in reversed(self.logos):
            if self.logo_rect(lg).contains(pos):
                return lg
        return None

    def _selected_item(self):
        return next((lg for lg in self.logos if lg.label == self.selected), None)

    # ---- keyboard ----------------------------------------------------------

    def keyPressEvent(self, ev):
        big = 10 if ev.modifiers() & Qt.ShiftModifier else 1
        key = ev.key()
        if self.selected and key in (Qt.Key_Left,Qt.Key_Right,Qt.Key_Up,Qt.Key_Down):
            if self.busy:
                return
            dx = -big if key == Qt.Key_Left else big if key == Qt.Key_Right else 0
            dy = -big if key == Qt.Key_Up else big if key == Qt.Key_Down else 0
            labels = set(self.selection) or {self.selected}
            if len(labels)>1 or hasattr(self, 'layers'):
                self.group_moved.emit(labels,dx,dy)
            else:
                self.logo_moved.emit(self.selected,dx,dy)
            ev.accept()
            return
        if key == Qt.Key_Left:
            self.nudge.emit(-big)
        elif key == Qt.Key_Right:
            self.nudge.emit(big)
        elif key == Qt.Key_Up:
            self.section.emit(-1)
        elif key == Qt.Key_Down:
            self.section.emit(1)
        elif key == Qt.Key_Escape and self.selected:
            self.select_logo("")
        else:
            super().keyPressEvent(ev)

    # ---- mouse -------------------------------------------------------------

    def mouseDoubleClickEvent(self, ev):
        region = self.credit_at(ev.position()) if ev.button() == Qt.LeftButton else None
        if region and region.row > 0:
            self._press = None
            self.credit_selected.emit(region.row, region.target, region.column, True)
            ev.accept()
        else:
            super().mouseDoubleClickEvent(ev)

    def credit_at(self, pos):
        if self.busy or self.strip is None:
            return None
        ox,oy,w,h,k,top = self._geom()
        if not (ox <= pos.x() <= ox+w and oy <= pos.y() <= oy+h):
            return None
        x,y = (pos.x()-ox)/k, (pos.y()-oy)/k-top
        return next((r for r in reversed(self.hit_regions) if r.contains(x,y)), None)

    def _resize_handle(self):
        item = self._selected_item()
        if item is None or self.busy or len(getattr(self, 'selection', [self.selected])) != 1:
            return QRectF()
        rect = self._resize_rect(self.logo_rect(item))
        return QRectF(rect.right()-5, rect.bottom()-5, 10, 10)

    def _resize_rect(self, rect):
        result = QRectF(rect)
        result.setSize(QSize(int(round(rect.width()*self._resize_factor)), int(round(rect.height()*self._resize_factor))))
        result.moveCenter(rect.center())
        return result

    def _begin_resize(self, ev):
        if ev.button() == Qt.LeftButton and self._resize_handle().adjusted(-4,-4,4,4).contains(ev.position()) and not self._resize_handle().isEmpty():
            self._resizing = True
            self._press = ev.position()
            self._resize_origin = self.logo_rect(self._selected_item())
            self._resize_factor = 1.0
            self.setCursor(Qt.SizeFDiagCursor)
            return True
        return False

    def _finish_resize(self):
        if not self._resizing:
            return False
        self._resizing = False
        self._press = None
        if abs(self._resize_factor-1) > .001:
            self.logo_scaled.emit(self.selected, self._resize_factor)
        self.update()
        return True

    def mousePressEvent(self, ev):
        if self._begin_resize(ev):
            return
        if ev.button() != Qt.LeftButton:
            return
        self.setFocus()
        lg = self.logo_at(ev.position())
        toggle = bool(ev.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier | Qt.MetaModifier))
        already_selected = lg is not None and lg.label in self.selection
        selection = set(self.selection)
        if toggle and lg:
            selection.symmetric_difference_update({lg.label})
        elif not already_selected:
            selection = {lg.label} if lg else set()
        region = self.credit_at(ev.position())
        if region and region.row > 0:
            self.credit_selected.emit(region.row, region.target, region.column, False)
        self._drag = (0, 0)
        label = lg.label if lg and lg.label in selection else next(iter(selection), '')
        self.select_logo(label)
        self.selection = selection
        self.selection_changed.emit(set(selection))
        self._press = ev.position() if already_selected and not toggle else None
        self._drag_started = False
        self._guides = []

    def mouseMoveEvent(self, ev):
        if self._resizing:
            delta = ev.position()-self._press
            if delta.manhattanLength() < QApplication.startDragDistance() and self._resize_factor == 1:
                return
            rect = self._resize_origin
            vector = ev.position()-rect.center()
            w,h = rect.width()/2,rect.height()/2
            self._resize_factor = max(.05, min(10., (vector.x()*w+vector.y()*h)/max(1.,w*w+h*h)))
            self.update()
            return
        if not self._resize_handle().isEmpty() and self._resize_handle().adjusted(-4,-4,4,4).contains(ev.position()) and self._press is None:
            self.setCursor(Qt.SizeFDiagCursor)
            return
        if self._press is None:
            self.setCursor(Qt.OpenHandCursor if self.logo_at(ev.position()) else
                           Qt.PointingHandCursor if self.credit_at(ev.position()) else Qt.ArrowCursor)
            return
        k = self._geom()[4]
        d = ev.position() - self._press
        if not self._drag_started:
            if d.manhattanLength() < QApplication.startDragDistance():
                return
            self._drag_started = True
        dx, dy = int(round(d.x() / k)), int(round(d.y() / k))
        if ev.modifiers() & Qt.ShiftModifier:   # constrain to one axis
            dx, dy = (dx, 0) if abs(dx) >= abs(dy) else (0, dy)
        self._guides = []
        if not ev.modifiers() & Qt.AltModifier:  # Alt: place freely
            dx, dy = self._snap(dx, dy, SNAP_PX / k)
        self._drag = (dx, dy)
        self.setCursor(Qt.ClosedHandCursor)
        self.update()

    def _snap(self, dx: int, dy: int, reach: float):
        """Pull the dragged logo onto nearby alignments and record guide lines.

        Per axis, the closest of: its automatic position, the frame's centre
        line, and the centres/edges of the other logos.
        """
        sel = self._selected_item()
        if sel is None:
            return dx, dy
        others = [lg for lg in self.logos if lg is not sel]
        cx, cy = sel.x + sel.w / 2, sel.y + sel.h / 2

        # (offset that achieves the alignment, guide position)
        xs = [(-sel.dx, cx - sel.dx), (self.width_px / 2 - cx, self.width_px / 2)]
        ys = [(-sel.dy, cy - sel.dy)]
        xs += [(value-cx,value) for value in self.guide_x]
        ys += [(value-cy,value) for value in self.guide_y]
        if self.snap_grid:
            step = max(20,self.grid_spacing)
            xs.append((round((sel.x+dx)/step)*step-sel.x,round((sel.x+dx)/step)*step))
            ys.append((round((sel.y+dy)/step)*step-sel.y,round((sel.y+dy)/step)*step))
        for o in others:
            xs += [(o.x + o.w / 2 - cx, o.x + o.w / 2), (o.x - sel.x, o.x), (o.x + o.w - sel.x - sel.w, o.x + o.w)]
            ys += [(o.y + o.h / 2 - cy, o.y + o.h / 2), (o.y - sel.y, o.y), (o.y + o.h - sel.y - sel.h, o.y + o.h)]

        def nearest(value, options):
            target, guide = min(options, key=lambda t: abs(t[0] - value))
            return (int(round(target)), guide) if abs(target - value) <= reach else (value, None)

        dx, gx = nearest(dx, xs)
        dy, gy = nearest(dy, ys)
        if gx is not None:
            self._guides.append(("v", gx))
        if gy is not None:
            self._guides.append(("h", gy))
        return dx, dy

    def mouseReleaseEvent(self, ev):
        if self._finish_resize():
            return
        if self._press is None:
            return
        self._press = None
        self._guides = []
        self.setCursor(Qt.OpenHandCursor)
        self.update()
        if self._drag != (0, 0) and self.selected:
            # Keep showing the ghost until set_logos() delivers the new layout.
            if len(self.selection) > 1:
                self.group_moved.emit(set(self.selection), *self._drag)
            else:
                self.logo_moved.emit(self.selected, *self._drag)

    # ---- paint -------------------------------------------------------------

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.BG))
        ox, oy, w, h, k, content_top = self._geom()
        target = QRect(ox, oy, w, h)
        p.fillRect(target, Qt.black)
        if self.strip is None:
            self._paint_empty(p, target)
        else:
            # Keep the translation fractional at display scale. Rounding here
            # alternated 2/3-pixel steps for a 10px/frame quarter-size preview.
            p.save()
            p.setClipRect(target)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            dst = QRectF(ox, oy + content_top * k, w,
                         self.strip.height() / self.scale * k)
            self._draw_strip(p, dst, target)
            if self.review_boxes:
                p.save()
                p.setPen(QPen(QColor(theme.ACCENT), 2))
                p.setBrush(theme.color(theme.ACCENT, 34))
                for left,top,right,bottom in self.review_boxes:
                    rect=QRectF(ox+left*k,oy+(content_top+top)*k,(right-left)*k,(bottom-top)*k)
                    p.drawRoundedRect(rect.adjusted(-3,-2,3,2),3,3)
                p.restore()
            sel = self._selected_item()
            for sel in [lg for lg in self.logos if lg.label in self.selection or lg.label == self.selected]:
                here = self.logo_rect(sel)
                moved = self._resize_rect(self.logo_rect(sel, self._drag))
                if self._drag != (0, 0) or self._resize_factor != 1:
                    # Lift the logo out of the strip and show it where it is being dropped.
                    s = self.scale
                    p.fillRect(here, Qt.black)
                    p.drawImage(moved, self.strip, QRectF(sel.x * s, sel.y * s, sel.w * s, sel.h * s))
                p.setRenderHint(QPainter.Antialiasing, False)
                p.setPen(QPen(QColor(theme.ACCENT), 1.5))
                p.setBrush(Qt.NoBrush)
                p.drawRect(moved.adjusted(-2, -2, 2, 2))
                p.fillRect(self._resize_handle(), QColor(theme.ACCENT))
                p.setPen(QPen(theme.color(theme.ACCENT, 170), 1, Qt.DashLine))
                for axis, at in self._guides:
                    if axis == "v":
                        p.drawLine(QPointF(ox + at * k, oy), QPointF(ox + at * k, oy + h))
                    else:
                        yy = oy + (content_top + at) * k
                        p.drawLine(QPointF(ox, yy), QPointF(ox + w, yy))
            p.restore()
            if self.show_cuts:
                p.setPen(QPen(theme.color(theme.WARNING, 170), 1, Qt.DashLine))
                for top, _ in self.panels[1:]:
                    y = content_top + top
                    if 0 <= y < self.height_px:
                        yy = oy + int(y * h / self.height_px)
                        p.drawLine(ox, yy, ox + w, yy)
        self._paint_reference_guides(p, QRectF(target))
        p.setPen(QPen(QColor(theme.BORDER)))
        p.setBrush(Qt.NoBrush)
        p.drawRect(target.adjusted(0, 0, -1, -1))
        if self.hasFocus():
            p.setPen(QPen(theme.color(theme.ACCENT, 120)))
            p.drawRect(target.adjusted(0, 0, -1, -1))
        if self.busy and self.strip is not None:
            self._paint_pill(p, target, "Updating…")
        p.end()

    def _paint_reference_guides(self, painter, frame):
        painter.save()
        painter.setClipRect(frame)
        painter.setBrush(Qt.NoBrush)
        for enabled, inset, opacity in ((self.show_safe, 0.05, 95), (self.show_title_safe, 0.10, 130)):
            if enabled:
                painter.setPen(QPen(theme.color("#ffffff", opacity), 1, Qt.DashLine))
                painter.drawRect(frame.adjusted(frame.width()*inset, frame.height()*inset,
                                               -frame.width()*inset, -frame.height()*inset))
        if self.show_centre:
            painter.setPen(QPen(theme.color("#ffffff", 95), 1))
            x = frame.x() + self.centre_x / self.width_px * frame.width()
            painter.drawLine(QPointF(x, frame.top()), QPointF(x, frame.bottom()))
        font = painter.font(); font.setPixelSize(11); painter.setFont(font)
        colors = {2.39: theme.ACCENT, 1.85: "#e8ba70", 2.00: "#88d0b5"}
        for ratio in self.ratio_guides:
            guide = framing_guide_rect(frame, ratio)
            painter.setPen(QPen(theme.color(colors[ratio], 180), 1, Qt.DashLine))
            painter.drawRect(guide.adjusted(0.5, 0.5, -0.5, -0.5))
            painter.drawText(guide.adjusted(8, 3, -8, -3), Qt.AlignLeft | Qt.AlignTop, f"{ratio:.2f}:1")
        painter.restore()

    def _draw_strip(self, painter, destination, viewport):
        painter.drawImage(destination, self.strip, QRectF(self.strip.rect()))

    def _paint_empty(self, p: QPainter, target: QRect):
        p.setPen(QColor(theme.TEXT))
        f = QFont(p.font())
        f.setPixelSize(17)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        title = "Updating…" if self.busy else "Drop a credits sheet here"
        p.drawText(target.adjusted(0, -14, 0, -14), Qt.AlignCenter, title)
        if not self.busy:
            f.setPixelSize(13)
            f.setWeight(QFont.Normal)
            p.setFont(f)
            p.setPen(QColor(theme.MUTED))
            p.drawText(target.adjusted(0, 16, 0, 16), Qt.AlignCenter,
                       "Spreadsheet, credit document or EasyCrawl project")

    def _paint_pill(self, p: QPainter, target: QRect, label: str):
        p.setRenderHint(QPainter.Antialiasing, True)
        f = QFont(p.font())
        f.setPixelSize(11)
        p.setFont(f)
        tw = p.fontMetrics().horizontalAdvance(label)
        r = QRectF(target.right() - tw - 30, target.top() + 10, tw + 20, 22)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.color(theme.RAISED, 230))
        p.drawRoundedRect(r, 11, 11)
        p.setPen(QColor(theme.MUTED))
        p.drawText(r, Qt.AlignCenter, label)


LOGO_DEFAULTS = {"invert": False, "scale": 1.0, "dx": 0, "dy": 0, "black": 0, "white": 100, "mode": "original", "color": [1.0, 1.0, 1.0]}
SNAP_PX = 7   # display px within which a dragged logo snaps to an alignment


class FrameView(_FrameViewMixin, QWidget):
    pass


class FloatingLogoInspector(QFrame):
    """A child overlay that never participates in the preview layout."""

    def __init__(self, view, bar):
        super().__init__(view)
        self.setObjectName("inspector")
        self.setAttribute(Qt.WA_NoMousePropagation)
        self._position = None
        self._grab = None
        self.handle = QLabel("⠿  Logo adjustments")
        self.handle.setCursor(Qt.OpenHandCursor)
        self.handle.setToolTip("Drag to move the logo controls")
        self.handle.installEventFilter(self)
        close = QToolButton()
        close.setText("×")
        close.setAccessibleName("Close logo adjustments")
        close.setToolTip("Close and deselect logo")
        close.setProperty("flat", True)
        close.clicked.connect(lambda: view.select_logo(""))
        self.header = header = QHBoxLayout()
        header.addWidget(self.handle, 1)
        header.addWidget(close)
        self.body = QScrollArea()
        self.body.setFrameShape(QFrame.NoFrame)
        self.body.setWidget(bar)
        self.body.setWidgetResizable(True)
        bar.setObjectName("floatingLogoControls")
        bar.show()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 8)
        layout.setSpacing(2)
        layout.addLayout(header)
        layout.addWidget(self.body)
        self.hide()
        view.installEventFilter(self)

    def present(self, visible):
        if visible:
            self._place()
            self.show()
            self.raise_()
        else:
            self.hide()

    def _place(self):
        view = self.parentWidget()
        size = self.body.widget().sizeHint()
        width = min(view.width(), size.width() + 22)
        height = min(view.height(), size.height() + self.header.sizeHint().height() + 20)
        self.resize(width, height)
        self._move_inside(self._position if self._position is not None else QPoint(view.width() - width - 12, 12))

    def _move_inside(self, pos):
        view = self.parentWidget()
        self.move(max(0, min(pos.x(), view.width() - self.width())),
                  max(0, min(pos.y(), view.height() - self.height())))

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Resize and not self.isHidden():
            self._place()
        if obj is self.handle:
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._grab = event.globalPosition().toPoint() - self.pos()
                self.handle.setCursor(Qt.ClosedHandCursor)
                return True
            if event.type() == QEvent.MouseMove and self._grab is not None:
                self._move_inside(event.globalPosition().toPoint() - self._grab)
                self._position = self.pos()
                return True
            if event.type() == QEvent.MouseButtonRelease:
                self._grab = None
                self.handle.setCursor(Qt.OpenHandCursor)
                return True
        return super().eventFilter(obj, event)


class LogoBar(QFrame):
    """Exact values for the logo selected in the preview. Shown above the viewer."""

    changed = Signal(str, dict)   # label, {invert, scale, dx, dy, black, white}
    auto_requested = Signal(str)  # label: pick the black point from the artwork's background

    def __init__(self, parent=None, *, compact=False):
        super().__init__(parent)
        self.setObjectName("inspector")
        self.label = ""
        self.name = QLabel()
        self.name.setProperty("role", "caption")
        self.dx = _spin(-8192, 8192, " px")
        self.dy = _spin(-8192, 8192, " px")
        self.scale = _spin(5, 1000, " %")
        for widget in (self.dx, self.dy, self.scale):
            widget.setFixedWidth(84)
        self.mode = QComboBox()
        for title, value in (("Original", "original"), ("Grayscale", "grayscale"), ("Solid color", "solid")):
            self.mode.addItem(title, value)
        self.color = ColorPicker(title="Logo color")
        self.mode.setToolTip("Keep the artwork's colors, remove color, or use one solid color.")
        self.invert = QCheckBox("Invert light/dark")
        self.invert.setToolTip("Reverse light and dark before cleaning the background and brightening the logo.")
        self.black = _spin(0, 95, " %")
        self.white = _spin(5, 100, " %")
        self.clean = QSlider(Qt.Horizontal)
        self.clean.setRange(0, 95)
        self.brighten = QSlider(Qt.Horizontal)
        self.brighten.setRange(0, 95)
        for slider in (self.clean, self.brighten):
            slider.setMaximumWidth(120)
            slider.setMinimumWidth(55)
        self.clean.setToolTip("Raise to remove a dark background. Too much can remove fine detail.")
        self.brighten.setToolTip("Raise to make gray artwork brighter. Too much can remove shading.")
        self.auto = QToolButton()
        self.auto.setText("Auto")
        self.auto.setToolTip("Clean a dark background using the artwork's corners.")
        self.advanced = QToolButton()
        self.advanced.setText("Advanced levels")
        menu = QMenu(self.advanced)
        panel = QWidget()
        form = QFormLayout(panel)
        form.addRow("Black point", self.black)
        form.addRow("White point", self.white)
        action = QWidgetAction(menu)
        action.setDefaultWidget(panel)
        menu.addAction(action)
        menu.addSeparator()
        menu.addAction("Reset size and position", self._reset_transform)
        self.advanced.setMenu(menu)
        self.advanced.setPopupMode(QToolButton.InstantPopup)
        self.reset = QToolButton()
        self.reset.setText("Reset appearance")
        self.reset.setToolTip("Reset color and levels; keep size, position and crop.")

        def captioned(row, text_, widget):
            caption = QLabel(text_)
            caption.setProperty("role", "caption")
            row.addWidget(caption)
            row.addWidget(widget)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(*((6, 4, 6, 4) if compact else (10, 6, 8, 6)))
        lay.setSpacing(4)

        def row():
            line = QHBoxLayout()
            line.setSpacing(6)
            lay.addLayout(line)
            return line

        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        if compact:
            lay.addWidget(self.name)
        place = row()
        if not compact:
            place.addWidget(self.name, 1)
        for text_, widget in (("X", self.dx), ("Y", self.dy), ("Size", self.scale)):
            captioned(place, text_, widget)
        tone = row()
        captioned(tone, "Clean background", self.clean)
        tone.addWidget(self.auto)
        if compact:
            tone = row()
        captioned(tone, "Brighten logo", self.brighten)
        tone.addStretch(1)
        tone.addWidget(self.advanced)
        colors = row()
        captioned(colors, "Logo color", self.mode)
        colors.addWidget(self.color)
        if compact:
            colors = row()
        colors.addWidget(self.invert)
        colors.addStretch(1)
        colors.addWidget(self.reset)
        for widget in (self.dx, self.dy, self.scale, self.black, self.white):
            widget.valueChanged.connect(self._emit)
        self.invert.toggled.connect(self._emit)
        self.mode.currentIndexChanged.connect(self._emit)
        self.color.changed.connect(self._emit)
        self.clean.valueChanged.connect(self.black.setValue)
        self.brighten.valueChanged.connect(lambda value: self.white.setValue(100 - value))
        self.reset.clicked.connect(self._reset_appearance)
        self.auto.clicked.connect(lambda: self.label and self.auto_requested.emit(self.label))
        self._controls = (self.dx, self.dy, self.scale, self.invert, self.mode, self.color, self.clean, self.brighten, self.black, self.white, self.auto, self.reset, self.advanced)
        self.load("", {})
        self.hide()

    def load(self, label: str, cfg: dict):
        self.label = label
        cfg = {**LOGO_DEFAULTS, **(cfg or {})}
        widgets = (self.dx, self.dy, self.scale, self.invert, self.mode, self.black, self.white, self.clean, self.brighten)
        for widget in widgets:
            widget.blockSignals(True)
        self.name.setText(label or "Select a logo to adjust")
        self.name.setToolTip(label)
        self.black.setValue(int(cfg["black"]))
        self.white.setValue(int(cfg["white"]))
        self.dx.setValue(int(cfg["dx"]))
        self.dy.setValue(int(cfg["dy"]))
        self.scale.setValue(int(round(float(cfg["scale"]) * 100)))
        self.invert.setChecked(bool(cfg["invert"]))
        self.mode.setCurrentIndex(max(0, self.mode.findData(cfg["mode"])))
        self.color.set_value(cfg["color"])
        self.clean.setValue(self.black.value())
        self.brighten.setValue(100 - self.white.value())
        for widget in widgets:
            widget.blockSignals(False)
        for widget in self._controls:
            widget.setEnabled(bool(label))
        self.color.setEnabled(bool(label) and self.mode.currentData() == "solid")

    def values(self) -> dict:
        # The white point stays above the black point, or the logo would vanish.
        black = self.black.value()
        return {"invert": self.invert.isChecked(), "mode": self.mode.currentData(), "color": list(self.color.value()),
                "scale": self.scale.value() / 100,
                "dx": self.dx.value(), "dy": self.dy.value(),
                "black": black, "white": max(self.white.value(), black + 2)}

    def _reset_appearance(self):
        if self.label:
            cfg = self.values()
            cfg.update({key: LOGO_DEFAULTS[key] for key in ("invert", "mode", "color", "black", "white")})
            self.load(self.label, cfg)
            self._emit()

    def _reset_transform(self):
        if self.label:
            cfg = self.values()
            cfg.update(dx=0, dy=0, scale=1.0)
            self.load(self.label, cfg)
            self._emit()

    def _emit(self, *_):
        if self.label:
            cfg = self.values()
            self.load(self.label, cfg)
            self.changed.emit(self.label, cfg)


class Timeline(QSlider):
    """The scrub bar: a QSlider that draws itself, with a tick per section.

    Click anywhere to jump there (a click near a tick lands on it); hover a
    tick to see its section name.
    """

    PAD = 8
    SNAP = 6      # px within which a click lands on a marker

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.markers: List[Tuple[int, str]] = []   # (frame, section name), ascending
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedHeight(28)
        self.setCursor(Qt.PointingHandCursor)

    def set_markers(self, markers):
        self.markers = sorted((int(f), str(t)) for f, t in markers)
        self.update()

    def _x(self, value: int) -> float:
        span = max(1, self.maximum() - self.minimum())
        return self.PAD + (self.width() - 2 * self.PAD) * (value - self.minimum()) / span

    def _value(self, x: float) -> int:
        span = self.maximum() - self.minimum()
        frac = (x - self.PAD) / max(1, self.width() - 2 * self.PAD)
        return int(round(self.minimum() + span * min(1.0, max(0.0, frac))))

    def _marker_near(self, x: float):
        best = min(self.markers, key=lambda m: abs(self._x(m[0]) - x), default=None)
        return best if best and abs(self._x(best[0]) - x) <= self.SNAP else None

    def jump(self, direction: int):
        """Go to the previous (-1) or next (+1) section marker."""
        v = self.value()
        if direction > 0:
            target = next((f for f, _ in self.markers if f > v), None)
        else:
            target = next((f for f, _ in reversed(self.markers) if f < v), None)
        if target is not None:
            self.setValue(target)

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton:
            return
        marker = self._marker_near(ev.position().x())
        self.setSliderDown(True)
        self.setValue(marker[0] if marker else self._value(ev.position().x()))

    def mouseMoveEvent(self, ev):
        if self.isSliderDown():
            self.setValue(self._value(ev.position().x()))
            return
        marker = self._marker_near(ev.position().x())
        if marker:
            QToolTip.showText(ev.globalPosition().toPoint(), marker[1], self)
        else:
            QToolTip.hideText()

    def mouseReleaseEvent(self, ev):
        self.setSliderDown(False)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        mid = self.height() / 2 + 3
        left, right = self.PAD, self.width() - self.PAD
        x = self._x(self.value())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.BORDER))
        p.drawRoundedRect(QRectF(left, mid - 2, right - left, 4), 2, 2)
        p.setBrush(QColor(theme.ACCENT if self.isEnabled() else theme.FAINT))
        p.drawRoundedRect(QRectF(left, mid - 2, max(0.0, x - left), 4), 2, 2)
        p.setPen(QPen(QColor(theme.MUTED), 1.2))
        for frame, _ in self.markers:
            mx = self._x(frame)
            p.drawLine(QPointF(mx, mid - 11), QPointF(mx, mid - 5))
        p.setPen(QPen(QColor(theme.BG), 2))
        p.setBrush(QColor(theme.TEXT))
        p.drawEllipse(QPointF(x, mid), 6, 6)
        p.end()


def _transport_icon(kind: str) -> QIcon:
    pm = QPixmap(32, 32)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(theme.TEXT))
    if kind == "play":
        path = QPainterPath()
        path.moveTo(5, 3)
        path.lineTo(13.5, 8)
        path.lineTo(5, 13)
        path.closeSubpath()
        p.drawPath(path)
    else:
        p.drawRoundedRect(QRectF(4, 3, 3, 10), 1, 1)
        p.drawRoundedRect(QRectF(9, 3, 3, 10), 1, 1)
    p.end()
    return QIcon(pm)


class GpuFrameView(_FrameViewMixin, QOpenGLWidget):
    """Same preview and interactions, with cached tiles drawn through OpenGL.

    Tiling avoids GPU texture-height limits on very long credits. Only visible
    tiles are drawn; the CPU-rendered strip remains the source of truth.
    """
    TILE_HEIGHT = 1024

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tiles = []

    def set_strip(self, strip, *args):
        self._tiles = []
        if strip is not None:
            for top in range(0, strip.height(), self.TILE_HEIGHT):
                # One overlapping pixel at each edge keeps filtered tile joins seamless.
                start = max(0, top - 1)
                end = min(strip.height(), top + self.TILE_HEIGHT + 1)
                self._tiles.append((top, QPixmap.fromImage(strip.copy(0, start, strip.width(), end-start)), start))
        super().set_strip(strip, *args)

    def paintEvent(self, event):
        QOpenGLWidget.paintEvent(self, event)

    def paintGL(self):
        _FrameViewMixin.paintEvent(self, None)

    def _draw_strip(self, painter, destination, viewport):
        ratio = destination.height() / self.strip.height()
        for top, pixmap, start in self._tiles:
            height = min(self.TILE_HEIGHT, self.strip.height() - top)
            tile = QRectF(destination.x(), destination.y() + top * ratio,
                          destination.width(), height * ratio)
            if not tile.intersects(QRectF(viewport)):
                continue
            painter.save()
            painter.setClipRect(tile, Qt.IntersectClip)
            expanded = QRectF(destination.x(), destination.y() + start * ratio,
                              destination.width(), pixmap.height() * ratio)
            painter.drawPixmap(expanded, pixmap, QRectF(pixmap.rect()))
            painter.restore()


def create_frame_view():
    settings = QSettings("easycrawl", "EasyCrawl")
    enabled = settings.value("preview/gpu", True, type=bool)
    if not enabled or QApplication.platformName() in ("offscreen", "minimal"):
        return FrameView()
    # Check the platform's context before choosing the accelerated widget.
    context = QOpenGLContext()
    surface = QOffscreenSurface()
    surface.create()
    if not context.create() or not context.makeCurrent(surface):
        return FrameView()
    context.doneCurrent()
    return GpuFrameView()


def panel_expand_icon(restoring=False):
    """Small high-contrast corner/overlapping-window icons for the dark toolbar."""
    pixmap = QPixmap(18, 18)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(theme.TEXT), 1.5))
    painter.setBrush(Qt.NoBrush)
    if restoring:
        painter.drawPolyline([QPointF(7, 5), QPointF(7, 3), QPointF(15, 3), QPointF(15, 11), QPointF(13, 11)])
        painter.drawRect(QRectF(3, 6, 9, 9))
    else:
        for points in (((3, 7), (3, 3), (7, 3)), ((11, 3), (15, 3), (15, 7)),
                       ((15, 11), (15, 15), (11, 15)), ((7, 15), (3, 15), (3, 11))):
            painter.drawPolyline([QPointF(x, y) for x, y in points])
    painter.end()
    return QIcon(pixmap)


class PreviewPanel(QWidget):
    """The frame, its logo controls, and the transport."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = create_frame_view()
        self.logo_bar = LogoBar(compact=True)
        self.logo_overlay = FloatingLogoInspector(self.view, self.logo_bar)

        self.slider = Timeline()
        self.slider.setRange(0, 0)
        self.slider.setToolTip("Click to jump · ticks are sections")
        self._icons = {False: _transport_icon("play"), True: _transport_icon("pause")}
        self.play = QToolButton()
        self.play.setProperty("flat", True)
        self.play.setIcon(self._icons[False])
        self.play.setCheckable(True)
        self.play.setToolTip("Play / pause  (Space)\n← → step a frame, Shift for 10 · ↑ ↓ previous / next section")
        mono = QFont("Menlo")
        mono.setStyleHint(QFont.Monospace)
        mono.setPixelSize(12)
        self.readout = QLabel("—")
        self.readout.setFont(mono)
        self.readout.setMinimumWidth(92)
        self.duration = QLabel("")
        self.duration.setFont(mono)
        self.duration.setProperty("role", "caption")

        self.guides = QToolButton()
        self.guides.setText("Guides")
        self.guides.setProperty("flat", True)
        self.guides.setProperty("menu", True)
        self.guides.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.guides)
        self.safe = QAction("Action-safe (90%)", self, checkable=True)
        self.title_safe = QAction("Title-safe (80%)", self, checkable=True)
        self.aspect_guides = {ratio: QAction(f"{ratio:.2f}:1 framing", self, checkable=True)
                              for ratio in (2.39, 1.85, 2.00)}
        self.centre = QAction("Column centre line", self, checkable=True)
        self.cuts = QAction("Panel cuts", self, checkable=True)
        self.guide_actions = (self.safe, self.title_safe, self.centre, self.cuts, *self.aspect_guides.values())
        for action in self.guide_actions:
            menu.addAction(action)
            action.toggled.connect(self._overlays_changed)
        self.guides.setMenu(menu)

        transport = QWidget()
        transport.setObjectName("transport")
        transport.setAttribute(Qt.WA_StyledBackground, True)
        bar = QHBoxLayout(transport)
        bar.setContentsMargins(8, 4, 8, 4)
        bar.setSpacing(8)
        bar.addWidget(self.play)
        bar.addWidget(self.readout)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.duration)
        bar.addWidget(self.guides)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        preview_header = QHBoxLayout()
        preview_header.setContentsMargins(8, 4, 8, 4)
        self.heading=QLabel("Crawl preview")
        preview_header.addWidget(self.heading)
        preview_header.addStretch(1)
        self.still_button=QToolButton()
        self.still_button.setText("Save frame…")
        self.still_button.setToolTip("Export the current crawl frame as a PNG or JPEG")
        self.still_button.setEnabled(False)
        preview_header.addWidget(self.still_button)
        self.expand_button = QToolButton()
        self.expand_button.setIcon(panel_expand_icon())
        self.expand_button.setAccessibleName("Expand crawl preview")
        self.expand_button.setFocusPolicy(Qt.NoFocus)
        self.expand_button.setToolTip("Expand crawl preview")
        self.expand_button.setProperty("flat", True)
        preview_header.addWidget(self.expand_button)
        lay.addLayout(preview_header)
        lay.addWidget(self.view, 1)
        lay.addWidget(transport)

        self.fps = 24.0
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self._clock = time.monotonic
        self._started = 0.0
        self._start_frame = 0
        self._advancing = False
        self.timer.timeout.connect(self._tick)
        self.slider.valueChanged.connect(self._frame_changed)
        self.play.toggled.connect(self._toggle_play)
        self.view.nudge.connect(self.step)
        self.view.section.connect(self.slider.jump)
        self._tc: Callable[[int], str] = lambda f: str(f)

    def load(self, strip: Image.Image, scale: float, width_px: int, height_px: int,
             speed: int, head: int, total_frames: int, fps: float,
             panels: List[Tuple[int, int]], tc: Callable[[int], str], prepared_image=None):
        self.fps = fps
        self._tc = tc
        self.view.set_strip(prepared_image if prepared_image is not None else pil_to_qimage(strip), scale, width_px, height_px, speed, head, panels)
        keep = min(self.slider.value(), total_frames - 1)
        self.slider.setRange(0, max(0, total_frames - 1))
        self.slider.setValue(keep)
        self.duration.setText(tc(total_frames))
        self._frame_changed(keep)

    def clear(self):
        """Back to the empty state (no sheet loaded)."""
        self.play.setChecked(False)
        self.view.set_strip(None, self.view.scale, self.view.width_px, self.view.height_px, 1, 0, [])
        self.view.set_logos([])
        self.view.hit_regions = []
        self.slider.set_markers([])
        self.slider.setRange(0, 0)
        self.readout.setText("—")
        self.duration.setText("")

    def toggle_play(self):
        if self.slider.maximum() > 0:
            self.play.toggle()

    def step(self, frames: int):
        self.play.setChecked(False)
        self.slider.setValue(max(0, min(self.slider.maximum(), self.slider.value() + frames)))

    def _frame_changed(self, f: int):
        if self.play.isChecked() and not self._advancing:
            self._started = self._clock()
            self._start_frame = f
        self.view.set_frame(f)
        self.readout.setText(self._tc(f))
        self.readout.setToolTip(f"Frame {f}")

    def _toggle_play(self, on: bool):
        self.play.setIcon(self._icons[on])
        if on:
            self._started = self._clock()
            self._start_frame = self.slider.value()
            self.timer.start(8)
        else:
            self.timer.stop()

    def _overlays_changed(self, *_):
        self.view.show_safe = self.safe.isChecked()
        self.view.show_title_safe = self.title_safe.isChecked()
        self.view.ratio_guides = [ratio for ratio, action in self.aspect_guides.items() if action.isChecked()]
        self.view.show_centre = self.centre.isChecked()
        self.view.show_cuts = self.cuts.isChecked()
        self.view.update()

    def _tick(self):
        elapsed = max(0.0, self._clock() - self._started)
        f = (self._start_frame + int(elapsed * self.fps)) % (self.slider.maximum() + 1)
        self._advancing = True
        try:
            self.slider.setValue(f)
        finally:
            self._advancing = False
