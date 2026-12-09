import pytest
from PIL import Image
from PySide6.QtCore import Qt,QEvent
from PySide6.QtGui import QKeyEvent
from crawl.project import Project,prepare,load_crawl
from crawl.layout import layout
from crawl.ui.main_window import MainWindow


def make_window(tmp_path):
    path=tmp_path/'logo.png';Image.new('RGBA',(200,100),'white').save(path)
    p=Project(rows=[['[Logo: A] | [Logo: B]','','']],logos={'A':str(path),'B':str(path)},logo_settings={'B':{'scale':.5}})
    win=MainWindow(p);win._debounce.stop();win.tabs.setCurrentWidget(win.logo_workspace)
    win.logo_workspace.set_build(prepare(p));return win


def test_match_size_and_arrow_nudge_are_undoable(tmp_path):
    win=make_window(tmp_path);ws=win.logo_workspace
    ws._canvas_selection({'A','B'});ws.match_size('h');win._debounce.stop()
    assert win.project.logo_settings['A']['scale']==pytest.approx(.5)
    win.undo();win._debounce.stop()
    assert win.project.logo_settings.get('A',{}).get('scale',1)==1
    ws.set_build(prepare(win.project));ws._canvas_selection({'A'})
    ws.view.keyPressEvent(QKeyEvent(QEvent.KeyPress,Qt.Key_Right,Qt.ShiftModifier))
    win._debounce.stop();assert win.project.logo_settings['A']['dx']==10
    win.undo();win._debounce.stop();assert win.project.logo_settings.get('A',{}).get('dx',0)==0
    win._unsaved=False;win.close()


def test_preexport_review_shows_settings_and_navigates(tmp_path,monkeypatch):
    from crawl.ui.preexport_review import PreexportReview
    from crawl.lint import Finding
    win=make_window(tmp_path);win.build=prepare(win.project)
    win.build.findings=[Finding('layout-overlap','warning',1,'Possible overlap')]
    dialog=PreexportReview(win)
    assert dialog.findings.topLevelItem(0).text(2)=='Possible overlap'
    calls=[];monkeypatch.setattr(win,'jump_to_finding',lambda row:calls.append(row))
    dialog.findings.setCurrentItem(dialog.findings.topLevelItem(0));dialog.show_selected()
    assert calls==[1]
    win._unsaved=False;win.close()


def test_explicit_compact_and_equal_presets_survive_loading():
    p=Project(rows=[['Alex Morgan','',''],['Jo','',''],['Taylor','','']],overrides=[dict(start=0,end=2,kind='thanks',title=False,columns=3,flow='across',column_layout='compact')])
    q=Project.from_dict(p.to_dict());compact=layout(load_crawl(q),q.look)
    q.overrides[0]['column_layout']='equal';equal=layout(load_crawl(q),q.look)
    assert [line.x for line in compact.lines]!=[line.x for line in equal.lines]
    assert [line.text for line in compact.lines]==[line.text for line in equal.lines]


def test_superseded_preview_can_stop_before_drawing():
    from crawl.ui.preview_cache import render_cached
    from crawl.layout import Layout
    from crawl.look import Look
    with pytest.raises(InterruptedError):
        render_cached(Layout(3840,6000,target_height=6000),Look(),.25,cancel=lambda:True)


def test_logo_only_adjustment_skips_row_classification_and_noops(tmp_path,monkeypatch):
    win=make_window(tmp_path)
    calls=[]
    monkeypatch.setattr(win.sheet_editor,'refresh_row_types',lambda *args:calls.append('rows'))
    win._unsaved=False
    win.set_logo_setting('A',{'scale':1.})
    assert not win._unsaved and not win._debounce.isActive()
    win.set_logo_setting('A',{'dx':20})
    assert calls==[] and win._debounce.interval()==120
    win._debounce.stop()
    win._unsaved=False;win.close()


def test_logo_refresh_retains_list_items_and_selection(tmp_path):
    win=make_window(tmp_path);ws=win.logo_workspace
    ws._canvas_selection({'B'})
    item=ws.artwork.item(1)
    win.project.logo_settings['B']['dx']=30
    ws.set_build(prepare(win.project))
    assert ws.artwork.item(1) is item
    assert item.isSelected()
    win._unsaved=False;win.close()


def test_worker_omits_snapshot_history_and_prepares_ui_data(tmp_path):
    from crawl.ui.worker import RebuildWorker
    win=make_window(tmp_path);p=win.project
    p.create_snapshot('Large history entry')
    worker=RebuildWorker(p,load_crawl(p))
    assert worker.project.snapshots==[] and p.snapshots
    worker.project.logo_settings['B']['scale']=.8
    assert p.logo_settings['B']['scale']==.5
    results=[];errors=[]
    worker.done.connect(lambda *args:results.append(args));worker.failed.connect(errors.append)
    worker.run()
    assert not errors and results
    build,image=results[0]
    assert not build.preview_qimage.isNull()
    assert hasattr(build,'hit_regions')
    win._unsaved=False;win.close()
