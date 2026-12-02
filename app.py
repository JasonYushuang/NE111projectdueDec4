import base64
import io

import pandas as pd
import streamlit as st
from PIL import Image, ImageOps


st.set_page_config(
    page_title="Plot digitizer",
    page_icon=":material/monitoring:",
    layout="wide",
)

st.title("Plot digitizer")
st.caption("Upload a graph, calibrate the axes, then click each data point.")

for key, default in {
    "points": [],
    "calibration": {},
    "calibration_confirmed": False,
    "confirmed_axis_values": None,
    "previous_calibration_method": "Four axis bounds",
    "image_name": None,
    "plot_mode": "Data point",
}.items():
    st.session_state.setdefault(key, default)


CANVAS_HTML = """
<div id="canvas-wrap" style="width:100%; overflow:auto; background:#f3f4f6; border-radius:8px;">
  <canvas id="plot-canvas" style="display:block; max-width:100%; cursor:crosshair;"></canvas>
</div>
<div id="hover-status" aria-live="polite">Hover over an axis reference point to preview snapping.</div>
"""

CANVAS_CSS = """
#canvas-wrap {
  min-height: 360px;
}
#plot-canvas {
  touch-action: none;
}
#hover-status {
  padding: 0.4rem 0;
  font-size: 0.9rem;
}
"""

CANVAS_JS = """
export default function (component) {
  const { data, parentElement, setTriggerValue } = component
  const canvas = parentElement.querySelector("#plot-canvas")
  const wrap = parentElement.querySelector("#canvas-wrap")
  const status = parentElement.querySelector("#hover-status")
  if (!canvas || !wrap || !status) return

  const img = new Image()
  img.onload = () => {
    const naturalWidth = data.imageWidth
    const naturalHeight = data.imageHeight
    const availableWidth = Math.max(300, Math.floor(wrap.clientWidth - 2))
    const displayWidth = Math.min(availableWidth, naturalWidth)
    const displayHeight = Math.max(1, Math.round(naturalHeight * displayWidth / naturalWidth))

    canvas.width = naturalWidth
    canvas.height = naturalHeight
    canvas.style.width = displayWidth + "px"
    canvas.style.height = displayHeight + "px"

    const ctx = canvas.getContext("2d")

    const drawMarker = (px, py, color, label) => {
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
      ctx.strokeText(label, px + 11, py - 11)
      ctx.fillStyle = color
      ctx.fillText(label, px + 11, py - 11)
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

    const draw = (hoverPoint) => {
      ctx.clearRect(0, 0, naturalWidth, naturalHeight)
      ctx.drawImage(img, 0, 0, naturalWidth, naturalHeight)

      for (const point of data.points || []) {
        drawMarker(point.px, point.py, "#ff4b4b", String(point.index))
      }

      for (const marker of data.markers || []) {
        drawMarker(marker.px, marker.py, marker.color, marker.label)
      }

      if (!hoverPoint || !data.referenceMode) return

      const origin = data.origin
      if (!origin) {
        drawMarker(hoverPoint.px, hoverPoint.py, "#0891b2", "Preview")
        status.textContent = "Set the origin first to preview axis snapping."
        return
      }

      let previewPoint = hoverPoint
      let willSnap = false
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

      if (willSnap) {
        drawGuide(origin, previewPoint, "#16a34a")
        drawMarker(previewPoint.px, previewPoint.py, "#16a34a", "Snap")
        const axis = data.referenceMode === "x_reference" ? "horizontal" : "vertical"
        status.textContent = `Will snap to the origin's ${axis} alignment.`
      } else {
        drawMarker(previewPoint.px, previewPoint.py, "#0891b2", "Preview")
        status.textContent = `Outside the ${tolerance.toFixed(1)} px snap range; the point will stay where you click.`
      }
    }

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
      draw({ px, py })
    }

    canvas.onpointerleave = () => {
      draw(null)
      status.textContent = "Hover over an axis reference point to preview snapping."
    }

    draw(null)
  }
  img.src = data.image
}
"""


plot_canvas = st.components.v2.component(
    "plot_digitizer_canvas",
    html=CANVAS_HTML,
    css=CANVAS_CSS,
    js=CANVAS_JS,
)


def pixel_to_data(px, py, calibration, x_min, x_max, y_min, y_max):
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

    x = x_min + (px - x1_px) * (x_max - x_min) / (x2_px - x1_px)
    y = y_min + (py - y1_py) * (y_max - y_min) / (y2_py - y1_py)
    return x, y


def pixel_to_data_skewed(px, py, calibration, x_reference, y_reference):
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
    return x_fraction * x_reference, y_fraction * y_reference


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

    return snapped


uploaded = st.file_uploader(
    "Graph image",
    type=["png", "jpg", "jpeg", "webp", "bmp"],
)

if uploaded is not None:
    if st.session_state.image_name != uploaded.name:
        st.session_state.image_name = uploaded.name
        st.session_state.points = []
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
            st.session_state.points = []
            st.session_state.calibration_confirmed = False
            st.session_state.confirmed_axis_values = None
            st.session_state.previous_calibration_method = calibration_method
    else:
        calibration_method = st.session_state.previous_calibration_method

    sidebar.header("Axis values")
    if calibration_method == "Four axis bounds":
        x_min = sidebar.number_input("X minimum", value=0.0, key="x_min")
        x_max = sidebar.number_input("X maximum", value=10.0, key="x_max")
        y_min = sidebar.number_input("Y minimum", value=0.0, key="y_min")
        y_max = sidebar.number_input("Y maximum", value=10.0, key="y_max")
        current_axis_values = (
            calibration_method,
            float(x_min),
            float(x_max),
            float(y_min),
            float(y_max),
        )
    else:
        x_reference = sidebar.number_input(
            "X value at selected X-axis point",
            value=5.0,
            key="x_reference_value",
            help="For example, enter 5 if you will click the point (5, 0).",
        )
        y_reference = sidebar.number_input(
            "Y value at selected Y-axis point",
            value=5.0,
            key="y_reference_value",
            help="For example, enter 5 if you will click the point (0, 5).",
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
        snap_tolerance = min(image.width, image.height) * snap_strength / 100
        sidebar.caption(
            "The reference points must lie on their axes: X point is (X value, 0), "
            "and Y point is (0, Y value)."
        )
        sidebar.caption(f"Current snap tolerance: {snap_tolerance:.1f} image pixels")
        current_axis_values = (
            calibration_method,
            float(x_reference),
            float(y_reference),
            float(snap_strength),
        )

    if (
        st.session_state.calibration_confirmed
        and st.session_state.confirmed_axis_values != current_axis_values
    ):
        st.session_state.calibration_confirmed = False
        st.session_state.confirmed_axis_values = None
        st.session_state.points = []

    sidebar.divider()

    if not st.session_state.calibration_confirmed:
        sidebar.subheader("Phase 1: Calibrate axes")
        if calibration_method == "Four axis bounds":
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
            required_calibration_points = ("x_min", "x_max", "y_min", "y_max")
        else:
            calibration_mode = sidebar.segmented_control(
                "Select one reference point",
                options=["Origin (0, 0)", "X-axis point", "Y-axis point"],
                default="Origin (0, 0)",
                key="calibration_mode_skewed",
            )
            required_calibration_points = ("origin", "x_reference", "y_reference")

        calibration_complete = all(
            key in st.session_state.calibration
            for key in required_calibration_points
        )

        if sidebar.button(
            "Confirm calibration",
            icon=":material/check_circle:",
            width="stretch",
            disabled=not calibration_complete,
            type="primary",
        ):
            if calibration_method == "Four axis bounds" and x_max <= x_min:
                st.sidebar.error("X maximum must be greater than X minimum.")
            elif calibration_method == "Four axis bounds" and y_max <= y_min:
                st.sidebar.error("Y maximum must be greater than Y minimum.")
            elif calibration_method == "Origin + axis points" and x_reference == 0:
                st.sidebar.error("The selected X-axis point must have a non-zero X value.")
            elif calibration_method == "Origin + axis points" and y_reference == 0:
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
        sidebar.subheader("Phase 2: Plot points")
        sidebar.success("Calibration confirmed")
        sidebar.caption("Axis-selection buttons are now locked.")

        if sidebar.button(
            "Select data point",
            icon=":material/add_location:",
            width="stretch",
            type="primary",
        ):
            st.session_state.plot_mode = "Data point"

        st.session_state.setdefault("plot_mode", "Data point")

        if sidebar.button("Undo last point", icon=":material/undo:", width="stretch"):
            if st.session_state.points:
                st.session_state.points.pop()
                st.rerun()

        if sidebar.button("Clear data points", icon=":material/delete_sweep:", width="stretch"):
            st.session_state.points = []
            st.rerun()

    if sidebar.button("Reset calibration", icon=":material/restart_alt:", width="stretch"):
        st.session_state.calibration = {}
        st.session_state.calibration_confirmed = False
        st.session_state.points = []
        st.session_state.confirmed_axis_values = None
        st.session_state.plot_mode = "Data point"
        st.rerun()

    if st.session_state.calibration_confirmed:
        st.progress(1.0, text="Phase 2 of 2: Plotting data points")
    else:
        st.progress(0.5, text="Phase 1 of 2: Calibrating X and Y axes")

    left, right = st.columns([3, 2], gap="medium")

    with left:
        st.subheader("Graph")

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

        markers = []
        for key, (label, color) in marker_config.items():
            coordinate = calibration_for_display.get(key)
            if coordinate is not None:
                markers.append(
                    {"px": coordinate[0], "py": coordinate[1], "label": label, "color": color}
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

        origin = st.session_state.calibration.get("origin")
        result = plot_canvas(
            key="plot_canvas",
            data={
                "image": image_data_url,
                "imageWidth": image.width,
                "imageHeight": image.height,
                "points": [
                    {"px": point["px"], "py": point["py"], "index": index}
                    for index, point in enumerate(st.session_state.points, start=1)
                ],
                "markers": markers,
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
                        "Origin (0, 0)": "origin",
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
                    )
                else:
                    converted = pixel_to_data_skewed(
                        px,
                        py,
                        calibration_for_display,
                        float(x_reference),
                        float(y_reference),
                    )
                if converted is None:
                    st.warning("The calibration is incomplete or invalid. Reset it and try again.")
                else:
                    x, y = converted
                    st.session_state.points.append({"px": px, "py": py, "x": x, "y": y})
                    st.rerun()

    with right:
        st.subheader("Calibration")
        if calibration_method == "Four axis bounds":
            calibration_labels = [
                ("X minimum", "x_min"),
                ("X maximum", "x_max"),
                ("Y minimum", "y_min"),
                ("Y maximum", "y_max"),
            ]
        else:
            calibration_labels = [
                ("Origin (0, 0)", "origin"),
                (f"X reference ({x_reference:g}, 0)", "x_reference"),
                (f"Y reference (0, {y_reference:g})", "y_reference"),
            ]
        for label, key in calibration_labels:
            coordinate = st.session_state.calibration.get(key)
            if coordinate is None:
                st.text(f"{label}: not set")
            else:
                st.text(f"{label}: ({coordinate[0]:.1f}, {coordinate[1]:.1f}) px")

        st.divider()
        st.subheader("Extracted data")

        if st.session_state.points:
            data_frame = pd.DataFrame(
                [
                    {"Point": index, "X": point["x"], "Y": point["y"]}
                    for index, point in enumerate(st.session_state.points, start=1)
                ]
            )
            st.dataframe(
                data_frame,
                hide_index=True,
                alt="Extracted graph coordinates",
            )
            st.scatter_chart(
                data_frame,
                x="X",
                y="Y",
                alt="Scatter plot of extracted graph points",
            )
            st.download_button(
                "Download CSV",
                data_frame.to_csv(index=False).encode("utf-8"),
                file_name="extracted_data.csv",
                mime="text/csv",
                icon=":material/download:",
                width="stretch",
            )
        else:
            st.info("No data points yet.")
else:
    st.info("Upload a graph image to begin.")
