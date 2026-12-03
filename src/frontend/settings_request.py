import requests

from utils.config import API_BASE


def fetch_hardware(refresh: bool = False) -> tuple[dict | None, str | None]:
    """Lấy thông tin phần cứng từ backend. Trả về (dữ liệu, thông báo lỗi)."""
    try:
        response = requests.get(f"{API_BASE}/settings/hardware", params={"refresh": refresh}, timeout=60)
        response.raise_for_status()
        return response.json(), None
    except Exception as error:
        return None, f"Không kết nối được backend: {error}"


def save_hardware(enabled: bool, device_id: int | None) -> str | None:
    """Lưu lựa chọn tăng tốc phần cứng. Trả về None nếu thành công, ngược lại là thông báo lỗi."""
    try:
        response = requests.post(
            f"{API_BASE}/settings/hardware", json={"enabled": enabled, "device_id": device_id}, timeout=30
        )
    except Exception as error:
        return f"Không kết nối được backend: {error}"
    if response.ok:
        return None
    try:
        return response.json().get("detail") or "Không lưu được cài đặt."
    except ValueError:
        return "Không lưu được cài đặt."
