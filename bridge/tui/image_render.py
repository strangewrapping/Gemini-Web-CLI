"""Zero-dependency true-color ANSI half-block image renderer for Windows Terminal TUI."""

from __future__ import annotations

import base64
import ctypes
import os
import struct
import zlib
from pathlib import Path
from typing import List, Optional, Tuple

RGB = Tuple[int, int, int]


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _decode_png_stdlib(raw: bytes, bg: RGB) -> Optional[Tuple[int, int, bytes]]:
    """Decode standard 8-bit/16-bit non-interlaced PNG to RGB bytes using stdlib only."""
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    palette: bytes = b""
    trns: bytes = b""
    idat_chunks: List[bytes] = []
    while pos + 8 <= len(raw):
        length, ctype = struct.unpack(">I4s", raw[pos : pos + 8])
        pos += 8
        if pos + length + 4 > len(raw):
            break
        data = raw[pos : pos + length]
        pos += length + 4
        if ctype == b"IHDR" and len(data) >= 13:
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(">IIBBBBB", data[:13])
        elif ctype == b"PLTE":
            palette = data
        elif ctype == b"tRNS":
            trns = data
        elif ctype == b"IDAT":
            idat_chunks.append(data)
        elif ctype == b"IEND":
            break
    if width <= 0 or height <= 0 or width * height > 24_000_000 or interlace != 0:
        return None
    if bit_depth not in (8, 16) or color_type not in (0, 2, 3, 4, 6):
        return None
    try:
        inflated = zlib.decompress(b"".join(idat_chunks))
    except Exception:
        return None

    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    bps = 2 if bit_depth == 16 else 1
    bpp = channels * bps
    stride = width * bpp
    if len(inflated) < height * (stride + 1):
        return None

    prev_row = bytearray(stride)
    out = bytearray(width * height * 3)
    bg_r, bg_g, bg_b = bg
    out_pos = 0
    src_pos = 0

    for _y in range(height):
        flt = inflated[src_pos]
        src_pos += 1
        row = bytearray(inflated[src_pos : src_pos + stride])
        src_pos += stride
        if flt == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif flt == 2:
            for i in range(stride):
                row[i] = (row[i] + prev_row[i]) & 0xFF
        elif flt == 3:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((a + prev_row[i]) >> 1)) & 0xFF
        elif flt == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev_row[i]
                c = prev_row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(a, b, c)) & 0xFF
        elif flt != 0:
            return None
        prev_row = row

        if color_type == 2 and bps == 1:
            out[out_pos : out_pos + stride] = row
            out_pos += stride
        elif color_type == 6 and bps == 1:
            for x in range(0, stride, 4):
                a = row[x + 3]
                if a == 255:
                    out[out_pos] = row[x]
                    out[out_pos + 1] = row[x + 1]
                    out[out_pos + 2] = row[x + 2]
                elif a == 0:
                    out[out_pos], out[out_pos + 1], out[out_pos + 2] = bg_r, bg_g, bg_b
                else:
                    inv = 255 - a
                    out[out_pos] = (row[x] * a + bg_r * inv) // 255
                    out[out_pos + 1] = (row[x + 1] * a + bg_g * inv) // 255
                    out[out_pos + 2] = (row[x + 2] * a + bg_b * inv) // 255
                out_pos += 3
        else:
            for x in range(width):
                base = x * bpp
                if color_type == 0:
                    v = row[base]
                    r = g = b = v
                    a = 255
                elif color_type == 2:
                    r, g, b, a = row[base], row[base + bps], row[base + 2 * bps], 255
                elif color_type == 3:
                    idx = row[base]
                    p3 = idx * 3
                    if p3 + 2 < len(palette):
                        r, g, b = palette[p3], palette[p3 + 1], palette[p3 + 2]
                    else:
                        r, g, b = bg_r, bg_g, bg_b
                    a = trns[idx] if idx < len(trns) else 255
                elif color_type == 4:
                    v = row[base]
                    r = g = b = v
                    a = row[base + bps]
                else:
                    r, g, b, a = row[base], row[base + bps], row[base + 2 * bps], row[base + 3 * bps]
                if a == 255:
                    out[out_pos], out[out_pos + 1], out[out_pos + 2] = r, g, b
                elif a == 0:
                    out[out_pos], out[out_pos + 1], out[out_pos + 2] = bg_r, bg_g, bg_b
                else:
                    inv = 255 - a
                    out[out_pos] = (r * a + bg_r * inv) // 255
                    out[out_pos + 1] = (g * a + bg_g * inv) // 255
                    out[out_pos + 2] = (b * a + bg_b * inv) // 255
                out_pos += 3
    return width, height, bytes(out)


def _decode_via_pillow(path: Path, max_w: int, max_h: int, bg: RGB) -> Optional[Tuple[int, int, int, int, bytes]]:
    try:
        from PIL import Image  # type: ignore
    except Exception:
        return None
    try:
        with Image.open(path) as im:
            orig_w, orig_h = im.size
            if orig_w <= 0 or orig_h <= 0:
                return None
            tw, th = _fit_pixel_grid(orig_w, orig_h, max_w, max_h)
            rgba = im.convert("RGBA")
            canvas = Image.new("RGBA", rgba.size, (bg[0], bg[1], bg[2], 255))
            comp = Image.alpha_composite(canvas, rgba).convert("RGB")
            resamp = getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1)
            small = comp.resize((tw, th), resamp)
            return orig_w, orig_h, tw, th, small.tobytes()
    except Exception:
        return None


def _decode_via_gdiplus(path: Path, max_w: int, max_h: int, bg: RGB) -> Optional[Tuple[int, int, int, int, bytes]]:
    """Windows-native GDI+ fallback supporting JPEG, PNG, GIF, BMP, TIFF with zero pip deps."""
    if os.name != "nt":
        return None
    try:
        gdiplus = ctypes.windll.gdiplus

        class _StartupInput(ctypes.Structure):
            _fields_ = [
                ("GdiplusVersion", ctypes.c_uint32),
                ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", ctypes.c_int32),
                ("SuppressExternalCodecs", ctypes.c_int32),
            ]

        token = ctypes.c_void_p()
        si = _StartupInput(1, None, 0, 0)
        if gdiplus.GdiplusStartup(ctypes.byref(token), ctypes.byref(si), None) != 0:
            return None
        bmp = ctypes.c_void_p()
        try:
            if gdiplus.GdipCreateBitmapFromFile(ctypes.c_wchar_p(str(path)), ctypes.byref(bmp)) != 0 or not bmp.value:
                return None
            w_val = ctypes.c_uint32(0)
            h_val = ctypes.c_uint32(0)
            gdiplus.GdipGetImageWidth(bmp, ctypes.byref(w_val))
            gdiplus.GdipGetImageHeight(bmp, ctypes.byref(h_val))
            orig_w, orig_h = int(w_val.value), int(h_val.value)
            if orig_w <= 0 or orig_h <= 0:
                return None
            tw, th = _fit_pixel_grid(orig_w, orig_h, max_w, max_h)
            out = bytearray(tw * th * 3)
            argb = ctypes.c_uint32(0)
            bg_r, bg_g, bg_b = bg
            pos = 0
            for ty in range(th):
                sy = min(orig_h - 1, int((ty + 0.5) * orig_h / th))
                for tx in range(tw):
                    sx = min(orig_w - 1, int((tx + 0.5) * orig_w / tw))
                    if gdiplus.GdipBitmapGetPixel(bmp, sx, sy, ctypes.byref(argb)) == 0:
                        px = argb.value
                        a = (px >> 24) & 0xFF
                        r = (px >> 16) & 0xFF
                        g = (px >> 8) & 0xFF
                        b = px & 0xFF
                        if a == 255:
                            out[pos], out[pos + 1], out[pos + 2] = r, g, b
                        elif a == 0:
                            out[pos], out[pos + 1], out[pos + 2] = bg_r, bg_g, bg_b
                        else:
                            inv = 255 - a
                            out[pos] = (r * a + bg_r * inv) // 255
                            out[pos + 1] = (g * a + bg_g * inv) // 255
                            out[pos + 2] = (b * a + bg_b * inv) // 255
                    else:
                        out[pos], out[pos + 1], out[pos + 2] = bg_r, bg_g, bg_b
                    pos += 3
            return orig_w, orig_h, tw, th, bytes(out)
        finally:
            if bmp.value:
                gdiplus.GdipDisposeImage(bmp)
            gdiplus.GdiplusShutdown(token)
    except Exception:
        return None


def _fit_pixel_grid(orig_w: int, orig_h: int, max_w: int, max_h: int) -> Tuple[int, int]:
    """Compute (target_w, target_h) preserving aspect ratio; target_h is always even."""
    max_w = max(8, int(max_w))
    max_h = max(4, int(max_h) & ~1)
    scale = min(max_w / max(1, orig_w), max_h / max(1, orig_h), 1.0)
    tw = max(4, min(max_w, int(round(orig_w * scale))))
    th = max(2, min(max_h, int(round(orig_h * scale))))
    if th % 2 == 1:
        th = max(2, th + 1 if th + 1 <= max_h else th - 1)
    return tw, th


def _box_downsample_rgb(src: bytes, sw: int, sh: int, tw: int, th: int) -> bytes:
    """Fast box-filter RGB downsample for crisp half-block rendering."""
    if sw == tw and sh == th:
        return src
    out = bytearray(tw * th * 3)
    pos = 0
    for ty in range(th):
        y0 = int(ty * sh / th)
        y1 = max(y0 + 1, min(sh, int((ty + 1) * sh / th)))
        for tx in range(tw):
            x0 = int(tx * sw / tw)
            x1 = max(x0 + 1, min(sw, int((tx + 1) * sw / tw)))
            r_sum = g_sum = b_sum = cnt = 0
            for sy in range(y0, y1):
                row_off = sy * sw * 3
                for sx in range(x0, x1):
                    idx = row_off + sx * 3
                    r_sum += src[idx]
                    g_sum += src[idx + 1]
                    b_sum += src[idx + 2]
                    cnt += 1
            out[pos] = r_sum // cnt
            out[pos + 1] = g_sum // cnt
            out[pos + 2] = b_sum // cnt
            pos += 3
    return bytes(out)


def rgb_grid_to_halfblock_lines(rgb: bytes, w: int, h: int) -> List[str]:
    """Encode an RGB pixel buffer (w x h, h even) into 24-bit ANSI half-block lines."""
    lines: List[str] = []
    if w <= 0 or h <= 0 or len(rgb) < w * h * 3:
        return lines
    for y in range(0, h, 2):
        top_off = y * w * 3
        bot_off = min(h - 1, y + 1) * w * 3
        parts: List[str] = []
        last_key: Optional[Tuple[int, int, int, int, int, int]] = None
        for x in range(w):
            ti = top_off + x * 3
            bi = bot_off + x * 3
            tr, tg, tb = rgb[ti], rgb[ti + 1], rgb[ti + 2]
            br, bg_c, bb = rgb[bi], rgb[bi + 1], rgb[bi + 2]
            key = (tr, tg, tb, br, bg_c, bb)
            if key != last_key:
                if tr == br and tg == bg_c and tb == bb:
                    parts.append(f"\033[38;2;{tr};{tg};{tb};48;2;{br};{bg_c};{bb}m█")
                else:
                    parts.append(f"\033[38;2;{tr};{tg};{tb};48;2;{br};{bg_c};{bb}m▀")
                last_key = key
            else:
                parts.append("█" if (tr == br and tg == bg_c and tb == bb) else "▀")
        parts.append("\033[0m")
        lines.append("".join(parts))
    return lines


def render_image_to_halfblocks(
    path: Optional[Path],
    *,
    max_cols: int = 48,
    max_rows: int = 16,
    bg_rgb: RGB = (17, 20, 38),
    preview_rgb: Optional[dict] = None,
) -> Tuple[List[str], int, int]:
    """Render an image file (or extension RGB preview payload) into ANSI half-block lines.

    Returns (ansi_lines, orig_width, orig_height). Returns ([], 0, 0) if undecodable.
    """
    max_h = max(4, max_rows * 2)

    def _try_preview_rgb() -> Optional[Tuple[List[str], int, int]]:
        if not (isinstance(preview_rgb, dict) and preview_rgb.get("rgbBase64")):
            return None
        try:
            pw = int(preview_rgb.get("w") or 0)
            ph = int(preview_rgb.get("h") or 0)
            orig_w = int(preview_rgb.get("origW") or pw)
            orig_h = int(preview_rgb.get("origH") or ph)
            raw_rgb = base64.b64decode(str(preview_rgb["rgbBase64"]))
            if pw > 0 and ph > 0 and len(raw_rgb) >= pw * ph * 3:
                tw, th = _fit_pixel_grid(pw, ph, max_cols, max_h)
                small = _box_downsample_rgb(raw_rgb, pw, ph, tw, th)
                return rgb_grid_to_halfblock_lines(small, tw, th), orig_w, orig_h
        except Exception:
            return None
        return None

    # Use Chrome's bicubic preview_rgb immediately when it already covers the requested resolution (or no local file exists).
    if isinstance(preview_rgb, dict) and preview_rgb.get("rgbBase64"):
        pw = int(preview_rgb.get("w") or 0)
        ph = int(preview_rgb.get("h") or 0)
        if path is None or not path.is_file() or (pw >= max_cols and ph >= max_h):
            res_p = _try_preview_rgb()
            if res_p is not None:
                return res_p

    if path is None or not path.is_file():
        return [], 0, 0

    pil_res = _decode_via_pillow(path, max_cols, max_h, bg_rgb)
    if pil_res is not None:
        orig_w, orig_h, tw, th, rgb = pil_res
        return rgb_grid_to_halfblock_lines(rgb, tw, th), orig_w, orig_h

    try:
        head = path.read_bytes()
    except Exception:
        return _try_preview_rgb() or ([], 0, 0)

    if head[:8] == b"\x89PNG\r\n\x1a\n":
        png_res = _decode_png_stdlib(head, bg_rgb)
        if png_res is not None:
            orig_w, orig_h, rgb_full = png_res
            tw, th = _fit_pixel_grid(orig_w, orig_h, max_cols, max_h)
            small = _box_downsample_rgb(rgb_full, orig_w, orig_h, tw, th)
            return rgb_grid_to_halfblock_lines(small, tw, th), orig_w, orig_h

    res_p = _try_preview_rgb()
    if res_p is not None:
        return res_p

    gdi_res = _decode_via_gdiplus(path, max_cols, max_h, bg_rgb)
    if gdi_res is not None:
        orig_w, orig_h, tw, th, rgb = gdi_res
        return rgb_grid_to_halfblock_lines(rgb, tw, th), orig_w, orig_h

    return [], 0, 0
