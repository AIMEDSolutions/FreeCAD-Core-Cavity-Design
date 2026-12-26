# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 Zaki ur Rahman

"""Reading linked parts, updating them, and exporting the mold."""
import os
import zipfile

import FreeCAD as App
import Part

from . import features as ft, geometry as geo, logic

FORMATS = {"STEP (.step)": ".step", "FreeCAD (.FCStd)": ".FCStd",
           "Karigar Part (.kprt)": ".kprt",
           "IGES (.igs)": ".igs", "BREP (.brep)": ".brep", "STL (.stl)": ".stl"}


# ---------------------------------------------------------- FreeCAD files

class FreeCADFile:
    """Use a .FCStd file. If it is already open, its live state is used."""

    def __init__(self, path):
        self.path = os.path.abspath(path)

    def __enter__(self):
        self.active = App.ActiveDocument.Name if App.ActiveDocument else None
        self.before = set(App.listDocuments())
        for doc in App.listDocuments().values():
            if doc.FileName and same_file(doc.FileName, self.path):
                self.doc = doc
                return doc
        self.doc = App.openDocument(self.path, True)
        return self.doc

    def __exit__(self, *_):
        for name in set(App.listDocuments()) - self.before:
            App.closeDocument(name)
        if self.active and self.active in App.listDocuments():
            App.setActiveDocument(self.active)


def same_file(a, b):
    return (os.path.normcase(os.path.realpath(a))
            == os.path.normcase(os.path.realpath(b)))


def solids_in(doc):
    """Finished solids: no body features and no inputs of other shapes first."""
    final, inputs = [], []
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or not hasattr(shape, "Solids") or shape.isNull() \
                or not shape.Solids:
            continue
        parent = obj.getParentGeoFeatureGroup()
        if parent is not None and parent.isDerivedFrom("PartDesign::Body"):
            continue
        used = any(hasattr(o, "Shape") and o is not parent for o in obj.InList)
        (inputs if used else final).append(obj)
    return final + inputs


def list_solids(path):
    """[(internal name, label)] of the solids in a FreeCAD file."""
    with FreeCADFile(path) as doc:
        found = [(o.Name, o.Label) for o in solids_in(doc)]
    if not found:
        raise ValueError("This FreeCAD file contains no solid.")
    return found


def is_freecad(path):
    """FreeCAD files, and Karigar Part and Assembly files, which are the same."""
    return path.lower().endswith((".fcstd", ".kprt", ".kasm"))


def load(path, name=""):
    """A copy of the part's shape from any supported file."""
    if not is_freecad(path):
        return geo.read_part(path)
    with FreeCADFile(path) as doc:
        obj = doc.getObject(name)
        if obj is None:
            raise ValueError("The linked object is no longer in %s. Import the "
                             "part again." % os.path.basename(path))
        if not obj.isValid():
            raise ValueError("The part '%s' has an error in its own file. "
                             "Repair it there first." % obj.Label)
        shape = obj.Shape.copy()
        shape.Placement = obj.getGlobalPlacement()
        return geo.solidify(shape)


def set_link(obj, path, name):
    for kind, prop, doc in (
            ("App::PropertyBool", "MoldImport", "Imported part"),
            ("App::PropertyString", "SourceFile", "Linked file"),
            ("App::PropertyString", "SourceObject", "Object in the linked file")):
        if prop not in obj.PropertiesList:
            obj.addProperty(kind, prop, "Mold", doc)
    obj.SourceFile, obj.SourceObject = os.path.abspath(path), name


def load_block(path, name):
    return geo.merge_block(load(path, name))


def linked_path(obj, prop="SourceFile"):
    """The linked file, also when it moved together with the mold file."""
    path = getattr(obj, prop, "")
    if path and os.path.isfile(path):
        return path
    if path and obj.Document.FileName:
        beside = os.path.join(os.path.dirname(obj.Document.FileName),
                              os.path.basename(path.replace("\\", "/")))
        if os.path.isfile(beside):
            return beside
    return ""


# ---------------------------------------------------------------- update

PICKS = {"Extrude": ("Edges", "Limit"), "Blend": ("Edges",), "Fill": ("Edges",),
         "PartingLine": ("Edges",), "Extract": ("Faces",), "SideCore": ("Faces",),
         "Component": ("Faces",)}


def pick_properties(obj):
    return PICKS.get(ft.kind(obj), ())


def link_properties(obj):
    """Every property that points at faces or edges, for any kind of object."""
    return [p for p in obj.PropertiesList
            if obj.getTypeIdOfProperty(p).startswith("App::PropertyLinkSub")
            and not p.startswith("External")]


def record_picks(doc, properties=pick_properties):
    """Signature of every picked face and edge, before the part changes."""
    out = []
    for obj in doc.Objects:
        for prop in properties(obj):
            value = getattr(obj, prop, None)
            if not value:
                continue
            single = isinstance(value, tuple) and not isinstance(value[0], tuple)
            items = []
            for owner, name in flat([value] if single else value):
                try:
                    sig = geo.signature(owner.Shape.getElement(name))
                except Exception:
                    sig = None
                items.append((owner, name, sig))
            if any(sig for _, _, sig in items):
                out.append((obj, prop, items))
    return out


def repair_picks(records):
    """Point picks at the same geometry again. Returns (changed, lost labels)."""
    changed, lost, cache = False, set(), {}
    for obj, prop, items in records:
        new = []
        for owner, name, sig in items:
            if sig is None:  # a whole object, a vertex or a datum plane
                new.append((owner, name))
                continue
            kind = "Face" if name.split(".")[-1].startswith("Face") else "Edge"
            key = (owner.Name, kind)
            if key not in cache:
                subs = owner.Shape.Faces if kind == "Face" else owner.Shape.Edges
                cache[key] = [("Seam", (0, 0, 0), (0, 0, 0), 0)
                              if getattr(s, "Degenerated", False)
                              else geo.signature(s) for s in subs]
            size = max(owner.Shape.BoundBox.DiagonalLength, 1e-6)
            i = logic.best_match(sig, cache[key], size)
            if i is None:
                lost.add(obj.Label)
                new.append((owner, name))
            else:
                new.append((owner, "%s%d" % (kind, i + 1)))
        single = obj.getTypeIdOfProperty(prop).startswith("App::PropertyLinkSub") \
            and "List" not in obj.getTypeIdOfProperty(prop)
        value = getattr(obj, prop)
        now = flat([value] if single and value else value or [])
        if [n for _, n in new] != [n for _, n in now]:
            if single:
                setattr(obj, prop, (new[0][0], [n for _, n in new]))
            else:
                setattr(obj, prop, [(o, (n,)) for o, n in new])
            changed = True
    return changed, lost


def repair_all(doc, records):
    """Repair and rebuild until nothing changes. Returns lost labels."""
    lost = set()
    for _ in range(4):  # picks can sit on surfaces made from other picks
        changed, lost = repair_picks(records)
        if not changed:
            break
        doc.recompute()
    return lost


def flat(links):
    return [(o, n) for o, names in links
            for n in ([names] if isinstance(names, str) else names)]


def update(doc, shapes):
    """Put new shapes in the imported parts and rebuild. Returns warnings."""
    separations = [o for o in doc.Objects if ft.kind(o) == "Separate"]
    records = record_picks(doc)
    for sep in separations:
        sep.Proxy.remember_manual(sep)
    for obj, shape in shapes:
        obj.Shape = shape
    for sep in separations:
        sep.FaceCount = 0  # analyse again
    doc.recompute()
    lost = repair_all(doc, records)
    notes = ["%s: a picked edge or face was not found again. Check it." % name
             for name in sorted(lost)]
    for sep in separations:
        if sep.LostManual:
            notes.append("%s: %d hand-assigned face(s) were not found again. "
                         "Double-click it and check the colours."
                         % (sep.Label, sep.LostManual))
    return notes + problems(doc)


def relink(sep, source):
    """Base an existing separation, and the mold after it, on another part."""
    doc = sep.Document
    records = record_picks(doc)
    sep.Proxy.remember_manual(sep)
    sep.Source = source
    sep.FaceCount = 0
    doc.recompute()
    repair_all(doc, records)


def problems(doc):
    return ["%s: %s" % (o.Label, o.Proxy.error or "has an error")
            for o in doc.Objects
            if ft.kind(o) and (o.Proxy.error or not o.isValid())]


# ---------------------------------------------------------------- export

def mold_parts(doc):
    """The finished pieces: parts that were cut further are left out."""
    cut = {x.Name for o in doc.Objects if ft.kind(o) == "Component"
           for x in o.Sources}
    return [o for o in doc.Objects if ft.is_mold_part(o) and o.Name not in cut]


def closed_shape(obj):
    """Shape in the closed position, even while the mold is shown open."""
    return geo.closed(obj.Shape)


def export_shape(obj, one=True):
    """Shape for the file. A component that holds the same piece in every
    cavity, such as the punches of a cavity layout, gives one of each kind."""
    shape = closed_shape(obj)
    if not one or ft.kind(obj) != "Component" or len(shape.Solids) < 2:
        return shape
    layout = obj.Separation.Source if obj.Separation is not None else None
    cavities, moves = [], []
    if ft.kind(layout) == "Layout" and layout.Copies > 1:
        each = len(layout.Shape.Solids) // layout.Copies
        cavities = [Part.makeCompound(layout.Shape.Solids[k * each:(k + 1) * each])
                    for k in range(layout.Copies)]
        moves = layout.Proxy.matrices(layout)
    return geo.one_of_each(shape.Solids, cavities, moves)


def targets(objs, folder, base, ext, single):
    """[(path, objects)] that an export will write."""
    if single:
        return [(os.path.join(folder, logic.file_name(base) + ext), list(objs))]
    out, used = [], set()
    for obj in objs:
        stem = name = logic.file_name("%s - %s" % (base, obj.Label))
        n = 2
        while name.lower() in used:
            name = "%s %d" % (stem, n)
            n += 1
        used.add(name.lower())
        out.append((os.path.join(folder, name + ext), [obj]))
    return out


def write(path, objs, add_body=False, one=True):
    """Write a new file; an existing one is replaced."""
    ext = os.path.splitext(path)[1].lower()
    items = [(o.Label, export_shape(o, one)) for o in objs]
    if ext in (".brep", ".stl"):
        import Part
        shape = items[0][1] if len(items) == 1 else Part.makeCompound(
            [s for _, s in items])
        if ext == ".brep":
            shape.exportBrep(path)
        else:
            import MeshPart
            MeshPart.meshFromShape(Shape=shape, LinearDeflection=0.02,
                                   AngularDeflection=0.2).write(path)
        return
    active = App.ActiveDocument.Name if App.ActiveDocument else None
    doc = App.newDocument("MoldExport")
    try:
        if ext in (".fcstd", ".kprt"):
            if ext == ".kprt":  # opens in Part Design in Karigar
                doc.Meta = dict(doc.Meta, KarigarType="Part")
            for obj in objs:
                add_part(doc, obj, add_body, one)
            doc.recompute()
            doc.saveAs(path)
        else:
            new = []
            for label, shape in items:
                obj = doc.addObject("Part::Feature", "Mold")
                obj.Label, obj.Shape = label, shape
                new.append(obj)
            doc.recompute()
            import Import
            Import.export(new, path)
    finally:
        App.closeDocument(doc.Name)
        if active:
            App.setActiveDocument(active)
    if not os.path.isfile(path) or not os.path.getsize(path):
        raise ValueError("The file was not written: " + path)


def add_part(doc, source, add_body, one=True):
    """Put a mold part in an export file, ready for Part Design."""
    obj = doc.addObject("Part::Feature", "Mold")
    obj.Label, obj.Shape = source.Label, export_shape(source, one)
    tag(obj, source)
    if add_body:
        import PartDesign  # noqa: F401, registers the body type
        body = doc.addObject("PartDesign::Body", "Body")
        body.Label = source.Label + " design"
        body.BaseFeature = obj
        if App.GuiUp:
            obj.ViewObject.Visibility = False
    return obj


def tag(obj, source):
    """Remember which mold part an exported object comes from."""
    if "MoldPart" not in obj.PropertiesList:
        obj.addProperty("App::PropertyString", "MoldPart", "Mold",
                        "Mold part that Update Exported Parts puts in here")
        obj.setEditorMode("MoldPart", 1)
    obj.MoldPart = source.Name


def holds_parts(path):
    """True for a FreeCAD file with exported mold parts, whichever job wrote it."""
    if not is_freecad(path) or not os.path.isfile(path):
        return False
    try:
        with zipfile.ZipFile(path) as z:
            return b'"MoldPart"' in z.read("Document.xml")
    except (OSError, KeyError, zipfile.BadZipFile):
        return False


def opened(path):
    """The document when this file is open in FreeCAD, else None."""
    for doc in App.listDocuments().values():
        if doc.FileName and same_file(doc.FileName, path):
            return doc
    return None


def broken(doc):
    return {o.Name: o.Label for o in doc.Objects if not o.isValid()}


def refresh(doc, objs, add_body, one=True):
    """Put new shapes in the exported objects and keep all work built on them.

    Returns (labels that broke, labels whose picked face was not found again).
    """
    import PartDesign  # noqa: F401
    before = broken(doc)
    records = record_picks(doc, link_properties)
    found = [o for o in doc.Objects if hasattr(o, "MoldPart")] or [
        o for o in doc.Objects if o.TypeId == "Part::Feature" and o.Shape.Solids]
    for source in objs:
        i = logic.pick_target(source.Name, source.Label,
                              [(getattr(o, "MoldPart", ""), o.Label) for o in found])
        if i is None or (i == 0 and len(found) == 1 and len(objs) > 1
                         and found[0].Label != source.Label
                         and getattr(found[0], "MoldPart", "") != source.Name):
            add_part(doc, source, add_body, one)
            continue
        obj = found[i]
        place = obj.Placement  # the user may have moved it
        obj.Shape = export_shape(source, one)
        obj.Placement = place
        tag(obj, source)
    doc.recompute()
    lost = repair_all(doc, records)
    bad = [label for name, label in broken(doc).items() if name not in before]
    return bad, sorted(lost)


def update_file(path, objs, add_body=False, one=True):
    """Update a FreeCAD export in place. Returns (written, notes, needs repair).

    A file that is open is updated there and left for the user to save. A closed
    file is saved only when nothing in it breaks.
    """
    name = os.path.basename(path)
    doc, active = opened(path), App.ActiveDocument
    active = active.Name if active else None
    live = doc is not None
    if not live:
        doc = App.openDocument(path, True)
    try:
        doc.openTransaction("Update exported part")
        bad, lost = refresh(doc, objs, add_body, one)
        doc.commitTransaction()
        notes = ["%s: '%s' used a face or edge that was not found again. Check it."
                 % (name, x) for x in lost if x not in bad]
        if live:
            notes.append("%s is open, so it was updated there. Check it and save it."
                         % name)
            if bad:
                notes.append("%s: these features need repair: %s"
                             % (name, ", ".join(bad)))
            return True, notes, False
        if bad:
            return False, ["%s was not changed, because these features in it would "
                           "break: %s" % (name, ", ".join(bad))], True
        doc.save()
        return True, notes, False
    finally:
        if not live:
            App.closeDocument(doc.Name)
        if active and active in App.listDocuments():
            App.setActiveDocument(active)


def one(job):
    return getattr(job, "Repeated", "One of each kind") == "One of each kind"


def export_targets(job):
    return targets(job.Parts, job.Folder, job.Base or job.Document.Label,
                   FORMATS[job.Format], job.Single)


def run_export(job):
    """Write or update the files of an Export feature.

    Returns (file names, notes, [(path, parts)] of files that need repair).
    """
    if not os.path.isdir(job.Folder):
        raise ValueError("The export folder was not found: %s" % job.Folder)
    bad = [o.Label for o in job.Parts if o.Proxy.error or not o.isValid()]
    if bad:
        raise ValueError("Nothing was exported, because these parts have errors: "
                         + ", ".join(bad))
    out = export_targets(job)
    mine = [os.path.normcase(os.path.abspath(p)) for p in job.Files]

    def keeps(path):  # a FreeCAD file of this export may hold further work
        return (is_freecad(path) and os.path.isfile(path)
                and (os.path.normcase(os.path.abspath(path)) in mine
                     or holds_parts(path)))
    for path, _ in out:
        if opened(path) is not None and not keeps(path):
            raise ValueError("Close this file in FreeCAD first, then export "
                             "again: " + os.path.basename(path))
    names, notes, repair = [], [], []
    for path, objs in out:
        if keeps(path):
            done, more, broke = update_file(path, objs, job.AddBody, one(job))
            notes += more
            if broke:
                repair.append((path, objs))
            if done:
                names.append(os.path.basename(path))
        else:
            write(path, objs, job.AddBody, one(job))
            names.append(os.path.basename(path))
    if not job.Base:
        job.Base = job.Document.Label
    job.Files = [p for p, _ in out]
    job.purgeTouched()
    return names, notes, repair
