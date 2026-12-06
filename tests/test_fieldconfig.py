"""Tests for fieldconfig.py — emptiness, junk, provenance, media refs."""

from __future__ import annotations

from mining_fixer.fieldconfig import (
    has_media_ref,
    image_files,
    is_blob_source,
    is_empty,
    is_junk_value,
    looks_yomitan_gloss,
    sound_files,
)


def test_is_empty_raw_rule():
    assert is_empty("")
    assert is_empty("   ")
    assert is_empty("\n ")
    # markup-only content occupies the field: never overwritten
    assert not is_empty("<hr>")
    assert not is_empty("<br>")
    assert not is_empty("&nbsp;")


def test_junk_separators_and_media_only():
    assert is_junk_value("<hr>")
    assert is_junk_value("<br><br>")
    assert is_junk_value(" [sound:a.webm] ")
    assert is_junk_value(" <img src=a.jpeg> ")


def test_junk_placeholders_and_attribution():
    assert is_junk_value("—")
    assert is_junk_value("???")
    assert is_junk_value("(大辞林 第四版)")  # attribution only
    assert not is_junk_value("(大辞林 第四版) しんさつ【診察】医者が病人を調べること。")


def test_junk_doubled_reading_pitch_artifact():
    assert is_junk_value("しんさつしつしんさつしつ", reading="しんさつしつ")
    assert is_junk_value("しんさつ", reading="しんさつ")
    assert not is_junk_value("しんさつしつ", reading="しんさつ")


def test_junk_definition_equal_to_expression():
    assert is_junk_value("診察", expression="診察")
    assert not is_junk_value("診察すること", expression="診察")


def test_yomitan_provenance_requires_gloss_text():
    # markup-only scaffolding is NOT provenance
    assert not looks_yomitan_gloss('.yomitan-glossary ul[data-sc-content="glossary"] > li')
    # attribution + real gloss text is
    assert looks_yomitan_gloss(
        "(大辞林 第四版) しんさつ【診察】医者が病人の体を調べること。"
        '.yomitan-glossary [data-dictionary="大辞林 第四版"]'
    )
    assert not looks_yomitan_gloss("plain text without markup")


def test_blob_source():
    assert is_blob_source(
        "asbplayerhttps://app.asbplayer.dev/?video=blob%3Ahttps%3A%2F%2Fapp.asbplayer.dev%2F4311f"
    )
    assert not is_blob_source("Dr. Rintaro Episode 6.mp4 (20m19s)")


def test_media_ref_extraction():
    v = ' [sound:asbp_x.webm] <img src="asbp_y.jpeg"> '
    assert sound_files(v) == ["asbp_x.webm"]
    assert image_files(v) == ["asbp_y.jpeg"]
    assert has_media_ref(v)
    assert not has_media_ref("plain")


def test_image_file_name_with_an_apostrophe_is_read_whole():
    # The author's card 1729121583244: a Yomitan picture named after the show.
    v = '<img src="The_Ancient_Magus\'_Bride_647203_6waLQOa0.webp">'
    assert image_files(v) == ["The_Ancient_Magus'_Bride_647203_6waLQOa0.webp"]


def test_media_existence_checker_is_pure_and_caches(tmp_path):
    """The probe lives in the pure core and stats each file at most once.

    ``collection_io`` used to own it; the headless audit scripts import it
    from here now, so it must not drag Anki in. Caching is what stops a run
    from restating the same clip on every re-plan.
    """
    from mining_fixer.fieldconfig import MediaExistenceChecker

    present = tmp_path / "clip.webm"
    present.write_bytes(b"")
    checker = MediaExistenceChecker(tmp_path)
    assert checker.exists("clip.webm") is True
    # A cached hit survives the file disappearing: no second stat happened.
    present.unlink()
    assert checker.exists("clip.webm") is True
    assert checker.exists("missing.webm") is False
    # No media directory known: never drop a fill over an unknown answer.
    assert MediaExistenceChecker(None).exists("anything.webm") is True
