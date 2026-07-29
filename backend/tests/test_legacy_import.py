import json

from studio.services.legacy_import import parse_v2_rttm, parse_v3_transcript, resolve_file_uri


def test_parse_v2_rttm_preserves_mapping_and_distributes_transcript(tmp_path):
    project = tmp_path / "project"
    rttm_dir = project / "diarized_audio"
    transcript_dir = project / "transcriptions" / "meeting"
    rttm_dir.mkdir(parents=True)
    transcript_dir.mkdir(parents=True)
    (project / "global_speaker_mapping.json").write_text(
        json.dumps({"meeting.rttm::SPEAKER_00": "speaker_0"}), encoding="utf-8"
    )
    (project / "speaker_metadata.json").write_text(
        json.dumps({"speaker_0": {"custom_name": "Alice"}}), encoding="utf-8"
    )
    rttm = rttm_dir / "meeting.rttm"
    rttm.write_text(
        "SPEAKER meeting 1 0.000 1.000 <NA> <NA> SPEAKER_00 <NA> <NA>\n"
        "SPEAKER meeting 1 1.000 2.000 <NA> <NA> SPEAKER_00 <NA> <NA>\n"
        "SPEAKER meeting 1 3.000 1.000 <NA> <NA> SPEAKER_01 <NA> <NA>\n",
        encoding="utf-8",
    )
    (transcript_dir / "speaker_0.txt").write_text("one two three four five six", encoding="utf-8")

    drafts = parse_v2_rttm(project, rttm)

    assert [draft.speaker_label for draft in drafts] == [
        "Alice",
        "Alice",
        "meeting::SPEAKER_01",
    ]
    assert " ".join(draft.text or "" for draft in drafts[:2]).split() == [
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
    ]


def test_parse_v3_transcript_and_file_uri(tmp_path):
    transcript = tmp_path / "transcript.json"
    transcript.write_text(
        json.dumps(
            {
                "segments": [
                    {"start": 0.25, "end": 1.5, "speaker": "SPEAKER_00", "text": "hello"},
                    {"start_ms": 1500, "end_ms": 2250, "display_name": "Bob", "text": "there"},
                ]
            }
        ),
        encoding="utf-8",
    )

    drafts = parse_v3_transcript(transcript, "call")

    assert (drafts[0].start_ms, drafts[0].end_ms, drafts[0].speaker_label) == (
        250,
        1500,
        "call::SPEAKER_00",
    )
    assert drafts[1].speaker_label == "Bob"
    audio = tmp_path / "audio.wav"
    audio.touch()
    assert resolve_file_uri(audio.as_uri()) == audio.resolve()
    assert (
        resolve_file_uri("relative/audio.wav", tmp_path)
        == (tmp_path / "relative/audio.wav").resolve()
    )
