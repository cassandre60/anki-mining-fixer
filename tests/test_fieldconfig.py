"""Tests for fieldconfig.py — emptiness, junk, provenance, media refs."""

from __future__ import annotations

from mining_fixer.fieldconfig import (
    MediaExistenceChecker,
    _is_multiplied_reading,
    _only_media_refs,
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


def test_only_media_refs_requires_media_only_content():
    assert _only_media_refs(" [sound:a.webm] ")
    assert _only_media_refs(' <img src="a.jpg"> ')
    assert not _only_media_refs("text [sound:a.webm]")
    assert not _only_media_refs("plain")


def test_junk_empty_whitespace_and_license_boundaries():
    assert is_junk_value("")
    assert is_junk_value("   ")
    assert is_junk_value("©" + "a" * 118)  # 119 chars: licensed short text
    assert not is_junk_value("©" + "a" * 119)  # 120 is allowed
    assert not is_junk_value("ordinary gloss text")
    assert not is_junk_value("text [sound:a.webm]")  # media embedded in text is content


def test_multiplied_reading_boundaries():
    assert _is_multiplied_reading("しんさつ", "しんさつ")
    assert _is_multiplied_reading("しんさつしんさつ", "しんさつ")
    assert _is_multiplied_reading("しん さつしん さつ", "しん さつ")
    assert _is_multiplied_reading("abcdabcd", "ab cd")
    assert not _is_multiplied_reading("<br>", "しんさつ")
    assert not _is_multiplied_reading("しんさつ", " ")
    assert not _is_multiplied_reading("しんさつしつ", "しんさつ")


def test_yomitan_gloss_boundary_characters_and_short_glosses():
    for marker in (".yomitan-glossary", ".data-dictionary"):
        assert looks_yomitan_gloss(f"{marker} gloss")
    assert looks_yomitan_gloss(".yomitan-glossary abcd")  # length-4 latin gloss
    assert not looks_yomitan_gloss(".yomitan-glossary abc")
    for char in ("\u3040", "\u30ff", "\u4e00", "\u9fff"):
        assert looks_yomitan_gloss(f".yomitan-glossary {char}"), repr(char)
    assert looks_yomitan_gloss(".yomitan-glossary あ")


def test_yomitan_gloss_upper_katakana_boundary_is_cjk(monkeypatch):
    # U+30FF is compatibility-normalized by strip_renderable in real text;
    # pin the inclusive upper boundary directly against the same module the
    # test patches (test_addon_load re-imports the package after collection).
    from mining_fixer import fieldconfig as fieldconfig_module

    monkeypatch.setattr(fieldconfig_module, "strip_renderable", lambda _text: "\u30ff")
    assert fieldconfig_module.looks_yomitan_gloss(".yomitan-glossary placeholder")


def test_image_files_reads_double_single_and_unquoted_src():
    assert image_files('<img src="double.jpg">') == ["double.jpg"]
    assert image_files("<img src='single.jpg'>") == ["single.jpg"]
    assert image_files("<img src=bare.jpg>") == ["bare.jpg"]
    assert image_files("<img src='   spaced.jpg   '>") == ["spaced.jpg"]


def test_media_checker_handles_empty_filename_and_stat_failure(tmp_path, monkeypatch):
    checker = MediaExistenceChecker(tmp_path / "missing")
    assert checker.exists("") is True

    def boom(_path):
        raise OSError("stat failed")

    monkeypatch.setattr("os.path.exists", boom)
    assert MediaExistenceChecker(tmp_path).exists("clip.webm") is True
