# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 Zaki ur Rahman

"""Toolbar and menu commands, with their dialogs."""
import os

import FreeCAD as App
import FreeCADGui as Gui

try:
    from PySide import QtWidgets
except ImportError:
    from PySide import QtGui as QtWidgets
from PySide import QtCore

from . import ICONS, features as ft, files, geometry as geo, logic, panels, selftest
from . import windows
from .panels import tell

AXES = panels.AXES


# --------------------------------------------------------------- helpers

def number(value, low=-1e5, high=1e5, decimals=3, suffix=""):
    box = QtWidgets.QDoubleSpinBox()
    box.setDecimals(decimals)
    box.setRange(low, high)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


def choice(items):
    box = QtWidgets.QComboBox()
    box.addItems(list(items))
    return box


def read(widget):
    if isinstance(widget, QtWidgets.QComboBox):
        return widget.currentText()
    if isinstance(widget, QtWidgets.QCheckBox):
        return widget.isChecked()
    return widget.value()


def ask(title, rows):
    """Modal form. rows: [(key, label, widget)]. Returns values or None."""
    dialog = QtWidgets.QDialog(Gui.getMainWindow())
    dialog.setWindowTitle(title)
    form = QtWidgets.QFormLayout(dialog)
    for _, label, widget in rows:
        form.addRow(label, widget)
    box = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    form.addRow(box)
    run = getattr(dialog, "exec_", None) or dialog.exec
    if not run():
        return None
    return {key: read(widget) for key, _, widget in rows}


def edit(obj):
    """Double-click in the tree."""
    try:
        windows.check_free()
        kind = ft.kind(obj)
        if kind == "Separate":
            edit_separation(obj)
        elif kind in ("SideSurface",):
            edit_separation(obj.Separation)  # it only follows the separation
        elif kind == "Rest":
            panels.edit(obj.Component)
        elif kind == "Import":
            edit_import(obj)
        else:
            panels.edit(obj)
    except Exception as exc:
        App.Console.PrintError("Core Cavity Design: %s\n" % exc)
        tell(str(exc))


# -------------------------------------------------------------- commands

COMMANDS = {}


def command(name, text, tip, needs_doc=True, needs_split=False):
    def wrap(func):
        class Command:
            def GetResources(self):
                return {"Pixmap": os.path.join(ICONS, name + ".svg"),
                        "MenuText": text, "ToolTip": tip}

            def IsActive(self):
                doc = App.ActiveDocument
                if needs_split:
                    return doc is not None and bool(panels.all_of(doc, "MoldHalf"))
                return doc is not None or not needs_doc

            def Activated(self, index=0):
                try:
                    windows.check_free()
                    func()
                except Exception as exc:
                    App.Console.PrintError("Core Cavity Design: %s\n" % exc)
                    tell(str(exc), text)
        COMMANDS["Mold_" + name] = Command()
        return func
    return wrap


OWN_FILE = ("This is the mold file itself. Select the part in it and click "
            "Shrinkage; it stays linked.")


def choose_source(title, own_file=OWN_FILE):
    """Ask for a file, and for the solid when a FreeCAD file has several."""
    path = QtWidgets.QFileDialog.getOpenFileName(
        Gui.getMainWindow(), title, "",
        "FreeCAD or Karigar Part (*.FCStd *.fcstd *.kprt);;STEP (*.step *.stp *.STEP *.STP);;"
        "IGES (*.igs *.iges *.IGS *.IGES);;BREP (*.brep *.brp);;"
        "STL (*.stl *.STL);;All supported (*.FCStd *.fcstd *.kprt *.step *.stp *.STEP "
        "*.STP *.igs *.iges *.IGS *.IGES *.brep *.brp *.stl *.STL)")[0]
    if not path:
        return None
    if not files.is_freecad(path):
        return path, "", os.path.splitext(os.path.basename(path))[0]
    doc = App.ActiveDocument
    if doc and doc.FileName and files.same_file(doc.FileName, path):
        raise ValueError(own_file)
    found = files.list_solids(path)
    if len(found) == 1:
        return (path,) + found[0]
    names = ["%s (%s)" % (label, name) for name, label in found]
    got = ask("Which part?", [("part", "Part in this file", choice(names))])
    return (path,) + found[names.index(got["part"])] if got else None


@command("Import", "Import Part",
         "Import and link a FreeCAD, STEP, IGES, BREP or STL part, then ask "
         "for the shrinkage", False)
def import_part():
    source = choose_source("Import part")
    if source is None:
        return
    path, name, label = source
    shape = files.load(path, name)
    doc = App.ActiveDocument or App.newDocument("Mold")
    doc.openTransaction("Import part")
    obj = doc.addObject("Part::FeaturePython", "Part")
    ft.ImportedPart(obj)
    obj.Label = label
    files.set_link(obj, path, name)
    obj.Shape = shape
    ft.ViewFeature(obj.ViewObject)
    doc.recompute()
    doc.commitTransaction()
    Gui.SendMsgToActiveView("ViewFit")
    panels.start("Shrinkage")


def edit_import(obj):
    box = QtWidgets.QMessageBox
    if box.question(Gui.getMainWindow(), obj.Label,
                    "Linked file:\n%s\n\nLink another file instead?" % obj.SourceFile,
                    box.Yes | box.No) != box.Yes:
        return
    source = choose_source("New file for " + obj.Label)
    if source:
        rebuild(obj.Document,
                [(obj, source[0], source[1], files.load(source[0], source[1]))])


@command("Update", "Part Update",
         "Read the linked part again and rebuild the mold. Exported files are not "
         "touched")
def update_part():
    doc = App.ActiveDocument
    parts = [o for o in doc.Objects if hasattr(o, "MoldImport")]
    plates = [o for o in panels.all_of(doc, "Workpiece")
              if o.SizeBy == "Imported file"]
    if not parts and not plates:
        rebuild(doc, [])  # the part is drawn in this file
        return
    if len(parts) + len(plates) == 1:
        got = {o.Name: True for o in parts + plates}
    else:
        got = ask("Part Update",
                  [(o.Name, "Part: " + o.Label, checked(True)) for o in parts]
                  + [(o.Name, "Workpiece file: " + o.Label, checked(False))
                     for o in plates])
    if got is None:
        return
    work, blocks, missing = [], [], []
    for obj in [o for o in parts if got[o.Name]]:
        path, name = files.linked_path(obj), getattr(obj, "SourceObject", "")
        if not path:
            tell("The original file of '%s' was not found. Choose it now, and it "
                 "will stay linked." % obj.Label)
            source = choose_source("Original file of " + obj.Label)
            if source is None:
                return
            path, name = source[:2]
        work.append((obj, path, name, files.load(path, name)))
    for obj in [o for o in plates if got[o.Name]]:
        path = files.linked_path(obj, "BlockFile")
        if path:
            blocks.append((obj, files.load_block(path, obj.BlockObject)))
        else:
            missing.append("%s: its file was not found, so the block was not "
                           "updated. Double-click it to choose the file."
                           % obj.Label)
    rebuild(doc, work, blocks, missing)


@command("UpdateExport", "Update Exported Parts",
         "Put the present cavity, core and other mold parts in the files that were "
         "exported before. Work built on them in FreeCAD files is kept")
def update_exported():
    doc = App.ActiveDocument
    jobs = [o for o in panels.all_of(doc, "Export") if o.Files]
    if not jobs:
        raise ValueError("Nothing was exported yet. First run Export Mold.")
    if len(jobs) > 1:
        got = ask("Update Exported Parts",
                  [(o.Name, "%s (%d files)" % (o.Label, len(o.Files)),
                    checked(o.AutoUpdate)) for o in jobs])
        if got is None:
            return
        jobs = [o for o in jobs if got[o.Name]]
    notes = files.problems(doc)
    if notes:
        raise ValueError("The mold has errors, so the exported files were not "
                         "changed:\n\n- " + "\n- ".join(notes))
    if jobs:
        panels.report_export(jobs, "Update Exported Parts")


def rebuild(doc, work, blocks=(), missing=()):
    """Put new shapes in and rebuild the mold."""
    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
    doc.openTransaction("Update part")
    try:
        for obj, path, name, _ in work:
            files.set_link(obj, path, name)
        for obj, shape in blocks:
            obj.BlockShape = shape
        notes = list(missing) + files.update(doc, [(w[0], w[3]) for w in work])
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()
    if notes:
        tell("Updated, but please check:\n\n- " + "\n- ".join(notes)
             + "\n\nUndo brings the previous state back.", "Part Update")
        return
    text = "Mold updated."
    if any(o.Files for o in panels.all_of(doc, "Export")):
        text += " Exported files are unchanged: use Update Exported Parts for them."
    Gui.getMainWindow().statusBar().showMessage(text, 10000)


def simple(name, text, tip, needs_split=False):
    """A command that opens the panel of the feature with the same name."""
    command(name, text, tip, True, needs_split)(lambda: panels.start(name))


@command("Shrinkage", "Shrinkage",
         "Scale the part up by the plastic shrinkage. 1.2 % gives a scale of 1.012")
def shrinkage():
    doc = App.ActiveDocument
    part = panels.newest_part(doc)
    for obj in panels.all_of(doc, "Shrinkage"):
        if part is not None and obj.Source is not None \
                and obj.Source.Name == part.Name:
            panels.edit(obj)  # one shrinkage per part
            return
    panels.start("Shrinkage")


def checked(value):
    box = QtWidgets.QCheckBox()
    box.setChecked(value)
    return box


class SeparationPanel:
    """Analyse the faces, then correct them by hand."""

    def __init__(self, obj, new):
        self.obj, self.new = obj, new
        self.doc_name, self.window, self.closed = obj.Document.Name, None, False
        self.before, self.name = panels.snapshot(obj), obj.Name
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Separate Core and Cavity")
        lay = QtWidgets.QFormLayout(self.form)
        self.axis = choice(list(AXES) + ["Custom"])
        current = [k for k, v in AXES.items()
                   if (App.Vector(*v) - obj.Direction).Length < 1e-6]
        self.axis.setCurrentText(current[0] if current else "Custom")
        self.tol = number(obj.DraftTolerance, 0, 10, 2, " deg")
        self.vertical = choice(["Cavity", "Core"])
        self.vertical.setCurrentText(obj.VerticalTo)
        self.under = checked(obj.CheckUndercuts)
        lay.addRow("Pull direction (cavity side)", self.axis)
        lay.addRow("Vertical below", self.tol)
        lay.addRow("Vertical walls go to", self.vertical)
        lay.addRow("Find undercuts", self.under)
        self.button(lay, "Use normal of selected face", self.from_face)
        self.button(lay, "Analyse again", self.analyse)
        self.info = QtWidgets.QLabel()
        lay.addRow(self.info)
        lay.addRow(QtWidgets.QLabel("Select faces in the 3D view, then move them to:"))
        self.every = checked(True)
        if ft.kind(obj.Source) == "Layout" and obj.Source.Copies > 1:
            lay.addRow("Same on all copies", self.every)
        for side in (logic.CAVITY, logic.CORE, logic.OTHER):
            self.button(lay, side, lambda *_, s=side: self.move(s))
        self.refresh()

    def button(self, layout, text, func):
        b = QtWidgets.QPushButton(text)
        b.clicked.connect(lambda *_: self.safe(func))
        layout.addRow(b)

    def safe(self, func):
        try:
            func()
        except Exception as exc:
            tell(str(exc))

    def refresh(self):
        c, k = len(self.obj.CavityFaces), len(self.obj.CoreFaces)
        self.info.setText("Cavity (blue): %d\nCore (orange): %d\nOther (magenta): %d"
                          % (c, k, self.obj.FaceCount - c - k))

    def faces(self):
        ids = [int(n[4:]) - 1 for sel in Gui.Selection.getSelectionEx()
               if sel.Object is self.obj or sel.Object.Name == self.obj.Name
               for n in sel.SubElementNames if n.startswith("Face")]
        if not ids:
            raise ValueError("Select faces of the coloured part first.")
        return ids

    def from_face(self):
        face = self.obj.Shape.Faces[self.faces()[0]]
        _, normal = geo.samples(face)[0]
        self.obj.Direction = normal
        self.axis.setCurrentText("Custom")
        self.analyse()

    def analyse(self):
        if self.axis.currentText() != "Custom":
            self.obj.Direction = App.Vector(*AXES[self.axis.currentText()])
        self.obj.DraftTolerance = self.tol.value()
        self.obj.VerticalTo = self.vertical.currentText()
        self.obj.CheckUndercuts = self.under.isChecked()
        self.obj.Proxy.analyse(self.obj)
        self.refresh()

    def move(self, side):
        ids = set(self.faces())
        if self.every.isChecked():
            ids = {k for i in ids for k in ft.same_faces(self.obj, i)}
        cavity, core = set(self.obj.CavityFaces) - ids, set(self.obj.CoreFaces) - ids
        if side == logic.CAVITY:
            cavity |= ids
        elif side == logic.CORE:
            core |= ids
        self.obj.CavityFaces, self.obj.CoreFaces = sorted(cavity), sorted(core)
        Gui.Selection.clearSelection()
        self.refresh()

    def forget(self, obj):
        if not self.closed and obj.Name == self.name:
            self.abandon()

    def abandon(self):
        self.closed = True
        windows.finish(self)

    def accept(self):
        doc = self.obj.Document
        if self.new:
            for side in (logic.CAVITY, logic.CORE, logic.OTHER):
                if side == logic.OTHER and not ft.side_faces(self.obj, side):
                    continue
                surf = ft.create(doc, ft.SideSurface, side + " surface",
                                 Separation=self.obj, Side=side)
                surf.ViewObject.ShapeColor = ft.COLORS[side]
                surf.ViewObject.Visibility = False
        self.obj.Proxy.remember_manual(self.obj)
        self.obj.LostManual = 0
        self.obj.touch()
        doc.recompute()
        doc.commitTransaction()
        self.abandon()
        notes = files.problems(doc)
        if notes:
            tell("These features need attention:\n\n- " + "\n- ".join(notes))
        return True

    def reject(self):
        if self.closed:
            return True
        self.abandon()
        doc = App.getDocument(self.doc_name)
        doc.abortTransaction()
        if self.new:
            obj = doc.getObject(self.name)
            if obj is not None:
                if obj.Source is not None:
                    obj.Source.ViewObject.Visibility = True
                doc.removeObject(self.name)
        else:
            panels.restore(self.obj, self.before)
        doc.recompute()
        return True


def edit_separation(obj, new=False):
    windows.check_free()
    if not new:
        obj.Document.openTransaction("Edit separation")
    obj.ViewObject.Visibility = True
    windows.show(SeparationPanel(obj, new))


@command("Position", "Position Part",
         "Turn a part and set its distance and height from another part")
def position():
    ends = panels.final_parts(App.ActiveDocument)
    if ends and all(ft.kind(o) == "Position" for o in ends):
        panels.edit(ends[-1])
    else:
        panels.start("Position")


@command("Layout", "Multi-Cavity Layout",
         "Several cavities in one mold: a pair, a rectangular or a circular pattern, "
         "or different parts together")
def layout():
    job = panels.latest(App.ActiveDocument, "Layout")
    if job is not None:
        panels.edit(job)
    else:
        panels.start("Layout")


@command("Separate", "Separate Core and Cavity",
         "Sort the faces into cavity side, core side and other, by pull direction")
def separate():
    doc = App.ActiveDocument
    src = panels.latest(doc, "Layout")
    parts = panels.final_parts(doc)
    if src is None and len(parts) > 1 and panels.confirm(
            "This file has %d parts:\n\n- %s\n\nPut all of them in this mold?"
            % (len(parts), "\n- ".join(o.Label for o in parts)),
            "Separate Core and Cavity"):
        src = ft.create(doc, ft.Layout, "Cavity layout", Sources=parts)
        doc.recompute()
        if src.Proxy.error:
            message = src.Proxy.error
            panels.remove(doc, [src.Name])
            raise ValueError(message)
        for part in parts:
            part.ViewObject.Visibility = False
    src = src or (parts[-1] if parts else None)
    if src is None:
        raise ValueError("First import a part. For a part drawn in this file, "
                         "click Shrinkage and pick it there.")
    doc.openTransaction("Separate core and cavity")
    obj = ft.create(doc, ft.Separate, "Core cavity separation", Source=src)
    doc.recompute()
    if obj.Proxy.error:
        message, name = obj.Proxy.error, obj.Name
        doc.abortTransaction()
        panels.remove(doc, [name])
        raise ValueError(message)
    src.ViewObject.Visibility = False
    edit_separation(obj, True)


simple("Extract", "Extract Faces", "Copy faces to a new surface")
simple("Offset", "Offset Surface", "Offset a surface")
simple("SplitSurface", "Split Surface",
       "Split one surface with another and keep the outer side, the inner side or both")
simple("Trim", "Trim Surfaces",
       "Two crossing surfaces cut each other and become one joined surface")
simple("Join", "Join Surfaces", "Sew two or more surfaces into one")
simple("Pattern", "Copy to All Cavities",
       "Repeat the surfaces or sketches of one cavity on every cavity of the layout")


simple("PartingLine", "Parting Line",
       "Main parting line and openings, or a custom line from picked edges")
simple("RunOff", "Run-off Surface",
       "Build the outer parting surface from the parting line")


simple("ShutOff", "Shut-off Surfaces",
       "Close openings of the part, combined or separate")
simple("Extrude", "Extrude Parting Edges",
       "Extrude edges by a length or up to a plane, on one side or symmetric")
simple("Blend", "Blend Surface",
       "Smooth surface through 2, 3 or 4 curves: two main curves and one or two "
       "cross curves that join them")
simple("Fill", "Fill Surface", "Surface inside a loop of edges")
simple("Workpiece", "Workpiece", "Create the block around the part")
@command("MoldHalf", "Split Mold",
         "Remove the part from the block and cut it into cavity and core")
def split_mold():
    doc = App.ActiveDocument
    sep = panels.separation(doc)
    for half in panels.all_of(doc, "MoldHalf"):
        if half.Separation is not None and half.Separation.Name == sep.Name:
            panels.edit(half)
            return
    panels.start("MoldHalf")


simple("Component", "Split Component",
       "Cut a punch, slider, lifter or insert out of the cavity or core with a "
       "surface or a sketch. Available after Split Mold", True)
simple("SideCore", "Slider or Lifter from Faces",
       "Make a simple slider or lifter block from undercut faces or your own "
       "solid. Available after Split Mold", True)


@command("OpenMold", "Open Mold", "Move all mold parts apart, or close them with 0")
def open_mold():
    halves = files.mold_parts(App.ActiveDocument)
    if not halves:
        raise ValueError("First run Split Mold.")
    now = halves[0].OpenDistance.Value or 50
    got = ask("Open mold", [("d", "Distance for each half",
                             number(now, 0, suffix=" mm"))])
    if got is None:
        return
    for half in halves:
        half.OpenDistance = got["d"]
        half.Proxy.place(half)
        half.purgeTouched()
    halves[0].Separation.ViewObject.Visibility = got["d"] > 0


@command("Export", "Export Mold",
         "Export cavity, core, sliders and lifters, always in closed position")
def export():
    job = panels.latest(App.ActiveDocument, "Export")
    if job is not None:
        panels.edit(job)
    else:
        panels.start("Export")


@command("SelfTest", "Self Test",
         "Check that all geometry steps work in this FreeCAD version", False)
def self_test():
    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
    try:
        report = selftest.run()
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()
    App.Console.PrintMessage(report + "\n")
    tell(report, "Self Test")


GROUPS = (
    ("Part", ("Import", "Update", "Shrinkage", "Position", "Layout",
              "Separate")),
    ("Surfaces", ("Extract", "Offset", "SplitSurface", "Trim", "Join",
                  "Pattern")),
    ("Parting", ("PartingLine", "RunOff", "ShutOff", "Extrude", "Blend", "Fill")),
    ("Mold", ("Workpiece", "MoldHalf", "Component", "SideCore", "OpenMold", "Export",
              "UpdateExport", "SelfTest")))


def register():
    for name, cmd in COMMANDS.items():
        Gui.addCommand(name, cmd)
    return [(title, ["Mold_" + n for n in names]) for title, names in GROUPS]
