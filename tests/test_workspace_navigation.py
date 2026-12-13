from PySide6.QtWidgets import QWidget,QVBoxLayout,QTabWidget
from crawl.project import Project,crawl_from_rows
from crawl.ui.sheet_editor import SheetEditor
from crawl.ui.workspace_navigation import WorkspaceNavigation,StyleDisclosure
from crawl.ui.widgets import StyleEditor


def test_navigation_jumps_to_source_row_without_changing_project():
    class Window:
        def seek_row(self,row):self.seek=row
    window=Window();window.project=Project(rows=[['','CAST',''],['Role','','Avery Morgan'],
          ['','',''],['','SPECIAL THANKS',''],['[Logo: A]','','']])
    window.sheet_editor=SheetEditor(window.project);window.sheet_editor.load(window.project.rows)
    nav=WorkspaceNavigation(window)
    nav.refresh(crawl_from_rows(window.project,window.project.rows))
    assert nav.sections.count()==3
    nav.jump(1)
    assert window.sheet_editor.table.currentRow()==3 and window.seek==4
    nav.jump(2)
    assert nav.logos.isHidden() is False and nav.format.isHidden()
    assert not window.project.cell_formats
    window.sheet_editor.close();nav.close()


def test_collapsed_styles_keep_controls_and_update_summary():
    p=Project();editor=StyleEditor('Names',p.look.name)
    disclosure=StyleDisclosure(editor)
    assert editor.isHidden()
    disclosure.button.setChecked(True)
    assert not editor.isHidden()
    editor.size.setValue(72)
    assert p.look.name.size==72 and '72 px' in disclosure.button.text()
    disclosure.button.setChecked(False)
    assert editor.isHidden() and p.look.name.size==72
    disclosure.close()


def test_toolbar_fits_empty_and_narrow_credits_pane(qt_application_lifetime):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QAbstractButton
    project = Project()
    editor = SheetEditor(project)
    nav = WorkspaceNavigation(SimpleNamespace(project=project, sheet_editor=editor))
    assert nav.logos.isHidden() and not nav.format.isEnabled()
    pane = QWidget()
    pane.setMinimumWidth(440)
    layout = QVBoxLayout(pane)
    layout.setContentsMargins(0,0,0,0)
    layout.addWidget(nav)
    layout.addStretch()
    pane.show()
    for width in (619, 440, 800):
        pane.resize(width, 170)
        for _ in range(3):
            qt_application_lifetime.processEvents()
        for button in nav.findChildren(QAbstractButton):
            if button.isVisible():
                assert button.width() >= button.sizeHint().width()
                assert nav.rect().contains(button.geometry())
    pane.close()
    editor.close()
