import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from crawl.changes import diff
from crawl.ui.change_dialog import ChangeDialog


def test_revision_displays_section_and_unchanged_neighbors():
    app = QApplication.instance() or QApplication([])
    old = [['','CAMERA',''], ['Director of Photography','','Alice'], ['Camera Operator','','Bob'], ['Assistant','','Carol'], ['','SOUND',''], ['Mixer','','Dan']]
    new = [r[:] for r in old]; new[2][2] = 'Robert'
    found = diff(old, old, new)
    dialog = ChangeDialog(found, 'revision.xlsx', current_rows=old, incoming_rows=new)
    assert 'CAMERA' in dialog.detail_title.text()
    assert dialog.current_cells.rowCount() == 4
    assert dialog.current_cells.item(0,1).text() == 'CAMERA'
    assert dialog.current_cells.item(1,2).text() == 'Alice'
    assert dialog.incoming_cells.item(2,2).text() == 'Robert'
    assert dialog.current_cells.verticalHeaderItem(2).text() == '3'
    assert dialog.accepted_changes() == found
    dialog.close()


def test_revision_additions_and_removals_show_context():
    app = QApplication.instance() or QApplication([])
    old = [['','CAMERA',''], ['Operator','','Bob'], ['Assistant','','Carol']]
    for new in (old[:2], old[:2]+[['Focus Puller','','Alice']]+old[2:]):
        found = diff(old, old, new)
        dialog = ChangeDialog(found, 'revision.xlsx', current_rows=old, incoming_rows=new)
        assert 'CAMERA' in dialog.detail_title.text()
        assert dialog.current_cells.item(0,1).text() == 'CAMERA'
        assert dialog.incoming_cells.item(1,2).text() == 'Bob'
        assert dialog.current_cells.rowCount() == max(len(old),len(new))
        dialog.close()

def test_move_is_one_review_decision_in_either_direction():
    from PySide6.QtCore import Qt
    from crawl import changes
    app=QApplication.instance() or QApplication([])
    old=[('','','Ada'),('','','Bea'),('','','Cy'),('','','Dee')]
    for new in ([old[-1],*old[:-1]], [*old[1:],old[0]]):
        for found in (changes.diff(old,old,new),changes.source_diff(old,new)):
            dialog=ChangeDialog(found,'revision.xlsx',current_rows=old,incoming_rows=new)
            assert dialog.table.rowCount()==1
            assert dialog.table.item(0,0).text()=='Move credit'
            assert dialog.apply_button.text()=='Apply 1 change'
            assert [tuple(r) for r in changes.apply(old,dialog.accepted_changes())[0]]==new
            dialog.table.item(0,0).setCheckState(Qt.Unchecked)
            assert dialog.accepted_changes()==[]
            assert [tuple(r) for r in changes.apply(old,found)[0]]==old
            dialog.close()


def test_move_beside_new_credit_can_be_skipped_independently():
    from crawl import changes
    old=[('','','Ada'),('','','Bea'),('','','Cy'),('','','Dee')]
    extra=('','','Eli')
    new=[extra,old[-1],*old[:-1]]
    found=changes.diff(old,old,new)
    assert sorted(c.kind for c in found)==['add','move']
    assert [tuple(r) for r in changes.apply(old,found)[0]]==new
    next(c for c in found if c.kind=='move').accepted=False
    assert [tuple(r) for r in changes.apply(old,found)[0]]==[extra,*old]


def test_duplicate_move_is_not_paired():
    from crawl import changes
    old=[('','','Ada'),('','','Bea'),('','','Cy'),('','','Dee'),('','','Ada')]
    new=[*old[1:4],old[0],old[-1]]
    assert all(c.kind!='move' for c in changes.diff(old,old,new))

def test_moved_credit_keeps_manual_format_with_partial_acceptance():
    from crawl.project import Project
    from crawl.ui.sheet_editor import SheetEditor
    app=QApplication.instance() or QApplication([])
    rows=[('','','Ada'),('','','Bea'),('','','Cy'),('','','Dee')]
    new=[('','','Eli'),rows[-1],*rows[:-1]]
    p=Project();editor=SheetEditor(p);editor.load(rows)
    editor.apply_cell_format(dict(size=71),cells=[(3,2)])
    found=diff(rows,rows,new)
    editor.apply_update(new,[c for c in found if c.kind=='move'])
    assert editor.rows()[0][2]=='Dee'
    assert p.cell_formats==[dict(start=0,end=0,column=2,size=71)]
    editor.undo()
    assert editor.rows()[3][2]=='Dee' and p.cell_formats[0]['start']==3
    editor.close()


def test_apply_one_previews_only_applied_rows_and_can_be_undone():
    from PySide6.QtTest import QTest
    from crawl.project import Project
    from crawl.ui.main_window import MainWindow
    from crawl.changes import source_diff
    app=QApplication.instance() or QApplication([])
    old=[['','CAST',''],['Lead','','First'],['Friend','','Second']]
    new=[old[0],['Lead','','Revised first'],['Friend','','Revised second']]
    project=Project(rows=old);project.timing.mode='manual'
    window=MainWindow(project);window._debounce.stop()
    found=source_diff(old,new)
    dialog=ChangeDialog(found,'Revision',window,old,new,True)
    assert dialog.table.item(0,1).text()=='D2'
    assert dialog.table.item(0,2).text()=='First'
    dialog.apply_one.click()
    assert dialog.accepted_changes()==found[:1]
    assert dialog.apply_button.text()=='Finish review · 1 applied'
    for _ in range(200):
        if dialog._preview_build is not None:
            break
        QTest.qWait(25)
    assert dialog._preview_build is not None
    assert dialog._preview_build.crawl.source_rows[1][2]=='Revised first'
    assert dialog._preview_build.crawl.source_rows[2][2]=='Second'
    assert project.rows==old
    assert dialog.table.currentRow()==1
    assert window.preview_stack.currentWidget() is dialog.review_preview
    assert dialog.review_preview.view.review_boxes
    assert dialog.apply_one.text()=='Apply change'
    dialog.apply_one.click()
    assert dialog.accepted_changes()==found
    assert dialog.table.item(1,0).text().startswith('Applied')
    green=dialog.table.item(1,2).background().color()
    assert green.green()>green.red()
    dialog.reject_one.click()
    assert dialog.table.item(1,0).text().startswith('Rejected')
    red=dialog.table.item(1,2).background().color()
    assert red.red()>red.green()
    assert dialog.accepted_changes()==found[:1]
    dialog.reject();assert project.rows==old
    assert window.preview_stack.currentWidget() is window.preview
    window._unsaved=False;window.close()


def test_cell_move_is_one_review_decision_with_an_occupied_destination():
    from PySide6.QtCore import Qt
    from crawl.changes import apply, source_diff
    app=QApplication.instance() or QApplication([])
    old=[('','SPECIAL THANKS',''),('GROUP','', 'ALEX'),('PERSON','','BLAIR')]
    new=[old[0],('GROUP','','BLAIR'),('PERSON','','')]
    found=source_diff(old,new)
    dialog=ChangeDialog(found,'Revision',current_rows=old,incoming_rows=new)
    assert dialog.table.rowCount()==1
    assert 'D3 to D2' in dialog.detail_note.text()
    assert 'ALEX' in dialog.detail_note.text()
    assert apply(old,dialog.accepted_changes())[0]==list(map(list,new))
    dialog.table.item(0,0).setCheckState(Qt.Unchecked)
    assert apply(old,dialog.accepted_changes())[0]==list(map(list,old))
    dialog.close()


def test_cell_moves_apply_independently_or_in_any_order():
    from crawl.changes import apply, source_diff
    old=[(role,'',name) for role,name in zip('ABCDE','pqrst')]
    new=[(role,'',name) for role,name in zip('ABCDE',['r','s','t','p',''])]
    for found in (source_diff(old,new),diff(old,old,new)):
        assert len(found)==4 and all(c.kind=='cell_move' for c in found)
        move=next(c for c in found if c.start==4)
        assert [row[2] for row in apply(old,[move])[0]]==['p','q','t','s','']
        assert apply(old,found[::-1])[0]==list(map(list,new))


def test_review_window_links_main_preview_before_any_decision():
    from PySide6.QtCore import QTimer
    from crawl.project import Project
    from crawl.ui.main_window import MainWindow
    from crawl.changes import source_diff
    app=QApplication.instance() or QApplication([])
    old=[['Lead','','First'],['Friend','','Second']]
    new=[['Lead','','Edited first'],['Friend','','Edited second']]
    window=MainWindow(Project(rows=old))
    window._debounce.stop()
    dialog=ChangeDialog(source_diff(old,new),'Revision',window,old,new)
    observed=[]
    def inspect():
        if dialog._preview_build is None:
            QTimer.singleShot(25,inspect)
            return
        initial_frame=dialog.review_preview.slider.value()
        dialog.apply_one.click()
        observed.append((dialog.isModal(),window.preview_stack.currentWidget() is dialog.review_preview,
                         dialog.review_preview.heading.text(),bool(dialog.review_preview.view.review_boxes),
                         dialog.review_preview.slider.value()!=initial_frame))
        dialog.reject()
    QTimer.singleShot(0,inspect)
    timeout=QTimer(dialog)
    timeout.setSingleShot(True)
    timeout.timeout.connect(dialog.reject)
    timeout.start(5000)
    assert dialog.exec()==ChangeDialog.Rejected
    timeout.stop()
    assert observed==[(False,True,'Revision preview  |  D2',True,True)]
    assert window.preview_stack.currentWidget() is window.preview and window.project.rows==old
    window._unsaved=False
    window.close()
