"""Review the client's changes before they go into the crawl."""
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import replace
from difflib import SequenceMatcher

from PySide6.QtCore import Qt, QEvent, QEventLoop, QPoint
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QSplitter, QWidget, QApplication)

from .. import changes as changes_mod
from . import theme

KIND_LABELS = {"move": "Move credit", "change": "Changed", "add": "Added", "remove": "Removed"}


def _lines(rows) -> str:
    return "\n".join(changes_mod.row_text(r) for r in rows)


def _heading(row):
    b, c, d = (list(row) + ["", "", ""])[:3]
    return bool(c.strip() and c.strip().isupper() and not b.strip() and not d.strip())


def _section(rows, start, count, headings):
    """Include the enclosing heading and section, or nearby rows without a heading."""
    start = min(max(start, 0), len(rows))
    end = min(len(rows), start + count)
    anchor = min(start, max(0, len(rows)-1))
    heading = next((i for i in range(anchor, -1, -1) if i in headings), None)
    left = heading if heading is not None else max(0, start-3)
    right = next((i for i in range(max(end, anchor+1), len(rows)) if i in headings), len(rows))
    if heading is None:
        right = min(right, max(end, start)+3)
    return left, right, changes_mod.row_text(rows[heading]) if heading is not None else "Nearby credits"


def _incoming_boundary(current, incoming, position):
    for tag, a, b, c, d in SequenceMatcher(None, current, incoming, autojunk=False).get_opcodes():
        if a <= position <= b:
            return c + position-a if tag == "equal" else c
    return len(incoming)


def revision_labels(changes,current,incoming,heading_rows=()):
    """Describe review decisions without changing which rows each decision applies."""
    old_positions,new_positions=defaultdict(list),defaultdict(list)
    for rows,positions in ((current or [],old_positions),(incoming or [],new_positions)):
        for i,row in enumerate(rows,1):
            if any(row):
                positions[tuple(row)].append(i)
    # A name can move between two separately reviewed cell replacements.
    # Link those decisions using exact, unique values within the same column.
    values_by_version=[]
    for rows in (current or [],incoming or []):
        positions=defaultdict(list)
        for i,row in enumerate(rows):
            for col,value in enumerate(row):
                if value:
                    positions[col,value].append(i)
        values_by_version.append(positions)
    old_cells,new_cells={},{}
    for number,ch in enumerate(changes,1):
        if ch.kind=="change" and len(ch.old)==len(ch.new)==1:
            for col,(a,b) in enumerate(zip(ch.old[0],ch.new[0])):
                if a!=b:
                    old_cells[ch.start,col]=number
                    new_cells[ch.sheet_row-1,col]=number
    incoming_text={changes_mod.row_text(r).casefold() for r in incoming or [] if any(r)}
    result=[]
    for change in changes:
        if change.cell_edits:
            source,dest=change.cell_edits
            col=change.column
            detail=change.describe()
            if dest.old[0][col]:
                detail+=f"\nPreviously at the destination: {dest.old[0][col]}"
            result.append(("Move cell",detail))
            continue
        if change.kind=="move":
            result.append(("Move credit",change.describe()))
            continue
        labels=[];details=[]
        if change.capitalization_only:
            labels.append("Capitalization")
        else:
            for values,other,own,first,side in (
                    (change.old,new_positions,old_positions,change.start+1,"incoming"),
                    (change.new,old_positions,new_positions,change.sheet_row,"current")):
                for offset,row in enumerate(values):
                    key=tuple(row)
                    if len(other.get(key,()))==len(own.get(key,()))==1 and other[key][0]!=first+offset:
                        labels.append("Credit moved")
                        details.append(f"{changes_mod.row_text(row)} · {side} row {other[key][0]}")
            for index,row in enumerate(change.old,change.start):
                if (incoming is not None and (_heading(row) or index in heading_rows)
                        and changes_mod.row_text(row).casefold() not in incoming_text
                        and not any(_heading(item) for item in change.new)):
                    labels.append("Section heading removed")
                    details.append(changes_mod.row_text(row))
            # Unequal diff hunks can contain both a spelling edit and a moved row.
            # Pair an old credit only with an unambiguous matching role in that hunk.
            for old in change.old:
                candidates=[r for r in change.new if old[0] and old[:2]==r[:2]]
                if len(change.old)==len(change.new)==1:
                    new=change.new[0]
                elif len(candidates)==1 and sum(r[:2]==old[:2] for r in change.old)==1:
                    new=candidates[0]
                else:
                    continue
                moved_columns=set()
                if len(change.old)==len(change.new)==1:
                    for col,(a,b) in enumerate(zip(old,new)):
                        if a==b:
                            continue
                        for value in (a,b):
                            previous,revised=(version.get((col,value),[]) for version in values_by_version)
                            if len(previous)!=1 or len(revised)!=1 or previous==revised:
                                continue
                            source=old_cells.get((previous[0],col))
                            destination=new_cells.get((revised[0],col))
                            if not (source and destination) or source==destination:
                                continue
                            letter="BCD"[col]
                            labels.append("Clear cell" if not b else "Replace cell" if a else "Fill cell")
                            details.append(f"{value}: {letter}{previous[0]+1} → {letter}{revised[0]+1} (changes {source} and {destination}).")
                            moved_columns.add(col)
                before=[s for cell in old for s in cell.splitlines() if s]
                after=[s for cell in new for s in cell.splitlines() if s]
                if before!=after and Counter(before)==Counter(after):
                    labels.append("Names reordered")
                else:
                    for col,(a,b) in enumerate(zip(old,new)):
                        if col not in moved_columns and a!=b and a and b:
                            if a.casefold()==b.casefold():
                                labels.append("Capitalization")
                            elif not _heading(old) and SequenceMatcher(None,a.casefold(),b.casefold()).ratio()>=0.66:
                                labels.append("Possible spelling edit")
                            else:
                                continue
                            details.append(f"{a} → {b}")
        result.append((" · ".join(dict.fromkeys(labels)) or KIND_LABELS[change.kind],
                       "\n".join(dict.fromkeys(details))))
    return result


class ChangeDialog(QDialog):
    """A checklist of changes. `accepted_changes()` after exec() gives the ticked ones."""

    def __init__(self, changes, sheet_name: str, parent=None, current_rows=None, incoming_rows=None, authoritative=False):
        super().__init__(parent)
        self.changes = list(changes)
        self.single_review = False
        self.rejected_rows = set()
        self.selected_rows = set()
        self._source_rows = incoming_rows
        self._preview_worker = None
        self._preview_pending = False
        self._preview_build = None
        self._displayed_decisions = frozenset()
        self._displayed_edits = []
        self._building_decisions = frozenset()
        self._closing = False
        self.review_preview = None
        self.current_rows = [tuple(r) for r in current_rows] if current_rows is not None else None
        self.incoming_rows = [tuple(r) for r in incoming_rows] if incoming_rows is not None else None
        editor=getattr(parent,'sheet_editor',None)
        headings={row for row,kind in editor.table.row_kinds.items() if kind=='Heading'} if editor else set()
        self.current_headings=headings if editor else {i for i,r in enumerate(self.current_rows or []) if _heading(r)}
        marked={self.current_rows[i] for i in self.current_headings if self.current_rows and i<len(self.current_rows)}
        self.incoming_headings={i for i,r in enumerate(self.incoming_rows or []) if _heading(r) or r in marked}
        self.labels=revision_labels(self.changes,self.current_rows,self.incoming_rows,headings)
        self.setWindowTitle("Update from revised sheet")
        self.resize(1200, 780)

        title = QLabel(f"{sheet_name}: {changes_mod.summary(self.changes)}")
        title.setObjectName("emptyTitle")
        hint = QLabel("Choose which changes to bring in. Checked = use the incoming spreadsheet; unchecked = keep your current credits. "
                      "Select a change to compare it within its surrounding section below.\n"
                      "Changes that also replace an edit made here start unchecked. Layout, logos, look and timing are kept.")
        if authoritative:
            hint.setText("The Google Sheet is the master for credit text. All differences—including earlier skipped changes—start selected. "
                         "Capitalization-only changes are labelled separately. Uncheck an item only if you want to keep that difference for now.\n"
                         "Layout, artwork assignments, Look and timing settings are retained where their source rows remain.")
        hint.setProperty("role", "caption")
        hint.setWordWrap(True)

        self.table = QTableWidget(len(self.changes), 4)
        self.table.setHorizontalHeaderLabels(["Use incoming", "Location", "Current credits", "From revised sheet"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        for i, change in enumerate(self.changes):
            if change.conflict:
                change.accepted = False
            kind = QTableWidgetItem(self.labels[i][0] + ("  · review your edit" if change.conflict else ""))
            kind.setToolTip(self.labels[i][1])
            kind.setFlags(kind.flags() | Qt.ItemIsUserCheckable)
            kind.setCheckState(Qt.Checked if change.accepted else Qt.Unchecked)
            if change.conflict:
                kind.setForeground(QColor(theme.WARNING))
                kind.setToolTip("These rows were also edited in the app. Applying replaces that edit "
                                "with the client's version; untick to keep yours.")
            where = str(change.start + 1) if change.end - change.start <= 1 else f"{change.start + 1}–{change.end}"
            if change.kind=="move":
                where=f"Row {change.start+1} → incoming row {change.sheet_row}"
            row_item = QTableWidgetItem(where if change.kind != "add" else (f"after row {change.start}" if change.start else "at beginning"))
            old = QTableWidgetItem(_lines(change.old) if change.old else "—")
            new = QTableWidgetItem(_lines(change.new) if change.new else "—")
            if change.kind=="change" and len(change.old)==len(change.new)==1:
                cols=[c for c in range(3) if change.old[0][c]!=change.new[0][c]]
                if len(cols)==1:
                    col=cols[0]
                    row_item.setText(f"{'BCD'[col]}{change.start+1}")
                    old.setText(change.old[0][col] or "—")
                    new.setText(change.new[0][col] or "—")
            if change.cell_edits:
                letter="BCD"[change.column]
                row_item.setText(f"{letter}{change.start+1} → {letter}{change.sheet_row}")
                value=change.old[0][change.column]
                old.setText(f"{letter}{change.start+1} · {value}")
                new.setText(f"{letter}{change.sheet_row} · {value}")
            if change.kind == "remove":
                old.setForeground(QColor(theme.ERROR))
            if change.kind == "add":
                new.setForeground(QColor(theme.ACCENT))
            for col, item in enumerate((kind, row_item, old, new)):
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignTop)
                self.table.setItem(i, col, item)
        self.table.resizeRowsToContents()
        self.table.itemChanged.connect(self._sync)
        self.table.currentCellChanged.connect(lambda *_: self._show_detail())

        self.detail_title = QLabel()
        self.detail_title.setWordWrap(True)
        self.detail_note = QLabel()
        self.detail_note.setTextFormat(Qt.PlainText)
        self.detail_note.setWordWrap(True)
        self.detail_note.setProperty("role", "caption")
        detail_panels = QSplitter(Qt.Horizontal)
        self.current_cells, self.incoming_cells = QTableWidget(), QTableWidget()
        for title_text, table in (("Current credits in this project", self.current_cells),
                                  ("Incoming spreadsheet: " + sheet_name, self.incoming_cells)):
            panel = QWidget()
            panel_layout = QVBoxLayout(panel)
            panel_layout.setContentsMargins(0,0,0,0)
            label = QLabel(title_text); label.setWordWrap(True)
            panel_layout.addWidget(label)
            table.setColumnCount(3)
            table.setHorizontalHeaderLabels(["Role / list / logo", "Header / song", "Names"])
            table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            table.setWordWrap(True)
            panel_layout.addWidget(table)
            detail_panels.addWidget(panel)
        self.current_cells.verticalScrollBar().valueChanged.connect(self.incoming_cells.verticalScrollBar().setValue)
        self.incoming_cells.verticalScrollBar().valueChanged.connect(self.current_cells.verticalScrollBar().setValue)
        self.previous_button = QPushButton("Previous change")
        self.next_button = QPushButton("Next change")
        self.previous_button.clicked.connect(lambda: self._step(-1))
        self.next_button.clicked.connect(lambda: self._step(1))
        self.choice_button = QPushButton()
        self.choice_button.clicked.connect(self._toggle_current)
        navigation = QHBoxLayout()
        navigation.addWidget(self.previous_button)
        navigation.addWidget(self.next_button)
        navigation.addStretch(1)
        navigation.addWidget(self.choice_button)
        self.apply_one=QPushButton("Apply change")
        self.apply_one.setToolTip("Apply this change and advance to the next pending item. Finish review saves the applied changes together.")
        self.apply_one.clicked.connect(self._apply_one)
        self.apply_one.setVisible(parent is not None and hasattr(parent,"project") and incoming_rows is not None)
        self.reject_one=QPushButton("Reject change")
        self.reject_one.setVisible(parent is not None and hasattr(parent,"project") and incoming_rows is not None)
        self.reject_one.clicked.connect(self._reject_one)
        navigation.addWidget(self.reject_one)
        navigation.addWidget(self.apply_one)
        self.decision_summary = QLabel()
        self.decision_summary.setWordWrap(True)

        all_button = QPushButton("Select all")
        none_button = QPushButton("Select none")
        copy_button = QPushButton("Copy change list")
        copy_button.setToolTip("Copy a plain-text list of these changes, e.g. to confirm them with the client.")
        all_button.clicked.connect(lambda: self._set_all(True))
        none_button.clicked.connect(lambda: self._set_all(False))
        copy_button.clicked.connect(self._copy)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.apply_button = QPushButton()
        self.apply_button.setProperty("primary", True)
        self.apply_button.setDefault(True)
        self.apply_button.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        for button in (all_button, none_button, copy_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(self.apply_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addWidget(self.table, 2)
        layout.addWidget(self.detail_title)
        layout.addWidget(self.detail_note)
        layout.addWidget(detail_panels,3)
        self.bulk_controls=(all_button,none_button,self.choice_button)
        self.hint=hint
        layout.addLayout(navigation)
        layout.addWidget(self.decision_summary)
        layout.addLayout(buttons)
        self._sheet_name = sheet_name
        self._sync()
        if self.changes:
            self.table.setCurrentCell(0,0)

    def _sync(self, item=None):
        if item is not None and item.column()==0:
            if item.checkState()==Qt.Checked:
                self.rejected_rows.discard(item.row())
                self.selected_rows.add(item.row())
            else:
                self.rejected_rows.add(item.row())
                self.selected_rows.discard(item.row())
        self.table.blockSignals(True)
        for i, change in enumerate(self.changes):
            change.accepted = self.table.item(i, 0).checkState() == Qt.Checked
            state=""
            if i in self.rejected_rows:
                state="Rejected"
            elif self.single_review:
                state="Applied" if change.accepted else "Pending"
            elif i in self.selected_rows:
                state="Selected"
            label=self.labels[i][0]+("  · review your edit" if change.conflict else "")
            self.table.item(i,0).setText(f"{state} · {label}" if state else label)
            color=QColor(theme.ERROR if state=="Rejected" else "#39875c")
            color.setAlpha(66 if state in ("Selected","Applied","Rejected") else 0)
            for col in range(self.table.columnCount()):
                self.table.item(i,col).setBackground(color)
        self.table.blockSignals(False)
        n = sum(c.accepted for c in self.changes)
        self.apply_button.setText(f"Apply {n} change{'s' if n != 1 else ''}")
        if not n:
            self.apply_button.setText("Finish review — keep current credits")
        self.decision_summary.setText(
            f"{n} selected · {len(self.changes)-n} skipped. Finishing makes this spreadsheet the reference for future comparisons, "
            "including skipped changes. Cancel leaves the reference unchanged.")
        if self.single_review:
            self.apply_button.setText(f"Finish review · {n} applied")
            self.decision_summary.setText(f"{n} applied · {len(self.rejected_rows)} rejected · {len(self.changes)-n-len(self.rejected_rows)} pending. Finish keeps the applied changes.")
            self._request_preview()
        self._show_detail()
        # Applying nothing still records that this revision was reviewed.
        self.apply_button.setToolTip("" if n else "Nothing ticked: the crawl stays as it is, and these "
                                                  "differences won't be offered again.")

    def _attach_viewer(self):
        if self.review_preview is not None:
            return
        from .widgets import PreviewPanel
        window=self.parent()
        window._restore_panel_layout()
        stack=window.preview_stack
        self._previous_view=stack.currentWidget()
        window.preview.play.setChecked(False)
        self.review_preview=PreviewPanel(stack)
        self.review_preview.still_button.clicked.connect(lambda: window.export_still(self._preview_build,self.review_preview))
        self.review_preview.heading.setText("Revision preview")
        self.review_preview.expand_button.hide()
        for original,review in zip(window.preview.guide_actions,self.review_preview.guide_actions):
            review.setChecked(original.isChecked())
        stack.addWidget(self.review_preview)
        stack.setCurrentWidget(self.review_preview)

    def exec(self):
        window=self.parent()
        if not hasattr(window,"preview_stack"):
            return super().exec()
        self._attach_viewer()
        self._request_preview()
        window._revision_dialog=self
        loop=QEventLoop(self)
        self.finished.connect(loop.quit)
        app=QApplication.instance()
        app.installEventFilter(self)
        try:
            self.show()
            screen=window.screen().availableGeometry()
            left=window.mapToGlobal(QPoint(0,0))
            viewer=window.preview_stack.mapToGlobal(QPoint(0,0))
            self.resize(min(screen.width(),max(620,viewer.x()-left.x()-12)),min(760,screen.height()-60))
            self.move(max(screen.left(),min(left.x(),screen.right()-self.width()+1)),
                      max(screen.top(),min(left.y(),screen.bottom()-self.height()-40)))
            self.raise_()
            loop.exec()
        finally:
            app.removeEventFilter(self)
            window._revision_dialog=None
        return self.result()

    def eventFilter(self,obj,event):
        # Keep the reviewed sheet stable while allowing the main viewer's transport.
        if event.type() in (QEvent.MouseButtonPress,QEvent.MouseButtonRelease,QEvent.MouseButtonDblClick,
                            QEvent.KeyPress,QEvent.KeyRelease,QEvent.Shortcut,QEvent.Drop,QEvent.Wheel,
                            QEvent.TouchBegin,QEvent.ContextMenu):
            node=obj
            while node is not None:
                if node is self or node is self.review_preview:
                    break
                if node is self.parent():
                    return True
                node=node.parent()
        return super().eventFilter(obj,event)

    def _start_single_review(self):
        if self.single_review:
            return
        self.single_review=True
        self._attach_viewer()
        self.hint.setText("Apply or reject each change to advance. Click a reviewed item to reconsider it. Finish review saves the applied changes.")
        for button in self.bulk_controls:
            button.hide()
        self.table.horizontalHeaderItem(0).setText("Decision")
        self.table.blockSignals(True)
        for i in range(len(self.changes)):
            self.table.item(i,0).setCheckState(Qt.Unchecked)
        self.table.blockSignals(False)
        self.apply_one.setDefault(True)

    def _apply_one(self):
        row=self.table.currentRow()
        if row<0:
            return
        self._start_single_review()
        self.table.item(row,0).setCheckState(Qt.Checked)
        self._advance_pending(row)

    def _reject_one(self):
        row=self.table.currentRow()
        if row<0:
            return
        self._start_single_review()
        item=self.table.item(row,0)
        if item.checkState()==Qt.Checked:
            item.setCheckState(Qt.Unchecked)
        else:
            self.rejected_rows.add(row)
            self._sync()
        self._advance_pending(row)

    def _advance_pending(self,row):
        for offset in range(1,len(self.changes)):
            next_row=(row+offset) % len(self.changes)
            if not self.changes[next_row].accepted and next_row not in self.rejected_rows:
                self.table.setCurrentCell(next_row,0)
                return
        self.apply_button.setFocus()
        self.apply_button.setDefault(True)

    def _request_preview(self):
        from .. import project as proj
        from .worker import RebuildWorker
        decisions=frozenset(i for i,ch in enumerate(self.changes) if self.single_review and ch.accepted)
        if self._preview_worker is not None:
            self._preview_pending=decisions!=self._building_decisions
            return
        if self._preview_build is not None and decisions==self._displayed_decisions:
            self.review_preview.still_button.setEnabled(True)
            self.review_preview.view.set_busy(False)
            return
        self._building_decisions=decisions
        self.review_preview.still_button.setEnabled(False)
        self.review_preview.play.setChecked(False)
        self.review_preview.view.set_busy(True)
        project=deepcopy(self.parent().project)
        rows=self.current_rows
        if self.single_review:
            rows,_=changes_mod.merge_project_rows(project,rows,self._source_rows,self.accepted_changes())
        project.rows=rows
        crawl=proj.crawl_from_rows(project,rows)
        if not crawl.groups:
            self._preview_build=None
            self.review_preview.view.review_boxes=[]
            self.review_preview.clear()
            self.review_preview.view.set_busy(False)
            return
        worker=RebuildWorker(project,crawl,self)
        self._preview_worker=worker
        worker.done.connect(self._preview_ready)
        worker.failed.connect(self._preview_failed)
        worker.finished.connect(self._preview_finished)
        worker.start()

    def _preview_ready(self,build,image):
        if self._closing or (self._preview_pending and self._preview_build is not None):
            return
        from ..timing import frames_to_tc
        project=self.parent().project
        look,t,solution=project.look,project.timing,build.solution
        self.review_preview.load(image,image.width/look.width,look.width,look.height,solution.speed,
                                 t.head_hold,solution.total_frames,t.fps,build.layout.panels,lambda f:frames_to_tc(f,t.fps))
        self.review_preview.view.set_busy(False)
        from ..layout_checks import regions
        self._review_regions=regions(build.layout,look)
        self.review_preview.view.centre_x=look.center_x
        self.review_preview.slider.set_markers(self.parent()._section_markers(build))
        self._preview_build=build
        self._displayed_decisions=self._building_decisions
        self._displayed_edits=changes_mod.row_edits(
            [replace(self.changes[i],accepted=True) for i in sorted(self._displayed_decisions)])
        self.review_preview.view.set_busy(self._preview_pending)
        self.review_preview.still_button.setEnabled(not self._preview_pending)
        self._seek_review_row()

    def _preview_failed(self,message):
        if not self._closing and not self._preview_pending:
            self._preview_build=None
            self.review_preview.view.review_boxes=[]
            self.review_preview.clear()
            self.review_preview.view.set_busy(False)
            self.decision_summary.setText(message.splitlines()[0])

    def _preview_finished(self):
        self._preview_worker.deleteLater()
        self._preview_worker=None
        if self._preview_pending and not self._closing:
            self._preview_pending=False
            self._request_preview()

    def _seek_review_row(self):
        index=self.table.currentRow()
        if self._preview_build is None or index<0:
            return
        change=self.changes[index]
        target=change.start
        offset=0
        # While the next strip renders, navigate the strip actually on screen.
        rendered=index in self._displayed_decisions
        for edit in self._displayed_edits:
            if rendered and change.new and edit.new and edit.sheet_row==change.sheet_row:
                target=edit.start+offset
                break
            shift=len(edit.new)-len(edit.old)
            if edit.end<=change.start:
                target+=shift
            offset+=shift
        build=self._preview_build
        positions=build.layout.row_positions
        if positions:
            row=min(positions,key=lambda r:abs(r-(target+1)))
            columns=set()
            if change.cell_edits:
                columns.add(change.column)
            elif change.kind=="change" and len(change.old)==len(change.new)==1:
                columns={i for i,(old,new) in enumerate(zip(change.old[0],change.new[0])) if old!=new}
            absent=(change.kind=="add" and not rendered) or (change.kind=="remove" and rendered)
            span=max(1,len(change.new if rendered else change.old))
            boxes=[r.box for r in self._review_regions
                   if not absent and target+1<=r.row<=target+span and (not columns or r.column in columns)]
            self.review_preview.view.review_boxes=boxes
            location=self.table.item(index,1).text()
            caption=f"Revision preview  |  {location}"
            if absent:
                caption+="  |  Insertion point" if change.kind=="add" else "  |  Credit removed"
            elif not boxes:
                caption+="  |  No visible credit at this location"
            self.review_preview.heading.setText(caption)
            self.review_preview.view.update()
            self.review_preview.play.setChecked(False)
            self.review_preview.slider.setValue(self.parent()._row_frame(build,(boxes[0][1]+boxes[0][3])/2 if boxes else positions[row]))

    def done(self,result):
        self._closing=True
        if self._preview_worker is not None:
            self._preview_worker.wait()
        if self.review_preview is not None:
            self.review_preview.play.setChecked(False)
            stack=self.parent().preview_stack
            stack.setCurrentWidget(self._previous_view)
            stack.removeWidget(self.review_preview)
            self.review_preview.deleteLater()
            self.review_preview=None
        super().done(result)

    def _step(self, direction):
        if self.changes:
            self.table.setCurrentCell((self.table.currentRow()+direction) % len(self.changes),0)

    def _toggle_current(self):
        row = self.table.currentRow()
        if row >= 0:
            item = self.table.item(row,0)
            item.setCheckState(Qt.Unchecked if item.checkState()==Qt.Checked else Qt.Checked)

    def _show_detail(self):
        row = self.table.currentRow()
        if not 0 <= row < len(self.changes):
            return
        change = self.changes[row]
        if self.single_review:
            self.apply_one.setText("Applied" if change.accepted else "Apply change")
            self.apply_one.setEnabled(not change.accepted)
            self.reject_one.setEnabled(row not in self.rejected_rows)
        self._seek_review_row()
        outcome = ({"cell_move":"Move the selected cell", "move":"Move to incoming position", "add":"Add these rows", "remove":"Remove these rows", "change":"Replace with incoming cells"}[change.kind]
                   if change.accepted else ("Pending" if self.single_review and row not in self.rejected_rows else "Keep current credits; skip this change"))
        self.detail_title.setText(f"Change {row+1} of {len(self.changes)} · {self.labels[row][0]} · {outcome}")
        self.choice_button.setText("Keep current instead" if change.accepted else "Use incoming change")
        self.detail_note.setText(("Both versions changed these rows. Using incoming will replace your local edit. " if change.conflict else "") +
                                "Highlighted cells differ. Row numbers refer to each version separately; — means no row or an empty cell.")
        if self.labels[row][1]:
            lines=self.labels[row][1].splitlines()
            self.detail_note.setText(self.detail_note.text()+"\n"+"\n".join(lines[:3])+
                                    (f"\n{len(lines)-3} more details in the change tooltip." if len(lines)>3 else ""))
        if self.current_rows is not None and self.incoming_rows is not None:
            self._show_context(change)
            return
        count = max(len(change.old),len(change.new))
        for table, values, start, other in ((self.current_cells,change.old,change.start+1,change.new),
                                           (self.incoming_cells,change.new,change.sheet_row,change.old)):
            table.setRowCount(count)
            for r in range(count):
                present = r < len(values)
                table.setVerticalHeaderItem(r,QTableWidgetItem(str(start+r) if present else "—"))
                for c in range(3):
                    value = values[r][c] if present else ""
                    item = QTableWidgetItem(value or "—")
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignTop)
                    differs = not present or r >= len(other) or value != other[r][c]
                    if differs:
                        color = QColor(theme.WARNING if change.conflict else theme.ACCENT)
                        color.setAlpha(45)
                        item.setBackground(color)
                        item.setToolTip("Different between versions" if present else "No row in this version")
                    table.setItem(r,c,item)
            table.resizeRowsToContents()
        for r in range(count):
            height = max(self.current_cells.rowHeight(r),self.incoming_cells.rowHeight(r))
            self.current_cells.setRowHeight(r,height)
            self.incoming_cells.setRowHeight(r,height)

    def _show_context(self, change):
        current, incoming = self.current_rows, self.incoming_rows
        new_start = change.sheet_row-1 if change.sheet_row else _incoming_boundary(current, incoming, change.start)
        a, b, current_label = _section(current, change.start, len(change.old), self.current_headings)
        c, d, incoming_label = _section(incoming, new_start, len(change.new), self.incoming_headings)
        self.detail_title.setText(self.detail_title.text() + "\n" + current_label +
                                  (" → " + incoming_label if current_label != incoming_label else ""))
        self.detail_note.setText(self.detail_note.text() + " Unhighlighted rows show the surrounding section.")
        pairs = []
        for tag, i, j, k, l in SequenceMatcher(None, current[a:b], incoming[c:d], autojunk=False).get_opcodes():
            for offset in range(max(j-i, l-k)):
                pairs.append((a+i+offset if offset < j-i else None,
                              c+k+offset if offset < l-k else None))
        focus = []
        for table in (self.current_cells, self.incoming_cells):
            table.setRowCount(len(pairs))
        for row, (old_index, new_index) in enumerate(pairs):
            selected = ((old_index is not None and change.start <= old_index < change.end) or
                        (new_index is not None and new_start <= new_index < new_start+len(change.new)))
            if selected:
                focus.append(row)
            for table, rows, index, other_rows, other_index in (
                    (self.current_cells, current, old_index, incoming, new_index),
                    (self.incoming_cells, incoming, new_index, current, old_index)):
                table.setVerticalHeaderItem(row, QTableWidgetItem(str(index+1) if index is not None else "—"))
                for column in range(3):
                    value = rows[index][column] if index is not None else ""
                    item = QTableWidgetItem(value or "—")
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignTop)
                    if index in (self.current_headings if table is self.current_cells else self.incoming_headings):
                        font = item.font(); font.setBold(True); item.setFont(font)
                    differs = index is None or other_index is None or value != other_rows[other_index][column]
                    if selected and differs:
                        color = QColor(theme.WARNING if change.conflict else theme.ACCENT)
                        color.setAlpha(45); item.setBackground(color)
                        item.setToolTip("Selected change" if index is not None else "No row in this version")
                    table.setItem(row, column, item)
        for table in (self.current_cells, self.incoming_cells):
            table.resizeRowsToContents()
        for row in range(len(pairs)):
            height = max(self.current_cells.rowHeight(row), self.incoming_cells.rowHeight(row))
            self.current_cells.setRowHeight(row, height); self.incoming_cells.setRowHeight(row, height)
        if focus:
            for table in (self.current_cells, self.incoming_cells):
                table.scrollToItem(table.item(focus[0], 0), QAbstractItemView.PositionAtCenter)

    def _set_all(self, on: bool):
        indices=set(range(len(self.changes)))
        self.selected_rows=indices if on else set()
        self.rejected_rows=set() if on else indices
        self.table.blockSignals(True)
        for i in range(self.table.rowCount()):
            self.table.item(i, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.table.blockSignals(False)
        self._sync()

    def _copy(self):
        QGuiApplication.clipboard().setText(changes_mod.report(self.changes, f"Credit changes — {self._sheet_name}"))

    def accepted_changes(self):
        return [c for c in self.changes if c.accepted]
