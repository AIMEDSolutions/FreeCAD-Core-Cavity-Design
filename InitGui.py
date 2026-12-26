# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 Zaki ur Rahman

# FreeCAD runs this file with exec(), so imports live inside the methods.
import FreeCADGui


class MoldDesignWorkbench(FreeCADGui.Workbench):
    MenuText = "Core Cavity Design"
    ToolTip = "Core and cavity separation for plastic parts"

    def __init__(self):
        import os
        import moldwb
        self.__class__.Icon = os.path.join(moldwb.ICONS, "Workbench.svg")

    def Initialize(self):
        from moldwb import commands
        for title, names in commands.register():
            self.appendToolbar("Mold " + title, names)
            self.appendMenu(["&Core Cavity", title], names)

    def Activated(self):
        pass

    def Deactivated(self):
        pass

    def GetClassName(self):
        return "Gui::PythonWorkbench"


FreeCADGui.addWorkbench(MoldDesignWorkbench())
