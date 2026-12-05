import base64
import io
import math
from decimal import Decimal, ROUND_HALF_UP

import pandas as pd
import streamlit as st
from PIL import Image, ImageOps


st.set_page_config(
    page_title="Plot digitizer",
    page_icon=":material/monitoring:",
    layout="wide",
)

st.title("Plot digitizer")

DATASET_COLORS = (
    "#ff4b4b",
    "#2563eb",
    "#16a34a",
    "#9333ea",
    "#d97706",
    "#0891b2",
    "#db2777",
    "#4b5563",
)

for key, default in {
    "calibration": {},
    "calibration_confirmed": False,
    "confirmed_axis_values": None,
    "previous_calibration_method": "Four axis bounds",
    "image_name": None,
    "x_axis_label": "x-label",
    "y_axis_label": "y-label",
    "show_coordinates": True,
    "show_axes": True,
    "show_grid": True,
    "show_right_panel": True,
}.items():
    st.session_state.setdefault(key, default)

if "datasets" not in st.session_state:
    st.session_state.datasets = [
        {
            "name": "Dataset 1",
            "points": st.session_state.pop("points", []),
            "color": DATASET_COLORS[0],
        }
    ]
else:
    st.session_state.pop("points", None)
for dataset_index, dataset in enumerate(st.session_state.datasets):
    dataset.setdefault(
        "color",
        DATASET_COLORS[dataset_index % len(DATASET_COLORS)],
    )
st.session_state.pop("plot_mode", None)
st.session_state.setdefault("active_dataset_index", 0)


def clear_dataset_points():
    for dataset in st.session_state.datasets:
        dataset["points"] = []


def snap_to_interval(value, interval, tolerance_percent):
    decimal_value = Decimal(str(value))
    decimal_interval = Decimal(str(interval))
    rounded_steps = (decimal_value / decimal_interval).to_integral_value(
        rounding=ROUND_HALF_UP
    )
    snapped_value = rounded_steps * decimal_interval
    tolerance = (
        decimal_interval * Decimal(str(tolerance_percent)) / Decimal(100)
    )
    if abs(decimal_value - snapped_value) <= tolerance:
        return float(snapped_value)
    return value


def snap_to_power_of_ten(value, tolerance_percent):
    if not math.isfinite(value) or value <= 0 or not math.isfinite(tolerance_percent):
        return value

    log_value = math.log10(value)
    nearest_exponent = math.floor(log_value + 0.5)
    tolerance = tolerance_percent / 100
    epsilon = math.ulp(max(1.0, abs(log_value))) * 4
    if abs(log_value - nearest_exponent) <= tolerance + epsilon:
        snapped_value = 10.0 ** nearest_exponent
        if math.isfinite(snapped_value) and snapped_value > 0:
            return snapped_value
    return value


def snap_axis_coordinate(value, interval, tolerance_percent, axis_scale):
    if axis_scale == "Logarithmic":
        return snap_to_power_of_ten(value, tolerance_percent)
    return snap_to_interval(value, interval, tolerance_percent)


def axis_value_to_scale_space(value, axis_scale):
    if axis_scale == "Logarithmic":
        if value <= 0:
            return None
        return math.log10(value)
    return value


def axis_value_from_scale_space(value, axis_scale):
    return 10 ** value if axis_scale == "Logarithmic" else value


def logarithmic_axis_tick_values(values):
    positive_values = [
        value for value in values if math.isfinite(value) and value > 0
    ]
    if not positive_values:
        return []

    maximum = max(positive_values)
    first_exponent = math.floor(math.log10(min(positive_values)))
    last_data_exponent = math.floor(math.log10(maximum))
    last_exponent = math.ceil(math.log10(maximum))
    ticks = []
    for exponent in range(first_exponent, last_exponent + 1):
        try:
            decade = 10.0**exponent
        except OverflowError:
            continue
        if not math.isfinite(decade) or decade <= 0:
            continue
        for multiplier in range(1, 10):
            tick = multiplier * decade
            if not math.isfinite(tick):
                continue
            within_final_decade = (
                exponent == last_data_exponent
                and (maximum != decade or multiplier == 1)
            )
            next_decade_boundary = (
                exponent > last_data_exponent and multiplier == 1
            )
            if (
                exponent < last_data_exponent
                or within_final_decade
                or next_decade_boundary
            ):
                ticks.append(tick)
    return ticks


def reset_datasets():
    st.session_state.datasets = [
        {
            "name": "Dataset 1",
            "points": [],
            "color": DATASET_COLORS[0],
        }
    ]
    st.session_state.active_dataset_index = 0
    for key in list(st.session_state.keys()):
        if key.startswith("dataset_name_"):
            del st.session_state[key]


def update_dataset_name(dataset_index):
    name_key = f"dataset_name_{dataset_index}"
    name = st.session_state[name_key].strip() or f"Dataset {dataset_index + 1}"
    st.session_state.datasets[dataset_index]["name"] = name
    st.session_state[name_key] = name


def update_axis_label(axis):
    key = f"{axis}_axis_label"
    st.session_state[key] = st.session_state[key].strip() or f"{axis}-label"


def dataset_color_header_style(color):
    red, green, blue = (
        int(color[index : index + 2], 16)
        for index in (1, 3, 5)
    )
    brightness = (red * 299 + green * 587 + blue * 114) / 1000
    text_color = "#000000" if brightness > 150 else "#ffffff"
    return [("background-color", color), ("color", text_color)]


def build_extracted_data_frame(
    datasets,
    x_axis_label="x-label",
    y_axis_label="y-label",
):
    if not datasets:
        return pd.DataFrame()

    column_headers = pd.MultiIndex.from_tuples(
        [
            (dataset["name"], label)
            for dataset in datasets
            for label in (x_axis_label, y_axis_label)
        ]
    )
    point_count = max(
        (len(dataset["points"]) for dataset in datasets),
        default=0,
    )
    rows = []
    for point_index in range(point_count):
        row = []
        for dataset in datasets:
            points = dataset["points"]
            if point_index < len(points):
                point = points[point_index]
                row.extend((point["x"], point["y"]))
            else:
                row.extend((None, None))
        rows.append(row)

    return pd.DataFrame(rows, columns=column_headers)


if st.session_state.get("graph_image") is None:
    st.caption("Upload a graph, calibrate the axes, then click each data point.")


CANVAS_HTML = """
<div id="canvas-wrap" style="width:100%; overflow:auto; background:transparent; border-radius:8px;">
  <canvas id="plot-canvas" style="display:block; cursor:crosshair;"></canvas>
</div>
<div id="hover-status" aria-live="polite">Hover over an axis reference point to preview snapping.</div>
<div id="zoom-status" aria-live="polite">Hold right-click and scroll to enter zoom mode.</div>
"""

CANVAS_CSS = """
#plot-canvas {
  margin-inline: auto;
  touch-action: none;
}
#hover-status {
  padding: 0.4rem 0;
  font-size: 0.9rem;
}
#zoom-status {
  padding: 0 0 0.4rem;
  font-size: 0.9rem;
}
"""

CANVAS_JS = """
export default function (component) {
  const { data, parentElement, setTriggerValue } = component
  const previousCleanup = parentElement.__plotCanvasCleanup
  if (previousCleanup) previousCleanup()

  const canvas = parentElement.querySelector("#plot-canvas")
  const wrap = parentElement.querySelector("#canvas-wrap")
  const status = parentElement.querySelector("#hover-status")
  const zoomStatus = parentElement.querySelector("#zoom-status")
  if (!canvas || !wrap || !status || !zoomStatus) return

  const img = new Image()
  let removeZoomListeners = () => {}
  const cleanup = () => {
    img.onload = null
    removeZoomListeners()
    if (parentElement.__plotCanvasCleanup === cleanup) {
      delete parentElement.__plotCanvasCleanup
    }
  }
  parentElement.__plotCanvasCleanup = cleanup

  img.onload = () => {
    const naturalWidth = data.imageWidth
    const naturalHeight = data.imageHeight
    let displayWidth = naturalWidth
    let displayHeight = naturalHeight

    canvas.width = naturalWidth
    canvas.height = naturalHeight
    canvas.style.maxWidth = "none"

    const ctx = canvas.getContext("2d")
    const minZoom = 0.5
    const maxZoom = 8
    let zoomScale = Number(canvas.dataset.zoomScale)
    if (!Number.isFinite(zoomScale) || zoomScale < minZoom || zoomScale > maxZoom) {
      zoomScale = 1
    }
    let zoomMode = canvas.dataset.zoomMode === "true"
    let rightButtonHeld = false
    let rightClickStartedInZoom = false
    let lastHoverPoint = null

    const applyZoomScale = () => {
      canvas.style.width = displayWidth * zoomScale + "px"
      canvas.style.height = displayHeight * zoomScale + "px"
      canvas.dataset.zoomScale = String(zoomScale)
    }

    const updateZoomStatus = () => {
      canvas.style.cursor = "crosshair"
      zoomStatus.textContent = zoomMode
        ? `Zoom mode on (${Math.round(zoomScale * 100)}%). Scroll to zoom; right-click to exit.`
        : "Hold right-click and scroll to enter zoom mode."
      canvas.dataset.zoomMode = String(zoomMode)
    }

    updateZoomStatus()

    const formatCoordinate = (value) => {
      const rounded = Math.round((value + Number.EPSILON) * 100) / 100
      return String(Object.is(rounded, -0) ? 0 : rounded)
    }

    const formatCoordinates = (coordinates) => {
      if (!coordinates) return null
      return `(${formatCoordinate(coordinates[0])}, ${formatCoordinate(coordinates[1])})`
    }

    const axisValueToScaleSpace = (value, axisScale) => {
      if (axisScale === "log") {
        return value > 0 ? Math.log10(value) : null
      }
      return value
    }

    const axisValueFromScaleSpace = (value, axisScale) =>
      axisScale === "log" ? 10 ** value : value

    const pixelToData = (px, py) => {
      const calibration = data.coordinateCalibration
      if (!calibration) return null

      if (calibration.kind === "bounds") {
        const {
          xMinPixel,
          xMaxPixel,
          yMinPixel,
          yMaxPixel,
          xScale,
          yScale
        } = calibration
        if (xMaxPixel === xMinPixel || yMaxPixel === yMinPixel) return null
        const xFraction = (px - xMinPixel) / (xMaxPixel - xMinPixel)
        const yFraction = (py - yMinPixel) / (yMaxPixel - yMinPixel)
        if (
          (xScale === "log" && (calibration.xMin <= 0 || calibration.xMax <= 0)) ||
          (yScale === "log" && (calibration.yMin <= 0 || calibration.yMax <= 0))
        ) return null
        const xLogRange = xScale === "log"
          ? Math.log10(calibration.xMax) - Math.log10(calibration.xMin)
          : null
        const yLogRange = yScale === "log"
          ? Math.log10(calibration.yMax) - Math.log10(calibration.yMin)
          : null
        if (xLogRange === 0 || yLogRange === 0) return null
        const x = xScale === "log"
          ? 10 ** (
            Math.log10(calibration.xMin) +
            xFraction * xLogRange
          )
          : calibration.xMin + xFraction * (calibration.xMax - calibration.xMin)
        const y = yScale === "log"
          ? 10 ** (
            Math.log10(calibration.yMin) +
            yFraction * yLogRange
          )
          : calibration.yMin + yFraction * (calibration.yMax - calibration.yMin)
        return [x, y]
      }

      if (calibration.kind === "skewed") {
        const {
          origin,
          xPoint,
          yPoint,
          xValue,
          yValue,
          xOriginValue = 0,
          yOriginValue = 0,
          xScale = "linear",
          yScale = "linear"
        } = calibration
        const vx = [xPoint.px - origin.px, xPoint.py - origin.py]
        const vy = [yPoint.px - origin.px, yPoint.py - origin.py]
        const determinant = vx[0] * vy[1] - vy[0] * vx[1]
        if (Math.abs(determinant) < 1e-9) return null
        const dx = px - origin.px
        const dy = py - origin.py
        const xFraction = (dx * vy[1] - dy * vy[0]) / determinant
        const yFraction = (vx[0] * dy - vx[1] * dx) / determinant
        const xOriginSpace = axisValueToScaleSpace(xOriginValue, xScale)
        const xReferenceSpace = axisValueToScaleSpace(xValue, xScale)
        const yOriginSpace = axisValueToScaleSpace(yOriginValue, yScale)
        const yReferenceSpace = axisValueToScaleSpace(yValue, yScale)
        if (
          xOriginSpace === null ||
          xReferenceSpace === null ||
          yOriginSpace === null ||
          yReferenceSpace === null ||
          xReferenceSpace === xOriginSpace ||
          yReferenceSpace === yOriginSpace
        ) return null
        return [
          axisValueFromScaleSpace(
            xOriginSpace + xFraction * (xReferenceSpace - xOriginSpace),
            xScale
          ),
          axisValueFromScaleSpace(
            yOriginSpace + yFraction * (yReferenceSpace - yOriginSpace),
            yScale
          )
        ]
      }

      return null
    }

    const dataToPixel = (x, y) => {
      const calibration = data.coordinateCalibration
      if (!calibration) return null

      if (calibration.kind === "bounds") {
        const xRange = calibration.xMax - calibration.xMin
        const yRange = calibration.yMax - calibration.yMin
        if (xRange === 0 || yRange === 0) return null
        if (
          (calibration.xScale === "log" &&
            (x <= 0 || calibration.xMin <= 0 || calibration.xMax <= 0)) ||
          (calibration.yScale === "log" &&
            (y <= 0 || calibration.yMin <= 0 || calibration.yMax <= 0))
        ) return null
        const xLogRange = calibration.xScale === "log"
          ? Math.log10(calibration.xMax) - Math.log10(calibration.xMin)
          : null
        const yLogRange = calibration.yScale === "log"
          ? Math.log10(calibration.yMax) - Math.log10(calibration.yMin)
          : null
        if (xLogRange === 0 || yLogRange === 0) return null
        const xFraction = calibration.xScale === "log"
          ? (Math.log10(x) - Math.log10(calibration.xMin)) / xLogRange
          : (x - calibration.xMin) / xRange
        const yFraction = calibration.yScale === "log"
          ? (Math.log10(y) - Math.log10(calibration.yMin)) / yLogRange
          : (y - calibration.yMin) / yRange
        return {
          px: calibration.xMinPixel +
            xFraction * (calibration.xMaxPixel - calibration.xMinPixel),
          py: calibration.yMinPixel +
            yFraction * (calibration.yMaxPixel - calibration.yMinPixel)
        }
      }

      if (calibration.kind === "skewed") {
        const {
          origin,
          xPoint,
          yPoint,
          xValue,
          yValue,
          xOriginValue = 0,
          yOriginValue = 0,
          xScale = "linear",
          yScale = "linear"
        } = calibration
        const xOriginSpace = axisValueToScaleSpace(xOriginValue, xScale)
        const xReferenceSpace = axisValueToScaleSpace(xValue, xScale)
        const xSpace = axisValueToScaleSpace(x, xScale)
        const yOriginSpace = axisValueToScaleSpace(yOriginValue, yScale)
        const yReferenceSpace = axisValueToScaleSpace(yValue, yScale)
        const ySpace = axisValueToScaleSpace(y, yScale)
        if (
          xOriginSpace === null ||
          xReferenceSpace === null ||
          xSpace === null ||
          yOriginSpace === null ||
          yReferenceSpace === null ||
          ySpace === null ||
          xReferenceSpace === xOriginSpace ||
          yReferenceSpace === yOriginSpace
        ) return null
        const xFraction =
          (xSpace - xOriginSpace) / (xReferenceSpace - xOriginSpace)
        const yFraction =
          (ySpace - yOriginSpace) / (yReferenceSpace - yOriginSpace)
        return {
          px: origin.px +
            xFraction * (xPoint.px - origin.px) +
            yFraction * (yPoint.px - origin.px),
          py: origin.py +
            xFraction * (xPoint.py - origin.py) +
            yFraction * (yPoint.py - origin.py)
        }
      }

      return null
    }

    const snapCoordinateToGrid = (value, isLogarithmic) => {
      const tolerancePercent = Number(data.pointSnapTolerance)
      if (
        !Number.isFinite(value) ||
        !Number.isFinite(tolerancePercent)
      ) {
        return value
      }

      if (isLogarithmic) {
        if (value <= 0) return value
        const logValue = Math.log10(value)
        const nearestExponent = Math.floor(logValue + 0.5)
        const snappedValue = 10 ** nearestExponent
        const tolerance = tolerancePercent / 100
        const epsilon =
          Number.EPSILON * Math.max(1, Math.abs(logValue)) * 4
        return snappedValue > 0 &&
          Math.abs(logValue - nearestExponent) <= tolerance + epsilon
          ? snappedValue
          : value
      }

      const interval = Number(data.pointSnapInterval)
      if (!Number.isFinite(interval) || interval <= 0) return value
      const scaledValue = value / interval
      const roundingEpsilon =
        Number.EPSILON * Math.max(1, Math.abs(scaledValue)) * 4
      const nearestStep =
        Math.sign(scaledValue) *
        Math.floor(Math.abs(scaledValue) + 0.5 + roundingEpsilon)
      const decimalPlaces = (String(interval).split(".")[1] || "").length
      const snappedValue = Number((nearestStep * interval).toFixed(decimalPlaces))
      const tolerance = interval * tolerancePercent / 100
      const distanceEpsilon =
        Number.EPSILON * Math.max(1, Math.abs(value), Math.abs(snappedValue)) * 4
      return Math.abs(value - snappedValue) <= tolerance + distanceEpsilon
        ? snappedValue
        : value
    }

    const snapPreviewPoint = (point) => {
      const coordinates = pixelToData(point.px, point.py)
      if (!coordinates) return { ...point, coordinates: null }

      const snappedCoordinates = [
        snapCoordinateToGrid(coordinates[0], data.xScale === "log"),
        snapCoordinateToGrid(coordinates[1], data.yScale === "log")
      ]
      if (
        snappedCoordinates[0] === coordinates[0] &&
        snappedCoordinates[1] === coordinates[1]
      ) {
        return { ...point, coordinates }
      }

      const snappedPixel = dataToPixel(
        snappedCoordinates[0],
        snappedCoordinates[1]
      )
      if (!snappedPixel) return { ...point, coordinates }

      return { ...snappedPixel, coordinates: snappedCoordinates }
    }

    const chooseGridStep = (range) => {
      if (!Number.isFinite(range) || range <= 0) return null
      const roughStep = range / 10
      const magnitude = 10 ** Math.floor(Math.log10(roughStep))
      const normalized = roughStep / magnitude
      const factor = normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10
      return factor * magnitude
    }

    const logGridValues = (min, max) => {
      if (min <= 0 || max <= 0) return []
      const firstExponent = Math.floor(Math.log10(min))
      const lastExponent = Math.ceil(Math.log10(max))
      const multipliers = [1, 2, 3, 4, 5, 6, 7, 8, 9]
      const values = []
      for (let exponent = firstExponent; exponent <= lastExponent; exponent += 1) {
        const decade = 10 ** exponent
        for (const multiplier of multipliers) {
          const value = multiplier * decade
          if (value >= min && value <= max) values.push(value)
        }
      }
      return values
    }

    const drawCoordinateOverlay = () => {
      const calibration = data.coordinateCalibration
      if (!calibration || (!data.showGrid && !data.showAxes)) return

      const corners = [
        pixelToData(0, 0),
        pixelToData(naturalWidth, 0),
        pixelToData(0, naturalHeight),
        pixelToData(naturalWidth, naturalHeight)
      ]
      if (corners.some((point) => !point || !point.every(Number.isFinite))) return

      const xValues = corners.map((point) => point[0])
      const yValues = corners.map((point) => point[1])
      const minX = Math.min(...xValues)
      const maxX = Math.max(...xValues)
      const minY = Math.min(...yValues)
      const maxY = Math.max(...yValues)
      const gridDensity = Math.max(1, zoomScale)
      const xStep = data.xScale === "log"
        ? null
        : chooseGridStep((maxX - minX) / gridDensity)
      const yStep = data.yScale === "log"
        ? null
        : chooseGridStep((maxY - minY) / gridDensity)
      if (
        data.showGrid &&
        ((data.xScale === "log" ? minX <= 0 : !xStep) ||
          (data.yScale === "log" ? minY <= 0 : !yStep))
      ) return

      const drawDataLine = (x1, y1, x2, y2) => {
        const start = dataToPixel(x1, y1)
        const end = dataToPixel(x2, y2)
        if (!start || !end) return
        ctx.beginPath()
        ctx.moveTo(start.px, start.py)
        ctx.lineTo(end.px, end.py)
        ctx.stroke()
      }

      ctx.save()
      ctx.beginPath()
      ctx.rect(0, 0, naturalWidth, naturalHeight)
      ctx.clip()

      if (data.showGrid) {
        ctx.strokeStyle = "rgba(15, 23, 42, 0.24)"
        ctx.lineWidth = 1

        if (data.xScale === "log") {
          for (const x of logGridValues(minX, maxX)) {
            drawDataLine(x, minY, x, maxY)
          }
        } else {
          const firstXIndex = Math.ceil(minX / xStep)
          const lastXIndex = Math.floor(maxX / xStep)
          for (let index = firstXIndex; index <= lastXIndex; index += 1) {
            const x = index * xStep
            if (data.showAxes && Math.abs(x) < xStep * 1e-9) continue
            drawDataLine(x, minY, x, maxY)
          }
        }

        if (data.yScale === "log") {
          for (const y of logGridValues(minY, maxY)) {
            drawDataLine(minX, y, maxX, y)
          }
        } else {
          const firstYIndex = Math.ceil(minY / yStep)
          const lastYIndex = Math.floor(maxY / yStep)
          for (let index = firstYIndex; index <= lastYIndex; index += 1) {
            const y = index * yStep
            if (data.showAxes && Math.abs(y) < yStep * 1e-9) continue
            drawDataLine(minX, y, maxX, y)
          }
        }
      }

      if (data.showAxes) {
        ctx.strokeStyle = "rgba(15, 23, 42, 0.9)"
        ctx.lineWidth = 2.5
        const xAxisValue = data.xScale === "log"
          ? calibration.kind === "skewed"
            ? calibration.xOriginValue
            : calibration.xMin
          : 0
        const yAxisValue = data.yScale === "log"
          ? calibration.kind === "skewed"
            ? calibration.yOriginValue
            : calibration.yMin
          : 0
        if (yAxisValue >= minY && yAxisValue <= maxY) {
          drawDataLine(minX, yAxisValue, maxX, yAxisValue)
        }
        if (xAxisValue >= minX && xAxisValue <= maxX) {
          drawDataLine(xAxisValue, minY, xAxisValue, maxY)
        }
      }

      ctx.restore()
    }

    const drawMarker = (px, py, color, label, coordinates = null) => {
      ctx.beginPath()
      ctx.arc(px, py, 8, 0, Math.PI * 2)
      ctx.fillStyle = color
      ctx.fill()
      ctx.lineWidth = 3
      ctx.strokeStyle = "#ffffff"
      ctx.stroke()
      ctx.font = "bold 18px sans-serif"
      ctx.lineWidth = 5
      ctx.strokeStyle = "#ffffff"
      ctx.fillStyle = color
      const drawText = (text, y) => {
        ctx.strokeText(text, px + 11, y)
        ctx.fillText(text, px + 11, y)
      }
      drawText(label, py - 11)
      const coordinateLabel = data.showCoordinates
        ? formatCoordinates(coordinates)
        : null
      if (coordinateLabel) drawText(coordinateLabel, py + 16)
    }

    const drawGuide = (start, end, color) => {
      ctx.save()
      ctx.beginPath()
      ctx.setLineDash([5, 6])
      ctx.lineWidth = 3
      ctx.strokeStyle = color
      ctx.moveTo(start.px, start.py)
      ctx.lineTo(end.px, end.py)
      ctx.stroke()
      ctx.restore()
    }

    const drawDottedGuide = (start, end, color) => {
      ctx.save()
      ctx.beginPath()
      ctx.setLineDash([2, 5])
      ctx.lineWidth = 2
      ctx.strokeStyle = color
      ctx.moveTo(start.px, start.py)
      ctx.lineTo(end.px, end.py)
      ctx.stroke()
      ctx.restore()
    }

    const draw = (hoverPoint) => {
      ctx.clearRect(0, 0, naturalWidth, naturalHeight)
      ctx.drawImage(img, 0, 0, naturalWidth, naturalHeight)
      drawCoordinateOverlay()

      for (const point of data.points || []) {
        drawMarker(
          point.px,
          point.py,
          point.color,
          String(point.index),
          [point.x, point.y]
        )
      }

      for (const marker of data.markers || []) {
        drawMarker(
          marker.px,
          marker.py,
          marker.color,
          marker.label,
          marker.coordinates
        )
      }

      if (
        !hoverPoint ||
        (!data.referenceMode && !data.showDataPreview)
      ) return

      const previewCoordinates = pixelToData(hoverPoint.px, hoverPoint.py)

      const origin = data.origin
      if (!data.referenceMode) {
        const snappedPreview = snapPreviewPoint(hoverPoint)
        const nextPointIndex = data.previewPointIndex
        drawMarker(
          snappedPreview.px,
          snappedPreview.py,
          data.previewColor,
          String(nextPointIndex),
          snappedPreview.coordinates
        )
        if (data.showCoordinates && snappedPreview.coordinates) {
          status.textContent = `Point ${nextPointIndex}: ${formatCoordinates(snappedPreview.coordinates)}`
        }
        return
      }

      const referenceLabel = data.referenceMode === "x_reference" ? "X ref" : "Y ref"
      if (!origin) {
        drawMarker(
          hoverPoint.px,
          hoverPoint.py,
          "#0891b2",
          referenceLabel,
          previewCoordinates
        )
        status.textContent = "Set the origin first to enable axis snapping."
        return
      }

      let previewPoint = hoverPoint
      let willSnap = false
      let willMatchAxisDistance = false
      const tolerance = data.snapTolerance || 0

      if (
        data.referenceMode === "x_reference" &&
        Math.abs(hoverPoint.py - origin.py) <= tolerance
      ) {
        previewPoint = { px: hoverPoint.px, py: origin.py }
        willSnap = true
      } else if (
        data.referenceMode === "y_reference" &&
        Math.abs(hoverPoint.px - origin.px) <= tolerance
      ) {
        previewPoint = { px: origin.px, py: hoverPoint.py }
        willSnap = true
      }

      const referencePoints = data.referencePoints || {}
      if (willSnap && data.referenceMode === "y_reference" && referencePoints.x) {
        const xDistance = Math.abs(referencePoints.x.px - origin.px)
        const direction = Math.sign(hoverPoint.py - origin.py)
        const targetY = origin.py + direction * xDistance
        if (
          direction !== 0 &&
          Math.abs(hoverPoint.py - targetY) <= tolerance
        ) {
          previewPoint = { px: origin.px, py: targetY }
          willMatchAxisDistance = true
        }
      } else if (
        willSnap &&
        data.referenceMode === "x_reference" &&
        referencePoints.y
      ) {
        const yDistance = Math.abs(referencePoints.y.py - origin.py)
        const direction = Math.sign(hoverPoint.px - origin.px)
        const targetX = origin.px + direction * yDistance
        if (
          direction !== 0 &&
          Math.abs(hoverPoint.px - targetX) <= tolerance
        ) {
          previewPoint = { px: targetX, py: origin.py }
          willMatchAxisDistance = true
        }
      }

      if (willSnap) {
        drawGuide(origin, previewPoint, "#16a34a")
        if (willMatchAxisDistance && data.referenceValues) {
          const otherReference = data.referenceMode === "y_reference"
            ? referencePoints.x
            : referencePoints.y
          const intersection = {
            px: otherReference.px + previewPoint.px - origin.px,
            py: otherReference.py + previewPoint.py - origin.py
          }
          drawDottedGuide(otherReference, intersection, "#7c3aed")
          drawDottedGuide(previewPoint, intersection, "#7c3aed")
          drawMarker(
            intersection.px,
            intersection.py,
            "#7c3aed",
            "Intersection",
            [data.referenceValues.x, data.referenceValues.y]
          )
        }
        drawMarker(
          previewPoint.px,
          previewPoint.py,
          "#16a34a",
          referenceLabel,
          pixelToData(previewPoint.px, previewPoint.py)
        )
        if (willMatchAxisDistance) {
          status.textContent = "Will snap to match the reference point's pixel distance from the origin."
        } else {
          const axis = data.referenceMode === "x_reference" ? "horizontal" : "vertical"
          status.textContent = `Will snap to the origin's ${axis} alignment.`
        }
      } else {
        drawMarker(
          previewPoint.px,
          previewPoint.py,
          "#0891b2",
          referenceLabel,
          previewCoordinates
        )
        status.textContent = `Outside the ${tolerance.toFixed(1)} px snap range; the point will stay where you click.`
      }
    }

    const fitCanvasToViewport = () => {
      const availableWidth = Math.max(1, Math.floor(wrap.clientWidth - 2))
      const wrapTop = Math.max(0, wrap.getBoundingClientRect().top)
      const statusHeight =
        status.getBoundingClientRect().height +
        zoomStatus.getBoundingClientRect().height
      const availableHeight = Math.max(
        1,
        Math.floor(window.innerHeight - wrapTop - statusHeight - 16)
      )
      wrap.style.height = availableHeight + "px"
      const scale = Math.min(
        1,
        availableWidth / naturalWidth,
        availableHeight / naturalHeight
      )
      displayWidth = Math.max(1, Math.floor(naturalWidth * scale))
      displayHeight = Math.max(1, Math.floor(naturalHeight * scale))
      applyZoomScale()
      draw(lastHoverPoint)
    }

    const handleWheel = (event) => {
      const wheelDelta = event.deltaY || event.deltaX
      if (wheelDelta === 0 || (!zoomMode && !rightButtonHeld)) return

      event.preventDefault()
      if (!zoomMode) {
        zoomMode = true
        updateZoomStatus()
      }

      const previousZoom = zoomScale
      const nextZoom = Math.min(
        maxZoom,
        Math.max(minZoom, previousZoom * Math.exp(-wheelDelta * 0.002))
      )
      if (nextZoom === previousZoom) return

      const canvasRect = canvas.getBoundingClientRect()
      const wrapRect = wrap.getBoundingClientRect()
      const pointX = (event.clientX - canvasRect.left) / canvasRect.width
      const pointY = (event.clientY - canvasRect.top) / canvasRect.height
      const canvasLeft = wrap.scrollLeft + canvasRect.left - wrapRect.left
      const canvasTop = wrap.scrollTop + canvasRect.top - wrapRect.top
      const anchorX = canvasLeft + pointX * displayWidth * zoomScale
      const anchorY = canvasTop + pointY * displayHeight * zoomScale
      const cursorX = event.clientX - wrapRect.left
      const cursorY = event.clientY - wrapRect.top

      zoomScale = nextZoom
      applyZoomScale()
      wrap.scrollLeft = anchorX + pointX * displayWidth * (nextZoom - previousZoom) - cursorX
      wrap.scrollTop = anchorY + pointY * displayHeight * (nextZoom - previousZoom) - cursorY
      updateZoomStatus()
      draw(lastHoverPoint)
    }

    const handleRightMouseDown = (event) => {
      if (event.button !== 2) return
      rightButtonHeld = true
      rightClickStartedInZoom = zoomMode
    }

    const handleRightMouseUp = (event) => {
      if (event.button !== 2) return
      rightButtonHeld = false
      if (rightClickStartedInZoom && zoomMode) {
        zoomMode = false
        zoomScale = 1
        applyZoomScale()
        wrap.scrollLeft = 0
        wrap.scrollTop = 0
        updateZoomStatus()
        draw(lastHoverPoint)
      }
      rightClickStartedInZoom = false
    }

    const handleContextMenu = (event) => {
      event.preventDefault()
    }

    wrap.addEventListener("wheel", handleWheel, { passive: false })
    wrap.addEventListener("mousedown", handleRightMouseDown)
    wrap.addEventListener("contextmenu", handleContextMenu)
    window.addEventListener("mouseup", handleRightMouseUp)
    removeZoomListeners = () => {
      wrap.removeEventListener("wheel", handleWheel)
      wrap.removeEventListener("mousedown", handleRightMouseDown)
      wrap.removeEventListener("contextmenu", handleContextMenu)
      window.removeEventListener("mouseup", handleRightMouseUp)
      window.removeEventListener("resize", fitCanvasToViewport)
      window.removeEventListener("scroll", fitCanvasToViewport)
    }

    status.textContent = data.previewPrompt || "Hover over an axis reference point to preview snapping."

    canvas.onclick = (event) => {
      const rect = canvas.getBoundingClientRect()
      const px = (event.clientX - rect.left) * naturalWidth / rect.width
      const py = (event.clientY - rect.top) * naturalHeight / rect.height
      setTriggerValue("click", {
        px: Math.round(px * 100) / 100,
        py: Math.round(py * 100) / 100
      })
    }

    canvas.onpointermove = (event) => {
      const rect = canvas.getBoundingClientRect()
      const px = (event.clientX - rect.left) * naturalWidth / rect.width
      const py = (event.clientY - rect.top) * naturalHeight / rect.height
      lastHoverPoint = { px, py }
      draw(lastHoverPoint)
    }

    canvas.onpointerleave = () => {
      lastHoverPoint = null
      draw(null)
      status.textContent = data.previewPrompt || "Hover over an axis reference point to preview snapping."
    }

    window.addEventListener("resize", fitCanvasToViewport)
    window.addEventListener("scroll", fitCanvasToViewport, { passive: true })
    requestAnimationFrame(() =>
      requestAnimationFrame(fitCanvasToViewport)
    )
  }
  img.src = data.image
  return cleanup
}
"""


plot_canvas = st.components.v2.component(
    "plot_digitizer_canvas",
    html=CANVAS_HTML,
    css=CANVAS_CSS,
    js=CANVAS_JS,
)


def pixel_to_data(
    px,
    py,
    calibration,
    x_min,
    x_max,
    y_min,
    y_max,
    x_axis_scale="Linear",
    y_axis_scale="Linear",
):
    x1 = calibration.get("x_min")
    x2 = calibration.get("x_max")
    y1 = calibration.get("y_min")
    y2 = calibration.get("y_max")

    if not all(value is not None for value in (x1, x2, y1, y2)):
        return None

    x1_px, _ = x1
    x2_px, _ = x2
    _, y1_py = y1
    _, y2_py = y2

    if x2_px == x1_px or y2_py == y1_py:
        return None

    x_fraction = (px - x1_px) / (x2_px - x1_px)
    y_fraction = (py - y1_py) / (y2_py - y1_py)
    if x_axis_scale == "Logarithmic":
        if x_min <= 0 or x_max <= 0:
            return None
        x_log_min = math.log10(x_min)
        x_log_range = math.log10(x_max) - x_log_min
        if x_log_range == 0:
            return None
        x = 10 ** (
            x_log_min + x_fraction * x_log_range
        )
    else:
        x = x_min + x_fraction * (x_max - x_min)
    if y_axis_scale == "Logarithmic":
        if y_min <= 0 or y_max <= 0:
            return None
        y_log_min = math.log10(y_min)
        y_log_range = math.log10(y_max) - y_log_min
        if y_log_range == 0:
            return None
        y = 10 ** (
            y_log_min + y_fraction * y_log_range
        )
    else:
        y = y_min + y_fraction * (y_max - y_min)
    return x, y


def data_to_pixel(
    x,
    y,
    calibration,
    x_min,
    x_max,
    y_min,
    y_max,
    x_axis_scale="Linear",
    y_axis_scale="Linear",
):
    x1 = calibration.get("x_min")
    x2 = calibration.get("x_max")
    y1 = calibration.get("y_min")
    y2 = calibration.get("y_max")

    if not all(value is not None for value in (x1, x2, y1, y2)):
        return None
    if x_max == x_min or y_max == y_min:
        return None

    x1_px, _ = x1
    x2_px, _ = x2
    _, y1_py = y1
    _, y2_py = y2
    if x_axis_scale == "Logarithmic":
        if min(x, x_min, x_max) <= 0:
            return None
        x_log_min = math.log10(x_min)
        x_log_range = math.log10(x_max) - x_log_min
        if x_log_range == 0:
            return None
        x_fraction = (math.log10(x) - x_log_min) / x_log_range
    else:
        x_fraction = (x - x_min) / (x_max - x_min)
    if y_axis_scale == "Logarithmic":
        if min(y, y_min, y_max) <= 0:
            return None
        y_log_min = math.log10(y_min)
        y_log_range = math.log10(y_max) - y_log_min
        if y_log_range == 0:
            return None
        y_fraction = (math.log10(y) - y_log_min) / y_log_range
    else:
        y_fraction = (y - y_min) / (y_max - y_min)
    px = x1_px + x_fraction * (x2_px - x1_px)
    py = y1_py + y_fraction * (y2_py - y1_py)
    return px, py


def pixel_to_data_skewed(
    px,
    py,
    calibration,
    x_reference,
    y_reference,
    x_origin_value=0.0,
    y_origin_value=0.0,
    x_axis_scale="Linear",
    y_axis_scale="Linear",
):
    origin = calibration.get("origin")
    x_point = calibration.get("x_reference")
    y_point = calibration.get("y_reference")
    if origin is None or x_point is None or y_point is None:
        return None

    vx = (x_point[0] - origin[0], x_point[1] - origin[1])
    vy = (y_point[0] - origin[0], y_point[1] - origin[1])
    determinant = vx[0] * vy[1] - vy[0] * vx[1]
    if abs(determinant) < 1e-9 or x_reference == 0 or y_reference == 0:
        return None

    dx = px - origin[0]
    dy = py - origin[1]
    x_fraction = (dx * vy[1] - dy * vy[0]) / determinant
    y_fraction = (vx[0] * dy - vx[1] * dx) / determinant
    x_origin_space = axis_value_to_scale_space(x_origin_value, x_axis_scale)
    x_reference_space = axis_value_to_scale_space(x_reference, x_axis_scale)
    y_origin_space = axis_value_to_scale_space(y_origin_value, y_axis_scale)
    y_reference_space = axis_value_to_scale_space(y_reference, y_axis_scale)
    if None in (
        x_origin_space,
        x_reference_space,
        y_origin_space,
        y_reference_space,
    ):
        return None
    if x_reference_space == x_origin_space or y_reference_space == y_origin_space:
        return None
    x = axis_value_from_scale_space(
        x_origin_space + x_fraction * (x_reference_space - x_origin_space),
        x_axis_scale,
    )
    y = axis_value_from_scale_space(
        y_origin_space + y_fraction * (y_reference_space - y_origin_space),
        y_axis_scale,
    )
    return x, y


def data_to_pixel_skewed(
    x,
    y,
    calibration,
    x_reference,
    y_reference,
    x_origin_value=0.0,
    y_origin_value=0.0,
    x_axis_scale="Linear",
    y_axis_scale="Linear",
):
    origin = calibration.get("origin")
    x_point = calibration.get("x_reference")
    y_point = calibration.get("y_reference")
    if (
        origin is None
        or x_point is None
        or y_point is None
    ):
        return None

    x_origin_space = axis_value_to_scale_space(x_origin_value, x_axis_scale)
    x_reference_space = axis_value_to_scale_space(x_reference, x_axis_scale)
    x_space = axis_value_to_scale_space(x, x_axis_scale)
    y_origin_space = axis_value_to_scale_space(y_origin_value, y_axis_scale)
    y_reference_space = axis_value_to_scale_space(y_reference, y_axis_scale)
    y_space = axis_value_to_scale_space(y, y_axis_scale)
    if None in (
        x_origin_space,
        x_reference_space,
        x_space,
        y_origin_space,
        y_reference_space,
        y_space,
    ):
        return None
    if x_reference_space == x_origin_space or y_reference_space == y_origin_space:
        return None

    x_fraction = (x_space - x_origin_space) / (
        x_reference_space - x_origin_space
    )
    y_fraction = (y_space - y_origin_space) / (
        y_reference_space - y_origin_space
    )
    return (
        origin[0]
        + x_fraction * (x_point[0] - origin[0])
        + y_fraction * (y_point[0] - origin[0]),
        origin[1]
        + x_fraction * (x_point[1] - origin[1])
        + y_fraction * (y_point[1] - origin[1]),
    )


def snap_axis_reference_points(calibration, tolerance):
    snapped = calibration.copy()
    origin = snapped.get("origin")
    if origin is None:
        return snapped

    x_reference = snapped.get("x_reference")
    if x_reference is not None and abs(x_reference[1] - origin[1]) <= tolerance:
        snapped["x_reference"] = (x_reference[0], origin[1])

    y_reference = snapped.get("y_reference")
    if y_reference is not None and abs(y_reference[0] - origin[0]) <= tolerance:
        snapped["y_reference"] = (origin[0], y_reference[1])

    x_reference = snapped.get("x_reference")
    y_reference = snapped.get("y_reference")
    if x_reference is not None and y_reference is not None:
        x_offset = x_reference[0] - origin[0]
        y_offset = y_reference[1] - origin[1]

        if abs(y_reference[0] - origin[0]) <= tolerance and y_offset != 0:
            target_y = origin[1] + (1 if y_offset > 0 else -1) * abs(x_offset)
            if abs(y_reference[1] - target_y) <= tolerance:
                snapped["y_reference"] = (origin[0], target_y)

            y_reference = snapped.get("y_reference")
            y_offset = y_reference[1] - origin[1]
        if abs(x_reference[1] - origin[1]) <= tolerance and x_offset != 0:
            target_x = origin[0] + (1 if x_offset > 0 else -1) * abs(y_offset)
            if abs(x_reference[0] - target_x) <= tolerance:
                snapped["x_reference"] = (target_x, origin[1])

    return snapped


uploaded = st.session_state.get("graph_image")

if uploaded is not None:
    if st.session_state.image_name != uploaded.name:
        st.session_state.image_name = uploaded.name
        reset_datasets()
        st.session_state.calibration = {}
        st.session_state.calibration_confirmed = False
        st.session_state.confirmed_axis_values = None

    image = Image.open(uploaded)
    image = ImageOps.exif_transpose(image).convert("RGB")

    max_width = 1600
    if image.width > max_width:
        image = image.resize(
            (max_width, round(image.height * max_width / image.width)),
            Image.Resampling.LANCZOS,
        )

    image_buffer = io.BytesIO()
    image.save(image_buffer, format="PNG")
    image_base64 = base64.b64encode(image_buffer.getvalue()).decode("ascii")
    image_data_url = f"data:image/png;base64,{image_base64}"

    sidebar = st.sidebar
    if not st.session_state.calibration_confirmed:
        sidebar.header("Calibration method")
        calibration_method = sidebar.segmented_control(
            "Choose how to calibrate",
            options=["Four axis bounds", "Origin + axis points"],
            default="Four axis bounds",
            key="calibration_method",
        )
        if calibration_method != st.session_state.previous_calibration_method:
            st.session_state.calibration = {}
            clear_dataset_points()
            st.session_state.calibration_confirmed = False
            st.session_state.confirmed_axis_values = None
            st.session_state.previous_calibration_method = calibration_method
    else:
        calibration_method = st.session_state.previous_calibration_method

    is_bounds_calibration = calibration_method == "Four axis bounds"
    sidebar.subheader("Axis scales")
    x_axis_scale = sidebar.segmented_control(
        "X-axis scale",
        options=["Linear", "Logarithmic"],
        default="Linear",
        key="x_axis_scale",
    )
    y_axis_scale = sidebar.segmented_control(
        "Y-axis scale",
        options=["Linear", "Logarithmic"],
        default="Linear",
        key="y_axis_scale",
    )
    effective_x_axis_scale = x_axis_scale
    effective_y_axis_scale = y_axis_scale
    if is_bounds_calibration:
        sidebar.caption(
            "Logarithmic axes require positive minimum and maximum values."
        )
    else:
        sidebar.caption(
            "On a logarithmic axis, the marked intersection is a positive anchor and "
            "its reference value must be larger. Linear axes remain anchored at zero."
        )

    required_calibration_points = (
        ("x_min", "x_max", "y_min", "y_max")
        if is_bounds_calibration
        else ("origin", "x_reference", "y_reference")
    )

    if not st.session_state.calibration_confirmed:
        sidebar.subheader("Calibrate axes")
        if is_bounds_calibration:
            calibration_mode = sidebar.segmented_control(
                "Select one axis point",
                options=[
                    "X minimum",
                    "X maximum",
                    "Y minimum",
                    "Y maximum",
                ],
                default="X minimum",
                key="calibration_mode_bounds",
            )
        else:
            if (
                st.session_state.get("calibration_mode_skewed")
                == "Origin (0, 0)"
            ):
                st.session_state.calibration_mode_skewed = (
                    "Origin / axes intersection"
                )
            calibration_mode = sidebar.segmented_control(
                "Select one reference point",
                options=[
                    "Origin / axes intersection",
                    "X-axis point",
                    "Y-axis point",
                ],
                default="Origin / axes intersection",
                key="calibration_mode_skewed",
            )
    elif is_bounds_calibration:
        calibration_mode = st.session_state.get(
            "calibration_mode_bounds",
            "X minimum",
        )
    else:
        calibration_mode = st.session_state.get(
            "calibration_mode_skewed",
            "Origin / axes intersection",
        )

    calibration_complete = all(
        key in st.session_state.calibration
        for key in required_calibration_points
    )

    if st.session_state.calibration_confirmed:
        confirmed_axis_values = st.session_state.confirmed_axis_values
        if is_bounds_calibration:
            if len(confirmed_axis_values) == 5:
                confirmed_axis_values = (*confirmed_axis_values, "Linear", "Linear")
                st.session_state.confirmed_axis_values = confirmed_axis_values
            _, x_min, x_max, y_min, y_max, _, _ = confirmed_axis_values
            current_axis_values = (
                calibration_method,
                float(x_min),
                float(x_max),
                float(y_min),
                float(y_max),
                effective_x_axis_scale,
                effective_y_axis_scale,
            )
        else:
            if len(confirmed_axis_values) == 4:
                (
                    method,
                    x_reference,
                    y_reference,
                    snap_strength,
                ) = confirmed_axis_values
                confirmed_axis_values = (
                    method,
                    0.0,
                    0.0,
                    x_reference,
                    y_reference,
                    snap_strength,
                    "Linear",
                    "Linear",
                )
                st.session_state.confirmed_axis_values = confirmed_axis_values
            (
                _,
                x_origin_value,
                y_origin_value,
                x_reference,
                y_reference,
                snap_strength,
                _,
                _,
            ) = confirmed_axis_values
            current_axis_values = (
                calibration_method,
                float(x_origin_value),
                float(y_origin_value),
                float(x_reference),
                float(y_reference),
                float(snap_strength),
                effective_x_axis_scale,
                effective_y_axis_scale,
            )
    else:
        sidebar.header("Axis values")
        if is_bounds_calibration:
            x_min = sidebar.number_input(
                "X minimum",
                value=1.0 if effective_x_axis_scale == "Logarithmic" else 0.0,
                format=(
                    "%.6g"
                    if effective_x_axis_scale == "Logarithmic"
                    else "%.2f"
                ),
                key="x_min",
            )
            x_max = sidebar.number_input(
                "X maximum",
                value=10.0,
                format=(
                    "%.6g"
                    if effective_x_axis_scale == "Logarithmic"
                    else "%.2f"
                ),
                key="x_max",
            )
            y_min = sidebar.number_input(
                "Y minimum",
                value=1.0 if effective_y_axis_scale == "Logarithmic" else 0.0,
                format=(
                    "%.6g"
                    if effective_y_axis_scale == "Logarithmic"
                    else "%.2f"
                ),
                key="y_min",
            )
            y_max = sidebar.number_input(
                "Y maximum",
                value=10.0,
                format=(
                    "%.6g"
                    if effective_y_axis_scale == "Logarithmic"
                    else "%.2f"
                ),
                key="y_max",
            )
            current_axis_values = (
                calibration_method,
                float(x_min),
                float(x_max),
                float(y_min),
                float(y_max),
                effective_x_axis_scale,
                effective_y_axis_scale,
            )
        else:
            x_origin_value = (
                sidebar.number_input(
                    "X coordinate at marked origin",
                    value=1.0,
                    format="%.6g",
                    key="x_origin_value",
                    help="For a logarithmic X axis, this is the positive X value at the marked axes intersection.",
                )
                if effective_x_axis_scale == "Logarithmic"
                else 0.0
            )
            y_origin_value = (
                sidebar.number_input(
                    "Y coordinate at marked origin",
                    value=1.0,
                    format="%.6g",
                    key="y_origin_value",
                    help="For a logarithmic Y axis, this is the positive Y value at the marked axes intersection.",
                )
                if effective_y_axis_scale == "Logarithmic"
                else 0.0
            )
            x_reference = sidebar.number_input(
                "X value at selected X-axis point",
                value=5.0,
                format=(
                    "%.6g"
                    if effective_x_axis_scale == "Logarithmic"
                    else "%.2f"
                ),
                key="x_reference_value",
                help="Enter the X coordinate at the selected point on the X axis.",
            )
            y_reference = sidebar.number_input(
                "Y value at selected Y-axis point",
                value=5.0,
                format=(
                    "%.6g"
                    if effective_y_axis_scale == "Logarithmic"
                    else "%.2f"
                ),
                key="y_reference_value",
                help="Enter the Y coordinate at the selected point on the Y axis.",
            )
            snap_strength = sidebar.slider(
                "Axis snapping strength",
                min_value=0.0,
                max_value=10.0,
                value=2.0,
                step=0.5,
                format="%.1f%%",
                key="axis_snap_strength",
                help="Snaps an axis reference point when its offset from the origin is within this percentage of the image's shorter side. Set to 0% to disable snapping.",
            )
            current_axis_values = (
                calibration_method,
                float(x_origin_value),
                float(y_origin_value),
                float(x_reference),
                float(y_reference),
                float(snap_strength),
                effective_x_axis_scale,
                effective_y_axis_scale,
            )

    point_snap_interval = st.session_state.get("point_snap_interval", 0.1)
    point_snap_tolerance = st.session_state.get("point_snap_tolerance", 50)

    sidebar.subheader("Axis labels")
    sidebar.text_input(
        "X-axis label",
        key="x_axis_label",
        on_change=update_axis_label,
        args=("x",),
        help="Used in the extracted data and CSV.",
    )
    sidebar.text_input(
        "Y-axis label",
        key="y_axis_label",
        on_change=update_axis_label,
        args=("y",),
        help="Used in the extracted data and CSV.",
    )

    if calibration_method == "Origin + axis points":
        snap_tolerance = min(image.width, image.height) * snap_strength / 100
        if not st.session_state.calibration_confirmed:
            if (
                effective_x_axis_scale == "Logarithmic"
                or effective_y_axis_scale == "Logarithmic"
            ):
                sidebar.caption(
                    "The X reference shares the origin's Y coordinate; the Y reference "
                    "shares the origin's X coordinate."
                )
            else:
                sidebar.caption(
                    "The reference points must lie on their axes: X point is (X value, 0), "
                    "and Y point is (0, Y value)."
                )
            sidebar.caption(f"Current snap tolerance: {snap_tolerance:.1f} image pixels")

    if (
        st.session_state.calibration_confirmed
        and st.session_state.confirmed_axis_values != current_axis_values
    ):
        st.session_state.calibration_confirmed = False
        st.session_state.confirmed_axis_values = None
        clear_dataset_points()
        st.rerun()

    if not st.session_state.calibration_confirmed:
        sidebar.divider()
        if sidebar.button(
            "Confirm calibration",
            icon=":material/check_circle:",
            width="stretch",
            disabled=not calibration_complete,
            type="primary",
        ):
            if (
                is_bounds_calibration
                and effective_x_axis_scale == "Logarithmic"
                and (x_min <= 0 or x_max <= 0)
            ):
                st.sidebar.error(
                    "X-axis logarithmic bounds must both be greater than zero."
                )
            elif (
                is_bounds_calibration
                and effective_y_axis_scale == "Logarithmic"
                and (y_min <= 0 or y_max <= 0)
            ):
                st.sidebar.error(
                    "Y-axis logarithmic bounds must both be greater than zero."
                )
            elif is_bounds_calibration and x_max <= x_min:
                st.sidebar.error("X maximum must be greater than X minimum.")
            elif is_bounds_calibration and y_max <= y_min:
                st.sidebar.error("Y maximum must be greater than Y minimum.")
            elif (
                not is_bounds_calibration
                and effective_x_axis_scale == "Logarithmic"
                and x_origin_value <= 0
            ):
                st.sidebar.error(
                    "The marked origin's X value must be greater than zero for a logarithmic axis."
                )
            elif (
                not is_bounds_calibration
                and effective_y_axis_scale == "Logarithmic"
                and y_origin_value <= 0
            ):
                st.sidebar.error(
                    "The marked origin's Y value must be greater than zero for a logarithmic axis."
                )
            elif (
                not is_bounds_calibration
                and effective_x_axis_scale == "Logarithmic"
                and x_reference <= x_origin_value
            ):
                st.sidebar.error(
                    "The X-axis reference value must be greater than the marked origin."
                )
            elif (
                not is_bounds_calibration
                and effective_y_axis_scale == "Logarithmic"
                and y_reference <= y_origin_value
            ):
                st.sidebar.error(
                    "The Y-axis reference value must be greater than the marked origin."
                )
            elif (
                not is_bounds_calibration
                and effective_x_axis_scale == "Linear"
                and x_reference == 0
            ):
                st.sidebar.error("The selected X-axis point must have a non-zero X value.")
            elif (
                not is_bounds_calibration
                and effective_y_axis_scale == "Linear"
                and y_reference == 0
            ):
                st.sidebar.error("The selected Y-axis point must have a non-zero Y value.")
            else:
                if calibration_method == "Four axis bounds":
                    x_min_px = st.session_state.calibration["x_min"][0]
                    x_max_px = st.session_state.calibration["x_max"][0]
                    y_min_py = st.session_state.calibration["y_min"][1]
                    y_max_py = st.session_state.calibration["y_max"][1]
                    invalid_geometry = x_max_px == x_min_px or y_max_py == y_min_py
                    error_message = (
                        "X minimum and maximum must be on different pixels, and Y minimum and maximum must be on different pixels."
                    )
                else:
                    snapped_calibration = snap_axis_reference_points(
                        st.session_state.calibration,
                        snap_tolerance,
                    )
                    origin = snapped_calibration["origin"]
                    x_point = snapped_calibration["x_reference"]
                    y_point = snapped_calibration["y_reference"]
                    vx = (x_point[0] - origin[0], x_point[1] - origin[1])
                    vy = (y_point[0] - origin[0], y_point[1] - origin[1])
                    determinant = vx[0] * vy[1] - vy[0] * vx[1]
                    invalid_geometry = abs(determinant) < 1e-9
                    error_message = (
                        "The origin and axis points must not lie on the same line."
                    )

                if invalid_geometry:
                    st.sidebar.error(error_message)
                else:
                    st.session_state.calibration_confirmed = True
                    st.session_state.confirmed_axis_values = current_axis_values
                    st.sidebar.success("Calibration confirmed.")
                    st.rerun()
    else:
        sidebar.header("Plot points")
        sidebar.success("Calibration confirmed")
        sidebar.caption("Axis-selection buttons are now locked.")
        point_snap_interval = sidebar.select_slider(
            "Snap point coordinates to",
            options=[0.001, 0.01, 0.1, 1.0],
            value=0.1,
            format_func=lambda interval: f"{interval:g}",
            key="point_snap_interval",
            help="Linear axes snap to multiples of this interval. Logarithmic axes snap to powers of 10 instead.",
        )
        point_snap_tolerance = sidebar.slider(
            "Point snap tolerance",
            min_value=0,
            max_value=50,
            value=50,
            step=5,
            format="%d%%",
            key="point_snap_tolerance",
            help="For linear axes, this is a percentage of the selected interval; for logarithmic axes, it is a percentage of one decade in log space. At 50%, each axis snaps to its nearest grid value and the marker moves to that image position.",
        )

        for dataset_index, dataset in enumerate(st.session_state.datasets):
            is_active_dataset = (
                dataset_index == st.session_state.active_dataset_index
            )
            color_column, dataset_column = sidebar.columns(
                [1, 5],
                vertical_alignment="center",
            )
            dataset_color_key = f"dataset_color_{dataset_index}"
            st.session_state.setdefault(dataset_color_key, dataset["color"])
            dataset["color"] = color_column.color_picker(
                f"{dataset['name']} color",
                key=dataset_color_key,
                label_visibility="collapsed",
                help="Change this dataset's color on the graph.",
            )
            if dataset_column.button(
                dataset["name"],
                key=f"select_dataset_{dataset_index}",
                icon=(
                    ":material/check:"
                    if is_active_dataset
                    else ":material/show_chart:"
                ),
                width="stretch",
                type="primary" if is_active_dataset else "secondary",
                help=f"Add clicked graph points to {dataset['name']}.",
            ):
                st.session_state.active_dataset_index = dataset_index
                st.rerun()

        if sidebar.button(
            "Add dataset",
            key="add_dataset",
            icon=":material/add:",
            width="stretch",
            help="Create another data series and switch to it.",
        ):
            dataset_index = len(st.session_state.datasets)
            dataset_name = f"Dataset {dataset_index + 1}"
            dataset_color = DATASET_COLORS[
                dataset_index % len(DATASET_COLORS)
            ]
            st.session_state.datasets.append(
                {
                    "name": dataset_name,
                    "points": [],
                    "color": dataset_color,
                }
            )
            st.session_state.active_dataset_index = dataset_index
            st.session_state[f"dataset_name_{dataset_index}"] = dataset_name
            st.session_state[f"dataset_color_{dataset_index}"] = dataset_color
            st.rerun()

        active_dataset_index = st.session_state.active_dataset_index
        active_dataset = st.session_state.datasets[active_dataset_index]
        st.session_state.setdefault(
            f"dataset_name_{active_dataset_index}",
            active_dataset["name"],
        )
        sidebar.text_input(
            "Dataset name",
            key=f"dataset_name_{active_dataset_index}",
            on_change=update_dataset_name,
            args=(active_dataset_index,),
        )

        if sidebar.button("Undo last point", icon=":material/undo:", width="stretch"):
            if active_dataset["points"]:
                active_dataset["points"].pop()
                st.rerun()

        if sidebar.button(
            "Clear current dataset",
            icon=":material/delete_sweep:",
            width="stretch",
        ):
            active_dataset["points"] = []
            st.rerun()

    if sidebar.button("Reset calibration", icon=":material/restart_alt:", width="stretch"):
        st.session_state.calibration = {}
        st.session_state.calibration_confirmed = False
        clear_dataset_points()
        st.session_state.confirmed_axis_values = None
        st.rerun()

    show_right_panel = st.session_state.show_right_panel
    if show_right_panel:
        left, right = st.columns([3, 2], gap="medium")
    else:
        left = st.container()

    with left:
        if show_right_panel:
            st.caption("Upload a graph, calibrate the axes, then click each data point.")
        else:
            caption_column, panel_button_column = st.columns([5, 1])
            caption_column.caption(
                "Upload a graph, calibrate the axes, then click each data point."
            )
            if panel_button_column.button(
                "Show panel",
                key="toggle_right_panel",
                icon=":material/keyboard_double_arrow_left:",
                help="Show the calibration and extracted-data panel.",
                width="stretch",
            ):
                st.session_state.show_right_panel = True
                st.rerun()

        display_controls = st.columns(3, gap="small")
        display_controls[0].toggle(
            "Show coordinates",
            key="show_coordinates",
            help="Show graph coordinates beside selected axis points, plotted points, and the hover preview.",
        )
        display_controls[1].toggle(
            "Show X and Y axes",
            key="show_axes",
            help="Draw the calibrated X and Y axes over the uploaded graph.",
        )
        display_controls[2].toggle(
            "Show grid",
            key="show_grid",
            help="Draw a coordinate grid over the uploaded graph. Grid spacing adjusts to the calibrated scale and gets finer as you zoom in.",
        )

        if calibration_method == "Four axis bounds":
            marker_config = {
                "x_min": ("X min", "#2563eb"),
                "x_max": ("X max", "#7c3aed"),
                "y_min": ("Y min", "#059669"),
                "y_max": ("Y max", "#d97706"),
            }
        else:
            marker_config = {
                "origin": ("Origin", "#2563eb"),
                "x_reference": ("X ref", "#7c3aed"),
                "y_reference": ("Y ref", "#059669"),
            }
        if calibration_method == "Origin + axis points":
            calibration_for_display = snap_axis_reference_points(
                st.session_state.calibration,
                snap_tolerance,
            )
        else:
            calibration_for_display = st.session_state.calibration

        if not is_bounds_calibration:
            x_origin_data_value = (
                float(x_origin_value)
                if effective_x_axis_scale == "Logarithmic"
                else 0.0
            )
            y_origin_data_value = (
                float(y_origin_value)
                if effective_y_axis_scale == "Logarithmic"
                else 0.0
            )

        markers = []
        for key, (label, color) in marker_config.items():
            coordinate = calibration_for_display.get(key)
            if coordinate is not None:
                marker_coordinates = None
                if calibration_method == "Origin + axis points":
                    marker_coordinates = {
                        "origin": (
                            x_origin_data_value,
                            y_origin_data_value,
                        ),
                        "x_reference": (
                            float(x_reference),
                            y_origin_data_value,
                        ),
                        "y_reference": (
                            x_origin_data_value,
                            float(y_reference),
                        ),
                    }[key]
                elif all(
                    bound in st.session_state.calibration
                    for bound in ("x_min", "x_max", "y_min", "y_max")
                ):
                    marker_coordinates = pixel_to_data(
                        coordinate[0],
                        coordinate[1],
                        st.session_state.calibration,
                        float(x_min),
                        float(x_max),
                        float(y_min),
                        float(y_max),
                        effective_x_axis_scale,
                        effective_y_axis_scale,
                    )
                markers.append(
                    {
                        "px": coordinate[0],
                        "py": coordinate[1],
                        "label": label,
                        "color": color,
                        "coordinates": marker_coordinates,
                    }
                )

        hover_reference_mode = None
        if (
            not st.session_state.calibration_confirmed
            and calibration_method == "Origin + axis points"
        ):
            hover_reference_mode = {
                "X-axis point": "x_reference",
                "Y-axis point": "y_reference",
            }.get(calibration_mode)

        x_reference_point = calibration_for_display.get("x_reference")
        y_reference_point = calibration_for_display.get("y_reference")
        reference_points = {
            "x": (
                {"px": x_reference_point[0], "py": x_reference_point[1]}
                if x_reference_point is not None
                else None
            ),
            "y": (
                {"px": y_reference_point[0], "py": y_reference_point[1]}
                if y_reference_point is not None
                else None
            ),
        }

        coordinate_calibration = None
        if calibration_method == "Four axis bounds":
            bounds = st.session_state.calibration
            if all(key in bounds for key in ("x_min", "x_max", "y_min", "y_max")):
                coordinate_calibration = {
                    "kind": "bounds",
                    "xMinPixel": bounds["x_min"][0],
                    "xMaxPixel": bounds["x_max"][0],
                    "yMinPixel": bounds["y_min"][1],
                    "yMaxPixel": bounds["y_max"][1],
                    "xMin": float(x_min),
                    "xMax": float(x_max),
                    "yMin": float(y_min),
                    "yMax": float(y_max),
                    "xScale": (
                        "log" if effective_x_axis_scale == "Logarithmic" else "linear"
                    ),
                    "yScale": (
                        "log" if effective_y_axis_scale == "Logarithmic" else "linear"
                    ),
                }
        elif all(
            key in calibration_for_display
            for key in ("origin", "x_reference", "y_reference")
        ):
            origin_point = calibration_for_display["origin"]
            x_point = calibration_for_display["x_reference"]
            y_point = calibration_for_display["y_reference"]
            coordinate_calibration = {
                "kind": "skewed",
                "origin": {"px": origin_point[0], "py": origin_point[1]},
                "xPoint": {"px": x_point[0], "py": x_point[1]},
                "yPoint": {"px": y_point[0], "py": y_point[1]},
                "xOriginValue": x_origin_data_value,
                "yOriginValue": y_origin_data_value,
                "xValue": float(x_reference),
                "yValue": float(y_reference),
                "xScale": (
                    "log" if effective_x_axis_scale == "Logarithmic" else "linear"
                ),
                "yScale": (
                    "log" if effective_y_axis_scale == "Logarithmic" else "linear"
                ),
            }

        origin = st.session_state.calibration.get("origin")
        result = plot_canvas(
            key="plot_canvas",
            data={
                "image": image_data_url,
                "imageWidth": image.width,
                "imageHeight": image.height,
                "points": [
                    {
                        "px": point["px"],
                        "py": point["py"],
                        "index": index,
                        "x": point["x"],
                        "y": point["y"],
                        "color": dataset["color"],
                    }
                    for dataset_index, dataset in enumerate(st.session_state.datasets)
                    for index, point in enumerate(dataset["points"], start=1)
                ],
                "markers": markers,
                "showCoordinates": st.session_state.show_coordinates,
                "showAxes": st.session_state.show_axes,
                "showGrid": st.session_state.show_grid,
                "coordinateCalibration": coordinate_calibration,
                "xScale": (
                    "log" if effective_x_axis_scale == "Logarithmic" else "linear"
                ),
                "yScale": (
                    "log" if effective_y_axis_scale == "Logarithmic" else "linear"
                ),
                "showDataPreview": st.session_state.calibration_confirmed,
                "previewColor": st.session_state.datasets[
                    st.session_state.active_dataset_index
                ]["color"],
                "previewPointIndex": (
                    len(
                        st.session_state.datasets[
                            st.session_state.active_dataset_index
                        ]["points"]
                    )
                    + 1
                ),
                "pointSnapInterval": float(point_snap_interval),
                "pointSnapTolerance": float(point_snap_tolerance),
                "previewPrompt": (
                    "Hover over the graph to preview coordinates."
                    if st.session_state.calibration_confirmed
                    else "Hover over an axis reference point to preview snapping."
                ),
                "referenceValues": (
                    {"x": float(x_reference), "y": float(y_reference)}
                    if calibration_method == "Origin + axis points"
                    else None
                ),
                "referencePoints": reference_points,
                "referenceMode": hover_reference_mode,
                "origin": (
                    {"px": origin[0], "py": origin[1]}
                    if origin is not None
                    else None
                ),
                "snapTolerance": (
                    snap_tolerance
                    if calibration_method == "Origin + axis points"
                    else 0
                ),
            },
            on_click_change=lambda: None,
        )

        click = getattr(result, "click", None)
        if click is not None:
            px = float(click["px"])
            py = float(click["py"])
            if not st.session_state.calibration_confirmed:
                if calibration_method == "Four axis bounds":
                    mode_keys = {
                        "X minimum": "x_min",
                        "X maximum": "x_max",
                        "Y minimum": "y_min",
                        "Y maximum": "y_max",
                    }
                else:
                    mode_keys = {
                        "Origin / axes intersection": "origin",
                        "X-axis point": "x_reference",
                        "Y-axis point": "y_reference",
                    }
                if calibration_mode in mode_keys:
                    st.session_state.calibration[mode_keys[calibration_mode]] = (px, py)
                    st.session_state.confirmed_axis_values = None
                    st.rerun()
            else:
                if calibration_method == "Four axis bounds":
                    converted = pixel_to_data(
                        px,
                        py,
                        st.session_state.calibration,
                        float(x_min),
                        float(x_max),
                        float(y_min),
                        float(y_max),
                        effective_x_axis_scale,
                        effective_y_axis_scale,
                    )
                else:
                    converted = pixel_to_data_skewed(
                        px,
                        py,
                        calibration_for_display,
                        float(x_reference),
                        float(y_reference),
                        x_origin_data_value,
                        y_origin_data_value,
                        effective_x_axis_scale,
                        effective_y_axis_scale,
                    )
                if converted is None:
                    st.warning("The calibration is incomplete or invalid. Reset it and try again.")
                else:
                    x, y = converted
                    snapped_x = snap_axis_coordinate(
                        x,
                        point_snap_interval,
                        point_snap_tolerance,
                        effective_x_axis_scale,
                    )
                    snapped_y = snap_axis_coordinate(
                        y,
                        point_snap_interval,
                        point_snap_tolerance,
                        effective_y_axis_scale,
                    )
                    if snapped_x == x and snapped_y == y:
                        snapped_pixel = (px, py)
                    elif calibration_method == "Four axis bounds":
                        snapped_pixel = data_to_pixel(
                            snapped_x,
                            snapped_y,
                            st.session_state.calibration,
                            float(x_min),
                            float(x_max),
                            float(y_min),
                            float(y_max),
                            effective_x_axis_scale,
                            effective_y_axis_scale,
                        )
                    else:
                        snapped_pixel = data_to_pixel_skewed(
                            snapped_x,
                            snapped_y,
                            calibration_for_display,
                            float(x_reference),
                            float(y_reference),
                            x_origin_data_value,
                            y_origin_data_value,
                            effective_x_axis_scale,
                            effective_y_axis_scale,
                        )
                    if snapped_pixel is None:
                        st.warning("Could not map the snapped point with the current calibration.")
                    else:
                        px, py = snapped_pixel
                        x, y = snapped_x, snapped_y
                        st.session_state.datasets[
                            st.session_state.active_dataset_index
                        ]["points"].append({"px": px, "py": py, "x": x, "y": y})
                        st.rerun()

        st.file_uploader(
            "Graph image",
            type=["png", "jpg", "jpeg", "webp", "bmp"],
            key="graph_image",
        )

    if show_right_panel:
        with right, st.container(key="calibration_column"):
            panel_heading, panel_toggle = st.columns(
                [3, 2],
                vertical_alignment="center",
            )
            panel_heading.subheader("Calibration")
            if panel_toggle.button(
                "Hide panel",
                key="toggle_right_panel",
                icon=":material/keyboard_double_arrow_right:",
                help="Hide the calibration and extracted-data panel.",
                width="stretch",
            ):
                st.session_state.show_right_panel = False
                st.rerun()

            if calibration_method == "Four axis bounds":
                calibration_labels = [
                    ("X minimum", "x_min"),
                    ("X maximum", "x_max"),
                    ("Y minimum", "y_min"),
                    ("Y maximum", "y_max"),
                ]
            else:
                calibration_labels = [
                    (
                        f"Axes intersection ({x_origin_data_value:g}, "
                        f"{y_origin_data_value:g})",
                        "origin",
                    ),
                    (
                        f"X reference ({x_reference:g}, {y_origin_data_value:g})",
                        "x_reference",
                    ),
                    (
                        f"Y reference ({x_origin_data_value:g}, {y_reference:g})",
                        "y_reference",
                    ),
                ]
            for label, key in calibration_labels:
                coordinate = st.session_state.calibration.get(key)
                if coordinate is None:
                    st.text(f"{label}: not set")
                else:
                    st.text(f"{label}: ({coordinate[0]:.1f}, {coordinate[1]:.1f}) px")

            st.divider()
            st.subheader("Extracted data")
            if any(dataset["points"] for dataset in st.session_state.datasets):
                data_frame = pd.DataFrame(
                    [
                        {
                            "Dataset": dataset["name"],
                            "Color": dataset["color"],
                            "Point": index,
                            "X": point["x"],
                            "Y": point["y"],
                        }
                        for dataset in st.session_state.datasets
                        for index, point in enumerate(dataset["points"], start=1)
                    ]
                )
                x_axis_label = (
                    st.session_state.x_axis_label.strip() or "x-label"
                )
                y_axis_label = (
                    st.session_state.y_axis_label.strip() or "y-label"
                )
                extracted_data_frame = build_extracted_data_frame(
                    st.session_state.datasets,
                    x_axis_label,
                    y_axis_label,
                )
                styled_data_frame = extracted_data_frame.style.set_table_styles(
                    [
                        {
                            "selector": (
                                "th.col_heading.level0."
                                f"col{dataset_index * 2}"
                            ),
                            "props": dataset_color_header_style(dataset["color"]),
                        }
                        for dataset_index, dataset in enumerate(
                            st.session_state.datasets
                        )
                    ]
                )
                st.dataframe(
                    styled_data_frame,
                    hide_index=True,
                    alt="Extracted graph coordinates",
                )
                chart_colors = list(dict.fromkeys(data_frame["Color"]))
                log_axis_label_expression = (
                    "round(datum.value / "
                    "pow(10, floor(log10(datum.value)))) <= 3 "
                    "? format(datum.value, ',') : ''"
                )
                x_axis = {
                    "title": x_axis_label,
                    "grid": True,
                    "gridColor": "#e1e6ef",
                }
                y_axis = {
                    "title": y_axis_label,
                    "grid": True,
                    "gridColor": "#e1e6ef",
                }
                if effective_x_axis_scale == "Logarithmic":
                    x_axis.update(
                        {
                            "values": logarithmic_axis_tick_values(data_frame["X"]),
                            "labelExpr": log_axis_label_expression,
                        }
                    )
                if effective_y_axis_scale == "Logarithmic":
                    y_axis.update(
                        {
                            "values": logarithmic_axis_tick_values(data_frame["Y"]),
                            "labelExpr": log_axis_label_expression,
                        }
                    )
                st.vega_lite_chart(
                    data_frame,
                    {
                        "mark": {"type": "circle", "size": 80},
                        "encoding": {
                            "x": {
                                "field": "X",
                                "type": "quantitative",
                                "axis": x_axis,
                                "scale": {
                                    "type": (
                                        "log"
                                        if effective_x_axis_scale == "Logarithmic"
                                        else "linear"
                                    )
                                },
                            },
                            "y": {
                                "field": "Y",
                                "type": "quantitative",
                                "axis": y_axis,
                                "scale": {
                                    "type": (
                                        "log"
                                        if effective_y_axis_scale == "Logarithmic"
                                        else "linear"
                                    )
                                },
                            },
                            "color": {
                                "field": "Color",
                                "type": "nominal",
                                "scale": {
                                    "domain": chart_colors,
                                    "range": chart_colors,
                                },
                                "legend": None,
                            },
                            "tooltip": [
                                {"field": "Dataset", "type": "nominal"},
                                {"field": "Point", "type": "quantitative"},
                                {
                                    "field": "X",
                                    "type": "quantitative",
                                    "title": x_axis_label,
                                },
                                {
                                    "field": "Y",
                                    "type": "quantitative",
                                    "title": y_axis_label,
                                },
                            ],
                        },
                    },
                    alt="Scatter plot of extracted graph points",
                )
                st.download_button(
                    "Download CSV",
                    extracted_data_frame.to_csv(index=False).encode("utf-8"),
                    file_name="extracted_data.csv",
                    mime="text/csv",
                    icon=":material/download:",
                    width="stretch",
                )
            else:
                st.info("No data points yet.")
else:
    st.info("Upload a graph image to begin.")
    st.file_uploader(
        "Graph image",
        type=["png", "jpg", "jpeg", "webp", "bmp"],
        key="graph_image",
    )

st.html(
    """
    <style>
    html, body, #root {
      height: auto !important;
      min-height: 100% !important;
      overflow: visible !important;
    }
    [data-testid='stApp'],
    [data-testid='stAppViewContainer'] {
      position: relative !important;
      height: auto !important;
      min-height: 100vh !important;
      overflow: visible !important;
    }
    [data-testid='stAppViewContainer'] > div:nth-of-type(1) {
      height: auto !important;
      min-height: 100vh !important;
    }
    [data-testid='stHeader'] {
      position: relative !important;
      top: auto !important;
    }
    [data-testid='stMain'] {
      height: auto !important;
      overflow: visible !important;
    }
    [data-testid='stSidebar'] {
      position: sticky !important;
      top: 0 !important;
      height: 100vh !important;
      align-self: flex-start !important;
    }
    @media (min-width: 768px) {
      [data-testid='stMainBlockContainer'] {
        padding-left: 48px !important;
        padding-right: 48px !important;
      }
    }
    [data-testid='stMainBlockContainer'] {
      padding-top: 8px !important;
    }
    [data-testid='stSidebarContent'] {
      position: relative !important;
      top: auto !important;
      height: 100vh !important;
      max-height: 100vh !important;
      overflow: hidden !important;
      padding-top: 16px !important;
    }
    [data-testid='stSidebarHeader'] {
      position: relative;
      z-index: 999999;
    }
    [data-testid='stSidebarUserContent'] {
      margin-top: -60px !important;
      height: calc(100vh - 16px) !important;
      min-height: 0 !important;
      max-height: calc(100vh - 16px) !important;
      overflow-y: auto !important;
      overscroll-behavior-y: contain;
      scrollbar-width: none;
      -ms-overflow-style: none;
    }
    [data-testid='stSidebarUserContent']::-webkit-scrollbar {
      display: none;
    }
    [data-testid='stMainBlockContainer'] h1 {
      margin-bottom: 0 !important;
      padding-top: 0 !important;
      position: relative;
      z-index: 1;
      pointer-events: none;
    }
    [data-testid='stMainBlockContainer'] h3 {
      padding-top: 0 !important;
    }
    .st-key-calibration_column {
      margin-top: -20px !important;
    }
    .st-key-calibration_column > [data-testid='stElementContainer']:first-child h3 {
      margin-bottom: 12px !important;
      position: relative;
      white-space: nowrap;
      z-index: 999992;
    }
    [data-testid='stMainBlockContainer'] h1 a {
      pointer-events: auto;
    }
    </style>
    """
)
