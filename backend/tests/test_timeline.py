import pytest

from studio.services.timeline import (
    TimelineValidationError,
    captions_to_webvtt,
    compare_snapshots,
    frames_to_milliseconds,
    frames_to_seconds_text,
    milliseconds_to_frames,
    normalize_clip_effects,
    normalize_snapshot,
    renderable_clip_effects,
    scope_snapshot,
)


@pytest.mark.parametrize(
    ("frame_rate_num", "frame_rate_den", "milliseconds", "frames"),
    [
        (24, 1, 1000, 24),
        (25, 1, 1000, 25),
        (30000, 1001, 1001, 30),
    ],
)
def test_rational_frame_conversions(
    frame_rate_num,
    frame_rate_den,
    milliseconds,
    frames,
):
    assert milliseconds_to_frames(milliseconds, frame_rate_num, frame_rate_den) == frames
    converted = frames_to_milliseconds(frames, frame_rate_num, frame_rate_den)
    half_frame_ms = 500 * frame_rate_den / frame_rate_num
    assert abs(converted - milliseconds) <= half_frame_ms


def test_v1_snapshot_normalizes_to_frame_native_v2():
    snapshot = {
        "schema_version": 1,
        "tracks": [
            {
                "kind": "video",
                "name": "Video 1",
                "clips": [
                    {
                        "id": "clip-1",
                        "source_start_ms": 1001,
                        "source_end_ms": 2002,
                        "timeline_start_ms": 5005,
                    }
                ],
            }
        ],
    }

    normalized = normalize_snapshot(
        snapshot,
        frame_rate_num=30000,
        frame_rate_den=1001,
    )

    assert normalized["schema_version"] == 2
    assert normalized["frame_rate_num"] == 30000
    clip = normalized["tracks"][0]["clips"][0]
    assert clip["source_start_frame"] == 30
    assert clip["source_end_frame"] == 60
    assert clip["timeline_start_frame"] == 150
    assert "source_start_ms" not in clip
    assert snapshot["tracks"][0]["clips"][0]["source_start_ms"] == 1001


def test_frame_positions_are_authoritative_and_rate_is_bound():
    snapshot = {
        "schema_version": 2,
        "frame_rate_num": 25,
        "frame_rate_den": 1,
        "tracks": [
            {
                "kind": "video",
                "name": "Video 1",
                "clips": [
                    {
                        "id": "clip-1",
                        "source_start_frame": 10,
                        "source_end_frame": 20,
                        "timeline_start_frame": 30,
                        "source_start_ms": 999999,
                        "source_end_ms": 9999999,
                        "timeline_start_ms": 999999,
                    }
                ],
            }
        ],
    }

    normalized = normalize_snapshot(snapshot, frame_rate_num=25, frame_rate_den=1)
    assert normalized["tracks"][0]["clips"][0]["source_start_frame"] == 10
    assert "source_start_ms" not in normalized["tracks"][0]["clips"][0]
    with pytest.raises(TimelineValidationError, match="does not match"):
        normalize_snapshot(snapshot, frame_rate_num=24, frame_rate_den=1)


def test_primary_video_track_rejects_enabled_clip_overlaps():
    snapshot = {
        "schema_version": 2,
        "frame_rate_num": 25,
        "frame_rate_den": 1,
        "tracks": [
            {
                "kind": "video",
                "name": "Video 1",
                "clips": [
                    {
                        "id": "clip-1",
                        "source_start_frame": 0,
                        "source_end_frame": 50,
                        "timeline_start_frame": 0,
                    },
                    {
                        "id": "clip-2",
                        "source_start_frame": 0,
                        "source_end_frame": 25,
                        "timeline_start_frame": 49,
                    },
                ],
            }
        ],
    }

    with pytest.raises(TimelineValidationError, match="primary video clips overlap"):
        normalize_snapshot(snapshot, frame_rate_num=25, frame_rate_den=1)

    snapshot["tracks"][0]["clips"][1]["enabled"] = False
    normalized = normalize_snapshot(snapshot, frame_rate_num=25, frame_rate_den=1)
    assert normalized["tracks"][0]["clips"][1]["timeline_start_frame"] == 49


def test_timeline_comparison_reports_structured_frame_native_changes():
    before = {
        "tracks": [
            {
                "id": "track-1",
                "kind": "video",
                "name": "Video 1",
                "muted": False,
                "clips": [
                    {
                        "id": "clip-1",
                        "name": "Opening",
                        "source_start_frame": 0,
                        "source_end_frame": 25,
                        "timeline_start_frame": 0,
                    }
                ],
            }
        ],
        "captions": [],
        "markers": [],
        "comments": [],
        "safe_areas": {},
    }
    after = {
        **before,
        "tracks": [
            {
                **before["tracks"][0],
                "muted": True,
                "clips": [
                    {
                        **before["tracks"][0]["clips"][0],
                        "source_end_frame": 20,
                    },
                    {
                        "id": "clip-2",
                        "name": "Closing",
                        "source_start_frame": 0,
                        "source_end_frame": 10,
                        "timeline_start_frame": 20,
                    },
                ],
            }
        ],
        "captions": [
            {
                "id": "caption-1",
                "start_frame": 0,
                "end_frame": 10,
                "text": "Hello",
            }
        ],
    }

    comparison = compare_snapshots(before, after)

    assert comparison["change_count"] == 4
    assert comparison["added"] == 2
    assert comparison["modified"] == 2
    assert comparison["categories"] == {"caption": 1, "clip": 2, "track": 1}
    clip_change = next(
        change
        for change in comparison["changes"]
        if change["entity_id"] == "clip-1"
    )
    assert clip_change["track_id"] == "track-1"
    assert clip_change["fields"]["source_end_frame"] == {
        "before": 25,
        "after": 20,
    }


def test_fractional_rate_ffmpeg_timestamp_is_stable():
    assert frames_to_seconds_text(1001, 30000, 1001) == "33.400033333333"


def test_frame_bound_captions_render_safe_deterministic_webvtt():
    document = captions_to_webvtt(
        [
            {
                "id": "cue-2",
                "start_frame": 30,
                "end_frame": 60,
                "text": "Second <script>",
                "position": "top",
            },
            {
                "id": "cue-1",
                "start_frame": 0,
                "end_frame": 30,
                "text": "First & safe",
                "position": "bottom",
            },
        ],
        frame_rate_num=30000,
        frame_rate_den=1001,
    )

    assert document.startswith("WEBVTT\n\ncue-1\n00:00:00.000 --> 00:00:01.001")
    assert "First &amp; safe" in document
    assert "00:00:01.001 --> 00:00:02.002 line:0%" in document
    assert "Second &lt;script&gt;" in document


def test_visual_effects_are_bounded_and_canonical():
    effects = normalize_clip_effects(
        [
            {
                "type": "crop",
                "parameters": {
                    "left": "0.1",
                    "top": 0.2,
                    "width": 0.8,
                    "height": 0.7,
                },
                "enabled": True,
            },
            {
                "type": "pixelate",
                "parameters": {"block_size": 12.0},
                "enabled": True,
            },
            {
                "type": "title",
                "parameters": {
                    "text": "Identity\nMedia Studio",
                    "layout": "lower_third",
                    "size": 0.06,
                    "font_color": "#ffffff",
                    "background_color": "#18181b",
                    "background_opacity": 0.7,
                },
                "enabled": True,
            },
        ]
    )

    assert effects[0]["parameters"] == {
        "left": 0.1,
        "top": 0.2,
        "width": 0.8,
        "height": 0.7,
    }
    assert effects[1]["parameters"] == {"block_size": 12}
    assert effects[2]["parameters"] == {
        "text": "Identity\nMedia Studio",
        "layout": "lower_third",
        "size": 0.06,
        "font_color": "#FFFFFF",
        "background_color": "#18181B",
        "background_opacity": 0.7,
    }
    assert renderable_clip_effects(effects) == effects


def test_position_scale_rotation_transform_is_bounded_and_renderable():
    from studio.media.ffmpeg import _sequence_video_filter

    effect = normalize_clip_effects(
        [
            {
                "type": "transform",
                "parameters": {
                    "position_x": 0.5,
                    "position_y": -0.5,
                    "scale": 0.5,
                    "rotation_degrees": 15,
                },
                "enabled": True,
            }
        ]
    )[0]
    assert renderable_clip_effects([effect]) == [effect]
    graph = _sequence_video_filter(1920, 1080, "25/1", [effect])
    assert "scale=960:540:flags=lanczos" in graph
    assert "rotate=15*PI/180:ow=iw:oh=ih:c=black" in graph
    assert "pad=1920:1080:720:135:black" in graph


def test_speech_mute_is_source_frame_bound_and_renderable():
    effect = {
        "type": "speech_mute",
        "parameters": {
            "source_start_frame": 125,
            "source_end_frame": 150,
        },
        "enabled": True,
    }
    assert renderable_clip_effects([effect]) == [effect]
    with pytest.raises(TimelineValidationError, match="after"):
        normalize_clip_effects(
            [
                {
                    "type": "speech_mute",
                    "parameters": {
                        "source_start_frame": 150,
                        "source_end_frame": 125,
                    },
                }
            ]
        )


def test_speech_mute_ffmpeg_filter_is_clipped_to_the_rendered_source():
    from studio.media.ffmpeg import sequence_audio_filter

    graph = sequence_audio_filter(
        48_000,
        effects=[
            {
                "type": "speech_mute",
                "parameters": {
                    "source_start_frame": 75,
                    "source_end_frame": 150,
                },
                "enabled": True,
            }
        ],
        source_start_frame=100,
        source_end_frame=200,
        frame_rate_num=25,
        frame_rate_den=1,
    )
    assert graph == (
        "aresample=48000:async=1:first_pts=0,"
        "volume=0:enable='between(t,0.000000000000,2.000000000000)'"
    )


def test_clip_gain_and_frame_bound_fades_are_renderable():
    from studio.media.ffmpeg import sequence_audio_filter

    effects = normalize_clip_effects(
        [
            {
                "type": "volume",
                "parameters": {"gain_db": "-6"},
                "enabled": True,
            },
            {
                "type": "pan",
                "parameters": {"balance": 0.25},
                "enabled": True,
            },
            {
                "type": "fade",
                "parameters": {"in_frames": 10, "out_frames": 25},
                "enabled": True,
            },
        ]
    )
    assert effects[0]["parameters"] == {"gain_db": -6.0}
    assert effects[1]["parameters"] == {"balance": 0.25}
    assert effects[2]["parameters"] == {"in_frames": 10, "out_frames": 25}
    assert sequence_audio_filter(
        48_000,
        effects=effects,
        source_start_frame=100,
        source_end_frame=200,
        frame_rate_num=25,
        frame_rate_den=1,
    ) == (
        "aresample=48000:async=1:first_pts=0,"
        "volume=-6dB,"
        "stereotools=balance_out=0.25,"
        "afade=t=in:st=0:d=0.400000000000,"
        "afade=t=out:st=3.000000000000:d=1.000000000000"
    )


def test_clip_fades_must_fit_without_overlapping():
    snapshot = {
        "schema_version": 2,
        "frame_rate_num": 25,
        "frame_rate_den": 1,
        "tracks": [
            {
                "kind": "video",
                "clips": [
                    {
                        "id": "clip-1",
                        "source_start_frame": 0,
                        "source_end_frame": 25,
                        "timeline_start_frame": 0,
                        "effects": [
                            {
                                "type": "fade",
                                "parameters": {
                                    "in_frames": 13,
                                    "out_frames": 13,
                                },
                            }
                        ],
                    }
                ],
            }
        ],
    }
    with pytest.raises(TimelineValidationError, match="cannot overlap"):
        normalize_snapshot(snapshot, frame_rate_num=25, frame_rate_den=1)


def test_clip_and_chapter_scopes_rebase_exact_frame_ranges():
    snapshot = {
        "schema_version": 2,
        "frame_rate_num": 25,
        "frame_rate_den": 1,
        "tracks": [
            {
                "kind": "video",
                "name": "Video 1",
                "muted": False,
                "clips": [
                    {
                        "id": "clip-1",
                        "name": "Opening",
                        "source_start_frame": 0,
                        "source_end_frame": 20,
                        "timeline_start_frame": 0,
                    },
                    {
                        "id": "clip-2",
                        "name": "Closing",
                        "source_start_frame": 20,
                        "source_end_frame": 45,
                        "timeline_start_frame": 50,
                    },
                ],
            }
        ],
        "captions": [
            {"id": "caption-1", "start_frame": 5, "end_frame": 15, "text": "One"},
            {"id": "caption-2", "start_frame": 55, "end_frame": 70, "text": "Two"},
        ],
        "chapters": [
            {
                "id": "chapter-1",
                "title": "Main chapter",
                "start_frame": 10,
                "end_frame": 60,
            }
        ],
    }
    clip_snapshot, clip_scope = scope_snapshot(
        snapshot,
        scope_type="clip",
        scope_id="clip-2",
    )
    clip = clip_snapshot["tracks"][0]["clips"][0]
    assert clip_scope == {
        "type": "clip",
        "id": "clip-2",
        "label": "Closing",
        "source_start_frame": 50,
        "source_end_frame": 75,
        "duration_frames": 25,
    }
    assert clip["source_start_frame"] == 20
    assert clip["source_end_frame"] == 45
    assert clip["timeline_start_frame"] == 0
    assert clip_snapshot["captions"][0]["start_frame"] == 5

    chapter_snapshot, chapter_scope = scope_snapshot(
        snapshot,
        scope_type="chapter",
        scope_id="chapter-1",
    )
    chapter_clips = chapter_snapshot["tracks"][0]["clips"]
    assert chapter_scope["duration_frames"] == 50
    assert [
        (
            clip["source_start_frame"],
            clip["source_end_frame"],
            clip["timeline_start_frame"],
        )
        for clip in chapter_clips
    ] == [(10, 20, 0), (20, 30, 40)]
    assert chapter_snapshot["chapters"][0]["start_frame"] == 0
    assert chapter_snapshot["chapters"][0]["end_frame"] == 50


@pytest.mark.parametrize(
    "effect",
    [
        {
            "type": "crop",
            "parameters": {"left": 0.8, "top": 0, "width": 0.5, "height": 1},
        },
        {"type": "opacity", "parameters": {"value": float("nan")}},
        {"type": "blur", "parameters": {"radius": 1.5}},
        {"type": "pixelate", "parameters": {"block_size": 65}},
        {
            "type": "transform",
            "parameters": {
                "position_x": 0,
                "position_y": 0,
                "scale": 4.1,
                "rotation_degrees": 0,
            },
        },
        {
            "type": "title",
            "parameters": {
                "text": "Unsafe",
                "layout": "lower_third",
                "size": 0.06,
                "font_color": "white",
                "background_color": "#000000",
                "background_opacity": 0.7,
            },
        },
    ],
)
def test_visual_effects_reject_unsafe_parameters(effect):
    with pytest.raises(TimelineValidationError):
        normalize_clip_effects([effect])


def test_renderer_rejects_an_enabled_unimplemented_effect():
    with pytest.raises(TimelineValidationError, match="speed"):
        renderable_clip_effects([{"type": "speed", "parameters": {"factor": 2}, "enabled": True}])


def test_title_effect_rejects_oversized_layout_text():
    with pytest.raises(TimelineValidationError, match="two lines"):
        normalize_clip_effects(
            [
                {
                    "type": "title",
                    "parameters": {
                        "text": "one\ntwo\nthree",
                        "layout": "title",
                        "size": 0.08,
                        "font_color": "#FFFFFF",
                        "background_color": "#000000",
                        "background_opacity": 0.5,
                    },
                }
            ]
        )
