"""Lưu cài đặt hệ thống vào data_model/settings.json (hiện chỉ có tăng tốc phần cứng).

Chưa có file = dùng mặc định: bật tăng tốc, tự chọn card đồ họa phù hợp (device_id = None).
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from utils.config import DATA_DIR

SETTINGS_PATH = Path(DATA_DIR) / "settings.json"

DEFAULTS = {
    "hardware_acceleration": True,  # True = chạy YOLO bằng GPU (DirectML), False = chạy bằng CPU
    "gpu_device_id": None,          # chỉ số adapter DirectML; None = tự chọn
}

_lock = threading.Lock()


def load_settings() -> dict:
    """Đọc cài đặt; thiếu file, hỏng file hoặc thiếu khóa thì dùng mặc định."""
    settings = dict(DEFAULTS)
    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return settings
    if not isinstance(raw, dict):
        return settings

    if isinstance(raw.get("hardware_acceleration"), bool):
        settings["hardware_acceleration"] = raw["hardware_acceleration"]
    device_id = raw.get("gpu_device_id")
    if isinstance(device_id, int) and not isinstance(device_id, bool) and device_id >= 0:
        settings["gpu_device_id"] = device_id
    return settings


def save_settings(hardware_acceleration: bool, gpu_device_id: int | None) -> dict:
    """Ghi cài đặt (ghi qua file tạm rồi đổi tên để không bị hỏng file khi đang ghi)."""
    settings = {
        "hardware_acceleration": bool(hardware_acceleration),
        "gpu_device_id": int(gpu_device_id) if gpu_device_id is not None else None,
    }
    with _lock:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, SETTINGS_PATH)
    return settings
