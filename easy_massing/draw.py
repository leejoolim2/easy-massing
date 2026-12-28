# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Joolim Lee
"""Map tools: draw a footprint, and select and adjust one. All measuring is done in the metric CRS of the design."""
import math

from qgis.core import QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsProject, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import QEvent, QPoint, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QLabel

from .texts import tr

POLYGON, POINT, LINE = QgsWkbTypes.GeometryType.PolygonGeometry, QgsWkbTypes.GeometryType.PointGeometry, QgsWkbTypes.GeometryType.LineGeometry
STEP = .5           # metres
CORNER, HANDLE, EDGE, SNAP, START = 10, 10, 8, 10, 4      # pixels
INK = QColor(110, 40, 22)
X, CIRCLE, FULL_BOX = (QgsRubberBand.IconType(k) for k in (2, 4, 5))       # the names differ between QGIS 4.0 and 4.4


# ---- shapes
def rectangle(a, b, p):
    """The rectangle on side a-b whose opposite side passes through p, or None."""
    dx, dy = b.x() - a.x(), b.y() - a.y()
    n = math.hypot(dx, dy)
    if n == 0:
        return None
    d = ((p.x() - a.x()) * -dy + (p.y() - a.y()) * dx) / n
    if d == 0:
        return None
    ox, oy = -dy / n * d, dx / n * d
    return [a, b, QgsPointXY(b.x() + ox, b.y() + oy), QgsPointXY(a.x() + ox, a.y() + oy)]


def corners(geom):
    """The corners of a shape with one part and no holes, without the closing point; else None."""
    parts = geom.asMultiPolygon() if geom.isMultipart() else [geom.asPolygon()]
    return parts[0][0][:-1] if len(parts) == 1 and len(parts[0]) == 1 else None


def polygon(ring):
    return QgsGeometry.fromPolygonXY([ring])


def normal(ring, i):
    a, b = ring[i], ring[(i + 1) % len(ring)]
    n = math.hypot(b.x() - a.x(), b.y() - a.y()) or 1.0
    return (b.y() - a.y()) / n, (a.x() - b.x()) / n


def push(ring, i, d):
    """Move side i by d metres along its normal. The sides next to it keep their direction."""
    nx, ny = normal(ring, i)
    out = list(ring)
    for k, other in ((i, i - 1), ((i + 1) % len(ring), (i + 2) % len(ring))):
        a, p = ring[k], ring[other]
        ux, uy = a.x() - p.x(), a.y() - p.y()
        along = ux * nx + uy * ny
        if abs(along) < .05 * math.hypot(ux, uy) or along == 0:      # the next side runs almost the same way
            out[k] = QgsPointXY(a.x() + nx * d, a.y() + ny * d)
        else:
            out[k] = QgsPointXY(a.x() + ux * d / along, a.y() + uy * d / along)
    return out


def sound(geom):
    return geom.isGeosValid() and geom.area() >= 1


def near_segment(p, a, b):
    """The point of segment a-b that is closest to p, and its distance. Works on anything with x() and y()."""
    dx, dy = b.x() - a.x(), b.y() - a.y()
    n = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / n)) if n else 0.0
    q = QgsPointXY(a.x() + t * dx, a.y() + t * dy)
    return q, math.hypot(p.x() - q.x(), p.y() - q.y())


def snap(points, others, tol):
    """The smallest shift (dx, dy, target) that brings one of the points onto a corner, or else a side, of the other shapes."""
    rings = [r for g in others for part in (g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]) for r in part]
    for find in (lambda p, r: ((v, math.hypot(p.x() - v.x(), p.y() - v.y())) for v in r[:-1]),
                 lambda p, r: (near_segment(p, a, b) for a, b in zip(r, r[1:]))):
        hits = [(d, q.x() - p.x(), q.y() - p.y(), q) for p in points for r in rings for q, d in find(p, r) if d <= tol]
        if hits:
            return min(hits, key=lambda h: h[0])[1:]
    return None


def rounded(v, step=STEP):
    return round(v / step) * step


# ---- tools
class _Tool(QgsMapTool):
    asked = pyqtSignal(str)         # "delete", "undo", "redo"
    KEYS = (Qt.Key.Key_Delete, Qt.Key.Key_Backspace, Qt.Key.Key_Escape)

    def __init__(self, canvas):
        super().__init__(canvas)
        self.note = QLabel(canvas)
        self.note.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.note.setStyleSheet("background: rgba(35,35,35,215); color: white; padding: 3px 6px; border-radius: 3px")
        self.note.hide()
        self.crs = None
        self.bands = []

    def band(self, kind, color, width=2, fill=None, icon=None, size=9):
        b = QgsRubberBand(self.canvas(), kind)
        b.setStrokeColor(color)
        b.setFillColor(fill or QColor(0, 0, 0, 0))
        b.setWidth(width)
        if icon is not None:
            b.setIcon(icon)
            b.setIconSize(size)
        self.bands.append(b)
        return b

    def remove_bands(self):
        for b in self.bands:
            self.canvas().scene().removeItem(b)
        self.bands = []
        self.note.deleteLater()

    def xf(self):
        return QgsCoordinateTransform(self.canvas().mapSettings().destinationCrs(), self.crs, QgsProject.instance())

    def ground(self, pos):
        """A screen position in metres."""
        return self.xf().transform(self.toMapCoordinates(pos))

    def pixel(self, p):
        """A point in metres as an exact screen position."""
        return self.canvas().getCoordinateTransform().transform(self.back().transform(QgsPointXY(p)))

    def back(self):
        return QgsCoordinateTransform(self.crs, self.canvas().mapSettings().destinationCrs(), QgsProject.instance())

    def reach(self, pos, px=SNAP):
        a, b = self.ground(pos), self.ground(QPoint(pos.x() + px, pos.y()))
        return math.hypot(a.x() - b.x(), a.y() - b.y())

    def tell(self, text, pos):
        self.note.setText(text)
        self.note.adjustSize()
        c = self.canvas()
        self.note.move(min(pos.x() + 18, c.width() - self.note.width() - 4), max(4, min(pos.y() + 18, c.height() - self.note.height() - 4)))
        self.note.show()
        self.note.raise_()

    def ours(self, event):
        ctrl = event.modifiers() == Qt.KeyboardModifier.ControlModifier
        return event.key() in self.KEYS or ctrl and event.key() in (Qt.Key.Key_Z, Qt.Key.Key_Y)

    def eventFilter(self, obj, event):
        # Otherwise the QGIS menu takes these keys first: Delete would remove selected features, Ctrl+Z would undo in another layer.
        if event.type() == QEvent.Type.ShortcutOverride and self.ours(event):
            event.accept()
            return True
        return False

    def activate(self):
        super().activate()
        self.canvas().installEventFilter(self)

    def deactivate(self):
        self.canvas().removeEventFilter(self)
        self.note.hide()
        super().deactivate()

    def keyPressEvent(self, event):
        if not self.ours(event):
            return event.ignore()
        event.accept()
        self.key(event.key())


class FootprintTool(_Tool):
    done = pyqtSignal(object)       # QgsGeometry in metres, or None when given up

    def __init__(self, canvas):
        super().__init__(canvas)
        self.box, self.points, self.others, self.snapping = True, [], [], True
        self.shape_band = self.band(POLYGON, QColor(150, 60, 38), 2, QColor(196, 89, 59, 90))
        self.mark = self.band(POINT, INK, 2, None, X, 12)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def prepare(self, box, crs, others, snapping):
        self.clear()
        self.box, self.crs, self.others, self.snapping = box, crs, others, snapping

    def _point(self, event):
        p = self.ground(event.pos())
        self.mark.reset(POINT)
        hit = snap([p], self.others, self.reach(event.pos())) if self.snapping else None
        if hit:
            self.mark.setToGeometry(QgsGeometry.fromPointXY(hit[2]), self.crs)
            return QgsPointXY(hit[2])
        m = event.mapPointMatch()
        return self.xf().transform(QgsPointXY(event.snapPoint())) if m.isValid() else p

    def _shape(self, p):
        if self.box and len(self.points) == 2:
            return rectangle(*self.points, p) or self.points
        return self.points + [p]

    def canvasMoveEvent(self, event):
        p = self._point(event)
        if not self.points:
            return
        ring = self._shape(p)
        self.shape_band.setToGeometry(polygon(ring) if len(ring) > 2 else QgsGeometry.fromPolygonXY([ring + [ring[0]]]), self.crs)
        if self.box and len(ring) == 4:
            w, h = ring[0].distance(ring[1]), ring[1].distance(ring[2])
            self.tell(tr("{w:.1f} × {h:.1f} m, {s:,.0f} m²").format(w=w, h=h, s=w * h), event.pos())
        else:
            text = tr("Side {w:.1f} m").format(w=ring[-2].distance(ring[-1]))
            if len(ring) > 2:
                text += ", {:,.0f} m²".format(polygon(ring).area())
            self.tell(text, event.pos())

    def canvasReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            return self._finish(self.points) if self.points else self._finish(None)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        p = self._point(event)
        if self.points and p == self.points[-1]:
            return
        if self.box and len(self.points) == 2:
            shape = rectangle(*self.points, p)
            return self._finish(shape) if shape else None
        self.points.append(p)

    def key(self, key):
        if key == Qt.Key.Key_Escape:
            self._finish(None)
        elif key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self.points = self.points[:-1]
            self.shape_band.reset(POLYGON)

    def _finish(self, points):
        g = polygon(points) if points and len(points) > 2 else None
        self.clear()
        self.done.emit(g if g is not None and g.area() > 0 else None)

    def clear(self):
        self.points = []
        self.shape_band.reset(POLYGON)
        self.mark.reset(POINT)
        self.note.hide()

    def deactivate(self):
        self.clear()
        super().deactivate()


class AdjustTool(_Tool):
    """Click to select one building; drag it, its sides, its corners or its round handle."""
    picked = pyqtSignal(object)             # uid or None
    reshaped = pyqtSignal(str, object)      # uid, QgsGeometry in metres
    refused = pyqtSignal()

    def __init__(self, canvas, buildings):
        super().__init__(canvas)
        self.buildings = buildings          # returns [(uid, geom, top)]
        self.uid, self.locked, self.snapping = None, False, True
        self.drag = None
        self.outline = self.band(POLYGON, INK, 3, QColor(255, 255, 255, 50))
        self.stem = self.band(LINE, INK, 1)
        self.dots = self.band(POINT, INK, 2, QColor("white"), FULL_BOX, 9)
        self.knob = self.band(POINT, INK, 2, QColor("white"), CIRCLE, 12)
        self.mark = self.band(POINT, QColor("#D0021B"), 2, None, X, 13)

    def geom(self):
        return next((g for u, g, _ in self.buildings() if u == self.uid), None)

    # ---- picture
    def show(self, geom=None):
        for b, kind in ((self.outline, POLYGON), (self.stem, LINE), (self.dots, POINT), (self.knob, POINT)):
            b.reset(kind)
        active = self.canvas().mapTool() is self
        g = geom or self.geom()
        if g is None or self.crs is None or not active:
            return
        self.outline.setToGeometry(g, self.crs)
        if self.locked:
            return
        ring = corners(g)
        back = self.back()
        for p in ring or ():
            self.dots.addPoint(back.transform(p))
        foot, knob = self.knob_at(g)
        to_map = self.canvas().getCoordinateTransform()
        a, b = to_map.toMapCoordinates(foot), to_map.toMapCoordinates(knob)
        self.stem.addPoint(a, False)
        self.stem.addPoint(b)
        self.knob.addPoint(b)

    def knob_at(self, g):
        pts = [self.pixel(QgsPointXY(v)) for v in g.vertices()]
        x, y = (min(p.x() for p in pts) + max(p.x() for p in pts)) / 2, min(p.y() for p in pts)
        return QPoint(round(x), round(y)), QPoint(round(x), round(y) - 24)

    def moved_map(self, *_):
        if self.drag is None:
            self.show()

    def activate(self):
        super().activate()
        self.canvas().extentsChanged.connect(self.moved_map)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.show()

    def deactivate(self):
        try:
            self.canvas().extentsChanged.disconnect(self.moved_map)
        except TypeError:
            pass
        self.drag = None
        self.mark.reset(POINT)
        super().deactivate()
        for b, kind in ((self.outline, POLYGON), (self.stem, LINE), (self.dots, POINT), (self.knob, POINT)):
            b.reset(kind)

    # ---- mouse
    def hit(self, pos):
        """What a press here would take hold of on the selected building."""
        g = self.geom()
        if g is None or self.locked or self.crs is None:
            return None
        p = QgsPointXY(pos.x(), pos.y())
        ring = [self.pixel(v) for v in corners(g) or ()]
        if ring:
            d, i = min((p.distance(QgsPointXY(v)), i) for i, v in enumerate(ring))
            if d <= CORNER:
                return "corner", i
        knob = self.knob_at(g)[1]
        if math.hypot(knob.x() - p.x(), knob.y() - p.y()) <= HANDLE:
            return "turn", 0
        if ring:
            d, i = min((near_segment(p, v, ring[(i + 1) % len(ring)])[1], i) for i, v in enumerate(ring))
            if d <= EDGE:
                return "edge", i
        return ("move", 0) if g.contains(self.ground(pos)) else None

    def at(self, pos):
        if self.crs is None:
            return None
        p = self.ground(pos)
        found = [(top, u) for u, g, top in self.buildings() if g.contains(p)]
        return max(found)[1] if found else None

    def canvasPressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        hit = self.hit(event.pos())
        if hit is None or hit[0] == "move":
            uid = self.at(event.pos())
            if uid != self.uid and uid is not None:
                self.uid = uid
                self.show()
                self.picked.emit(uid)
            hit = ("move", 0) if uid is not None and not self.locked else ("pan", 0)
        self.drag = {"kind": hit[0], "i": hit[1], "pos": QPoint(event.pos()), "on": False, "geom": None,
                     "from": self.ground(event.pos()) if self.crs is not None else None}

    def canvasMoveEvent(self, event):
        d = self.drag
        if d is None:
            hit = self.hit(event.pos())
            return self.setCursor(self.cursor_for(hit) if hit else Qt.CursorShape.PointingHandCursor if self.at(event.pos()) else Qt.CursorShape.ArrowCursor)
        if not d["on"]:
            if (event.pos() - d["pos"]).manhattanLength() <= START:
                return
            d["on"] = True
        if d["kind"] == "pan":
            return self.canvas().panAction(event)
        d["geom"], text = self.shape(event)
        self.outline.setStrokeColor(INK if sound(d["geom"]) else QColor("#D0021B"))
        self.show(d["geom"])
        self.tell(text, event.pos())

    def canvasReleaseEvent(self, event):
        if self.drag is None or event.button() != Qt.MouseButton.LeftButton:
            return
        d, self.drag = self.drag, None
        self.note.hide()
        self.mark.reset(POINT)
        self.outline.setStrokeColor(INK)
        if d["kind"] == "pan":
            if d["on"]:
                self.canvas().panActionEnd(event.pos())
            elif self.at(event.pos()) is None:
                self.uid = None
                self.show()
                self.picked.emit(None)
        elif d["on"] and d["geom"] is not None:
            if not sound(d["geom"]):
                self.show()
                self.refused.emit()
            elif not d["geom"].equals(self.geom()):
                self.reshaped.emit(self.uid, d["geom"])
            else:
                self.show()

    def cursor_for(self, hit):
        kind, i = hit
        if kind == "move":
            return Qt.CursorShape.SizeAllCursor
        if kind == "corner":
            return Qt.CursorShape.CrossCursor
        if kind == "turn":
            return Qt.CursorShape.PointingHandCursor
        ring = [self.pixel(v) for v in corners(self.geom())]
        nx, ny = normal(ring, i)
        a = math.degrees(math.atan2(ny, nx)) % 180      # screen: y runs down
        C = Qt.CursorShape
        return C.SizeHorCursor if a < 22.5 or a >= 157.5 else C.SizeFDiagCursor if a < 67.5 else C.SizeVerCursor if a < 112.5 else C.SizeBDiagCursor

    def shape(self, event):
        """The building as it would be if the button were released here, and the words beside the cursor."""
        d, p, g = self.drag, self.ground(event.pos()), QgsGeometry(self.geom())
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        others = [o for u, o, _ in self.buildings() if u != self.uid] if self.snapping else []
        tol = self.reach(event.pos())
        dx, dy = p.x() - d["from"].x(), p.y() - d["from"].y()
        self.mark.reset(POINT)

        def marked(hit):
            if hit:
                self.mark.setToGeometry(QgsGeometry.fromPointXY(hit[2]), self.crs)
            return hit

        if d["kind"] == "turn":
            c = g.centroid().asPoint()
            a = math.degrees(math.atan2(d["from"].x() - c.x(), d["from"].y() - c.y()) - math.atan2(p.x() - c.x(), p.y() - c.y()))
            a = -rounded(a, 15 if shift else 1)
            a = (a + 180) % 360 - 180
            g.rotate(a, c)
            return g, tr("Turned {a:.0f}°").format(a=a)
        if d["kind"] == "move":
            if shift:
                dx, dy = (dx, 0.0) if abs(dx) >= abs(dy) else (0.0, dy)
            raw = QgsGeometry(g)
            raw.translate(dx, dy)
            hit = marked(snap([QgsPointXY(v) for v in raw.vertices()], others, tol)) if others and not shift else None
            if hit:
                dx, dy = dx + hit[0], dy + hit[1]
            else:
                n = math.hypot(dx, dy)
                k = rounded(n) / n if n else 0.0
                dx, dy = dx * k, dy * k
            g.translate(dx, dy)
            return g, tr("Moved {d:.1f} m").format(d=math.hypot(dx, dy))
        ring, i = corners(g), d["i"]
        hit = marked(snap([p], others, tol)) if others else None
        if hit:
            p = hit[2]
        if d["kind"] == "corner":
            ring[i] = QgsPointXY(p)
            n = len(ring)
            return polygon(ring), tr("Sides {w:.1f} and {h:.1f} m").format(w=ring[i - 1].distance(ring[i]), h=ring[i].distance(ring[(i + 1) % n]))
        nx, ny = normal(ring, i)
        by = (p.x() - ring[i].x()) * nx + (p.y() - ring[i].y()) * ny if hit else rounded(dx * nx + dy * ny)
        ring = push(ring, i, by)
        n = len(ring)
        side = ring[i].distance(ring[(i + 1) % n])
        new = polygon(ring)
        depth = max(abs((v.x() - ring[i].x()) * nx + (v.y() - ring[i].y()) * ny) for v in ring)
        return new, tr("Side {w:.1f} m, depth {h:.1f} m").format(w=side, h=depth)

    def key(self, key):
        if key == Qt.Key.Key_Escape:
            if self.drag is not None:
                if self.drag["kind"] == "pan" and self.drag["on"]:
                    return
                self.drag = None
                self.note.hide()
                self.mark.reset(POINT)
                self.outline.setStrokeColor(INK)
                self.show()
            elif self.uid is not None:
                self.uid = None
                self.show()
                self.picked.emit(None)
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.asked.emit("delete")
        else:
            self.asked.emit("undo" if key == Qt.Key.Key_Z else "redo")
