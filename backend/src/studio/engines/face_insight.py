"""Optional local InsightFace detector and embedding adapter."""

import os
from pathlib import Path

import numpy as np

from studio.engines.base import (
    DetectionDraft,
    DetectionEngine,
    EngineStatus,
    Secrets,
    TrackDraft,
    TrackingEngine,
    module_missing,
)
from studio.services.face_quality import aggregate_track_quality, assess_face_quality


def model_root(params: dict) -> Path:
    configured = params.get("model_root") or os.environ.get("STUDIO_INSIGHTFACE_MODEL_DIR")
    root = Path(str(configured)).expanduser() if configured else Path.home() / ".insightface"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


class InsightFaceDetection(DetectionEngine):
    id = "insightface-face"
    display_name = "InsightFace face detection and embedding"
    version = "buffalo_l-v2"
    description = (
        "Local face detection, landmarks, quality evidence, and normalized face "
        "embeddings. Requires operator evaluation before routing."
    )
    setup = [
        "Install the photo-ai backend extra.",
        "Allow the first worker run to download the InsightFace buffalo_l model pack.",
        "Use only for non-commercial research unless the buffalo_l weights are separately licensed.",
        "Create and review task-quality, cohort, false-match, bias, and spoofing evaluations.",
    ]
    license = (
        "InsightFace code: MIT; auto-downloaded buffalo_l weights: "
        "non-commercial research unless separately licensed"
    )
    limitations = [
        "Face recognition accuracy varies by image quality and demographic cohort.",
        "Spoof and manipulation checks require separate evaluated evidence.",
        "The bundled buffalo_l weights are not a commercial-use default.",
    ]

    def status(self, secrets: Secrets) -> EngineStatus:
        del secrets
        missing = [name for name in ("insightface", "cv2", "onnxruntime") if module_missing(name)]
        if missing:
            return EngineStatus(
                available=False,
                reason=f"missing optional modules: {', '.join(missing)}",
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
        from insightface.app import FaceAnalysis

        providers = params.get("execution_providers") or ["CPUExecutionProvider"]
        image = cv2.imdecode(np.fromfile(media, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise RuntimeError("InsightFace could not decode the image")
        height, width = image.shape[:2]
        detection_size = int(params.get("detection_size", 640))
        app = FaceAnalysis(
            name=str(params.get("model_pack", "buffalo_l")),
            root=str(model_root(params)),
            providers=providers,
        )
        app.prepare(ctx_id=-1, det_size=(detection_size, detection_size))
        rows: list[DetectionDraft] = []
        for face in app.get(image):
            raw_bbox = [float(value) for value in face.bbox]
            landmarks = np.asarray(face.kps).tolist() if face.kps is not None else []
            pose = np.asarray(face.pose).tolist() if getattr(face, "pose", None) is not None else []
            detection_confidence = float(face.det_score)
            quality_evidence = assess_face_quality(
                image,
                raw_bbox,
                detection_confidence=detection_confidence,
                landmarks=landmarks,
                pose=pose,
            )
            x1, y1, x2, y2 = raw_bbox
            x1, y1 = max(0.0, x1), max(0.0, y1)
            x2, y2 = min(float(width), x2), min(float(height), y2)
            box_width, box_height = max(1.0, x2 - x1), max(1.0, y2 - y1)
            normalized_embedding = np.asarray(face.normed_embedding, dtype=np.float32)
            rows.append(
                DetectionDraft(
                    start_ms=None,
                    end_ms=None,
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
                    confidence=detection_confidence,
                    attributes={
                        "embedding": normalized_embedding.tolist(),
                        "embedding_model": InsightFaceDetection.id,
                        "embedding_version": InsightFaceDetection.version,
                        "quality_score": quality_evidence["quality_score"],
                        "face_quality": quality_evidence,
                        "area_ratio": quality_evidence["measurements"]["area_ratio"],
                        "landmarks": landmarks,
                        "pose": pose,
                        "age": (int(face.age) if getattr(face, "age", None) is not None else None),
                        "gender": (
                            int(face.gender) if getattr(face, "gender", None) is not None else None
                        ),
                    },
                )
            )
        return rows


class InsightFaceTracking(TrackingEngine):
    id = "insightface-track"
    display_name = "InsightFace sampled face tracking"
    version = "buffalo_l-track-v2"
    description = (
        "Local sampled face tracking with normalized embeddings and representative "
        "track evidence. Requires operator evaluation before routing."
    )
    setup = InsightFaceDetection.setup
    license = InsightFaceDetection.license
    limitations = [
        *InsightFaceDetection.limitations,
        "Sampling can miss very short appearances.",
        "Cosine association is a baseline tracker and must be evaluated on target footage.",
    ]

    def status(self, secrets: Secrets) -> EngineStatus:
        return InsightFaceDetection().status(secrets)

    def track(
        self,
        video: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[TrackDraft]:
        del secrets
        import cv2
        from insightface.app import FaceAnalysis

        providers = params.get("execution_providers") or ["CPUExecutionProvider"]
        sample_interval_ms = max(100, int(params.get("sample_interval_ms", 500)))
        maximum_gap_ms = max(
            sample_interval_ms,
            int(params.get("maximum_track_gap_ms", 1500)),
        )
        association_distance = float(params.get("association_distance", 0.4))
        detection_size = int(params.get("detection_size", 640))
        app = FaceAnalysis(
            name=str(params.get("model_pack", "buffalo_l")),
            root=str(model_root(params)),
            providers=providers,
        )
        app.prepare(ctx_id=-1, det_size=(detection_size, detection_size))
        capture = cv2.VideoCapture(str(video))
        if not capture.isOpened():
            raise RuntimeError("InsightFace could not open the video")
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 25.0)
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration_ms = round(frame_count / max(fps, 0.001) * 1000)
        tracks: list[dict] = []
        try:
            time_ms = 0
            while time_ms <= duration_ms:
                capture.set(cv2.CAP_PROP_POS_MSEC, time_ms)
                ok, frame = capture.read()
                if not ok:
                    time_ms += sample_interval_ms
                    continue
                height, width = frame.shape[:2]
                detections = []
                for face in app.get(frame):
                    embedding = np.asarray(face.normed_embedding, dtype=np.float32)
                    raw_bbox = [float(value) for value in face.bbox]
                    landmarks = np.asarray(face.kps).tolist() if face.kps is not None else []
                    pose = (
                        np.asarray(face.pose).tolist()
                        if getattr(face, "pose", None) is not None
                        else []
                    )
                    detection_confidence = float(face.det_score)
                    quality_evidence = assess_face_quality(
                        frame,
                        raw_bbox,
                        detection_confidence=detection_confidence,
                        landmarks=landmarks,
                        pose=pose,
                    )
                    x1, y1, x2, y2 = raw_bbox
                    x1, y1 = max(0.0, x1), max(0.0, y1)
                    x2, y2 = min(float(width), x2), min(float(height), y2)
                    box_width = max(1.0, x2 - x1)
                    box_height = max(1.0, y2 - y1)
                    detections.append(
                        (
                            embedding,
                            DetectionDraft(
                                start_ms=time_ms,
                                end_ms=min(duration_ms, time_ms + sample_interval_ms),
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
                                confidence=detection_confidence,
                                attributes={
                                    "quality_score": quality_evidence["quality_score"],
                                    "face_quality": quality_evidence,
                                    "area_ratio": quality_evidence["measurements"]["area_ratio"],
                                    "landmarks": landmarks,
                                    "pose": pose,
                                    "mouth_width_ratio": (
                                        float(
                                            np.linalg.norm(
                                                np.asarray(landmarks[3], dtype=np.float32)
                                                - np.asarray(landmarks[4], dtype=np.float32)
                                            )
                                            / box_width
                                        )
                                        if len(landmarks) >= 5
                                        else None
                                    ),
                                },
                            ),
                        )
                    )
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
                            if current_mouth_width is not None and previous_mouth_width is not None
                            else None
                        )
                        track["detections"].append(detection)
                        track["embeddings"].append(embedding)
                        mean = np.mean(track["embeddings"], axis=0)
                        track["embedding"] = mean / max(
                            float(np.linalg.norm(mean)),
                            1e-12,
                        )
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
            track_quality = aggregate_track_quality(
                component_rows=[row.attributes.get("face_quality") or {} for row in detections],
                confidences=[float(row.confidence or 0.0) for row in detections],
                sample_times_ms=[int(row.start_ms or 0) for row in detections],
                start_ms=int(detections[0].start_ms or 0),
                end_ms=max(
                    int(detections[-1].end_ms or duration_ms),
                    int(detections[0].start_ms or 0) + 1,
                ),
                sample_interval_ms=sample_interval_ms,
            )
            output.append(
                TrackDraft(
                    start_ms=int(detections[0].start_ms or 0),
                    end_ms=max(
                        int(detections[-1].end_ms or duration_ms),
                        int(detections[0].start_ms or 0) + 1,
                    ),
                    observations=detections,
                    confidence=sum(float(row.confidence or 0.0) for row in detections)
                    / len(detections),
                    attributes={
                        "embedding": track["embedding"].tolist(),
                        "embedding_model": InsightFaceDetection.id,
                        "embedding_version": InsightFaceDetection.version,
                        "representative_time_ms": representative.start_ms,
                        "representative_region": representative.region,
                        "quality_score": track_quality["quality_score"],
                        "representative_quality_score": representative.attributes.get(
                            "quality_score"
                        ),
                        "representative_face_quality": representative.attributes.get(
                            "face_quality"
                        ),
                        "track_quality": track_quality,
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
