"""One review surface for export settings and navigable project findings."""
import os
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QTreeWidget, QTreeWidgetItem, QHBoxLayout, QPushButton
from .. import text


class PreexportReview(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle('Review export')
        self.resize(820,540)
        self.window=window
        project,build=window.project,window.build
        layout=QVBoxLayout(self)
        summary=QLabel(f'{project.look.width} × {project.look.height} · {project.timing.fps:g} fps · {project.codec}\n'
                      f'Duration: {build.solution.timecode} · Alpha: {"on" if project.alpha else "off"}\n'
                      f'Destination: {project.output_dir or "Choose a folder when exporting"}')
        summary.setWordWrap(True);layout.addWidget(summary)
        self.findings=QTreeWidget();self.findings.setHeaderLabels(['Level','Location','Check'])
        layout.addWidget(self.findings,1)
        self.rows=[]
        for finding in build.findings:
            self.rows.append(finding.row)
            self.findings.addTopLevelItem(QTreeWidgetItem([finding.severity.capitalize(),f'Row {finding.row}',finding.message]))
        for warning in build.warnings:
            self.rows.append(0);self.findings.addTopLevelItem(QTreeWidgetItem(['Warning','Timing',warning]))
        missing=text.check_fonts(project.look.styles())
        for message in missing:
            self.rows.append(0);self.findings.addTopLevelItem(QTreeWidgetItem(['Error','Fonts',message]))
        for label,path in project.logos.items():
            if path and not os.path.isfile(path):
                row=next((item.row for item in build.layout.logos if item.label==label),0)
                self.rows.append(row);self.findings.addTopLevelItem(QTreeWidgetItem(['Error','Logo',f'{label}: artwork file is missing']))
        if not self.rows:
            self.findings.addTopLevelItem(QTreeWidgetItem(['Ready','','No outstanding findings.']))
        self.findings.setColumnWidth(0,80);self.findings.setColumnWidth(1,100)
        self.findings.itemDoubleClicked.connect(lambda *_:self.show_selected())
        actions=QHBoxLayout()
        show=QPushButton('Show selected location');show.clicked.connect(self.show_selected);actions.addWidget(show)
        settings=QPushButton('Export settings');settings.clicked.connect(self.show_settings);actions.addWidget(settings)
        actions.addStretch(1)
        cancel=QPushButton('Cancel');cancel.clicked.connect(self.reject);actions.addWidget(cancel)
        export=QPushButton('Export');export.clicked.connect(self.accept);export.setEnabled(not missing);actions.addWidget(export)
        layout.addLayout(actions)

    def show_selected(self):
        index=self.findings.indexOfTopLevelItem(self.findings.currentItem())
        if 0<=index<len(self.rows) and self.rows[index]>0:
            self.reject();self.window.jump_to_finding(self.rows[index])

    def show_settings(self):
        self.reject()
        self.window.tabs.setCurrentWidget(self.window.output_panel)
