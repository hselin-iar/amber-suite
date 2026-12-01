"""Byte-stable renderers (DOC3-overall §3.11): each is a pure function returning `bytes`.

Typst for specs, bids and datasheets; reportlab for adversarial layouts; docxtpl for Word-origin
documents; augraphy for scan noise. Every renderer imports its `gen` dependency lazily.
"""

from amber.generator.render.docx import render_docx
from amber.generator.render.reportlab_pdf import Block, render_blocks
from amber.generator.render.scan import scan_noise
from amber.generator.render.typst_pdf import render_typst

__all__ = ["Block", "render_blocks", "render_docx", "render_typst", "scan_noise"]
