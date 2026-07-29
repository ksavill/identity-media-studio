import uuid

import pytest

from studio.services.interchange import (
    InterchangeError,
    export_cmx3600,
    export_fcpxml,
    frame_to_timecode,
    import_cmx3600,
    import_fcpxml,
    timecode_to_frame,
)


def _snapshot():
    return {
        "schema_version": 2,
        "frame_rate_num": 30000,
        "frame_rate_den": 1001,
        "tracks": [
            {
                "kind": "video",
                "name": "Video 1",
                "clips": [
                    {
                        "id": str(uuid.uuid4()),
                        "media_file_id": str(uuid.uuid4()),
                        "name": 'Opening "hero"',
                        "source_start_frame": 30,
                        "source_end_frame": 90,
                        "timeline_start_frame": 0,
                        "enabled": True,
                        "effects": [],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "transition_out": {"type": "cut", "duration_ms": 0},
                    },
                    {
                        "id": str(uuid.uuid4()),
                        "media_file_id": str(uuid.uuid4()),
                        "name": "Closing",
                        "source_start_frame": 300,
                        "source_end_frame": 330,
                        "timeline_start_frame": 90,
                        "enabled": True,
                        "effects": [],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "transition_out": {"type": "cut", "duration_ms": 0},
                    },
                ],
            }
        ],
    }


def test_cmx3600_round_trip_preserves_frames_media_and_gap():
    snapshot = _snapshot()
    document = export_cmx3600(
        snapshot,
        title="Fractional sequence",
        frame_rate_num=30000,
        frame_rate_den=1001,
    )
    clips = import_cmx3600(
        document,
        frame_rate_num=30000,
        frame_rate_den=1001,
    )

    assert [clip["source_start_frame"] for clip in clips] == [30, 300]
    assert [clip["source_end_frame"] for clip in clips] == [90, 330]
    assert [clip["timeline_start_frame"] for clip in clips] == [0, 90]
    assert [clip["media_file_id"] for clip in clips] == [
        clip["media_file_id"] for clip in snapshot["tracks"][0]["clips"]
    ]
    assert clips[0]["name"] == 'Opening "hero"'


def test_non_drop_timecode_is_an_exact_frame_index():
    timecode = frame_to_timecode(
        107_892,
        frame_rate_num=30000,
        frame_rate_den=1001,
    )
    assert (
        timecode_to_frame(
            timecode,
            frame_rate_num=30000,
            frame_rate_den=1001,
        )
        == 107_892
    )


def test_cmx3600_rejects_mismatch_and_unsupported_transition():
    snapshot = _snapshot()
    snapshot["tracks"][0]["clips"][0]["transition_in"]["type"] = "dissolve"
    with pytest.raises(InterchangeError, match="cuts only"):
        export_cmx3600(
            snapshot,
            title="Unsupported",
            frame_rate_num=30000,
            frame_rate_den=1001,
        )
    document = "\n".join(
        [
            "TITLE: Wrong rate",
            "FCM: NON-DROP FRAME",
            "* IMS FRAME RATE: 25/1",
        ]
    )
    with pytest.raises(InterchangeError, match="does not match"):
        import_cmx3600(
            document,
            frame_rate_num=24,
            frame_rate_den=1,
        )


def test_fcpxml_round_trip_preserves_fractional_rate_frames_ids_and_gaps():
    snapshot = _snapshot()
    media_names = {
        clip["media_file_id"]: f"Source {index}.mov"
        for index, clip in enumerate(snapshot["tracks"][0]["clips"], start=1)
    }
    document = export_fcpxml(
        snapshot,
        title="Final Cut handoff",
        frame_rate_num=30000,
        frame_rate_den=1001,
        width=1920,
        height=1080,
        media_names=media_names,
    )
    assert '<fcpxml version="1.10">' in document
    assert 'frameDuration="1001/30000s"' in document
    assert "file:///IMS_RELINK/" in document
    clips = import_fcpxml(
        document,
        frame_rate_num=30000,
        frame_rate_den=1001,
    )

    assert [clip["source_start_frame"] for clip in clips] == [30, 300]
    assert [clip["source_end_frame"] for clip in clips] == [90, 330]
    assert [clip["timeline_start_frame"] for clip in clips] == [0, 90]
    assert [clip["id"] for clip in clips] == [clip["id"] for clip in snapshot["tracks"][0]["clips"]]
    assert [clip["media_file_id"] for clip in clips] == [
        clip["media_file_id"] for clip in snapshot["tracks"][0]["clips"]
    ]


def test_fcpxml_requires_explicit_mapping_for_external_assets_and_rejects_off_grid_time():
    media_id = str(uuid.uuid4())
    document = """<?xml version="1.0" encoding="UTF-8"?>
<fcpxml version="1.10">
  <resources>
    <format id="r1" frameDuration="1/24s" width="1920" height="1080"/>
    <asset id="r2" name="External.mov" start="0s" duration="2s" format="r1">
      <media-rep kind="original-media" src="file:///Volumes/Media/External.mov"/>
    </asset>
  </resources>
  <library><event name="Imported"><project name="External">
    <sequence format="r1" duration="2s"><spine>
      <asset-clip ref="r2" name="Mapped" offset="0s" start="0s" duration="2s"/>
    </spine></sequence>
  </project></event></library>
</fcpxml>
"""
    with pytest.raises(InterchangeError, match="explicit source map"):
        import_fcpxml(document, frame_rate_num=24, frame_rate_den=1)
    clips = import_fcpxml(
        document,
        frame_rate_num=24,
        frame_rate_den=1,
        source_map={"r2": media_id},
    )
    assert clips[0]["media_file_id"] == media_id
    assert clips[0]["source_end_frame"] == 48

    off_grid = document.replace(
        'offset="0s" start="0s" duration="2s"',
        'offset="0s" start="0s" duration="1/100s"',
    )
    with pytest.raises(InterchangeError, match="frame grid"):
        import_fcpxml(
            off_grid,
            frame_rate_num=24,
            frame_rate_den=1,
            source_map={"r2": media_id},
        )


def test_fcpxml_rejects_entity_expansion():
    document = """<?xml version="1.0"?>
<!DOCTYPE fcpxml [<!ENTITY source SYSTEM "file:///etc/passwd">]>
<fcpxml version="1.10"><resources/><library><event name="x"><project name="x">
<sequence duration="1s"><spine><asset-clip name="&source;"/></spine></sequence>
</project></event></library></fcpxml>
"""
    with pytest.raises(InterchangeError, match="safe, well-formed XML"):
        import_fcpxml(document, frame_rate_num=24, frame_rate_den=1)
