# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Joolim Lee
"""The Easy Massing window."""
import html
import os
import tempfile
import time

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeedback, QgsGeometry, QgsMapLayerProxyModel,
                       QgsProject, QgsRectangle, QgsSettings, QgsTask, QgsVectorLayer, QgsWkbTypes)
from qgis.gui import QgsCollapsibleGroupBox, QgsColorButton, QgsFileWidget, QgsMapLayerComboBox, QgsMapToolExtent, QgsRubberBand
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QPoint, QSize, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QKeySequence, QShortcut
from qgis.PyQt.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
                                 QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QProgressBar, QPushButton,
                                 QRadioButton, QScrollArea, QSlider, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser,
                                 QVBoxLayout, QWidget)

from . import draw, engine, masses, scene
from .design import ROLE, Design, next_name
from .texts import tr

GROUND_FIELDS = ("CONT", "등고수치", "ELEV", "ELEVATION", "NUME", "수치", "HEIGHT", "ALT", "Z", "표고", "높이")
HEIGHT_FIELDS = ("HEIGHT", "HEIGHT_M", "BLD_HEIGHT", "BLDG_HEIGHT", "HGT", "높이", "건물높이")
FLOOR_FIELDS = ("NMLY", "FLOORS", "LEVELS", "BUILDING_L", "BUILDING:LEVELS", "GRND_FLR", "층수", "지상층수")
ABOVE_FIELDS = ("ABOVE_M", "ABOVE", "MIN_HEIGHT")
STOREY_FIELDS = ("STOREY_M", "STOREY", "FLOOR_HEIGHT")
NAME_FIELDS = ("NAME", "이름", "동명", "BLD_NM")
VALUE, GEOM_Z = "\0value", "\0z"
NAME, FLOORS, STOREY, ABOVE, TOTAL, AREA = range(6)
ERRORS = {
    "no_metric_crs": "No layer uses a coordinate system in metres. Reproject one layer first (for example EPSG:5179 or UTM).",
    "layer_no_crs": "Layer {d} has no coordinate system. Set it first.",
    "no_heights": "No ground heights were found in or near the site.",
    "no_ground": "No ground heights were found in or near the site.",
    "too_big": "The grid would have {d} million cells (limit 25). Use a larger cell or a smaller site.",
    "write": "Could not write {d}.",
    "design_file": "{d} is not a design file of Easy Massing. Rename or move it, then draw again.",
}


def find_field(layer, names):
    have = {f.name().upper(): f.name() for f in layer.fields()} if layer else {}
    return next((have[n] for n in names if n in have), None)


def spin(value, lo, hi, step, suffix=" m", decimals=1):
    s = QDoubleSpinBox()
    s.setDecimals(decimals)
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setValue(value)
    s.setSuffix(suffix)
    return s


def wrapped(text="", color="gray"):
    w = QLabel(text)
    w.setWordWrap(True)
    w.setStyleSheet(f"color: {color}")
    return w


class HeightRow(QWidget):
    """One layer with ground heights and where its height comes from."""

    def __init__(self, layer, on_remove):
        super().__init__()
        self.layer = QgsMapLayerComboBox()
        self.layer.setFilters(QgsMapLayerProxyModel.Filter.HasGeometry)
        self.layer.setAllowEmptyLayer(True)
        self.source = QComboBox()
        self.value = spin(0, -500, 9000, 1)
        self.info = QLabel()
        self.info.setStyleSheet("color: gray")
        drop = QPushButton(tr("Remove"))
        drop.clicked.connect(lambda *_: on_remove(self))
        line = QHBoxLayout()
        line.addWidget(self.layer, 3)
        line.addWidget(self.source, 2)
        line.addWidget(self.value)
        line.addWidget(drop)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(line)
        box.addWidget(self.info)
        self.layer.setLayer(layer)
        self.layer.layerChanged.connect(self.fill)
        self.source.currentIndexChanged.connect(self.describe)
        for c in (self.layer, self.source):
            c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(8)
        self.fill()

    def fill(self, *_):
        lyr = self.layer.currentLayer()
        self.source.blockSignals(True)
        self.source.clear()
        if lyr:
            for f in lyr.fields():
                if f.isNumeric() or f.typeName().lower() in ("string", "text", "varchar"):
                    self.source.addItem(f.name(), f.name())
            if QgsWkbTypes.hasZ(lyr.wkbType()):
                self.source.addItem(tr("Z of the geometry"), GEOM_Z)
            self.source.addItem(tr("Set one value"), VALUE)
            self.source.setCurrentIndex(max(0, self.source.findData(find_field(lyr, GROUND_FIELDS) or VALUE)))
        self.source.blockSignals(False)
        self.describe()

    def describe(self, *_):
        lyr, src = self.layer.currentLayer(), self.source.currentData()
        self.value.setVisible(src == VALUE)
        text = ""
        if lyr and src not in (None, VALUE, GEOM_Z):
            vals = sorted({v for v in map(engine.number, lyr.uniqueValues(lyr.fields().indexOf(src), 5000)) if v is not None})
            if not vals:
                text = tr("No numbers in this field.")
            else:
                steps = {round(b - a, 3) for a, b in zip(vals, vals[1:])}
                text = tr("{lo:g} to {hi:g} m, steps of {step:g} m" if steps and len(vals) < 300 and len(steps) <= 3 else "{lo:g} to {hi:g} m").format(
                    lo=vals[0], hi=vals[-1], step=min(steps, default=0))
        self.info.setText(text)
        self.info.setVisible(bool(text))

    def spec(self):
        lyr, src = self.layer.currentLayer(), self.source.currentData()
        if lyr is None or src is None:
            return None
        if src == VALUE:
            return {"layer": lyr, "value": self.value.value()}
        return {"layer": lyr, "use_z": True} if src == GEOM_Z else {"layer": lyr, "field": src}


class BuildTask(QgsTask):
    def __init__(self, kwargs, done):
        super().__init__("Easy Massing", QgsTask.Flag.CanCancel)
        self.kwargs, self.done = kwargs, done
        self.feedback = QgsFeedback()
        self.feedback.progressChanged.connect(self.setProgress)
        self.result = self.error = None

    def run(self):
        try:
            self.result = masses.build(feedback=self.feedback, **self.kwargs)
            return True
        except engine.Cancelled:
            return False
        except Exception as x:  # shown in the window
            self.error = x
            return False

    def cancel(self):
        self.feedback.cancel()
        super().cancel()

    def finished(self, good):
        if self.done:
            self.done(self)


class MassingWindow(QDialog):
    SIZES = (QSize(560, 640), QSize(360, 640))

    def __init__(self, iface):
        super().__init__(iface.mainWindow())
        self.iface = iface
        self.task = self.old_tool = self.site_tool = self.canvas = self.study = self.last_look = None
        self.hold = self.temporary = self.lot_many = False
        self.site = None    # (rectangle, crs)
        self.rows = []
        self.gone = None
        self.design = Design(self)
        c = iface.mapCanvas()
        self.adjust, self.pen = draw.AdjustTool(c, self.footprints), draw.FootprintTool(c)
        self.outside = QgsRubberBand(c, QgsWkbTypes.GeometryType.PolygonGeometry)
        self.outside.setFillColor(QColor(0, 0, 0, 0))
        self.outside.setStrokeColor(QColor("#D0021B"))
        self.outside.setLineStyle(Qt.PenStyle.DashLine)
        self.outside.setWidth(3)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.refresh)
        self.setWindowTitle("Easy Massing")
        self.tabs = QTabWidget()
        self.tabs.addTab(self._scroll(self._setup_tab()), tr("Set up"))
        self.tabs.addTab(self._scroll(self._design_tab()), tr("Design"))
        self.bar = QProgressBar()
        self.bar.hide()
        self.btn_cancel, self.btn_help = QPushButton(tr("Cancel")), QPushButton(tr("Help"))
        self.btn_cancel.hide()
        self.btn_cancel.clicked.connect(lambda *_: self.task and self.task.cancel())
        self.btn_help.clicked.connect(self.show_help)
        foot = QHBoxLayout()
        foot.addWidget(self.btn_help)
        foot.addWidget(self.bar, 1)
        foot.addStretch()
        foot.addWidget(self.btn_cancel)
        foot.addWidget(self.btn_run)
        main = QVBoxLayout(self)
        main.setContentsMargins(6, 6, 6, 6)
        main.addWidget(self.tabs, 1)
        main.addLayout(foot)
        for b in self.findChildren(QPushButton):        # Enter confirms a number and must not start anything
            b.setAutoDefault(False)
        for c_ in self.findChildren(QComboBox):          # long layer names must not widen the window
            c_.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            c_.setMinimumContentsLength(6)
        for keys, by in ((QKeySequence("Ctrl+Z"), -1), (QKeySequence("Ctrl+Y"), 1)):
            q = QShortcut(keys, self)
            q.activated.connect(lambda by=by: self.step(by))
        QShortcut(QKeySequence("Del"), self).activated.connect(self.drop_masses)       # boxes for text keep the key for themselves
        self.design.changed.connect(self.show_design)
        self.design.removed.connect(self.design_removed)
        self.adjust.picked.connect(self.pick)
        self.adjust.reshaped.connect(self.reshape)
        self.adjust.refused.connect(lambda: self.hint_now(tr("The shape crossed itself or was too small, so it was put back.")))
        self.adjust.asked.connect(self.asked)
        self.pen.done.connect(self.drawn)
        self.pen.asked.connect(self.asked)
        P = QgsProject.instance()
        P.cleared.connect(self.reset)
        P.layersAdded.connect(self.layers_added)
        P.projectSaved.connect(self.project_saved)
        iface.projectRead.connect(self.restore)
        c.mapToolSet.connect(self.show_tools)
        self.sizes = [QSize(s) for s in self.SIZES]
        self.tab = 0
        self.placed = False
        self.tabs.currentChanged.connect(self.tab_changed)
        self.exclude()
        self.suggest()
        self.show_design()

    @staticmethod
    def _scroll(body):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(body)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        return area

    # ---- the two tabs
    def _setup_tab(self):
        body = QWidget()
        col = QVBoxLayout(body)
        self.report = QTextBrowser()
        self.report.setMinimumHeight(170)
        for part in (self._site_box(), self._ground_box(), self._building_box(), self._look_box(), self._output_box(), self.report):
            col.addWidget(part)
        self.btn_run = QPushButton(tr("Create 3D"))
        self.btn_run.clicked.connect(self.start)
        return body

    def _design_tab(self):
        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(6, 6, 6, 6)
        col.setSpacing(5)
        # notices
        self.notices = {}
        for key, text, buttons in (
                ("edit", "The layer is being edited in QGIS. Finish editing to change it here again.",
                 (("Save and finish", lambda *_: self.finish_editing(True)), ("Discard and finish", lambda *_: self.finish_editing(False)))),
                ("temp", "The design is in a temporary folder.", (("Save project", lambda *_: self.iface.actionSaveProject().trigger()),)),
                ("no3d", "No 3D view yet.", (("Create 3D", self.start),))):
            box = QFrame()
            box.setObjectName("notice")
            box.setStyleSheet("#notice { background: #FFF4D6; border: 1px solid #E3C98A; border-radius: 3px }")
            v = QVBoxLayout(box) if len(buttons) > 1 else QHBoxLayout(box)
            v.setContentsMargins(6, 4, 6, 4)
            v.addWidget(wrapped(tr(text), "#4A3A10"), 1)
            box.setToolTip({"temp": tr("The project is not saved, so the design is in a temporary folder."),
                            "no3d": tr("No 3D view yet. You can draw buildings first.")}.get(key, ""))
            line = QHBoxLayout()
            for t, slot in buttons:
                b = QPushButton(tr(t))
                b.clicked.connect(slot)
                line.addWidget(b)
            v.addLayout(line)
            self.notices[key] = box
            col.addWidget(box)
        # tools
        grid = QGridLayout()
        grid.setSpacing(4)
        self.btn_adjust, self.btn_box, self.btn_poly = (QPushButton(tr(t)) for t in ("Select and adjust", "Rectangle", "Polygon"))
        self.btn_copy, self.btn_drop, self.btn_undo, self.btn_redo = (QPushButton(tr(t)) for t in ("Duplicate", "Delete", "Undo", "Redo"))
        for b in (self.btn_adjust, self.btn_box, self.btn_poly):
            b.setCheckable(True)
        for k, (b, slot) in enumerate(((self.btn_adjust, lambda *_: self.use_adjust()), (self.btn_box, lambda *_: self.draw_mass(True)),
                                       (self.btn_poly, lambda *_: self.draw_mass(False)))):
            b.clicked.connect(slot)
            grid.addWidget(b, 0, 4 * k, 1, 4)
        for k, (b, slot) in enumerate(((self.btn_copy, self.duplicate), (self.btn_drop, self.drop_masses), (self.btn_undo, lambda *_: self.step(-1)),
                                       (self.btn_redo, lambda *_: self.step(1)))):
            b.clicked.connect(slot)
            b.setMinimumWidth(10)
            grid.addWidget(b, 1, 3 * k, 1, 3)
        self.btn_undo.setToolTip("Ctrl+Z")
        self.btn_redo.setToolTip("Ctrl+Y")
        self.btn_drop.setToolTip("Delete")
        col.addLayout(grid)
        self.snap = QCheckBox(tr("Snap to other new buildings"))
        self.snap.setChecked(True)
        self.snap.toggled.connect(lambda on: (setattr(self.adjust, "snapping", on), setattr(self.pen, "snapping", on)))
        col.addWidget(self.snap)
        self.hint = wrapped()
        self.hint.setMinimumHeight(2 * self.hint.fontMetrics().height() + 2)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignTop)
        col.addWidget(self.hint)
        # the selected building
        self.one = QGroupBox(tr("Selected building"))
        v = QVBoxLayout(self.one)
        v.setContentsMargins(8, 6, 8, 6)
        self.one_none = wrapped(tr("Click a building on the map."))
        v.addWidget(self.one_none)
        self.one_body = QWidget()
        form = QGridLayout(self.one_body)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(4)
        self.e_name = QLineEdit()
        self.e_floors = QSpinBox()
        self.e_floors.setRange(1, 200)
        self.e_floors.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.e_floors.setAlignment(Qt.AlignmentFlag.AlignCenter)
        big = self.e_floors.font()
        big.setPointSizeF(big.pointSizeF() * 1.4)
        big.setBold(True)
        self.e_floors.setFont(big)
        self.btn_less, self.btn_more = QPushButton("−"), QPushButton("+")
        for b, by in ((self.btn_less, -1), (self.btn_more, 1)):
            b.setFont(big)
            b.setFixedWidth(40)
            b.setAutoRepeat(True)
            b.clicked.connect(lambda *_, by=by: self.e_floors.setValue(self.e_floors.value() + by))
        self.e_storey, self.e_start = spin(3.3, 1, 50, .1, decimals=2), spin(0, 0, 1000, 1)
        self.e_auto = QCheckBox(tr("Automatic"))
        self.e_auto.setToolTip(tr("On the roof of the new building below it, or on the ground."))
        for s in (self.e_floors, self.e_storey, self.e_start):
            s.setKeyboardTracking(False)
        floors = QHBoxLayout()
        for w in (self.btn_less, self.e_floors, self.btn_more):
            floors.addWidget(w, 1 if w is self.e_floors else 0)
        start = QHBoxLayout()
        start.addWidget(self.e_auto)
        start.addWidget(self.e_start, 1)
        for r, (t, w) in enumerate((("Name", self.e_name), ("Floors", floors), ("Floor height", self.e_storey), ("Starts at", start))):
            form.addWidget(QLabel(tr(t)), r, 0)
            form.addWidget(w, r, 1) if isinstance(w, QWidget) else form.addLayout(w, r, 1)
        self.e_info = wrapped()
        form.addWidget(self.e_info, 4, 0, 1, 2)
        v.addWidget(self.one_body)
        self.e_name.editingFinished.connect(lambda: self.edit_one(name=self.e_name.text().strip()))
        self.e_floors.valueChanged.connect(lambda x: self.edit_one(floors=x))
        self.e_storey.valueChanged.connect(lambda x: self.edit_one(storey=x))
        self.e_start.valueChanged.connect(lambda x: self.edit_one(above=x))
        self.e_auto.toggled.connect(self.edit_auto)
        col.addWidget(self.one)
        # all buildings
        box = QGroupBox(tr("All new buildings"))
        v = QVBoxLayout(box)
        v.setContentsMargins(8, 6, 8, 6)
        v.setSpacing(4)
        self.total = QLabel()
        self.total.setWordWrap(True)
        v.addWidget(self.total)
        line = QHBoxLayout()
        self.lot = QgsMapLayerComboBox()
        self.lot.setFilters(QgsMapLayerProxyModel.Filter.PolygonLayer)
        self.lot.setAllowEmptyLayer(True)
        self.lot.setLayer(None)
        self.lot.setToolTip(tr("The parcel for coverage and floor area ratio."))
        self.lot.layerChanged.connect(self.lot_changed)
        line.addWidget(QLabel(tr("Lot")))
        line.addWidget(self.lot, 1)
        v.addLayout(line)
        self.lot_layer = None
        col.addWidget(box)
        self.warning = wrapped("", "#B04A00")
        col.addWidget(self.warning)
        # view
        self.target = QComboBox()
        self.target.addItem(tr("Whole site"), "site")
        self.target.addItem(tr("New buildings"), "design")
        self.btn_image = QPushButton(tr("Save image"))
        self.btn_image.setEnabled(False)
        self.btn_image.clicked.connect(self.ask_image)
        line, view = QHBoxLayout(), QHBoxLayout()
        line.addWidget(QLabel(tr("View")))
        line.addWidget(self.target, 1)
        line.addWidget(self.btn_image)
        view.setSpacing(3)
        self.view_buttons = {}
        for key, text in (("SE", "From SE"), ("SW", "From SW"), ("NW", "From NW"), ("NE", "From NE"), ("top", "From above")):
            b = self.view_buttons[key] = QPushButton(tr(text))
            b.setMinimumWidth(10)
            b.clicked.connect(lambda *_, k=key: self.look_from(k))
            view.addWidget(b)
        col.addLayout(line)
        col.addLayout(view)
        # folded
        more = QgsCollapsibleGroupBox(tr("List, import and options"))
        v = QVBoxLayout(more)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([tr(t) for t in ("Name", "Floors", "Floor height (m)", "Starts above ground (m)", "Height (m)", "Footprint (m²)")])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setMinimumHeight(130)
        self.table.cellChanged.connect(self.edit_mass)
        self.table.itemSelectionChanged.connect(self.table_picked)
        v.addWidget(self.table)
        line = QHBoxLayout()
        self.import_layer, self.btn_import = QgsMapLayerComboBox(), QPushButton(tr("Add"))
        self.import_layer.setFilters(QgsMapLayerProxyModel.Filter.PolygonLayer)
        self.import_layer.setAllowEmptyLayer(True)
        self.import_layer.setLayer(None)
        self.btn_import.clicked.connect(self.import_masses)
        for w, s in ((QLabel(tr("From a layer")), 0), (self.import_layer, 1), (self.btn_import, 0)):
            line.addWidget(w, s)
        v.addLayout(line)
        self.clear_old = QCheckBox(tr("Leave out existing buildings under the new ones and in the lot"))
        self.clear_old.setChecked(True)
        self.clear_old.toggled.connect(self.later)
        v.addWidget(self.clear_old)
        more.setCollapsed(True)
        col.addWidget(more)
        col.addStretch()
        return body

    # ---- set-up sections
    def _site_box(self):
        box = QGroupBox(tr("1  Site"))
        self.site_layer = QgsMapLayerComboBox()
        self.site_layer.setAllowEmptyLayer(True)
        self.site_layer.setLayer(None)
        self.site_layer.layerChanged.connect(self.site_from_layer)
        view, draw = QPushButton(tr("Use map view")), QPushButton(tr("Draw on map"))
        self.btn_view, self.btn_draw = view, draw
        view.clicked.connect(self.site_from_view)
        draw.clicked.connect(self.draw_site)
        line = QHBoxLayout()
        line.addWidget(QLabel(tr("Extent of")))
        line.addWidget(self.site_layer, 1)
        line.addWidget(view)
        line.addWidget(draw)
        self.site_info = QLabel(tr("Choose a layer, use the map view, or draw a box."))
        v = QVBoxLayout(box)
        v.addLayout(line)
        v.addWidget(self.site_info)
        return box

    def _ground_box(self):
        box = QGroupBox(tr("2  Ground heights"))
        self.by_layers = QRadioButton(tr("From contours, spot heights and other layers"))
        self.by_dem = QRadioButton(tr("From a DEM I already have (without buildings)"))
        self.by_layers.setChecked(True)
        self.layers_part = QWidget()
        self.rows_box = QVBoxLayout(self.layers_part)
        self.rows_box.setContentsMargins(16, 0, 0, 0)
        self.btn_add = QPushButton(tr("+ Add height data"))
        self.btn_add.clicked.connect(lambda *_: self.add_row())
        self.rows_box.addWidget(self.btn_add, alignment=Qt.AlignmentFlag.AlignLeft)
        self.dem = QgsMapLayerComboBox()
        self.dem.setFilters(QgsMapLayerProxyModel.Filter.RasterLayer)
        self.dem.setAllowEmptyLayer(True)
        self.dem.setLayer(None)
        self.dem.hide()
        self.by_dem.toggled.connect(lambda on: (self.dem.setVisible(on), self.layers_part.setVisible(not on)))
        v = QVBoxLayout(box)
        for w in (self.by_layers, self.layers_part, self.by_dem, self.dem):
            v.addWidget(w)
        return box

    def _building_box(self):
        box = QGroupBox(tr("3  Existing buildings (white)"))
        self.bld = QgsMapLayerComboBox()
        self.bld.setFilters(QgsMapLayerProxyModel.Filter.PolygonLayer)
        self.bld.setAllowEmptyLayer(True)
        self.bld.setLayer(None)
        self.f_height, self.f_floors = QComboBox(), QComboBox()
        self.storey, self.assumed = spin(3, .5, 20, .1), spin(3, .1, 500, 1)
        floors = QHBoxLayout()
        floors.addWidget(self.f_floors, 1)
        floors.addWidget(QLabel("× " + tr("One floor")))
        floors.addWidget(self.storey)
        form = QFormLayout(box)
        form.addRow(tr("Building layer"), self.bld)
        form.addRow(tr("Height field"), self.f_height)
        form.addRow(tr("Floors field"), floors)
        form.addRow(tr("If both are missing, assume"), self.assumed)
        self.bld.layerChanged.connect(self.fill_building_fields)
        self.fill_building_fields()
        return box

    def _look_box(self):
        box = QgsCollapsibleGroupBox(tr("Look"))
        d = scene.LOOK
        self.op_old, self.op_new = self._slider(d["existing_opacity"]), self._slider(d["design_opacity"])
        self.color = QgsColorButton()
        self.color.setColor(QColor(d["design_color"]))
        self.sun_from, self.sun_up = spin(d["azimuth"], 0, 359, 15, "°", 0), spin(d["altitude"], 10, 85, 5, "°", 0)
        self.sun_from.setWrapping(True)
        self.shadows, self.lines = QCheckBox(tr("Shadows")), QCheckBox(tr("Contours"))
        self.floors, self.parallel = QCheckBox(tr("Floor lines")), QCheckBox(tr("Parallel view"))
        for w, k in ((self.shadows, "shadows"), (self.lines, "contours"), (self.floors, "floor_lines"), (self.parallel, "parallel")):
            w.setChecked(d[k])
            w.toggled.connect(self.relook)
        for s in (self.op_old, self.op_new):
            s.valueChanged.connect(self.relook)
        self.color.colorChanged.connect(self.relook)
        for s in (self.sun_from, self.sun_up):
            s.valueChanged.connect(self.relook)
        new, sun, checks = QHBoxLayout(), QHBoxLayout(), QHBoxLayout()
        new.addWidget(self.op_new, 1)
        new.addWidget(self.color)
        for w in (QLabel(tr("from")), self.sun_from, QLabel(tr("height")), self.sun_up):
            sun.addWidget(w)
        sun.addStretch()
        for w in (self.shadows, self.lines, self.floors, self.parallel):
            checks.addWidget(w)
        form = QFormLayout(box)
        form.addRow(tr("Existing: opacity"), self.op_old)
        form.addRow(tr("New: opacity, colour"), new)
        form.addRow(tr("Light"), sun)
        form.addRow("", checks)
        box.setCollapsed(True)
        return box

    def _slider(self, value):
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(30, 100)
        s.setValue(round(100 * value))
        s.setToolTip("%d%%" % s.value())
        s.valueChanged.connect(lambda v: s.setToolTip(f"{v}%"))
        return s

    def _output_box(self):
        box = QgsCollapsibleGroupBox(tr("Grid and output"))
        self.cell = spin(1, .1, 100, 1)
        self.folder = QgsFileWidget()
        self.folder.setStorageMode(QgsFileWidget.StorageMode.GetDirectory)
        self.folder.lineEdit().setPlaceholderText(tr("Next to the project if empty"))
        form = QFormLayout(box)
        form.addRow(tr("Cell size"), self.cell)
        form.addRow(tr("Save in"), self.folder)
        box.setCollapsed(True)
        return box

    # ---- window
    def tab_changed(self, now):
        self.sizes[self.tab] = self.size()
        self.tab = now
        self.resize(self.fitted(self.sizes[now]))
        self.btn_run.setVisible(now == 0)
        if now == 1 and self.isVisible():
            self.use_adjust()
        elif now == 0:
            self.leave_tools()

    def fitted(self, size):
        room = self.screen().availableGeometry()
        return QSize(min(size.width(), room.width() - 40), min(size.height(), room.height() - 60))

    def opened(self):
        """Called by the toolbar button."""
        if not self.placed:
            self.placed = True
            self.resize(self.fitted(self.sizes[self.tab]))
            saved = QgsSettings().value("easy_massing/pos")
            corner = self.iface.mainWindow().mapToGlobal(QPoint(8, 60))
            if saved is not None and any(s.availableGeometry().contains(saved + QPoint(40, 20)) for s in QApplication.screens()):
                corner = saved
            self.move(corner)
            self.restore()
        elif self.tabs.currentIndex() == 1:
            self.use_adjust()

    def closeEvent(self, event):
        QgsSettings().setValue("easy_massing/pos", self.pos())
        self.leave_tools()
        super().closeEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:        # must not close the window
            return event.accept()
        super().keyPressEvent(event)

    # ---- project
    def exclude(self):
        """The plugin's own copies are not offered as input."""
        own = [x for x in QgsProject.instance().mapLayers().values() if x.customProperty(ROLE) in ("design", "copy")]
        for c in [self.site_layer, self.bld, self.lot, self.dem, self.import_layer] + [r.layer for r in self.rows]:
            c.setExceptedLayerList(own)

    def layers_added(self, *_):
        QTimer.singleShot(0, self._new_layers)

    def _new_layers(self):
        self.exclude()
        if self.study is None:
            self.suggest()

    def reset(self):
        """Another project: nothing of the old one may stay on the map."""
        self.timer.stop()
        self.gone = None
        self.study = self.site = self.last_look = None
        self.adjust.uid = None
        self.design.clear()
        QTimer.singleShot(0, lambda: setattr(self, "gone", None))
        self.site_info.setText(tr("Choose a layer, use the map view, or draw a box."))
        self.report.clear()
        self.btn_image.setEnabled(False)
        self.hint_text = None
        self.show_design()

    def restore(self, *_):
        """Take up the design, the site and the lot that were kept with the project."""
        P = QgsProject.instance()
        text, crs = P.readEntry("easy_massing", "site")[0], QgsCoordinateReferenceSystem(P.readEntry("easy_massing", "site_crs")[0])
        try:
            if text and self.site is None and crs.isValid():
                self.set_site(QgsRectangle(*(float(v) for v in text.split(","))), crs)
            lot = P.mapLayer(P.readEntry("easy_massing", "lot")[0])
            if lot is not None:
                self.lot.setLayer(lot)
            had = self.design.layer is not None
            if self.design.find() and not had:
                if self.design.temporary():     # the project was saved while QGIS was closing
                    self.design.follow()
                if self.design.masses:
                    self.tabs.setCurrentIndex(1)
                    self.hint_now(tr("Your design was loaded ({n} buildings).").format(n=len(self.design.masses)))
            elif self.design.missing:
                self.tabs.setCurrentIndex(1)
                self.hint_now(tr("The design file was not found: {p}").format(p=self.design.missing), True)
        except Exception as x:
            self.fail(x)
        self.exclude()

    def project_saved(self, *_):
        if self.attempt(self.design.copy_home):         # at once: the project may be closing
            QTimer.singleShot(0, self._follow)

    def _follow(self):
        path = self.attempt(self.design.follow)
        if path:
            self.hint_now(tr("The design is now next to the project: {p}").format(p=os.path.basename(path)))

    def design_removed(self, path):
        self.gone = path
        QTimer.singleShot(100, self._tell_removed)

    def _tell_removed(self):
        if self.gone and self.design.layer is None:
            self.hint_now(tr("The design layer was removed from the map. The file is still there: {p}").format(p=self.gone), True)
        self.gone = None

    # ---- input helpers
    def suggest(self):
        """Offer layers whose field names look right, where nothing is chosen yet. The user can change everything."""
        if not self.rows:
            self.add_row()
        for lyr in QgsProject.instance().mapLayers().values():
            if not isinstance(lyr, QgsVectorLayer) or lyr.customProperty(ROLE):
                continue
            dim = QgsWkbTypes.geometryType(lyr.wkbType())
            if dim == QgsWkbTypes.GeometryType.LineGeometry and len(self.rows) == 1 and self.rows[0].layer.currentLayer() is None and find_field(lyr, GROUND_FIELDS):
                self.rows[0].layer.setLayer(lyr)
            elif dim == QgsWkbTypes.GeometryType.PolygonGeometry and self.bld.currentLayer() is None and (
                    find_field(lyr, FLOOR_FIELDS) or find_field(lyr, HEIGHT_FIELDS)):
                self.bld.setLayer(lyr)

    def add_row(self, layer=None):
        row = HeightRow(layer, self.drop_row)
        self.rows.append(row)
        self.rows_box.insertWidget(len(self.rows) - 1, row)
        self.exclude()
        return row

    def drop_row(self, row):
        self.rows.remove(row)
        self.rows_box.removeWidget(row)
        row.deleteLater()

    def fill_building_fields(self, *_):
        lyr = self.bld.currentLayer()
        for combo, names in ((self.f_height, HEIGHT_FIELDS), (self.f_floors, FLOOR_FIELDS)):
            combo.clear()
            combo.addItem(tr("(none)"), None)
            for f in (lyr.fields() if lyr else ()):
                combo.addItem(f.name(), f.name())
            hit = find_field(lyr, names)
            combo.setCurrentIndex(combo.findData(hit) if hit else 0)

    def set_site(self, rect, crs):
        self.site = (rect, crs)
        text = ""
        try:
            work = engine.pick_crs(self._crss())
            r = QgsCoordinateTransform(crs, work, QgsProject.instance()).transformBoundingBox(rect)
            text = tr("Site: {w:,.0f} × {h:,.0f} m").format(w=r.width(), h=r.height())
        except Exception:  # the real check runs in start()
            text = rect.toString(1)
        self.site_info.setText(text)
        P = QgsProject.instance()
        P.writeEntry("easy_massing", "site", ",".join(repr(v) for v in (rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum())))
        P.writeEntry("easy_massing", "site_crs", crs.toWkt())
        self.show_design()

    def site_from_layer(self, lyr):
        if lyr:
            self.set_site(lyr.extent(), lyr.crs())

    def site_from_view(self, *_):
        c = self.iface.mapCanvas()
        self.site_layer.setLayer(None)
        self.set_site(c.extent(), c.mapSettings().destinationCrs())

    def draw_site(self, *_):
        c = self.iface.mapCanvas()
        self.old_tool = c.mapTool() if c.mapTool() is not self.site_tool else None
        self.site_tool = QgsMapToolExtent(c)
        self.site_tool.extentChanged.connect(self._drawn)
        c.setMapTool(self.site_tool)

    def _drawn(self, rect):
        c = self.iface.mapCanvas()
        if rect.width() > 0 and rect.height() > 0:
            self.site_layer.setLayer(None)
            self.set_site(rect, c.mapSettings().destinationCrs())
        if self.old_tool and not sip.isdeleted(self.old_tool):
            c.setMapTool(self.old_tool)
        else:
            c.unsetMapTool(self.site_tool)

    def _specs(self):
        return [s for s in (r.spec() for r in self.rows) if s]

    def _crss(self):
        found = [self.dem.currentLayer()] if self.by_dem.isChecked() else [s["layer"] for s in self._specs()]
        return [x.crs() for x in found + [self.bld.currentLayer()] if x] + [QgsProject.instance().crs()]

    # ---- new buildings
    def footprints(self):
        ms = self.design.masses
        return [(m["uid"], m["geom"], z + masses.height(m)) for m, z in zip(ms, masses.starts(ms))]

    def ready(self):
        """Make sure there is a layer to draw in. False, with a message, when there cannot be one."""
        try:
            self.design.ensure(self.study["crs"] if self.study and self.alive() else engine.pick_crs(self._crss()))
        except Exception as x:
            if getattr(x, "code", None) == "no_metric_crs":
                self.say(tr("Drawing needs a layer in a coordinate system measured in metres."), warn=True)
            else:
                self.fail(x)
            return False
        self.exclude()
        return not self.design.editing()

    def use_adjust(self):
        self.adjust.locked = self.design.editing()
        self.iface.mapCanvas().setMapTool(self.adjust)
        self.hint_text = None
        self.show_tools()
        self.adjust.show()

    def leave_tools(self):
        now = self.iface.mapCanvas().mapTool()
        if now is not None and any(now is t for t in (self.adjust, self.pen, self.site_tool)):
            self.iface.mapCanvas().unsetMapTool(now)
            self.iface.actionPan().trigger()
        self.show_tools()

    def draw_mass(self, box):
        if not self.ready():
            return self.show_tools()
        self.pen.prepare(box, self.design.layer.crs(), [m["geom"] for m in self.design.masses], self.snap.isChecked())
        self.iface.mapCanvas().setMapTool(self.pen)
        self.hint_text = None
        self.show_tools()

    def drawn(self, geom):
        if geom is not None:
            self.add_mass(geom)
        self.use_adjust()
        self.iface.mapCanvas().setFocus()

    def add_mass(self, geom, crs=None, floors=5, storey=3.3, above=None, name=None):
        """Add one building and select it. geom is in the CRS of the design unless crs is given."""
        if not self.ready():
            return None
        if crs is not None:
            geom = QgsGeometry(geom)
            geom.transform(QgsCoordinateTransform(crs, self.design.layer.crs(), QgsProject.instance()))
        return self.attempt(lambda: self._select(self.design.add([{"geom": geom, "floors": floors, "storey": storey, "above": above, "name": name}])))

    def _select(self, ids):
        if ids:
            self.pick(ids[-1])
        return ids

    def attempt(self, what):
        try:
            return what()
        except Exception as x:
            self.fail(x)

    def import_masses(self, *_):
        lyr = self.import_layer.currentLayer()
        if lyr is None:
            return self.say(tr("Choose a layer with new buildings."), warn=True)
        if not lyr.crs().isValid():
            return self.say(tr(ERRORS["layer_no_crs"]).format(d=html.escape(lyr.name())), warn=True)
        if lyr.featureCount() > 500:
            return self.say(tr("This layer has more than 500 shapes. Choose a layer with only the new buildings."), warn=True)
        if not self.ready():
            return
        f_n, f_f, f_h, f_s, f_a = (find_field(lyr, n) for n in (NAME_FIELDS, FLOOR_FIELDS, HEIGHT_FIELDS, STOREY_FIELDS, ABOVE_FIELDS))
        t = QgsCoordinateTransform(lyr.crs(), self.design.layer.crs(), QgsProject.instance())
        guessed, new = 0, []
        for f in lyr.getFeatures():
            g = QgsGeometry(f.geometry())
            g = masses.multi(g) if not g.isEmpty() else None
            if g is None:
                continue
            g.transform(t)

            def get(field, f=f):
                return engine.number(f[field]) if field else None

            floors, h, storey, above = get(f_f), get(f_h), get(f_s), get(f_a)
            floors = round(floors) if floors and floors >= .5 else None
            storey = storey if storey and storey > 0 else None
            h = h if h and h > 0 else None
            if floors is None:
                floors = max(1, round(h / (storey or 3.3))) if h else 5
                guessed += h is None
            floors = min(floors, 200)
            if h:
                storey = h / floors         # the given height is kept
            new.append({"geom": g, "floors": floors, "storey": max(1.0, min(50.0, storey or 3.3)), "above": None if above is None else max(0.0, above), "name": str(f[f_n]) if f_n and f[f_n] else None})
        ids = self.attempt(lambda: self._select(self.design.add(new))) if new else []
        text = tr("{n} new buildings were added.").format(n=len(ids or ()))
        if guessed:
            text += " ⚠ " + tr("{n} had no floors or height and were given 5 floors.").format(n=guessed)
        self.hint_now(text)

    def pick(self, uid):
        """Select one building everywhere: map, panel, list."""
        self.adjust.uid = uid
        self.show_one()
        self.show_tools()
        self.table.blockSignals(True)
        self.table.clearSelection()
        for r, m in enumerate(self.design.masses):
            if m["uid"] == uid and r < self.table.rowCount():
                self.table.selectRow(r)
        self.table.blockSignals(False)
        self.adjust.show()

    def table_picked(self):
        rows = {x.row() for x in self.table.selectedIndexes()}
        if rows:
            uid = self.design.masses[min(rows)]["uid"]
            if uid != self.adjust.uid:
                self.pick(uid)

    def reshape(self, uid, geom):
        self.attempt(lambda: self.design.change(uid, geom=geom))

    def asked(self, what):
        if what == "delete":
            self.drop_masses()
        else:
            self.step(-1 if what == "undo" else 1)

    def step(self, by):
        if self.design.can(by):
            self.attempt(lambda: self.design.step(by))

    def duplicate(self, *_):
        m = self.design.get(self.adjust.uid)
        if m is None or self.design.editing():
            return
        g = QgsGeometry(m["geom"])
        g.translate(g.boundingBox().width() + 5, 0)
        self.attempt(lambda: self._select(self.design.add([{**m, "geom": g, "above": None, "name": next_name(m["name"], {x["name"] for x in self.design.masses})}])))

    def drop_masses(self, *_):
        if self.design.get(self.adjust.uid) is not None and not self.design.editing():
            uid, self.adjust.uid = self.adjust.uid, None
            self.attempt(lambda: self.design.drop([uid]))

    def edit_one(self, **values):
        if self.adjust.uid is None or self.design.editing() or values.get("name") == "":
            return self.show_one()
        self.attempt(lambda: self.design.change(self.adjust.uid, **values))

    def edit_auto(self, on):
        self.edit_one(above=None if on else self.e_start.value())

    def finish_editing(self, save):
        lyr = self.design.layer
        if lyr is None or not lyr.isEditable():
            return
        if save and not lyr.commitChanges():
            return self.say(html.escape(" ".join(lyr.commitErrors())), warn=True)
        if not save:
            lyr.rollBack()

    # ---- what the design tab shows
    def show_design(self):
        """Bring every number and mark in line with the design layer."""
        d = self.design
        self.starts = masses.starts(d.masses)
        if self.adjust.uid is not None and d.get(self.adjust.uid) is None:
            self.adjust.uid = None
        self.adjust.locked = d.editing()
        if d.editing() and self.iface.mapCanvas().mapTool() is self.pen:
            self.use_adjust()       # what is being drawn could not be saved now
        self.adjust.crs = d.layer.crs() if d.layer is not None else None
        self.notices["edit"].setVisible(d.editing())
        self.notices["temp"].setVisible(d.temporary())
        self.notices["no3d"].setVisible(self.study is None and self.task is None)
        self.fill_table()
        self.show_one()
        self.show_tools()
        self.show_total()
        self.show_outside()
        self.adjust.show()
        self.later()

    def show_tools(self, *_):
        tool, free = self.iface.mapCanvas().mapTool(), not self.design.editing()
        self.btn_adjust.setChecked(tool is self.adjust)
        self.btn_box.setChecked(tool is self.pen and self.pen.box)
        self.btn_poly.setChecked(tool is self.pen and not self.pen.box)
        for b in (self.btn_box, self.btn_poly, self.btn_import, self.snap):
            b.setEnabled(free)
        for b in (self.btn_copy, self.btn_drop):
            b.setEnabled(free and self.adjust.uid is not None)
        self.btn_undo.setEnabled(self.design.can(-1))
        self.btn_redo.setEnabled(self.design.can(1))
        if getattr(self, "hint_text", None):
            return
        self.hint.setStyleSheet("color: gray")
        if tool is self.pen:
            self.hint.setText(tr("1/3 Start of a side · 2/3 End · 3/3 Depth · Esc cancels") if self.pen.box else
                              tr("Click the corners, right-click to finish. Backspace removes the last corner, Esc cancels."))
        elif not free:
            self.hint.setText(tr("On the map you can only select for now."))
        elif self.design.masses and tool is not self.adjust:
            self.hint.setText(tr("Press Select and adjust to change buildings on the map."))
        elif self.design.masses:
            self.hint.setText(tr("Inside: move · Edge: push · Corner: reshape · Round dot: rotate · Delete: remove"))
        else:
            self.hint.setText(tr("Choose Rectangle or Polygon and draw on the map."))

    def hint_now(self, text, warn=False):
        """A message that stays until the next action."""
        self.hint_text = text
        self.hint.setStyleSheet("color: #B04A00" if warn else "color: #2E6B34")
        self.hint.setText(text)
        QTimer.singleShot(8000, lambda: self._hint_over(text))

    def _hint_over(self, text):
        if not sip.isdeleted(self) and getattr(self, "hint_text", None) == text:
            self.hint_text = None
            self.show_tools()

    def show_one(self):
        m = self.design.get(self.adjust.uid)
        self.one_none.setVisible(m is None)
        self.one_body.setVisible(m is not None)
        if m is None:
            return
        self.one_body.setEnabled(not self.design.editing())
        z = self.starts[self.design.masses.index(m)] if len(self.starts) == len(self.design.masses) else 0.0
        widgets = (self.e_name, self.e_floors, self.e_storey, self.e_auto, self.e_start)
        for w in widgets:
            w.blockSignals(True)
        if self.e_name.text() != m["name"]:
            self.e_name.setText(m["name"])
        self.e_floors.setValue(m["floors"])
        self.e_storey.setValue(m["storey"])
        self.e_auto.setChecked(m["above"] is None)
        self.e_start.setValue(z)
        self.e_start.setEnabled(m["above"] is not None)
        for w in widgets:
            w.blockSignals(False)
        a = m["geom"].area()
        self.e_info.setText(tr("Height {h:.1f} m = floors × floor height\nFootprint {a:,.0f} m² · floor area {g:,.0f} m²").format(h=masses.height(m), a=a, g=a * m["floors"]))

    def show_total(self):
        ms = [{**m, "above": z} for m, z in zip(self.design.masses, self.starts)]
        lot = self.lot_shape(self.design.layer.crs()) if self.design.layer is not None else None
        num = masses.numbers(ms, lot)
        n = num or {"masses": 0, "footprint": 0, "gfa": 0}
        text = tr("All {n} buildings: footprint {f:,.0f} m², floor area {g:,.0f} m²").format(n=n["masses"], f=n["footprint"], g=n["gfa"])
        if num and "bcr" in num:
            text += "<br><b>" + tr("Coverage {b:.1f}% · Floor area ratio {r:.1f}%").format(b=num["bcr"], r=num["far"]) + "</b>"
        else:
            text += "<br><span style='color:gray'>" + tr(
                "This layer has several parcels. Select the ones that make the lot." if self.lot_many else
                "Choose a lot to see coverage and floor area ratio." if self.lot.currentLayer() is None else
                "This layer has no parcels." if self.lot.currentLayer().featureCount() == 0 else "Draw a building to see coverage and floor area ratio.") + "</span>"
        self.total.setText(text)
        self.lot_outside = num.get("outside", 0) if num else 0

    def outside_site(self):
        """New buildings that are not completely inside the site and so are missing in the 3D view."""
        if self.design.layer is None or not (self.study or self.site):
            return []
        rect, crs = (self.study["site"], self.study["crs"]) if self.study else self.site
        t = QgsCoordinateTransform(self.design.layer.crs(), crs, QgsProject.instance())
        area, out = QgsGeometry.fromRect(rect), []
        for m in self.design.masses:
            g = QgsGeometry(m["geom"])
            g.transform(t)
            if not g.within(area):
                out.append(m)
        return out

    def show_outside(self):
        out = self.outside_site()
        self.outside.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        for m in out:
            self.outside.addGeometry(m["geom"], self.design.layer.crs())
        found = [tr("{name} is not inside the site, so it is not in the 3D view. Move it in or make the site larger.").format(name=m["name"]) for m in out]
        ms = []
        for m, z in zip(self.design.masses, self.starts):
            ms.append({**m, "base": z, "top": z + masses.height(m)})
        found += [tr("{a} and {b} fill the same space, so floor area is counted twice.").format(a=a, b=b) for a, b in masses.clashes(ms)]
        if self.lot_outside > .5:
            found.append(tr("{a:,.0f} m² of the new buildings lies outside the lot.").format(a=self.lot_outside))
        if self.design.broken:
            found.insert(0, tr("A field of the design layer is missing (uid, name, floors, storey_m, above_m). Undo that change in QGIS."))
        if self.design.skipped:
            found.append(tr("{n} shapes are not polygons and were skipped.").format(n=self.design.skipped))
        self.warning.setText("⚠ " + found[0] + (" " + tr("(and {n} more)").format(n=len(found) - 1) if len(found) > 1 else "") if found else "")
        self.warning.setToolTip("\n".join(found))
        self.warning.setVisible(bool(found))

    def fill_table(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.design.masses))
        free = not self.design.editing()
        for r, (m, z) in enumerate(zip(self.design.masses, self.starts)):
            above = tr("auto") + f" ({z:.1f})" if m["above"] is None else f"{z:.1f}"
            for c, text in enumerate((m["name"], str(m["floors"]), f"{m['storey']:.2f}", above, f"{masses.height(m):.1f}", f"{m['geom'].area():,.0f}")):
                item = QTableWidgetItem(text)
                if c in (TOTAL, AREA) or not free:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    item.setForeground(QColor("gray"))
                self.table.setItem(r, c, item)
            if m["uid"] == self.adjust.uid:
                self.table.selectRow(r)
        self.table.blockSignals(False)

    def edit_mass(self, r, c):
        m, text = self.design.masses[r], self.table.item(r, c).text().strip()
        v = engine.number(text)
        new = {}
        if c == NAME and text:
            new = {"name": text}
        elif c == FLOORS and v is not None and 1 <= round(v) <= 200:
            new = {"floors": round(v)}
        elif c == STOREY and v is not None and 1 <= v <= 50:
            new = {"storey": v}
        elif c == ABOVE and (not text or v is not None and 0 <= v <= 1000):
            new = {"above": v if text else None}
        # Later, because the table is still busy. An unusable entry goes back to the old value.
        QTimer.singleShot(0, lambda: self.attempt(lambda: new and self.design.change(m["uid"], **new) or self.fill_table()))

    # ---- lot
    def lot_changed(self, lyr):
        if self.lot_layer is not None and not sip.isdeleted(self.lot_layer):
            try:
                self.lot_layer.selectionChanged.disconnect(self.lot_selected)
            except TypeError:
                pass
        self.lot_layer = lyr
        if lyr is not None:
            lyr.selectionChanged.connect(self.lot_selected)
        P, key = QgsProject.instance(), lyr.id() if lyr is not None else ""
        if P.readEntry("easy_massing", "lot")[0] != key:
            P.writeEntry("easy_massing", "lot", key)
        self.lot_selected()

    def lot_selected(self, *_):
        self.show_total()
        self.show_outside()
        self.later()

    def lot_shape(self, crs):
        """The selected parcels, or the only parcel of the layer. Several parcels without a selection are no lot."""
        lyr = self.lot.currentLayer()
        self.lot_many = False
        if lyr is None:
            return None
        chosen = lyr.selectedFeatures()
        if not chosen:
            if lyr.featureCount() != 1:
                self.lot_many = lyr.featureCount() > 1
                return None
            chosen = lyr.getFeatures()
        t = QgsCoordinateTransform(lyr.crs(), crs, QgsProject.instance())
        shapes = []
        for f in chosen:
            g = QgsGeometry(f.geometry())
            if not g.isEmpty():
                g.transform(t)
                shapes.append(g)
        return masses.multi(QgsGeometry.unaryUnion(shapes)) if shapes else None

    # ---- run
    def start(self, *_):
        if self.task:
            return
        msg = None
        dem = self.dem.currentLayer() if self.by_dem.isChecked() else None
        if not self.site:
            msg = "Choose the site first."
        elif self.by_dem.isChecked() and dem is None:
            msg = "Choose a DEM."
        elif not self.by_dem.isChecked() and not self._specs():
            msg = "Add at least one layer with ground heights."
        if msg:
            self.tabs.setCurrentIndex(0)        # what is missing is on that tab
            return self.say(tr(msg), warn=True)
        QgsApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            crs = engine.pick_crs(self._crss())
            px = self.cell.value()
            rect = engine.snap(QgsCoordinateTransform(self.site[1], crs, QgsProject.instance()).transformBoundingBox(self.site[0]), px)
            kw = {"site": rect, "crs": crs, "px": px, "azimuth": self.sun_from.value(), "out_dir": self._out_dir()}
            if dem:
                kw["dem"] = {"path": dem.source(), "wkt": engine._wkt(dem.crs()), "has_buildings": False}
            else:
                kw["heights"] = engine.collect_heights(self._specs(), crs, rect)
            lyr = self.bld.currentLayer()
            if lyr:
                kw["buildings"], kw["crossing"] = engine.collect_buildings(lyr, crs, rect, self.f_height.currentData(), self.f_floors.currentData(),
                                                                           self.storey.value(), self.assumed.value())
        except Exception as x:
            return self.fail(x)
        finally:
            QgsApplication.restoreOverrideCursor()
        self.task = BuildTask(kw, self.finish)
        self.task.progressChanged.connect(lambda p: self.bar.setValue(int(p)))
        self._busy(True)
        QgsApplication.taskManager().addTask(self.task)

    def _out_dir(self):
        base = self.folder.filePath().strip() or QgsProject.instance().homePath()
        self.temporary = not base
        base = os.path.join(base or tempfile.gettempdir(), "easy_massing_results")
        stamp = path = os.path.join(base, time.strftime("%Y%m%d_%H%M%S"))
        n = 2
        while os.path.exists(path):
            path = f"{stamp}_{n}"
            n += 1
        return path

    def _busy(self, on):
        self.bar.setVisible(on)
        self.bar.setValue(0)
        self.btn_cancel.setVisible(on)
        self.btn_run.setEnabled(not on)
        self.notices["no3d"].setVisible(not on and self.study is None)
        if on:
            self.say(tr("Working…"))

    def finish(self, task):
        self.task = None
        self._busy(False)
        if task.error:
            return self.fail(task.error)
        if task.result is None:
            return self.say(tr("Cancelled."))
        kw, r = task.kwargs, task.result
        old = self.study
        try:
            layers = scene.load(r["files"])
            self.study = {"site": r["site"], "crs": kw["crs"], "px": kw["px"], "ground": r["ground"], "buildings": kw.get("buildings") or [],
                          "layers": layers, "files": r["files"], "stats": r["stats"], "out_dir": kw["out_dir"], "azimuth": kw["azimuth"],
                          "heights": (kw.get("heights") or {}).get("layers", ()), "gone": None}
            self.last_look = None
            masses.fill(layers["contours"], masses.contour_rows(kw.get("heights"), r["files"]["dem"], r["site"]))
            masses.fill(layers["block_sides"], masses.side_rows(r["ground"], r["site"], kw["px"]))
            self._add_to_map(layers)
            self.update_design()
            scene.restyle(layers, self.look())
            self.open_view(new=True)
        except Exception as x:
            self.timer.stop()
            if self.canvas_alive():
                scene.empty(self.canvas.mapSettings())
            if self.study is not old and self.study.get("group") is not None:
                self._remove(self.study)
            self.study = old
            if self.canvas_alive() and self.alive():
                self.open_view(new=True)
                self.hold = True        # the refresh that follows must not wipe the message
            return self.fail(x)
        if old:
            self._remove(old)
        for g in QgsProject.instance().layerTreeRoot().findGroups():      # a result that came with a reopened project
            if g.customProperty("easy_massing/result") and g is not self.study["group"] and g.name() != self.study["group"].name():
                ids = [n.layerId() for n in g.findLayers()]
                for c in self.views(set(ids)):          # a view must let go of a layer before it is removed, or QGIS closes
                    if c is not self.canvas:
                        scene.empty(c.mapSettings())
                QgsProject.instance().removeMapLayers(ids)
                g.parent().removeChildNode(g)
        self.btn_image.setEnabled(True)
        self.show_design()
        self.tell()
        self.tabs.setCurrentIndex(1)

    def _add_to_map(self, layers):
        P = QgsProject.instance()
        group = P.layerTreeRoot().insertGroup(1 if self.design.layer is not None else 0, "Easy Massing " + os.path.basename(self.study["out_dir"]))
        group.setCustomProperty("easy_massing/result", 1)
        self.study["group"] = group
        for k, lyr in layers.items():
            P.addMapLayer(lyr, False)
            node = group.addLayer(lyr)
            node.setItemVisibilityChecked(k in ("existing", "lot", "contours", "relief"))
            node.setExpanded(k == "existing")

    def _remove(self, study):
        """Take the layers of the previous run off the map. Its files stay."""
        QgsProject.instance().removeMapLayers([x.id() for x in study["layers"].values() if not sip.isdeleted(x)])
        if not sip.isdeleted(study["group"]) and study["group"].parent():
            study["group"].parent().removeChildNode(study["group"])

    def alive(self):
        return self.study is not None and not any(sip.isdeleted(x) for x in self.study["layers"].values())

    # ---- changes after the first run
    def later(self, *_):
        if self.study:
            self.timer.start()

    def relook(self, *_):
        self.later()

    def look(self):
        return {"existing_opacity": self.op_old.value() / 100, "design_opacity": self.op_new.value() / 100, "design_color": self.color.color().name(),
                "azimuth": self.sun_from.value(), "altitude": self.sun_up.value(), "shadows": self.shadows.isChecked(),
                "contours": self.lines.isChecked(), "floor_lines": self.floors.isChecked(), "parallel": self.parallel.isChecked()}

    def refresh(self):
        if self.task or not self.study:
            return
        if not self.alive():
            self.study = None
            self.btn_image.setEnabled(False)
            self.show_design()
            return self.say(tr("The layers of this study were removed. Press Create 3D again."), warn=True)
        s, look = self.study, self.look()
        try:
            if look["azimuth"] != s["azimuth"]:
                masses.save_relief(s["files"]["relief"], masses.relief(s["ground"], s["px"], look["azimuth"]), s["site"], s["px"], engine._wkt(s["crs"]))
                s["azimuth"] = look["azimuth"]
                s["layers"]["relief"].dataProvider().reloadData()
                s["layers"]["relief"].triggerRepaint()
            before = s.get("shown", False)
            fewer = self.update_design()
            s["shown"] = bool(s["design"])
            if s["shown"] and not before:       # a layer that was empty enters an open 3D view only when the view is set up again
                self.last_look = None
            if look == self.last_look:      # only buildings changed: leave the ground and the light alone
                scene.restyle(s["layers"], look, ("new_buildings", "floor_lines") + (("existing",) if fewer else ()))
            else:
                scene.restyle(s["layers"], look)
                if self.canvas_alive():
                    scene.configure(self.canvas.mapSettings(), s["layers"], look, s["site"], s["crs"], QgsProject.instance(), first=False)
                    self.last_look = look
        except Exception as x:
            return self.fail(x)
        if self.hold:
            self.hold = False
        else:
            self.tell()

    def update_design(self):
        """Fill the 3D copies from the design. Returns True when the set of existing buildings changed."""
        s = self.study
        lot = self.lot_shape(s["crs"])
        if lot is not None and not lot.intersects(s["site"]):
            lot = None
        given = []
        if self.design.layer is not None:
            t = QgsCoordinateTransform(self.design.layer.crs(), s["crs"], QgsProject.instance())
            for m, z in zip(self.design.masses, masses.starts(self.design.masses)):
                g = QgsGeometry(m["geom"])
                g.transform(t)
                given.append({**m, "above": z, "geom": g})
        good, lost = masses.place(given, s["ground"], s["site"], s["px"])
        kept, gone = masses.cleared(s["buildings"], good, lot) if self.clear_old.isChecked() else (s["buildings"], [])
        ids = {id(b) for b in gone}
        layers = s["layers"]
        fewer = ids != s["gone"]
        if fewer:
            masses.fill(layers["existing"], masses.existing_rows(kept))
            s["gone"] = ids
        masses.fill(layers["new_buildings"], masses.design_rows(good))
        masses.fill(layers["floor_lines"], masses.floor_rows(good))
        masses.fill(layers["lot"], [(lot, {"area": round(lot.area(), 1)})] if lot is not None else [])
        s.update(design=good, all=given, lost=lost, kept=kept, removed=len(gone), lot=lot)
        return fewer

    # ---- 3D view
    def canvas_alive(self):
        return self.canvas is not None and not sip.isdeleted(self.canvas)

    def views(self, ids):
        """Open 3D views that show any of these layers. QGIS opens the views of a project again together with the project."""
        out = []
        for c in self.iface.mapCanvases3D():
            s = c.mapSettings()
            ground = s.terrainSettings() if s is not None else None
            dem = ground.layer() if hasattr(ground, "layer") else None
            if s is not None and any(x.id() in ids for x in s.layers() + ([dem] if dem else [])):
                out.append(c)
        return out

    def open_view(self, new=False):
        s, P = self.study, QgsProject.instance()
        if not self.canvas_alive():         # go on with the view that came with a reopened project
            old = {n.layerId() for g in P.layerTreeRoot().findGroups() if g.customProperty("easy_massing/result") for n in g.findLayers()}
            self.canvas = next(iter(self.views(old)), None)
        made = not self.canvas_alive()
        if made:
            self.canvas = self.iface.createNewMapCanvas3D("Easy Massing 3D")
            if self.canvas is None:
                raise RuntimeError(tr("QGIS could not open a 3D view."))
        scene.configure(self.canvas.mapSettings(), s["layers"], self.look(), s["site"], s["crs"], P)
        # Layers that are off on the map reach a new view only when their 3D style is set again a little later.
        self.timer.start()
        self.last_look = None
        if made:
            self._enlarge()
        if made or new:
            self.look_from("SE")

    def _enlarge(self):
        """A new 3D view opens small. When it is a window of its own, give it the right side of the screen, so that the map stays free."""
        for w in QgsApplication.topLevelWidgets():
            if w.isVisible() and w is not self and w is not self.iface.mainWindow() and "Easy Massing" in w.windowTitle():
                room = self.iface.mainWindow().screen().availableGeometry()
                width, height = min(900, int(.45 * room.width())), min(900, room.height() - 60)
                w.resize(width, height)
                w.move(room.right() - width - 4, room.top() + 34)

    def look_from(self, key):
        if not self.alive():
            return self.say(tr("Press Create 3D first."), warn=True)
        try:
            if not self.canvas_alive():
                return self.open_view()
            s = self.study
            shapes = [m["geom"] for m in s["design"]] if self.target.currentData() == "design" else []
            if shapes:
                box = QgsGeometry.unaryUnion(shapes).boundingBox()
                top = max(m["top"] for m in s["design"])
                level = (min(m["ground"] for m in s["design"]) + top) / 2
                size = max(box.width(), box.height(), top - level, 20)
                close = min(1.0, 2.2 * size / max(s["site"].width(), s["site"].height()))
                center = box.center()
            else:
                center, level, close = s["site"].center(), s["stats"]["ground_min"], 1.0
            self.canvas.cameraController().setCameraPose(scene.pose(s["site"], center, level, key, close, self.canvas.mapSettings().origin()))
        except Exception as x:
            self.fail(x)

    def ask_image(self, *_):
        if not self.alive() or not self.canvas_alive():
            return self.say(tr("Open the 3D view first (press a view button)."), warn=True)
        path, _ = QFileDialog.getSaveFileName(self, tr("Save image"), os.path.join(self.study["out_dir"], time.strftime("view_%H%M%S.png")), "PNG (*.png)")
        if path:
            self.save_image(path)

    def save_image(self, path):
        QgsApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            good = scene.save_image(self.canvas.mapSettings(), self.canvas.cameraController().cameraPose(), path, QgsProject.instance())
        except Exception as x:
            return self.fail(x)
        finally:
            QgsApplication.restoreOverrideCursor()
        if good:
            self.say(tr("Image saved: {p}").format(p=html.escape(path)))
        else:
            self.fail(engine.SurfaceError("write", path))

    # ---- messages
    def tell(self):
        s = self.study
        st = masses.status(s["kept"], s["site"].area())
        num = masses.numbers(s["all"], s["lot"])
        notes = self.notes(st, num)
        def p(t, warn=False):
            return f"<p style='margin:3px{';color:#b04a00' if warn else ''}'>{'⚠ ' if warn else ''}{t}</p>"

        out = []
        if num:
            t = tr("<b>New buildings</b>: footprint {f:,.0f} m², floor area {g:,.0f} m², height {h:.1f} m.").format(f=num["footprint"], g=num["gfa"], h=num["height"])
            if "bcr" in num:
                t += " " + tr("Lot {l:,.0f} m², coverage {b:.1f}%, floor area ratio {r:.1f}%.").format(l=num["lot"], b=num["bcr"], r=num["far"])
            out.append(p(t))
        if s["buildings"]:
            out.append(p(tr("<b>Existing buildings</b>: {n:,}, covering {c:.1f}% of the site, highest {h:.1f} m.").format(n=st["number"], c=st["cover"], h=st["max"])))
            cells = "".join("<tr><td>{}</td><td align='right'>{:,}</td><td align='right'>{:,.0f}</td></tr>".format(
                tr("over {lo} m").format(lo=lo) if hi is None else tr("{lo} to {hi} m").format(lo=lo, hi=hi), n, a) for lo, hi, n, a in st["rows"])
            out.append(f"<table cellpadding='3'><tr><th align='left'>{tr('Height')}</th><th>{tr('Number')}</th><th>{tr('Footprint (m²)')}</th></tr>{cells}</table>")
        self.say("".join(out) + "".join(p(t, warn) for t, warn in notes))
        rows = [(f"existing: {lo} to {hi or ''} m, number", n) for lo, hi, n, _ in st["rows"]]
        rows += [(f"existing: {lo} to {hi or ''} m, footprint m2", a) for lo, hi, _, a in st["rows"]]
        rows += [(f"existing: {k}", st[k]) for k in ("number", "footprint", "cover", "mean", "max")]
        rows += [(f"existing: height {k}", s["stats"]["from_" + k]) for k in (engine.SRC_HEIGHT, engine.SRC_FLOORS, engine.SRC_ASSUMED)]
        rows += [(f"new: {k}", v) for k, v in (num or {}).items()]
        for m in s["design"]:
            rows.append((f"new building {m['name']}", f"{m['floors']} floors x {m['storey']:.2f} m, starts {m['above']:.1f} m above ground, "
                                                      f"footprint {m['geom'].area():.1f} m2, ground {m['ground']:.2f} m, top {m['top']:.2f} m"))
        rows += [("note", t) for t, _ in notes]
        masses.save_numbers(s["files"]["numbers"], rows)

    def notes(self, st, num):
        s, out = self.study, []
        k = s["stats"]
        def add(text, warn=False, **v):
            out.append((tr(text).format(**v), warn))

        if s["lost"]:
            add("Not drawn, because it is not completely inside the site: {l}. Make the site larger.", True, l=html.escape(", ".join(s["lost"])))
        for a, b in masses.clashes(s["design"])[:3]:
            add("{a} and {b} fill the same space, so floor area is counted twice.", True, a=html.escape(a), b=html.escape(b))
        if num and num.get("outside", 0) > .5:
            add("{a:,.0f} m² of the new buildings lies outside the lot.", True, a=num["outside"])
        steep = [m["name"] for m in s["design"] if m["above"] <= 0 and m["ground_high"] - m["ground"] > 3]
        if steep:
            add("The ground under {l} differs by more than 3 m. The building stands on the lowest point.", True, l=html.escape(", ".join(steep)))
        if s["removed"]:
            add("{n:,} existing buildings were left out for the new ones.", n=s["removed"])
        if s["buildings"]:
            add("Existing heights: {a:,} given, {b:,} from floors, {c:,} assumed.", bool(k["from_assumed"]), a=k["from_height"], b=k["from_floors"], c=k["from_assumed"])
        if k["crossing_edge"]:
            add("{n:,} buildings cross the edge of the site and were left out. Make the site larger if you need them.", True, n=k["crossing_edge"])
        if (k["flat_buildings_pct"] or 0) >= 20:
            add("{p:.0f}% of the ground under buildings is perfectly flat. There is probably no height data between contours there. Spot heights or a coastline can help.", True, p=k["flat_buildings_pct"])
        if k["empty_pct"] >= .05:
            add("{p:.1f}% of the site has no ground height and stays empty.", True, p=k["empty_pct"])
        if num:
            add("Floor area is footprint × floors. It is not checked against any building rule.")
        add("Shadows are for the picture. The light is not the sun of a certain day.")
        add("Saved in {p}", p=html.escape(s["out_dir"]))
        if self.temporary:
            add("This is a temporary folder. Save the project first to keep results next to it.", True)
        return out

    def say(self, text, warn=False):
        self.report.setHtml(f"<p style='color:#b04a00'>⚠ {text}</p>" if warn else text)
        if warn:
            self.hint_now(text, True)

    def fail(self, x):
        code = getattr(x, "code", None)
        d = getattr(x, "detail", "") or str(x)
        self.say(tr(ERRORS.get(code, "Could not finish: {d}")).format(d=html.escape(d)), warn=True)

    def show_help(self, *_):
        self.tabs.setCurrentIndex(0)
        ko = tr("Cancel") != "Cancel"
        with open(os.path.join(os.path.dirname(__file__), "help_ko.html" if ko else "help.html"), encoding="utf-8") as f:
            self.report.setHtml(f.read())

    def cleanup(self):
        self.timer.stop()
        self.design.timer.stop()
        P = QgsProject.instance()
        for sig, slot in ((P.cleared, self.reset), (P.layersAdded, self.layers_added), (P.projectSaved, self.project_saved), (self.iface.projectRead, self.restore),
                          (self.iface.mapCanvas().mapToolSet, self.show_tools)):
            try:
                sig.disconnect(slot)
            except TypeError:
                pass
        if self.task:
            self.task.done = None
            self.task.cancel()
            self.task = None
        self.leave_tools()
        for t in (self.adjust, self.pen):
            t.remove_bands()
        self.iface.mapCanvas().scene().removeItem(self.outside)
