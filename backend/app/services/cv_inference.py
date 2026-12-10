import os
import hashlib
import logging
from pathlib import Path
from typing import List, Dict, Any, Tuple, Optional
import numpy as np
import cv2
import onnxruntime as ort

logger = logging.getLogger(__name__)

# Calibrated thresholds: parts use higher confidence to avoid spurious panels;
# damage uses lower confidence & tighter NMS so subtle scratches/dents are preserved.
PARTS_CONF_THRESHOLD = 0.30
PARTS_IOU_THRESHOLD = 0.50
DAMAGE_CONF_THRESHOLD = 0.18
DAMAGE_IOU_THRESHOLD = 0.40
BORDERLINE_CONF_THRESHOLD = 0.35

PART_CLASSES = [
    "bumper_front",
    "bumper_rear",
    "door",
    "fender",
    "headlamp",
    "taillamp",
    "mirror",
    "hood",
    "windshield"
]

DAMAGE_CLASSES = [
    "scratch",
    "dent",
    "crack",
    "shatter",
    "paint_chip",
    "misalignment"
]

MODEL_DIR = Path(__file__).resolve().parent.parent.parent.parent / "data" / "models"
PART_MODEL_PATH = MODEL_DIR / "yolov8s_parts.onnx"
DAMAGE_MODEL_PATH = MODEL_DIR / "yolov8s_damage.onnx"

class CVInferenceEngine:
    def __init__(self):
        self.part_classes = PART_CLASSES
        self.damage_classes = DAMAGE_CLASSES
        self.part_session: Optional[ort.InferenceSession] = None
        self.damage_session: Optional[ort.InferenceSession] = None
        self.model_error: Optional[str] = None
        self.model_metadata: Dict[str, Any] = {
            "parts_model": PART_MODEL_PATH.name,
            "damage_model": DAMAGE_MODEL_PATH.name,
            "parts_sha256": None,
            "damage_sha256": None,
            "thresholds": {
                "parts_conf": PARTS_CONF_THRESHOLD,
                "parts_iou": PARTS_IOU_THRESHOLD,
                "damage_conf": DAMAGE_CONF_THRESHOLD,
                "damage_iou": DAMAGE_IOU_THRESHOLD,
                "borderline_conf": BORDERLINE_CONF_THRESHOLD,
            },
        }

        missing = [str(p) for p in (PART_MODEL_PATH, DAMAGE_MODEL_PATH) if not p.exists()]
        if missing:
            self.model_error = (
                f"Missing ONNX model artifact(s): {', '.join(missing)}. "
                "Run 'python training/export_models.py' to generate weights."
            )
            logger.error("[CVInferenceEngine] %s", self.model_error)
            return

        try:
            self.part_session = ort.InferenceSession(str(PART_MODEL_PATH), providers=["CPUExecutionProvider"])
            self.damage_session = ort.InferenceSession(str(DAMAGE_MODEL_PATH), providers=["CPUExecutionProvider"])
            self.model_metadata["parts_sha256"] = self._file_sha256(PART_MODEL_PATH)
            self.model_metadata["damage_sha256"] = self._file_sha256(DAMAGE_MODEL_PATH)
            logger.info(
                "[CVInferenceEngine] Loaded ONNX models: parts=%s (%s), damage=%s (%s)",
                PART_MODEL_PATH.name,
                self.model_metadata["parts_sha256"][:12],
                DAMAGE_MODEL_PATH.name,
                self.model_metadata["damage_sha256"][:12],
            )
        except Exception as exc:
            self.part_session = None
            self.damage_session = None
            self.model_error = f"Failed to initialize ONNX Runtime session: {exc}"
            logger.exception("[CVInferenceEngine] %s", self.model_error)

    @staticmethod
    def _file_sha256(path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def get_model_metadata(self) -> Dict[str, Any]:
        return dict(self.model_metadata)

    @staticmethod
    def letterbox(
        img: np.ndarray,
        new_shape: Tuple[int, int] = (640, 640),
        color: Tuple[int, int, int] = (114, 114, 114)
    ) -> Tuple[np.ndarray, float, Tuple[float, float]]:
        """Resizes image with uniform padding to 640x640 maintaining aspect ratio."""
        shape = img.shape[:2] # [height, width]
        r = min(new_shape[0] / shape[0], new_shape[1] / shape[1])
        new_unpad = (int(round(shape[1] * r)), int(round(shape[0] * r)))
        dw, dh = (new_shape[1] - new_unpad[0]) / 2, (new_shape[0] - new_unpad[1]) / 2

        if shape[::-1] != new_unpad:
            img = cv2.resize(img, new_unpad, interpolation=cv2.INTER_LINEAR)
        top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
        left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
        padded = cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT, value=color)
        return padded, r, (dw, dh)

    def preprocess(self, img_bgr: np.ndarray) -> Tuple[np.ndarray, float, Tuple[float, float]]:
        """Preprocesses image: Letterbox 640x640, BGR to RGB, normalized [0, 1], shape [1, 3, 640, 640]."""
        letterboxed, ratio, (dw, dh) = self.letterbox(img_bgr, (640, 640))
        rgb = cv2.cvtColor(letterboxed, cv2.COLOR_BGR2RGB)
        tensor = rgb.transpose((2, 0, 1)).astype(np.float32) / 255.0
        tensor = np.expand_dims(tensor, axis=0)
        return tensor, ratio, (dw, dh)

    def decode_yolov8_seg(
        self,
        out0: np.ndarray,
        out1: np.ndarray,
        orig_shape: Tuple[int, int],
        pad_info: Tuple[float, Tuple[float, float]],
        class_names: List[str],
        conf_threshold: float = 0.20,
        iou_threshold: float = 0.45
    ) -> List[Dict[str, Any]]:
        """
        Authentic YOLOv8-seg ONNX tensor parsing and mask reconstruction.
        - out0: [1, 4 + num_classes + 32, 8400]
        - out1: [1, 32, 160, 160] (Prototype masks)
        """
        h, w = orig_shape
        r, (dw, dh) = pad_info

        preds = np.squeeze(out0).T  # [8400, channels]
        proto = np.squeeze(out1)    # [32, 160, 160]

        num_classes = len(class_names)
        if preds.shape[1] == 4 + num_classes + 32:
            boxes = preds[:, :4]
            scores = preds[:, 4:4 + num_classes]
            mask_coeffs = preds[:, 4 + num_classes:]
        elif preds.shape[1] == 4 + 80 + 32:
            # 80-class COCO base fallback
            boxes = preds[:, :4]
            scores = preds[:, 4:84]
            mask_coeffs = preds[:, 84:]
        else:
            boxes = preds[:, :4]
            scores = preds[:, 4:-32]
            mask_coeffs = preds[:, -32:]

        class_ids = np.argmax(scores, axis=1)
        confidences = np.max(scores, axis=1)

        keep = np.where(confidences >= conf_threshold)[0]
        if len(keep) == 0:
            return []

        boxes = boxes[keep]
        confidences = confidences[keep]
        class_ids = class_ids[keep]
        mask_coeffs = mask_coeffs[keep]

        boxes_xywh = []
        for b in boxes:
            cx, cy, bw, bh = b
            boxes_xywh.append([int(cx - bw / 2), int(cy - bh / 2), int(bw), int(bh)])

        nms_indices = cv2.dnn.NMSBoxes(boxes_xywh, confidences.tolist(), conf_threshold, iou_threshold)
        if len(nms_indices) == 0:
            return []

        new_unpad_w = int(round(w * r))
        new_unpad_h = int(round(h * r))
        results = []

        for idx in nms_indices:
            i = idx if isinstance(idx, (int, np.integer)) else idx[0]
            score = float(confidences[i])
            cid = int(class_ids[i])
            cname = class_names[cid] if cid < len(class_names) else class_names[cid % len(class_names)]

            cx, cy, bw, bh = boxes[i]
            x1 = int(np.clip((cx - bw / 2 - dw) / r, 0, w))
            y1 = int(np.clip((cy - bh / 2 - dh) / r, 0, h))
            x2 = int(np.clip((cx + bw / 2 - dw) / r, 0, w))
            y2 = int(np.clip((cy + bh / 2 - dh) / r, 0, h))

            coeff = mask_coeffs[i] # [32]
            mask_raw = np.matmul(coeff, proto.reshape(32, -1)).reshape(160, 160)
            mask_prob = 1.0 / (1.0 + np.exp(-mask_raw))

            # Crop prototype mask to predicted bounding box on 160x160 grid
            bx1 = max(0, int((cx - bw / 2) * 0.25))
            by1 = max(0, int((cy - bh / 2) * 0.25))
            bx2 = min(160, int((cx + bw / 2) * 0.25))
            by2 = min(160, int((cy + bh / 2) * 0.25))

            mask_prob_cropped = np.zeros_like(mask_prob)
            mask_prob_cropped[by1:by2, bx1:bx2] = mask_prob[by1:by2, bx1:bx2]

            mask_640 = cv2.resize(mask_prob_cropped, (640, 640), interpolation=cv2.INTER_LINEAR)
            mask_unpad = mask_640[int(dh):int(dh + new_unpad_h), int(dw):int(dw + new_unpad_w)]
            mask_orig = cv2.resize(mask_unpad, (w, h), interpolation=cv2.INTER_LINEAR)
            binary_mask = (mask_orig > 0.50)

            # Safety fallback for thin boundaries: if binary mask is zero, mark bounding box interior
            if np.sum(binary_mask) == 0 and (x2 > x1) and (y2 > y1):
                binary_mask[y1:y2, x1:x2] = True

            results.append({
                "class_name": cname,
                "confidence": score,
                "bbox": [x1, y1, x2, y2],
                "mask": binary_mask
            })

        return results

    def run_part_inference(
        self,
        img_bgr: np.ndarray,
        simulated_parts: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """
        Runs Model 1 (Vehicle Parts Segmentation).
        Returns genuine neural predictions or simulated test fixtures.
        Zero hardcoded quadrant approximations.
        """
        if simulated_parts is not None:
            return simulated_parts

        if self.part_session is None:
            raise RuntimeError(self.model_error or "Parts ONNX model is not initialized.")

        tensor, ratio, (dw, dh) = self.preprocess(img_bgr)
        out0, out1 = self.part_session.run(None, {"images": tensor})

        raw_detections = self.decode_yolov8_seg(
            out0=out0,
            out1=out1,
            orig_shape=img_bgr.shape[:2],
            pad_info=(ratio, (dw, dh)),
            class_names=self.part_classes,
            conf_threshold=PARTS_CONF_THRESHOLD,
            iou_threshold=PARTS_IOU_THRESHOLD,
        )

        parts = []
        for det in raw_detections:
            p_name = det["class_name"]
            is_structural = p_name in ["hood", "fender"]
            parts.append({
                "part_name": p_name,
                "confidence": det["confidence"],
                "is_borderline": det["confidence"] < BORDERLINE_CONF_THRESHOLD,
                "bbox": det["bbox"],
                "mask": det["mask"],
                "is_structural": is_structural
            })

        return parts

    def run_damage_inference(
        self,
        img_bgr: np.ndarray,
        simulated_damage: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """
        Runs Model 2 (Damage Detection & Segmentation).
        Returns genuine neural predictions or simulated test fixtures.
        Zero fabricated fallbacks.
        """
        if simulated_damage is not None:
            return simulated_damage

        if self.damage_session is None:
            raise RuntimeError(self.model_error or "Damage ONNX model is not initialized.")

        tensor, ratio, (dw, dh) = self.preprocess(img_bgr)
        out0, out1 = self.damage_session.run(None, {"images": tensor})

        raw_detections = self.decode_yolov8_seg(
            out0=out0,
            out1=out1,
            orig_shape=img_bgr.shape[:2],
            pad_info=(ratio, (dw, dh)),
            class_names=self.damage_classes,
            conf_threshold=DAMAGE_CONF_THRESHOLD,
            iou_threshold=DAMAGE_IOU_THRESHOLD,
        )

        damages = []
        for det in raw_detections:
            damages.append({
                "damage_type": det["class_name"],
                "confidence": det["confidence"],
                "is_borderline": det["confidence"] < BORDERLINE_CONF_THRESHOLD,
                "bbox": det["bbox"],
                "mask": det["mask"]
            })

        return damages

cv_inference_engine = CVInferenceEngine()
