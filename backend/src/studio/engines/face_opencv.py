"""Permissively licensed OpenCV YuNet + SFace face adapters."""

import hashlib
import os
import tempfile
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    DetectionDraft,
    DetectionEngine,
    EngineStatus,
    Secrets,
    TrackDraft,
    TrackingEngine,
    module_missing,
)
from studio.services.face_quality import aggregate_track_quality, assess_face_quality

_YUNET_FILENAME = "face_detection_yunet_2023mar.onnx"
_YUNET_URL = (
    "https://huggingface.co/opencv/face_detection_yunet/resolve/main/"
    + _YUNET_FILENAME
)
_YUNET_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
_SFACE_FILENAME = "face_recognition_sface_2021dec.onnx"
_SFACE_URL = (
    "https://huggingface.co/opencv/face_recognition_sface/resolve/main/"
    + _SFACE_FILENAME
)
_SFACE_SHA256 = "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"


def model_root(params: dict) -> Path:
    configured = params.get("model_root") or os.environ.get("STUDIO_OPENCV_FACE_MODEL_DIR")
    root = (
        Path(str(configured)).expanduser()
        if configured
        else Path.home() / ".cache" / "identity-media-studio" / "opencv-face"
    )
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_model(
    *,
    root: Path,
    filename: str,
    url: str,
    expected_sha256: str,
) -> Path:
    """Download one pinned official OpenCV model atomically and verify its digest."""

    destination = root / filename
    if destination.is_file():
        actual = _sha256(destination)
        if actual != expected_sha256:
            raise RuntimeError(
                f"model checksum mismatch for {destination}: "
                f"expected {expected_sha256}, got {actual}"
            )
        return destination

    parsed_url = urlsplit(url)
    if (
        parsed_url.scheme != "https"
        or parsed_url.hostname != "huggingface.co"
        or parsed_url.username
        or parsed_url.password
    ):
        raise ValueError("OpenCV model URL must use the trusted Hugging Face HTTPS origin")

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{filename}.",
            suffix=".download",
            dir=root,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            # Scheme, credentials, and exact host are allow-listed above.
            with urllib.request.urlopen(url, timeout=120) as response:  # nosec B310
                while chunk := response.read(1024 * 1024):
                    temporary.write(chunk)
        actual = _sha256(temporary_path)
        if actual != expected_sha256:
            raise RuntimeError(
                f"downloaded model checksum mismatch for {filename}: "
                f"expected {expected_sha256}, got {actual}"
            )
        os.replace(temporary_path, destination)
        temporary_path = None
        return destination
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _model_paths(params: dict) -> tuple[Path, Path]:
    root = model_root(params)
    detector_override = params.get("detector_model_path")
    recognizer_override = params.get("recognizer_model_path")
    detector = (
        Path(str(detector_override)).expanduser().resolve()
        if detector_override
        else ensure_model(
            root=root,
            filename=_YUNET_FILENAME,
            url=_YUNET_URL,
            expected_sha256=_YUNET_SHA256,
        )
    )
    recognizer = (
        Path(str(recognizer_override)).expanduser().resolve()
        if recognizer_override
        else ensure_model(
            root=root,
            filename=_SFACE_FILENAME,
            url=_SFACE_URL,
            expected_sha256=_SFACE_SHA256,
        )
    )
    for label, path in (("detector", detector), ("recognizer", recognizer)):
        if not path.is_file():
            raise RuntimeError(f"configured OpenCV {label} model does not exist: {path}")
    return detector, recognizer


def _components(params: dict, width: int, height: int):
    import cv2

    detector_path, recognizer_path = _model_paths(params)
    detector = cv2.FaceDetectorYN.create(
        str(detector_path),
        "",
        (width, height),
        float(params.get("score_threshold", 0.75)),
        float(params.get("nms_threshold", 0.3)),
        int(params.get("top_k", 5000)),
    )
    recognizer = cv2.FaceRecognizerSF.create(str(recognizer_path), "")
    return detector, recognizer


def _embedding(recognizer, image: np.ndarray, face: np.ndarray) -> np.ndarray:
    aligned = recognizer.alignCrop(image, face)
    raw = np.asarray(recognizer.feature(aligned), dtype=np.float32).reshape(-1)
    return raw / max(float(np.linalg.norm(raw)), 1e-12)


def _face_rows(detector, image: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    detector.setInputSize((width, height))
    _, rows = detector.detect(image)
    if rows is None:
        return np.empty((0, 15), dtype=np.float32)
    return np.asarray(rows, dtype=np.float32)


def _draft(
    *,
    image: np.ndarray,
    face: np.ndarray,
    start_ms: int | None,
    end_ms: int | None,
) -> DetectionDraft:
    height, width = image.shape[:2]
    x, y, box_width, box_height = [float(value) for value in face[:4]]
    x1, y1 = max(0.0, x), max(0.0, y)
    x2 = min(float(width), x + max(1.0, box_width))
    y2 = min(float(height), y + max(1.0, box_height))
    box_width, box_height = max(1.0, x2 - x1), max(1.0, y2 - y1)
    landmarks = np.asarray(face[4:14], dtype=np.float32).reshape(5, 2).tolist()
    confidence = float(face[14])
    quality = assess_face_quality(
        image,
        [x1, y1, x2, y2],
        detection_confidence=confidence,
        landmarks=landmarks,
        pose=[],
    )
    return DetectionDraft(
        start_ms=start_ms,
        end_ms=end_ms,
        region={
            "x": round(x1),
            "y": round(y1),
            "width": round(box_width),
            "height": round(box_height),
            "normalized": {
                "x": x1 / width,
                "y": y1 / height,
                "width": box_width / width,
                "height": box_height / height,
            },
        },
        label="face",
        confidence=confidence,
        attributes={
            "quality_score": quality["quality_score"],
            "face_quality": quality,
            "area_ratio": quality["measurements"]["area_ratio"],
            "landmarks": landmarks,
            "pose": [],
            "mouth_width_ratio": (
                float(
                    np.linalg.norm(
                        np.asarray(landmarks[3], dtype=np.float32)
                        - np.asarray(landmarks[4], dtype=np.float32)
                    )
                    / box_width
                )
                if box_width
                else None
            ),
        },
    )


class OpenCvFaceDetection(DetectionEngine):
    id = "opencv-yunet-face"
    display_name = "OpenCV YuNet face detection with SFace embeddings"
    version = "yunet-2023mar+sface-2021dec-v1"
    release_evaluation = RELEASE_CONFORMANCE
    description = (
        "Local face detection, landmarks, quality evidence, and normalized SFace "
        "embeddings using permissively licensed ONNX model files."
    )
    setup = [
        "Allow the first worker run to download the pinned OpenCV YuNet and SFace models.",
        "Alternatively configure detector_model_path and recognizer_model_path.",
        "Evaluate the provider on representative target footage before promotion.",
    ]
    license = "YuNet model: MIT; SFace model: Apache-2.0; OpenCV: Apache-2.0"
    limitations = [
        "Face accuracy varies with scale, pose, occlusion, motion, and image quality.",
        "Embedding thresholds require calibration on representative target footage.",
        "Spoofing and manipulation detection are separate capabilities.",
    ]

    def status(self, secrets: Secrets) -> EngineStatus:
        del secrets
        if module_missing("cv2"):
            return EngineStatus(
                available=False,
                reason="missing optional module: cv2",
                guidance=self.setup,
            )
        import cv2

        missing = [
            name
            for name in ("FaceDetectorYN", "FaceRecognizerSF")
            if not hasattr(cv2, name)
        ]
        if missing:
            return EngineStatus(
                available=False,
                reason=f"OpenCV build is missing: {', '.join(missing)}",
                guidance=self.setup,
            )
        return EngineStatus(available=True)

    def detect(
        self,
        media: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[DetectionDraft]:
        del secrets
        import cv2

        image = cv2.imdecode(np.fromfile(media, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise RuntimeError("OpenCV could not decode the image")
        height, width = image.shape[:2]
        detector, recognizer = _components(params, width, height)
        output = []
        for face in _face_rows(detector, image):
            row = _draft(image=image, face=face, start_ms=None, end_ms=None)
            row.attributes.update(
                {
                    "embedding": _embedding(recognizer, image, face).tolist(),
                    "embedding_model": self.id,
                    "embedding_version": self.version,
                }
            )
            output.append(row)
        return output


class OpenCvFaceTracking(TrackingEngine):
    id = "opencv-yunet-sface-track"
    display_name = "OpenCV YuNet + SFace sampled face tracking"
    version = OpenCvFaceDetection.version
    release_evaluation = RELEASE_CONFORMANCE
    description = (
        "Local sampled face tracking using YuNet detections and normalized SFace "
        "embedding association with permissively licensed ONNX model files."
    )
    setup = OpenCvFaceDetection.setup
    license = OpenCvFaceDetection.license
    limitations = [
        *OpenCvFaceDetection.limitations,
        "Sampling can miss very short appearances.",
        "Cosine association is a baseline tracker and may fragment occluded tracks.",
    ]

    def status(self, secrets: Secrets) -> EngineStatus:
        return OpenCvFaceDetection().status(secrets)

    def track(
        self,
        video: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[TrackDraft]:
        del secrets
        import cv2

        sample_interval_ms = max(100, int(params.get("sample_interval_ms", 500)))
        maximum_gap_ms = max(
            sample_interval_ms,
            int(params.get("maximum_track_gap_ms", 1500)),
        )
        association_distance = float(params.get("association_distance", 0.45))
        capture = cv2.VideoCapture(str(video))
        if not capture.isOpened():
            raise RuntimeError("OpenCV could not open the video")
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 25.0)
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration_ms = round(frame_count / max(fps, 0.001) * 1000)
        detector = recognizer = None
        tracks: list[dict] = []
        try:
            time_ms = 0
            while time_ms <= duration_ms:
                capture.set(cv2.CAP_PROP_POS_MSEC, time_ms)
                ok, frame = capture.read()
                if not ok:
                    time_ms += sample_interval_ms
                    continue
                if detector is None or recognizer is None:
                    height, width = frame.shape[:2]
                    detector, recognizer = _components(params, width, height)
                detections = []
                for face in _face_rows(detector, frame):
                    embedding = _embedding(recognizer, frame, face)
                    detection = _draft(
                        image=frame,
                        face=face,
                        start_ms=time_ms,
                        end_ms=min(duration_ms, time_ms + sample_interval_ms),
                    )
                    detections.append((embedding, detection))

                used_tracks: set[int] = set()
                for embedding, detection in detections:
                    candidates = []
                    for index, track in enumerate(tracks):
                        if index in used_tracks or time_ms - track["last_ms"] > maximum_gap_ms:
                            continue
                        distance = float(1.0 - np.dot(embedding, track["embedding"]))
                        if distance <= association_distance:
                            candidates.append((distance, index))
                    if candidates:
                        _, track_index = min(candidates)
                        track = tracks[track_index]
                        current_mouth_width = detection.attributes.get("mouth_width_ratio")
                        previous_mouth_width = track.get("last_mouth_width_ratio")
                        detection.attributes["active_speaker_score"] = (
                            min(
                                1.0,
                                abs(float(current_mouth_width) - float(previous_mouth_width))
                                / 0.03,
                            )
                            if current_mouth_width is not None
                            and previous_mouth_width is not None
                            else None
                        )
                        track["detections"].append(detection)
                        track["embeddings"].append(embedding)
                        mean = np.mean(track["embeddings"], axis=0)
                        track["embedding"] = mean / max(float(np.linalg.norm(mean)), 1e-12)
                        track["last_ms"] = time_ms
                        track["last_mouth_width_ratio"] = current_mouth_width
                        used_tracks.add(track_index)
                    else:
                        detection.attributes["active_speaker_score"] = (
                            0.0
                            if detection.attributes.get("mouth_width_ratio") is not None
                            else None
                        )
                        tracks.append(
                            {
                                "detections": [detection],
                                "embeddings": [embedding],
                                "embedding": embedding,
                                "last_ms": time_ms,
                                "last_mouth_width_ratio": detection.attributes.get(
                                    "mouth_width_ratio"
                                ),
                            }
                        )
                        used_tracks.add(len(tracks) - 1)
                time_ms += sample_interval_ms
        finally:
            capture.release()

        output = []
        for track in tracks:
            detections = track["detections"]
            representative = max(
                detections,
                key=lambda row: (
                    float(row.attributes.get("quality_score") or 0.0),
                    float(row.confidence or 0.0),
                ),
            )
            start_ms = int(detections[0].start_ms or 0)
            end_ms = max(
                int(detections[-1].end_ms or duration_ms),
                start_ms + 1,
            )
            quality = aggregate_track_quality(
                component_rows=[row.attributes.get("face_quality") or {} for row in detections],
                confidences=[float(row.confidence or 0.0) for row in detections],
                sample_times_ms=[int(row.start_ms or 0) for row in detections],
                start_ms=start_ms,
                end_ms=end_ms,
                sample_interval_ms=sample_interval_ms,
            )
            output.append(
                TrackDraft(
                    start_ms=start_ms,
                    end_ms=end_ms,
                    observations=detections,
                    confidence=sum(float(row.confidence or 0.0) for row in detections)
                    / len(detections),
                    attributes={
                        "embedding": track["embedding"].tolist(),
                        "embedding_model": OpenCvFaceDetection.id,
                        "embedding_version": OpenCvFaceDetection.version,
                        "representative_time_ms": representative.start_ms,
                        "representative_region": representative.region,
                        "quality_score": quality["quality_score"],
                        "representative_quality_score": representative.attributes.get(
                            "quality_score"
                        ),
                        "representative_face_quality": representative.attributes.get(
                            "face_quality"
                        ),
                        "track_quality": quality,
                        "sample_interval_ms": sample_interval_ms,
                        "association_distance": association_distance,
                        "active_speaker_evidence": {
                            "method": "sampled_normalized_mouth-corner_motion",
                            "normalization_delta": 0.03,
                            "advisory_only": True,
                            "human_confirmation_required": True,
                        },
                    },
                )
            )
        return output
