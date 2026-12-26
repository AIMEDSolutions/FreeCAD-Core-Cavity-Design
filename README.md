# Core Cavity Design for FreeCAD

A FreeCAD workbench that turns a plastic part into the core and cavity of an injection mold: shrinkage, multi-cavity
layout, parting line and parting surfaces, mold split, punches, sliders and lifters.

![Core and cavity of a mold with two parts, opened](docs/core_cavity.png)

اردو میں ہدایات: [README_ur.md](README_ur.md)

The mold base itself (plates, pins, screws) is made with a second workbench,
[Mold Design](https://github.com/AIMEDSolutions/FreeCAD-Mold-Design).

## Installation

Needs FreeCAD 1.0 or newer. Tested with FreeCAD 26.3 on Linux and on Windows 11.

**From this repository:** in FreeCAD open *Edit > Preferences > Addon Manager*, add
`https://github.com/AIMEDSolutions/FreeCAD-Core-Cavity-Design` with branch `main` to the custom repositories, then
install *Core Cavity Design* with *Tools > Addon manager*.

**By hand:** download the repository as a ZIP file and unpack it into FreeCAD's `Mod` folder. In the Python console,
`App.getUserAppDataDir()` prints the folder that contains `Mod`. Restart FreeCAD.

If you used the older version called *Mold Design* (0.8.2 or before), delete its folder `MoldDesign` first. Your files
stay usable.

Run **Self Test** once. Every line should say OK.

## Working with the commands

- Start the command first, then pick in the 3D view or the tree while its window is open. A second click, or
  **Remove marked**, takes an item out of the list.
- Windows can be moved anywhere; place and size are remembered. One window is open at a time.
- **Preview** shows the result, **OK** keeps it, **Cancel** takes everything back.
- Double-click a feature in the tree to change it.
- When you delete a feature, the features built on it are listed: delete all, only this one, or cancel.

## Steps

1. **Import Part**: FreeCAD file, STEP, IGES, BREP or STL. It asks for the shrinkage. After a second part,
   **Position Part** opens by itself.
2. **Part Update** reads the part (and an imported workpiece) again and rebuilds the mold. Exported files do not change.
3. **Position Part** turns a part and sets its distance from another part, as a gap or from centre to centre.
4. **Multi-Cavity Layout**: a pair (turned, same way or mirrored), rectangular, circular, or different parts in their
   own places. It can also change the layout of a finished mold.
5. **Separate Core and Cavity**: blue is cavity, orange is core, pink is undercut or not yet sorted.
   **Same on all copies** applies a change by hand to every copy.
6. **Parting Line**: automatic loops, or your own line from picked edges, repeated on every copy.
   When edges are picked, **One click takes** one edge, tangent edges or a complete loop.
7. **Run-off Surface** builds one outer parting surface for all cavities. A closed sketch can give its outline.
8. **Shut-off Surfaces** close openings: flat for flat loops, on the wall itself for openings in a wall of revolution,
   and a free patch elsewhere. A warning appears in the Report view if a patch bulges far out of its opening; make that
   one with Extrude, Fill and Join.
9. **Extrude Parting Edges**: by a length or up to a face or plane, on one side or symmetric.
10. **Split Surface**, **Trim Surfaces**, **Blend**, **Fill**, **Extract**, **Offset** and **Join** for other surfaces.
11. **Copy to All Cavities** repeats a surface or sketch of one cavity on every cavity and follows the layout.
    Use the copies in **Split Component** to make the punches of all cavities at once.
12. **Workpiece**, **Split Mold**, **Split Component**, **Slider or Lifter from Faces**, **Open Mold**.
13. **Export Mold**: in FreeCAD format every file holds a Part Design Body, ready for further work.
    **One of each kind** saves one punch of each kind, **All copies** saves all of them.
14. **Update Exported Parts** puts the new shape into the exported files. In FreeCAD files your later features stay.
    If one of them would break, the file is not changed and the feature is named.

## Limits

- Later features are kept only in FreeCAD files. STEP and other formats are written again.
- External geometry of sketches in exported files is not connected again by itself.
- Sliders and lifters are made for each cavity by itself, and are plain blocks without locks, rails or angle pins.
- Symmetric extrusion works up to flat faces and planes, not up to round ones.
- After a large change of the part, some picked edges may have to be picked again. Part Update tells you which.
- STL parts are slow and less reliable.

**Check the mold parts before you cut steel.**

## Help and bugs

Please open an [issue](https://github.com/AIMEDSolutions/FreeCAD-Core-Cavity-Design/issues) with your FreeCAD version
(*Help > About FreeCAD > Copy to clipboard*), what you did, the result of **Self Test**, and a small example file if you
can share one.

## How it was made

Designed and directed by Zaki ur Rahman, mold designer, at AIMED Solutions. The code was written with the help of an
AI assistant (Claude by Anthropic).

## License

Copyright (c) 2026 Zaki ur Rahman

LGPL-2.1-or-later, see [LICENSE](LICENSE). The software comes without any warranty.
