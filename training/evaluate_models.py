"""
Evaluate exported ONNX models (yolov8s_parts.onnx, yolov8s_damage.onnx) for CPU latency
and, when validation datasets + PyTorch weights are available, Precision, Recall, mAP@50, and mAP@50-95.

Usage:
    python training/evaluate_models.py
"""
import json
import time
from pathlib import Path
import numpy as np
import onnxruntime as ort

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = ROOT / "data" / "models"


def benchmark_onnx_cpu(model_path: Path, warmup: int = 2, runs: int = 10) -> dict:
    if not model_path.exists():
        return {"model": model_path.name, "status": "missing"}

    session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    dummy = np.random.rand(1, 3, 640, 640).astype(np.float32)
    input_name = session.get_inputs()[0].name

    for _ in range(warmup):
        session.run(None, {input_name: dummy})

    latencies_ms = []
    for _ in range(runs):
        t0 = time.perf_counter()
        session.run(None, {input_name: dummy})
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    return {
        "model": model_path.name,
        "status": "ok",
        "cpu_latency_mean_ms": round(float(np.mean(latencies_ms)), 2),
        "cpu_latency_p95_ms": round(float(np.percentile(latencies_ms, 95)), 2),
    }


def evaluate_yolo_val(weights_path: Path, data_yaml: Path) -> dict:
    if not weights_path.exists() or not data_yaml.exists():
        return {"status": "skipped", "reason": "weights or dataset YAML not found"}
    try:
        from ultralytics import YOLO
        model = YOLO(str(weights_path))
        metrics = model.val(data=str(data_yaml), imgsz=640, verbose=False)
        return {
            "status": "ok",
            "precision": round(float(metrics.box.mp), 4),
            "recall": round(float(metrics.box.mr), 4),
            "mAP50": round(float(metrics.box.map50), 4),
            "mAP50_95": round(float(metrics.box.map), 4),
        }
    except Exception as exc:
        return {"status": "error", "reason": str(exc)}


def main():
    results = {
        "parts_onnx": benchmark_onnx_cpu(MODEL_DIR / "yolov8s_parts.onnx"),
        "damage_onnx": benchmark_onnx_cpu(MODEL_DIR / "yolov8s_damage.onnx"),
        "parts_val": evaluate_yolo_val(MODEL_DIR / "yolov8s_parts.pt", ROOT / "training" / "parts_dataset.yaml"),
        "damage_val": evaluate_yolo_val(MODEL_DIR / "yolov8s_damage.pt", ROOT / "training" / "damage_dataset.yaml"),
    }
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
