import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PIL import Image
from crawl.project import Project, load_crawl, prepare
from crawl.layout import layout
from crawl.render import render_preview
from crawl.ui.widgets import pil_to_qimage


def test_logo_rows_span_columns_without_moving_source_and_remain_editable():
    from crawl.ui.sheet_editor import SheetEditor
    from PySide6.QtWidgets import QStyleOptionViewItem
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    for column in (0,1):
        rows=[['','','']];rows[0][column]='[Logo: Example]'
        p=Project();editor=SheetEditor(p);editor.load(rows)
        table=editor.table;assert table.columnSpan(0,0)==3
        assert editor.rows()==rows
        index=table.model().index(0,0);delegate=table.itemDelegate()
        option=QStyleOptionViewItem();delegate.initStyleOption(option,index)
        assert option.text=='[Logo: Example]' and option.displayAlignment & Qt.AlignHCenter
        cell=delegate.createEditor(table.viewport(),option,index)
        delegate.setEditorData(cell,index);assert cell.toPlainText()=='[Logo: Example]'
        cell.setPlainText('[Logo: Updated]');delegate.setModelData(cell,table.model(),index)
        assert editor.rows()[0][column]=='[Logo: Updated]'
        assert sum(bool(value) for value in editor.rows()[0])==1
        table.setCurrentCell(0,0);editor.copy()
        assert '[Logo: Updated]' in QGuiApplication.clipboard().text()
        editor.clear_cells();assert not any(editor.rows()[0])
        editor.undo();assert editor.rows()[0][column]=='[Logo: Updated]'
        cell.deleteLater();editor.close()


def test_block_list_count_filter_and_source_navigation():
    from crawl.ui.sheet_editor import SheetEditor
    from crawl.ui.logo_workspace import LogoWorkspace
    p=Project();editor=SheetEditor(p)
    editor.load([['','FIRST',''],['[Logo: A] | [Logo: B]','',''],
                 ['','SECOND',''],['[Logo: C]','','']])
    workspace=LogoWorkspace(p,editor);workspace.refresh()
    assert workspace.block_count.text()=='2' and workspace.block_list.count()==2
    assert workspace.block_list.item(0).text()=='Block 1 · 2 logos'
    assert workspace.block_toggle.text()=='Block 1'
    assert 'Rows 2' in workspace.block_list.item(0).toolTip()
    workspace._filter_blocks('SECOND')
    assert workspace.block_list.item(0).isHidden() and not workspace.block_list.item(1).isHidden()
    requests=[];workspace.preview_requested.connect(lambda row,label:requests.append(row))
    workspace.select_source_row(3)
    assert workspace.current()['labels']==['C'] and requests[-1]==4
    assert workspace.block_toggle.text()=='Block 2'
    assert 'SECOND' in workspace.block_toggle.toolTip()
    assert workspace.block_count.text()=='2'
    workspace.close();editor.close()


def project(tmp_path):
    paths = {}
    for label in 'ABCDE':
        path = tmp_path / f'{label}.png'
        Image.new('RGBA', (200, 100), (255, 30, 20, 255)).save(path)
        paths[label] = str(path)
    p = Project(rows=[['[Logo: A] | [Logo: B]', '', ''], ['[Logo: C]', '', ''], ['', '', ''],
                       ['[Logo: D]', '', ''], ['[Logo: E]', '', ''], ['', '', ''], ['© Company', '', '']],
                logos=paths, arrangements=[dict(start=0,end=4,columns=3,gap=120,alignment='center',label='Logo layout',logo_grid=True)])
    p.timing.mode='manual'
    return p


def test_logo_grid_flattens_rows_centers_tail_and_keeps_legal_below(tmp_path):
    p=project(tmp_path)
    L=layout(load_crawl(p),p.look)
    a,b,c,d,e=L.logos
    assert a.y==b.y==c.y and a.x<b.x<c.x
    assert d.y==e.y and d.y>a.y
    assert abs(((d.x+d.w/2)+(e.x+e.w/2))/2-p.look.center_x)<1
    assert L.lines[0].y>max(l.y+l.h for l in L.logos)
    p.arrangements[0]['columns']=1
    assert len({l.y for l in layout(load_crawl(p),p.look).logos})==5


def test_logo_color_grid_order_and_project_roundtrip(tmp_path):
    p=project(tmp_path)
    p.logo_settings['A']={'mode':'grayscale', 'dx':10,'black':5,'white':90}
    p.arrangements[0]['logo_order']=['E','A','B','C','D']
    path=tmp_path/'logos.crawl.json'
    p.save(str(path))
    q=Project.load(str(path))
    build=prepare(q)
    assert [item.label for item in build.layout.logos]==['E','A','B','C','D']
    assert build.layout.logos[1].mode=='grayscale'
    image=render_preview(build.layout,q.look,.25)
    assert image.mode=='RGB'
    qimage=pil_to_qimage(image)
    logo=build.layout.logos[0]
    pixel=qimage.pixelColor(round((logo.x+logo.w/2)*.25),round((logo.y+logo.h/2)*.25))
    assert pixel.red()>pixel.green()
    logo=build.layout.logos[1]
    pixel=qimage.pixelColor(round((logo.x+logo.w/2)*.25),round((logo.y+logo.h/2)*.25))
    assert pixel.red()==pixel.green()==pixel.blue()


def test_workspace_links_grid_undo_and_source_position(tmp_path):
    from PySide6.QtWidgets import QApplication
    from crawl.ui.main_window import MainWindow
    app=QApplication.instance() or QApplication([])
    p=project(tmp_path)
    p.arrangements=[]
    win=MainWindow(p)
    win._debounce.stop()
    ws=win.logo_workspace
    ws.refresh()
    ws.columns.setValue(3)
    ws.apply_grid()
    win._debounce.stop()
    assert p.arrangements[0]['logo_grid']
    ws.set_build(prepare(p))
    win.tabs.setCurrentWidget(ws)
    assert win.preview_stack.currentWidget() is win.preview
    ws.preview_mode.setCurrentIndex(1)
    assert win.preview_stack.currentWidget() is ws.canvas
    ws.preview_mode.setCurrentIndex(0)
    assert win.preview_stack.currentWidget() is win.preview
    assert len(ws.view.logos)==5
    ws.artwork.setCurrentRow(0)
    assert win.preview.view.selected=='A'
    assert ws.alignment_buttons['left'].isEnabled() is False
    assert ws.alignment_buttons['distribute_x'].isEnabled() is False
    ws.inspector.mode.setCurrentIndex(1)
    win._debounce.stop()
    assert p.logo_settings['A']['mode']=='grayscale'
    ws.show_row.emit(1)
    assert win.tabs.currentWidget() is win.sheet_editor
    assert not win.undo_action.isEnabled()
    win.undo()
    assert p.logo_settings['A']['mode']=='grayscale'
    win.tabs.setCurrentWidget(ws)
    assert win.undo_action.text()=='Undo Logos change'
    win.undo_action.trigger()
    win._debounce.stop()
    assert not p.logo_settings
    win._unsaved=False
    win.setWindowModified(False)
    win.close()


def test_batch_alignment_preserves_selection_cache_and_single_undo(tmp_path):
    from PySide6.QtWidgets import QApplication
    from crawl.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    p = project(tmp_path)
    p.logo_settings={'B':{'dx':-150}}
    win=MainWindow(p);win._debounce.stop()
    ws=win.logo_workspace
    ws.set_build(prepare(p))
    ws._canvas_selection({'A','B','C'})
    before=len(win.sheet_editor._undo)
    layers=dict(ws.view.layers)
    ws.align_selected('distribute_x')
    win._debounce.stop()
    assert len(win.sheet_editor._undo)==before+1
    ws.set_build(prepare(p))
    selected=[l for l in ws.view.logos if l.label in {'A','B','C'}]
    selected.sort(key=lambda l:l.x)
    gaps=[b.x-a.x-a.w for a,b in zip(selected, selected[1:])]
    assert abs(gaps[0]-gaps[1])<=1
    assert ws.view.selection=={'A','B','C'}
    assert ws.view.layers['A'] is layers['A']
    ws.move_selected({'A','B','C'},25,35)
    win._debounce.stop()
    old={l.label:(l.x,l.y) for l in selected}
    ws.set_build(prepare(p))
    # Local origin is stable, so group movement is the same delta for all.
    for item in ws.view.logos:
        if item.label in old:
            assert (item.x-old[item.label][0],item.y-old[item.label][1])==(25,35)
    win._unsaved=False;win.setWindowModified(False);win.close()


def test_pair_gap_and_center_preserve_size_height_and_undo(tmp_path,monkeypatch):
    from crawl.ui.main_window import MainWindow
    from PySide6.QtWidgets import QInputDialog
    p=project(tmp_path);p.logo_settings={'A':{'dx':-81,'dy':35,'scale':.8}}
    win=MainWindow(p);win._debounce.stop();ws=win.logo_workspace
    ws.set_build(prepare(p));ws._canvas_selection({'A','B'})
    assert ws.set_gap_button.isEnabled() and ws.center_pair_button.isEnabled()
    old=sorted([item for item in ws.view.logos if item.label in {'A','B'}],key=lambda item:item.x)
    midpoint=(old[0].x+old[1].x+old[1].w)/2
    before=len(win.sheet_editor._undo)
    monkeypatch.setattr(QInputDialog,'getInt',lambda *args:(140,True))
    ws.set_pair_gap();win._debounce.stop();ws.set_build(prepare(p))
    pair=ws._selected_pair()
    assert pair[1].x-pair[0].x-pair[0].w==140
    assert abs((pair[0].x+pair[1].x+pair[1].w)/2-midpoint)<=.5
    assert len(win.sheet_editor._undo)==before+1
    ws.center_pair();win._debounce.stop();ws.set_build(prepare(p))
    pair=ws._selected_pair()
    assert abs((pair[0].x+pair[1].x+pair[1].w)/2-p.look.center_x)<=.5
    assert pair[1].x-pair[0].x-pair[0].w==140
    for original,item in zip(old,pair):assert (original.y,original.w,original.h)==(item.y,item.w,item.h)
    win.sheet_editor.undo();win._debounce.stop()
    win.sheet_editor.undo();win._debounce.stop()
    assert p.logo_settings=={'A':{'dx':-81,'dy':35,'scale':.8}}
    win._unsaved=False;win.setWindowModified(False);win.close()


def test_vertical_distribution_and_alignment_rebuild_exactly(tmp_path):
    from PySide6.QtWidgets import QApplication
    from crawl.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    p=project(tmp_path);p.arrangements[0]['columns']=1
    p.logo_settings={'B':{'dy':50,'scale':.7}}
    win=MainWindow(p);win._debounce.stop();ws=win.logo_workspace
    ws.set_build(prepare(p));ws._canvas_selection({'A','B','C','D','E'})
    ws.align_selected('distribute_y');win._debounce.stop()
    ws.set_build(prepare(p))
    ordered=sorted(ws.view.logos,key=lambda l:l.y)
    gaps=[b.y-a.y-a.h for a,b in zip(ordered,ordered[1:])]
    assert max(gaps)-min(gaps)<=1
    ws.align_selected('left');win._debounce.stop()
    ws.set_build(prepare(p))
    assert len({l.x for l in ws.view.logos})==1
    win._unsaved=False;win.setWindowModified(False);win.close()


def test_canvas_modifier_selection_and_group_snap(tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from crawl.ui.main_window import MainWindow
    app=QApplication.instance() or QApplication([])
    win=MainWindow(project(tmp_path));win._debounce.stop()
    ws=win.logo_workspace;ws.set_build(prepare(win.project))
    win.tabs.setCurrentWidget(ws);win.show();app.processEvents()
    view=ws.view
    a,b=view.logos[:2]
    QTest.mouseClick(view,Qt.LeftButton,Qt.NoModifier,view.logo_rect(a).center().toPoint())
    QTest.mouseClick(view,Qt.LeftButton,Qt.ShiftModifier,view.logo_rect(b).center().toPoint())
    assert view.selection=={'A','B'}
    # Snapping consults the group bounds and doesn't change its membership.
    original=list(view.logos)
    view._snap(20,20,1)
    assert view.logos==original and view.selection=={'A','B'}
    win._unsaved=False;win.setWindowModified(False);win.close()


def test_greyscale_inspector_syncs_render_save_undo_and_reset(tmp_path):
    from PySide6.QtWidgets import QApplication
    from crawl.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    p = project(tmp_path)
    win = MainWindow(p)
    win._debounce.stop()
    win.logo_workspace.refresh()
    win.logo_workspace.artwork.setCurrentRow(0)
    win.preview.view.select_logo('A')
    bar = win.preview.logo_bar
    bar.mode.setCurrentIndex(1)
    win._debounce.stop()
    assert p.logo_settings['A']['mode'] == 'grayscale'
    assert win.logo_workspace.inspector.mode.currentIndex() == 1
    assert win.logo_workspace.inspector.mode.currentIndex() == 1
    path = tmp_path / 'grey.crawl.json'
    p.save(str(path))
    loaded = Project.load(str(path))
    build = prepare(loaded)
    image = render_preview(build.layout, loaded.look, .25)
    logo = next(item for item in build.layout.logos if item.label == 'A')
    rgb = image.getpixel((round((logo.x + logo.w / 2) * .25), round((logo.y + logo.h / 2) * .25)))
    assert rgb[0] == rgb[1] == rgb[2]
    win.sheet_editor.undo()
    win._debounce.stop()
    assert 'A' not in p.logo_settings
    assert not bar.mode.currentIndex() == 1
    bar.mode.setCurrentIndex(1)
    bar.reset.click()
    win._debounce.stop()
    assert 'A' not in p.logo_settings
    assert not bar.mode.currentIndex() == 1
    win._unsaved = False
    win.close()


def test_remove_placeholder_slot_keeps_other_logos_and_supports_undo(tmp_path):
    from crawl.ui.sheet_editor import SheetEditor
    p=Project();e=SheetEditor(p)
    e.load([['[Logo: Missing] | [Logo: Kept]','',''],['Next role','','Example Person']])
    p.logo_settings['Missing']={'scale':1.2};e.commit_undo()
    e.remove_logo_labels({'Missing'},0,0)
    assert e.rows()[0][0]=='[Logo: Kept]' and len(e.rows())==2
    assert [item.label for item in load_crawl(p).logos()]==['Kept']
    assert 'Missing' not in p.logo_settings
    e.undo();assert 'Missing' in e.rows()[0][0] and p.logo_settings['Missing']['scale']==1.2
    e.redo();assert e.rows()[0][0]=='[Logo: Kept]'
    e.close()


def test_remove_last_logo_clears_slot_and_empty_grid_without_deleting_file(tmp_path):
    from crawl.ui.sheet_editor import SheetEditor
    path=tmp_path/'Artwork.png';Image.new('RGBA',(100,50),'white').save(path)
    p=Project();e=SheetEditor(p);e.load([['[Logo: Artwork]','','']])
    p.logos['Artwork']=str(path)
    p.arrangements=[dict(start=0,end=0,columns=1,gap=120,logo_grid=True,logo_order=['Artwork'])]
    e.commit_undo();e.remove_logo_labels({'Artwork'},0,0)
    assert e.rows()==[['','','']] and not p.logos and not p.arrangements and path.exists()
    e.undo();assert p.logos['Artwork']==str(path) and p.arrangements[0]['logo_order']==['Artwork']
    e.close()


def test_remove_is_scoped_to_current_section_and_keeps_shared_assignment(tmp_path):
    from crawl.ui.sheet_editor import SheetEditor
    p=Project();e=SheetEditor(p)
    e.load([['[Logo: Shared]','',''],['','ANOTHER SECTION',''],['[Logo: Shared]','','']])
    p.logos['Shared']='existing.png';p.logo_settings['Shared']={'scale':1.1};e.commit_undo()
    e.remove_logo_labels({'Shared'},0,0)
    assert not e.rows()[0][0] and e.rows()[2][0]=='[Logo: Shared]'
    assert p.logos['Shared']=='existing.png' and p.logo_settings['Shared']['scale']==1.1
    e.close()


def test_remove_button_handles_selected_placeholder_and_refreshes_list():
    from crawl.ui.sheet_editor import SheetEditor
    from crawl.ui.logo_workspace import LogoWorkspace
    from PySide6.QtWidgets import QPushButton
    p=Project();e=SheetEditor(p);e.load([['[Logo: Placeholder]','','']])
    workspace=LogoWorkspace(p,e);workspace.refresh()
    assert not workspace.remove_button.isEnabled()
    workspace.artwork.setCurrentRow(0)
    assert workspace.remove_button.isEnabled() and workspace.replace_button.isEnabled()
    workspace.remove_button.click()
    assert e.rows()==[['','','']] and workspace.artwork.count()==0
    assert not workspace.view.logos and not workspace.remove_button.isEnabled()
    labels={button.text() for button in workspace.findChildren(QPushButton)}
    assert {'Replace selected logo…','Add logo…','Remove logo','Logo library…','Show locations'}<=labels
    e.undo();workspace.refresh();assert workspace.artwork.count()==1
    workspace.close();e.close()


def test_replace_placeholder_artwork_is_undoable(tmp_path,monkeypatch):
    from crawl.ui.sheet_editor import SheetEditor
    from crawl.ui.logo_workspace import LogoWorkspace
    from PySide6.QtWidgets import QFileDialog
    path=tmp_path/'Artwork.png';Image.new('RGBA',(100,50),'white').save(path)
    p=Project();e=SheetEditor(p);e.load([['[Logo: Placeholder]','','']])
    workspace=LogoWorkspace(p,e);workspace.refresh();workspace.artwork.setCurrentRow(0)
    monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *args,**kwargs:(str(path),''))
    workspace.replace_button.click();assert p.logos['Placeholder']==str(path)
    e.undo();assert 'Placeholder' not in p.logos and e.rows()[0][0]=='[Logo: Placeholder]'
    workspace.close();e.close()


def reorder_workspace():
    from crawl.ui.sheet_editor import SheetEditor
    from crawl.ui.logo_workspace import LogoWorkspace
    p=Project();e=SheetEditor(p)
    e.load([['[Logo: A] | [Logo: B] | [Logo: C]','','']])
    w=LogoWorkspace(p,e);w.refresh()
    return p,e,w


def logo_list(workspace):
    return [workspace.artwork.item(i).text() for i in range(workspace.artwork.count())]


def test_move_buttons_update_immediately_keep_selection_and_repeat():
    p,e,w=reorder_workspace()
    w.artwork.setCurrentRow(2)
    w.move_buttons[-1].click()
    assert logo_list(w)==['A','C','B']
    assert w.artwork.currentItem().text()=='C'
    w.move_buttons[-1].click()
    assert logo_list(w)==['C','A','B']
    assert w.artwork.currentItem().text()=='C' and not w.move_buttons[-1].isEnabled()
    w.refresh()
    assert w.artwork.currentItem().text()=='C'
    w.move_buttons[1].click();assert logo_list(w)==['A','C','B']
    assert p.arrangements[0]['logo_order']==['A','C','B']
    w.close();e.close()


def test_first_reorder_and_auto_grid_are_one_undo_step():
    p,e,w=reorder_workspace()
    w.artwork.setCurrentRow(1);w.reorder(-1)
    assert p.arrangements[0]['logo_grid'] and logo_list(w)==['B','A','C']
    e.undo();w.refresh()
    assert not p.arrangements and logo_list(w)==['A','B','C']
    e.redo();w.refresh();assert logo_list(w)==['B','A','C']
    w.close();e.close()


def test_drag_drop_order_uses_same_persistent_layout_and_survives_save(tmp_path):
    from PySide6.QtCore import QModelIndex
    from PySide6.QtWidgets import QAbstractItemView
    p,e,w=reorder_workspace()
    assert w.artwork.dragDropMode()==QAbstractItemView.InternalMove
    w.artwork.setCurrentRow(2)
    assert w.artwork.model().moveRows(QModelIndex(),2,1,QModelIndex(),0)
    w.artwork.order_dropped.emit()
    assert logo_list(w)==['C','A','B']
    assert [item.label for item in layout(load_crawl(p),p.look).logos]==['C','A','B']
    path=tmp_path/'ordered.crawl.json';p.save(str(path))
    assert Project.load(str(path)).arrangements[0]['logo_order']==['C','A','B']
    e.undo();w.refresh();assert logo_list(w)==['A','B','C']
    w.close();e.close()


def test_move_multiple_selected_logos_keeps_their_relative_order():
    p,e,w=reorder_workspace()
    w.artwork.item(1).setSelected(True);w.artwork.item(2).setSelected(True)
    w.reorder(-1)
    assert logo_list(w)==['B','C','A']
    assert {item.text() for item in w.artwork.selectedItems()}=={'B','C'}
    w.reorder(1);assert logo_list(w)==['A','B','C']
    w.close();e.close()


def test_move_without_selection_or_past_boundary_does_not_create_grid():
    p,e,w=reorder_workspace()
    w.reorder(1);assert not p.arrangements
    w.artwork.setCurrentRow(0);w.reorder(-1)
    assert not p.arrangements and logo_list(w)==['A','B','C']
    w.close();e.close()


def test_logo_selection_keeps_preview_geometry(qt_application_lifetime):
    from crawl.ui.main_window import MainWindow
    app = qt_application_lifetime
    win = MainWindow(Project())
    win.resize(1500, 900)
    win.show()
    win.tabs.setCurrentWidget(win.logo_workspace)
    app.processEvents()
    before = win.preview_stack.geometry()
    for label in ("Example", "", "Example", ""):
        win._logo_selected(label)
        app.processEvents()
        assert win.preview_stack.geometry() == before
        assert win.preview.logo_bar.auto.isEnabled() == bool(label)
    win._unsaved = False
    win.close()


def test_custom_logo_rows_render_roundtrip_and_undo(tmp_path):
    from crawl.ui.main_window import MainWindow
    from collections import Counter
    p = Project(rows=[[f"[Logo: Item {i}]", "", ""] for i in range(12)])
    win = MainWindow(p)
    win._debounce.stop()
    ws = win.logo_workspace
    win.tabs.setCurrentWidget(ws)
    ws.row_counts.setText("4, 3, 3, 2")
    ws.apply_grid()
    win._debounce.stop()
    assert p.arrangements[0]['logo_row_counts'] == [4, 3, 3, 2]
    path = tmp_path / 'mixed.crawl.json'
    p.save(str(path))
    loaded = Project.load(str(path))
    rendered = layout(load_crawl(loaded), loaded.look)
    assert list(Counter(item.y for item in rendered.logos).values()) == [4, 3, 3, 2]
    assert [item.label for item in rendered.logos] == [f'Item {i}' for i in range(12)]
    win.undo()
    win._debounce.stop()
    assert not p.arrangements
    win.redo()
    win._debounce.stop()
    assert p.arrangements[0]['logo_row_counts'] == [4, 3, 3, 2]
    win._unsaved = False
    win.close()


def test_logo_sizing_controls_live_on_logos_and_undo(tmp_path):
    from crawl.ui.main_window import MainWindow
    p = project(tmp_path)
    win = MainWindow(p)
    win._debounce.stop()
    win.tabs.setCurrentWidget(win.logo_workspace)
    panel = win.look_panel
    assert win.logo_workspace.isAncestorOf(panel.logo_height)
    assert win.logo_workspace.isAncestorOf(panel.logo_balance)
    original = p.look.logo_height
    panel.logo_height.setValue(original + 30)
    win._debounce.stop()
    assert p.look.logo_height == original + 30
    win.undo()
    win._debounce.stop()
    assert p.look.logo_height == original
    assert panel.logo_height.value() == original
    win.redo()
    win._debounce.stop()
    assert p.look.logo_height == original + 30
    win._unsaved = False
    win.close()


def test_rebuild_status_does_not_resize_preview(qt_application_lifetime):
    from crawl.ui.main_window import MainWindow
    app = qt_application_lifetime
    win = MainWindow(Project())
    win.resize(1500, 900)
    win.show()
    app.processEvents()
    before = win.preview_stack.geometry()
    for message in ('Laying out…', '', 'Saved', ''):
        win.statusBar().showMessage(message)
        app.processEvents()
        assert win.preview_stack.geometry() == before
    win._unsaved = False
    win.close()


def test_blank_separator_preserves_saved_logo_block_order():
    from crawl.ui.sheet_editor import SheetEditor
    from crawl.ui.logo_workspace import LogoWorkspace
    p = Project(rows=[['[Logo: Separate]', '', ''], ['', '', ''], ['[Logo: B] | [Logo: A]', '', '']])
    p.arrangements = [dict(start=2, end=2, columns=2, gap=100, logo_grid=True, logo_order=['A','B'])]
    editor = SheetEditor(p)
    editor.load(p.rows)
    ws = LogoWorkspace(p, editor)
    ws.refresh()
    assert len(ws.sections) == 2
    ws.block_list.setCurrentRow(1)
    assert [ws.artwork.item(i).text() for i in range(ws.artwork.count())] == ['A', 'B']
    ws.close()
    editor.close()


def test_corner_resize_preserves_proportions_and_commits_once(tmp_path):
    from PySide6.QtCore import Qt, QPointF, QEvent
    from PySide6.QtGui import QMouseEvent
    from crawl.ui.main_window import MainWindow
    p = project(tmp_path)
    win = MainWindow(p)
    win._debounce.stop()
    ws = win.logo_workspace
    win.tabs.setCurrentWidget(ws)
    ws.set_build(prepare(p))
    view = ws.view
    view.resize(960, 540)
    view.set_selection({'A'})
    view.set_busy(False)
    start = view._resize_handle().center()
    rect = view.logo_rect(view._selected_item())
    end = rect.center() + (start-rect.center()) * .7
    def event(kind, pos):
        return QMouseEvent(kind, pos, pos, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    before = len(win.sheet_editor._undo)
    view.mousePressEvent(event(QEvent.MouseButtonPress,start))
    assert view._resizing
    view.mouseMoveEvent(event(QEvent.MouseMove,end))
    ghost = view._resize_rect(rect)
    assert abs(ghost.width()/ghost.height()-rect.width()/rect.height()) < .05
    assert ghost.center() == rect.center()
    view.mouseReleaseEvent(event(QEvent.MouseButtonRelease,end))
    win._debounce.stop()
    assert .65 < p.logo_settings['A']['scale'] < .75
    assert len(win.sheet_editor._undo) == before+1
    win.undo()
    win._debounce.stop()
    assert p.logo_settings.get('A', {}).get('scale', 1) == 1
    win._unsaved = False
    win.close()


def test_moving_bottom_logo_does_not_seek_preview_on_rebuild(tmp_path):
    from crawl.ui.main_window import MainWindow
    from crawl.render import render_preview
    p = project(tmp_path)
    win = MainWindow(p)
    win._debounce.stop()
    win.tabs.setCurrentWidget(win.logo_workspace)
    def rebuild():
        build = prepare(p)
        win._built(build, render_preview(build.layout, p.look, .1))
    rebuild()
    ws = win.logo_workspace
    ws._canvas_selection({'E'})
    frame = min(win.preview.slider.maximum(), win.preview.slider.value()+12)
    win.preview.slider.setValue(frame)
    requests=[]
    ws.preview_requested.connect(lambda *args: requests.append(args))
    win._logo_moved('E', 20, 30)
    win._debounce.stop()
    rebuild()
    assert requests == []
    assert win.preview.slider.value() == frame
    assert {item.text() for item in ws.artwork.selectedItems()} == {'E'}
    ws.request_context()
    assert requests  # Explicit navigation still works.
    win._unsaved = False
    win.close()


def test_shift_select_in_crawl_view_enables_alignment(tmp_path):
    from PySide6.QtCore import Qt, QEvent
    from PySide6.QtGui import QMouseEvent
    from crawl.ui.main_window import MainWindow
    from crawl.render import render_preview
    p = project(tmp_path)
    win = MainWindow(p)
    win._debounce.stop()
    win.tabs.setCurrentWidget(win.logo_workspace)
    build = prepare(p)
    win._built(build, render_preview(build.layout,p.look,.1))
    view = win.preview.view
    view.resize(960,540)
    view.set_frame(round(p.look.height/build.solution.speed))
    for item,mod in zip(build.layout.logos[:2], (Qt.NoModifier,Qt.ShiftModifier)):
        pos=view.logo_rect(item).center()
        view.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress,pos,pos,Qt.LeftButton,Qt.LeftButton,mod))
        view.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease,pos,pos,Qt.LeftButton,Qt.NoButton,mod))
    assert view.selection == {'A','B'}
    assert {item.text() for item in win.logo_workspace.artwork.selectedItems()} == {'A','B'}
    assert win.logo_workspace.alignment_buttons['top'].isEnabled()
    assert view._resize_handle().isEmpty()
    win._unsaved=False
    win.close()


def test_arrange_grid_is_view_only(tmp_path, monkeypatch):
    from crawl.ui.main_window import MainWindow
    from PySide6.QtWidgets import QInputDialog
    p = project(tmp_path)
    win = MainWindow(p)
    win._debounce.stop()
    ws = win.logo_workspace
    win.tabs.setCurrentWidget(ws)
    state = win.sheet_editor._state()
    ws.preview_mode.setCurrentIndex(1)
    assert ws.grid_button.isEnabled()
    ws.grid_action.setChecked(True)
    assert ws.view.show_grid
    monkeypatch.setattr(QInputDialog,'getInt',lambda *args:(200,True))
    ws._set_grid_spacing()
    assert ws.view.grid_spacing == 200
    assert win.sheet_editor._state() == state
    ws.grid_action.setChecked(False)
    assert not ws.view.show_grid
    win._unsaved=False
    win.close()


def test_credits_logo_overlay_does_not_reflow_preview(qt_application_lifetime):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from crawl.ui.main_window import MainWindow
    app = qt_application_lifetime
    win = MainWindow(Project())
    win._debounce.stop()
    win.resize(1500, 900)
    win.show()
    app.processEvents()
    view = win.preview.view
    overlay = win.preview.logo_overlay
    dock = win.logo_workspace.inspector
    assert not overlay.isVisible() and not dock.isVisible()
    before = (win.preview_stack.geometry(), view.geometry(), win.preview.slider.geometry())
    view.select_logo('Example')
    app.processEvents()
    assert overlay.isVisible() and view.rect().contains(overlay.geometry())
    start = overlay.pos()
    handle = overlay.handle
    point = handle.rect().center()
    QTest.mousePress(handle, Qt.LeftButton, pos=point)
    QTest.mouseMove(handle, point + QPoint(-40, 30))
    QTest.mouseRelease(handle, Qt.LeftButton, pos=point)
    moved = overlay.pos()
    assert moved != start
    win.preview.logo_bar.scale.setValue(124)
    win.preview.logo_bar.clean.setValue(10)
    win._debounce.stop()
    app.processEvents()
    assert win.project.logo_settings['Example']['scale'] == 1.24
    assert overlay.pos() == moved
    assert (win.preview_stack.geometry(), view.geometry(), win.preview.slider.geometry()) == before
    view.select_logo('')
    app.processEvents()
    assert not overlay.isVisible() and view.geometry() == before[1]
    view.select_logo('Example')
    assert overlay.pos() == moved
    win.tabs.setCurrentWidget(win.logo_workspace)
    app.processEvents()
    assert not overlay.isVisible() and dock.isVisible()
    win.logo_workspace.preview_mode.setCurrentIndex(1)
    app.processEvents()
    assert dock.isVisible()
    win.tabs.setCurrentWidget(win.sheet_editor)
    app.processEvents()
    assert not overlay.isVisible() and not dock.isVisible()
    win._unsaved = False
    win.close()
