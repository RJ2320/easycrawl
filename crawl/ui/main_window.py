"""Main window: sheet in, controls on the left, live preview in the middle."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QProcess, QSettings, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QMainWindow, QMessageBox, QProgressBar, QPushButton, QRadioButton,
                               QScrollArea, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget,QStyle,QToolButton)

from .. import export, fonts, gsheets, ingest, project as proj
from ..timing import frames_to_tc, tc_to_frames
from . import theme
from .import_dialog import ImportDialog
from .relink_dialog import RelinkDialog
from .. import relink
from .snapshot_dialog import SnapshotDialog
from .sheet_editor import SheetEditor, UNDO_LIMIT
from .music_panel import MusicPanel
from .logo_workspace import LogoWorkspace
from .workspace_navigation import WorkspaceNavigation, StyleDisclosure
from .widgets import LOGO_DEFAULTS, ColorPicker, PreviewPanel, StyleEditor, _dspin, _spin, panel_expand_icon, resettable, default_look
from .worker import RebuildWorker, RenderWorker, SheetFetchWorker, UpdateCheckWorker

FPS_CHOICES = [23.976, 24.0, 25.0, 29.97, 30.0, 48.0, 50.0, 59.94, 60.0]

RESOLUTIONS = [("UHD 4K", 3840, 2160), ("DCI 4K", 4096, 2160), ("HD", 1920, 1080), ("DCI 2K", 2048, 1080)]
IMAGE_SUFFIXES = (".png", ".tif", ".tiff", ".jpg", ".jpeg")
SHEET_SUFFIXES = ingest.SHEET_SUFFIXES
RECENT_LIMIT = 8
WATCH_INTERVAL_MS = 60_000      # how often a Google Sheet is checked for changes


def _runtime_text(frames: int, fps: float) -> str:
    """'3:30' when the runtime is whole seconds, otherwise '5035f'."""
    secs = frames / fps
    if abs(secs - round(secs)) < 0.5 / fps:
        m, s = divmod(int(round(secs)), 60)
        return f"{m}:{s:02d}"
    return f"{frames}f"


# --------------------------------------------------------------------------- #
# Control panels
# --------------------------------------------------------------------------- #

class TimingPanel(QWidget):
    changed = Signal()

    def __init__(self, project: proj.Project, parent=None):
        super().__init__(parent)
        self.project = project
        t = project.timing

        self.fit = QRadioButton("Fit runtime")
        self.manual = QRadioButton("Manual speed")
        grp = QButtonGroup(self)
        grp.addButton(self.fit)
        grp.addButton(self.manual)

        self.fps = QComboBox()
        self.fps.setEditable(True)
        self.fps.addItems([f"{f:g}" for f in FPS_CHOICES])
        self.runtime = QLineEdit()
        self.runtime.setPlaceholderText("3:30  or  210s  or  5035f")
        self.speed = _spin(1, 100, " px/frame")
        self.flex = _dspin(0.3, 3.0, 0.05, " ×")
        self.head = _spin(0, 10000, " frames")
        self.tail = _spin(0, 10000, " frames")
        self.flex_min = _dspin(0.1, 3.0, 0.05, " ×")
        self.flex_max = _dspin(0.1, 5.0, 0.05, " ×")
        self.max_panel = _spin(2000, 16384, " px")

        form = QFormLayout()
        mode = QHBoxLayout()
        mode.addWidget(self.fit)
        mode.addWidget(self.manual)
        form.addRow("Mode", mode)
        form.addRow("Frame rate", self.fps)
        form.addRow("Runtime", self.runtime)
        form.addRow("Speed", self.speed)
        form.addRow("Spacing", self.flex)
        form.addRow("Head hold", self.head)
        form.addRow("Tail hold", self.tail)
        limits = QHBoxLayout()
        limits.addWidget(self.flex_min)
        limits.addWidget(QLabel("to"))
        limits.addWidget(self.flex_max)
        form.addRow("Spacing limits", limits)
        form.addRow("Max panel", self.max_panel)

        self.result = QLabel("—")
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box = QGroupBox("Result")
        bl = QVBoxLayout(box)
        bl.addWidget(self.result)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        lay.addLayout(form)
        lay.addWidget(box)
        lay.addStretch(1)

        self.load()
        for w in (self.fit, self.manual):
            w.toggled.connect(self._apply)
        self.fps.currentTextChanged.connect(self._apply)
        self.runtime.editingFinished.connect(self._apply)
        for w in (self.speed, self.flex, self.head, self.tail, self.flex_min, self.flex_max, self.max_panel):
            w.valueChanged.connect(self._apply)

    def load(self):
        t = self.project.timing
        for w in (self.fit, self.manual, self.fps, self.runtime, self.speed, self.flex, self.head,
                  self.tail, self.flex_min, self.flex_max, self.max_panel):
            w.blockSignals(True)
        (self.fit if t.mode == "runtime" else self.manual).setChecked(True)
        self.fps.setEditText(f"{t.fps:g}")
        self.runtime.setText(_runtime_text(t.runtime_frames, t.fps))
        self.speed.setValue(t.speed)
        self.flex.setValue(t.flex)
        self.head.setValue(t.head_hold)
        self.tail.setValue(t.tail_hold)
        self.flex_min.setValue(t.flex_min)
        self.flex_max.setValue(t.flex_max)
        self.max_panel.setValue(self.project.max_panel)
        for w in (self.fit, self.manual, self.fps, self.runtime, self.speed, self.flex, self.head,
                  self.tail, self.flex_min, self.flex_max, self.max_panel):
            w.blockSignals(False)
        self._mode_enable()

    def _mode_enable(self):
        fit = self.fit.isChecked()
        self.runtime.setEnabled(fit)
        self.flex_min.setEnabled(fit)
        self.flex_max.setEnabled(fit)
        self.speed.setEnabled(not fit)
        self.flex.setEnabled(not fit)

    def _apply(self, *_):
        t = self.project.timing
        t.mode = "runtime" if self.fit.isChecked() else "manual"
        try:
            t.fps = float(self.fps.currentText())
        except ValueError:
            pass
        try:
            if self.runtime.text().strip():
                t.runtime_frames = tc_to_frames(self.runtime.text(), t.fps)
        except ValueError:
            pass
        t.speed = self.speed.value()
        t.flex = self.flex.value()
        t.head_hold = self.head.value()
        t.tail_hold = self.tail.value()
        t.flex_min = self.flex_min.value()
        t.flex_max = self.flex_max.value()
        self.project.max_panel = self.max_panel.value()
        self._mode_enable()
        self.changed.emit()

    def show_result(self, build: Optional[proj.Build], error: Optional[str] = None):
        if error:
            self.result.setText(f"<span style='color:{theme.ERROR}'>{error}</span>")
            return
        if not build:
            self.result.setText("—")
            return
        s, L, look = build.solution, build.layout, self.project.look
        panels = ", ".join(f"{b - a}" for a, b in L.panels)
        txt = (f"<b>{s.timecode}</b> &nbsp; {s.total_frames} frames @ {s.fps:g}<br>"
               f"<b>{s.speed} px/frame</b> &nbsp; {s.seconds_on_screen(look.height):.1f} s on screen<br>"
               f"spacing ×{s.flex:.3f} &nbsp; content {L.content_height} px<br>"
               f"{len(L.panels)} panel{'s' if len(L.panels) != 1 else ''}: {panels} px")
        if build.warnings:
            txt += f"<br><span style='color:{theme.WARNING}'>" + "<br>".join(build.warnings) + "</span>"
        c = build.crawl.counts()
        txt += (f"<br><span style='color:{theme.MUTED}'>{c['headers']} headers · {c['role_lines']} role lines · "
                f"{c['list_names']} list names · {c['logos']} logos · {c['groups']} groups</span>")
        self.result.setText(txt)


class LookPanel(QWidget):
    changed = Signal()
    global_styles_changed = Signal()

    def __init__(self, project: proj.Project, parent=None):
        super().__init__(parent)
        self.project = project
        look = project.look

        self.center_x = _spin(0, 8192, " px")
        self.gutter = _spin(0, 1000, " px")
        self.group_gap = _spin(0, 1000, " px")
        self.header_before = _spin(0, 1000, " px")
        self.header_after = _spin(0, 1000, " px")
        self.ignore_blank_after_header = QCheckBox("Ignore blank rows below section headings")
        self.ignore_blank_after_header.setToolTip("Use Space below heading consistently, even when the sheet has blank rows directly below a section heading. Source rows stay unchanged. Song titles keep their own spacing.")
        self.list_width = _spin(200, 8192, " px")
        self.list_gap = _spin(0, 1000, " px")
        self.list_columns = _spin(1, 6, "")
        self.legal_width = _spin(200, 8192, " px")
        self.logo_height = _spin(20, 2000, " px")
        self.logo_gap = _spin(0, 1000, " px")
        self.logo_balance = _spin(0, 100, " %")
        self.logo_balance.setSingleStep(10)
        self.logo_balance.setToolTip("How logos of different shapes are sized against each other.\n"
                                     "0 %: all the same height (wide logos dominate).\n"
                                     "100 %: all the same area (wide logos shorter, compact ones taller).")
        self.supersample = _spin(1, 4, " ×")

        self.editors = {
            "header": StyleEditor("Section headings (centered)", look.header),
            "role": StyleEditor("Role / job title (left column)", look.role),
            "name": StyleEditor("Name (right column)", look.name),
            "list": StyleEditor("Thanks / partner names (name columns)", look.list),
            "legal": StyleEditor("Legal / copyright (centered block)", look.legal),
        }
        descriptions = {
            'header': 'Department and company headings, including the Special Thanks heading. Song titles use the separate Music settings.',
            'role': 'For example, Director. Usually right-aligned toward the middle gap.',
            'name': 'For example, Avery Morgan. Usually left-aligned from the middle gap. Names-only layouts use this style in both columns.',
            'list': 'Names beneath Special Thanks and partner headings. The heading above them uses Section headings.',
            'legal': 'Copyright notices and disclaimer paragraphs, wrapped within a centered text block.',
        }
        for key, editor in self.editors.items():
            editor.defaults = lambda key=key: getattr(default_look(self.project), key)
            description=QLabel(descriptions[key]);description.setWordWrap(True)
            description.setProperty('role','caption')
            editor.layout().insertWidget(0,description)
        reset_keys = {
            self.header_before: 'header_gap_before', self.header_after: 'header_gap_after',
            self.ignore_blank_after_header: 'ignore_blank_after_header', self.gutter: 'gutter',
            self.list_gap: 'list_column_gap', self.group_gap: 'group_gap', self.center_x: 'center_x',
            self.list_width: 'list_width', self.legal_width: 'legal_width', self.logo_height: 'logo_height',
            self.logo_gap: 'logo_gap', self.logo_balance: 'logo_balance', self.supersample: 'supersample',
        }
        def with_reset(control, label):
            def value():
                if control is self.list_columns:
                    return 3
                result = getattr(default_look(self.project), reset_keys[control])
                return round(result * 100) if control is self.logo_balance else result
            return resettable(control, value, label or 'ignore blank rows below headings')

        def add_controls(group, entries):
            form = QFormLayout()
            for label, control in entries:
                form.addRow(label, with_reset(control, label))
            group.layout().addLayout(form)

        add_controls(self.editors['header'], [
            ("Space above heading", self.header_before),
            ("Space below heading", self.header_after),
            ("", self.ignore_blank_after_header),
        ])
        add_controls(self.editors['name'], [("Space between role and name columns", self.gutter)])
        add_controls(self.editors['list'], [("Space between name columns", self.list_gap)])
        self.header_before.setToolTip("Extra space above each section heading, in addition to any blank-row spacing.")
        self.header_after.setToolTip("Space between a section heading and the credits beneath it.")
        self.list_gap.setToolTip("Horizontal space between columns in thanks and partner lists.")

        spacing = QGroupBox("Between sections")
        form = QFormLayout(spacing)
        form.addRow("Space for a blank spreadsheet row", with_reset(self.group_gap, "blank-row spacing"))
        self.group_gap.setToolTip("Spacing for normal group breaks and each explicitly marked spacing row. Consecutive marked rows add separately. Fit runtime may scale it.")

        self.advanced_toggle = QCheckBox("Show advanced settings")
        self.advanced_geometry = QGroupBox("Advanced layout and rendering")
        g = QFormLayout(self.advanced_geometry)
        for label, control in [
            ("Credit column centre position", self.center_x),
            ("Total width of thanks / partner lists", self.list_width),
            ("Default automatic list columns", self.list_columns),
            ("Legal text wrap width", self.legal_width),
            ("Space around logos", self.logo_gap),
            ("Render supersampling", self.supersample),
        ]:
            g.addRow(label, with_reset(control, label))
        self.logo_sizing = QGroupBox("Size · all logo blocks")
        sizing = QFormLayout(self.logo_sizing)
        sizing.addRow("Default height", with_reset(self.logo_height, "Default logo height"))
        sizing.addRow("Balance shapes", with_reset(self.logo_balance, "Balance different logo shapes"))
        self.logo_height.setToolTip("Base height in output pixels for all logo blocks. Each logo's Size % remains a separate adjustment.")
        self.list_columns.setToolTip("Used for automatically detected lists. Explicit Special thanks sections keep their own column count.")
        self.advanced_geometry.hide()
        self.advanced_toggle.toggled.connect(self.advanced_geometry.setVisible)
        for editor in self.editors.values():
            self.advanced_toggle.toggled.connect(editor.advanced.setVisible)

        inner = QWidget()
        il = QVBoxLayout(inner)
        note = QLabel("Project text styles. Expand a style to adjust fonts and spacing.")
        note.setToolTip("Shared font settings for the row types shown in Credits. Position labels describe the normal layout. "
                      "A row marked * has local text styling, which can override these defaults. "
                      "Use the Text formatting button above Credits for individual changes. "
                      "Spacing is measured in output pixels; Fit runtime may scale vertical spacing.")
        note.setWordWrap(True)
        il.addWidget(note)
        self.all_colors = ColorPicker()
        self.all_colors.setToolTip("Apply one color to every project text style, including music. Individual cell color overrides take precedence.")
        self.all_colors.changed.connect(self._set_all_colors)
        colors = QFormLayout()
        self.all_families=QPushButton("Change family…")
        self.all_families.setToolTip("Choose one installed family for all project styles, including music. Keep each style’s size, spacing and closest available weight.")
        self.all_families.clicked.connect(self.choose_family)
        colors.addRow("Font family · all styles",self.all_families)
        colors.addRow("Font color · all styles", resettable(self.all_colors, lambda: (1,1,1), "all font colors", self._set_all_colors))
        il.addLayout(colors)
        il.addWidget(self.advanced_toggle)
        self.style_disclosures=[]
        for ed in self.editors.values():
            disclosure=StyleDisclosure(ed)
            self.style_disclosures.append(disclosure)
            il.addWidget(disclosure)
            ed.changed.connect(self.changed)
        il.addWidget(spacing)
        il.addWidget(self.advanced_geometry)
        il.addStretch(1)
        il.setContentsMargins(14, 4, 14, 14)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(inner)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(scroll)

        self.load()
        self.ignore_blank_after_header.toggled.connect(self._apply)
        for w in self._geo_widgets():
            w.valueChanged.connect(self._apply)

    def choose_family(self):
        families=fonts.families()
        names=sorted(families,key=str.casefold)
        if not names:
            return
        current=fonts.resolve(self.project.look.name.font)
        index=names.index(current.family) if current and current.family in families else 0
        dialog=QDialog(self)
        dialog.setWindowTitle("Change project font family")
        form=QFormLayout(dialog)
        picker=QComboBox()
        picker.addItems(names)
        picker.setCurrentIndex(index)
        form.addRow("Font family for all styles",picker)
        caps=QCheckBox("Small caps for lowercase letters")
        caps.setToolTip("In mixed-case credits, draw lowercase letters as capitals at 75% of the font size.")
        caps.setChecked(self.project.look.name.small_caps)
        form.addRow(caps)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if not dialog.exec():
            return
        family=picker.currentText()
        for style in self.project.look.styles().values():
            current=fonts.resolve(style.font)
            old_style=current.style if current else style.font.partition(":")[2]
            face=fonts.matching_family_face(families[family],old_style)
            style.font=f"{face.family}:{face.style}"
            style.small_caps=caps.isChecked()
        self.load()
        self.global_styles_changed.emit()
        self.changed.emit()

    def refresh_color(self):
        colors = {tuple(style.color) for style in self.project.look.styles().values()}
        self.all_colors.set_value(self.project.look.name.color)
        if len(colors)>1:
            self.all_colors.setText("Mixed colors…")
            self.all_colors.setIcon(QIcon())
            self.all_colors.setAccessibleName("Choose one color for all text styles")

    def _set_all_colors(self, color):
        for style in self.project.look.styles().values():
            style.color = tuple(color)
        for editor in self.editors.values():
            editor.color.set_value(color)
        self.refresh_color()
        self.global_styles_changed.emit()
        self.changed.emit()

    def _geo_widgets(self):
        return (self.center_x, self.gutter, self.group_gap,
                self.header_before, self.header_after, self.list_width, self.list_gap,
                self.list_columns, self.legal_width, self.logo_height, self.logo_gap, self.logo_balance,
                self.supersample)

    def load(self):
        look = self.project.look
        self.refresh_color()
        for w in self._geo_widgets():
            w.blockSignals(True)
        self.center_x.setValue(look.center_x)
        self.gutter.setValue(look.gutter)
        self.group_gap.setValue(look.group_gap)
        self.header_before.setValue(look.header_gap_before)
        self.header_after.setValue(look.header_gap_after)
        self.ignore_blank_after_header.blockSignals(True)
        self.ignore_blank_after_header.setChecked(look.ignore_blank_after_header)
        self.ignore_blank_after_header.blockSignals(False)
        self.list_width.setValue(look.list_width)
        self.list_gap.setValue(look.list_column_gap)
        self.list_columns.setValue(self.project.list_columns)
        self.legal_width.setValue(look.legal_width)
        self.logo_height.setValue(look.logo_height)
        self.logo_gap.setValue(look.logo_gap)
        self.logo_balance.setValue(int(round(look.logo_balance * 100)))
        self.supersample.setValue(look.supersample)
        for w in self._geo_widgets():
            w.blockSignals(False)
        for key, ed in self.editors.items():
            ed.load(getattr(look, key))
        for disclosure in self.style_disclosures:disclosure.refresh()

    def _apply(self, *_):
        look = self.project.look
        look.center_x = self.center_x.value()
        look.gutter = self.gutter.value()
        look.group_gap = self.group_gap.value()
        look.header_gap_before = self.header_before.value()
        look.header_gap_after = self.header_after.value()
        look.ignore_blank_after_header = self.ignore_blank_after_header.isChecked()
        look.list_width = self.list_width.value()
        look.list_column_gap = self.list_gap.value()
        self.project.list_columns = self.list_columns.value()
        look.legal_width = self.legal_width.value()
        look.logo_height = self.logo_height.value()
        look.logo_gap = self.logo_gap.value()
        look.logo_balance = self.logo_balance.value() / 100
        look.supersample = self.supersample.value()
        self.changed.emit()


class OutputPanel(QWidget):
    changed = Signal()
    resolution_requested = Signal(int, int)      # the window asks about scaling the look, then applies
    fps_requested = Signal(str)

    def __init__(self, project: proj.Project, parent=None):
        super().__init__(parent)
        self.project = project
        self.resolution = QComboBox()
        for name, w, h in RESOLUTIONS:
            self.resolution.addItem(f"{name}  ·  {w} × {h}", f"{w}x{h}")
        self.resolution.addItem("Custom…", "")
        self.custom_w = _spin(320, 8192, " px")
        self.custom_h = _spin(180, 4320, " px")
        self.custom = QWidget()
        cl = QHBoxLayout(self.custom)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(self.custom_w)
        cl.addWidget(QLabel("×"))
        cl.addWidget(self.custom_h)
        cl.addStretch(1)
        self.fps = QComboBox()
        self.fps.setEditable(True)
        self.fps.addItems([f"{f:g}" for f in FPS_CHOICES])
        self.fps.setToolTip("Frames per second. The runtime stays the same; the frame count follows.")
        self.out_dir = QLineEdit()
        self.browse = QPushButton("…")
        self.browse.setText('')
        self.browse.setIcon(self.style().standardIcon(QStyle.SP_DirOpenIcon))
        self.browse.setToolTip('Choose output folder')
        self.browse.setAccessibleName('Choose output folder')
        self.basename = QLineEdit()
        self.version_output = QCheckBox("Use the next version number (v001, v002…)")
        self.version_output.setToolTip("Finds the next available version in the output folder when export starts.")
        self.timestamp_output = QCheckBox("Add date and time to output names")
        self.timestamp_output.setToolTip("Example: crawl_2026-10-07_14-30-05.mov. Uses local time when export starts.")
        self.codec = QComboBox()
        for key, c in export.CODECS.items():
            self.codec.addItem(c.label, key)
        self.alpha = QCheckBox("Carry alpha (ProRes 4444 / PNG only)")
        self.report = QCheckBox("Write export report")
        self.report.setToolTip("Write a text summary of export settings, credit counts, and warnings.")
        self.fusion = QCheckBox("Also write PNG panels + Fusion comp")
        self.fmt = QComboBox()
        self.fmt.addItems(["rgba8", "luma16"])
        self.fmt.setToolTip("Panel format: rgba8 coloured text with alpha, luma16 16-bit white matte")

        form = QFormLayout()
        form.addRow("Resolution", self.resolution)
        form.addRow("", self.custom)
        form.addRow("Frame rate", self.fps)
        od = QHBoxLayout()
        od.addWidget(self.out_dir, 1)
        od.addWidget(self.browse)
        form.addRow("Output folder", od)
        form.addRow("File name", self.basename)
        form.addRow("", self.version_output)
        form.addRow("", self.timestamp_output)
        form.addRow("Codec", self.codec)
        form.addRow("", self.alpha)
        fu = QHBoxLayout()
        fu.addWidget(self.fusion)
        fu.addWidget(self.fmt)
        form.addRow("", fu)
        form.addRow("", self.report)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)

        # The Export button itself is in the window header; this tab is its settings.
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        lay.addLayout(form)
        lay.addWidget(self.progress)
        lay.addWidget(self.result)
        lay.addStretch(1)

        self.load()
        self.resolution.activated.connect(self._resolution_picked)
        self.custom_w.editingFinished.connect(self._custom_edited)
        self.custom_h.editingFinished.connect(self._custom_edited)
        self.fps.activated.connect(lambda *_: self.fps_requested.emit(self.fps.currentText()))
        self.fps.lineEdit().editingFinished.connect(lambda: self.fps_requested.emit(self.fps.currentText()))
        self.browse.clicked.connect(self._browse)
        self.out_dir.editingFinished.connect(self._apply)
        self.basename.editingFinished.connect(self._apply)
        self.timestamp_output.toggled.connect(self._apply)
        self.version_output.toggled.connect(self._apply)
        self.codec.currentIndexChanged.connect(self._apply)
        self.alpha.toggled.connect(self._apply)
        self.fusion.toggled.connect(self._apply)
        self.report.toggled.connect(self._apply)
        self.fmt.currentTextChanged.connect(self._apply)

    def sync_delivery(self):
        """Show the project's resolution and frame rate (they can change elsewhere)."""
        look = self.project.look
        widgets = (self.resolution, self.custom_w, self.custom_h, self.fps)
        for widget in widgets:
            widget.blockSignals(True)
        index = self.resolution.findData(f"{look.width}x{look.height}")
        self.resolution.setCurrentIndex(index if index >= 0 else self.resolution.count() - 1)
        self.custom.setVisible(index < 0)
        self.custom_w.setValue(look.width)
        self.custom_h.setValue(look.height)
        self.fps.setEditText(f"{self.project.timing.fps:g}")
        for widget in widgets:
            widget.blockSignals(False)

    def selected_size(self):
        """(width, height) of the chosen preset, or None for Custom."""
        key = self.resolution.currentData()
        return tuple(int(v) for v in key.split("x")) if key else None

    def _resolution_picked(self, index: int):
        size = self.selected_size()
        if size is None:
            self.custom.setVisible(True)          # nothing changes until a size is typed
            self.custom_w.setFocus()
            return
        self.resolution_requested.emit(*size)

    def _custom_edited(self):
        size = (self.custom_w.value(), self.custom_h.value())
        if size != (self.project.look.width, self.project.look.height):
            self.resolution_requested.emit(*size)

    def load(self):
        self.sync_delivery()
        widgets = (self.out_dir, self.basename, self.timestamp_output, self.version_output, self.codec, self.alpha, self.fusion, self.report, self.fmt)
        for widget in widgets:
            widget.blockSignals(True)
        p = self.project
        self.out_dir.setText(p.output_dir)
        self.basename.setText(p.basename)
        self.timestamp_output.setChecked(p.timestamp_output)
        self.version_output.setChecked(p.version_output)
        i = self.codec.findData(p.codec)
        self.codec.setCurrentIndex(max(0, i))
        self.alpha.setChecked(p.alpha)
        self.fusion.setChecked(p.write_fusion)
        self.report.setChecked(p.write_report)
        self.fmt.setCurrentText(p.fmt)
        for widget in widgets:
            widget.blockSignals(False)
        self._enable()

    def _enable(self):
        c = export.CODECS[self.codec.currentData()]
        self.alpha.setEnabled(c.alpha)
        self.fmt.setEnabled(self.fusion.isChecked())

    def _apply(self, *_):
        p = self.project
        p.output_dir = self.out_dir.text().strip()
        p.basename = self.basename.text().strip() or "crawl"
        p.timestamp_output = self.timestamp_output.isChecked()
        p.version_output = self.version_output.isChecked()
        p.codec = self.codec.currentData()
        p.alpha = self.alpha.isChecked()
        p.write_fusion = self.fusion.isChecked()
        p.write_report = self.report.isChecked()
        p.fmt = self.fmt.currentText()
        self._enable()
        self.changed.emit()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.out_dir.text())
        if d:
            self.out_dir.setText(d)
            self._apply()

# --------------------------------------------------------------------------- #
# Main window
# --------------------------------------------------------------------------- #

class MainWindow(QMainWindow):
    def __init__(self, project: Optional[proj.Project] = None):
        super().__init__()
        self.project = project or proj.Project()
        self.project_path: Optional[str] = None
        self.crawl = None
        self.build: Optional[proj.Build] = None
        self._worker: Optional[RebuildWorker] = None
        self._dirty = False
        self._render_worker: Optional[RenderWorker] = None
        self._pending_finding_row = None
        self._sticky_message = ""
        self._fetch_worker: Optional[SheetFetchWorker] = None
        self._update_check_worker = None
        self._pending_url = ""          # set while a Google download is being loaded as the source
        self._fetch_manual = False
        self._offered_path: Optional[str] = None     # Google download already announced in the banner
        self.setAcceptDrops(True)

        self.timing_panel = TimingPanel(self.project)
        self.look_panel = LookPanel(self.project)
        self.output_panel = OutputPanel(self.project)
        self.preview = PreviewPanel()
        self.music_panel = MusicPanel(self.project)
        self.sheet_editor = SheetEditor(self.project)
        self.logo_workspace = LogoWorkspace(self.project, self.sheet_editor)
        self.logo_workspace.layout().insertWidget(0, self.look_panel.logo_sizing)

        # Tabs follow the work: get the credits right, style them, time them, export.
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        tabs.addTab(self.sheet_editor, "Credits")
        self.look_tabs = QTabWidget()
        self.look_tabs.setDocumentMode(True)
        self.look_tabs.addTab(self.look_panel, "General")
        self.look_tabs.addTab(self.music_panel, "Music")
        tabs.addTab(self.logo_workspace, "Logos")
        tabs.addTab(self.look_tabs, "Look")
        tabs.addTab(self.timing_panel, "Timing")
        tabs.addTab(self.output_panel, "Export")
        # Project-wide controls are reached from the top bar; retain the same
        # pages so existing shortcuts and editor links still open them.
        tabs.setTabVisible(tabs.indexOf(self.look_tabs),False)
        tabs.setTabVisible(tabs.indexOf(self.timing_panel),False)
        tabs.setTabVisible(tabs.indexOf(self.output_panel),False)
        tabs.setMinimumWidth(440)
        self.tabs = tabs
        self.workspace_navigation = WorkspaceNavigation(self)
        self.sheet_editor.layout().insertWidget(0,self.workspace_navigation)

        split = QSplitter()
        self._panel_split = split
        self._expanded_panel = None
        split.setChildrenCollapsible(False)
        split.setHandleWidth(1)
        split.addWidget(tabs)
        self.preview_stack = QStackedWidget()
        self.preview_stack.addWidget(self.preview)
        self.preview_stack.addWidget(self.logo_workspace.canvas)
        self.viewer_panel=QWidget()
        viewer_layout=QVBoxLayout(self.viewer_panel)
        viewer_layout.setContentsMargins(0,0,0,0);viewer_layout.setSpacing(0)
        viewer_layout.addWidget(self.logo_workspace.viewer_toolbar)
        self.logo_workspace.viewer_toolbar.hide()
        viewer_layout.addWidget(self.logo_workspace.inspector)
        self.logo_workspace.inspector.hide()
        viewer_layout.addWidget(self.preview_stack,1)
        split.addWidget(self.viewer_panel)
        tabs.currentChanged.connect(self._workspace_changed)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([640, 860])

        central = QWidget()
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._app_header = self._header()
        column.addWidget(self._app_header)
        column.addWidget(self._update_notice())
        column.addWidget(self._banner())
        column.addWidget(split, 1)
        self.setCentralWidget(central)
        status=self.statusBar()
        # Reserve the status line: rebuild messages must not resize the preview.
        status.setSizeGripEnabled(False)
        status.show()
        status.show()
        self.resize(1500, 900)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self._rebuild)
        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(WATCH_INTERVAL_MS)
        self._watch_timer.timeout.connect(lambda: self._fetch_google(manual=False))

        for panel in (self.timing_panel, self.look_panel, self.output_panel, self.music_panel):
            panel.changed.connect(self._panel_changed)
        self.look_panel.global_styles_changed.connect(self.music_panel.load)
        self.music_panel.changed.connect(self.look_panel.refresh_color)
        self.look_panel.changed.connect(self.look_panel.refresh_color)
        self._look_undo = []
        self._look_redo = []
        self._panel_last = self._panel_state()
        self.output_panel.resolution_requested.connect(self.change_resolution)
        self.output_panel.fps_requested.connect(self.timing_panel.fps.setEditText)
        self.sheet_editor.changed.connect(self._credits_changed)
        self.sheet_editor.finding_selected.connect(self.jump_to_finding)
        self.sheet_editor.music_style_requested.connect(self._show_music_style)
        self.sheet_editor.logo_layout_requested.connect(self._show_logo_layout)
        self.sheet_editor.preview_requested.connect(self.seek_row)
        self.preview.view.setToolTip("Double-click a credit or logo to show its source in Credits.")
        self.preview.view.credit_selected.connect(self._select_preview_credit)
        self.sheet_editor.restored.connect(self._history_restored)
        self.sheet_editor.history_changed.connect(self._sync_history)
        self.sheet_editor.open_requested.connect(self.open_sheet)
        self.sheet_editor.link_requested.connect(self.open_google_sheet)
        self.sheet_editor.blank_requested.connect(self.new_blank)
        self.sheet_editor.dismissed_changed.connect(self._dismissed_changed)
        self.preview.view.logo_selected.connect(self._logo_selected)
        self.sheet_editor.table.clicked.connect(lambda _: self.preview.view.select_logo(""))
        self.preview.play.toggled.connect(self._dismiss_playing_logo)
        self.preview.view.logo_moved.connect(self._logo_moved)
        self.preview.view.selection_changed.connect(self._preview_logo_selection)
        self.preview.view.group_moved.connect(self.logo_workspace.move_selected)
        self.preview.view.logo_scaled.connect(self._logo_scaled)
        self.logo_workspace.view.logo_scaled.connect(self._logo_scaled)
        self.preview.logo_bar.changed.connect(self.set_logo_setting)
        self.preview.logo_bar.auto_requested.connect(self.auto_logo_levels)
        self.logo_workspace.setting_changed.connect(self.set_logo_setting)
        self.logo_workspace.auto_requested.connect(self.auto_logo_levels)
        self.logo_workspace.moved.connect(self._logo_moved)
        self.logo_workspace.batch_settings.connect(self.set_logo_settings_batch)
        self.logo_workspace.changed.connect(self._logo_artwork_changed)
        self.logo_workspace.show_row.connect(self._show_logo_location)
        self.logo_workspace.view_changed.connect(self._workspace_changed)
        self.logo_workspace.preview_requested.connect(self._logo_context)

        self.sheet_editor.expand_button.clicked.connect(lambda: self._toggle_panel_expansion("sheet"))
        self.preview.expand_button.clicked.connect(lambda: self._toggle_panel_expansion("preview"))
        self._exit_expansion = QAction("Exit expanded view", self)
        self._exit_expansion.setShortcut("Esc")
        self._exit_expansion.setEnabled(False)
        self._exit_expansion.triggered.connect(self._restore_panel_layout)
        self.addAction(self._exit_expansion)
        self._menus()
        QTimer.singleShot(1000, self._check_for_app_updates)
        self._unsaved = False
        self._sync_export_label()
        self._sync_history()
        self._sync_ready()
        self._title()
        if self.project.source or self.project.rows is not None:
            self.load_sheet(self.project.source, preserve_edits=True)
            self._unsaved = False
        self._sync_google()

    def _toggle_panel_expansion(self, panel):
        if self._expanded_panel is not None:
            self._restore_panel_layout()
            return
        self._panel_restore = (self.windowState(), self._panel_split.sizes(),
                               self.tabs.currentIndex(), self.preview_stack.currentIndex(), self.geometry())
        anchor = self.sheet_editor.table.scroll_anchor()
        self.setUpdatesEnabled(False)
        self._expanded_panel = panel
        self._exit_expansion.setEnabled(True)
        self._app_header.hide()
        self.tabs.tabBar().hide()
        if panel == "sheet":
            self.tabs.setCurrentWidget(self.sheet_editor)
            self.preview_stack.hide()
            self.viewer_panel.hide()
            self.sheet_editor.expand_button.setIcon(panel_expand_icon(restoring=True))
            self.sheet_editor.expand_button.setAccessibleName("Restore spreadsheet")
            self.sheet_editor.expand_button.setToolTip("Return to the normal layout (Esc)")
        else:
            self.preview_stack.setCurrentWidget(self.preview)
            self.tabs.hide()
            self.preview.expand_button.setIcon(panel_expand_icon(restoring=True))
            self.preview.expand_button.setAccessibleName("Restore crawl preview")
            self.preview.expand_button.setToolTip("Return to the normal layout (Esc)")
        if not self.isMaximized() and not self.isFullScreen():
            self.showMaximized()
        self.setUpdatesEnabled(True)
        QTimer.singleShot(0, lambda: self.sheet_editor.table.restore_scroll_anchor(anchor))

    def _restore_panel_layout(self, *, restore_scroll=True):
        if self._expanded_panel is None:
            return
        state, sizes, tab, preview, geometry = self._panel_restore
        anchor = self.sheet_editor.table.scroll_anchor()
        self.setUpdatesEnabled(False)
        self._expanded_panel = None
        self._exit_expansion.setEnabled(False)
        self.tabs.show()
        self.preview_stack.show()
        self.viewer_panel.show()
        self.tabs.tabBar().show()
        self._app_header.show()
        self.tabs.setCurrentIndex(tab)
        self.preview_stack.setCurrentIndex(preview)
        self.setWindowState(state)
        if state == Qt.WindowNoState:
            self.setGeometry(geometry)
        self._panel_split.setSizes(sizes)
        self.sheet_editor.expand_button.setIcon(panel_expand_icon())
        self.sheet_editor.expand_button.setAccessibleName("Expand spreadsheet")
        self.sheet_editor.expand_button.setToolTip("Show the spreadsheet full screen")
        self.preview.expand_button.setIcon(panel_expand_icon())
        self.preview.expand_button.setAccessibleName("Expand crawl preview")
        self.preview.expand_button.setToolTip("Show the crawl preview full screen")
        self.setUpdatesEnabled(True)
        if restore_scroll:
            QTimer.singleShot(0, lambda: self.sheet_editor.table.restore_scroll_anchor(anchor))

    # ---- header ------------------------------------------------------------

    def show_preferences(self):
        from .preferences import Preferences
        if self.preferences_dialog is None:
            self.preferences_dialog = Preferences(self)
        dialog = self.preferences_dialog
        dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def show_assistant(self):
        from .assistant_dialog import AssistantDialog
        if self.assistant_dialog is None:
            self.assistant_dialog = AssistantDialog(self)
        self.assistant_dialog.show()
        self.assistant_dialog.raise_()
        self.assistant_dialog.activateWindow()
        self.assistant_dialog.entry.setFocus()

    def _header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("header")
        header.setAttribute(Qt.WA_StyledBackground, True)
        self.title_label = QLabel()
        self.title_label.setObjectName("title")
        self.subtitle_label = QLabel()
        self.subtitle_label.setObjectName("subtitle")
        self.format_chip = QLabel()
        self.format_chip.setProperty("role", "chip")
        self.format_chip.setToolTip("Resolution and frame rate — set on the Export tab")
        self.chips = []
        for tip in ("Runtime", "Scroll speed", "Spacing scale chosen to hit the runtime"):
            chip = QLabel("—")
            chip.setProperty("role", "chip")
            chip.setToolTip(tip)
            chip.setVisible(False)
            self.chips.append(chip)
        self.header_progress = QProgressBar()
        self.header_progress.setFixedWidth(240)
        self.header_progress.setVisible(False)
        self.export_btn = QPushButton("Export")
        self.export_btn.setProperty("primary", True)
        self.export_btn.setToolTip("Export the crawl in the selected format  (Ctrl+R)\nFormat and folder are on the Export tab.")
        self.export_btn.clicked.connect(self._export_clicked)
        row = QHBoxLayout(header)
        row.setContentsMargins(14, 8, 12, 8)
        row.setSpacing(8)
        row.addWidget(self.title_label)
        row.addWidget(self.subtitle_label)
        self.import_history_button=QPushButton('Import history…')
        self.import_history_button.setToolTip('Review the source spreadsheets, import dates, and revision decisions')
        self.import_history_button.clicked.connect(self.show_import_history)
        self.sheet_refresh_button=QToolButton()
        self.sheet_refresh_button.setAccessibleName("Refresh linked Google Sheet")
        self.sheet_refresh_button.setToolButtonStyle(Qt.ToolButtonIconOnly)
        row.addWidget(self.sheet_refresh_button)
        row.addWidget(self.import_history_button)
        row.addStretch(1)
        self.preferences_dialog = None
        self.assistant_dialog = None
        from .. import local_model
        assistant_button = QPushButton("Assistant")
        assistant_button.setVisible(local_model.SUPPORTED)
        assistant_button.setToolTip("Local credit chat and document comparison")
        assistant_button.clicked.connect(self.show_assistant)
        row.addWidget(assistant_button)
        self.top_page_buttons={}
        for label,page in [('Look',self.look_tabs),('Timing',self.timing_panel),('Export settings',self.output_panel)]:
            button=QPushButton(label)
            button.setCheckable(True)
            button.setProperty('pageNavigation',True)
            button.setToolTip(f'Open {label.lower()} settings for the project')
            button.clicked.connect(lambda checked=False,page=page:self._open_top_page(page))
            self.top_page_buttons[page]=button
            row.addWidget(button)
        self.tabs.currentChanged.connect(self._sync_top_pages)
        row.addWidget(self.format_chip)
        for chip in self.chips:
            row.addWidget(chip)
        row.addSpacing(6)
        row.addWidget(self.header_progress)
        row.addWidget(self.export_btn)
        return header

    def _open_top_page(self,page):
        self._restore_panel_layout()
        self.tabs.setCurrentWidget(page)
        self._sync_top_pages()

    def _sync_top_pages(self,*_):
        for page,button in self.top_page_buttons.items():
            button.setChecked(self.tabs.currentWidget() is page)

    def _banner(self) -> QWidget:
        """A strip under the header for things that happened on their own, e.g. the Google Sheet changed."""
        banner = QFrame()
        banner.setObjectName("banner")
        banner.setAttribute(Qt.WA_StyledBackground, True)
        self.banner_label = QLabel()
        self.banner_label.setWordWrap(True)
        self.banner_review = QPushButton("Review changes…")
        self.banner_review.setProperty("primary", True)
        self.banner_review.clicked.connect(self._review_offered)
        later = QPushButton("Later")
        later.clicked.connect(lambda: self.banner.setVisible(False))
        row = QHBoxLayout(banner)
        row.setContentsMargins(14, 6, 12, 6)
        row.setSpacing(8)
        row.addWidget(self.banner_label, 1)
        row.addWidget(self.banner_review)
        row.addWidget(later)
        banner.setVisible(False)
        self.banner = banner
        return banner

    def _update_notice(self):
        self.update_banner = QFrame()
        row = QHBoxLayout(self.update_banner)
        self.update_notice_label = QLabel("An EasyCrawl update is available.")
        row.addWidget(self.update_notice_label, 1)
        install = QPushButton("Update EasyCrawl…")
        install.clicked.connect(self.update_app)
        row.addWidget(install)
        later = QPushButton("Later")
        later.clicked.connect(self.update_banner.hide)
        row.addWidget(later)
        self.update_banner.hide()
        return self.update_banner

    def _check_for_app_updates(self):
        # Source-checkout updater; packaged releases use a different installation flow.
        root = Path(__file__).resolve().parents[2]
        if ((sys.platform != "win32" and not (sys.platform == "darwin" and getattr(sys, "frozen", False)))
                or QApplication.platformName() in ("offscreen", "minimal")
                or (not getattr(sys, "frozen", False) and not (root / ".git").exists()) or self._update_check_worker is not None):
            return
        worker = UpdateCheckWorker(root, self)
        worker.available.connect(self.update_banner.show)
        worker.release_available.connect(self._release_update_available)
        self._update_check_worker = worker
        worker.start()

    def _release_update_available(self, version, _url):
        self.update_notice_label.setText(f"EasyCrawl {version} is available. Choose Update EasyCrawl to download and install it.")
        self.update_banner.show()

    def _exporting(self) -> bool:
        return bool(self._render_worker and self._render_worker.isRunning())

    def _export_clicked(self):
        """The header button exports, and while an export runs it cancels."""
        if self._exporting():
            self.cancel_export()
        else:
            self.render()

    def _sync_export_label(self):
        codec = export.CODECS[self.project.codec]
        if not self._exporting():          # while exporting the button reads "Cancel export"
            self.export_btn.setText("Export PNG sequence" if codec.key == "png" else f"Export {codec.label}")
        look = self.project.look
        self.format_chip.setText(f"{look.width} × {look.height}  ·  {self.project.timing.fps:g} fps")
        self.output_panel.sync_delivery()
        if hasattr(self,'export_action'):
            self.export_action.setText("Export PNG sequence" if codec.key=="png" else f"Export {codec.label}")
            self._sync_export_actions()

    def _sync_export_actions(self, running=None):
        if not hasattr(self,'export_action'):
            return
        running=self._exporting() if running is None else running
        self.export_action.setEnabled(self.build is not None and not running)
        self.review_pdf_action.setEnabled(self.build is not None and not running)
        self.still_action.setEnabled(self.build is not None)
        self.preview.still_button.setEnabled(self.build is not None)
        self.cancel_export_action.setEnabled(running and not getattr(self,'_export_cancel_pending',False))

    def _set_chips(self, values):
        for chip, value in zip(self.chips, values):
            chip.setText(value)
            chip.setVisible(bool(value))

    def _sync_ready(self):
        """Export and the transport need a finished layout."""
        if not self._exporting():          # during an export the button stays live, as Cancel
            self.export_btn.setEnabled(self.build is not None)
        self._sync_export_actions()
        self.preview.play.setEnabled(self.preview.slider.maximum() > 0)
        self.preview.slider.setEnabled(self.preview.slider.maximum() > 0)

    # ---- unsaved state -----------------------------------------------------

    @property
    def _unsaved(self) -> bool:
        return self.isWindowModified()

    @_unsaved.setter
    def _unsaved(self, on: bool):
        self.setWindowModified(bool(on))     # the dot in the title bar

    def _mark_unsaved(self):
        self._unsaved = True

    def _panel_state(self):
        """(what affects the picture, what only affects the export) as comparable strings."""
        p = self.project
        picture = json.dumps([p.look.to_dict(), p.timing.to_dict(), p.list_columns, p.max_panel, p.logos],
                             sort_keys=True)
        output = json.dumps([p.output_dir, p.basename, p.timestamp_output, p.version_output, p.codec, p.alpha, p.write_fusion, p.write_report, p.fmt])
        return picture, output

    def change_resolution(self, width: int, height: int, scale_look=None):
        """Switch delivery size. Asks whether the look should scale with it
        (pass scale_look to skip the question)."""
        look = self.project.look
        if (width, height) == (look.width, look.height):
            return
        if scale_look is None:
            scale_look = True
            if height != look.height:
                factor = height / look.height
                box = QMessageBox(self)
                box.setWindowTitle("Change resolution")
                box.setText(f"Scale the look to {width} × {height}?")
                box.setInformativeText(
                    f"Sizes are in pixels, so at the new size the type would be "
                    f"{'larger' if factor < 1 else 'smaller'} in the frame unless it scales too.\n\n"
                    f"Scale look: fonts, spacing, logos and offsets × {factor:g} — the same picture at the new size.\n"
                    f"Canvas only: keep every size as it is and just re-centre the column.")
                scale = box.addButton("Scale look", QMessageBox.AcceptRole)
                canvas = box.addButton("Canvas only", QMessageBox.ActionRole)
                box.addButton(QMessageBox.Cancel)
                box.setDefaultButton(scale)
                box.exec()
                if box.clickedButton() not in (scale, canvas):
                    self.output_panel.sync_delivery()      # put the menu back
                    return
                scale_look = box.clickedButton() is scale
        self.project.set_resolution(width, height, scale_look)
        for panel in (self.look_panel, self.music_panel, self.timing_panel, self.output_panel):
            panel.load()
        label = self.preview.view.selected
        if label:
            self.preview.logo_bar.load(label, self.project.logo_settings.get(label, {}))
        self.sheet_editor.commit_undo()              # logo offsets and arrangement gaps moved
        self._panel_changed()

    def _panel_changed(self):
        """A panel says something changed. Panels also say so when a field merely
        loses focus, so compare: only a real difference dirties the project, and
        only a difference in the picture costs a re-layout."""
        state = self._panel_state()
        if state == self._panel_last:
            return
        picture_changed = state[0] != self._panel_last[0]
        if picture_changed:
            old_look, _, old_columns, *_ = json.loads(self._panel_last[0])
            new_look, _, new_columns, *_ = json.loads(state[0])
            if (old_look["width"], old_look["height"]) != (new_look["width"], new_look["height"]):
                # Resolution changes also scale logo positions and other project settings.
                self._look_undo.clear()
                self._look_redo.clear()
            elif self.tabs.currentWidget() is self.logo_workspace:
                self.sheet_editor.commit_undo("Logos")
            elif (old_look,old_columns) != (new_look,new_columns):
                self._look_undo.append((old_look,old_columns))
                del self._look_undo[:-UNDO_LIMIT]
                self._look_redo.clear()
            self._sync_history()
        self._panel_last = state
        self._unsaved = True
        self._sync_export_label()
        if picture_changed:
            self.schedule_rebuild()

    # ---- menus -------------------------------------------------------------

    def _menus(self):
        m = self.menuBar().addMenu("&File")
        self._act(m, "Open Project…", "Ctrl+Shift+O", self.open_project)
        self._act(m, "Import credit file…", QKeySequence.Open, self.open_sheet).setToolTip(
            'Import the initial credits. For revisions, use Update from Revised Sheet.')
        self._act(m, "Import Google Sheet…", "Ctrl+Shift+G", self.open_google_sheet).setToolTip(
            "Link the initial Google spreadsheet. For later changes, use Google Sheet → Refresh from Google Sheet.")
        self.recent_menu = m.addMenu("Recent projects")
        m.addSeparator()
        self._act(m, "Update from Revised Sheet…", "Ctrl+U", self.update_from_sheet).setToolTip(
            "Review source credit changes while retaining EasyCrawl formatting")
        self._act(m, "Import History…", None, self.show_import_history)
        google = m.addMenu("Google Sheet")
        self.refresh_action = self._act(google, "Refresh from Google Sheet", "Ctrl+Shift+U",
                                        lambda: self._fetch_google(manual=True))
        self.refresh_action.setIcon(self.style().standardIcon(QStyle.SP_BrowserReload))
        self.refresh_action.setToolTip("Refresh the linked Google Sheet and review changes (Ctrl+Shift+U)")
        self.sheet_refresh_button.setDefaultAction(self.refresh_action)
        self.master_source_action = self._act(google, "Google Sheet is master for credit text", None,
            lambda checked: self._set_google_master(checked))
        self.master_source_action.setCheckable(True)
        self.master_source_action.setChecked(self.project.google_sheet_master)
        self.master_source_action.setToolTip("Review all differences against the Google Sheet, including earlier skipped edits and capitalization. All incoming changes start selected.")
        self.watch_action = self._act(google, "Watch Google Sheet for Changes", None, self._sync_google)
        self.watch_action.setCheckable(True)
        self.watch_action.setChecked(self._settings().value("google/watch", True, type=bool))
        self.watch_action.setToolTip(f"Check the sheet every {WATCH_INTERVAL_MS // 1000} seconds "
                                     f"and say when it has changed")
        self.auto_apply_action = self._act(google, "Apply Google Sheet Changes Automatically", None, self._sync_google)
        self.auto_apply_action.setCheckable(True)
        self.auto_apply_action.setChecked(self._settings().value("google/auto_apply", False, type=bool))
        self.auto_apply_action.setToolTip("Apply changes while watching. In master mode the Google Sheet supplies all credit text; "
                                          "with master mode off, conflicting local text edits are held for review.")
        self.import_options_action = self._act(m, "Import Options…", None, self.import_options)
        self.import_options_action.setToolTip("Which worksheet, columns and start row the credits are read from")
        self._act(m, "Reload Sheet (discard edits)", QKeySequence.Refresh,
                  lambda: self.load_sheet(self.project.source))
        m.addSeparator()
        self._act(m, "Save Project", QKeySequence.Save, self.save_project)
        self._act(m, "Save Project As…", QKeySequence.SaveAs, lambda: self.save_project(True))
        self._act(m, "Version Up", "Ctrl+Alt+V", self.version_up).setToolTip(
            "Save the current credits as the next numbered snapshot in this project")
        self.snapshots_action = self._act(m, "Version Snapshots…", None, self.version_snapshots)
        self.snapshots_action.setToolTip("Save, rename and restore named project milestones")
        assets=m.addMenu('Project files')
        self._act(assets, "Collect Files into Project Folder", None, self.collect_files).setToolTip(
            "Copy the sheet and logo artwork next to the project so the folder can be moved or shared")
        self._act(assets, "Relink Missing Files…", None, self.relink_files)
        m.addSeparator()
        presets=m.addMenu('Look presets')
        self._act(presets, "Save Look As…", None, self.save_look)
        self._act(presets, "Load Look…", None, self.load_look)
        m.addSeparator()
        file_export=m.addMenu("Export")
        self._act(file_export,"Review and export movie…",None,self.render)
        self.still_action=self._act(file_export,"Current frame (PNG or JPEG)…",None,lambda: self.export_still(self.build,self.preview))
        self.preview.still_button.clicked.connect(self.still_action.trigger)
        self.review_pdf_action=self._act(file_export, "Review PDF…", None, self.export_review_pdf)
        self.review_pdf_action.setEnabled(self.build is not None)
        m.addSeparator()
        self._act(m, "Quit", QKeySequence.Quit, self.close)
        self._rebuild_recent_menu()

        e = self.menuBar().addMenu("&Edit")
        self.undo_action = self._act(e, "Undo", QKeySequence.Undo, self.undo)
        self.redo_action = self._act(e, "Redo", QKeySequence.Redo, self.redo)
        e.addSeparator()
        # No window-wide shortcuts for these: the sheet and text fields handle the keys themselves.
        self._act(e, "Cut", None, lambda: self._edit("cut")).setShortcutVisibleInContextMenu(True)
        self._act(e, "Copy", None, lambda: self._edit("copy"))
        self._act(e, "Paste", None, lambda: self._edit("paste"))
        e.addSeparator()
        rows=e.addMenu('Rows')
        self._act(rows, "Insert Row Above", "Ctrl+Alt+Up", lambda: self._sheet(lambda s: s.insert_rows(above=True)))
        self._act(rows, "Insert Row Below", "Ctrl+Alt+Down", lambda: self._sheet(lambda s: s.insert_rows(above=False)))
        self._act(rows, "Insert Rows Above…", None, lambda: self._sheet(lambda s: s.insert_rows_dialog(above=True)))
        self._act(rows, "Insert Rows Below…", None, lambda: self._sheet(lambda s: s.insert_rows_dialog(above=False)))
        self._act(rows, "Delete Rows", "Ctrl+Alt+Backspace", lambda: self._sheet(lambda s: s.delete_rows()))
        e.addSeparator()
        self._act(e, "Dismiss Problem", "Ctrl+D", lambda: self._sheet(lambda s: s.dismiss(
            None if s.finding_index >= 0 else s._selected_finding_indices())))
        self._act(e, "Find…", QKeySequence.Find, self.find)
        e.addSeparator()
        prefs = self._act(e, "Preferences…", "Ctrl+,", self.show_preferences)
        prefs.setMenuRole(QAction.MenuRole.PreferencesRole)

        v = self.menuBar().addMenu("&View")
        self._act(v,'Jump to section…','Ctrl+J',self.workspace_navigation.open_section_dialog)
        v.addAction(self.sheet_editor.show_row_types_action)
        v.addSeparator()
        self._act(v, "Play / Pause", "Space", self.preview.toggle_play)
        self._act(v, "Previous Section", "Ctrl+Up", lambda: self.preview.slider.jump(-1))
        self._act(v, "Next Section", "Ctrl+Down", lambda: self.preview.slider.jump(1))
        v.addSeparator()
        guides=v.addMenu('Guides')
        for action in self.preview.guide_actions:
            guides.addAction(action)

        v.addSeparator()
        gpu = self._act(v, "GPU Preview (restart to apply)", None, lambda: None)
        gpu.setCheckable(True)
        gpu.setChecked(QSettings("easycrawl", "EasyCrawl").value("preview/gpu", True, type=bool))
        gpu.toggled.connect(lambda enabled: QSettings("easycrawl", "EasyCrawl").setValue("preview/gpu", enabled))

        r = self.menuBar().addMenu("E&xport")
        self.export_action = self._act(r, "Export", "Ctrl+R", self.render)
        self.cancel_export_action = self._act(r, "Cancel Export", "Ctrl+.", self.cancel_export)
        self.cancel_export_action.setEnabled(False)
        self._act(r, "Export Settings…", None, lambda: self._open_top_page(self.output_panel))
        r.addSeparator()
        r.addAction(self.still_action)
        r.addAction(self.review_pdf_action)
        self._act(r, "Export Credits as CSV…", None, self.sheet_editor.export_csv)
        self._act(r, "Check a Rendered Movie…", None, self.check_movie)

        help_menu = self.menuBar().addMenu("&Help")
        self._act(help_menu, "Update EasyCrawl…", None, self.update_app)
        self._sync_export_label()

    def export_still(self,build,panel):
        if build is None:
            return
        from ..render import render_still
        panel.play.setChecked(False)
        frame=panel.slider.value()
        project=Path(self.project_path or self.project.source or "Credits")
        name=project.name.removesuffix(proj.PROJECT_SUFFIX) if self.project_path else project.stem
        owner=getattr(self,"_revision_dialog",None) or self
        dialog=QFileDialog(owner,"Save current crawl frame")
        dialog.setAcceptMode(QFileDialog.AcceptSave)
        dialog.setNameFilters(["PNG image (*.png)","JPEG image (*.jpg *.jpeg)"])
        dialog.setDefaultSuffix("png")
        dialog.filterSelected.connect(lambda selected: dialog.setDefaultSuffix("jpg" if selected.startswith("JPEG") else "png"))
        dialog.selectFile(str(project.with_name(f"{name} - Frame {frame}")))
        if not dialog.exec():
            return
        path=Path(dialog.selectedFiles()[0])
        if path.suffix.lower() not in (".jpg",".jpeg",".png"):
            QMessageBox.warning(owner,"Could not save frame","Choose a .png, .jpg or .jpeg filename.")
            return
        from tempfile import NamedTemporaryFile
        temporary=None
        try:
            image=render_still(build.layout,self.project.look,frame,self.project.timing.head_hold,build.solution.speed)
            with NamedTemporaryFile(dir=path.parent,delete=False) as output:
                temporary=Path(output.name)
                if path.suffix.lower()==".png":
                    image.save(output,"PNG")
                else:
                    image.save(output,"JPEG",quality=95,subsampling=0)
            temporary.replace(path)
        except Exception as error:
            QMessageBox.warning(owner,"Could not save frame",str(error))
        else:
            self.statusBar().showMessage(f"Saved frame {frame} to {path}",8000)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def export_review_pdf(self):
        from .review_pdf import section_choices, write_review
        build=self.build
        if build is None:
            return
        choices=[("Whole crawl",None), *section_choices(build)]
        label,ok=QInputDialog.getItem(self,"Export review PDF","Include in the proof",
                                      [label for label,_ in choices],0,False)
        if not ok:
            return
        project=Path(self.project_path or self.project.source or "Credits")
        name=project.name.removesuffix(proj.PROJECT_SUFFIX) if self.project_path else project.stem
        path,_=QFileDialog.getSaveFileName(self,"Export review PDF",str(project.with_name(name+" - Review.pdf")),"PDF files (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path+=".pdf"
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            write_review(path,build,self.project.look,dict(choices)[label])
        except Exception as error:
            QMessageBox.warning(self,"Could not export review PDF",str(error))
        else:
            self.statusBar().showMessage("Saved review PDF: "+path,8000)
        finally:
            QApplication.restoreOverrideCursor()

    def update_app(self):
        if getattr(sys, "frozen", False):
            from .installer import install
            install(self)
            return
        updater = Path(__file__).resolve().parents[2] / "Update EasyCrawl.bat"
        if sys.platform != "win32" or getattr(sys, "frozen", False) or not updater.is_file():
            QMessageBox.information(self, "Update EasyCrawl",
                                    "This updater needs a Windows Git checkout with the Update EasyCrawl utility.")
            return
        if self._exporting():
            QMessageBox.information(self, "Update EasyCrawl", "Finish or cancel the export before updating.")
            return
        if QMessageBox.question(
                self, "Update EasyCrawl",
                "Close EasyCrawl and download the latest code?\n"
                "You will be asked to save any project changes. The updater stops if the code has local changes.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        # Launch only after closeEvent has accepted saving and completed worker shutdown.
        if not self.close():
            return
        started, _ = QProcess.startDetached(
            "cmd.exe", ["/c", str(updater), "-WaitForPid", str(os.getpid())], str(updater.parent))
        if not started:
            self.show()
            QMessageBox.warning(self, "Update EasyCrawl", "Could not start the updater. Try Update EasyCrawl.bat in the app folder.")

    def _act(self, menu, text, shortcut, fn):
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(shortcut)
        a.triggered.connect(fn)
        menu.addAction(a)
        return a

    def show_import_history(self):
        from .import_history_dialog import ImportHistoryDialog
        ImportHistoryDialog(self.project, self).exec()

    def _title(self):
        name = Path(self.project_path).name if self.project_path else "Untitled"
        src = Path(self.project.source).name if self.project.source else ""
        if self.project.source_url:
            src = "Google Sheet" + (f" · {self.project.sheet}" if self.project.sheet else "")
        elif src and self.project.sheet and ingest.is_workbook(self.project.source):
            src = f"{src} · {self.project.sheet}"
        if self.project.credit_version:
            name += f" · v{self.project.credit_version}"
        self.setWindowTitle(f"{name}[*] — EasyCrawl")
        self.title_label.setText(name.replace(proj.PROJECT_SUFFIX, ""))
        self.subtitle_label.setText(src)
        from .import_history_dialog import latest_import_text
        self.subtitle_label.setToolTip(latest_import_text(self.project)+'\n'+(self.project.source_url or self.project.source))
        self.import_history_button.setEnabled(bool(self.project.import_history))
        if hasattr(self, "import_options_action"):
            self.import_options_action.setEnabled(bool(self.project.source))

    def _sheet(self, fn):
        """Run a sheet action from a menu: show the Credits tab first."""
        self.tabs.setCurrentWidget(self.sheet_editor)
        fn(self.sheet_editor)

    def _edit(self, op: str):
        """Cut / copy / paste go to whatever has focus: the sheet, or a text field."""
        from PySide6.QtWidgets import QApplication
        widget = QApplication.focusWidget()
        table = self.sheet_editor.table
        if widget is table or widget is table.viewport():
            getattr(self.sheet_editor, op)()
        elif widget is not None and hasattr(widget, op):
            getattr(widget, op)()

    def find(self):
        self.tabs.setCurrentWidget(self.sheet_editor)
        self.sheet_editor.focus_search()

    # ---- undo --------------------------------------------------------------

    def undo(self):
        if self.tabs.currentWidget() is self.look_tabs:
            self._restore_look(self._look_undo,self._look_redo)
        elif self.tabs.currentWidget() in (self.sheet_editor,self.logo_workspace):
            self.sheet_editor.undo()

    def redo(self):
        if self.tabs.currentWidget() is self.look_tabs:
            self._restore_look(self._look_redo,self._look_undo)
        elif self.tabs.currentWidget() in (self.sheet_editor,self.logo_workspace):
            self.sheet_editor.redo()

    def _restore_look(self,source,destination):
        if not source:
            return
        from ..look import Look
        project=self.project
        destination.append((project.look.to_dict(),project.list_columns))
        look,project.list_columns=source.pop()
        project.look=Look.from_dict(look)
        self.look_panel.load()
        self.music_panel.load()
        self._panel_last=self._panel_state()
        self._unsaved=True
        self._sync_history()
        self.schedule_rebuild()

    def _sync_history(self):
        page=self.tabs.currentWidget()
        scope=self.tabs.tabText(self.tabs.currentIndex())
        if page is self.look_tabs:
            undo,redo=bool(self._look_undo),bool(self._look_redo)
        elif page in (self.sheet_editor,self.logo_workspace):
            undo,redo=self.sheet_editor.can_undo(),self.sheet_editor.can_redo()
        else:
            undo,redo=False,False
        for action,verb,enabled in ((self.undo_action,"Undo",undo),(self.redo_action,"Redo",redo)):
            action.setText(f"{verb} {scope} change")
            action.setEnabled(enabled)

    def _dismissed_changed(self):
        """Keep the build's findings (which gate export) in step with the dismissals."""
        self._unsaved = True
        if self.build is not None:
            hidden = set(self.project.dismissed)
            self.build.findings = [f for f in self.build.findings if not (f.key and f.key in hidden)]

    def _history_restored(self):
        """Refresh controls bound to restored project values."""
        self.look_panel.load()
        self.music_panel.load()
        self._panel_last = self._panel_state()
        label = self.preview.view.selected
        if label:
            self.preview.logo_bar.load(label, self.project.logo_settings.get(label, {}))

    # ---- recent files ------------------------------------------------------

    def _settings(self) -> QSettings:
        settings = QSettings("easycrawl", "Crawl")
        if not settings.contains("recent"):
            # Preferences used to live under the studio's name; carry the recent list over once.
            old = QSettings("Periscope", "Crawl")
            if old.contains("recent"):
                settings.setValue("recent", old.value("recent"))
        return settings

    def _recent(self):
        value = self._settings().value("recent", [])
        paths = [value] if isinstance(value, str) else list(value or [])
        return [p for p in paths if p and p.endswith(proj.PROJECT_SUFFIX) and Path(p).is_file()]

    def _project_recent_name(self, path):
        name = Path(path).name
        return name[:-len(proj.PROJECT_SUFFIX)] if name.endswith(proj.PROJECT_SUFFIX) else Path(path).stem

    def _remember(self, path: str):
        if not path.endswith(proj.PROJECT_SUFFIX):
            return
        path = str(Path(path).resolve())
        projects = [path] + [p for p in self._recent() if p != path]
        self._settings().setValue('recent', projects[:RECENT_LIMIT])
        self._rebuild_recent_menu()

    def _rebuild_recent_menu(self):
        self.recent_menu.clear()
        projects=self._recent()
        names=[self._project_recent_name(path) for path in projects]
        for path,name in zip(projects,names):
            if names.count(name)>1:name+=' — '+str(Path(path).parent)
            action=self.recent_menu.addAction(name.replace('&','&&'),lambda p=path:self.open_path(p))
            action.setData(path)
            action.setToolTip('Open saved project: layouts, artwork and timing\n'+path)
        self.recent_menu.setToolTipsVisible(True)
        self.recent_menu.setEnabled(bool(projects))

    # ---- drag and drop -----------------------------------------------------

    def dragEnterEvent(self, event):
        data = event.mimeData()
        if data.hasUrls() or (data.hasText() and gsheets.is_link(data.text())):
            event.acceptProposedAction()

    def dropEvent(self, event):
        data = event.mimeData()
        links = [url.toString() for url in data.urls() if not url.isLocalFile() and gsheets.is_link(url.toString())]
        if not links and data.hasText() and gsheets.is_link(data.text()):
            links = [data.text().strip()]
        if links:
            self.open_google_sheet(links[0])
            event.acceptProposedAction()
            return
        paths = [url.toLocalFile() for url in data.urls() if url.isLocalFile()]
        images = [p for p in paths if p.lower().endswith(IMAGE_SUFFIXES)]
        others = [p for p in paths if p not in images]
        if others:
            self.open_path(others[0])
        if images and self.crawl is not None:
            self.tabs.setCurrentWidget(self.sheet_editor)
            self.sheet_editor.add_logo_paths(images)
        event.acceptProposedAction()

    # ---- files -------------------------------------------------------------

    def open_path(self, path: str):
        """Open whatever this is: a project, a sheet, or a Google Sheets link."""
        if gsheets.is_link(path):
            self.open_google_sheet(path)
        elif path.endswith(proj.PROJECT_SUFFIX):
            self.open_project(path)
        elif path.lower().endswith(SHEET_SUFFIXES):
            choice = self._update_or_replace(Path(path).name)
            if choice == "update":
                self.update_from_sheet(path)
            elif choice == "replace":
                self.load_sheet(path, replacement_confirmed=True)
        else:
            QMessageBox.information(self, "Can't open that",
                                    "Open a spreadsheet, Word document, text PDF, or text file, a Google Sheets link, "
                                    "or a project (.crawl.json).")

    def _update_or_replace(self, name: str) -> str:
        """A crawl is already open: is this sheet a revision of it, or a different job?
        Returns 'update', 'replace' (edits already confirmed as discardable) or ''."""
        if self.crawl is None or not self.sheet_editor.table.rowCount():
            return "replace"
        box = QMessageBox(self)
        box.setWindowTitle("Import sheet")
        box.setText(f"Bring {name} into this crawl?")
        box.setInformativeText("Update keeps your layout, logos and edits and shows what changed. "
                               "Replace starts again from this sheet.")
        update = box.addButton("Update", QMessageBox.AcceptRole)
        replace = box.addButton("Replace", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is update:
            return "update"
        if box.clickedButton() is replace:
            return "replace"
        return ""

    def open_sheet(self):
        path, _ = QFileDialog.getOpenFileName(self, "Credits sheet", "", ingest.SOURCE_FILTER)
        if path:
            self.load_sheet(path)

    def new_blank(self):
        """Start typing with no source file."""
        self.project.source_url = ""
        self._pending_url = ""
        self.project.rows = [["", "", ""] for _ in range(40)]
        self.project.arrangements[:] = []
        self.project.overrides[:] = []
        self.project.cell_formats[:] = []
        self.project.spacer_rows[:] = []
        self.project.music_blocks[:] = []
        self.project.import_notes[:] = []
        self.project.base_rows = None
        self.project.hidden_rows[:] = []
        self.project.base_hidden_rows[:] = []
        self.load_sheet("", preserve_edits=True)
        self.sheet_editor.table.setCurrentCell(0, 0)
        self.sheet_editor.table.setFocus()

    def load_sheet(self, path: str, preserve_edits=False, *, replacement_confirmed=False) -> bool:
        if not path and not (preserve_edits and self.project.rows is not None):
            return False
        if not preserve_edits and not replacement_confirmed and self.project.rows is not None:
            if QMessageBox.question(self, "Replace edited credits?",
                    "Loading the sheet replaces the credits edited in this project. Continue?") != QMessageBox.Yes:
                return False
        fresh = not (preserve_edits and self.project.rows is not None)
        previous_settings=(self.project.sheet,self.project.columns,self.project.start_row)
        if fresh and path and not self._prepare_import(path):
            self.project.sheet,self.project.columns,self.project.start_row=previous_settings
            return False
        try:
            rows, notes = proj.read_source(self.project, path) if fresh else (self.project.rows, [])
        except Exception as e:
            self.project.sheet,self.project.columns,self.project.start_row=previous_settings
            QMessageBox.critical(self, "Can't read sheet", str(e))
            return False
        self.project.source = str(Path(path).resolve()) if path else ""
        if fresh:
            if not preserve_edits or self._pending_url:
                self.project.source_url = self._pending_url
            self._pending_url = ""
        if not preserve_edits:
            self.project.rows = None
            self.project.arrangements[:] = []
            self.project.overrides[:] = []
            self.project.cell_formats[:] = []
            self.project.spacer_rows[:] = []
            self.project.music_blocks[:] = []
        if fresh:
            # What the client sent, kept so a revised sheet can be merged in later.
            self.project.base_rows = [list(r) for r in rows]
            self.project.hidden_rows[:] = ingest.hidden_ranges(rows)
            self.project.base_hidden_rows[:] = ingest.hidden_ranges(rows)
            self.project.record_import(rows)
            self.project.import_notes[:] = notes
            self.project.dismissed[:] = [k for k in self.project.dismissed if not k.startswith("import|")]
        self._look_undo.clear()
        self._look_redo.clear()
        if self.assistant_dialog:
            self.assistant_dialog.reset()
        self.sheet_editor.load(rows)
        self.crawl = proj.crawl_from_rows(self.project, rows)
        if path and not self.project.output_dir:
            # A default, not an edit: don't let it read as an unsaved change.
            self.project.output_dir = str(Path(path).parent / "render")
            self.output_panel.load()
            self._panel_last = (self._panel_last[0], self._panel_state()[1])
        self._title()
        if path:
            message = f"Loaded {Path(path).name}: {self.crawl.describe()}"
            if fresh and notes:
                message = (f"{Path(path).name} doesn't quite match the template: {len(notes)} "
                           f"row{'s' if len(notes) != 1 else ''} adjusted on import — see the warnings in Credits")
                self._sticky_message = message      # survive the "laid out" message that follows
            self.statusBar().showMessage(message)
        self._sync_google()
        self.schedule_rebuild()
        return True

    def update_from_sheet(self, path: str = "", from_google: bool = False, silent: bool = False):
        """Merge a revised credits sheet into the crawl as it stands.

        `from_google`: the file is a fresh download of the project's Google Sheet.
        `silent`: apply the changes without asking, unless some collide with
        edits made here, in which case nothing is applied and None is returned
        so the caller can offer a review. Returns the changes found."""
        from .. import changes
        from .change_dialog import ChangeDialog
        if self.crawl is None:
            self.open_sheet()
            return
        if not path:
            start = str(Path(self.project.source).parent) if self.project.source else ""
            path, _ = QFileDialog.getOpenFileName(self, "Revised credits sheet", start,
                                                  ingest.SOURCE_FILTER)
        if not path:
            return
        import_settings = (self.project.sheet, self.project.columns, self.project.start_row)
        def restore_import_settings():
            self.project.sheet, self.project.columns, self.project.start_row = import_settings
        if not self._prepare_import(path):
            restore_import_settings()
            return
        try:
            new_rows, notes = proj.read_source(self.project, path)
        except Exception as e:
            restore_import_settings()
            QMessageBox.critical(self, "Can't read sheet", str(e))
            return
        master = self.project.google_sheet_master and (from_google or gsheets.is_link(self.project.source_url))
        found = (changes.source_diff(self.sheet_editor.rows(),new_rows,protected_logos=self.project.logos) if master
                 else changes.diff(self.project.base_rows, self.sheet_editor.rows(), new_rows))
        name = "the Google Sheet" if from_google else Path(path).name
        def snapshot_before_revision():
            snap=self.project.create_snapshot(f"Before revision from {name}", rows=self.sheet_editor.rows())
            # Import setup may already have selected a different worksheet or columns.
            snap["state"]["sheet"],snap["state"]["columns"],snap["state"]["start_row"]=import_settings

        visibility_changed=ingest.hidden_ranges(new_rows) != self.project.base_hidden_rows
        if not found:
            if visibility_changed:
                snapshot_before_revision()
                self.sheet_editor.apply_update(new_rows, [], notes)
                self._unsaved = True
            # Still the new reference point: its rows match what is here.
            self.project.base_rows = [list(r) for r in new_rows]
            self.project.source = str(Path(path).resolve())
            if not from_google:
                self.project.source_url = ""
            if self.project.record_import(new_rows, "No changes", deduplicate=silent):
                self._unsaved = True
            self._title()
            if silent:
                self.statusBar().showMessage(f"{name[0].upper() + name[1:]} has no changes to bring in.")
            else:
                QMessageBox.information(self, "No changes", f"{name[0].upper() + name[1:]} has no changes to bring in.")
            return []
        if silent:
            if any(c.conflict for c in found):
                restore_import_settings()
                return None
            accepted = list(found)
        else:
            dialog = ChangeDialog(found, name, self, current_rows=self.sheet_editor.rows(), incoming_rows=new_rows, authoritative=master)
            if dialog.exec() != ChangeDialog.Accepted:
                restore_import_settings()
                return
            accepted = dialog.accepted_changes()
        if accepted or visibility_changed:
            snapshot_before_revision()
        self.project.source = str(Path(path).resolve())
        if not from_google:
            self.project.source_url = ""
        self.project.record_import(new_rows, "Updated" if accepted else "Reviewed; kept current credits",
                                   applied=len(accepted), skipped=len(found)-len(accepted))
        self.tabs.setCurrentWidget(self.sheet_editor)
        self.sheet_editor.apply_update(new_rows, accepted, notes)
        self._unsaved = True
        self._title()
        skipped = len(found) - len(accepted)
        self.statusBar().showMessage(f"Updated from {name}: {changes.summary(accepted)}" +
                                     (f"; {skipped} not applied" if skipped else ""))
        return found

    # ---- how the sheet is read ----------------------------------------------

    def _prepare_import(self, path: str, force: bool = False) -> bool:
        """Settle which worksheet, columns and start row `path` is read with,
        asking only when it isn't obvious. False if the user cancelled."""
        p = self.project
        document=Path(path).suffix.lower() in (".pdf",".docx")
        reason = "Check the extracted text, reading order and credit columns before importing." if document else ""
        if document and Path(path).suffix.lower()!=Path(p.source).suffix.lower():
            p.columns=""
            p.start_row=1
        try:
            if ingest.is_workbook(path):
                infos = ingest.sheets(path)
                names = [info.name for info in infos if info.filled]
                if p.sheet not in names:
                    if len(names) == 1:
                        p.sheet = names[0]          # the only tab with anything on it
                    elif len(names) > 1:
                        reason = (f"{Path(path).name} has {len(names)} worksheets. Which one holds the credits?"
                                  if not p.sheet else
                                  f"{Path(path).name} has no worksheet called {p.sheet!r}. Which one holds the credits?")
                        p.sheet = ingest.guess_sheet(infos) or ""
            else:
                p.sheet = ""
            if not reason and not p.columns:
                detected = ingest.detect_columns(ingest.read_grid(path, p.sheet or None))
                if detected != ingest.TEMPLATE_COLUMNS:
                    first, _, last = detected.partition(",")
                    reason = (f"The credits in {Path(path).name} seem to be in columns {first}–{detected[-1]}, "
                              f"not B–D as in the template. Check which columns hold what.")
        except Exception as e:
            QMessageBox.critical(self, "Can't read sheet", str(e))
            return False
        if not reason and not force:
            return True
        dialog = ImportDialog(path, p.sheet, p.columns, p.start_row, reason, self)
        if dialog.exec() != ImportDialog.Accepted:
            return False
        p.sheet, p.columns, p.start_row = dialog.sheet, dialog.columns, dialog.start_row
        return True

    def import_options(self):
        """Re-read the current source with different import settings."""
        source = self.project.source
        if not source or not Path(source).is_file():
            QMessageBox.information(self, "Import options", "Open a sheet first.")
            return
        before = (self.project.sheet, self.project.columns, self.project.start_row)
        if not self._prepare_import(source, force=True):
            return
        if before == (self.project.sheet, self.project.columns, self.project.start_row):
            return
        self._unsaved = True
        untouched = self.project.base_rows is not None and self.sheet_editor.rows() == [list(r) for r in self.project.base_rows]
        if untouched or self.project.rows is None:
            # Nothing edited since the sheet came in: just read it again.
            self.project.rows = None
            url = self.project.source_url
            self._pending_url = url
            self.load_sheet(source)
        else:
            self.update_from_sheet(source, from_google=bool(self.project.source_url))

    # ---- Google Sheets ------------------------------------------------------

    def _sheet_folder(self) -> str:
        """Where a downloaded Google Sheet is kept: with the project's assets when it has a
        home, otherwise in the app's data folder."""
        if self.project_path:
            stem = Path(self.project_path).name
            stem = stem[:-len(proj.PROJECT_SUFFIX)] if stem.endswith(proj.PROJECT_SUFFIX) else Path(stem).stem
            return str(Path(self.project_path).parent / (stem + proj.ASSETS_SUFFIX))
        return str(Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)) / "sheets")

    def open_google_sheet(self, url: str = ""):
        """Download a shared Google Sheet and open it like a file."""
        if not url:
            url, ok = QInputDialog.getText(
                self, "Import Google Sheet",
                "Paste the sheet's link. It must be shared as \"Anyone with the link\" (Viewer is enough).\n"
                "The whole workbook is downloaded, so every tab is available.")
            if not ok or not url.strip():
                return
        try:
            url = gsheets.canonical(url.strip())
        except gsheets.GoogleSheetError as e:
            QMessageBox.critical(self, "Not a Google Sheets link", str(e))
            return
        if url == self.project.source_url and self.crawl is not None:
            self._fetch_google(manual=True)
            return
        choice = self._update_or_replace("the Google Sheet")
        if not choice:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.statusBar().showMessage("Downloading from Google Sheets…")
        try:
            path = gsheets.fetch(url, self._sheet_folder())
        except gsheets.GoogleSheetError as e:
            QMessageBox.critical(self, "Can't download the sheet", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        if choice == "update":
            previous_url = self.project.source_url
            self.project.source_url = url
            if self.update_from_sheet(path, from_google=True) is None:
                self.project.source_url = previous_url
                self._title()
                return
        else:
            self._pending_url = url
            if not self.load_sheet(path, replacement_confirmed=True):
                self._pending_url = ""
                return
        self._title()
        self._sync_google()

    def _set_google_master(self, enabled):
        self.project.google_sheet_master = bool(enabled)
        self._unsaved = True
        self._title()
        self._sync_google()

    def _sync_google(self):
        """Menu state and the watch timer follow whether the source is a Google Sheet."""
        self.master_source_action.blockSignals(True)
        self.master_source_action.setChecked(self.project.google_sheet_master)
        self.master_source_action.blockSignals(False)
        linked = bool(self.project.source_url)
        settings = self._settings()
        settings.setValue("google/watch", self.watch_action.isChecked())
        settings.setValue("google/auto_apply", self.auto_apply_action.isChecked())
        self.sheet_refresh_button.setVisible(linked)
        self.refresh_action.setEnabled(linked and not (self._fetch_worker and self._fetch_worker.isRunning()))
        if linked:
            self.sheet_refresh_button.setToolTip(f"{self.refresh_action.toolTip()}\n{self.project.source_url}")
        self.watch_action.setEnabled(linked)
        self.auto_apply_action.setEnabled(linked and self.watch_action.isChecked())
        if linked and self.watch_action.isChecked():
            if not self._watch_timer.isActive():
                self._watch_timer.start()
        else:
            self._watch_timer.stop()
        if not linked:
            self.banner.setVisible(False)
            self._offered_path = None

    def _fetch_google(self, manual: bool):
        """Download the Google Sheet in the background and compare it with what was brought in."""
        if not self.project.source_url or (self._fetch_worker and self._fetch_worker.isRunning()):
            return
        if self._exporting() and not manual:
            return
        self._fetch_manual = manual
        if manual:
            self.statusBar().showMessage("Checking the Google Sheet…")
        worker = SheetFetchWorker(self.project, self._sheet_folder(), self)
        worker.changed.connect(lambda path: self._fetch_changed(path) if self._fetch_worker is worker and self.project.source_url == worker.project.source_url else None)
        worker.unchanged.connect(lambda path: self._fetch_unchanged(path) if self._fetch_worker is worker and self.project.source_url == worker.project.source_url else None)
        worker.failed.connect(lambda message: self._fetch_failed(message) if self._fetch_worker is worker and self.project.source_url == worker.project.source_url else None)
        self._fetch_worker = worker
        self.refresh_action.setEnabled(False)
        worker.finished.connect(lambda: self.refresh_action.setEnabled(bool(self.project.source_url))
                                if self._fetch_worker is worker else None)
        worker.start()

    def _fetch_changed(self, path: str):
        if self._fetch_manual:
            self.update_from_sheet(path, from_google=True)
            return
        if self.auto_apply_action.isChecked() and not self._modal_open():
            if self.update_from_sheet(path, from_google=True, silent=True) is not None:
                self.banner.setVisible(False)
                return
            held = True        # some changes touch rows edited here: those need a look
        else:
            held = False
        if path == self._offered_path and self.banner.isVisible():
            return
        self._offered_path = path
        self.banner_label.setText(("Current credits differ from the Google Sheet." if self.project.google_sheet_master
                                   else "The Google Sheet has changed since its credits were brought in.")
                                  + (" Some changes touch rows edited here, so nothing was applied." if held else ""))
        self.banner.setVisible(True)

    def _fetch_unchanged(self, path: str):
        if self._fetch_manual:
            self.update_from_sheet(path, from_google=True)
        self._offered_path = None
        self.banner.setVisible(False)

    def _fetch_failed(self, message: str):
        if self._fetch_manual:
            QMessageBox.critical(self, "Can't check the Google Sheet", message)
        else:
            self.statusBar().showMessage(f"Google Sheet check failed: {message}")

    def _review_offered(self):
        self.banner.setVisible(False)
        path = self._offered_path
        self._offered_path = None
        if path and Path(path).is_file():
            self.update_from_sheet(path, from_google=True)
        else:
            self._fetch_google(manual=True)

    def _modal_open(self) -> bool:
        return getattr(self,"_revision_dialog",None) is not None or QApplication.activeModalWidget() is not None

    def open_project(self, path: str = ""):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Project", "", f"Crawl project (*{proj.PROJECT_SUFFIX})")
        if not path:
            return
        if not self._save_pending_credits():
            return
        try:
            p = proj.Project.load(path)
        except Exception as e:
            QMessageBox.critical(self, "Cannot open project", str(e))
            return
        self.project_path = path
        # Swap in place so the panels keep their references.
        self.project.__dict__.update(p.__dict__)
        self.timing_panel.load()
        self.look_panel.load()
        self.music_panel.load()
        self.output_panel.load()
        self._panel_last = self._panel_state()
        self.preview.view.select_logo("")
        self._sync_export_label()
        self._title()
        self.load_sheet(self.project.source, preserve_edits=True)
        self._unsaved = False
        self._remember(path)
        if self.project.load_notes:
            # Files had moved or are missing: say what was done about it.
            self._sticky_message = self.project.load_notes[0]
            self.statusBar().showMessage(self._sticky_message)
            QMessageBox.information(self, "Project files", "\n\n".join(self.project.load_notes))

    def save_project(self, as_new: bool = False):
        if as_new or not self.project_path:
            start = self.project_path or (str(Path(self.project.source).with_suffix("")) + proj.PROJECT_SUFFIX
                                          if self.project.source else "")
            path, _ = QFileDialog.getSaveFileName(self, "Save project", start,
                                                  f"Crawl project (*{proj.PROJECT_SUFFIX})")
            if not path:
                return
            if not path.endswith(proj.PROJECT_SUFFIX):
                path += proj.PROJECT_SUFFIX
            self.project_path = path
        self.project.save(self.project_path)
        if self.assistant_dialog:
            self.assistant_dialog.project_saved()
        self._remember(self.project_path)
        self._unsaved = False
        self._title()
        self.statusBar().showMessage(f"Saved {self.project_path}",5000)

    def version_up(self):
        if self._exporting() or getattr(self, "_revision_dialog", None):
            self.statusBar().showMessage("Finish the export or revision review first.", 5000)
            return
        self.tabs.setFocus()
        path = self.project_path
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Save first version", "",
                                                  f"Crawl project (*{proj.PROJECT_SUFFIX})")
            if not path:
                return
            if not path.endswith(proj.PROJECT_SUFFIX):
                path += proj.PROJECT_SUFFIX
        import copy
        candidate = copy.deepcopy(self.project)
        try:
            snapshot = candidate.version_up(rows=self.sheet_editor.rows())
            candidate.save(path)
        except Exception as exc:
            QMessageBox.critical(self, "Could not save version", str(exc))
            return
        self.project_path = path
        if self.assistant_dialog:
            self.assistant_dialog.project_saved()
        self.project.credit_version = candidate.credit_version
        self.project.basename = candidate.basename
        self.project.rows = candidate.rows
        self.project.snapshots.append(snapshot)
        self.output_panel.load()
        self._panel_last = self._panel_state()
        self._remember(path)
        self._unsaved = False
        self._title()
        self.statusBar().showMessage(f"Saved v{candidate.credit_version} in Version Snapshots.", 6000)

    def version_snapshots(self):
        if self._exporting():
            self.statusBar().showMessage("Wait for the export to finish before managing snapshots.")
            return
        # Move focus out of the sheet editor so any in-progress cell is committed.
        self.tabs.setFocus()
        if self.crawl is not None:
            self.project.rows = self.sheet_editor.rows()
        dialog = SnapshotDialog(self.project, self)
        dialog.changed.connect(self._mark_unsaved)
        dialog.restore_requested.connect(self.restore_snapshot)
        dialog.exec()

    def restore_snapshot(self, snapshot_id: str):
        if self._exporting():
            return
        self.preview.play.setChecked(False)
        self._debounce.stop()
        self._watch_timer.stop()
        # Finish old work without allowing its results to replace the restored version.
        for worker, signals in ((self._worker, ("done", "failed", "finished")),
                                (self._fetch_worker, ("changed", "unchanged", "failed"))):
            if worker is not None:
                for name in signals:
                    try:
                        getattr(worker, name).disconnect()
                    except RuntimeError:
                        pass
                worker.wait()
        self._worker = None
        self._fetch_worker = None
        self._dirty = False
        try:
            self.project.restore_snapshot(snapshot_id)
        except Exception as error:
            QMessageBox.critical(self, "Can't restore snapshot", str(error))
            self._sync_google()
            return
        self.project.load_notes = self.project._repair(
            str(Path(self.project_path).parent) if self.project_path else os.getcwd())
        for panel in (self.timing_panel, self.look_panel, self.music_panel, self.output_panel):
            panel.load()
        self._panel_last = self._panel_state()
        self.preview.view.select_logo("")
        self.preview.clear()
        self._pending_finding_row = None
        self._offered_path = None
        self.banner.setVisible(False)
        self.watch_action.setChecked(False)
        self._sync_google()
        self.load_sheet(self.project.source, preserve_edits=True)
        self._sync_export_label()
        self._unsaved = True
        self._title()
        self.statusBar().showMessage("Snapshot restored. Your previous work is saved in Version Snapshots.")
        if self.project.load_notes:
            QMessageBox.information(self, "Snapshot files", "\n\n".join(self.project.load_notes))

    def relink_files(self):
        dialog = RelinkDialog(self.project, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.replacements:
            return
        relink.apply(self.project, dialog.items, dialog.replacements)
        self.sheet_editor.commit_undo()
        self._unsaved = True
        self._title()
        if "source" in dialog.replacements and self.project.rows is None:
            self.load_sheet(self.project.source, preserve_edits=True)
        else:
            self.schedule_rebuild()
        self.statusBar().showMessage(f"Relinked {len(dialog.replacements)} files. Save the project to keep these paths.")

    def collect_files(self):
        """Make the project folder self-contained: copy outside files in, then save."""
        if not self.project_path:
            self.save_project()
            if not self.project_path:
                return
        try:
            copied = self.project.collect(self.project_path)
            self.project.save(self.project_path)
        except OSError as e:
            QMessageBox.critical(self, "Can't collect files", str(e))
            return
        self._unsaved = False
        self._title()
        folder = Path(self.project_path).parent
        if copied:
            QMessageBox.information(
                self, "Files collected",
                f"Copied {len(copied)} file{'s' if len(copied) != 1 else ''} beside the project:\n" +
                "\n".join(copied[:12]) + ("\n…" if len(copied) > 12 else "") +
                f"\n\nEverything the project needs is now in {folder}. Fonts are not included: "
                f"they must be installed on the other machine.")
        else:
            QMessageBox.information(self, "Nothing to collect",
                                    f"Every file the project uses is already inside {folder}.")
        self.statusBar().showMessage(f"Project folder is self-contained: {folder}")

    def save_look(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save look", "look.json", "Look (*.json)")
        if path:
            self.project.look.save(path)

    def load_look(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load look", "", "Look (*.json)")
        if path:
            from ..look import Look
            self.project.look.__dict__.update(Look.load(path).__dict__)
            self.look_panel.load()
            self.music_panel.load()
            self._panel_changed()

    # ---- rebuild -----------------------------------------------------------

    def _credits_changed(self):
        self._unsaved = True
        self.crawl = proj.crawl_from_rows(self.project, self.sheet_editor.rows())
        self.schedule_rebuild()

    def schedule_rebuild(self, *, logo_only=False):
        if not logo_only:
            self.sheet_editor.rendered_styles.clear()
        # Reparse so artwork assignments and list-column changes reach the build.
        if self.crawl is not None:
            self.crawl = proj.crawl_from_rows(self.project, self.sheet_editor.rows())
            if not logo_only:
                self.sheet_editor.refresh_row_types(self.crawl)
                self.workspace_navigation.refresh(self.crawl)
        self.build = None
        self.logo_workspace.build = None
        self.logo_workspace.view.set_busy(True)
        self._sync_ready()
        if self.crawl is not None:
            self.preview.view.set_busy(True)
        if self._worker and self._worker.isRunning():
            self._dirty = True
            self._worker.requestInterruption()
        self._debounce.start(120 if logo_only else 250)

    def _rebuild(self):
        if self.crawl is None:
            return
        if not self.crawl.groups:
            # Nothing typed yet: an empty frame, not an error.
            self.preview.clear()
            self.preview.view.set_busy(False)
            self._sync_ready()
            self._set_chips(["", "", ""])
            self.sheet_editor.clear_errors("")
            self.statusBar().showMessage("No credits yet")
            return
        if self._worker and self._worker.isRunning():
            self._dirty = True
            return
        self._dirty = False
        self.statusBar().showMessage("Laying out…")
        self._worker = RebuildWorker(self.project, self.crawl, self, logo_layers=self.logo_workspace._layer_cache, preview_tiles=getattr(self, "_preview_tiles", {}))
        worker = self._worker
        worker.done.connect(lambda build, image: self._built(build, image) if self._worker is worker else None)
        worker.failed.connect(lambda message: self._build_failed(message) if self._worker is worker else None)
        worker.finished.connect(lambda: self._maybe_rerun() if self._worker is worker else None)
        self._worker.start()

    def _maybe_rerun(self):
        if self._dirty:
            self._rebuild()

    def _built(self, build: proj.Build, preview_img):
        if self._dirty or self._debounce.isActive():
            return
        self.build = build
        self._preview_tiles = getattr(build, "preview_tiles", {})
        self.sheet_editor.rendered_styles = {(line.row - 1, line.column): line.style for line in build.layout.lines}
        self.workspace_navigation.refresh(build.crawl)
        s, t, look = build.solution, self.project.timing, self.project.look
        self.timing_panel.show_result(build)
        self.sheet_editor.set_findings(build.findings)
        # The strip's own width says what scale it was drawn at (the look may have moved on since).
        self.preview.load(preview_img, preview_img.width / look.width, look.width, look.height, s.speed, t.head_hold,
                          s.total_frames, t.fps, build.layout.panels, lambda f: frames_to_tc(f, t.fps),
                          prepared_image=getattr(build,"preview_qimage",None))
        self.preview.view.centre_x = look.center_x
        self.preview.view.set_logos(build.layout.logos)
        from ..layout_checks import regions
        self.preview.view.hit_regions = build.hit_regions if hasattr(build,"hit_regions") else regions(build.layout, look)
        self.logo_workspace.set_build(build)
        self.preview.slider.set_markers(self._section_markers(build))
        self.preview.view.set_busy(False)
        self._seek_finding()
        self._sync_ready()
        if self.assistant_dialog:
            self.assistant_dialog.on_rebuilt(build)
        self._set_chips([s.timecode, f"{s.speed} px/frame", f"spacing ×{s.flex:.2f}"])
        sticky, self._sticky_message = self._sticky_message, ""
        if sticky:self.statusBar().showMessage(sticky,6000)
        else:self.statusBar().clearMessage()

    def _select_preview_credit(self, row, target, column, jump):
        from ..lint import Finding
        editor = self.sheet_editor
        if not self.build or not 1 <= row <= editor.table.rowCount():
            return
        if not jump and (self.tabs.currentWidget() is not editor or self._expanded_panel):
            return
        self.preview.play.setChecked(False)
        if jump:
            self._restore_panel_layout(restore_scroll=False)
        self.tabs.setCurrentWidget(editor)
        r,c = editor._finding_cell(Finding('selection','info',row,'',target,column=column))
        if editor.table.columnSpan(r,0) > 1:
            c = 0
        editor.table.setRowHidden(r, False)
        editor.table.clearSelection()
        editor._select_cell(r,c)
        editor.table.scrollToItem(editor.table.item(r,c), QAbstractItemView.PositionAtCenter)
        if jump:
            editor.table.setFocus()

    def _row_frame(self, build: proj.Build, y: int) -> int:
        """The frame at which content row `y` is centred in the frame."""
        return round(self.project.timing.head_hold + (y + self.project.look.height / 2) / build.solution.speed)

    def _section_markers(self, build: proj.Build):
        from ..model import Header
        positions = build.layout.row_positions
        return [(self._row_frame(build, positions[b.row]), b.text)
                for b in build.crawl.blocks()
                if isinstance(b, Header) and b.level == 1 and b.row in positions]

    def _build_failed(self, msg: str):
        first = msg.splitlines()[0]
        if self.assistant_dialog and self.assistant_dialog.verify_pending:
            self.assistant_dialog.verify_pending = None
            self.assistant_dialog.say("Recheck failed", first)
        self.preview.view.set_busy(False)
        self.timing_panel.show_result(None, first)
        self.sheet_editor.clear_errors("Can't check — see status")
        self.statusBar().showMessage(first)

    # ---- logos -------------------------------------------------------------

    def _show_logo_layout(self, row):
        self._restore_panel_layout()
        self.tabs.setCurrentWidget(self.logo_workspace)
        self.logo_workspace.refresh()
        self.logo_workspace.select_source_row(row-1)

    def _show_music_style(self):
        self._restore_panel_layout()
        self.tabs.setCurrentWidget(self.look_tabs)
        self.look_tabs.setCurrentWidget(self.music_panel)

    def _workspace_changed(self, *_):
        active = self.tabs.currentWidget() is self.logo_workspace
        self.sheet_editor.history_scope=self.tabs.tabText(self.tabs.currentIndex())
        self._sync_history()
        self.logo_workspace.viewer_toolbar.setVisible(active)
        arranged=active and self.logo_workspace.preview_mode.currentData()=='arrange'
        self.logo_workspace.inspector.setVisible(active)
        self.preview.logo_overlay.present(False)
        if not active and self.preview.view.selected:
            self.preview.view.select_logo("")
        self.preview_stack.setCurrentIndex(1 if arranged else 0)
        if active:
            self.preview.play.setChecked(False)
            self.logo_workspace.refresh()

    def _logo_context(self,row,label):
        if self.tabs.currentWidget() is not self.logo_workspace:return
        if self.logo_workspace.preview_mode.currentData()!='crawl':return
        self.seek_row(row)
        self.preview.view.select_logo(label)

    def _show_logo_location(self, row):
        self.tabs.setCurrentWidget(self.sheet_editor)
        self.sheet_editor.table.setCurrentCell(row - 1, 0)
        self.sheet_editor.table.scrollToItem(self.sheet_editor.table.item(row - 1, 0), QAbstractItemView.PositionAtCenter)
        self.seek_row(row)

    def _logo_artwork_changed(self):
        self._unsaved = True
        self.sheet_editor.commit_undo()
        self.schedule_rebuild()

    def _dismiss_playing_logo(self, playing):
        if playing and self.tabs.currentWidget() is self.sheet_editor:
            self.preview.view.select_logo("")

    def _preview_logo_selection(self, labels):
        if self.tabs.currentWidget() is self.sheet_editor:
            label = next(iter(labels)) if len(labels) == 1 else ""
            if self.preview.logo_bar.label != label:
                self._logo_selected(label)
            return
        if self.tabs.currentWidget() is not self.logo_workspace:
            return
        workspace = self.logo_workspace
        workspace._restoring_build = True
        try:
            if len(labels) == 1:
                label = next(iter(labels))
                for index, section in enumerate(workspace.sections):
                    if label in section["labels"]:
                        workspace.block_list.setCurrentRow(index)
                        break
            workspace._canvas_selection(labels)
        finally:
            workspace._restoring_build = False
        if len(labels) != 1:
            self.preview.logo_bar.load('', {})

    def _logo_selected(self, label: str):
        if label:
            self.preview.play.setChecked(False)
        self.preview.logo_bar.load(label, self.project.logo_settings.get(label, {}))
        self.preview.logo_overlay.present(bool(label) and self.tabs.currentWidget() is self.sheet_editor)

    def _logo_scaled(self, label, factor):
        cfg = self.project.logo_settings.get(label, {})
        self.set_logo_setting(label, {"scale": max(.05, min(10., cfg.get("scale", 1.) * factor))})

    def _logo_moved(self, label: str, dx: int, dy: int):
        cfg = self.project.logo_settings.get(label, {})
        self.set_logo_setting(label, {"dx": int(cfg.get("dx", 0)) + dx, "dy": int(cfg.get("dy", 0)) + dy})

    def auto_logo_levels(self, label: str):
        """Black point from the artwork's own background, so its box disappears."""
        from .. import logos
        cfg = self.project.logo_settings.get(label, {})
        level = logos.auto_black(self.project.logos.get(label), bool(cfg.get("invert")), crop=cfg.get("crop"))
        if level <= 0:
            QMessageBox.information(self, "Auto black",
                f"{label}: no dark gray background was detected.\n\n"
                "Auto black only removes a dark background; it does not change size or position. "
                "Transparent or already-black backgrounds need no adjustment. "
                "For a light background, enable Invert first, then try Auto black.")
            return
        self.set_logo_setting(label, {"black": int(round(level * 100))})
        self.statusBar().showMessage(f"{label}: black point set to {int(round(level * 100))} %")

    def set_logo_settings_batch(self, changes):
        changed = False
        for label, values in changes.items():
            cfg = {**LOGO_DEFAULTS, **self.project.logo_settings.get(label, {}), **values}
            if cfg == {**LOGO_DEFAULTS, **self.project.logo_settings.get(label, {})}:
                continue
            changed = True
            if cfg == LOGO_DEFAULTS:
                self.project.logo_settings.pop(label, None)
            else:
                self.project.logo_settings[label] = cfg
        if not changed:
            return
        self._unsaved = True
        self.sheet_editor.commit_undo()
        self.schedule_rebuild(logo_only=True)

    def set_logo_setting(self, label: str, values: dict):
        """Merge values into the logo's saved settings; all-default entries are dropped."""
        cfg = {**LOGO_DEFAULTS, **self.project.logo_settings.get(label, {}), **values}
        if cfg == {**LOGO_DEFAULTS, **self.project.logo_settings.get(label, {})}:
            return
        if cfg == LOGO_DEFAULTS:
            self.project.logo_settings.pop(label, None)
        else:
            self.project.logo_settings[label] = cfg
        if self.preview.view.selected == label:
            self.preview.logo_bar.load(label, cfg)
        self._unsaved = True
        if self.logo_workspace.inspector.label == label:
            self.logo_workspace.sync_selection(label)
        self.sheet_editor.commit_undo()
        self.schedule_rebuild(logo_only=True)

    # ---- preview navigation ------------------------------------------------

    def seek_row(self, row: int):
        """Pause and centre the preview on a sheet row (or the nearest credit)."""
        if not 1 <= row <= self.sheet_editor.table.rowCount():
            return
        self.preview.play.setChecked(False)
        self._pending_finding_row = row
        self._seek_finding()

    def jump_to_finding(self, row: int, message: str = ""):
        if not 1 <= row <= self.sheet_editor.table.rowCount():
            return
        self.tabs.setCurrentWidget(self.sheet_editor)
        self.seek_row(row)

    def _seek_finding(self):
        row = self._pending_finding_row
        if row is None or self.build is None:
            return
        positions = self.build.layout.row_positions
        target = row if row in positions else min(positions, key=lambda r: (abs(r - row), r < row), default=None)
        y = positions.get(target)
        if y is not None:
            frame = self._row_frame(self.build, y)
            self.preview.slider.setValue(max(0, min(frame, self.preview.slider.maximum())))
        self._pending_finding_row = None

    # ---- render ------------------------------------------------------------

    def render(self):
        if not self.build:
            QMessageBox.information(self, "Not ready to export",
                                    "Wait for the preview to finish updating, or check the status bar for errors."
                                    if self.crawl is not None else "Open a sheet first.")
            return
        if self._render_worker and self._render_worker.isRunning():
            return
        from .preexport_review import PreexportReview
        if PreexportReview(self).exec() != QDialog.Accepted:
            return
        if not self.project.output_dir:
            self.output_panel._browse()
            if not self.project.output_dir:
                return
        for bar in (self.output_panel.progress, self.header_progress):
            bar.setRange(0, self.build.solution.total_frames)
            bar.setValue(0)
            bar.setFormat("preparing…")
        self.output_panel.result.setText("")
        self._render_worker = RenderWorker(self.project, self.build, self)
        self._render_worker.progress.connect(self._render_progress)
        self._render_worker.done.connect(self._rendered)
        self._render_worker.failed.connect(self._render_failed)
        self._render_worker.cancelled.connect(self._render_cancelled)
        self._render_worker.start()
        self._set_exporting(True)          # after start(): the button now means Cancel

    def check_movie(self):
        """Measure the motion in an exported file: is every frame the same step?"""
        from ..verify import verify
        start = str(proj.output_dir(self.project)) if self.project.source or self.project.output_dir else ""
        path, _ = QFileDialog.getOpenFileName(self, "Rendered movie", start, "Movies (*.mov *.mp4 *.mxf);;All files (*)")
        if not path:
            return
        self.statusBar().showMessage(f"Measuring {Path(path).name}…")
        self.setCursor(Qt.WaitCursor)
        try:
            from PySide6.QtWidgets import QApplication
            QApplication.processEvents()
            text = verify(path).summary()
        except Exception as e:
            text = str(e)
        finally:
            self.unsetCursor()
            self.statusBar().clearMessage()
        box = QMessageBox(self)
        box.setWindowTitle("Motion check")
        box.setText(text.split("\n", 1)[0])
        box.setInformativeText(text.split("\n", 1)[1] if "\n" in text else "")
        box.exec()

    def _set_exporting(self, on: bool):
        self._export_cancel_pending=False
        self.output_panel.progress.setVisible(on)
        self.header_progress.setVisible(on)
        if on:
            self.export_btn.setText("Cancel export")
            self.export_btn.setToolTip("Stop the export and discard the partial file  (Ctrl+.)")
            self.export_btn.setEnabled(True)
        else:
            self.export_btn.setToolTip("Export the crawl in the selected format  (Ctrl+R)\nFormat and folder are on the Export tab.")
            self._sync_export_label()
            self.export_btn.setEnabled(self.build is not None)
        self._sync_export_actions(on)

    def cancel_export(self):
        if self._exporting():
            self._render_worker.cancel()
            self._export_cancel_pending=True
            self._sync_export_actions(True)
            self.export_btn.setText("Cancelling…")
            self.export_btn.setEnabled(False)
            self.statusBar().showMessage("Cancelling export…")

    def _finish_export(self):
        """The worker's signal arrives just before its thread ends; wait for
        that so the button goes back to Export rather than staying on Cancel."""
        if self._render_worker:
            self._render_worker.wait()
        self._set_exporting(False)

    def _render_cancelled(self):
        self._finish_export()
        self.output_panel.result.setText("Export cancelled. The partial file was removed.")
        self.statusBar().showMessage("Export cancelled",6000)

    def _render_progress(self, stage: str, i: int, n: int):
        label = f"encoding {i}/{n} frames" if stage == "encode" else \
            f"{'drawing' if stage == 'draw' else 'panels'} {i}/{n}"
        for bar in (self.output_panel.progress, self.header_progress):
            bar.setRange(0, n)
            bar.setValue(i)
            bar.setFormat(label)

    def _rendered(self, paths):
        self._finish_export()
        names = "<br>".join(Path(p).name for p in paths)
        self.output_panel.result.setText(f"Wrote to {Path(paths[0]).parent}:<br>{names}")
        self.statusBar().showMessage(f"Exported {Path(paths[0]).name} to {Path(paths[0]).parent}",8000)

    def _render_failed(self, msg: str):
        self._finish_export()
        first = msg.splitlines()[0]
        self.output_panel.result.setText(f"<span style='color:{theme.ERROR}'>{first}</span>")
        self.statusBar().showMessage(f"Export failed: {first}")

    def closeEvent(self, event):
        if getattr(self,"_revision_dialog",None) is not None:
            self._revision_dialog.raise_()
            event.ignore()
            return
        if self._exporting():
            if QMessageBox.question(self, "Export running", "An export is running. Cancel it and close?") \
                    != QMessageBox.Yes:
                event.ignore()
                return
            self._render_worker.cancel()
            self._render_worker.wait()
        if not self._save_pending_credits():
            event.ignore()
            return
        if self.preferences_dialog:
            self.preferences_dialog.shutdown()
        if self.assistant_dialog:
            self.assistant_dialog.shutdown()
        if self._update_check_worker:
            self._update_check_worker.requestInterruption()
            self._update_check_worker.wait()
        self._debounce.stop()
        self._watch_timer.stop()
        self.preview.play.setChecked(False)
        if self._worker:
            self._worker.wait()
        if self._fetch_worker:
            self._fetch_worker.wait()
        event.accept()

    def _save_pending_credits(self):
        if not self._unsaved:
            return True
        choice = QMessageBox.question(self, "Unsaved changes", "Save your changes to the project?",
                                      QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if choice == QMessageBox.Cancel:
            return False
        if choice == QMessageBox.Save:
            self.save_project()
            return not self._unsaved
        return True
