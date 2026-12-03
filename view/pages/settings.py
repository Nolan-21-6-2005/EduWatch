from __future__ import annotations

from html import escape

import streamlit as st

from src.frontend.settings_request import fetch_hardware, save_hardware

GB = 1024**3


def _size(value: int | None) -> str:
    if not value:
        return "—"
    if value >= GB:
        return f"{value / GB:.1f} GB"
    return f"{value / 1024**2:.0f} MB"


def _row(label: str, value: str, html: bool = False) -> None:
    """Một nội dung = một dòng: nhãn bên trái, ô giá trị bên phải."""
    shown = value if html else escape(value or "—")
    st.html(f'<div class="ew-st-row"><div class="ew-st-label">{escape(label)}</div>'
            f'<div class="ew-st-box">{shown}</div></div>')


def _pill(level: str, text: str) -> str:
    css = {"ok": "ok", "limited": "pending", "off": "off"}.get(level, "off")
    return f'<span class="ew-status {css}">{escape(text)}</span>'


def _card(key: str, title: str):
    box = st.container(key=f"settings_card_{key}")
    with box:
        st.html(f'<div class="ew-pf-title">{escape(title)}</div>')
    return box


flash = st.session_state.pop("settings_flash", None)
if flash:
    st.toast(flash, icon=":material/check_circle:")

refresh = st.session_state.pop("settings_refresh", False)
data, error = fetch_hardware(refresh=refresh)

with st.container(key="ew_settings_page"):

    # ===== Header =====
    with st.container(key="settings_card_header"):
        with st.container(key="settings_header_top", horizontal=True, vertical_alignment="center"):
            st.html('<div class="ew-st-icon"><span class="ew-pf-cam-icon">memory</span></div>')
            st.html('<div class="ew-pf-identity"><div class="ew-pf-name">Tăng tốc phần cứng</div>'
                    '<div class="ew-pf-code">Chọn card đồ họa chạy mô hình nhận diện YOLO</div></div>')
            if data:
                active = data["active"]
                if not active["loaded"]:
                    st.html(_pill("limited", "Đang nạp model"))
                elif active["use_gpu"]:
                    st.html(_pill("ok", "Đang dùng GPU"))
                else:
                    st.html(_pill("limited", "Đang dùng CPU"))
        with st.container(key="settings_header_actions", horizontal=True, vertical_alignment="center"):
            if st.button("Quét lại phần cứng", icon=":material/refresh:", key="settings_btn_refresh"):
                st.session_state["settings_refresh"] = True
                st.rerun()

    if error or not data:
        st.error(error or "Không lấy được thông tin phần cứng.")
        st.stop()

    gpus, runtime, saved, active = data["gpus"], data["runtime"], data["settings"], data["active"]
    usable = [g for g in gpus if g["support"]["level"] != "off"]

    # ===== Lựa chọn =====
    with _card("choice", "Lựa chọn"):
        with st.container(key="settings_row_toggle", horizontal=True, vertical_alignment="center"):
            st.html('<div class="ew-st-label">Sử dụng tăng tốc phần cứng</div>')
            enabled = st.toggle(
                "Sử dụng tăng tốc phần cứng", value=bool(saved["hardware_acceleration"]) and bool(usable),
                key="settings_toggle", label_visibility="collapsed", disabled=not usable,
            )
        labels = {g["index"]: f'GPU {g["index"]} — {g["name"]}' for g in usable}
        wanted = saved["gpu_device_id"] if saved["gpu_device_id"] in labels else (
            active["device_id"] if active.get("device_id") in labels else next(iter(labels), None))
        with st.container(key="settings_row_gpu", horizontal=True, vertical_alignment="center"):
            st.html('<div class="ew-st-label">Card đồ họa</div>')
            device_id = st.selectbox(
                "Card đồ họa", list(labels), index=list(labels).index(wanted) if wanted in labels else None,
                format_func=lambda i: labels.get(i, str(i)), key="settings_gpu", label_visibility="collapsed",
                disabled=not enabled or not usable, placeholder="Không có card phù hợp",
            )
        if active["loaded"]:
            now = (f'GPU {active["device_id"]} (DirectML)' if active["use_gpu"] else "CPU")
            _row("Thiết bị đang chạy YOLO", now)
        else:
            _row("Thiết bị đang chạy YOLO", "Đang nạp model...")
        if active.get("error"):
            _row("Cảnh báo", f'Không nạp được bằng GPU, đã chuyển sang CPU: {active["error"]}')
        elif active.get("note"):
            _row("Ghi chú", active["note"])
        if not usable:
            _row("Lưu ý", "Máy chưa có card đồ họa nào chạy được YOLO nên hệ thống dùng CPU.")

        with st.container(key="settings_form_actions", horizontal=True):
            if st.button("Lưu và áp dụng", type="primary", icon=":material/check:", key="settings_btn_save"):
                message = save_hardware(bool(enabled), device_id if enabled else None)
                if message:
                    st.error(message)
                else:
                    st.session_state["settings_flash"] = "Đã lưu. Model đang nạp lại theo cài đặt mới."
                    st.rerun()

    # ===== Từng card đồ họa =====
    if not gpus:
        with _card("none", "Card đồ họa"):
            _row("Trạng thái", "Không phát hiện được card đồ họa (chỉ hỗ trợ dò trên Windows).")
    for gpu in gpus:
        support = gpu["support"]
        dx12 = {True: "Có", False: "Không", None: "Không xác định"}[gpu["dx12"]]
        with _card(f"gpu_{gpu['index']}", f'Card đồ họa {gpu["index"]}'):
            _row("Model", gpu["name"])
            _row("Hãng sản xuất", gpu["vendor"])
            _row("Loại (ước tính)", gpu["kind"])
            _row("Bộ nhớ video riêng (VRAM)", _size(gpu["dedicated_vram"]))
            _row("Bộ nhớ hệ thống dùng chung", _size(gpu["shared_system_memory"]))
            _row("Phiên bản driver", gpu["driver_version"] or "—")
            _row("Ngày driver", gpu["driver_date"] or "—")
            _row("Mã hãng / mã thiết bị", f'{gpu["vendor_id"]} / {gpu["device_id"]}')
            _row("Chỉ số DirectML (device_id)", str(gpu["index"]))
            _row("Hỗ trợ DirectX 12", dx12)
            _row("Hỗ trợ chạy YOLO", _pill(support["level"], support["label"]), html=True)
            _row("Chi tiết", support["reason"])

    # ===== Môi trường YOLO =====
    with _card("runtime", "Môi trường chạy YOLO"):
        _row("Hệ điều hành", runtime["os"])
        _row("Phiên bản Python", runtime["python"])
        _row("ONNX Runtime", runtime["onnxruntime"] or (runtime["error"] or "Chưa cài"))
        _row("Hỗ trợ DirectML", _pill("ok" if runtime["directml"] else "off",
                                      "Có" if runtime["directml"] else "Không"), html=True)
        _row("Provider khả dụng", ", ".join(runtime["providers"]) or "—")
        _row("File model YOLO", runtime["model_path"])
        _row("Tình trạng file model", _pill("ok" if runtime["model_exists"] else "off",
                                            "Có" if runtime["model_exists"] else "Không tìm thấy"), html=True)
        _row("Dung lượng model", _size(runtime["model_size"]))
