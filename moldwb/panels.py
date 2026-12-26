# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 Zaki ur Rahman

"""Dialogs: start the command first, then pick while its window is open.

The same panel creates a feature and edits it again after a double-click.
Nothing is rebuilt until OK or Preview is clicked.
"""
import json
import math
import os

import FreeCAD as App
import FreeCADGui as Gui

try:
    from PySide import QtWidgets
except ImportError:
    from PySide import QtGui as QtWidgets
from PySide import QtCore, QtGui

from . import features as ft, files, geometry as geo, logic, windows

AXES = {"+X": (1, 0, 0), "-X": (-1, 0, 0), "+Y": (0, 1, 0), "-Y": (0, -1, 0),
        "+Z": (0, 0, 1), "-Z": (0, 0, -1)}


def tell(text, title="Core Cavity Design"):
    QtWidgets.QMessageBox.information(Gui.getMainWindow(), title, text)


def confirm(text, title="Core Cavity Design"):
    box = QtWidgets.QMessageBox
    return box.question(Gui.getMainWindow(), title, text,
                        box.Yes | box.No) == box.Yes


# ---------------------------------------------------------------- fields

class Number:
    def __init__(self, name, label, default=0.0, low=-1e5, high=1e5,
                 decimals=3, suffix=" mm"):
        self.name, self.label, self.default = name, label, default
        self.widget = box = QtWidgets.QDoubleSpinBox()
        box.setDecimals(decimals)
        box.setRange(low, high)
        box.setSuffix(suffix)

    def get(self):
        return self.widget.value()

    def set(self, value):
        self.widget.setValue(float(getattr(value, "Value", value)))


class Choice:
    def __init__(self, name, label, items, default=None):
        items = list(items)
        self.name, self.label = name, label
        self.default = items[0] if default is None else default
        self.widget = QtWidgets.QComboBox()
        self.widget.addItems(items)

    def get(self):
        return self.widget.currentText()

    def set(self, value):
        self.widget.setCurrentText(str(value))


class Check:
    def __init__(self, name, label, default=True):
        self.name, self.label, self.default = name, label, default
        self.widget = QtWidgets.QCheckBox()

    def get(self):
        return self.widget.isChecked()

    def set(self, value):
        self.widget.setChecked(bool(value))


class Direction:
    """An axis from a list, or any direction typed as X, Y, Z."""

    def __init__(self, name, label, default=(1, 0, 0)):
        self.name, self.label = name, label
        self.default = App.Vector(*default)
        self.widget = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(self.widget)
        lay.setContentsMargins(0, 0, 0, 0)
        self.combo = QtWidgets.QComboBox()
        self.combo.addItems(list(AXES) + ["Custom"])
        lay.addWidget(self.combo)
        row = QtWidgets.QHBoxLayout()
        self.xyz = []
        for axis in "XYZ":
            box = QtWidgets.QDoubleSpinBox()
            box.setDecimals(4)
            box.setRange(-1000, 1000)
            box.setPrefix(axis + " ")
            row.addWidget(box)
            self.xyz.append(box)
        lay.addLayout(row)
        self.combo.currentTextChanged.connect(self.changed)

    def changed(self, text):
        for box in self.xyz:
            box.setEnabled(text == "Custom")
        if text in AXES:
            for box, value in zip(self.xyz, AXES[text]):
                box.setValue(value)

    def get(self):
        text = self.combo.currentText()
        if text in AXES:
            return App.Vector(*AXES[text])
        return geo.unit(App.Vector(*[b.value() for b in self.xyz]))

    def set(self, value):
        for text, axis in AXES.items():
            if (App.Vector(*axis) - value).Length < 1e-6:
                self.combo.setCurrentText(text)
                self.changed(text)
                return
        self.combo.setCurrentText("Custom")
        self.changed("Custom")
        for box, v in zip(self.xyz, (value.x, value.y, value.z)):
            box.setValue(v)


class Folder:
    def __init__(self, name, label, default=""):
        self.name, self.label, self.default = name, label, default
        self.widget = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(self.widget)
        row.setContentsMargins(0, 0, 0, 0)
        self.edit = QtWidgets.QLineEdit()
        button = QtWidgets.QPushButton("...")
        button.clicked.connect(self.browse)
        row.addWidget(self.edit)
        row.addWidget(button)

    def browse(self, *_):
        path = QtWidgets.QFileDialog.getExistingDirectory(
            Gui.getMainWindow(), self.label, self.edit.text())
        if path:
            self.edit.setText(path)

    def get(self):
        return self.edit.text().strip()

    def set(self, value):
        self.edit.setText(value)


class Text:
    def __init__(self, name, label, default=""):
        self.name, self.label, self.default = name, label, default
        self.widget = QtWidgets.QLineEdit()

    def get(self):
        return self.widget.text().strip()

    def set(self, value):
        self.widget.setText(value)


class BlockFile:
    """Chooses the file of a workpiece and reads it at once."""

    def __init__(self, name, label):
        self.name, self.label, self.default = name, label, ""
        self.path, self.object, self.shape = "", "", None
        self.widget = QtWidgets.QPushButton()
        self.widget.clicked.connect(self.browse)

    def browse(self, *_):
        from . import commands
        try:
            source = commands.choose_source(
                "Workpiece file", "This is the mold file itself. Save the "
                "workpiece in a file of its own.")
            if source:
                shape = files.load_block(source[0], source[1])
                self.set(os.path.abspath(source[0]))
                self.object, self.shape = source[1], shape
        except Exception as exc:
            tell(str(exc), "Workpiece file")

    def get(self):
        return self.path

    def set(self, value):
        self.path = value
        self.widget.setText(os.path.basename(value.replace("\\", "/"))
                            or "Choose file...")


# ---------------------------------------------------------------- picker

def has_solids(obj):
    return bool(obj.Shape.Solids)


def has_faces(obj):
    return bool(obj.Shape.Faces)


def has_loop(obj):
    try:
        return bool(geo.main_wire(obj.Shape))
    except Exception:
        return False


class Pick:
    """A list that fills while the user clicks in the 3D view or the tree."""

    def __init__(self, name, label, kind, low=1, high=0, accept=None,
                 planes=False):
        self.name, self.label, self.kind = name, label, kind
        self.planes = planes  # origin and datum planes may be picked too
        self.low, self.high, self.accept = low, high, accept
        self.items = []
        self.button = self.list = None

    def add(self, obj, sub):
        """Add a pick, or remove it when picked again. Returns a hint."""
        if self.planes and ft.is_plane(obj):
            return self.add_items([(obj, "")])
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            return "This object has no geometry."
        if self.kind == "Object":
            parent = obj.getParentGeoFeatureGroup()
            if parent is not None and parent.isDerivedFrom("PartDesign::Body"):
                obj = parent
            if self.accept and not self.accept(obj):
                return "This object does not fit here."
            new = [(obj, "")]
        elif sub.startswith(self.kind):
            new = [(obj, sub)]
        elif not sub and self.kind == "Edge" and 0 < len(shape.Edges) <= 4 \
                and not any(o is obj or o.Name == obj.Name for o, _ in self.items):
            new = [(obj, "Edge%d" % (i + 1)) for i in range(len(shape.Edges))]
        else:
            return "Pick %s %s here." % ("an" if self.kind == "Edge" else "a",
                                         self.kind.lower())
        return self.add_items(new)

    def add_group(self, obj, subs):
        """Add a whole loop, or remove it when all of it is in the list."""
        missing = [(obj, s) for s in subs if self.index(obj, s) is None]
        return self.add_items(missing or [(obj, s) for s in subs])

    def add_items(self, new):
        for item in new:
            i = self.index(*item)
            if i is not None:
                del self.items[i]
            elif self.high == 1:
                self.items = [item]
            elif self.high and len(self.items) >= self.high:
                return "At most %d here. Remove one first." % self.high
            else:
                self.items.append(item)
        return ""

    def index(self, obj, sub):
        for i, (o, s) in enumerate(self.items):
            if o.Name == obj.Name and s == sub:
                return i
        return None

    def get(self):
        if len(self.items) < self.low:
            raise ValueError("%s: pick at least %d." % (self.label, self.low))
        if self.kind != "Object":
            return [(o, (s,)) for o, s in self.items]
        objs = [o for o, _ in self.items]
        return (objs[0] if objs else None) if self.high == 1 else objs

    def set(self, value):
        if self.kind != "Object":
            self.items = files.flat(value or [])
        elif isinstance(value, (list, tuple)):
            self.items = [(o, "") for o in value]
        else:
            self.items = [(value, "")] if value is not None else []


# ----------------------------------------------------------- shared tools

def latest(doc, *kinds):
    for obj in reversed(doc.Objects):
        if ft.kind(obj) in kinds:
            return obj
    return None


def all_of(doc, *kinds):
    return [o for o in doc.Objects if ft.kind(o) in kinds]


def separation(doc):
    obj = latest(doc, "Separate")
    if obj is None:
        raise ValueError("First run Separate Core and Cavity.")
    return obj


def workpiece(doc):
    obj = latest(doc, "Workpiece")
    if obj is None:
        raise ValueError("First create the Workpiece.")
    return obj


def newest_part(doc):
    for obj in reversed(doc.Objects):
        if hasattr(obj, "MoldImport"):
            return obj
    return None


def snapshot(obj):
    out = {}
    for _, name, _, _ in obj.Proxy.props:
        value = getattr(obj, name)
        if hasattr(value, "isNull") and value.isNull():
            continue  # no shape to bring back
        out[name] = App.Vector(value) if isinstance(value, App.Vector) else value
    return out


def restore(obj, values):
    for name, value in values.items():
        setattr(obj, name, value)


def failure(obj):
    if obj.Proxy.error:
        return obj.Proxy.error
    return "" if obj.isValid() else obj.Label + " could not be built."


def remove(doc, names):
    for name in names:
        if doc.getObject(name) is not None:
            doc.removeObject(name)


# ----------------------------------------------------------------- panel

REACH = ["One edge", "Tangent edges", "Complete loop"]


class FeaturePanel:
    cls = None
    title = ""
    help = ""

    def __init__(self, doc, objs=()):
        self.doc, self.objs, self.new = doc, list(objs), not objs
        self.doc_name, self.window = doc.Name, None
        self.busy = self.closed = self.previewed = self.working = False
        self.active = None
        self.extra = []  # further features that belong to objs
        self.prepare()
        self.fields, self.picks = self.make_fields(), self.make_picks()
        self.before = [snapshot(o) for o in self.objs]
        self.build_form()
        self.load()
        self.wire()
        self.visible = {}
        show, hide = self.view()
        for p in self.picks:
            show = list(show) + [o for o, _ in p.items]
        for obj, state in [(o, False) for o in hide] + [(o, True) for o in show]:
            self.visible.setdefault(obj.Name, obj.ViewObject.Visibility)
            obj.ViewObject.Visibility = state
        Gui.Selection.clearSelection()
        Gui.Selection.addObserver(self)
        if self.picks:
            self.activate(self.picks[0])
            self.sync()

    # What each feature defines ------------------------------------------

    def prepare(self):
        """Find the inputs, or raise ValueError when something is missing."""

    def make_fields(self):
        return []

    def make_picks(self):
        return []

    def fixed(self):
        """Values that are set only when the feature is created."""
        return {}

    def load(self):
        if self.new:
            for f in self.fields:
                f.set(f.default)
            return
        for item in self.fields + self.picks:
            if hasattr(self.objs[0], item.name):
                item.set(getattr(self.objs[0], item.name))

    def wire(self):
        """Connect fields that depend on each other."""

    def values(self):
        return {item.name: item.get() for item in self.picks + self.fields}

    def values_for(self, index, values):
        """Values of one feature, when the panel makes several."""
        return values

    def field(self, name):
        return [f for f in self.fields if f.name == name][0]

    def view(self):
        """(objects to show, objects to hide) while the panel is open."""
        return [], []

    def make(self):
        return [ft.create(self.doc, self.cls, self.title, **self.fixed())]

    def style(self):
        """Colours of a new feature."""

    def finish(self):
        """Extra work after OK."""

    def hide_after(self):
        return []

    # Form ----------------------------------------------------------------

    def build_form(self):
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle(self.title)
        lay = QtWidgets.QFormLayout(self.form)
        lay.setFieldGrowthPolicy(QtWidgets.QFormLayout.ExpandingFieldsGrow)
        self.reach = None
        if self.help:
            text = QtWidgets.QLabel(self.help)
            text.setWordWrap(True)
            lay.addRow(text)
        for p in self.picks:
            p.button = QtWidgets.QPushButton(p.label)
            p.button.setCheckable(True)
            p.button.clicked.connect(lambda *_, p=p: self.activate(p))
            p.list = QtWidgets.QListWidget()
            p.list.setMaximumHeight(60 if p.high == 1 else 130)
            drop = QtWidgets.QPushButton("Remove marked")
            drop.clicked.connect(lambda *_, p=p: self.drop(p))
            clear = QtWidgets.QPushButton("Clear")
            clear.clicked.connect(lambda *_, p=p: self.clear(p))
            p.row = QtWidgets.QWidget()
            row = QtWidgets.QHBoxLayout(p.row)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(drop)
            row.addWidget(clear)
            lay.addRow(p.button)
            if p.kind == "Edge" and self.reach is None:
                self.reach = QtWidgets.QComboBox()
                self.reach.addItems(REACH)
                self.reach.setToolTip("What one click on an edge selects")
                self.reach_label = QtWidgets.QLabel("One click takes")
                lay.addRow(self.reach_label, self.reach)
            lay.addRow(p.list)
            lay.addRow(p.row)
        for f in self.fields:
            lay.addRow(f.label, f.widget)
        self.hint = QtWidgets.QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setMinimumHeight(self.hint.fontMetrics().height() * 2)

    def show_fields(self, names, shown):
        for f in self.fields:
            if f.name in names:
                f.widget.setVisible(shown)
                label = self.form.layout().labelForField(f.widget)
                if label is not None:
                    label.setVisible(shown)
        self.fit()

    def fit(self):
        if self.window is not None:
            QtCore.QTimer.singleShot(0, self.window.fit)

    def show_pick(self, pick, shown):
        for widget in (pick.button, pick.list, pick.row):
            widget.setVisible(shown)
        if pick.kind == "Edge" and self.reach is not None:
            self.reach.setVisible(shown)
            self.reach_label.setVisible(shown)
        self.fit()

    def refresh(self):
        for p in self.picks:
            p.list.clear()
            p.list.addItems(["%s  %s" % (o.Label, s) if s else o.Label
                             for o, s in p.items])
            p.button.setChecked(p is self.active)
            p.button.setText(("Picking: " if p is self.active else "Click to pick: ")
                             + p.label)

    def activate(self, pick):
        self.active = pick
        self.refresh()

    def drop(self, pick):
        row = pick.list.currentRow()
        if 0 <= row < len(pick.items):
            del pick.items[row]
        self.activate(pick)
        self.sync()

    def clear(self, pick):
        pick.items = []
        self.activate(pick)
        self.sync()

    # Selection observer --------------------------------------------------

    def addSelection(self, doc, name, sub="", pnt=None):
        if not self.busy and doc == self.doc.Name:
            QtCore.QTimer.singleShot(0, lambda: self.pick(name, sub))

    def removeSelection(self, doc, name, sub=""):
        if not self.busy and doc == self.doc.Name:
            QtCore.QTimer.singleShot(0, lambda: self.unpick(name, sub))

    def pick(self, name, sub):
        if self.closed or self.active is None:
            return
        obj = self.doc.getObject(name)
        if obj is None:
            return
        own = {o.Name for o in self.objs}
        if obj.Name in own or own & {o.Name for o in obj.OutListRecursive}:
            text = "This object is built from the feature you are editing."
        elif self.active.kind == "Edge":
            text = self.pick_edges(obj, sub.split(".")[-1])
        else:
            text = self.active.add(obj, sub.split(".")[-1])
        self.hint.setText(text)
        if not text and self.active.high == 1 and self.active.items:
            later = [p for p in self.picks[self.picks.index(self.active) + 1:]
                     if not p.items]
            if later:
                self.active = later[0]
        self.refresh()
        self.sync()

    def pick_edges(self, obj, sub):
        """One edge, its smooth chain, a complete loop, or a loop of a face."""
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            return "This object has no geometry."
        if sub.startswith("Face"):
            options = geo.face_loops(shape, shape.getElement(sub))
        elif sub.startswith("Edge") and self.reach.currentText() != REACH[0]:
            start = int(sub[4:]) - 1
            if self.reach.currentText() == REACH[1]:
                options = [("", geo.tangent_chain(shape, start))]
            else:
                options = geo.loops_through(shape, start)
                if not options:
                    return "No closed loop uses this edge."
        else:
            return self.active.add(obj, sub)
        options = [(text, ["Edge%d" % (i + 1) for i in numbers])
                   for text, numbers in options]
        if len(options) > 1:
            options = self.choose_loop(obj, options)
        for _, names in options:
            text = self.active.add_group(obj, names)
            if text:
                return text
        return ""

    def choose_loop(self, obj, options):
        """Menu at the mouse; the loop under the mouse is highlighted."""
        menu = QtWidgets.QMenu(self.window or Gui.getMainWindow())
        every = sorted({n for _, names in options for n in names})
        rows = options + ([("All of them", every)] if len(options) > 1 else [])
        actions = []

        def light(names):
            self.busy = True
            try:
                Gui.Selection.clearSelection()
                for name in names:
                    Gui.Selection.addSelection(obj, name)
            finally:
                self.busy = False
        for text, names in rows:
            action = menu.addAction(text)
            action.hovered.connect(lambda names=names: light(names))
            actions.append(action)
        run = getattr(menu, "exec_", None) or menu.exec
        got = run(QtGui.QCursor.pos())
        hits = [row for action, row in zip(actions, rows) if action is got
                or action == got]
        return hits[:1]

    def unpick(self, name, sub):
        if self.closed:
            return
        for p in self.picks:
            p.items = [(o, s) for o, s in p.items
                       if not (o.Name == name and s == sub.split(".")[-1])]
        self.refresh()

    def sync(self):
        """Highlight every pick in the 3D view."""
        self.busy = True
        try:
            Gui.Selection.clearSelection()
            for p in self.picks:
                for obj, sub in p.items:
                    if sub:
                        Gui.Selection.addSelection(obj, sub)
                    else:
                        Gui.Selection.addSelection(obj)
        finally:
            self.busy = False

    # Apply ---------------------------------------------------------------

    remake = False  # make new features again when a setting changes

    def before_apply(self):
        """Work that needs the state before the change."""

    def apply(self):
        self.working = True
        try:
            if self.remake and self.new and self.objs:
                remove(self.doc, [o.Name for o in self.extra + self.objs])
                self.objs, self.extra = [], []
            self.build()
        finally:
            self.working = False

    def build(self):
        values = self.values()
        if not self.previewed:
            self.before_apply()
        created = not self.objs
        old = set(o.Name for o in self.doc.Objects)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        self.doc.openTransaction(self.title)
        try:
            if created:
                self.objs = self.make()
            for i, obj in enumerate(self.objs):
                restore(obj, self.values_for(i, values))
            self.doc.recompute()
            errors = [e for e in map(failure, self.objs + self.extra) if e]
            if errors:
                raise ValueError(errors[0])
            if created:
                self.style()
            self.doc.commitTransaction()
        except Exception:
            self.doc.abortTransaction()
            if created:
                remove(self.doc, [o.Name for o in self.doc.Objects
                                  if o.Name not in old])
                self.objs, self.extra = [], []
            else:
                self.undo()
            raise
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.previewed = True

    def undo(self):
        for obj, values in zip(self.objs, self.before):
            restore(obj, values)
        self.doc.recompute()

    def preview(self):
        try:
            self.apply()
            self.hint.setText("Preview is up to date.")
        except Exception as exc:
            self.hint.setText(str(exc))

    def accept(self):
        try:
            self.apply()
        except Exception as exc:
            App.Console.PrintError("Core Cavity Design: %s\n" % exc)
            tell(str(exc), self.title)
            return False
        self.close()
        for obj in self.hide_after() if self.new else []:
            obj.ViewObject.Visibility = False
        try:
            self.finish()
        except Exception as exc:
            App.Console.PrintError("Core Cavity Design: %s\n" % exc)
            tell(str(exc), self.title)
        notes = files.problems(self.doc)
        if notes:
            tell("These features need attention:\n\n- " + "\n- ".join(notes),
                 self.title)
        return True

    def reject(self):
        if self.closed:
            return True
        self.working = True
        self.close()
        if self.previewed and self.new:
            remove(self.doc, [o.Name for o in reversed(self.objs + self.extra)])
            self.doc.recompute()
        elif self.previewed:
            self.undo()
        return True

    def close(self):
        self.closed = True
        Gui.Selection.removeObserver(self)
        Gui.Selection.clearSelection()
        for name, state in self.visible.items():
            obj = self.doc.getObject(name)
            if obj is not None:
                obj.ViewObject.Visibility = state
        windows.finish(self)

    def forget(self, obj):
        """An object is being deleted while the window is open."""
        if self.working or self.closed:
            return
        inputs = [getattr(self, "sep", None), getattr(self, "block", None)]
        names = {o.Name for o in inputs if o is not None}
        if not self.new:
            names |= {o.Name for o in self.objs}
        if obj.Name in names:
            self.abandon()
            return
        if obj.Name in {o.Name for o in self.objs + self.extra}:
            self.objs, self.extra, self.previewed = [], [], False
        for p in self.picks:
            p.items = [x for x in p.items if x[0].Name != obj.Name]
        self.refresh()

    def abandon(self):
        """The document or an input is gone: close without touching it."""
        if self.closed:
            return
        self.closed = True
        Gui.Selection.removeObserver(self)
        windows.finish(self)


# ------------------------------------------------------ part and surfaces

class ShrinkagePanel(FeaturePanel):
    cls, title = ft.Shrinkage, "Part with shrinkage"
    help = "1.2 % gives a scale of 1.012. The part changes once, when you click OK."

    def make_picks(self):
        return [Pick("Source", "Part", "Object", 1, 1, has_solids)]

    def make_fields(self):
        def pct(name, label):
            return Number(name, label, 0.5, -20, 20, 4, " %")
        return [Check("Uniform", "Same in X, Y and Z"), pct("ShrinkX", "Shrinkage X"),
                pct("ShrinkY", "Shrinkage Y"), pct("ShrinkZ", "Shrinkage Z"),
                Choice("Formula", "Scale", ["1 + S", "1 / (1 - S)"]),
                Choice("About", "Scale about", ["Origin", "Part centre"])]

    def load(self):
        FeaturePanel.load(self)
        if self.new:
            self.picks[0].set(newest_part(self.doc))
        else:
            zero = self.objs[0].Center.Length < 1e-9
            self.fields[5].set("Origin" if zero else "Part centre")

    def wire(self):
        same, x, y, z = [f.widget for f in self.fields[:4]]

        def follow(*_):
            for box in (y, z):
                box.setEnabled(not same.isChecked())
                if same.isChecked():
                    box.setValue(x.value())
        same.toggled.connect(follow)
        x.valueChanged.connect(follow)
        follow()

    def values(self):
        out = FeaturePanel.values(self)
        about = out.pop("About")
        out["Center"] = (App.Vector() if about == "Origin"
                         else App.Vector(out["Source"].Shape.BoundBox.Center))
        if out["Uniform"]:
            out["ShrinkY"] = out["ShrinkZ"] = out["ShrinkX"]
        return out

    def style(self):
        self.objs[0].Label = self.objs[0].Source.Label + " with shrinkage"

    def hide_after(self):
        return [self.objs[0].Source]

    def finish(self):
        """A second part of the mold needs a place beside the first one."""
        mine = self.objs[0].Name
        if self.new and any(o.Name != mine for o in final_parts(self.doc)):
            QtCore.QTimer.singleShot(0, lambda: start("Position"))


CHAIN = ("Shrinkage", "SplitPart", "Position")


def final_parts(doc):
    """Every part of the mold after shrinkage and positioning, oldest first."""
    used = {o.Source.Name for o in all_of(doc, *CHAIN) if o.Source is not None}
    return [o for o in doc.Objects
            if (ft.kind(o) in CHAIN or hasattr(o, "MoldImport"))
            and o.Name not in used]


def replace_input(doc, old, new):
    """Let layouts and separations that used a part use its new version."""
    seps = all_of(doc, "Separate")
    for sep in seps:
        sep.Proxy.remember_manual(sep)
    names, found = {o.Name for o in old}, False
    for user in all_of(doc, "Layout", "Separate"):
        if user.Name == new.Name:
            continue
        if ft.kind(user) == "Separate":
            if user.Source is not None and user.Source.Name in names:
                user.Source, found = new, True
        elif any(o.Name in names for o in user.Sources):
            user.Sources = [new if o.Name in names else o for o in user.Sources]
            found = True
    if found:
        doc.recompute()
        for block in all_of(doc, "Workpiece"):
            extend_run_offs(doc, block)
    return found


class PlacePanel(FeaturePanel):
    """Shared by the panels that move parts of a mold that may exist already."""

    def before_apply(self):
        for sep in all_of(self.doc, "Separate"):
            sep.Proxy.remember_manual(sep)

    def finish(self):
        if not self.new:
            for block in all_of(self.doc, "Workpiece"):
                extend_run_offs(self.doc, block)


class PositionPanel(PlacePanel):
    cls, title = ft.Position, "Position part"
    help = ("Turns a part and sets its distance from another part. Without the "
            "second part, it moves from where it is now.")

    def make_picks(self):
        return [Pick("Source", "Part to place", "Object", 1, 1, has_solids),
                Pick("Reference", "Measure from this part (optional)", "Object",
                     0, 1, has_solids)]

    def make_fields(self):
        def turn(axis):
            return Number("Turn" + axis, "Turn about " + axis, 0.0, -360, 360, 2,
                          " deg")
        return [Choice("Measure", "Distance is", ["Gap between parts",
                                                  "Centre to centre"]),
                Number("MoveX", "X", 30.0), Number("MoveY", "Y", 0.0),
                Choice("Level", "Height", ["Align bottoms", "Align tops",
                                           "Align centres", "Keep"]),
                Number("MoveZ", "Z, extra", 0.0),
                turn("X"), turn("Y"), turn("Z")]

    def load(self):
        FeaturePanel.load(self)
        if self.new:
            parts = final_parts(self.doc)
            free = [o for o in parts if ft.kind(o) != "Position"] or parts
            if free:
                self.picks[0].set(free[-1])
                others = [o for o in parts if o.Name != free[-1].Name]
                if others:
                    self.picks[1].set(others[-1])
                else:
                    self.field("MoveX").set(0.0)

    def refresh(self):
        FeaturePanel.refresh(self)
        self.show_fields(("Measure", "Level"), bool(self.picks[1].items))

    def values(self):
        out = FeaturePanel.values(self)
        a, b = out["Source"], out["Reference"]
        if b is not None:
            if a.Name == b.Name:
                raise ValueError("Pick two different parts.")
            if a.Name in {o.Name for o in b.OutListRecursive}:
                raise ValueError("'%s' is itself placed from '%s'. Pick another "
                                 "part." % (b.Label, a.Label))
        return out

    def preview(self):
        FeaturePanel.preview(self)
        if self.objs and self.hint.text().startswith("Preview"):
            obj = self.objs[0]
            b = obj.Shape.BoundBox
            text = "Centre: X %.2f, Y %.2f, bottom Z %.2f" % (
                b.Center.x, b.Center.y, b.ZMin)
            if obj.Reference is not None:
                gap = obj.Shape.distToShape(obj.Reference.Shape)[0]
                text += "\nClosest distance to %s: %.2f mm" % (
                    obj.Reference.Label, gap)
                if gap < 1e-6:
                    text += "\nThe parts touch or overlap."
            self.hint.setText(text)

    def style(self):
        self.objs[0].Label = self.objs[0].Source.Label + " placed"

    def hide_after(self):
        return [self.objs[0].Source]

    def finish(self):
        if self.new:
            replace_input(self.doc, [self.objs[0].Source], self.objs[0])
        PlacePanel.finish(self)


class LayoutPanel(PlacePanel):
    cls, title = ft.Layout, "Cavity layout"
    help = ("Pick every part of the mold. Several parts are copied together as one "
            "group. The first group stays where it is.")
    groups = {logic.ONCE: (), logic.PAIR: ("Axis", "Facing", "Spacing"),
              logic.GRID: ("CountX", "CountY", "StepX", "StepY", "Spacing", "Facing"),
              logic.CIRCLE: ("Number", "Radius", "Spread", "Start", "Follow")}

    def make_picks(self):
        return [Pick("Sources", "Parts in the mold", "Object", 1, 0, has_solids)]

    def make_fields(self):
        sep = latest(self.doc, "Separate")
        way = sep.Direction if sep is not None else App.Vector(0, 0, 1)
        return [Choice("Kind", "Arrangement", [logic.PAIR, logic.GRID, logic.CIRCLE,
                                               logic.ONCE]),
                Choice("Axis", "Second part is beside it in", ["X", "Y"]),
                Choice("Facing", "Opposite part", [logic.TURN, logic.SAME,
                                                   logic.MIRROR]),
                Number("Angle", "Turned by", 180.0, -360, 360, 2, " deg"),
                Number("CountX", "Parts in X", 2, 1, 50, 0, ""),
                Number("CountY", "Parts in Y", 2, 1, 50, 0, ""),
                Choice("Spacing", "Distance is", ["Gap between parts",
                                                  "Centre to centre"]),
                Number("StepX", "Distance X", 30.0, 0),
                Number("StepY", "Distance Y", 30.0, 0),
                Number("Number", "Parts on the circle", 4, 1, 100, 0, ""),
                Number("Radius", "Radius to part centres", 100.0, 0.01),
                Choice("Spread", "Places", ["Full circle", "Angle between parts"]),
                Number("Between", "Angle between parts", 45.0, 0.1, 360, 3, " deg"),
                Number("Start", "First part at", 0.0, -360, 360, 3, " deg"),
                Choice("Follow", "On the circle, parts",
                       ["Turn with the circle", "Stay straight"]),
                Direction("Direction", "Pull direction", tuple(way))]

    def load(self):
        FeaturePanel.load(self)
        if self.new:
            self.picks[0].set(final_parts(self.doc))
            if len(self.picks[0].items) > 1:
                self.field("Kind").set(logic.ONCE)
        else:
            self.field("Follow").set("Turn with the circle" if self.objs[0].Follow
                                     else "Stay straight")

    def wire(self):
        get = {f.name: f for f in self.fields}

        def follow(*_):
            kind = get["Kind"].get()
            shown = set(self.groups[kind]) | {"Kind", "Direction"}
            if kind == logic.PAIR:
                shown.add("StepX" if get["Axis"].get() == "X" else "StepY")
                if get["Facing"].get() == logic.TURN:
                    shown.add("Angle")
            if kind == logic.CIRCLE and get["Spread"].get() != "Full circle":
                shown.add("Between")
            for f in self.fields:
                self.show_fields((f.name,), f.name in shown)
            mirror = "Facing" in shown and get["Facing"].get() == logic.MIRROR
            self.hint.setText("A mirrored part is the opposite hand (left and "
                              "right). For identical parts use Turned." if mirror
                              else "")
        for name in ("Kind", "Axis", "Facing", "Spread"):
            get[name].widget.currentTextChanged.connect(follow)
        follow()

    def values(self):
        out = FeaturePanel.values(self)
        out["Follow"] = out["Follow"] == "Turn with the circle"
        for name in ("CountX", "CountY", "Number"):
            out[name] = int(round(out[name]))
        return out

    def view(self):
        return [], all_of(self.doc, "Separate", "Workpiece", "MoldHalf", "Component",
                          "Rest", "SideCore")

    def preview(self):
        FeaturePanel.preview(self)
        if self.objs and self.hint.text().startswith("Preview"):
            obj = self.objs[0]
            b = obj.Shape.BoundBox
            self.hint.setText("%d parts, overall %.1f x %.1f mm"
                              % (obj.Copies * len(obj.Sources), b.XLength, b.YLength))

    def hide_after(self):
        return list(self.objs[0].Sources)

    def finish(self):
        obj = self.objs[0]
        if self.new:
            old = list(obj.Sources)
            users = [x for x in all_of(self.doc, "Separate") if x.Source is not None
                     and x.Source.Name in {o.Name for o in old}]
            if users and confirm("This file already has a mold for one part. Change "
                                 "that mold to this layout?", self.title):
                replace_input(self.doc, old, obj)
                obj.ViewObject.Visibility = False
        PlacePanel.finish(self)


class SplitPartPanel(FeaturePanel):
    """Only for editing features from version 0.1."""
    cls, title = ft.SplitPart, "Part with split faces"

    def make_fields(self):
        return [Choice("Method", "Split with", ["Plane", "Silhouette", "Tool object"]),
                Direction("Direction", "Pull direction", (0, 0, 1)),
                Number("Height", "Plane height")]


class ExtractPanel(FeaturePanel):
    cls, title = ft.Extract, "Extracted surface"

    def make_picks(self):
        return [Pick("Faces", "Faces to copy", "Face")]


class OffsetPanel(FeaturePanel):
    cls, title = ft.Offset, "Offset surface"

    def make_picks(self):
        return [Pick("Source", "Surface", "Object", 1, 1, has_faces)]

    def make_fields(self):
        return [Number("Distance", "Distance", 1.0)]


OUTER, INNER, TWO = "Outer side", "Inner side", "Both, as two surfaces"
NAMES = {1: "Front", -1: "Back"}


class SplitSurfacePanel(FeaturePanel):
    cls, title = ft.SplitSurface, "Split surface"
    help = ("Choose which side of the cutting surface stays. Use Preview, and "
            "change the side if the wrong one is left.")
    remake = True

    def make_picks(self):
        return [Pick("Source", "Surface to split", "Object", 1, 1, has_faces),
                Pick("Tool", "Cutting surface", "Object", 1, 1, has_faces)]

    def make_fields(self):
        return [Choice("Side", "Keep", [OUTER, INNER, TWO])]

    def outer(self, source, tool):
        return geo.outer_side(geo.split_surface(source.Shape, tool.Shape))

    def load(self):
        FeaturePanel.load(self)
        self.was_both = False
        if not self.new:
            obj = self.objs[0]
            self.was_both = obj.Keep == "Both"
            try:
                side = ft.SIGN[obj.Keep] == self.outer(obj.Source, obj.Tool)
                self.field("Side").set(OUTER if side else INNER)
            except Exception:  # an old split, or inputs that no longer cross
                self.field("Side").set(TWO if self.was_both else OUTER)

    def values(self):
        out = FeaturePanel.values(self)
        self.side = out.pop("Side")
        self.sign = self.outer(out["Source"], out["Tool"])
        return out

    def values_for(self, index, values):
        outer = self.side == OUTER or (self.side == TWO and index == 0)
        return dict(values, Keep=NAMES[self.sign if outer else -self.sign])

    def make(self):
        names = {OUTER: ["Split outer"], INNER: ["Split inner"],
                 TWO: ["Split outer", "Split inner"]}[self.side]
        return [ft.create(self.doc, self.cls, name) for name in names]

    def hide_after(self):
        return [self.objs[0].Source]

    def finish(self):
        """Editing one half and asking for both adds the missing half."""
        if self.new or self.side != TWO:
            return
        obj, keep = self.objs[0], NAMES[-self.sign]
        for x in all_of(self.doc, "SplitSurface"):
            if x.Keep == keep and x.Source is not None and x.Tool is not None \
                    and (x.Source.Name, x.Tool.Name) == (obj.Source.Name,
                                                         obj.Tool.Name):
                return
        self.doc.openTransaction("Split surface")
        other = ft.create(self.doc, self.cls, "Split inner", Source=obj.Source,
                          Tool=obj.Tool, Keep=keep)
        if self.was_both:  # what used the undivided pair needs both halves
            for user in obj.InList:
                prop = {"MoldHalf": "Parting", "Join": "Surfaces"}.get(ft.kind(user))
                if prop:
                    setattr(user, prop, list(getattr(user, prop)) + [other])
        self.doc.recompute()
        self.doc.commitTransaction()


LARGE, SMALL = "Larger piece", "Smaller piece"


class TrimPanel(FeaturePanel):
    cls, title = ft.Trim, "Trimmed surface"
    help = ("Two crossing surfaces cut each other. The pieces you keep become one "
            "joined surface; the rest is removed.")

    def make_picks(self):
        return [Pick("First", "First surface", "Object", 1, 1, has_faces),
                Pick("Second", "Second surface", "Object", 1, 1, has_faces)]

    def make_fields(self):
        return [Choice("A", "Keep of the first", [LARGE, SMALL]),
                Choice("B", "Keep of the second", [LARGE, SMALL])]

    def build_form(self):
        FeaturePanel.build_form(self)
        button = QtWidgets.QPushButton("Show next combination")
        button.clicked.connect(lambda *_: self.next())
        self.form.layout().addRow(button)

    def next(self):
        a, b = self.field("A"), self.field("B")
        order = [(LARGE, LARGE), (LARGE, SMALL), (SMALL, LARGE), (SMALL, SMALL)]
        now = order[(order.index((a.get(), b.get())) + 1) % 4] if self.previewed \
            else (a.get(), b.get())
        a.set(now[0])
        b.set(now[1])
        self.preview()

    def load(self):
        FeaturePanel.load(self)
        if not self.new:
            obj = self.objs[0]
            try:
                parts = geo.trim_parts(obj.First.Shape, obj.Second.Shape)
            except Exception:  # the inputs no longer cross
                return
            for name, keep, half in (("A", obj.KeepFirst, parts[0]),
                                     ("B", obj.KeepSecond, parts[1])):
                self.field(name).set(LARGE if ft.SIGN[keep] == geo.larger_side(half)
                                     else SMALL)

    def values(self):
        out = FeaturePanel.values(self)
        if out["First"].Name == out["Second"].Name:
            raise ValueError("Pick two different surfaces.")
        parts = geo.trim_parts(out["First"].Shape, out["Second"].Shape)
        for name, prop, half in (("A", "KeepFirst", parts[0]),
                                 ("B", "KeepSecond", parts[1])):
            large = geo.larger_side(half)
            out[prop] = NAMES[large if out.pop(name) == LARGE else -large]
        return out

    def hide_after(self):
        return [self.objs[0].First, self.objs[0].Second]


class JoinPanel(FeaturePanel):
    cls, title = ft.Join, "Joined surface"

    def make_picks(self):
        return [Pick("Surfaces", "Surfaces to join", "Object", 2, 0, has_faces)]

    def make_fields(self):
        return [Number("Tolerance", "Largest gap to close", 0.01, 0.0001, 1, 4)]

    def hide_after(self):
        return list(self.objs[0].Surfaces)


class PatternPanel(FeaturePanel):
    cls, title = ft.Pattern, "Copies on all cavities"
    help = ("Make the surfaces for one cavity and pick them here. They are repeated "
            "on every cavity and follow the cavity layout.")

    def prepare(self):
        if not self.new:
            self.layout = self.objs[0].Layout
            return
        sep = latest(self.doc, "Separate")
        self.layout = sep.Source if sep is not None and ft.kind(sep.Source) == \
            "Layout" else latest(self.doc, "Layout")
        if self.layout is None or self.layout.Copies < 2:
            raise ValueError("First make more than one cavity with Multi-Cavity "
                             "Layout.")

    def make_picks(self):
        return [Pick("Sources", "Surfaces or sketches of one cavity", "Object", 1, 0,
                     self.can_copy)]

    def can_copy(self, obj):
        return (ft.kind(obj) not in ("RunOff", "Pattern", "Separate", "SideSurface")
                and not has_solids(obj) and (has_faces(obj) or has_loop(obj)))

    def make_fields(self):
        return [Choice("Home", "They were made on cavity", [FIND] + [
            str(i + 1) for i in range(self.layout.Copies if self.layout else 1)])]

    def load(self):
        FeaturePanel.load(self)
        if not self.new:
            self.field("Home").set(self.objs[0].Home or FIND)

    def values(self):
        out = FeaturePanel.values(self)
        out["Home"] = 0 if out["Home"] == FIND else int(out["Home"])
        return out

    def fixed(self):
        return {"Layout": self.layout}

    def preview(self):
        FeaturePanel.preview(self)
        if self.objs and self.hint.text().startswith("Preview"):
            self.hint.setText("Copied to %d cavities." % self.layout.Copies)

    def style(self):
        names = [o.Label for o in self.objs[0].Sources]
        self.objs[0].Label = "%s on all cavities" % (
            names[0] if len(names) == 1 else "%d surfaces" % len(names))

    def hide_after(self):
        return list(self.objs[0].Sources)

    def finish(self):
        """What already uses the surface of one cavity can use all copies."""
        if not self.new:
            return
        new = self.objs[0]
        names = {o.Name for o in new.Sources}
        users = [(o, prop) for kind, prop in (("MoldHalf", "Parting"),
                                              ("Component", "Tools"))
                 for o in all_of(self.doc, kind)
                 if names & {x.Name for x in getattr(o, prop)}]
        if not users or not confirm(
                "These already use the surface of one cavity:\n\n- %s\n\nUse the "
                "copies on all cavities there?"
                % "\n- ".join(o.Label for o, _ in users), self.title):
            return
        self.doc.openTransaction(self.title)
        for user, prop in users:
            setattr(user, prop, [x for x in getattr(user, prop)
                                 if x.Name not in names] + [new])
        self.doc.recompute()
        self.doc.commitTransaction()


FIND = "Find automatically"


class LoopList:
    """Tick boxes for the parting loops of a separation."""

    def __init__(self, sep, allowed, changed):
        self.loops = [x for x in ft.sep_loops(sep) if x[0] in allowed]
        edges = {}
        for i, e in enumerate(sep.Shape.Edges):
            edges.setdefault(e.hashCode(), []).append((e, "Edge%d" % (i + 1)))
        self.edges = [[n for e in wire.Edges for x, n in edges.get(e.hashCode(), [])
                       if x.isSame(e)] for _, wire in self.loops]
        self.boxes = []
        for i, (name, wire) in enumerate(self.loops):
            box = QtWidgets.QCheckBox()
            box.setText("%d. %s, %.1f mm long" % (i + 1, LOOP_TEXT[name], wire.Length))
            box.toggled.connect(changed)
            self.boxes.append(box)

    def ticked(self):
        return [i for i, b in enumerate(self.boxes) if b.isChecked()]

    def toggle(self, edge):
        """Switch the loop that uses this edge. False when none does."""
        for box, names in zip(self.boxes, self.edges):
            if edge in names:
                box.setChecked(not box.isChecked())
                return True
        return False

    def spec(self, chosen):
        """Group and Loops values that describe these loop numbers.

        A complete group is stored by name, so it also takes in openings that
        are added to the part later.
        """
        kinds = {self.loops[i][0] for i in chosen}
        group = "Picked"
        if len(chosen) == len(self.loops):
            group = "All"
        elif len(kinds) == 1:
            one = kinds.pop()
            if len(chosen) == sum(k == one for k, _ in self.loops):
                group = one
        sigs = [json.dumps(geo.loop_signature(self.loops[i][1])) for i in chosen]
        return {"Group": group, "Loops": sigs}


LOOP_TEXT = {logic.MAIN: "Main", logic.PULL: "Opening in pull direction",
             logic.SIDE: "Opening in side wall", logic.LIFTER: "Inside undercut"}
LOOP_COLORS = {logic.MAIN: (1.0, 0.0, 0.0), logic.PULL: (1.0, 0.85, 0.0),
               logic.SIDE: (0.0, 0.9, 0.9), logic.LIFTER: (1.0, 0.0, 1.0)}
BY_TYPE, EACH, ONE = "One per type", "One per opening", "All combined"


class LoopPanel(FeaturePanel):
    help = ("Tick the loops to use. Ticked loops are highlighted. Clicking an "
            "edge of another loop in the 3D view ticks it too.")

    def prepare(self):
        self.sep = separation(self.doc) if self.new else self.objs[0].Separation
        self.old = [o for o in all_of(self.doc, self.cls.Type)
                    if o.Separation is not None
                    and o.Separation.Name == self.sep.Name] if self.new else []
        self.list = LoopList(self.sep, self.cls.allowed, lambda *_: self.sync())
        if not self.list.loops:
            raise ValueError("The part has no openings to close.")

    def make_fields(self):
        if not self.new:
            return []
        out = [Choice("Result", "Create", [BY_TYPE, EACH, ONE])]
        if self.old:
            out.append(Check("Replace", "Replace the existing ones", True))
        return out

    def build_form(self):
        FeaturePanel.build_form(self)
        for i, box in enumerate(self.list.boxes):
            self.form.layout().insertRow(1 + i, box)

    def load(self):
        FeaturePanel.load(self)
        if self.new:
            for box in self.list.boxes:
                box.setChecked(True)
            return
        obj = self.objs[0]
        now = [geo.loop_signature(w) for _, w in self.list.loops]
        size = self.sep.Shape.BoundBox.DiagonalLength
        picked = ({logic.best_match(json.loads(t), now, size) for t in obj.Loops}
                  if obj.Group == "Picked" else set())
        for i, (name, _) in enumerate(self.list.loops):
            self.list.boxes[i].setChecked(
                obj.Group in ("All", name) or i in picked)

    def view(self):
        return [self.sep], all_of(self.doc, "MoldHalf", "Workpiece")

    def highlight(self):
        for i in self.list.ticked():
            for name in self.list.edges[i]:
                Gui.Selection.addSelection(self.sep, name)

    def sync(self):
        self.busy = True
        try:
            Gui.Selection.clearSelection()
            self.highlight()
        finally:
            self.busy = False

    def pick(self, name, sub):
        if self.closed:
            return
        ok = name == self.sep.Name and self.list.toggle(sub.split(".")[-1])
        self.hint.setText("" if ok else "Click an edge of a parting loop.")
        self.sync()

    def unpick(self, name, sub):
        self.pick(name, sub)

    def values(self):
        chosen = self.list.ticked()
        if not chosen:
            raise ValueError("Tick at least one loop.")
        return {} if self.new else self.list.spec(chosen)

    def make(self):
        chosen, how = self.list.ticked(), self.field("Result").get()
        loops = self.list.loops
        if how == ONE:
            sets = [chosen]
        elif how == EACH:
            sets = [[i] for i in chosen]
        else:
            order = []
            for i in chosen:
                if loops[i][0] not in order:
                    order.append(loops[i][0])
            sets = [[i for i in chosen if loops[i][0] == k] for k in order]
        out, count = [], {}
        for group in sets:
            kinds = {loops[i][0] for i in group}
            text = LOOP_TEXT[loops[group[0]][0]] if len(kinds) == 1 else "combined"
            count[text] = count.get(text, 0) + 1
            if how == EACH and sum(loops[i][0] == loops[group[0]][0]
                                   for i in chosen) > 1:
                text += " %d" % count[text]
            spec = self.list.spec(group)
            if how == EACH:  # stay with this one opening
                single = kinds == {logic.MAIN} and sum(
                    k == logic.MAIN for k, _ in loops) == 1
                spec["Group"] = logic.MAIN if single else "Picked"
            obj = ft.create(self.doc, self.cls, "%s: %s" % (self.title, text),
                            Separation=self.sep, **spec)
            if self.cls is ft.PartingLine:
                view = obj.ViewObject
                view.LineWidth = 4
                view.LineColor = (LOOP_COLORS[loops[group[0]][0]]
                                  if len(kinds) == 1 else (1.0, 0.0, 0.0))
            out.append(obj)
        return out

    remake = True  # the number of features may have changed

    def finish(self):
        if not self.old or not self.field("Replace").get():
            return
        self.doc.openTransaction("Replace " + self.title.lower())
        kept = []
        for old in self.old:
            others = False
            for user in list(old.InList):
                if ft.kind(user) == "RunOff" and has_main(self.objs):
                    user.Inner = has_main(self.objs)
                    continue
                prop = {"MoldHalf": "Parting", "Join": "Surfaces"}.get(ft.kind(user))
                if prop is None:
                    others = True
                    continue
                links = [o for o in getattr(user, prop) if o.Name != old.Name]
                names = {o.Name for o in links}
                setattr(user, prop,
                        links + [o for o in self.objs if o.Name not in names])
            if others:
                kept.append(old.Label)
            else:
                self.doc.removeObject(old.Name)
        self.doc.recompute()
        self.doc.commitTransaction()
        if kept:
            tell("Not replaced, because other features use them: "
                 + ", ".join(kept), self.title)


def has_main(lines):
    """The parting line that a run-off can start from, or None."""
    for line in reversed(lines):
        if line.Custom:
            if all(w.isClosed() for w in line.Shape.Wires):
                return line
        elif line.Group in ("All", logic.MAIN):
            return line
    return None


AUTO, CUSTOM = "Automatic loops", "Custom, from picked edges"


class PartingLinePanel(LoopPanel):
    cls, title = ft.PartingLine, "Parting line"
    help = ("Automatic: tick the loops to use. Custom: pick the edges yourself; a "
            "click on a face lets you choose its outer or inner loop.")

    def make_picks(self):
        return [Pick("Edges", "Edges of the parting line", "Edge", 0)]

    def make_fields(self):
        return [Choice("How", "Parting line", [AUTO, CUSTOM])] \
            + LoopPanel.make_fields(self)

    def custom(self):
        return self.field("How").get() == CUSTOM

    def load(self):
        LoopPanel.load(self)
        if not self.new and self.objs[0].Custom:
            self.field("How").set(CUSTOM)

    def wire(self):
        # The choice between the two ways belongs at the top.
        how, lay = self.field("How"), self.form.layout()
        label = lay.labelForField(how.widget)
        lay.removeWidget(label)
        lay.removeWidget(how.widget)
        lay.insertRow(0, label, how.widget)

        def follow(*_):
            for box in self.list.boxes:
                box.setVisible(not self.custom())
            self.show_pick(self.picks[0], self.custom())
            self.show_fields(("Result",), not self.custom())
            if self.active is not None:
                self.sync()
        how.widget.currentTextChanged.connect(follow)
        self.reach.setCurrentText(REACH[2])
        follow()

    def sync(self):
        (FeaturePanel if self.custom() else LoopPanel).sync(self)

    def pick(self, name, sub):
        (FeaturePanel if self.custom() else LoopPanel).pick(self, name, sub)

    def unpick(self, name, sub):
        (FeaturePanel if self.custom() else LoopPanel).unpick(self, name, sub)

    def values(self):
        if not self.custom():
            return dict(LoopPanel.values(self), Custom=False, Edges=[])
        edges = self.picks[0].get()
        if not edges:
            raise ValueError("Pick the edges of the parting line.")
        return {"Custom": True, "Edges": edges}

    def make(self):
        if not self.custom():
            return LoopPanel.make(self)
        obj = ft.create(self.doc, self.cls, self.title + ": custom",
                        Separation=self.sep)
        obj.ViewObject.LineWidth = 4
        obj.ViewObject.LineColor = (1.0, 0.0, 0.0)
        return [obj]

    def preview(self):
        FeaturePanel.preview(self)
        if self.custom() and self.objs and self.hint.text().startswith("Preview"):
            wires = self.objs[0].Shape.Wires
            gaps = sum(not w.isClosed() for w in wires)
            self.hint.setText("%d line(s), %s" % (len(wires), "all closed" if not gaps
                              else "%d not closed. A run-off needs a closed line."
                              % gaps))


class ShutOffPanel(LoopPanel):
    cls, title = ft.ShutOff, "Shut-off"


def reach_for(sep, block):
    """Run-off size that certainly passes every corner of the block."""
    a, b = sep.Shape.BoundBox, block.Shape.BoundBox
    return math.ceil(b.DiagonalLength + (a.Center - b.Center).Length)


def extend_run_offs(doc, block):
    """Make run-offs longer that do not reach past the block."""
    if block.Shape.isNull():
        return
    longer, sketches = [], []
    for run in all_of(doc, "RunOff"):
        if run.Shape.isNull() or run.Separation is None:
            continue
        need = reach_for(run.Separation, block)
        b, p = block.Shape.BoundBox, run.Shape.BoundBox
        d = geo.unit(run.Separation.Direction)
        small = any(abs(getattr(d, k)) < 0.7 and (
            getattr(p, k.upper() + "Min") > getattr(b, k.upper() + "Min")
            or getattr(p, k.upper() + "Max") < getattr(b, k.upper() + "Max"))
            for k in "xyz")
        if small and run.Mode == "Sketch":
            sketches.append(run.Label)
        elif small and run.Size.Value < need:
            longer.append((run, need))
    if longer:
        doc.openTransaction("Extend run-off")
        for run, need in longer:
            run.Size = need
        doc.recompute()
        doc.commitTransaction()
        Gui.getMainWindow().statusBar().showMessage(
            "The run-off surface was too short for the block, so it was extended.",
            8000)
    if sketches:
        tell("The sketch of '%s' is smaller than the block. Make the sketch larger, "
             "or the mold cannot be split." % "', '".join(sketches), "Run-off surface")


class RunOffPanel(FeaturePanel):
    cls, title = ft.RunOff, "Run-off surface"
    help = ("Auto makes one flat sheet when the parting line is flat. To choose "
            "the outer shape yourself, pick a closed sketch: the surface fills "
            "the space between it and the parting line.")

    def prepare(self):
        self.sep = (separation(self.doc) if self.new else self.objs[0].Separation)

    def make_picks(self):
        return [Pick("Outer", "Outer sketch (optional)", "Object", 0, 1, has_loop),
                Pick("Inner", "Parting line to start from (empty: main line)", "Object",
                     0, 1, has_loop)]

    def make_fields(self):
        size = self.sep.Shape.BoundBox.DiagonalLength + 100
        block = latest(self.doc, "Workpiece")
        if block is not None:
            size = max(size, reach_for(self.sep, block))
        return [Choice("Mode", "Shape", ["Auto", "Planar", "Radial", "Sketch"]),
                Number("Size", "Reach beyond the part", size, 1)]

    def load(self):
        FeaturePanel.load(self)
        if self.new:
            lines = [o for o in all_of(self.doc, "PartingLine")
                     if o.Separation is not None and o.Separation.Name == self.sep.Name]
            self.picks[1].set(has_main(lines))

    def wire(self):
        mode, size = self.fields[0].widget, self.fields[1].widget

        def follow(*_):
            size.setEnabled(mode.currentText() != "Sketch")
        mode.currentTextChanged.connect(follow)
        follow()

    def pick(self, name, sub):
        FeaturePanel.pick(self, name, sub)
        if not self.closed and self.picks[0].items:
            self.fields[0].set("Sketch")

    def values(self):
        out = FeaturePanel.values(self)
        if out["Mode"] == "Sketch" and out["Outer"] is None:
            raise ValueError("Pick the outer sketch.")
        return out

    def fixed(self):
        return {"Separation": self.sep}


class ExtrudePanel(FeaturePanel):
    cls, title = ft.Extrude, "Extruded surface"

    def make_picks(self):
        return [Pick("Edges", "Edges to extrude", "Edge"),
                Pick("Limit", "End face or plane", "Face", 0, 1, planes=True)]

    def make_fields(self):
        return [Choice("End", "Extrude", ["Length", "Up to face or plane"]),
                Direction("Direction", "Direction"),
                Number("Length", "Length", 100.0, 0.01),
                Check("Symmetric", "Symmetric, same on both sides", False)]

    def wire(self):
        end, both = self.field("End").widget, self.field("Symmetric").widget

        def follow(*_):
            upto = end.currentText() != "Length"
            self.show_pick(self.picks[1], upto)
            self.show_fields(("Length",), not upto)
            if self.active is None:
                return
            if upto and self.picks[0].items and not self.picks[1].items:
                self.activate(self.picks[1])
            elif not upto:
                self.activate(self.picks[0])
        end.currentTextChanged.connect(follow)
        label = self.form.layout().labelForField(self.field("Length").widget)
        both.toggled.connect(lambda on: label.setText(
            "Length on each side" if on else "Length"))
        follow()

    def values(self):
        out = FeaturePanel.values(self)
        if out["End"] == "Length":
            out["Limit"] = []
        elif not out["Limit"]:
            raise ValueError("Pick the face or plane where the extrusion ends.")
        return out


class BlendPanel(FeaturePanel):
    cls, title = ft.Blend, "Blend surface"
    help = ("Pick two main curves, and if needed one or two cross curves that "
            "join them. The order does not matter.")

    def make_picks(self):
        return [Pick("Edges", "Curves (2 to 4)", "Edge", 2, 4)]

    def make_fields(self):
        return [Choice("Continuity", "At the main curves", ["Tangent", "Straight"]),
                Number("Tension", "Tension", 1.0, 0.1, 5, 2, "")]


class FillPanel(FeaturePanel):
    cls, title = ft.Fill, "Fill surface"

    def make_picks(self):
        return [Pick("Edges", "Edges around the opening", "Edge")]


# ------------------------------------------------------------------ mold

class WorkpiecePanel(FeaturePanel):
    cls, title = ft.Workpiece, "Workpiece"
    help = ("Margins: space around the part. Exact size: the finished block; "
            "plate thickness is measured from the main parting line. Imported "
            "file: your own block, placed by its origin.")
    exact = ("SizeX", "SizeY", "CavityHeight", "CoreHeight", "CenterOn")
    around = ("MarginX", "MarginY", "MarginCavity", "MarginCore")
    own = ("BlockFile", "OffsetX", "OffsetY", "OffsetZ")

    def prepare(self):
        self.sep = separation(self.doc) if self.new else None

    def make_fields(self):
        memory = App.ParamGet("User parameter:BaseApp/Preferences/Mod/MoldDesign")

        def size(name, label, default):
            return Number(name, label, memory.GetFloat(name, default), 0.1)

        def margin(name, label):
            return Number(name, label, 30.0, 0.1)
        self.memory = memory
        return [Choice("Kind", "Shape", ["Box", "Cylinder"]),
                Choice("SizeBy", "Size by", ft.SIZE_BY),
                margin("MarginX", "Margin X"), margin("MarginY", "Margin Y"),
                margin("MarginCavity", "Margin on cavity side"),
                margin("MarginCore", "Margin on core side"),
                size("SizeX", "Size X (or diameter)", 200.0),
                size("SizeY", "Size Y", 150.0),
                size("CavityHeight", "Cavity plate thickness", 60.0),
                size("CoreHeight", "Core plate thickness", 40.0),
                Choice("CenterOn", "Centre on", ["Part centre", "Origin"]),
                BlockFile("BlockFile", "Workpiece file"),
                Number("OffsetX", "Offset in X", 0.0),
                Number("OffsetY", "Offset in Y", 0.0),
                Number("OffsetZ", "Offset in Z, + up, - down", 0.0)]

    def wire(self):
        fields = {f.name: f.widget for f in self.fields}

        def follow(*_):
            mode = fields["SizeBy"].currentText()
            for text, names in zip(ft.SIZE_BY, (self.around, self.exact, self.own)):
                for name in names:
                    fields[name].setEnabled(mode == text)
            fields["Kind"].setEnabled(mode != "Imported file")
            if fields["Kind"].currentText() == "Cylinder":
                fields["SizeY"].setEnabled(False)
        fields["SizeBy"].currentTextChanged.connect(follow)
        fields["Kind"].currentTextChanged.connect(follow)
        follow()

    def fixed(self):
        return {"Source": self.sep, "Direction": self.sep.Direction}

    def values(self):
        out = FeaturePanel.values(self)
        field = [f for f in self.fields if f.name == "BlockFile"][0]
        if out["SizeBy"] == "Imported file" and not field.path:
            raise ValueError("Choose the file of the workpiece.")
        if field.shape is not None:
            out["BlockObject"], out["BlockShape"] = field.object, field.shape
        return out

    def outside(self):
        """Warning when an imported block does not cover the part."""
        block = self.objs[0]
        if block.SizeBy != "Imported file":
            return ""
        part = block.Source.Shape
        if geo.outside_volume(part, block.Shape) <= 1e-6 * part.Volume:
            return ""
        return ("The part is not completely inside this workpiece. Change the "
                "offset, or the position of the block in its own file.")

    def style(self):
        self.objs[0].ViewObject.Transparency = 75

    def preview(self):
        FeaturePanel.preview(self)
        if self.objs and not self.objs[0].Proxy.error \
                and self.hint.text().startswith("Preview"):
            b = self.objs[0].Shape.BoundBox
            text = "Block: %.2f x %.2f x %.2f mm, Z from %.2f to %.2f" % (
                b.XLength, b.YLength, b.ZLength, b.ZMin, b.ZMax)
            warning = self.outside()
            self.hint.setText(text + ("\n" + warning if warning else ""))

    def finish(self):
        block = self.objs[0]
        if block.SizeBy == "Exact size":
            for f in self.fields:
                if f.name in self.exact and f.name != "CenterOn":
                    self.memory.SetFloat(f.name, f.get())
        extend_run_offs(self.doc, block)
        warning = self.outside()
        if warning:
            tell(warning, self.title)


def split_direction(way, pull):
    """(lean axis, angle in degrees) of a stored lifter direction."""
    pull, way = geo.unit(pull), geo.unit(way)
    along = way.dot(pull)
    side = way - pull * along
    return (geo.unit(side) if side.Length > 1e-6 else App.Vector(1, 0, 0),
            math.degrees(math.acos(min(max(-along, -1.0), 1.0))))


def lifter_direction(way, pull, degrees):
    pull = geo.unit(pull)
    if abs(way.dot(pull)) > 0.99:
        raise ValueError("The lifter must lean to the side, not along the pull "
                         "direction.")
    angle = math.radians(degrees)
    return way * math.sin(angle) - pull * math.cos(angle)


class SideCorePanel(FeaturePanel):
    cls, title = ft.SideCore, "Slider or lifter"
    help = ("Pick the undercut faces (magenta), or use a solid that you drew "
            "yourself.")

    def prepare(self):
        if self.new:
            self.sep, self.block = separation(self.doc), workpiece(self.doc)
            need_split(self.doc)
        else:
            self.sep = self.objs[0].Separation
            self.block = self.objs[0].Workpiece

    def make_picks(self):
        return [Pick("Faces", "Undercut faces", "Face", 0),
                Pick("Body", "Own solid (optional)", "Object", 0, 1,
                     lambda o: has_solids(o) and not ft.kind(o))]

    def make_fields(self):
        return [Choice("Kind", "Type", ["Slider", "Lifter"]),
                Direction("Direction", "Slider moves out to / lifter leans to"),
                Number("Angle", "Lifter angle", 8.0, 0, 45, 2, " deg"),
                Number("Margin", "Margin around the faces", 5.0, 0)]

    def load(self):
        FeaturePanel.load(self)
        if self.new or self.objs[0].Kind != "Lifter":
            self.fields[2].set(8.0)
            return
        side, angle = split_direction(self.objs[0].Direction, self.sep.Direction)
        self.fields[1].set(side)
        self.fields[2].set(angle)

    def wire(self):
        kind, angle = self.fields[0].widget, self.fields[2].widget

        def follow(*_):
            angle.setEnabled(kind.currentText() == "Lifter")
        kind.currentTextChanged.connect(follow)
        follow()

    def values(self):
        out = FeaturePanel.values(self)
        if not out["Faces"] and out["Body"] is None:
            raise ValueError("Pick the undercut faces or a solid.")
        angle = out.pop("Angle")
        if out["Kind"] == "Lifter":
            out["Direction"] = lifter_direction(out["Direction"],
                                                self.sep.Direction, angle)
        return out

    def view(self):
        return [self.sep], all_of(self.doc, "MoldHalf", "Component", "Rest",
                                  "Workpiece")

    def fixed(self):
        return {"Separation": self.sep, "Workpiece": self.block}

    def make(self):
        return [ft.create(self.doc, self.cls, self.fields[0].get(), **self.fixed())]

    def style(self):
        self.objs[0].ViewObject.ShapeColor = (0.15, 0.65, 0.35)

    def hide_after(self):
        return [self.objs[0].Body] if self.objs[0].Body else []

    def finish(self):
        """Cut a new slider from halves that already exist."""
        halves = all_of(self.doc, "MoldHalf")
        if not self.new or not halves:
            return
        obj, old = self.objs[0], [list(h.SideCores) for h in halves]
        self.doc.openTransaction("Cut side core from the mold")
        for half in halves:
            half.SideCores = list(half.SideCores) + [obj]
        for job in all_of(self.doc, "Export"):
            job.Parts = list(job.Parts) + [obj]
        self.doc.recompute()
        errors = [e for e in map(failure, halves) if e]
        if errors:
            for half, value in zip(halves, old):
                half.SideCores = value
            self.doc.recompute()
        self.doc.commitTransaction()
        if errors:
            raise ValueError("%s was made, but it could not be cut from the "
                             "halves: %s" % (obj.Label, errors[0]))


def need_split(doc):
    if not all_of(doc, "MoldHalf"):
        raise ValueError("First run Split Mold.")


class ComponentPanel(FeaturePanel):
    """Cut a punch, slider, lifter or insert out of finished mold parts."""
    cls, title = ft.Component, "Split component"
    help = ("Pick the mold part, then the joined surface (or a closed sketch) "
            "that cuts it. The piece becomes a component of its own and the "
            "rest stays as the plate.")

    def prepare(self):
        if self.new:
            need_split(self.doc)
        self.sep = (separation(self.doc) if self.new else self.objs[0].Separation)

    def make_picks(self):
        out = [Pick("Tools", "Cutting surfaces or sketch", "Object", 1, 0,
                    lambda o: not ft.is_mold_part(o) and not has_solids(o)
                    and (has_faces(o) or has_loop(o))),
               Pick("Faces", "Faces on the component (optional)", "Face", 0)]
        if self.new:
            out.insert(0, Pick("Sources", "Mold parts to cut", "Object", 1, 0,
                               self.can_cut))
        return out

    def can_cut(self, obj):
        return obj.Name in {o.Name for o in files.mold_parts(self.doc)}

    def make_fields(self):
        out = [Choice("Take", "Component is the", ["Smaller piece", "Larger piece",
                                                   "Picked faces"]),
               Choice("Kind", "Type", ft.COMPONENT_KINDS),
               Direction("Direction", "Slider moves out to / lifter leans to"),
               Number("Angle", "Lifter angle", 8.0, 0, 45, 2, " deg")]
        if self.new:
            out += [Text("Title", "Name (optional)"),
                    Check("Again", "Split another component after this", False)]
        return out

    def load(self):
        FeaturePanel.load(self)
        self.field("Angle").set(8.0)
        if not self.new and self.objs[0].Kind == "Lifter":
            side, angle = split_direction(self.objs[0].Direction,
                                          self.sep.Direction)
            self.field("Direction").set(side)
            self.field("Angle").set(angle)

    def wire(self):
        kind = self.field("Kind").widget
        way, angle = self.field("Direction").widget, self.field("Angle").widget

        def follow(*_):
            way.setEnabled(kind.currentText() in ("Slider", "Lifter"))
            angle.setEnabled(kind.currentText() == "Lifter")
        kind.currentTextChanged.connect(follow)
        follow()

    def pick(self, name, sub):
        FeaturePanel.pick(self, name, sub)
        if not self.closed and self.active is self.picks[-1] and self.active.items:
            self.field("Take").set("Picked faces")

    def values(self):
        out = FeaturePanel.values(self)
        for name in ("Title", "Again"):
            out.pop(name, None)
        angle = out.pop("Angle")
        if out["Kind"] == "Lifter":
            out["Direction"] = lifter_direction(out["Direction"],
                                                self.sep.Direction, angle)
        if out["Take"] == "Picked faces":
            sources = out.get("Sources") or self.objs[0].Sources
            names = {o.Name for o in sources}
            if not out["Faces"]:
                raise ValueError("Pick a face of the component.")
            if any(o.Name not in names for o, _ in out["Faces"]):
                raise ValueError("Pick the faces on the mold part that is cut.")
        return out

    def view(self):
        return ([] if self.new else list(self.objs[0].Sources)), (
            [] if self.new else self.objs + [
                o for o in all_of(self.doc, "Rest")
                if o.Component is not None
                and o.Component.Name == self.objs[0].Name])

    def make(self):
        sources = self.picks[0].get()
        gap = sources[0].OpenDistance
        comp = ft.create(self.doc, self.cls,
                         self.field("Title").get() or self.field("Kind").get(),
                         Separation=self.sep, OpenDistance=gap)
        self.extra = [ft.create(self.doc, ft.Rest, "Rest of " + x.Label,
                                Separation=self.sep, Component=comp, Source=x,
                                OpenDistance=gap) for x in sources]
        return [comp]

    remake = True  # the mold parts may have changed

    def style(self):
        colors = {"Punch": (0.15, 0.50, 0.55), "Slider": (0.15, 0.65, 0.35),
                  "Lifter": (0.60, 0.40, 0.80), "Insert": (0.80, 0.75, 0.25)}
        self.objs[0].ViewObject.ShapeColor = colors[self.objs[0].Kind]
        for rest in self.extra:
            rest.ViewObject.ShapeColor = rest.Source.ViewObject.ShapeColor

    def hide_after(self):
        return list(self.objs[0].Sources) + list(self.objs[0].Tools)

    def finish(self):
        if not self.new:
            return
        comp = self.objs[0]
        self.doc.openTransaction("Name components")
        for rest in self.extra:  # the plate keeps its name, also in exports
            label, source = rest.Source.Label, rest.Source
            source.Label = "%s (before %s)" % (label, comp.Label)
            rest.Label = label
        for job in all_of(self.doc, "Export"):
            old = {x.Source.Name: x for x in self.extra}
            parts = [old.get(p.Name, p) for p in job.Parts]
            if any(p.Name in old for p in job.Parts):
                parts.append(comp)
            job.Parts = parts
        self.doc.recompute()
        self.doc.commitTransaction()
        if self.field("Again").get():
            QtCore.QTimer.singleShot(0, lambda: start("Component"))


PARTING = ("RunOff", "ShutOff", "Extrude", "Blend", "Fill", "Join", "Extract",
           "Offset", "SplitSurface", "Trim", "Pattern")


class MoldHalfPanel(FeaturePanel):
    cls, title = ft.MoldHalf, "Split mold"
    help = ("All surfaces in the first list together must cut the workpiece in "
            "two. Both halves are changed together.")

    def prepare(self):
        if self.new:
            self.sep, self.block = separation(self.doc), workpiece(self.doc)

    def make_picks(self):
        return [Pick("Parting", "Parting surfaces", "Object", 1, 0,
                     lambda o: has_faces(o) and ft.kind(o) not in
                     ("MoldHalf", "SideCore", "Component", "Rest", "Workpiece",
                      "Separate", "Layout", "Position", "Shrinkage")),
                Pick("SideCores", "Sliders and lifters", "Object", 0, 0,
                     lambda o: ft.kind(o) == "SideCore")]

    def load(self):
        FeaturePanel.load(self)
        if not self.new:
            return
        found = all_of(self.doc, *PARTING)
        used = {s.Name for o in found for s in getattr(o, "Surfaces", [])}
        used |= {o.Source.Name for o in found
                 if ft.kind(o) in ("Offset", "SplitSurface") and o.Source}
        used |= {x.Name for o in all_of(self.doc, "Trim") for x in (o.First, o.Second)
                 if x is not None}
        used |= {o.Tool.Name for o in all_of(self.doc, "SplitSurface") if o.Tool}
        used |= {x.Name for o in all_of(self.doc, "Pattern") for x in o.Sources}
        self.picks[0].set([o for o in found if o.Name not in used])
        self.picks[1].set(all_of(self.doc, "SideCore"))

    def view(self):
        return [], all_of(self.doc, "MoldHalf")

    def make(self):
        return [ft.create(self.doc, self.cls, side, Separation=self.sep,
                          Workpiece=self.block, Side=side)
                for side in (logic.CAVITY, logic.CORE)]

    def style(self):
        for half in self.objs:
            half.ViewObject.ShapeColor = ft.COLORS[half.Side]

    def hide_after(self):
        half = self.objs[0]
        return [half.Separation, half.Workpiece] + list(half.Parting)

    def finish(self):
        if self.objs[0].LoosePieces:
            tell("%d piece(s) belong to neither half. They are usually undercuts "
                 "that need a Slider or Lifter." % self.objs[0].LoosePieces)


class ExportPanel(FeaturePanel):
    cls, title = ft.Export, "Mold export"
    help = "Parts are always written in the closed position."

    def prepare(self):
        if self.new and not files.mold_parts(self.doc):
            raise ValueError("First run Split Mold.")

    def make_picks(self):
        return [Pick("Parts", "Parts to export", "Object", 1, 0,
                     ft.is_mold_part)]

    def make_fields(self):
        start = os.path.dirname(self.doc.FileName) if self.doc.FileName else ""
        return [Choice("Format", "Format", files.FORMATS),
                Check("Single", "All in one file", False),
                Folder("Folder", "Folder", start),
                Choice("Repeated", "Punches of a cavity layout",
                       ["One of each kind", "All copies"]),
                Check("AddBody", "FreeCAD files: add a Part Design body", True),
                Check("AutoUpdate", "Tick in Update Exported Parts", True)]

    def wire(self):
        kind = self.field("Format").widget

        def follow(*_):
            self.show_fields(("AddBody",), any(
                x in kind.currentText() for x in ("FreeCAD", "Karigar")))
        kind.currentTextChanged.connect(follow)
        follow()

    def load(self):
        FeaturePanel.load(self)
        if self.new:
            self.picks[0].set(files.mold_parts(self.doc))

    def values(self):
        out = FeaturePanel.values(self)
        if not os.path.isdir(out["Folder"]):
            raise ValueError("Choose an existing folder.")
        return out

    def accept(self):
        # Ask before replacing files that this export did not write itself.
        try:
            v = self.values()
            mine = set(self.objs[0].Files) if self.objs else set()
            base = self.objs[0].Base if self.objs else ""
            out = files.targets(v["Parts"], v["Folder"], base or self.doc.Label,
                                files.FORMATS[v["Format"]], v["Single"])
            old = [os.path.basename(p) for p, _ in out
                   if os.path.exists(p) and p not in mine
                   and not files.holds_parts(p)]
        except Exception as exc:
            tell(str(exc), self.title)
            return False
        box = QtWidgets.QMessageBox
        if old and box.question(Gui.getMainWindow(), self.title,
                                "Replace these files?\n\n" + "\n".join(old),
                                box.Yes | box.No) != box.Yes:
            return False
        return FeaturePanel.accept(self)

    def finish(self):
        report_export([self.objs[0]], self.title)


def report_export(jobs, title):
    """Run exports, show the result, and offer to open files that need repair."""
    names, notes, repair = [], [], []
    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
    try:
        for job in jobs:
            try:
                done, more, broke = files.run_export(job)
                names += done
                notes += more
                repair += [(job, path, objs) for path, objs in broke]
            except Exception as exc:
                notes.append("%s: %s" % (job.Label, exc))
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()
    text = "Written:\n\n" + "\n".join(names) if names else "No file was written."
    if notes:
        text += "\n\nPlease check:\n\n- " + "\n- ".join(notes)
    tell(text, title)
    if repair and confirm("Open the files that were not changed, with the new shape in "
                          "them, so that you can repair those features? Nothing is "
                          "saved until you save it.", title):
        active = App.ActiveDocument.Name
        for job, path, objs in repair:
            App.openDocument(path)
            files.update_file(path, objs, job.AddBody, files.one(job))
        App.setActiveDocument(active)
    return names, notes


PANELS = {p.cls.Type: p for p in (
    ShrinkagePanel, PositionPanel, LayoutPanel, SplitPartPanel, ExtractPanel,
    OffsetPanel, SplitSurfacePanel, TrimPanel, JoinPanel, PatternPanel,
    PartingLinePanel,
    ShutOffPanel, RunOffPanel, ExtrudePanel, BlendPanel, FillPanel, WorkpiecePanel,
    SideCorePanel, ComponentPanel, MoldHalfPanel, ExportPanel)}


def start(kind):
    windows.check_free()
    windows.show(PANELS[kind](App.ActiveDocument))


def edit(obj):
    """Open the panel of an existing feature."""
    kind = ft.kind(obj)
    group = [obj]
    if kind == "MoldHalf":
        group += [o for o in all_of(obj.Document, "MoldHalf")
                  if o.Name != obj.Name and o.Separation is not None
                  and o.Separation.Name == obj.Separation.Name
                  and o.Side != obj.Side][:1]
    windows.check_free()
    windows.show(PANELS[kind](obj.Document, group))


# -------------------------------------------------------------- deleting

# Links that can do without one of their objects: the user stays.
SOFT = {"Export": ("Parts",), "MoldHalf": ("SideCores",), "Layout": ("Sources",),
        "Position": ("Reference",), "Pattern": ("Sources",)}


def same_loops(line, feature):
    """True when a surface stands on loops of an (automatic) parting line."""
    try:
        wires = (feature.Proxy.lines(feature) if ft.kind(feature) == "RunOff"
                 else feature.Proxy.wires(feature))
    except Exception:
        return False
    own = [geo.loop_signature(w) for w in line.Shape.Wires if w.isClosed()]
    size = feature.Separation.Shape.BoundBox.DiagonalLength
    return any(logic.best_match(geo.loop_signature(w), own, size, 1e-3) is not None
               for w in wires)


def dependents(objs):
    """Features that cannot exist without objs, nearest first."""
    doc = objs[0].Document
    gone, out, queue = {o.Name for o in objs}, [], list(objs)
    while queue:
        obj = queue.pop(0)
        users = [o for o in obj.InList if ft.kind(o)]
        if ft.kind(obj) == "PartingLine" and not obj.Custom:
            # Surfaces from the same loops, unless another line still shows them.
            rest = [o for o in all_of(doc, "PartingLine") if o.Name not in gone]
            users += [o for o in all_of(doc, "RunOff", "ShutOff")
                      if o.Separation is not None and obj.Separation is not None
                      and o.Separation.Name == obj.Separation.Name
                      and not (ft.kind(o) == "RunOff" and o.Inner is not None)
                      and same_loops(obj, o)
                      and not any(same_loops(x, o) for x in rest)]
        if ft.kind(obj) == "Rest" and obj.Component is not None:
            users.append(obj.Component)  # the two pieces belong together
        for user in users:
            if user.Name in gone:
                continue
            needs = False
            for prop in user.PropertiesList:
                if "Link" not in user.getTypeIdOfProperty(prop):
                    continue
                value = getattr(user, prop, None)
                links = value if isinstance(value, (list, tuple)) else [value]
                names = {getattr(x[0] if isinstance(x, tuple) else x, "Name", "")
                         for x in links if x}
                if obj.Name in names:
                    left = names - gone
                    soft = prop in SOFT.get(ft.kind(user), ())
                    if not soft or (isinstance(value, list) and not left
                                    and prop != "SideCores"):
                        needs = True
            if needs or ft.kind(user) in ("RunOff", "ShutOff", "Component") \
                    and user not in obj.InList:
                gone.add(user.Name)
                out.append(user)
                queue.append(user)
    return out


def restore_before_delete(objs):
    """Show and rename what was hidden or renamed by features that go away."""
    gone = {o.Name for o in objs}
    for obj in objs:
        if ft.kind(obj) == "Rest" and obj.Source is not None \
                and obj.Source.Name not in gone:
            source = obj.Source
            if " (before " in source.Label:
                name, obj.Label = obj.Label, obj.Label + " (deleted)"
                source.Label = name
            for job in all_of(obj.Document, "Export"):
                if any(p.Name == obj.Name for p in job.Parts):
                    parts = [source if p.Name == obj.Name else p for p in job.Parts]
                    job.Parts = [p for i, p in enumerate(parts) if p not in parts[:i]]
        if obj.ViewObject is None or not obj.ViewObject.Visibility:
            continue
        for x in obj.OutList:
            if x.Name not in gone and ft.kind(obj) not in ("MoldHalf", "SideSurface",
                                                           "Export") \
                    and getattr(x, "ViewObject", None) is not None:
                prop = [p for p in ("Source", "Sources", "First", "Second",
                                    "Surfaces") if p in obj.PropertiesList]
                for p in prop:
                    value = getattr(obj, p)
                    if x in (value if isinstance(value, list) else [value]):
                        x.ViewObject.Visibility = True


deleting = set()  # names that the running Delete command has been asked about


def ask_delete(obj, more):
    """'all', 'one' or '' (cancel)."""
    box = QtWidgets.QMessageBox(Gui.getMainWindow())
    box.setWindowTitle("Delete")
    box.setText("These features are built from '%s':\n\n%s" % (
        obj.Label, "\n".join("- " + o.Label for o in more[:15])
        + ("\n... and %d more" % (len(more) - 15) if len(more) > 15 else "")))
    every = box.addButton("Delete all", QtWidgets.QMessageBox.AcceptRole)
    one = box.addButton("Only '%s'" % obj.Label, QtWidgets.QMessageBox.DestructiveRole)
    box.addButton(QtWidgets.QMessageBox.Cancel)
    run = getattr(box, "exec_", None) or box.exec
    run()
    return "all" if box.clickedButton() == every else (
        "one" if box.clickedButton() == one else "")


def delete_with_dependents(obj):
    """Called by the Delete command for each object. False stops it."""
    if obj.Name in deleting:
        return True
    doc = obj.Document
    chosen = [s.Object for s in Gui.Selection.getSelectionEx(doc.Name, 0)]
    chosen = [o for o in chosen if ft.kind(o)]
    if obj.Name not in {o.Name for o in chosen}:
        chosen = [obj]
    more = dependents(chosen)
    answer = ask_delete(obj, more) if more else "all"
    if not answer:
        return False
    deleting.update(o.Name for o in chosen)
    QtCore.QTimer.singleShot(0, deleting.clear)
    everything = chosen + (more if answer == "all" else [])
    restore_before_delete(everything)
    if answer == "all":
        remove(doc, [o.Name for o in reversed(more)])
    QtCore.QTimer.singleShot(0, lambda name=doc.Name: after_delete(name))
    return True


def after_delete(name):
    """Rebuild halves and layouts that lost one of several inputs."""
    if name in App.listDocuments():
        App.getDocument(name).recompute()
