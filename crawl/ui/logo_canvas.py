"""Cached artwork layers and multi-selection for the logo workspace."""
from dataclasses import replace
from PySide6.QtCore import Qt, QRectF, QPointF, Signal
from PySide6.QtGui import QPainter, QColor, QPen
from .widgets import FrameView
from . import theme


class LogoCanvas(FrameView):
    selection_changed = Signal(object)
    group_moved = Signal(object, int, int)

    def __init__(self):
        super().__init__()
        self.selection = set()
        self.layers = {}
        self.show_grid = False
        self.grid_spacing = 100

    def set_selection(self, labels):
        self.selection = set(labels)
        self.selected = next((logo.label for logo in self.logos if logo.label in self.selection), '')
        self.update()

    def select_logo(self, label):
        self.set_selection([label] if label else [])
        self.selection_changed.emit(set(self.selection))

    def _selected_item(self):
        selected = [logo for logo in self.logos if logo.label in self.selection]
        if not selected:
            return None
        if len(selected) == 1:
            return selected[0]
        left, top = min(l.x for l in selected), min(l.y for l in selected)
        return replace(selected[0], x=left, y=top,
                       w=max(l.x+l.w for l in selected)-left,
                       h=max(l.y+l.h for l in selected)-top, dx=0, dy=0)

    def _snap(self, dx, dy, reach):
        # Snap the group's bounds against only the unselected artwork.
        original = self.logos
        selected = self._selected_item()
        if selected is None:
            return dx, dy
        self.logos = [logo for logo in original if logo.label not in self.selection] + [selected]
        try:
            return super()._snap(dx, dy, reach)
        finally:
            self.logos = original

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or self.busy:
            return
        self.setFocus()
        if self._begin_resize(event):
            return
        logo = self.logo_at(event.position())
        toggle = bool(event.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier | Qt.MetaModifier))
        already_selected = logo is not None and logo.label in self.selection
        if logo:
            if toggle:
                self.selection.symmetric_difference_update({logo.label})
            elif logo.label not in self.selection:
                self.selection = {logo.label}
        elif not toggle:
            self.selection.clear()
        self.set_selection(self.selection)
        self.selection_changed.emit(set(self.selection))
        self._drag = (0, 0)
        self._press = event.position() if already_selected and not toggle else None
        self._drag_started = False
        self._guides = []

    def mouseReleaseEvent(self, event):
        if self._finish_resize():
            return
        if self._press is None:
            return
        self._press = None
        self._guides = []
        self.setCursor(Qt.OpenHandCursor)
        if self._drag != (0, 0):
            self.group_moved.emit(set(self.selection), *self._drag)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.BG))
        ox, oy, w, h, k, content_top = self._geom()
        target = QRectF(ox, oy, w, h)
        painter.fillRect(target, Qt.black)
        painter.setClipRect(target)
        if self.show_grid:
            step = max(20, self.grid_spacing)
            painter.setPen(QPen(QColor(255,255,255,35), 1))
            for x in range(0, self.width_px+1, step):
                painter.drawLine(QPointF(ox+x*k, oy), QPointF(ox+x*k, oy+h))
            for y in range(0, self.height_px+1, step):
                at = oy+(content_top+y)*k
                painter.drawLine(QPointF(ox,at), QPointF(ox+w,at))
            painter.setPen(QPen(QColor(theme.ACCENT),1,Qt.DashLine))
            painter.drawLine(QPointF(ox+w/2,oy), QPointF(ox+w/2,oy+h))
        painter.setPen(QPen(QColor(theme.ACCENT),1,Qt.DashLine))
        for x in self.guide_x:
            painter.drawLine(QPointF(ox+x*k,oy),QPointF(ox+x*k,oy+h))
        for y in self.guide_y:
            at=oy+(content_top+y)*k
            painter.drawLine(QPointF(ox,at),QPointF(ox+w,at))
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        for logo in self.logos:
            offset = self._drag if logo.label in self.selection else (0, 0)
            rect = self.logo_rect(logo, offset)
            if logo.label == self.selected:
                rect = self._resize_rect(rect)
            layer = self.layers.get(logo.label)
            if layer is not None:
                painter.drawImage(rect, layer)
            if logo.label in self.selection:
                painter.setPen(QPen(QColor(theme.ACCENT), 1.5))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(rect.adjusted(-2, -2, 2, 2))
        painter.fillRect(self._resize_handle(), QColor(theme.ACCENT))
        painter.setPen(QPen(QColor(theme.ACCENT), 1, Qt.DashLine))
        for axis, value in self._guides:
            if axis == 'v':
                painter.drawLine(QPointF(ox+value*k, oy), QPointF(ox+value*k, oy+h))
            else:
                y = oy+(content_top+value)*k
                painter.drawLine(QPointF(ox, y), QPointF(ox+w, y))
        painter.end()
