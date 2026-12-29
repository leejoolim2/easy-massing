# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Joolim Lee
"""Synthetic checks with known answers. Run with the Python that ships with QGIS."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
from osgeo import gdal, ogr, osr
from qgis._3d import Qgs3D
from qgis.analysis import QgsNativeAlgorithms
from qgis.core import *

gdal.UseExceptions(); ogr.UseExceptions(); osr.UseExceptions()      # as in QGIS itself
app = QgsApplication([], True); app.initQgis(); app.processingRegistry().addProvider(QgsNativeAlgorithms()); Qgs3D.initialize()
if app.processingRegistry().algorithmById("native:tininterpolation") is None:       # QGIS 4.0 has only the older qgis: tool
    sys.path.append(os.path.join(app.pkgDataPath(), "python", "plugins"))
    from processing.core.Processing import Processing
    Processing.initialize()
from easy_massing import draw, engine as e, masses as m, scene

bad = 0


def ok(name, cond, extra=""):
    global bad
    bad += not cond
    print("PASS" if cond else "FAIL", name, extra)


near = lambda a, b, t=1e-6: abs(a - b) <= t
crs = QgsCoordinateReferenceSystem("EPSG:5179")
X, Y = 1184000, 1778000
site = QgsRectangle(X, Y, X + 200, Y + 200)
box = lambda x, y, w, d: QgsGeometry.fromRect(QgsRectangle(X + x, Y + y, X + x + w, Y + y + d))
mass = lambda name, g, floors, storey, above=0.0: {"name": name, "geom": g, "floors": floors, "storey": storey, "above": above}
bld = lambda i, g, h: {"fid": i, "wkb": bytes(g.asWkb()), "h": h, "src": "height"}

# ground rises 1 m for every 10 m east
ground = np.tile((np.arange(200) + .5) / 10, (200, 1)).astype(np.float32)
lo, hi = m.ground_range(box(50, 50, 20, 20), ground, site, 1)
ok("ground under a footprint", near(lo, 5.05, 1e-4) and near(hi, 6.95, 1e-4), (lo, hi))
ok("footprint smaller than a cell", near(m.ground_range(box(50.1, 50.1, .2, .2), ground, site, 1)[0], 5.05, 1e-4))

podium, tower = mass("podium", box(50, 50, 40, 30), 3, 4.0), mass("tower", box(70, 55, 10, 10), 10, 3.0, 12.0)
good, lost = m.place([podium, tower, mass("out", box(190, 190, 40, 40), 5, 3.0)], ground, site, 1)
ok("mass crossing the site is reported, not drawn", lost == ["out"] and len(good) == 2)
ok("tower stands on the podium roof", near(good[1]["base"], good[0]["top"]), (good[1]["base"], good[0]["top"]))
ok("levels", near(good[0]["base"], 5.05, 1e-4) and near(good[1]["top"], 5.05 + 12 + 30, 1e-4))

lot = m.multi(box(40, 40, 60, 50))
n = m.numbers(good, lot)
ok("footprint counts the tower once", near(n["footprint"], 1200, 1e-3))
ok("floor area", near(n["gfa"], 3 * 1200 + 10 * 100, 1e-3))
ok("coverage and floor area ratio", near(n["bcr"], 40, 1e-6) and near(n["far"], 100 * 4600 / 3000, 1e-6), (n["bcr"], n["far"]))
ok("nothing outside the lot", near(n["outside"], 0, 1e-6))
ok("podium and tower do not clash", m.clashes(good) == [])
again, _ = m.place([podium, mass("same", box(60, 60, 10, 10), 2, 3.0)], ground, site, 1)
ok("clash", m.clashes(again) == [("podium", "same")])

old = [bld(1, box(0, 0, 10, 10), 5), bld(2, box(85, 60, 10, 10), 9), bld(3, box(42, 42, 5, 5), 30), bld(4, box(35, 40, 10, 5), 50), bld(5, box(30, 45, 12, 5), 60), bld(6, box(90, 50, 5, 5), 6)]
kept, gone = m.cleared(old, good)
ok("only overlapped buildings leave without a lot (touching is not overlapping)", [b["fid"] for b in gone] == [2])
kept, gone = m.cleared(old, good, lot)
ok("with a lot: more than half inside leaves", [b["fid"] for b in gone] == [2, 3, 6], [b["fid"] for b in gone])
s = m.status(old, site.area())
ok("height classes add up, limits belong to the lower class", [r[2] for r in s["rows"]] == [2, 1, 0, 1, 2] and s["number"] == 6 and near(sum(r[3] for r in s["rows"]), s["footprint"], 1e-6), [r[2] for r in s["rows"]])

flat = m.relief(np.zeros((50, 50), np.float32), 1, 290)
ok("level ground has one tone", flat.min() == flat.max() and 170 < flat[0, 0] < 210, flat[0, 0])
east_down = m.relief(-np.tile(np.arange(100.) / 2, (100, 1)), 1, 90)[50, 50]
west_down = m.relief(np.tile(np.arange(100.) / 2, (100, 1)), 1, 90)[50, 50]
ok("a slope facing the light is brighter", east_down > west_down, (east_down, west_down))
south_down = m.relief(np.tile(np.arange(100.)[::-1, None] / 2, (1, 100)), 1, 180)[50, 50]
north_down = m.relief(-np.tile(np.arange(100.)[::-1, None] / 2, (1, 100)), 1, 180)[50, 50]
ok("and north is up", south_down > north_down, (south_down, north_down))
hole = np.zeros((50, 50), np.float32); hole[:5] = np.nan
ok("no ground stays empty", (m.relief(hole, 1, 290)[:5] == 0).all())

r = draw.rectangle(QgsPointXY(0, 0), QgsPointXY(3, 4), QgsPointXY(-4, 3))
ok("turned rectangle", near(QgsGeometry.fromPolygonXY([r]).area(), 25) and near(r[2].x(), -1) and near(r[2].y(), 7), r[2])
ok("flat rectangle refused", draw.rectangle(QgsPointXY(0, 0), QgsPointXY(3, 0), QgsPointXY(9, 0)) is None)

# starting heights, and shapes changed on the map
auto = lambda n, g, f: mass(n, g, f, 3.0, None)
ok("automatic start: ground, podium roof, roof of the tower below", m.starts([auto("top", box(72, 57, 4, 4), 2), auto("podium", box(50, 50, 40, 30), 3), auto("tower", box(70, 55, 10, 10), 10)]) == [39.0, 0.0, 9.0])
ok("a start height given by hand stays", m.starts([mass("a", box(0, 0, 9, 9), 1, 3.0, 4.5)]) == [4.5])
sq = [QgsPointXY(0, 0), QgsPointXY(10, 0), QgsPointXY(10, 6), QgsPointXY(0, 6)]
ok("push a side of a rectangle", near(draw.polygon(draw.push(sq, 1, 2.0)).area(), 72) and near(draw.polygon(draw.push(sq, 1, -2.0)).area(), 48))
slant = [QgsPointXY(0, 0), QgsPointXY(10, 0), QgsPointXY(14, 4), QgsPointXY(0, 4)]
pushed = draw.push(slant, 2, 2.0)
ok("the sides next to it keep their direction", near(pushed[2].x(), 16) and near(pushed[2].y(), 6) and near(pushed[3].x(), 0) and near(pushed[3].y(), 6), pushed)
hit = draw.snap([QgsPointXY(10.4, .3)], [draw.polygon(sq)], 1)
ok("corner before side", near(hit[0], -.4) and near(hit[1], -.3))
hit = draw.snap([QgsPointXY(10.4, 3)], [draw.polygon(sq)], 1)
ok("side", near(hit[0], -.4) and near(hit[1], 0) and draw.snap([QgsPointXY(12, 3)], [draw.polygon(sq)], 1) is None)
from easy_massing.design import next_name
ok("names of copies", (next_name("Tower", {"Tower"}), next_name("Building 1", {"Building 1", "Building 2"})) == ("Tower 2", "Building 3"))

# whole way: contours to layers to picture
con = QgsVectorLayer("LineString?crs=EPSG:5179&field=Z:double", "c", "memory")
fs = []
for x in range(-200, 401, 20):
    f = QgsFeature(con.fields()); f.setGeometry(QgsGeometry.fromWkt(f"LINESTRING({X+x} {Y-300},{X+x} {Y+500})")); f.setAttributes([x / 10]); fs.append(f)
con.dataProvider().addFeatures(fs); con.updateExtents()
H = e.collect_heights([{"layer": con, "field": "Z"}], crs, site)
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
    b = [bld(1, box(100, 100, 10, 10), 7.0), bld(2, box(20.1, 20.1, .3, .3), 3.0)]
    r = m.build(site, crs, 1, d + "/한글", 290, heights=H, buildings=b)
    ok("tiny building gets a ground level", b[1]["base"] is not None and near(b[1]["base"], 2.0, .2), b[1]["base"])
    P = QgsProject.instance(); P.setCrs(crs); L = scene.load(r["files"]); P.addMapLayers(list(L.values()), False)
    ok("layers valid", all(x.isValid() for x in L.values()))
    good, _ = m.place([podium, tower], r["ground"], r["site"], 1)
    m.fill(L["existing"], m.existing_rows(b)); m.fill(L["new_buildings"], m.design_rows(good)); m.fill(L["floor_lines"], m.floor_rows(good))
    m.fill(L["contours"], m.contour_rows(H, r["files"]["dem"], r["site"])); m.fill(L["block_sides"], m.side_rows(r["ground"], r["site"], 1))
    f = next(L["existing"].getFeatures()); ok("roof = lowest ground + height", near(f["base_m"] + f["body_m"], f["ground_m"] + 7, .01) and near(f["ground_m"], 10.05, .02), f["ground_m"])
    ok("floor lines between floors", L["floor_lines"].featureCount() == 2 + 9)
    ok("four sides", L["block_sides"].featureCount() == 4)
    given = {round(f["elev"], 3) for f in L["contours"].getFeatures()}
    ok("given contours kept, cut at the site", max(given) <= 20 and 10.0 in given and L["contours"].extent().height() <= 200.001, len(given))
    made = list(m.contour_rows(None, r["files"]["dem"], r["site"])); ok("contours from the DEM", 15 <= len({v["elev"] for _, v in made}) <= 21, len(made))
    m.fill(L["new_buildings"], m.design_rows(good[:1])); ok("filling again replaces", L["new_buildings"].featureCount() == 1)
    m.fill(L["new_buildings"], m.design_rows(good))
    look = dict(scene.LOOK); scene.restyle(L, look)
    st = scene.configure(scene.Qgs3DMapSettings(), L, look, r["site"], crs, P)
    p = d + "/a.png"; done = scene.save_image(st, scene.pose(r["site"], r["site"].center(), 0), p, P, 800, 500)
    from qgis.PyQt.QtGui import QImage
    im = QImage(p); reds = sum(1 for x in range(0, 800, 4) for y in range(0, 500, 4) if im.pixelColor(x, y).red() > im.pixelColor(x, y).blue() + 60)
    ok("picture has the right size and shows the new building", done and im.width() == 800 and im.height() == 500 and reds > 20, (im.width(), im.height(), reds))
print("FAILED" if bad else "ALL PASSED", bad, flush=True)
os._exit(bool(bad))
