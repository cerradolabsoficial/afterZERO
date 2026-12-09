"""Adobe Lightroom / Camera Raw (.xmp) sidecar parser and non-destructive writer."""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

ADOBE_NAMESPACES: dict[str, str] = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "crs": "http://ns.adobe.com/camera-raw-settings/1.0/",
    "xmp": "http://ns.adobe.com/xap/1.0/",
    "aux": "http://ns.adobe.com/exif/1.0/aux/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "photoshop": "http://ns.adobe.com/photoshop/1.0/",
    "tiff": "http://ns.adobe.com/tiff/1.0/",
    "exif": "http://ns.adobe.com/exif/1.0/",
    "exifEX": "http://cipa.jp/exif/1.0/",
    "xmpMM": "http://ns.adobe.com/xap/1.0/mm/",
    "stEvt": "http://ns.adobe.com/xap/1.0/sType/ResourceEvent#",
    "stRef": "http://ns.adobe.com/xap/1.0/sType/ResourceRef#",
    "Iptc4xmpCore": "http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/",
    "lr": "http://ns.adobe.com/lightroom/1.0/",
}

CRS_NS = ADOBE_NAMESPACES["crs"]
RDF_NS = ADOBE_NAMESPACES["rdf"]

DYNAMIC_SLIDER_KEYS = (
    "Exposure2012",
    "Temperature",
    "Tint",
    "Contrast2012",
    "Highlights2012",
    "Shadows2012",
    "Whites2012",
    "Blacks2012",
)

CROP_TAGS = {
    "HasCrop",
    "CropTop",
    "CropLeft",
    "CropBottom",
    "CropRight",
    "CropAngle",
    "CropConstrainToWarp",
    "CropConstrainToUnitSquare",
}

LOCAL_MASK_TAGS = {
    "MaskGroupBasedCorrections",
    "CircularGradientBasedCorrections",
    "GradientBasedCorrections",
    "PaintBasedCorrections",
    "RetouchAreas",
    "RedEyeInfo",
    "UprightTransformCount",
    "UprightFourSegmentsCount",
}

STYLE_INDICATOR_TAGS = {
    "Look",
    "CameraProfile",
    "ToneCurvePV2012",
    "ToneCurvePV2012Red",
    "ToneCurvePV2012Green",
    "ToneCurvePV2012Blue",
    "ParametricShadows",
    "ParametricDarks",
    "ParametricLights",
    "ParametricHighlights",
    "Clarity2012",
    "Texture",
    "Dehaze",
    "Vibrance",
    "Saturation",
    "ColorGradeBlending",
    "SplitToningShadowHue",
    "GrainAmount",
}

_XPACKET_HEADER_RE = re.compile(r"^\s*(<\?xpacket\s+begin=.*?\?>)", re.DOTALL)
_XPACKET_FOOTER_RE = re.compile(r"(<\?xpacket\s+end=.*?\?>)\s*$", re.DOTALL)


def _register_namespaces_from_xml(xml_text: str) -> None:
    """Register standard Adobe prefixes plus any custom namespaces found in the source XMP."""
    for prefix, uri in ADOBE_NAMESPACES.items():
        ET.register_namespace(prefix, uri)

    try:
        for _event, elem in ET.iterparse(io.BytesIO(xml_text.encode("utf-8")), events=["start-ns"]):
            prefix, uri = elem
            if prefix and uri:
                ET.register_namespace(prefix, uri)
    except ET.ParseError:
        pass


def _crs_tag(name: str) -> str:
    return f"{{{CRS_NS}}}{name}"


def _find_rdf_description(root: ET.Element) -> Optional[ET.Element]:
    desc = root.find(f".//{{{RDF_NS}}}Description")
    return desc


def _get_crs_value(desc: ET.Element, name: str) -> Optional[str]:
    attr_key = _crs_tag(name)
    if attr_key in desc.attrib:
        return desc.attrib[attr_key]
    child = desc.find(attr_key)
    if child is not None:
        if child.text and child.text.strip():
            return child.text.strip()
        # Return marker for structured child nodes (e.g. Look, ToneCurvePV2012)
        return "__PRESENT__"
    return None


def _parse_float(val: Optional[str], default: float = 0.0) -> float:
    if val is None or val == "__PRESENT__":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _parse_int(val: Optional[str], default: int = 0) -> int:
    if val is None or val == "__PRESENT__":
        return default
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _has_nonempty_crs_child(desc: ET.Element, name: str) -> bool:
    child = desc.find(_crs_tag(name))
    if child is None:
        return False
    return bool(list(child) or child.attrib or (child.text and child.text.strip()))


def read_xmp_sliders(xmp_path: Path) -> dict[str, Any]:
    """
    Parse Adobe Camera Raw / Lightroom settings from an .xmp sidecar.
    Returns normalized sliders and style/mask indicators.
    """
    xml_text = xmp_path.read_text(encoding="utf-8", errors="replace")
    root = ET.fromstring(xml_text)
    desc = _find_rdf_description(root)
    if desc is None:
        return {
            "exposure": 0.0,
            "temperature": 5500,
            "tint": 0,
            "contrast": 0,
            "highlights": 0,
            "shadows": 0,
            "whites": 0,
            "blacks": 0,
            "white_balance": "As Shot",
            "camera_profile": None,
            "look_name": None,
            "has_settings": False,
            "has_tone_curve": False,
            "has_hsl": False,
            "has_color_grading": False,
            "has_local_masks": False,
            "has_crop": False,
            "raw_file_name": None,
        }

    look_name: Optional[str] = None
    look_el = desc.find(_crs_tag("Look"))
    if look_el is not None:
        look_desc = look_el.find(f"{{{RDF_NS}}}Description")
        if look_desc is not None:
            look_name = look_desc.attrib.get(_crs_tag("Name"))
        if not look_name:
            look_name = look_el.attrib.get(_crs_tag("Name"))

    has_tone_curve = any(
        _has_nonempty_crs_child(desc, t)
        for t in (
            "ToneCurvePV2012",
            "ToneCurvePV2012Red",
            "ToneCurvePV2012Green",
            "ToneCurvePV2012Blue",
        )
    )

    has_hsl = any(
        _get_crs_value(desc, k) not in (None, "0", "+0", "0.0")
        for k in (
            "HueAdjustmentRed",
            "HueAdjustmentOrange",
            "SaturationAdjustmentRed",
            "SaturationAdjustmentOrange",
            "LuminanceAdjustmentOrange",
            "LuminanceAdjustmentBlue",
        )
    )

    has_color_grading = any(
        _get_crs_value(desc, k) not in (None, "0", "+0")
        for k in (
            "ColorGradeMidtoneHue",
            "ColorGradeMidtoneSat",
            "ColorGradeShadowLum",
            "ColorGradeHighlightLum",
            "SplitToningShadowSaturation",
            "SplitToningHighlightSaturation",
        )
    )

    has_local_masks = any(
        _has_nonempty_crs_child(desc, tag) or _get_crs_value(desc, tag) is not None
        for tag in LOCAL_MASK_TAGS
    )

    has_crop = str(_get_crs_value(desc, "HasCrop") or "").lower() == "true"
    has_settings = str(_get_crs_value(desc, "HasSettings") or "").lower() == "true"

    temp_raw = _get_crs_value(desc, "Temperature")
    temp_val = _parse_int(temp_raw, 5500) if temp_raw is not None else 5500

    return {
        "exposure": round(_parse_float(_get_crs_value(desc, "Exposure2012"), 0.0), 2),
        "temperature": temp_val,
        "tint": _parse_int(_get_crs_value(desc, "Tint"), 0),
        "contrast": _parse_int(_get_crs_value(desc, "Contrast2012"), 0),
        "highlights": _parse_int(_get_crs_value(desc, "Highlights2012"), 0),
        "shadows": _parse_int(_get_crs_value(desc, "Shadows2012"), 0),
        "whites": _parse_int(_get_crs_value(desc, "Whites2012"), 0),
        "blacks": _parse_int(_get_crs_value(desc, "Blacks2012"), 0),
        "white_balance": _get_crs_value(desc, "WhiteBalance") or "As Shot",
        "camera_profile": _get_crs_value(desc, "CameraProfile"),
        "look_name": look_name,
        "has_settings": has_settings,
        "has_tone_curve": has_tone_curve,
        "has_hsl": has_hsl,
        "has_color_grading": has_color_grading,
        "has_local_masks": has_local_masks,
        "has_crop": has_crop,
        "raw_file_name": _get_crs_value(desc, "RawFileName"),
    }


def is_edited_xmp(xmp_path: Path) -> bool:
    """
    Return True only if the .xmp contains real Camera Raw / Lightroom develop edits.
    Prevents treating metadata-only sidecars (e.g. star ratings or keywords) as anchors.
    """
    if not xmp_path.exists() or not xmp_path.is_file():
        return False

    try:
        xml_text = xmp_path.read_text(encoding="utf-8", errors="replace")
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return False

    desc = _find_rdf_description(root)
    if desc is None:
        return False

    has_settings = str(_get_crs_value(desc, "HasSettings") or "").lower()
    if has_settings == "true":
        return True
    if has_settings == "false":
        return False

    # Check if any develop slider is explicitly non-zero or a Look / ToneCurve is present
    sliders = read_xmp_sliders(xmp_path)
    if any(
        abs(sliders[k]) > 1e-4
        for k in ("exposure", "contrast", "highlights", "shadows", "whites", "blacks", "tint")
    ):
        return True
    if sliders["white_balance"] == "Custom":
        return True
    if sliders["has_tone_curve"] or sliders["has_hsl"] or sliders["has_color_grading"]:
        return True
    if sliders["look_name"]:
        return True
    for tag in STYLE_INDICATOR_TAGS:
        val = _get_crs_value(desc, tag)
        if val not in (None, "0", "+0", "0.0", "Adobe Default"):
            if tag == "CameraProfile" and val == "Adobe Color":
                continue
            return True

    return False


def format_crs_slider(name: str, value: float | int) -> str:
    """Format slider values using Lightroom's exact string conventions."""
    if name == "Exposure2012":
        v = round(float(value), 2)
        if abs(v) < 0.005:
            return "0.00"
        return f"{v:+.2f}"
    if name == "Temperature":
        return str(int(round(float(value))))
    iv = int(round(float(value)))
    if iv == 0:
        return "0"
    return f"{iv:+d}"


def _set_crs_attr(desc: ET.Element, name: str, value_str: str) -> None:
    key = _crs_tag(name)
    # Remove any child element with the same tag to avoid duplicate representation
    child = desc.find(key)
    if child is not None:
        desc.remove(child)
    desc.attrib[key] = value_str


def _remove_crs_tags(desc: ET.Element, tag_names: set[str]) -> None:
    for name in tag_names:
        key = _crs_tag(name)
        desc.attrib.pop(key, None)
        for child in list(desc.findall(key)):
            desc.remove(child)


def build_adapted_xmp(
    anchor_xmp_path: Path,
    target_raw_filename: str,
    slider_overrides: dict[str, float | int],
    copy_local_masks: bool = False,
    copy_crop: bool = False,
) -> str:
    """
    Clone an anchor .xmp sidecar, preserve all Adobe namespaces and fixed style
    (Profile, Look, Tone Curve, HSL, Color Grading, Calibration, Presence),
    override dynamic sliders, and clean photo-specific crop/local masks by default.
    """
    xml_text = anchor_xmp_path.read_text(encoding="utf-8", errors="replace")
    _register_namespaces_from_xml(xml_text)

    header_match = _XPACKET_HEADER_RE.match(xml_text)
    footer_match = _XPACKET_FOOTER_RE.search(xml_text)
    xpacket_header = header_match.group(1) if header_match else '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
    xpacket_footer = footer_match.group(1) if footer_match else '<?xpacket end="w"?>'

    root = ET.fromstring(xml_text)
    desc = _find_rdf_description(root)
    if desc is None:
        raise ValueError(f"Estrutura RDF inválida no XMP âncora: {anchor_xmp_path.name}")

    # Update target filename and ensure Camera Raw applies settings
    _set_crs_attr(desc, "RawFileName", target_raw_filename)
    _set_crs_attr(desc, "HasSettings", "True")

    if not copy_crop:
        _remove_crs_tags(desc, CROP_TAGS)
        _set_crs_attr(desc, "HasCrop", "False")

    if not copy_local_masks:
        _remove_crs_tags(desc, LOCAL_MASK_TAGS)

    # Apply dynamic slider overrides
    wb_touched = False
    for key, val in slider_overrides.items():
        if key not in DYNAMIC_SLIDER_KEYS:
            continue
        _set_crs_attr(desc, key, format_crs_slider(key, val))
        if key in ("Temperature", "Tint"):
            wb_touched = True

    if wb_touched:
        _set_crs_attr(desc, "WhiteBalance", "Custom")

    ET.indent(root, space=" ")
    body_xml = ET.tostring(root, encoding="unicode")
    return f"{xpacket_header}\n{body_xml}\n{xpacket_footer}\n"


def create_minimal_xmp(
    raw_filename: str,
    *,
    exposure: float = 0.0,
    temperature: int = 5500,
    tint: int = 0,
    contrast: int = 0,
    highlights: int = 0,
    shadows: int = 0,
    whites: int = 0,
    blacks: int = 0,
    has_settings: bool = True,
    camera_profile: str = "Adobe Color",
    extra_attrs: Optional[dict[str, str]] = None,
) -> str:
    """Build a valid Adobe Lightroom XMP sidecar string (useful for fixtures and tests)."""
    for prefix, uri in ADOBE_NAMESPACES.items():
        ET.register_namespace(prefix, uri)

    xmpmeta = ET.Element(f"{{{ADOBE_NAMESPACES['x']}}}xmpmeta")
    rdf = ET.SubElement(xmpmeta, f"{{{RDF_NS}}}RDF")
    desc = ET.SubElement(rdf, f"{{{RDF_NS}}}Description")
    desc.attrib[f"{{{RDF_NS}}}about"] = ""
    desc.attrib[_crs_tag("Version")] = "16.5"
    desc.attrib[_crs_tag("ProcessVersion")] = "15.4"
    desc.attrib[_crs_tag("RawFileName")] = raw_filename
    desc.attrib[_crs_tag("HasSettings")] = "True" if has_settings else "False"
    desc.attrib[_crs_tag("WhiteBalance")] = "Custom" if has_settings else "As Shot"
    desc.attrib[_crs_tag("CameraProfile")] = camera_profile
    desc.attrib[_crs_tag("Exposure2012")] = format_crs_slider("Exposure2012", exposure)
    desc.attrib[_crs_tag("Temperature")] = format_crs_slider("Temperature", temperature)
    desc.attrib[_crs_tag("Tint")] = format_crs_slider("Tint", tint)
    desc.attrib[_crs_tag("Contrast2012")] = format_crs_slider("Contrast2012", contrast)
    desc.attrib[_crs_tag("Highlights2012")] = format_crs_slider("Highlights2012", highlights)
    desc.attrib[_crs_tag("Shadows2012")] = format_crs_slider("Shadows2012", shadows)
    desc.attrib[_crs_tag("Whites2012")] = format_crs_slider("Whites2012", whites)
    desc.attrib[_crs_tag("Blacks2012")] = format_crs_slider("Blacks2012", blacks)

    if extra_attrs:
        for k, v in extra_attrs.items():
            desc.attrib[_crs_tag(k)] = v

    ET.indent(xmpmeta, space=" ")
    body = ET.tostring(xmpmeta, encoding="unicode")
    return (
        '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        f"{body}\n"
        '<?xpacket end="w"?>\n'
    )
