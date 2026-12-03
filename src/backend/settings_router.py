from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.services import app_settings, camera_services, hardware_services

router = APIRouter()


class HardwareSettings(BaseModel):
    enabled: bool
    device_id: int | None = None


def _payload(refresh: bool = False) -> dict:
    runtime = hardware_services.get_runtime_info()
    gpus = [
        {**gpu, "support": hardware_services.evaluate_yolo_support(gpu, runtime)}
        for gpu in hardware_services.detect_gpus(refresh=refresh)
    ]
    return {
        "gpus": gpus,
        "runtime": runtime,
        "settings": app_settings.load_settings(),
        "active": camera_services.model_status(),
    }


@router.get("/settings/hardware")
def get_hardware(refresh: bool = False):
    """Thông tin card đồ họa, khả năng chạy YOLO, cài đặt đã lưu và thiết bị model đang dùng."""
    return _payload(refresh)


@router.post("/settings/hardware")
def set_hardware(body: HardwareSettings):
    """Lưu lựa chọn tăng tốc phần cứng rồi nạp lại model ở nền."""
    if body.enabled:
        data = _payload()
        if not data["runtime"]["directml"]:
            raise HTTPException(status_code=400, detail="ONNX Runtime chưa có DirectML (cần cài onnxruntime-directml).")
        usable = {g["index"] for g in data["gpus"] if g["support"]["level"] != "off"}
        if body.device_id is not None and body.device_id not in usable:
            raise HTTPException(status_code=400, detail="Card đồ họa đã chọn không hỗ trợ chạy YOLO.")
        if body.device_id is None and not usable:
            raise HTTPException(status_code=400, detail="Không có card đồ họa nào hỗ trợ chạy YOLO.")
    app_settings.save_settings(body.enabled, body.device_id if body.enabled else None)
    camera_services.reload_model()
    return {"saved": True}
