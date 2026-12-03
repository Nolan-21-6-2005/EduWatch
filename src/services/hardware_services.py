"""Dò card đồ họa của máy chạy backend và kiểm tra khả năng chạy YOLO bằng ONNX Runtime DirectML.

- Windows: liệt kê adapter bằng DXGI (đúng thứ tự mà DirectML dùng làm device_id), kiểm tra
  hỗ trợ DirectX 12 bằng D3D12CreateDevice, bổ sung driver/ngày driver từ Win32_VideoController.
- Hệ điều hành khác: không có DirectML nên không dò card; trang cài đặt báo rõ lý do.
"""
from __future__ import annotations

import ctypes
import json
import platform
import re
import subprocess
import threading
import uuid

from src.services.app_settings import load_settings
from utils.helper import getmodel_path

# Chỉ số adapter DirectML mà bản cũ dùng cứng trong camera_services (GPU 1 trong Task Manager).
# Chỉ còn dùng làm lựa chọn ưu tiên khi chưa lưu cài đặt.
LEGACY_DIRECTML_DEVICE_ID = 1

MIN_DEDICATED_VRAM = 2 * 1024**3   # dưới mức này, ảnh 1536 px có thể thiếu bộ nhớ
INTEGRATED_VRAM_LIMIT = 1024**3    # VRAM riêng dưới mức này được coi là GPU tích hợp (ước tính)

DXGI_ADAPTER_FLAG_SOFTWARE = 2
D3D_FEATURE_LEVEL_11_0 = 0xB000
CREATE_NO_WINDOW = 0x08000000

VENDORS = {
    0x10DE: "NVIDIA",
    0x1002: "AMD",
    0x1022: "AMD",
    0x8086: "Intel",
    0x1414: "Microsoft",
    0x5143: "Qualcomm",
}

IS_WINDOWS = platform.system() == "Windows"


# ---------------------------------------------------------------- cấu trúc DXGI / COM
class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_string(cls, text: str) -> "_GUID":
        value = uuid.UUID(text)
        return cls(value.time_low, value.time_mid, value.time_hi_version,
                   (ctypes.c_ubyte * 8)(*value.bytes[8:]))


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class _DXGI_ADAPTER_DESC1(ctypes.Structure):
    # Description là WCHAR[128] = 128 giá trị 16-bit (c_wchar dài 4 byte trên Linux nên không dùng).
    _fields_ = [
        ("Description", ctypes.c_uint16 * 128),
        ("VendorId", ctypes.c_uint32),
        ("DeviceId", ctypes.c_uint32),
        ("SubSysId", ctypes.c_uint32),
        ("Revision", ctypes.c_uint32),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuid", _LUID),
        ("Flags", ctypes.c_uint32),
    ]


_IID_IDXGIFactory1 = "770aae78-f26f-4dba-a829-253c83d1b387"
_IID_ID3D12Device = "189819f1-1db6-4b57-be54-1821339b85f7"

# Chỉ số hàm trong vtable COM
_RELEASE = 2
_FACTORY1_ENUM_ADAPTERS1 = 12
_ADAPTER1_GET_DESC1 = 10


def _com_call(pointer: ctypes.c_void_p, index: int, argtypes: list, *args) -> int:
    """Gọi phương thức thứ `index` trong vtable của một đối tượng COM."""
    vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    prototype = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)  # chỉ có trên Windows
    return prototype(vtable[index])(pointer, *args)


def _decode_description(desc: _DXGI_ADAPTER_DESC1) -> str:
    chars = []
    for code in desc.Description:
        if code == 0:
            break
        chars.append(chr(code))
    return "".join(chars).strip()


def _load_d3d12():
    try:
        library = ctypes.WinDLL("d3d12")
        library.D3D12CreateDevice.restype = ctypes.c_long
        library.D3D12CreateDevice.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        return library
    except (OSError, AttributeError):
        return None


def _supports_dx12(d3d12, adapter: ctypes.c_void_p) -> bool:
    """D3D12CreateDevice với ppDevice = NULL chỉ kiểm tra xem có tạo được thiết bị hay không."""
    if d3d12 is None:
        return False
    iid = _GUID.from_string(_IID_ID3D12Device)
    return d3d12.D3D12CreateDevice(adapter, D3D_FEATURE_LEVEL_11_0, ctypes.byref(iid), None) >= 0


def _detect_dxgi() -> list[dict]:
    dxgi = ctypes.WinDLL("dxgi")
    create_factory = dxgi.CreateDXGIFactory1
    create_factory.restype = ctypes.c_long
    create_factory.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

    factory = ctypes.c_void_p()
    iid = _GUID.from_string(_IID_IDXGIFactory1)
    if create_factory(ctypes.byref(iid), ctypes.byref(factory)) < 0 or not factory:
        return []

    d3d12 = _load_d3d12()
    adapters: list[dict] = []
    try:
        index = 0
        while True:
            adapter = ctypes.c_void_p()
            result = _com_call(factory, _FACTORY1_ENUM_ADAPTERS1,
                               [ctypes.c_uint, ctypes.c_void_p], index, ctypes.byref(adapter))
            if result < 0 or not adapter:
                break  # hết adapter (DXGI_ERROR_NOT_FOUND)
            try:
                desc = _DXGI_ADAPTER_DESC1()
                if _com_call(adapter, _ADAPTER1_GET_DESC1, [ctypes.c_void_p], ctypes.byref(desc)) >= 0:
                    adapters.append(_adapter_from_desc(index, desc, _supports_dx12(d3d12, adapter)))
            finally:
                _com_call(adapter, _RELEASE, [])
            index += 1
    finally:
        _com_call(factory, _RELEASE, [])
    return adapters


def _adapter_from_desc(index: int, desc: _DXGI_ADAPTER_DESC1, dx12: bool | None) -> dict:
    software = bool(desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) or desc.VendorId == 0x1414
    dedicated = int(desc.DedicatedVideoMemory)
    return {
        "index": index,
        "name": _decode_description(desc),
        "vendor": VENDORS.get(desc.VendorId, f"Không rõ (0x{desc.VendorId:04X})"),
        "vendor_id": f"0x{desc.VendorId:04X}",
        "device_id": f"0x{desc.DeviceId:04X}",
        "subsys_id": f"0x{desc.SubSysId:08X}",
        "revision": int(desc.Revision),
        "dedicated_vram": dedicated,
        "dedicated_system_memory": int(desc.DedicatedSystemMemory),
        "shared_system_memory": int(desc.SharedSystemMemory),
        "luid": f"{desc.AdapterLuid.HighPart & 0xFFFFFFFF:08X}-{desc.AdapterLuid.LowPart:08X}",
        "software": software,
        "dx12": dx12,
        "kind": _guess_kind(software, dedicated),
        "driver_version": None,
        "driver_date": None,
        "video_processor": None,
        "status": None,
        "pnp_id": None,
    }


def _guess_kind(software: bool, dedicated_vram: int) -> str:
    if software:
        return "Bộ vẽ phần mềm"
    return "Tích hợp" if dedicated_vram < INTEGRATED_VRAM_LIMIT else "Rời"


# ---------------------------------------------------------------- Win32_VideoController
def _query_cim() -> list[dict]:
    """Thông tin driver từ Windows (PowerShell). Lỗi/timeout thì trả danh sách rỗng."""
    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,"
        "@{n='DriverDate';e={if($_.DriverDate){$_.DriverDate.ToString('yyyy-MM-dd')}}},"
        "PNPDeviceID,VideoProcessor,Status,AdapterRAM | ConvertTo-Json -Compress"
    )
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
        data = json.loads(done.stdout) if done.stdout.strip() else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    if isinstance(data, dict):  # một card: ConvertTo-Json trả object, không phải mảng
        data = [data]
    return [item for item in data if isinstance(item, dict)]


def _pci_ids(pnp_id: str | None) -> tuple[str, str] | None:
    match = re.search(r"VEN_([0-9A-F]{4})&DEV_([0-9A-F]{4})", (pnp_id or "").upper())
    return (match.group(1), match.group(2)) if match else None


def _merge_cim(adapters: list[dict], cim: list[dict]) -> None:
    """Gắn driver/ngày driver... vào từng adapter DXGI theo mã PCI (VEN/DEV), mỗi mục CIM dùng một lần."""
    unused = list(cim)
    for adapter in adapters:
        wanted = (adapter["vendor_id"][2:], adapter["device_id"][2:])
        found = next((c for c in unused if _pci_ids(c.get("PNPDeviceID")) == wanted), None)
        if found is None:
            found = next((c for c in unused if (c.get("Name") or "").strip() == adapter["name"]), None)
        if found is None:
            continue
        unused.remove(found)
        adapter["driver_version"] = found.get("DriverVersion") or None
        adapter["driver_date"] = found.get("DriverDate") or None
        adapter["video_processor"] = found.get("VideoProcessor") or None
        adapter["status"] = found.get("Status") or None
        adapter["pnp_id"] = found.get("PNPDeviceID") or None


def _adapters_from_cim_only(cim: list[dict]) -> list[dict]:
    """Dự phòng khi DXGI lỗi: chỉ có thông tin của Windows, không kiểm tra được DirectX 12."""
    adapters = []
    for index, item in enumerate(cim):
        ids = _pci_ids(item.get("PNPDeviceID"))
        vendor_id = int(ids[0], 16) if ids else 0
        # AdapterRAM là số 32-bit nên không vượt quá 4 GB: chỉ mang tính tham khảo.
        dedicated = int(item.get("AdapterRAM") or 0)
        software = vendor_id == 0x1414
        adapters.append({
            "index": index,
            "name": (item.get("Name") or "Không rõ").strip(),
            "vendor": VENDORS.get(vendor_id, "Không rõ"),
            "vendor_id": f"0x{vendor_id:04X}" if ids else "—",
            "device_id": f"0x{int(ids[1], 16):04X}" if ids else "—",
            "subsys_id": "—",
            "revision": None,
            "dedicated_vram": dedicated,
            "dedicated_system_memory": 0,
            "shared_system_memory": 0,
            "luid": "—",
            "software": software,
            "dx12": None,
            "kind": _guess_kind(software, dedicated),
            "driver_version": item.get("DriverVersion") or None,
            "driver_date": item.get("DriverDate") or None,
            "video_processor": item.get("VideoProcessor") or None,
            "status": item.get("Status") or None,
            "pnp_id": item.get("PNPDeviceID") or None,
        })
    return adapters


# ---------------------------------------------------------------- API
_cache: dict = {}
_cache_lock = threading.Lock()


def detect_gpus(refresh: bool = False) -> list[dict]:
    """Danh sách card đồ họa (có cache; refresh=True để quét lại)."""
    with _cache_lock:
        if not refresh and "gpus" in _cache:
            return _cache["gpus"]
        gpus: list[dict] = []
        if IS_WINDOWS:
            try:
                gpus = _detect_dxgi()
            except Exception as error:  # ctypes/COM lỗi: dùng thông tin của Windows
                print("Không dò được card bằng DXGI:", error)
                gpus = []
            cim = _query_cim()
            if gpus:
                _merge_cim(gpus, cim)
            else:
                gpus = _adapters_from_cim_only(cim)
        _cache["gpus"] = gpus
        return gpus


def get_runtime_info() -> dict:
    """Môi trường chạy YOLO: ONNX Runtime, các provider khả dụng, file model."""
    model_path = getmodel_path()
    info = {
        "os": platform.platform(),
        "python": platform.python_version(),
        "onnxruntime": None,
        "providers": [],
        "directml": False,
        "cuda": False,
        "error": None,
        "model_path": str(model_path),
        "model_exists": model_path.is_file(),
        "model_size": model_path.stat().st_size if model_path.is_file() else None,
    }
    try:
        import onnxruntime as ort

        info["onnxruntime"] = ort.__version__
        info["providers"] = list(ort.get_available_providers())
        info["directml"] = "DmlExecutionProvider" in info["providers"]
        info["cuda"] = "CUDAExecutionProvider" in info["providers"]
    except Exception as error:
        info["error"] = f"Chưa cài được onnxruntime: {error}"
    return info


def evaluate_yolo_support(gpu: dict, runtime: dict) -> dict:
    """Đánh giá card có chạy được YOLO (ONNX Runtime DirectML) hay không.

    level: "ok" (hỗ trợ), "limited" (chạy được nhưng hạn chế), "off" (không dùng được).
    """
    if not IS_WINDOWS:
        return {"level": "off", "label": "Không hỗ trợ",
                "reason": "DirectML chỉ chạy trên Windows."}
    if gpu.get("software"):
        return {"level": "off", "label": "Không hỗ trợ",
                "reason": "Đây là bộ vẽ phần mềm, không phải card đồ họa thật."}
    if gpu.get("dx12") is False:
        return {"level": "off", "label": "Không hỗ trợ",
                "reason": "Card không hỗ trợ DirectX 12 (DirectML yêu cầu DirectX 12, feature level 11_0 trở lên)."}
    if not runtime.get("directml"):
        return {"level": "off", "label": "Chưa sẵn sàng",
                "reason": "Card đủ điều kiện nhưng ONNX Runtime chưa có DmlExecutionProvider "
                          "(cần cài gói onnxruntime-directml trong đúng môi trường Python)."}
    if gpu.get("dx12") is None:
        return {"level": "limited", "label": "Hỗ trợ (chưa xác minh)",
                "reason": "Không kiểm tra được DirectX 12 trên card này; có thể thử bật rồi chạy thử model."}
    if gpu.get("kind") == "Tích hợp":
        return {"level": "limited", "label": "Hỗ trợ (hạn chế)",
                "reason": "GPU tích hợp dùng chung bộ nhớ hệ thống: chạy được nhưng tốc độ thấp ở ảnh 1536 px."}
    if gpu.get("dedicated_vram", 0) < MIN_DEDICATED_VRAM:
        return {"level": "limited", "label": "Hỗ trợ (hạn chế)",
                "reason": "VRAM dưới 2 GB: có thể thiếu bộ nhớ khi chạy ảnh 1536 px."}
    return {"level": "ok", "label": "Hỗ trợ",
            "reason": "Đáp ứng DirectX 12 và đủ VRAM để chạy YOLO bằng DirectML."}


def resolve_device() -> tuple[bool, int, str]:
    """Theo cài đặt đã lưu, trả về (dùng GPU?, device_id DirectML, ghi chú).

    Cài đặt không còn hợp lệ (card bị gỡ, thiếu DirectML...) thì tự rơi về lựa chọn an toàn
    thay vì làm hỏng việc nạp model.
    """
    settings = load_settings()
    if not settings["hardware_acceleration"]:
        return False, 0, "Đã tắt tăng tốc phần cứng, chạy bằng CPU."

    runtime = get_runtime_info()
    if not runtime["directml"]:
        return False, 0, "ONNX Runtime chưa có DirectML, chạy bằng CPU."

    gpus = detect_gpus()
    if not gpus:  # không dò được card: giữ hành vi cũ, thử chỉ số mặc định
        return True, settings["gpu_device_id"] if settings["gpu_device_id"] is not None else LEGACY_DIRECTML_DEVICE_ID, ""

    usable = [g for g in gpus if evaluate_yolo_support(g, runtime)["level"] != "off"]
    note = ""
    wanted = settings["gpu_device_id"]
    if wanted is not None:
        if any(g["index"] == wanted for g in usable):
            return True, wanted, ""
        note = f"Card đã chọn (số {wanted}) không còn khả dụng. "

    if not usable:
        return False, 0, note + "Không có card đồ họa nào chạy được YOLO, chạy bằng CPU."
    preferred = next((g for g in usable if g["index"] == LEGACY_DIRECTML_DEVICE_ID), None)
    best = preferred or max(usable, key=lambda g: g["dedicated_vram"])
    return True, best["index"], note
