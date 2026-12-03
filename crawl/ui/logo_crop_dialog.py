"""Source-pixel cropping saved with the logo assignment."""
from PIL import Image, ImageChops
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QDialog, QVBoxLayout, QFormLayout, QLabel, QDialogButtonBox
from .widgets import _spin
from .. import logos


class LogoCropDialog(QDialog):
    def __init__(self,path,settings,parent=None):
        super().__init__(parent)
        self.setWindowTitle("Crop logo")
        with Image.open(path) as source:
            self.image=source.convert("RGBA")
        self.width,self.height=self.image.size
        self.settings=settings
        layout=QVBoxLayout(self)
        note=QLabel("Trim each edge in source-image pixels. The preview shows the retained artwork.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.preview=QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setFixedSize(560,340)
        self.preview.setStyleSheet("background: black")
        layout.addWidget(self.preview)
        form=QFormLayout()
        self.edges={}
        box=logos.ink_box(path,crop=settings.get("crop")) if settings.get("crop") else (0,0,self.width,self.height)
        margins=(box[0],box[1],self.width-box[2],self.height-box[3])
        for (label,limit),value in zip([("Left",self.width),("Top",self.height),("Right",self.width),("Bottom",self.height)],margins):
            control=_spin(0,limit-1," px")
            control.setValue(value)
            self.edges[label]=control
            form.addRow(label,control)
        layout.addLayout(form)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Apply crop")
        reset=buttons.addButton("Reset crop",QDialogButtonBox.ResetRole)
        reset.clicked.connect(self.reset_crop)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for control in self.edges.values():
            control.valueChanged.connect(self.refresh)
        self.refresh()

    def crop_box(self):
        left,top,right,bottom=[self.edges[key].value() for key in ("Left","Top","Right","Bottom")]
        return [left,top,self.width-right,self.height-bottom] if any((left,top,right,bottom)) else None

    def reset_crop(self):
        for control in self.edges.values():
            control.blockSignals(True)
            control.setValue(0)
            control.blockSignals(False)
        self.refresh()

    def refresh(self):
        for first,second,limit in (("Left","Right",self.width),("Top","Bottom",self.height)):
            self.edges[first].setMaximum(limit-1-self.edges[second].value())
            self.edges[second].setMaximum(limit-1-self.edges[first].value())
        image=self.image.crop(self.crop_box() or (0,0,self.width,self.height))
        if self.settings.get("invert"):
            r,g,b,a=image.split()
            image=Image.merge("RGBA",(*ImageChops.invert(Image.merge("RGB",(r,g,b))).split(),a))
        image=logos.apply_levels(image,self.settings.get("black",0)/100,self.settings.get("white",100)/100)
        if self.settings.get("mode")=="grayscale":
            gray=image.convert("L")
            image=Image.merge("RGBA",(gray,gray,gray,image.getchannel("A")))
        image.thumbnail((550,330),Image.Resampling.LANCZOS)
        qimage=QImage(image.tobytes(),image.width,image.height,image.width*4,QImage.Format_RGBA8888).copy()
        self.preview.setPixmap(QPixmap.fromImage(qimage))
