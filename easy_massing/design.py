# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Joolim Lee
"""The new buildings: one map layer in one file, which the plugin and the QGIS editing tools both change."""
import glob
import os
import re
import sqlite3
import tempfile
import time
import uuid

from osgeo import ogr, osr
from qgis.core import (QgsDefaultValue, QgsFeature, QgsFillSymbol, QgsPalLayerSettings, QgsProject, QgsSingleSymbolRenderer, QgsTextBufferSettings,
                       QgsTextFormat, QgsVectorLayer, QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtCore import QObject, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor

from . import engine, masses
from .texts import tr

ROLE = "easy_massing/role"
STEPS = 50
COLUMNS = (("uid", "uid"), ("name", "name"), ("floors", "floors"), ("storey", "storey_m"), ("above", "above_m"))


def temp_folder():
    return os.path.join(tempfile.gettempdir(), "easy_massing_design")


def create_file(path, wkt):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    srs = osr.SpatialReference()
    srs.ImportFromWkt(wkt)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(path)
    if ds is None:
        raise engine.SurfaceError("write", path)
    lyr = ds.CreateLayer("design", srs, ogr.wkbMultiPolygon)
    for n, t in (("uid", ogr.OFTString), ("name", ogr.OFTString), ("floors", ogr.OFTInteger), ("storey_m", ogr.OFTReal), ("above_m", ogr.OFTReal)):
        lyr.CreateField(ogr.FieldDefn(n, t))
    lyr = ds = None


def next_name(name, taken):
    """The next free name: "Tower" gives "Tower 2", "Building 1" gives "Building 2"."""
    hit = re.match(r"^(.*\D)(\d+)$", name)
    stem, n = (hit.group(1), int(hit.group(2)) + 1) if hit else (name + " ", 2)
    while f"{stem}{n}" in taken:
        n += 1
    return f"{stem}{n}"


def same(a, b):
    return len(a) == len(b) and all(
        all(x[k] == y[k] for k, _ in COLUMNS) and (x["geom"] is y["geom"] or x["geom"].equals(y["geom"])) for x, y in zip(a, b))


class Design(QObject):
    """Buildings are {"uid", "name", "geom", "floors", "storey", "above"}; above None means: on the roof below, or on the ground."""
    changed = pyqtSignal()
    removed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.reread)
        self.clear()

    def clear(self):
        self.timer.stop()
        self.layer = None
        self.masses, self.skipped = [], 0
        self.history, self.at = [[]], 0
        self.project_file = self.path = ""
        self.copied, self.missing, self.broken = None, "", False

    # ---- file and layer
    def target(self):
        """Where the design belongs: next to the project, or in the temporary folder."""
        p = QgsProject.instance().absoluteFilePath()
        if p:
            return os.path.splitext(p)[0] + "_easy_massing.gpkg"
        return os.path.join(temp_folder(), time.strftime("%Y%m%d_%H%M%S") + ".gpkg")

    def temporary(self):
        return self.layer is not None and os.path.normcase(os.path.abspath(self.path)).startswith(os.path.normcase(os.path.abspath(temp_folder())))

    def editing(self):
        return self.layer is not None and self.layer.isEditable()

    @staticmethod
    def siblings():
        """Design files next to the project, the newest number last."""
        p = QgsProject.instance().absoluteFilePath()
        if not p:
            return []
        stem = os.path.splitext(p)[0] + "_easy_massing"
        found = [(1, stem + ".gpkg")] if os.path.exists(stem + ".gpkg") else []
        for f in glob.glob(glob.escape(stem) + "_*.gpkg"):
            n = f[len(stem) + 1:-5]
            if n.isdigit():
                found.append((int(n), f))
        return [f for _, f in sorted(found)]

    def copy_of(self, path):
        """The file next to the project that was copied from this temporary one, if there is one."""
        for f in self.siblings():
            try:
                db = sqlite3.connect(f)
                try:
                    row = db.execute("SELECT description FROM gpkg_contents WHERE table_name = 'design'").fetchone()
                finally:
                    db.close()
            except sqlite3.Error:
                continue
            if row and row[0] == os.path.basename(path):
                return f
        return None

    def find(self):
        """The design of the open project: its layer, or else the file next to the project."""
        if self.layer is not None:
            return True
        self.missing = ""
        near = self.siblings()
        for lyr in QgsProject.instance().mapLayers().values():
            if lyr.customProperty(ROLE) != "design":
                continue
            if not lyr.isValid():       # the temporary folder was emptied, or the project was moved
                old = lyr.source().split("|")[0]
                new = self.copy_of(old) or (near[-1] if near else None)
                if new:
                    lyr.setDataSource(new.replace("\\", "/") + "|layername=design", lyr.name(), "ogr")
                if not lyr.isValid():
                    self.missing = old
                    continue
                QgsProject.instance().setDirty(True)        # the project file still has the old path
            self.attach(lyr)
            return True
        if near and not self.missing:
            self.load(near[-1])
            return True
        return False

    def ensure(self, crs):
        if self.layer is None and not self.find():
            path = self.target()
            create_file(path, engine._wkt(crs))
            self.load(path)

    def load(self, path):
        lyr = QgsVectorLayer(path + "|layername=design", tr("New buildings (design)"), "ogr")
        if not lyr.isValid() or any(lyr.fields().indexOf(n) < 0 for _, n in COLUMNS):
            raise engine.SurfaceError("design_file", path)
        c = QColor("#C4593B")
        lyr.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple({"color": c.name(), "outline_color": c.darker(150).name(), "outline_width": "0.3"})))
        s = QgsPalLayerSettings()
        s.fieldName = "\"name\" || ' · ' || \"floors\" || 'F'"
        s.isExpression = True
        t, b = QgsTextFormat(), QgsTextBufferSettings()
        t.setSize(9)
        b.setEnabled(True)
        b.setSize(.8)
        t.setBuffer(b)
        s.setFormat(t)
        lyr.setLabeling(QgsVectorLayerSimpleLabeling(s))
        lyr.setLabelsEnabled(True)
        for n, v in (("uid", "uuid('WithoutBraces')"), ("floors", "5"), ("storey_m", "3.3")):   # for shapes drawn with the QGIS tools
            lyr.setDefaultValueDefinition(lyr.fields().indexOf(n), QgsDefaultValue(v))
        lyr.setCustomProperty(ROLE, "design")
        P = QgsProject.instance()
        P.addMapLayer(lyr, False)
        P.layerTreeRoot().insertLayer(0, lyr)
        self.attach(lyr)

    def attach(self, lyr):
        self.layer = lyr
        self.path = lyr.source().split("|")[0]
        self.project_file = QgsProject.instance().absoluteFilePath()
        for sig in (lyr.geometryChanged, lyr.attributeValueChanged, lyr.featureAdded, lyr.featureDeleted):
            sig.connect(self._touched)
        lyr.editingStarted.connect(self._mode)
        lyr.editingStopped.connect(self._stopped)
        lyr.willBeDeleted.connect(self._gone)
        self.masses = self.read()
        self.history, self.at = [list(self.masses)], 0
        self.changed.emit()

    def _touched(self, *_):
        if self.editing():
            self.timer.start()

    def _mode(self):
        self.changed.emit()

    def _stopped(self):
        self.timer.stop()
        QTimer.singleShot(0, self._after_edit)      # the layer is still busy inside this signal

    def _after_edit(self):
        if self.layer is None or self.editing():
            return
        self.masses = self.read()
        if not same(self.masses, self.history[self.at]):
            self._remember()
        self.changed.emit()
        self.follow()

    def _gone(self):
        path = self.path
        self.clear()
        self.changed.emit()
        self.removed.emit(path)

    def reread(self):
        if self.layer is not None:
            self.masses = self.read()
            self.changed.emit()

    def read(self):
        """All buildings of the layer, unsaved edits included. Values that cannot be used are replaced."""
        out, fixes, seen, names = [], {}, set(), set()
        self.skipped = 0
        lyr = self.layer
        col = {k: lyr.fields().indexOf(n) for k, n in COLUMNS}
        self.broken = min(col.values()) < 0         # a field was deleted with the QGIS tools
        if self.broken:
            return list(self.masses)
        before = {m["uid"]: m["name"] for m in self.masses}
        for f in lyr.getFeatures():
            g = masses.multi(f.geometry())
            if g is None:
                self.skipped += 1
                continue

            def num(k, f=f):
                return engine.number(f[col[k]])
            floors, storey, above = num("floors"), num("storey"), num("above")
            uid, name = (str(f[col[k]]) if f[col[k]] else "" for k in ("uid", "name"))
            m = {"geom": g, "name": name if name and name != "NULL" else "",
                 "uid": uid if uid and uid != "NULL" and uid not in seen else (f"new{f.id()}" if self.editing() else uuid.uuid4().hex),
                 "floors": 5 if floors is None else max(1, min(200, round(floors))),
                 "storey": storey if storey is not None and 1 <= storey <= 50 else 3.3, "above": None if above is None else max(0.0, above)}
            given = {"uid": uid, "name": m["name"], "floors": floors, "storey": storey, "above": above}
            m["name"] = m["name"] or before.get(m["uid"]) or self.free_name(names | set(before.values()))
            seen.add(m["uid"])
            names.add(m["name"])
            out.append(m)
            fix = {col[k]: m[k] for k, _ in COLUMNS if m[k] != given[k]}
            if fix:
                fixes[f.id()] = fix
        if fixes and not self.editing():
            lyr.dataProvider().changeAttributeValues(fixes)
        return out

    def free_name(self, taken=None):
        taken = {m["name"] for m in self.masses} if taken is None else taken
        n = 1
        while tr("Building {n}").format(n=n) in taken:
            n += 1
        return tr("Building {n}").format(n=n)

    # ---- changes
    def commit(self, new, remember=True):
        """Save the new state. Only buildings that differ are written, so nothing else in the layer is touched."""
        if self.layer is None or self.editing() or self.broken:
            return False
        lyr, pr = self.layer, self.layer.dataProvider()
        col = {k: lyr.fields().indexOf(n) for k, n in COLUMNS}
        fids = {str(f[col["uid"]]): f.id() for f in lyr.getFeatures()}
        old, now = {m["uid"]: m for m in self.masses}, {m["uid"]: m for m in new}
        add, shapes, values = [], {}, {}
        for uid, m in now.items():
            if uid not in fids:
                f = QgsFeature(lyr.fields())
                f.setGeometry(m["geom"])
                for k, _ in COLUMNS:
                    f[col[k]] = m[k]
                add.append(f)
                continue
            was = old.get(uid)
            if was is None or was["geom"] is not m["geom"]:
                shapes[fids[uid]] = m["geom"]
            diff = {col[k]: m[k] for k, _ in COLUMNS if was is None or was[k] != m[k]}
            if diff:
                values[fids[uid]] = diff
        drop = [fids[u] for u in old if u not in now and u in fids]
        good = (not drop or pr.deleteFeatures(drop)) and (not shapes or pr.changeGeometryValues(shapes)) and (
            not values or pr.changeAttributeValues(values)) and (not add or pr.addFeatures(add)[0])
        if not good:
            self.reread()
            raise engine.SurfaceError("write", self.path)
        self.masses = list(new)
        if remember:
            self._remember()
        lyr.updateExtents()
        lyr.dataChanged.emit()
        lyr.triggerRepaint()
        self.changed.emit()
        return True

    def _remember(self):
        self.history = (self.history[:self.at + 1] + [list(self.masses)])[-STEPS - 1:]
        self.at = len(self.history) - 1

    def step(self, by):
        if 0 <= self.at + by < len(self.history) and not self.editing():
            self.commit(self.history[self.at + by], remember=False)
            self.at += by
            self.changed.emit()

    def can(self, by):
        return self.layer is not None and not self.editing() and 0 <= self.at + by < len(self.history)

    def get(self, uid):
        return next((m for m in self.masses if m["uid"] == uid), None)

    def add(self, shapes):
        """shapes: dicts with geom and, if known, name, floors, storey, above. One step back removes them all. Returns the ids."""
        new, ids = list(self.masses), []
        for s in shapes:
            m = {"uid": uuid.uuid4().hex, "name": s.get("name") or self.free_name({x["name"] for x in new}), "geom": masses.multi(s["geom"]),
                 "floors": s.get("floors", 5), "storey": s.get("storey", 3.3), "above": s.get("above")}
            new.append(m)
            ids.append(m["uid"])
        return ids if self.commit(new) else []

    def change(self, uid, **values):
        if "geom" in values:
            values["geom"] = masses.multi(values["geom"])
        m = self.get(uid)
        if m is None or all(m[k] == v for k, v in values.items() if k != "geom") and "geom" not in values:
            return False
        return self.commit([{**x, **values} if x["uid"] == uid else x for x in self.masses])

    def drop(self, uids):
        return self.commit([m for m in self.masses if m["uid"] not in uids])

    # ---- the project was saved
    def copy_home(self):
        """Put a copy next to the project when it gets its first file or a new name. Returns its path, or None when nothing has to move.

        This runs inside the saving, because QGIS may close the project right after it.
        """
        home = QgsProject.instance().absoluteFilePath()
        if self.layer is None or not home or not (self.temporary() or home != self.project_file):
            return None
        if self.copied and self.copied[:2] == (self.path, home):
            goal = self.copied[2]
        else:
            goal = self.copy_of(self.path) if self.temporary() else None
            stem, n = os.path.splitext(home)[0] + "_easy_massing", 2
            free = stem + ".gpkg"
            while os.path.exists(free):         # never write over another design
                free = f"{stem}_{n}.gpkg"
                n += 1
            goal = goal or free
        try:
            src, dst = sqlite3.connect(self.path), sqlite3.connect(goal)
            try:
                src.backup(dst)
                dst.execute("UPDATE gpkg_contents SET description = ? WHERE table_name = 'design'", (os.path.basename(self.path) if self.temporary() else "",))
                dst.commit()
            finally:
                src.close()
                dst.close()
        except sqlite3.Error:
            raise engine.SurfaceError("write", goal)
        self.copied = (self.path, home, goal)
        return goal

    def follow(self):
        """Work on in the copy next to the project. Returns its path when the design moved."""
        if self.editing():
            return None                         # done when the editing ends
        goal = self.copy_home()
        if goal is None:
            return None
        self.path, self.project_file = goal, QgsProject.instance().absoluteFilePath()
        self.layer.setDataSource(goal + "|layername=design", self.layer.name(), "ogr")
        QgsProject.instance().write()
        self.changed.emit()
        return goal
