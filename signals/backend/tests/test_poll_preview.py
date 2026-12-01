"""Tests for tripwire/poller/preview.py: the Traces page's input/output previews."""

import json

from tripwire.poller.preview import PREVIEW_CHARS, preview


def test_preview_unwraps_a_json_string():
    assert preview('"Hello there"') == "Hello there"


def test_preview_puts_text_on_one_line():
    assert preview(json.dumps("First line\n\nSecond   line")) == "First line Second line"


def test_preview_shows_an_object_as_one_line_of_json():
    raw = json.dumps({"answer": "The Eye.", "sources": ["MAG 114"]})
    assert preview(raw) == '{"answer": "The Eye.", "sources": ["MAG 114"]}'


def test_preview_keeps_an_apps_field_order():
    assert preview('{"b": 1, "a": 2}') == '{"b": 1, "a": 2}'


def test_preview_shows_a_list_as_one_line_of_json():
    assert preview('[{"role": "user", "content": "hi"}]') == '[{"role": "user", "content": "hi"}]'


def test_preview_is_cut_to_preview_chars():
    assert preview(json.dumps("x" * 500)) == "x" * PREVIEW_CHARS


def test_preview_decodes_a_json_string_cut_short():
    assert preview('"Thanks for the help, I\\u2019ll be back to') == "Thanks for the help, I’ll be back to"


def test_preview_decodes_a_json_string_cut_inside_an_escape():
    assert preview('"Line one\\') == "Line one"
    assert preview('"Caf\\u00') == "Caf"


def test_preview_keeps_multi_byte_characters_whole():
    assert preview(json.dumps("vacuum—robotic 🏕️ trip", ensure_ascii=False)) == "vacuum—robotic 🏕️ trip"


def test_preview_shows_an_object_cut_short_as_its_text():
    assert preview('{"answer": "While Not!Sasha cert') == '{"answer": "While Not!Sasha cert'


def test_preview_shows_plain_text_that_isnt_json_as_is():
    assert preview("not json at all") == "not json at all"


def test_preview_is_none_for_nothing():
    assert preview(None) is None
    assert preview("") is None
    assert preview("null") is None
    assert preview('""') is None
    assert preview('"   "') is None
