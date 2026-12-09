"""Dedicated logo layout surface, linked to logo sections in the credits sheet."""
from dataclasses import replace
from collections import Counter

from PySide6.QtCore import Qt, Signal, QItemSelectionModel,QSize
from PySide6.QtGui import QIcon,QPixmap,QPainter,QPen,QColor
from .logo_canvas import LogoCanvas
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
                              QPushButton, QComboBox, QListWidget,QListWidgetItem,QLineEdit, QFileDialog, QMessageBox, QAbstractItemView,QToolButton,QInputDialog,QStyle,QMenu,QWidgetAction)
from .. import ingest
from .widgets import LogoBar, _spin


def alignment_icon(mode):
    image=QPixmap(28,28);image.fill(Qt.transparent)
    painter=QPainter(image);painter.setPen(QPen(QColor('#a9b5c7'),1.5))
    horizontal=mode in ('left','center_x','right','distribute_x')
    distribute=mode.startswith('distribute')
    if not distribute:
        edge=5 if mode in ('left','top') else 23 if mode in ('right','bottom') else 14
        if horizontal:painter.drawLine(edge,3,edge,25)
        else:painter.drawLine(3,edge,25,edge)
    painter.setBrush(QColor('#dce4ef'));painter.setPen(Qt.NoPen)
    for i,length in enumerate((11,17,8)):
        if distribute:
            if horizontal:painter.drawRect(3+i*9,14-length//2,4,length)
            else:painter.drawRect(14-length//2,3+i*9,length,4)
        else:
            at=edge if mode in ('left','top') else edge-length if mode in ('right','bottom') else edge-length//2
            if horizontal:painter.drawRect(at,5+i*7,length,4)
            else:painter.drawRect(5+i*7,at,4,length)
    painter.end();return QIcon(image)


class LogoOrderList(QListWidget):
    order_dropped = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setDragDropOverwriteMode(False)
        self.setDropIndicatorShown(True)

    def dropEvent(self, event):
        before = [self.item(i).text() for i in range(self.count())]
        super().dropEvent(event)
        after = [self.item(i).text() for i in range(self.count())]
        if before != after:
            self.order_dropped.emit()


class LogoWorkspace(QWidget):
    changed = Signal()
    setting_changed = Signal(str, dict)
    auto_requested = Signal(str)
    moved = Signal(str, int, int)
    show_row = Signal(int)
    batch_settings = Signal(dict)
    preview_requested = Signal(int,str)
    view_changed = Signal()

    def __init__(self, project, sheet_editor, parent=None):
        super().__init__(parent)
        self.project, self.editor = project, sheet_editor
        self.sections = []
        self.build = None
        self._bounds = None
        self._bounds_section = None
        self._layer_cache = {}
        self.block_list=QListWidget()
        self.block_list.setAccessibleName('Logo blocks')
        self.block_list.setIconSize(QSize(40,40))
        self.block_list.setMinimumHeight(110);self.block_list.setMaximumHeight(230)
        self.block_count=QLabel('0');self.block_count.setProperty('role','chip')
        self.block_search=QLineEdit();self.block_search.setPlaceholderText('Find a logo block…')
        self.block_search.setClearButtonEnabled(True);self.block_search.hide()
        self.block_search.textChanged.connect(self._filter_blocks)
        self.block_toggle=QToolButton()
        self.block_toggle.setCheckable(True)
        self.block_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.block_toggle.setArrowType(Qt.RightArrow)
        self.block_toggle.setText('Choose logo block')
        self.block_toggle.setAccessibleName('Choose logo block')
        self.block_chooser=QWidget()
        chooser_layout=QVBoxLayout(self.block_chooser);chooser_layout.setContentsMargins(0,0,0,0)
        chooser_layout.addWidget(self.block_search);chooser_layout.addWidget(self.block_list)
        self.block_chooser.hide()
        self.block_toggle.toggled.connect(self._toggle_block_chooser)
        self.block_list.itemClicked.connect(lambda *_:self.block_toggle.setChecked(False))
        self.block_list.itemActivated.connect(lambda *_:self.block_toggle.setChecked(False))
        self.preview_mode=QComboBox()
        self.preview_mode.addItem('See in crawl','crawl')
        self.preview_mode.addItem('Arrange logos','arrange')
        self.preview_mode.setToolTip('See surrounding credits, or use the focused logo arrangement canvas.')
        self.artwork = LogoOrderList()
        self.artwork.setToolTip("Select artwork to adjust it. Ctrl / Cmd-click to select several. Drag logos up or down to change their credit order.")
        self.artwork.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.columns = _spin(1, 6, '')
        self.columns.setValue(3)
        self.gap = _spin(0, 1000, ' px')
        self.gap.setValue(120)
        grid=QWidget();grid_form=QFormLayout(grid)
        grid_form.addRow('Logos per row',self.columns)
        self.row_counts = QLineEdit()
        self.row_counts.setPlaceholderText('Automatic, or e.g. 4, 3, 3, 2')
        self.row_counts.setToolTip('Optional logo count for each row, in artwork order. Each row spans the same width. Remaining logos use Logos per row. Clear to return to a regular grid.')
        grid_form.addRow('Custom rows', self.row_counts)
        grid_form.addRow('Space between columns',self.gap)
        apply = QPushButton('Apply layout')
        library = QPushButton('Logo library…')
        library.setToolTip('Choose saved or common artwork to add to the current logo block')
        library.clicked.connect(self.open_library)
        add = QPushButton('Add logo…')
        self.add_button=add
        add.clicked.connect(self.add_artwork)
        replace_button = QPushButton('Replace selected logo…')
        self.replace_button = replace_button
        self.crop_button = QPushButton('Crop logo…')
        self.crop_button.setEnabled(False)
        self.crop_button.clicked.connect(self.crop_artwork)
        self.remove_button = QPushButton('Remove logo')
        self.remove_button.clicked.connect(self.remove_artwork)
        self.replace_button.setEnabled(False)
        self.remove_button.setEnabled(False)
        replace_button.clicked.connect(self.replace_artwork)
        show = QPushButton('Show locations')
        show.setToolTip('Show this logo section in the Credits spreadsheet')
        show.clicked.connect(lambda: self.current() and self.show_row.emit(self.current()['start'] + 1))
        buttons = QHBoxLayout()
        self.move_buttons = {}
        for label, direction in [('Move earlier', -1), ('Move later', 1)]:
            button = QToolButton()
            button.setIcon(self.style().standardIcon(QStyle.SP_ArrowUp if direction==-1 else QStyle.SP_ArrowDown))
            button.setAccessibleName(label)
            button.setToolTip(label+' in the credit order')
            button.clicked.connect(lambda checked=False, d=direction: self.reorder(d))
            button.setEnabled(False)
            self.move_buttons[direction] = button
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        blocks_header=QHBoxLayout();blocks_header.addWidget(self.block_toggle,1)
        blocks_header.addWidget(self.block_count)
        layout.addLayout(blocks_header);layout.addWidget(self.block_chooser)
        actions=QHBoxLayout();actions.addWidget(add);actions.addWidget(library)
        layout.addLayout(actions)
        grid_form.addRow(apply)
        layout.addWidget(QLabel('Artwork in selected block'))
        layout.addWidget(self.artwork, 1)
        layout.addLayout(buttons)
        selected_actions=QHBoxLayout();selected_actions.addWidget(replace_button);selected_actions.addWidget(self.remove_button);selected_actions.addWidget(self.crop_button)
        layout.addLayout(selected_actions)
        layout.addWidget(show)
        self.canvas = QWidget()
        canvas_layout = QVBoxLayout(self.canvas)
        self.view = LogoCanvas()
        self.inspector = LogoBar()
        self.inspector.show()
        self.view.setToolTip('Select logos in the list, or Shift-click artwork. Click to select, then drag the selected logo to reposition; Alt / Option bypasses snapping. Use the top controls for size, position and tone.')
        self.alignment_buttons={}
        self.viewer_toolbar=QWidget()
        tools=QHBoxLayout(self.viewer_toolbar)
        tools.setContentsMargins(10,4,10,4)
        tools.addWidget(QLabel('View'))
        tools.addWidget(self.preview_mode)
        self.layout_menu=QMenu(self)
        self.single_row_action=self.layout_menu.addAction('Single row',lambda:self._preset_grid(False))
        self.single_row_action.setToolTip('Place up to six logos in one row. For larger blocks, use a custom grid.')
        self.layout_menu.addAction('Stacked',lambda:self._preset_grid(True))
        self.layout_menu.addSeparator()
        self.match_width_action=self.layout_menu.addAction('Match selected widths',lambda:self.match_size('w'))
        self.match_height_action=self.layout_menu.addAction('Match selected heights',lambda:self.match_size('h'))
        self.layout_menu.addSeparator()
        advanced=QWidgetAction(self.layout_menu);advanced.setDefaultWidget(grid)
        self.layout_menu.addAction(advanced)
        self.layout_button=QToolButton()
        self.layout_button.setText('Layout')
        self.layout_button.setAccessibleName('Logo block layout')
        self.layout_button.setToolTip('Arrange this logo block in a single row, stack, or custom grid. Pair tools set the exact gap for two selected logos.')
        self.layout_button.setMenu(self.layout_menu)
        self.layout_button.setPopupMode(QToolButton.InstantPopup)
        tools.addWidget(self.layout_button)
        self.grid_button = QToolButton()
        self.grid_button.setText('Grid')
        self.grid_button.setToolTip('Positioning grid for Arrange logos. Guides do not appear in exports.')
        self.grid_button.setPopupMode(QToolButton.InstantPopup)
        grid_menu = QMenu(self.grid_button)
        self.grid_action = grid_menu.addAction('Show grid')
        self.grid_action.setCheckable(True)
        self.grid_action.toggled.connect(self._toggle_grid)
        grid_menu.addAction('Grid spacing…', self._set_grid_spacing)
        self.snap_action=grid_menu.addAction('Snap to grid')
        self.snap_action.setCheckable(True)
        self.snap_action.toggled.connect(lambda value:setattr(self.view,'snap_grid',value))
        grid_menu.addAction('Edit positioning guides…',self._edit_guides)
        grid_menu.addAction('Clear positioning guides',self._clear_guides)
        self.grid_button.setMenu(grid_menu)
        tools.addWidget(self.grid_button)
        self.grid_button.setEnabled(False)
        self.preview_mode.currentIndexChanged.connect(lambda *_: self.grid_button.setEnabled(self.preview_mode.currentData() == 'arrange'))

        apply.clicked.connect(lambda:(self.apply_grid(),self.layout_menu.close()))
        for title,entries in [('Align',[('Align left edges','left'),('Align horizontal centers','center_x'),
              ('Align right edges','right'),('Align top edges','top'),('Align vertical centers','center_y'),('Align bottom edges','bottom')]),
              ('Distribute',[('Space evenly left to right','distribute_x'),('Space evenly top to bottom','distribute_y')])]:
            group=QVBoxLayout();group.addWidget(QLabel(title));icons=QHBoxLayout();icons.setSpacing(2)
            for label,key in entries:
                button=QToolButton();button.setIcon(alignment_icon(key));button.setIconSize(QSize(24,24))
                button.setAccessibleName(label)
                button.setToolTip(label+'\n'+('Equal gaps; the outer logos stay in place. Select at least three logos.' if key.startswith('distribute') else 'Applies to selected logos only. Select at least two logos.'))
                button.setEnabled(False);button.clicked.connect(lambda checked=False,key=key:self.align_selected(key))
                icons.addWidget(button);self.alignment_buttons[key]=button
            group.addLayout(icons);tools.addLayout(group)
        pair=QVBoxLayout();pair.addWidget(QLabel('Pair'))
        pair_actions=QHBoxLayout()
        self.set_gap_button=QPushButton('Set gap…')
        self.center_pair_button=QPushButton('Center pair')
        self.set_gap_button.setToolTip('Set the horizontal edge-to-edge gap in output pixels. Keeps the pair’s center and vertical positions.')
        self.center_pair_button.setToolTip('Center two logos together in the crawl. Keeps their gap and vertical positions.')
        self.set_gap_button.clicked.connect(self.set_pair_gap)
        self.center_pair_button.clicked.connect(self.center_pair)
        for button in (self.set_gap_button,self.center_pair_button):
            button.setEnabled(False);pair_actions.addWidget(button)
        pair.addLayout(pair_actions);tools.addLayout(pair)
        tools.addStretch(1)
        self.selection_count=QLabel('Select logos');tools.addWidget(self.selection_count)
        canvas_layout.addWidget(self.view, 1)
        canvas_layout.addWidget(self.inspector)
        self.block_list.currentRowChanged.connect(self._section_changed)
        self.artwork.itemSelectionChanged.connect(self._list_selection)
        self.artwork.order_dropped.connect(self._order_dropped)
        self.view.selection_changed.connect(self._canvas_selection)
        self.view.group_moved.connect(self.move_selected)
        self.inspector.changed.connect(self.setting_changed)
        self.inspector.auto_requested.connect(self.auto_requested)
        self.preview_mode.currentIndexChanged.connect(lambda *_:self.view_changed.emit())

    def match_size(self, axis):
        if self.view.busy:return
        items=[item for item in self.view.logos if item.label in self.view.selection]
        if len(items)<2:return
        # Match the smallest selected dimension to avoid exceeding grid cells.
        target=min(getattr(item,axis) for item in items)
        from .. import logos
        changes={}
        for item in items:
            cfg=self.project.logo_settings.get(item.label,{})
            natural=logos.size(item.path,self.project.look.logo_height,self.project.look.logo_balance,1.,item.invert,item.black,cfg.get('crop'))
            changes[item.label]={'scale':max(.05,min(10.,target/natural[0 if axis=='w' else 1]))}
        self.batch_settings.emit(changes)

    def _edit_guides(self):
        value,accepted=QInputDialog.getText(self,'Positioning guides','Output pixels: vertical positions / horizontal positions (example: 960, 1920 / 500, 1000)',
            text=', '.join(map(str,self.view.guide_x))+' / '+', '.join(map(str,self.view.guide_y)))
        if not accepted:return
        try:
            x,y=value.split('/')
            vertical=[int(v.strip()) for v in x.split(',') if v.strip()]
            horizontal=[int(v.strip()) for v in y.split(',') if v.strip()]
            if any(v<0 or v>self.view.width_px for v in vertical) or any(v<0 or v>self.view.height_px for v in horizontal):raise ValueError()
        except ValueError:
            QMessageBox.information(self,'Positioning guides','Enter comma-separated pixel positions with / between vertical and horizontal guides. Keep positions inside the canvas.')
            return
        self.view.guide_x,self.view.guide_y=vertical,horizontal
        self.view.update()

    def _clear_guides(self):
        self.view.guide_x=[];self.view.guide_y=[];self.view.update()

    def _toggle_grid(self, enabled):
        self.view.show_grid = enabled
        self.view.update()

    def _set_grid_spacing(self):
        value, accepted = QInputDialog.getInt(self, 'Grid spacing', 'Spacing in output pixels', self.view.grid_spacing, 20, 1000, 10)
        if accepted:
            self.view.grid_spacing = value
            self.grid_action.setChecked(True)
            self.view.update()

    def request_context(self):
        if getattr(self, "_restoring_build", False):
            return
        section=self.current()
        if not section:return
        selected=self.artwork.selectedItems()
        label=selected[0].text() if selected else ''
        row=next((item.row for item in self.build.layout.logos if item.label==label),section['start']+1) if self.build else section['start']+1
        self.preview_requested.emit(row,label)

    def current(self):
        index = self.block_list.currentRow()
        return self.sections[index] if 0 <= index < len(self.sections) else None

    def select_source_row(self, row):
        """Focus the matching section and artwork for a zero-based credits row."""
        index=next((i for i,section in enumerate(self.sections) if section['start']<=row<=section['end']),None)
        if index is None:
            return
        self.block_list.item(index).setHidden(False)
        self.block_list.setCurrentRow(index)
        self.block_list.scrollToItem(self.block_list.item(index))
        values=self.editor.rows()[row]
        labels=set(ingest.logo_labels(values[0] or values[1])) if not values[2] else set()
        if labels:
            self._canvas_selection(labels)
            if self.artwork.currentItem():
                self.artwork.scrollToItem(self.artwork.currentItem())

    def _structure_key(self):
        return (tuple(tuple(row) for row in self.editor.rows()), repr(self.project.arrangements), tuple(sorted(self.project.logos.items())))

    def refresh(self):
        self._last_structure = self._structure_key()
        previous = self.current()
        selected = {item.text() for item in self.artwork.selectedItems()}
        sections, current = [], None
        heading=''
        for index, row in enumerate(self.editor.rows()):
            labels = ingest.logo_labels(row[0] or row[1]) if not row[2] else []
            if labels:
                # Saved grid boundaries distinguish adjacent logo blocks even
                # when only blank rows separate them.
                if current and any(a.get('logo_grid') and (a['start'] == index or a['end'] == current['end']) for a in self.project.arrangements):
                    current = None
                if current is None:
                    current = dict(start=index, end=index, labels=[],heading=heading)
                    sections.append(current)
                current['end'] = index
                current['labels'].extend(labels)
            elif any(row):
                current = None
                if row[1] and not row[0] and not row[2]:heading=row[1].replace('\n',' ')
        self.sections = sections
        self.block_list.blockSignals(True)
        self.block_list.clear()
        for index,item in enumerate(sections):
            title=item.get('heading') or ', '.join(item['labels'])
            count=len(item['labels'])
            entry=QListWidgetItem(f"Block {index+1} · {count} logo{'s' if count!=1 else ''}")
            entry.setToolTip(f"{title}\nRows {item['start']+1}–{item['end']+1}\n"+', '.join(item['labels']))
            entry.setData(Qt.UserRole,(f'Block {index+1} '+title+' '+ ' '.join(item['labels'])).casefold())
            layers=getattr(self.build,'logo_layers',{}) if self.build else {}
            cached=next((layers.get(label) or self._layer_cache.get(label) for label in item['labels']
                         if layers.get(label) or self._layer_cache.get(label)),None)
            entry.setIcon(QIcon(QPixmap.fromImage(cached[1])) if cached else self.style().standardIcon(QStyle.SP_FileIcon))
            self.block_list.addItem(entry)
        choice = next((i for i, item in enumerate(sections)
                       if previous and set(item['labels']) & set(previous['labels'])), 0)
        self.block_list.setCurrentRow(choice if sections else -1)
        self.block_list.blockSignals(False)
        self.block_count.setText(str(len(sections)))
        self.block_count.setToolTip(f'{len(sections)} logo blocks in this project')
        self.block_search.setVisible(len(sections)>6)
        if len(sections)<=6:self.block_search.clear()
        self._filter_blocks(self.block_search.text())
        self._section_changed()
        active_labels=set(self.current()['labels']) if self.current() else set()
        selected &= active_labels
        self._canvas_selection(selected)

    def _filter_blocks(self,value):
        needle=value.strip().casefold()
        for index in range(self.block_list.count()):
            item=self.block_list.item(index)
            item.setHidden(bool(needle and needle not in item.data(Qt.UserRole)))

    def _toggle_block_chooser(self,expanded):
        self.block_chooser.setVisible(expanded)
        self.block_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        if expanded and self.block_list.currentItem():
            self.block_list.scrollToItem(self.block_list.currentItem())

    def arrangement(self):
        section = self.current()
        return next((item for item in self.project.arrangements if section and
                     item['start'] == section['start'] and item['end'] == section['end']), None)

    def _section_changed(self, *_):
        section = self.current()
        title=(section.get('heading') or ', '.join(section['labels'])) if section else 'Choose logo block'
        summary=f'Block {self.block_list.currentRow()+1}' if section else 'Choose logo block'
        self.block_toggle.setText(summary)
        location=f"\nRows {section['start']+1}–{section['end']+1}" if section else ''
        self.block_toggle.setToolTip(title+location+'\nClick to change logo block')
        cfg = self.arrangement() or {}
        labels = section['labels'] if section else []
        self.layout_button.setEnabled(len(labels)>1)
        self.single_row_action.setEnabled(2<=len(labels)<=6)
        order = cfg.get('logo_order', [])
        labels = sorted(labels, key=lambda label: order.index(label) if label in order else len(order))
        self.artwork.blockSignals(True)
        self.artwork.clear()
        self.artwork.addItems(labels)
        self.artwork.blockSignals(False)
        self.columns.setValue(cfg.get('columns', 3))
        self.gap.setValue(cfg.get('gap', 120))
        self.row_counts.setText(', '.join(map(str, cfg.get('logo_row_counts', []))))
        self.add_button.setToolTip(f"Add artwork after this block (row {section['end']+1})."
                          if section else 'Create a logo block at the selected spreadsheet row.')
        self._draw()
        self.inspector.load('', {})
        self.request_context()

    def _preset_grid(self,stacked):
        section=self.current()
        if not section or len(section['labels'])<2:return
        self.row_counts.clear()
        self.columns.setValue(1 if stacked else min(6,len(section['labels'])))
        self.apply_grid()

    def sync_selection(self, label):
        cfg = self.project.logo_settings.get(label, {})
        self.inspector.load(label, cfg)

    def set_build(self, build):
        self.build = build
        prepared = getattr(build, 'logo_layers', None)
        if prepared is not None:
            # Keep all prepared blocks, not only the one currently selected.
            self._layer_cache = dict(prepared)
        if getattr(self, '_last_structure', None) == self._structure_key():
            self._draw()
            self.sync_selection(self.inspector.label)
            return
        # Rebuilding after a move/resize is not a navigation request. Refresh
        # controls without seeking first to the block start, then the selection.
        self._restoring_build = True
        try:
            self.refresh()
        finally:
            self._restoring_build = False

    def _draw(self):
        section = self.current()
        if not self.build or not section:
            self.view.set_strip(None, 1, self.project.look.width, self.project.look.height, 1, 0, [])
            self.view.set_logos([])
            return
        items = [item for item in self.build.layout.logos if item.label in section['labels']]
        if not items:
            self.view.set_strip(None, 1, self.project.look.width, self.project.look.height, 1, 0, [])
            self.view.set_logos([])
            return
        key = tuple(section['labels'])
        top = min(item.y for item in items) - 160
        bottom = max(item.y + item.h for item in items) + 160
        if self._bounds_section == key and self._bounds:
            top = min(top, self._bounds[0])
            bottom = max(bottom, self._bounds[1])
        self._bounds_section, self._bounds = key, (top, bottom)
        local = [replace(item, y=item.y-top) for item in items]
        height = max(360, bottom-top)
        look = self.project.look
        scale = min(1, 960 / look.width)
        layers = {}
        prepared = getattr(self.build, 'logo_layers', {})
        for item in local:
            cached = prepared.get(item.label)
            if cached:
                self._layer_cache[item.label] = cached
                layers[item.label] = cached[1]
            else:
                # For builds supplied directly (outside the background rebuild).
                from .logo_layers import key, prepare
                cache_key = key(item, scale)
                cached = self._layer_cache.get(item.label)
                if not cached or cached[0] != cache_key:
                    cached = (cache_key, prepare(item, scale))
                    self._layer_cache[item.label] = cached
                layers[item.label] = cached[1]
        self.view.layers = layers
        self.view.set_strip(None, scale, look.width, height, 1, 0, [])
        self.view.set_frame(height)
        self.view.centre_x = look.center_x
        self.view.set_logos(local)
        self.view.set_busy(False)

    def apply_grid(self, checked=False, *, commit=True, order=None):
        section = self.current()
        if not section:
            return
        old = self.arrangement()
        overlaps = [a for a in self.project.arrangements if a is not old and
                    a['start'] <= section['end'] and a['end'] >= section['start']]
        if overlaps:
            QMessageBox.information(self, 'Overlapping arrangement',
                                    'Remove or resize the overlapping spreadsheet arrangement before applying this logo grid.')
            return
        columns, gap = self.columns.value(), self.gap.value()
        try:
            counts = [int(value.strip()) for value in self.row_counts.text().split(',')] if self.row_counts.text().strip() else []
            if any(value < 1 or value > 6 for value in counts) or sum(counts) > len(section['labels']):
                raise ValueError()
        except ValueError:
            QMessageBox.information(self, 'Custom logo rows', 'Enter 1–6 logos per row, separated by commas (for example 4, 3, 3, 2). The total cannot exceed the logos in this block.')
            return
        widest = max([columns] + counts)
        width = min(self.project.look.width * .9, 2 * min(self.project.look.center_x,
                     self.project.look.width-self.project.look.center_x))
        if (width-(widest-1)*gap)/widest < 200:
            QMessageBox.information(self, 'Columns too narrow', 'Reduce the column count or spacing.')
            return
        cfg = dict(old or {}, start=section['start'], end=section['end'], columns=columns,
                   gap=gap, alignment='center', label='Logo layout', logo_grid=True, logo_row_counts=counts)
        if order is not None:
            cfg['logo_order'] = list(order)
        if old is None:
            self.project.arrangements.append(cfg)
        else:
            old.update(cfg)
        if commit:
            self.editor._changed()
        return old if old is not None else cfg

    def _apply_order(self, labels):
        section = self.current()
        if not section or Counter(labels) != Counter(section['labels']):
            self.refresh()
            return
        selected = {item.text() for item in self.artwork.selectedItems()}
        cfg = self.arrangement()
        if cfg and cfg.get('logo_grid'):
            if cfg.get('logo_order') == labels:
                return
            cfg['logo_order'] = list(labels)
        elif self.apply_grid(commit=False, order=labels) is None:
            self.refresh()
            return
        # Update the visible list now; the main window rebuilds the preview.
        self._section_changed()
        self._canvas_selection(selected)
        self.editor._changed()

    def _order_dropped(self):
        self._apply_order([self.artwork.item(i).text() for i in range(self.artwork.count())])

    def reorder(self, direction):
        selected = {item.text() for item in self.artwork.selectedItems()}
        if not selected or direction not in (-1, 1):
            return
        labels = [self.artwork.item(i).text() for i in range(self.artwork.count())]
        original = list(labels)
        indices = range(1,len(labels)) if direction == -1 else range(len(labels)-2,-1,-1)
        for index in indices:
            neighbor = index + direction
            if labels[index] in selected and labels[neighbor] not in selected:
                labels[index],labels[neighbor] = labels[neighbor],labels[index]
        if labels != original:
            self._apply_order(labels)

    def open_library(self):
        section = self.current()
        if section:
            self.editor.table.setCurrentCell(section['end'], 0)
        self.editor.add_logos()
        self.refresh()

    def add_artwork(self):
        from pathlib import Path
        from ..logo_import import LOGO_FILTER
        from .logo_import import prepare_logo_files
        paths, _ = QFileDialog.getOpenFileNames(self, 'Add logo', '', LOGO_FILTER)
        if not paths:
            return
        prepared=prepare_logo_files(self,paths)
        if prepared is None:
            return
        section = self.current()
        if section:
            self.editor.table.setCurrentCell(section['end'], 0)
        self.editor.add_logo_paths(prepared,names=[Path(path).stem for path in paths])
        self.refresh()

    def crop_artwork(self):
        selected=self.artwork.selectedItems()
        if len(selected)!=1:
            return
        label=selected[0].text()
        from .logo_crop_dialog import LogoCropDialog
        try:
            dialog=LogoCropDialog(self.project.logos[label],self.project.logo_settings.get(label,{}),self)
        except (OSError,ValueError) as error:
            QMessageBox.warning(self,'Cannot crop logo',str(error))
            return
        if dialog.exec():
            self.setting_changed.emit(label,{"crop":dialog.crop_box()})

    def replace_artwork(self):
        selected = self.artwork.selectedItems()
        if len(selected) != 1:
            return
        current = selected[0]
        from ..logo_import import LOGO_FILTER
        from .logo_import import prepare_logo_files
        path, _ = QFileDialog.getOpenFileName(self, 'Replace selected logo', '', LOGO_FILTER)
        if path:
            prepared=prepare_logo_files(self,[path])
            if not prepared:
                return
            self.project.logos[current.text()] = prepared[0]
            self.project.logo_settings.get(current.text(), {}).pop("crop", None)
            self.editor._changed()
            self.refresh()

    def remove_artwork(self):
        section = self.current()
        labels = {item.text() for item in self.artwork.selectedItems()}
        if not section or not labels:
            return
        self.editor.remove_logo_labels(labels, section['start'], section['end'])
        self.refresh()

    def _list_selection(self):
        labels = {item.text() for item in self.artwork.selectedItems()}
        self.view.set_selection(labels)
        self.selection_count.setText(f'{len(labels)} selected' if labels else 'Select logos')
        self.crop_button.setEnabled(len(self.artwork.selectedItems()) == 1 and bool(self.project.logos.get(self.artwork.selectedItems()[0].text())))
        self.replace_button.setEnabled(len(labels) == 1)
        self.remove_button.setEnabled(bool(labels))
        order = [self.artwork.item(i).text() for i in range(self.artwork.count())]
        for direction,button in self.move_buttons.items():
            button.setEnabled(any(label in labels and 0 <= i+direction < len(order)
                                  and order[i+direction] not in labels for i,label in enumerate(order)))
        for key,button in self.alignment_buttons.items():button.setEnabled(len(labels)>=(3 if key.startswith('distribute') else 2))
        self.match_width_action.setEnabled(len(labels)>=2)
        self.match_height_action.setEnabled(len(labels)>=2)
        self.set_gap_button.setEnabled(len(labels)==2)
        self.center_pair_button.setEnabled(len(labels)==2)
        self.sync_selection(next(iter(labels)) if len(labels) == 1 else '')
        self.request_context()

    def _canvas_selection(self, labels):
        current = self.artwork.currentItem()
        current_label = current.text() if current else None
        self.artwork.blockSignals(True)
        selected_items = []
        for index in range(self.artwork.count()):
            item = self.artwork.item(index)
            item.setSelected(item.text() in labels)
            if item.text() in labels:
                selected_items.append(item)
        if selected_items:
            active = next((item for item in selected_items if item.text()==current_label),selected_items[0])
            self.artwork.setCurrentItem(active,QItemSelectionModel.NoUpdate)
        self.artwork.blockSignals(False)
        self._list_selection()

    def move_selected(self, labels, dx, dy):
        changes = {}
        for label in labels:
            cfg = self.project.logo_settings.get(label, {})
            changes[label] = dict(dx=int(cfg.get('dx', 0))+dx, dy=int(cfg.get('dy', 0))+dy)
        if changes:
            self.batch_settings.emit(changes)

    def align_selected(self, mode):
        if self.view.busy:
            return
        items = [item for item in self.view.logos if item.label in self.view.selection]
        if len(items) < 2:
            return
        horizontal = mode in ('left', 'right', 'center_x', 'distribute_x')
        axis, size, offset = ('x','w','dx') if horizontal else ('y','h','dy')
        positions = {}
        if mode.startswith('distribute'):
            if len(items) < 3:
                QMessageBox.information(self, 'Distribute logos', 'Select at least three logos. The outer two stay in place.')
                return
            items.sort(key=lambda item: getattr(item, axis))
            first = getattr(items[0],axis)
            end = getattr(items[-1],axis)+getattr(items[-1],size)
            gap = (end-first-sum(getattr(item,size) for item in items))/(len(items)-1)
            if gap < 0:
                QMessageBox.information(self, 'Not enough space', 'Move the outer logos farther apart before distributing.')
                return
            at = first
            for item in items:
                positions[item.label] = round(at)
                at += getattr(item,size)+gap
        else:
            first = min(getattr(item,axis) for item in items)
            end = max(getattr(item,axis)+getattr(item,size) for item in items)
            for item in items:
                positions[item.label] = round(first if mode in ('left','top') else
                     end-getattr(item,size) if mode in ('right','bottom') else
                     (first+end-getattr(item,size))/2)
        changes = {item.label: {offset:int(self.project.logo_settings.get(item.label,{}).get(offset,0))
                               +positions[item.label]-getattr(item,axis)} for item in items}
        self.batch_settings.emit(changes)

    def _selected_pair(self):
        if self.view.busy:return []
        items=sorted((item for item in self.view.logos if item.label in self.view.selection),key=lambda item:item.x)
        return items if len(items)==2 else []

    def _place_pair(self,items,positions):
        changes={item.label:{'dx':int(self.project.logo_settings.get(item.label,{}).get('dx',0))+round(x)-item.x}
                 for item,x in zip(items,positions)}
        self.batch_settings.emit(changes)

    def set_pair_gap(self):
        items=self._selected_pair()
        if not items:return
        left,right=items
        current=max(0,right.x-left.x-left.w)
        gap,accepted=QInputDialog.getInt(self,'Space between two logos','Horizontal gap between logo edges (output pixels):',
                                        min(8192,current),0,8192,1)
        if not accepted:return
        center=(left.x+right.x+right.w)/2
        start=round(center-(left.w+gap+right.w)/2)
        self._place_pair(items,[start,start+left.w+gap])

    def center_pair(self):
        items=self._selected_pair()
        if not items:return
        left,right=items
        shift=round(self.project.look.center_x-(left.x+right.x+right.w)/2)
        self._place_pair(items,[left.x+shift,right.x+shift])
