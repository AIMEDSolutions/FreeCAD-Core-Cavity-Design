# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 Zaki ur Rahman

"""Panels shown in their own window, which can be moved anywhere and resized.

The window does not block FreeCAD, so the user can pick and turn the view while
it is open. One window is open at a time. Its place and size are remembered.
"""
import FreeCAD as App
import FreeCADGui as Gui

try:
    from PySide import QtWidgets
except ImportError:
    from PySide import QtGui as QtWidgets
from PySide import QtCore, QtGui

current = None


def memory():
    return App.ParamGet("User parameter:BaseApp/Preferences/Mod/MoldDesign/Windows")


def check_free():
    """Raise when another dialog is open."""
    if current is not None:
        current.raise_()
        current.activateWindow()
        raise ValueError("Close the '%s' window first." % current.windowTitle())
    if Gui.Control.activeDialog():
        raise ValueError("Close the open task panel first.")


class Window(QtWidgets.QDialog):
    def __init__(self, panel):
        QtWidgets.QDialog.__init__(self, Gui.getMainWindow())
        self.panel, self.done_already = panel, False
        self.key = panel.__class__.__name__
        self.setWindowTitle(panel.form.windowTitle())
        self.setModal(False)
        self.setSizeGripEnabled(True)
        lay = QtWidgets.QVBoxLayout(self)
        area = self.area = QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QtWidgets.QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        area.setWidget(panel.form)
        area.setMinimumWidth(panel.form.minimumSizeHint().width() + 24)
        lay.addWidget(area)
        if hasattr(panel, "hint"):
            lay.addWidget(panel.hint)
        kind = QtWidgets.QDialogButtonBox
        self.buttons = kind(kind.Ok | kind.Cancel)
        self.buttons.accepted.connect(lambda: self.panel.accept())
        self.buttons.rejected.connect(self.reject)
        if hasattr(panel, "preview"):
            preview = self.buttons.addButton("Preview", kind.ActionRole)
            preview.clicked.connect(lambda *_: self.panel.preview())
        lay.addWidget(self.buttons)
        for button in self.findChildren(QtWidgets.QPushButton):
            button.setAutoDefault(False)  # Enter in a number must not press OK
            button.setDefault(False)
        self.place()
        App.addDocumentObserver(self)

    # Place and size ------------------------------------------------------

    def place(self):
        want = self.panel.form.sizeHint()
        w, h = max(want.width() + 60, 340), want.height() + 130
        main = Gui.getMainWindow().geometry()
        x, y = main.x() + 60, main.y() + 140
        text = memory().GetString(self.key, "")
        last = memory().GetString("Last", "")
        try:
            if text:
                x, y, w, h = [int(v) for v in text.split()]
            elif last:
                x, y = [int(v) for v in last.split()[:2]]
        except ValueError:
            pass
        areas = [s.availableGeometry() for s in QtGui.QGuiApplication.screens()]
        box = [a for a in areas if a.adjusted(-20, -5, -80, -60).contains(x, y)]
        if not box:  # its screen is no longer connected
            box = areas[:1]
            x, y = box[0].x() + 60, box[0].y() + 100
        w, h = min(w, box[0].width() - 20), min(h, box[0].height() - 60)
        if not text:
            y = max(box[0].y() + 10, min(y, box[0].bottom() - h - 50))
        self.resize(w, h)
        self.move(x, y)

    def fit(self):
        """Grow when more rows are shown, so that nothing needs scrolling."""
        if self.done_already:
            return
        self.area.setMinimumWidth(self.panel.form.minimumSizeHint().width() + 24)
        more = self.panel.form.sizeHint().height() - self.area.viewport().height()
        screen = self.screen().availableGeometry()
        room = screen.bottom() - 10 - self.frameGeometry().bottom()
        if more > 0:
            if more > room:
                up = min(more - room, max(self.y() - screen.y() - 10, 0))
                self.move(self.x(), self.y() - up)
                room += up
            self.resize(self.width(), self.height() + max(min(more, room), 0))

    def remember(self):
        text = "%d %d %d %d" % (self.x(), self.y(), self.width(), self.height())
        memory().SetString(self.key, text)
        memory().SetString("Last", text)

    # Closing -------------------------------------------------------------

    def reject(self):  # Cancel, Esc
        if not self.done_already:
            self.panel.reject()

    def closeEvent(self, event):  # the X button
        self.reject()
        event.accept()

    def finish(self):
        """Called by the panel when it has finished."""
        global current
        if self.done_already:
            return
        self.done_already = True
        self.remember()
        App.removeDocumentObserver(self)
        if current is self:
            current = None
        self.hide()
        self.deleteLater()

    # FreeCAD tells what happens while the window is open -------------------

    def slotDeletedDocument(self, doc):
        if doc.Name == self.panel.doc_name:
            self.panel.abandon()

    def slotDeletedObject(self, obj):
        if obj.Document is not None and obj.Document.Name == self.panel.doc_name:
            self.panel.forget(obj)


def show(panel):
    global current
    current = Window(panel)
    panel.window = current
    current.show()
    QtCore.QTimer.singleShot(0, current.fit)


def finish(panel):
    window = getattr(panel, "window", None)
    if window is not None:
        window.finish()
