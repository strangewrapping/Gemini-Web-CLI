"""Framed interactive Image Preview cards and Downloadable File cards for the TUI."""

from __future__ import annotations

import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.utils import get_cwidth

from bridge.i18n import get_language

from .image_render import render_image_to_halfblocks
from .retheme import fit_ansi_to_width, sanitize_ansi_for_pt

_FILE_ICON_THEMES: Dict[str, Tuple[str, str, str, str]] = {
    ".pdf": ("PD", "PDF 文档", "PDF Document", "239;68;68"),
    ".ppt": ("PP", "PPT 演示文稿", "PowerPoint", "249;115;22"), ".pptx": ("PP", "PPTX 演示文稿", "PowerPoint", "249;115;22"),
    ".doc": ("WD", "Word 文档", "Word Document", "59;130;246"), ".docx": ("WD", "Word 文档", "Word Document", "59;130;246"),
    ".rtf": ("RT", "RTF 文档", "Rich Text", "59;130;246"),
    ".xls": ("XL", "Excel 表格", "Spreadsheet", "16;185;129"), ".xlsx": ("XL", "Excel 表格", "Spreadsheet", "16;185;129"),
    ".csv": ("CS", "CSV 数据表", "CSV Table", "16;185;129"),
    ".zip": ("ZP", "ZIP 压缩包", "ZIP Archive", "234;179;8"), ".7z": ("7Z", "7Z 压缩包", "7Z Archive", "234;179;8"),
    ".rar": ("RR", "RAR 压缩包", "RAR Archive", "234;179;8"), ".tar": ("TR", "TAR 归档包", "TAR Archive", "234;179;8"),
    ".gz": ("GZ", "GZ 压缩包", "GZIP Archive", "234;179;8"), ".tgz": ("TG", "TGZ 归档包", "TGZ Archive", "234;179;8"),
    ".mp4": ("MV", "MP4 视频", "MP4 Video", "168;85;247"), ".webm": ("MV", "WebM 视频", "WebM Video", "168;85;247"),
    ".mp3": ("AU", "MP3 音频", "MP3 Audio", "236;72;153"), ".wav": ("AU", "WAV 音频", "WAV Audio", "236;72;153"),
    ".epub": ("BK", "EPUB 电子书", "EPUB Book", "14;165;233"),
    ".json": ("JS", "JSON 数据", "JSON File", "6;182;212"), ".md": ("MD", "Markdown 文档", "Markdown", "6;182;212"),
    ".txt": ("TX", "文本文件", "Text File", "100;116;139"),
}


def _disp_width(text: str) -> int:
    return sum(max(1, get_cwidth(ch)) for ch in text)


def _rendered_plain(ansi_line: str) -> str:
    return "".join(txt for _, txt in to_formatted_text(ANSI(sanitize_ansi_for_pt(ansi_line))))


def _char_span_in_ansi(
    ansi_line: str, needle: str, *, from_right: bool = False, pad: int = 0
) -> Optional[Tuple[int, int]]:
    """Return exact (start_char_idx, end_char_idx) matching prompt_toolkit Window.mouse_handler()."""
    if not needle:
        return None
    plain = _rendered_plain(ansi_line)
    pos = plain.rfind(needle) if from_right else plain.find(needle)
    if pos < 0:
        return None
    end = pos + len(needle) - 1
    if pad > 0:
        return (max(1, pos - pad), min(max(0, len(plain) - 2), end + pad))
    return (pos, end)


def _clip_plain(text: str, max_cols: int) -> str:
    if max_cols <= 1:
        return "…" if text else ""
    out: List[str] = []
    w = 0
    for ch in text:
        cw = max(1, get_cwidth(ch))
        if w + cw > max_cols:
            if out and w == max_cols:
                out.pop()
            out.append("…")
            break
        out.append(ch)
        w += cw
    return "".join(out)


def format_size_bytes(size_bytes: int) -> str:
    if size_bytes <= 0:
        return ""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


def _card_palette(is_light: bool) -> Dict[str, Any]:
    if is_light:
        return {
            "b_fg": "\033[38;2;197;192;181m", "bg": "\033[48;2;239;236;228m", "bg_rgb": (239, 236, 228),
            "lbl": "\033[1;38;2;24;24;27m", "meta": "\033[38;2;113;113;122m", "btn": "\033[1;38;2;37;99;235m",
            "btn_ok": "\033[1;38;2;4;120;87m", "btn_warn": "\033[1;38;2;180;83;9m",
            "btn_err": "\033[1;38;2;220;38;38m", "body_fg": "\033[38;2;63;63;70m",
        }
    return {
        "b_fg": "\033[38;2;63;68;102m", "bg": "\033[48;2;17;20;38m", "bg_rgb": (17, 20, 38),
        "lbl": "\033[1;38;2;241;245;249m", "meta": "\033[38;2;148;163;184m", "btn": "\033[1;38;2;56;189;248m",
        "btn_ok": "\033[1;38;2;74;222;128m", "btn_warn": "\033[1;38;2;251;191;36m",
        "btn_err": "\033[1;38;2;251;113;133m", "body_fg": "\033[38;2;203;213;225m",
    }


def _post_media_api(sess: Any, endpoint: str, payload: Dict[str, Any], timeout: float) -> Tuple[int, Dict[str, Any]]:
    with httpx.Client(trust_env=False) as client:
        r = client.post(f"{sess.base_url}{endpoint}", json=payload, timeout=timeout)
    try:
        parsed = r.json()
        data = parsed if isinstance(parsed, dict) else {}
    except Exception:
        data = {}
    return r.status_code, data


def _api_error_text(code: int, data: Dict[str, Any]) -> str:
    return str(data.get("error") or data.get("detail") or f"HTTP {code}")


def _open_path_via_bridge(sess: Any, path_str: str) -> None:
    def _worker() -> None:
        try:
            code, data = _post_media_api(sess, "/api/media/open-path", {"path": path_str}, 8.0)
            if data.get("ok"):
                tag = "已在资源管理器中定位" if data.get("revealed") else "已打开"
                sess.show_toast(f"✓ {tag}: {Path(path_str).name}")
            else:
                sess.show_toast(f"打开失败: {_api_error_text(code, data)}")
        except Exception as exc:
            sess.show_toast(f"打开失败: {exc}")

    threading.Thread(target=_worker, daemon=True).start()


def emit_image_preview_card(sess: Any, item: Dict[str, Any]) -> str:
    """Render a framed true-color terminal image preview card with top-right Open & Download buttons."""
    block_id = f"media_img_{uuid.uuid4().hex[:8]}"
    path_str = str(item.get("path") or "")
    file_path = Path(path_str) if path_str else None
    alt = str(item.get("alt") or (file_path.name if file_path else "Generated Image")).strip().lstrip(",，、·:： ") or (file_path.name if file_path else "AI 生成")
    size_bytes = int(item.get("size_bytes") or (file_path.stat().st_size if file_path and file_path.is_file() else 0))
    preview_rgb = item.get("preview_rgb") if isinstance(item.get("preview_rgb"), dict) else None

    card_state: Dict[str, Any] = {
        "expanded": False,
        "saved": False,
        "saved_path": "",
        "saving": False,
        "orig_w": int(item.get("width") or 0),
        "orig_h": int(item.get("height") or 0),
        "cache_key": None,
        "pixel_lines": [],
    }

    def _rerender() -> None:
        is_light = sess.cli_mod.get_ui_theme() == "light"
        is_en = get_language() == "en"
        pal = _card_palette(is_light)
        term_w = max(56, sess.transcript.last_width - 4)
        box_w = min(term_w, 136 if card_state["expanded"] else 90)
        inner_w = max(36, box_w - 2)
        content_w = inner_w - 2

        max_cols = min(content_w - 2, 128 if card_state["expanded"] else 82)
        max_rows = 42 if card_state["expanded"] else 24
        ck = (is_light, max_cols, max_rows)
        if card_state["cache_key"] != ck:
            p_lines, ow, oh = render_image_to_halfblocks(
                file_path,
                max_cols=max_cols,
                max_rows=max_rows,
                bg_rgb=pal["bg_rgb"],
                preview_rgb=preview_rgb,
            )
            card_state["pixel_lines"] = p_lines
            if ow > 0 and oh > 0:
                card_state["orig_w"], card_state["orig_h"] = ow, oh
            card_state["cache_key"] = ck

        dims = f" · {card_state['orig_w']}×{card_state['orig_h']}" if (card_state["orig_w"] and card_state["orig_h"]) else ""
        sz_s = f" · {format_size_bytes(size_bytes)}" if size_bytes > 0 else ""

        open_lbl = "[↗]"
        if card_state["saving"]:
            dl_lbl = "[…]"
            dl_sgr = pal["btn_warn"]
        elif card_state["saved"]:
            dl_lbl = "[✓]"
            dl_sgr = pal["btn_ok"]
        else:
            dl_lbl = "[↓]"
            dl_sgr = pal["btn"]

        right_plain = f"{open_lbl} {dl_lbl} "
        right_w = _disp_width(right_plain)
        meta_plain = f"{dims}{sz_s}"
        max_title_w = max(10, inner_w - right_w - _disp_width(meta_plain) - 5)
        title_txt = _clip_plain(alt, max_title_w)
        left_plain = f" ▣ {title_txt}{meta_plain}"
        left_w = _disp_width(left_plain)
        gap_n = max(1, inner_w - left_w - right_w)

        hdr_row = (
            f"{pal['b_fg']}│\033[0m{pal['bg']} {pal['lbl']}▣ {title_txt}{pal['meta']}{meta_plain}"
            f"{' ' * gap_n}{pal['btn']}{open_lbl}\033[0m{pal['bg']} {dl_sgr}{dl_lbl}\033[0m{pal['bg']} {pal['b_fg']}│\033[0m"
        )

        top_b = f"{pal['b_fg']}╭{'─' * inner_w}╮\033[0m"
        mid_b = f"{pal['b_fg']}├{'─' * inner_w}┤\033[0m"
        bot_b = f"{pal['b_fg']}╰{'─' * inner_w}╯\033[0m"

        out_lines: List[str] = [top_b, hdr_row, mid_b]
        hdr_acts: List[Tuple[int, int, Callable[[], None]]] = []
        open_span = _char_span_in_ansi(hdr_row, open_lbl, from_right=True)
        dl_span = _char_span_in_ansi(hdr_row, dl_lbl, from_right=True)
        if open_span is not None:
            hdr_acts.append((open_span[0], open_span[1], _do_open))
        if dl_span is not None:
            hdr_acts.append((dl_span[0], dl_span[1], _do_download))
        rel_actions: Dict[int, List[Tuple[int, int, Callable[[], None]]]] = {1: hdr_acts}

        if card_state["pixel_lines"]:
            for pl in card_state["pixel_lines"]:
                fitted = fit_ansi_to_width(" " + pl, content_w, pal["bg"])
                out_lines.append(f"{pal['b_fg']}│\033[0m{pal['bg']} {fitted} \033[0m{pal['b_fg']}│\033[0m")
        else:
            fallback_msg = "Preview unavailable — click [↗] to open image" if is_en else "无法渲染像素预览 — 点击右上角 [↗] 打开原图或 [↓] 下载"
            fitted = fit_ansi_to_width(fallback_msg, content_w, pal["bg"], pal["meta"])
            out_lines.append(f"{pal['b_fg']}│\033[0m{pal['bg']} {fitted} \033[0m{pal['b_fg']}│\033[0m")

        toggle_lbl = ("▴ Collapse" if card_state["expanded"] else "▾ Expand") if is_en else ("▴ 收起预览" if card_state["expanded"] else "▾ 放大预览")
        sep1 = "  ·  "
        if card_state["saved_path"]:
            f_open = f"[↗] {Path(card_state['saved_path']).name}"
            f_save = ""
            foot_ansi = f"{pal['btn']}{toggle_lbl}{pal['meta']}{sep1}{pal['btn_ok']}{f_open}"
        else:
            f_open = "[↗] Open" if is_en else "[↗] 看原图"
            f_save = "[↓] Save" if is_en else "[↓] 存至下载"
            foot_ansi = f"{pal['btn']}{toggle_lbl}{pal['meta']}{sep1}{pal['btn']}{f_open}  {dl_sgr}{f_save}"
        foot_fitted = fit_ansi_to_width(" " + foot_ansi, content_w, pal["bg"], pal["meta"])
        foot_row = f"{pal['b_fg']}│\033[0m{pal['bg']} {foot_fitted} \033[0m{pal['b_fg']}│\033[0m"
        foot_idx = len(out_lines)
        out_lines.append(foot_row)
        foot_acts: List[Tuple[int, int, Callable[[], None]]] = []
        for lbl, cb in ((toggle_lbl, _do_toggle), (f_open, _do_open), (f_save, _do_download)):
            if not lbl:
                continue
            sp = _char_span_in_ansi(foot_row, lbl)
            if sp is not None:
                foot_acts.append((sp[0], sp[1], cb))
        rel_actions[foot_idx] = foot_acts
        out_lines.append(bot_b)

        sess.transcript.upsert_block(block_id, out_lines, rel_actions)

    def _do_open() -> None:
        target = card_state["saved_path"] or path_str
        if target:
            _open_path_via_bridge(sess, target)
        else:
            sess.show_toast("未找到本地图片文件")

    def _do_download() -> None:
        if card_state["saving"] or not path_str:
            return
        card_state["saving"] = True
        _rerender()

        def _worker() -> None:
            try:
                code, data = _post_media_api(
                    sess, "/api/media/save-to-downloads",
                    {"path": path_str, "filename": Path(path_str).name}, 15.0,
                )
                if data.get("ok") and data.get("saved_path"):
                    card_state["saved"] = True
                    card_state["saved_path"] = str(data["saved_path"])
                    sess.show_toast(f"✓ 已保存到下载文件夹: {Path(card_state['saved_path']).name}")
                else:
                    sess.show_toast(f"保存失败: {_api_error_text(code, data)}")
            except Exception as exc:
                sess.show_toast(f"保存失败: {exc}")
            finally:
                card_state["saving"] = False
                _rerender()

        threading.Thread(target=_worker, daemon=True).start()

    def _do_toggle() -> None:
        card_state["expanded"] = not card_state["expanded"]
        _rerender()

    sess.transcript.append_ansi_lines("")
    _rerender()
    sess.transcript.register_theme_listener(_rerender)
    return block_id


def emit_file_download_card(sess: Any, item: Dict[str, Any]) -> str:
    """Render a framed File Card with a 3-row colored file graphic and top-right clickable Download button."""
    block_id = f"media_file_{uuid.uuid4().hex[:8]}"
    filename = str(item.get("filename") or item.get("label") or "attachment").strip()
    ext = str(item.get("ext") or Path(filename).suffix or "").lower()
    if ext and not ext.startswith("."):
        ext = "." + ext
    url = str(item.get("url") or "")
    file_id = str(item.get("fileId") or item.get("file_id") or "")
    source_type = str(item.get("sourceType") or item.get("source_type") or ("local" if item.get("path") else "url"))
    local_path = str(item.get("path") or "")
    size_bytes = int(item.get("size_bytes") or item.get("sizeBytes") or 0)
    size_text = str(item.get("sizeText") or item.get("size_text") or format_size_bytes(size_bytes)).strip()

    badge, zh_kind, en_kind, icon_rgb = _FILE_ICON_THEMES.get(
        ext,
        ((ext[1:3].upper() if len(ext) >= 2 else "FL"), f"{ext.lstrip('.').upper() or 'FILE'} 文件", "File Attachment", "100;116;139"),
    )

    card_state: Dict[str, Any] = {
        "status": "local" if (local_path and Path(local_path).is_file()) else "ready",
        "local_path": local_path,
        "size_text": size_text,
        "error": "",
    }

    def _rerender() -> None:
        is_light = sess.cli_mod.get_ui_theme() == "light"
        is_en = get_language() == "en"
        pal = _card_palette(is_light)
        term_w = max(56, sess.transcript.last_width - 4)
        box_w = min(term_w, 72)
        inner_w = max(40, box_w - 2)
        content_w = inner_w - 2

        st = card_state["status"]
        if st == "downloading":
            btn_txt = "[… Downloading]" if is_en else "[… 下载中]"
            btn_sgr = pal["btn_warn"]
        elif st == "done":
            btn_txt = "[✓ Open ↗]" if is_en else "[✓ 打开 ↗]"
            btn_sgr = pal["btn_ok"]
        elif st == "local":
            btn_txt = "[↓ Save]" if is_en else "[↓ 下载]"
            btn_sgr = pal["btn"]
        elif st == "error":
            btn_txt = "[↻ Retry]" if is_en else "[↻ 重试]"
            btn_sgr = pal["btn_err"]
        else:
            btn_txt = "[↓ Download]" if is_en else "[↓ 下载]"
            btn_sgr = pal["btn"]

        icon_sgr = f"\033[1;38;2;{icon_rgb}m"
        badge_sgr = f"\033[1;38;2;255;255;255;48;2;{icon_rgb}m"
        icon_top = f"{icon_sgr}╭──╮\033[0m"
        icon_mid = f"{icon_sgr}│{badge_sgr}{badge:<2}\033[0m{pal['bg']}{icon_sgr}│\033[0m"
        icon_bot = f"{icon_sgr}╰──╯\033[0m"

        btn_w = _disp_width(btn_txt)
        # Row 1: icon_top (4 cols) + "  " (2 cols) + filename + gap + btn_txt
        max_name_w = max(12, content_w - 6 - btn_w - 2)
        name_clipped = _clip_plain(filename, max_name_w)
        left1_w = 4 + 2 + _disp_width(name_clipped)
        gap1 = max(1, content_w - left1_w - btn_w)
        row1_body = f"{icon_top}{pal['bg']}  {pal['lbl']}{name_clipped}{' ' * gap1}{btn_sgr}{btn_txt}\033[0m{pal['bg']}"

        kind_lbl = en_kind if is_en else zh_kind
        sz_part = f" · {card_state['size_text']}" if card_state["size_text"] else ""
        src_part = " · Local" if source_type == "local" else " · Gemini Web"
        meta_txt = _clip_plain(f"{kind_lbl}{sz_part}{src_part}", max(14, content_w - 6))
        row2_body = fit_ansi_to_width(f"{icon_mid}{pal['bg']}  {pal['meta']}{meta_txt}", content_w, pal["bg"], pal["meta"])

        if st == "done" and card_state["local_path"]:
            foot_txt = f"✓ 已保存至 {card_state['local_path']}" if not is_en else f"✓ Saved to {card_state['local_path']}"
            foot_sgr = pal["btn_ok"]
        elif st == "error" and card_state["error"]:
            foot_txt = f"✗ {card_state['error']}"
            foot_sgr = pal["btn_err"]
        elif st == "downloading":
            foot_txt = "正在通过浏览器下载文件，大文件请稍候…" if not is_en else "Downloading via browser…"
            foot_sgr = pal["btn_warn"]
        elif st == "local":
            foot_txt = "点击右上角保存到下载文件夹 · 点击此处直接打开" if not is_en else "Click [↓ Save] to copy to Downloads · click here to open"
            foot_sgr = pal["meta"]
        else:
            foot_txt = "点击右上角按钮下载到本地，完成后可直接打开" if not is_en else "Click Download to save locally"
            foot_sgr = pal["meta"]

        foot_clipped = _clip_plain(foot_txt, max(14, content_w - 6))
        row3_body = fit_ansi_to_width(f"{icon_bot}{pal['bg']}  {foot_sgr}{foot_clipped}", content_w, pal["bg"], pal["meta"])

        top_b = f"{pal['b_fg']}╭{'─' * inner_w}╮\033[0m"
        bot_b = f"{pal['b_fg']}╰{'─' * inner_w}╯\033[0m"
        row1_line = f"{pal['b_fg']}│\033[0m{pal['bg']} {row1_body} \033[0m{pal['b_fg']}│\033[0m"
        row2_line = f"{pal['b_fg']}│\033[0m{pal['bg']} {row2_body} \033[0m{pal['b_fg']}│\033[0m"
        row3_line = f"{pal['b_fg']}│\033[0m{pal['bg']} {row3_body} \033[0m{pal['b_fg']}│\033[0m"
        out_lines = [top_b, row1_line, row2_line, row3_line, bot_b]
        rel_actions: Dict[int, List[Tuple[int, int, Callable[[], None]]]] = {}
        btn_span = _char_span_in_ansi(row1_line, btn_txt, from_right=True, pad=1)
        if btn_span is not None:
            rel_actions[1] = [(btn_span[0], btn_span[1], _on_primary_click)]
        if st in {"done", "local"} and card_state["local_path"]:
            row3_len = len(_rendered_plain(row3_line))
            rel_actions[3] = [(2, max(2, row3_len - 2), _do_open_local)]

        sess.transcript.upsert_block(block_id, out_lines, rel_actions)

    def _do_open_local() -> None:
        if card_state["local_path"]:
            _open_path_via_bridge(sess, card_state["local_path"])

    def _on_primary_click() -> None:
        st = card_state["status"]
        if st == "downloading":
            return
        if st == "done" and card_state["local_path"]:
            _open_path_via_bridge(sess, card_state["local_path"])
            return

        card_state["status"] = "downloading"
        card_state["error"] = ""
        _rerender()

        def _worker() -> None:
            try:
                if st == "local" and card_state["local_path"]:
                    code, data = _post_media_api(
                        sess, "/api/media/save-to-downloads",
                        {"path": card_state["local_path"], "filename": filename}, 20.0,
                    )
                else:
                    code, data = _post_media_api(
                        sess, "/api/media/download-remote",
                        {"file_id": file_id, "url": url, "filename": filename, "source_type": source_type}, 130.0,
                    )
                saved = str(data.get("local_path") or data.get("saved_path") or "")
                if data.get("ok") and saved:
                    card_state["status"] = "done"
                    card_state["local_path"] = saved
                    if int(data.get("size_bytes") or 0) > 0:
                        card_state["size_text"] = format_size_bytes(int(data["size_bytes"]))
                    sess.show_toast(f"✓ 下载完成: {Path(saved).name}")
                else:
                    card_state["status"] = "error"
                    card_state["error"] = _api_error_text(code, data)
                    sess.show_toast(f"下载失败: {card_state['error']}")
            except Exception as exc:
                card_state["status"] = "error"
                card_state["error"] = str(exc)
                sess.show_toast(f"下载失败: {exc}")
            _rerender()

        threading.Thread(target=_worker, daemon=True).start()

    sess.transcript.append_ansi_lines("")
    _rerender()
    sess.transcript.register_theme_listener(_rerender)
    return block_id
