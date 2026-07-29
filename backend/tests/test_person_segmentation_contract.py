from pathlib import Path

from studio.engines.base import (
    EngineTask,
    MaskKeyframeDraft,
    PersonMaskTrackDraft,
    PersonSegmentationEngine,
)
from studio.engines.registry import build_default_registry
from studio.services.provider_routing import evaluation_requirement


class ContractPersonSegmentation(PersonSegmentationEngine):
    id = "contract-person-segmentation"
    display_name = "Contract person segmentation"

    def segment_people(self, video: Path, params: dict, secrets: dict):
        del video, params, secrets
        return [
            PersonMaskTrackDraft(
                start_ms=0,
                end_ms=500,
                keyframes=[
                    MaskKeyframeDraft(
                        start_ms=0,
                        end_ms=500,
                        bounds={
                            "x": 0.1,
                            "y": 0.1,
                            "width": 0.5,
                            "height": 0.8,
                        },
                        encoding="normalized_polygon",
                        mask={"points": [[0.1, 0.1], [0.6, 0.1], [0.6, 0.9], [0.1, 0.9]]},
                        confidence=0.9,
                    )
                ],
            )
        ]


def test_person_segmentation_contract_is_distinct_from_face_tracking(tmp_path):
    engine = ContractPersonSegmentation()

    tracks = engine.segment_people(tmp_path / "video.mp4", {}, {})

    assert engine.task == EngineTask.PERSON_SEGMENTATION
    assert engine.supported_mask_encodings == {"normalized_polygon", "coco_rle"}
    assert tracks[0].keyframes[0].encoding == "normalized_polygon"


def test_production_registry_does_not_claim_person_segmentation():
    assert build_default_registry().for_task(EngineTask.PERSON_SEGMENTATION) == []


def test_person_segmentation_has_release_evidence_requirements():
    requirement = evaluation_requirement("person_segmentation")

    assert {
        "mask_iou",
        "boundary_f_score",
        "temporal_consistency",
        "latency_ms_p95",
        "peak_memory_mb",
    } <= set(requirement["required_metrics"])
    assert requirement["requires_calibration"] is True
    assert requirement["minimum_human_reviewers"] == 2
