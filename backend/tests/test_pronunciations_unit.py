"""Pure coverage for deterministic pronunciation resolution."""

from studio.services import pronunciations


def _entry(
    entry_id: str,
    phrase: str,
    replacement: str,
    *,
    alphabet: str = "alias",
    language: str = "en",
    case_sensitive: bool = False,
) -> dict:
    return {
        "id": entry_id,
        "phrase": phrase,
        "pronunciation": replacement,
        "alphabet": alphabet,
        "language": language,
        "case_sensitive": case_sensitive,
        "revision": 1,
    }


def _snapshot(*entries: dict, revision: int = 1) -> dict:
    return pronunciations.dictionary_snapshot(
        project_id="11111111-1111-1111-1111-111111111111",
        revision=revision,
        entries=entries,
    )


def test_leftmost_longest_resolution_and_word_boundaries():
    snapshot = _snapshot(
        _entry("a", "Acme", "ACK-me"),
        _entry("b", "Acme Labs", "ACK-me Labs"),
        _entry("c", "Ann", "Anne"),
    )

    resolved, evidence = pronunciations.resolve(
        "Acme Labs hired Ann, not Annette, from Acme.",
        language="en-US",
        snapshot=snapshot,
    )

    assert resolved == "ACK-me Labs hired Anne, not Annette, from ACK-me."
    assert evidence["matched_entry_ids"] == ["a", "b", "c"]
    assert evidence["match_count"] == 3
    assert {item["id"]: item["occurrences"] for item in evidence["matched_entries"]} == {
        "a": 1,
        "b": 1,
        "c": 1,
    }


def test_language_specific_and_case_sensitive_entries_win_deterministically():
    snapshot = _snapshot(
        _entry("und", "Studio", "generic", language="und"),
        _entry("en", "Studio", "English", language="en"),
        _entry(
            "exact",
            "Studio",
            "American",
            language="en-us",
            case_sensitive=True,
        ),
    )

    resolved, evidence = pronunciations.resolve(
        "Studio studio",
        language="EN_us",
        snapshot=snapshot,
    )

    assert resolved == "American English"
    assert evidence["matched_entry_ids"] == ["en", "exact"]


def test_phoneme_hints_are_not_written_into_text_and_capability_is_explicit():
    snapshot = _snapshot(
        _entry("ipa", "Savill", "ˈsævɪl", alphabet="ipa"),
        _entry("arpa", "API", "EY P IY AY", alphabet="arpabet"),
    )
    resolved, evidence = pronunciations.resolve(
        "Savill API",
        language="en",
        snapshot=snapshot,
    )

    assert resolved == "Savill API"
    provider = pronunciations.provider_resolution(evidence, {"ipa"})
    assert provider["applied_phoneme_entry_ids"] == ["ipa"]
    assert provider["unapplied_phoneme_entry_ids"] == ["arpa"]
    assert pronunciations.provider_hints(provider, {"ipa"}) == [
        {
            "entry_id": "ipa",
            "phrase": "Savill",
            "pronunciation": "ˈsævɪl",
            "alphabet": "ipa",
            "language": "en",
        }
    ]


def test_fingerprint_is_order_independent_and_revision_sensitive():
    first = _entry("a", "One", "Won")
    second = _entry("b", "Two", "Too")
    left = _snapshot(first, second, revision=7)
    right = _snapshot(second, first, revision=7)
    changed = _snapshot(first, second, revision=8)

    assert left["fingerprint"] == right["fingerprint"]
    assert left["fingerprint"] != changed["fingerprint"]


def test_normalization_rejects_controls_and_invalid_language():
    assert pronunciations.clean_phrase(
        "  Identity   Media  ",
        case_sensitive=False,
    ) == ("Identity Media", "identity media")
    assert pronunciations.normalize_language("pt_BR") == "pt-br"

    for value in ("en--us", "english", "e"):
        try:
            pronunciations.normalize_language(value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{value!r} should be rejected")
