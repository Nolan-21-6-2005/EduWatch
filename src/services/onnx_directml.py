"""ONNX Runtime DirectML adapter for Ultralytics-style YOLO detection outputs."""
from __future__ import annotations

import ast
import json
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
import onnxruntime as ort


@dataclass
class DetectionBox:
    """Small compatibility wrapper matching the fields used by DetectionPipeline."""
    cls: np.ndarray
    conf: np.ndarray
    xyxy: np.ndarray


class DetectionResult:
    def __init__(self, orig_img: np.ndarray, boxes: list[DetectionBox]):
        self.orig_img = orig_img
        self.boxes = boxes

    def __getitem__(self, indices):
        return DetectionResult(self.orig_img, [self.boxes[int(i)] for i in indices])


class DirectMLYOLO:
    """Run a fixed-shape YOLO ONNX model through ONNX Runtime DirectML.

    The current model output is expected to be YOLO detection output with
    4 box values + class scores, e.g. (1, 12, 48384) for 8 classes.
    """

    def __init__(self, model_path: str, device_id: int = 1, use_gpu: bool = True):
        if use_gpu:
            available = ort.get_available_providers()
            if "DmlExecutionProvider" not in available:
                raise RuntimeError(
                    "ONNX Runtime chưa có DmlExecutionProvider. "
                    "Hãy cài onnxruntime-directml trong đúng môi trường Python."
                )
            providers = [
                ("DmlExecutionProvider", {"device_id": int(device_id)}),
                "CPUExecutionProvider",
            ]
        else:  # tắt tăng tốc phần cứng: chỉ chạy bằng CPU
            providers = ["CPUExecutionProvider"]

        self.use_gpu = bool(use_gpu)
        self.device_id = int(device_id)
        self.session = ort.InferenceSession(model_path, providers=providers)
        self.active_providers = list(self.session.get_providers())
        self.input_meta = self.session.get_inputs()[0]
        self.input_name = self.input_meta.name
        self.output_names = [item.name for item in self.session.get_outputs()]
        self.input_shape = self.input_meta.shape

        # Với ONNX export static, lấy H/W trực tiếp từ model.
        self.input_h = self._static_dim(self.input_shape[2], 1536)
        self.input_w = self._static_dim(self.input_shape[3], 1536)
        self.names = self._read_names()

        print(
            "[EduWatch] ONNX Runtime providers:",
            self.session.get_providers(),
            "| input:",
            self.input_shape,
        )

    @staticmethod
    def _static_dim(value, fallback: int) -> int:
        return int(value) if isinstance(value, (int, np.integer)) else fallback

    def _read_names(self) -> dict[int, str]:
        """Read Ultralytics class names embedded in ONNX metadata."""
        metadata = self.session.get_modelmeta().custom_metadata_map or {}
        raw = metadata.get("names")
        if raw:
            try:
                parsed = json.loads(raw)
            except Exception:
                try:
                    parsed = ast.literal_eval(raw)
                except Exception:
                    parsed = None
            if isinstance(parsed, dict):
                return {int(k): str(v) for k, v in parsed.items()}
            if isinstance(parsed, (list, tuple)):
                return {i: str(v) for i, v in enumerate(parsed)}

        # Fallback: metadata không có names. Cần thay danh sách này theo đúng
        # thứ tự 8 class của model nếu ONNX không lưu metadata names.
        return {
            0: "sleeping",
            1: "eating",
            2: "leaving_seat",
            3: "phone",
            4: "turning_head",
            5: "standing",
            6: "reading",
            7: "walking",
        }

    def _letterbox(self, image: np.ndarray):
        h, w = image.shape[:2]
        ratio = min(self.input_w / w, self.input_h / h)
        new_w, new_h = int(round(w * ratio)), int(round(h * ratio))
        resized = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_LINEAR)

        pad_w = self.input_w - new_w
        pad_h = self.input_h - new_h
        left = int(round(pad_w / 2 - 0.1))
        right = int(round(pad_w / 2 + 0.1))
        top = int(round(pad_h / 2 - 0.1))
        bottom = int(round(pad_h / 2 + 0.1))

        padded = cv2.copyMakeBorder(
            resized, top, bottom, left, right,
            cv2.BORDER_CONSTANT, value=(114, 114, 114)
        )
        return padded, ratio, left, top

    def _decode(self, output: np.ndarray, original: np.ndarray,
                ratio: float, pad_x: int, pad_y: int,
                conf: float, iou: float, max_det: int,
                classes=None) -> DetectionResult:
        pred = np.asarray(output)
        if pred.ndim == 3:
            pred = pred[0]

        # YOLOv8-style export: (4 + nc, N) -> (N, 4 + nc).
        if pred.ndim != 2:
            raise RuntimeError(f"Output YOLO không hợp lệ: shape={pred.shape}")
        if pred.shape[0] < pred.shape[1] and pred.shape[0] <= 256:
            pred = pred.T

        if pred.shape[1] < 5:
            raise RuntimeError(f"Output YOLO thiếu class scores: shape={pred.shape}")

        boxes_xywh = pred[:, :4]
        class_scores = pred[:, 4:]
        class_ids = np.argmax(class_scores, axis=1)
        scores = class_scores[np.arange(len(class_scores)), class_ids]

        valid = scores >= float(conf)
        if classes:
            valid &= np.isin(class_ids, np.asarray(classes, dtype=np.int64))

        boxes_xywh = boxes_xywh[valid]
        scores = scores[valid]
        class_ids = class_ids[valid]

        if len(boxes_xywh) == 0:
            return DetectionResult(original, [])

        # Class-aware NMS: chạy NMS riêng cho từng class.
        kept_global = []
        for class_id in np.unique(class_ids):
            indices = np.where(class_ids == class_id)[0]
            xywh = boxes_xywh[indices]
            xyxy = np.empty_like(xywh, dtype=np.float32)
            xyxy[:, 0] = xywh[:, 0] - xywh[:, 2] / 2
            xyxy[:, 1] = xywh[:, 1] - xywh[:, 3] / 2
            xyxy[:, 2] = xywh[:, 0] + xywh[:, 2] / 2
            xyxy[:, 3] = xywh[:, 1] + xywh[:, 3] / 2

            nms_boxes = [
                [float(x1), float(y1), float(x2 - x1), float(y2 - y1)]
                for x1, y1, x2, y2 in xyxy
            ]
            local = cv2.dnn.NMSBoxes(
                nms_boxes,
                scores[indices].astype(float).tolist(),
                float(conf),
                float(iou),
            )
            if len(local):
                local = np.asarray(local).reshape(-1)
                kept_global.extend(indices[local].tolist())

        if not kept_global:
            return DetectionResult(original, [])

        kept_global = sorted(
            kept_global, key=lambda idx: float(scores[idx]), reverse=True
        )[:int(max_det)]

        h0, w0 = original.shape[:2]
        result_boxes = []
        for idx in kept_global:
            cx, cy, bw, bh = boxes_xywh[idx].astype(np.float32)
            x1 = (cx - bw / 2 - pad_x) / ratio
            y1 = (cy - bh / 2 - pad_y) / ratio
            x2 = (cx + bw / 2 - pad_x) / ratio
            y2 = (cy + bh / 2 - pad_y) / ratio

            x1 = float(np.clip(x1, 0, w0 - 1))
            y1 = float(np.clip(y1, 0, h0 - 1))
            x2 = float(np.clip(x2, 0, w0 - 1))
            y2 = float(np.clip(y2, 0, h0 - 1))
            if x2 <= x1 or y2 <= y1:
                continue

            result_boxes.append(
                DetectionBox(
                    cls=np.asarray([class_ids[idx]], dtype=np.float32),
                    conf=np.asarray([scores[idx]], dtype=np.float32),
                    xyxy=np.asarray([[x1, y1, x2, y2]], dtype=np.float32),
                )
            )

        return DetectionResult(original, result_boxes)

    def __call__(self, images, *, imgsz=None, verbose=False, conf=0.25,
                 iou=0.7, max_det=300, classes=None, **kwargs):
        """Return a list of Results-like objects.

        Inference is performed one image at a time because this ONNX model has
        a static batch dimension of 1. DetectionPipeline can still batch jobs;
        this adapter serially evaluates each frame on the single ORT session.
        """
        results = []
        for original in images:
            padded, ratio, pad_x, pad_y = self._letterbox(original)
            rgb = cv2.cvtColor(padded, cv2.COLOR_BGR2RGB)
            tensor = rgb.astype(np.float32) / 255.0
            tensor = np.transpose(tensor, (2, 0, 1))[None, ...]

            raw_outputs = self.session.run(
                self.output_names, {self.input_name: np.ascontiguousarray(tensor)}
            )
            results.append(
                self._decode(
                    raw_outputs[0], original, ratio, pad_x, pad_y,
                    conf, iou, max_det, classes,
                )
            )
        return results
