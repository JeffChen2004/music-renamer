"""Pure contracts: no GUI, settings stores, file fixtures, or mutation."""

import json
from dataclasses import FrozenInstanceError, replace

import pytest

from music_renamer_core import (
    BUILTIN_NAMING_TEMPLATES, DOWNLOADER_TEMPLATE_ID, MUSIC_RENAMER_TEMPLATE_ID,
    ArtistAliasNormalizer, ArtistAliasRule, FilenameTemplate, MissingTemplateValueError,
    LegacyNamingConversion, LegacyNamingSource, NamingLibrary, NamingLibraryError, TemplateDefinition,
    TitleCleanupRule, TitleCleanupRuleKind, TrackMetadata,
    convert_legacy_naming_settings, parse_naming_library, serialize_naming_library,
    validate_artist_alias_rules,
)


def definition(id="custom.song", name="Song", template="【{artist}】 {title}"):
    return TemplateDefinition(id, name, template)


def document():
    return json.loads(serialize_naming_library(NamingLibrary()))


def assert_error(code, action):
    with pytest.raises(NamingLibraryError) as caught:
        action()
    assert caught.value.code == code
    return caught.value


def test_immutable_and_stable_crud():
    library = NamingLibrary(revision=9).add_template(definition())
    for instance, field in [(library, "revision"), (library.templates[0], "id")]:
        with pytest.raises(FrozenInstanceError):
            setattr(instance, field, "changed")
    edited = library.edit_template("custom.song", display_name="New", template="{title}")
    assert edited.templates == (definition(name="New", template="{title}"),)
    assert edited.revision == 9
    assert library.templates == (definition(),)
    assert edited.delete_template("custom.song") == NamingLibrary(revision=9)


@pytest.mark.parametrize("target", [None, "", "bad id"])
@pytest.mark.parametrize("operation", ["copy", "edit", "delete"])
@pytest.mark.parametrize("custom_default", [False, True])
def test_crud_requires_explicit_valid_target(target, operation, custom_default):
    item = definition()
    library = NamingLibrary(templates=(item,))
    if custom_default:
        library = replace(library, default_template_id=item.id)
    actions = {
        "copy": lambda: library.copy_template(target, new_id="custom.copy", display_name="Copy"),
        "edit": lambda: library.edit_template(target, template="{title}"),
        "delete": lambda: library.delete_template(target),
    }
    error = assert_error("invalid_template_id", actions[operation])
    assert error.field == "template_id"
    assert library.templates == (item,)
    assert library.resolve_template(None).id == (item.id if custom_default else MUSIC_RENAMER_TEMPLATE_ID)


@pytest.mark.parametrize("library", [[], {}, None])
def test_conversion_constructor_rejects_invalid_library(library):
    error = assert_error("invalid_type", lambda: LegacyNamingConversion(library, "{}"))
    assert error.field == "library"


@pytest.mark.parametrize("retained", [{}, [], None, 1])
def test_conversion_constructor_rejects_non_string_retained_settings(retained):
    error = assert_error("invalid_type", lambda: LegacyNamingConversion(NamingLibrary(), retained))
    assert error.field == "retained_application_json"


def test_conversion_constructor_preserves_nested_immutability():
    library = NamingLibrary(
        artist_aliases=(ArtistAliasRule("Raw", "Target"),),
        title_cleanup_rules=(TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, " (official)"),),
        templates=(definition(),),
    )
    result = LegacyNamingConversion(library, '{"enabled": true}')
    assert result.library is library
    assert result.retained_application_json == '{"enabled": true}'
    for instance, field in [
        (result, "library"), (result, "retained_application_json"),
        (result.library, "revision"), (result.library.artist_aliases[0], "source"),
        (result.library.title_cleanup_rules[0], "text"), (result.library.templates[0], "template"),
    ]:
        with pytest.raises(FrozenInstanceError):
            setattr(instance, field, "changed")


@pytest.mark.parametrize("value", [True, False, -1, 2**63, 1.5, "0", None])
def test_invalid_revision(value):
    assert_error("invalid_revision", lambda: NamingLibrary(revision=value))


@pytest.mark.parametrize("value", [0, 2**63 - 1])
def test_valid_revision_boundaries(value):
    assert parse_naming_library(serialize_naming_library(NamingLibrary(revision=value))).revision == value


@pytest.mark.parametrize("value", [True, 0, 2, "1", None])
def test_invalid_schema(value):
    assert_error("unsupported_schema_version", lambda: NamingLibrary(schema_version=value))


@pytest.mark.parametrize("name", ["", " \t", None, 123])
def test_invalid_names(name):
    assert_error("invalid_text", lambda: definition(name=name))


@pytest.mark.parametrize("id", ["", "bad id", "⧸", None, 123, "x" * 129])
def test_invalid_ids(id):
    assert_error("invalid_template_id", lambda: definition(id=id))


@pytest.mark.parametrize("names", [("Song", "song"), ("Café", "Cafe\u0301"), ("Straße", "STRASSE")])
def test_duplicate_names_use_nfc_casefold(names):
    assert_error("duplicate_template_name", lambda: NamingLibrary(templates=(
        definition("one", names[0]), definition("two", names[1]))))


def test_names_not_trimmed_and_builtin_names_reserved():
    library = NamingLibrary(templates=(definition(name=" Song "),))
    assert library.templates[0].display_name == " Song "
    assert_error("duplicate_template_name", lambda: NamingLibrary(templates=(definition(name="music renamer"),)))
    assert_error("duplicate_template_id", lambda: NamingLibrary(templates=(definition(), definition(name="Other"))))


@pytest.mark.parametrize("field", ["artist_aliases", "title_cleanup_rules", "templates"])
def test_mutable_or_wrong_typed_collections_rejected(field):
    assert_error("invalid_type", lambda: NamingLibrary(**{field: []}))
    assert_error("invalid_type", lambda: NamingLibrary(**{field: (object(),)}))


@pytest.mark.parametrize("id", [MUSIC_RENAMER_TEMPLATE_ID, DOWNLOADER_TEMPLATE_ID, "builtin.fake"])
def test_builtin_spoofing(id):
    assert_error("protected_template", lambda: NamingLibrary(templates=(definition(id=id),)))


@pytest.mark.parametrize("item", BUILTIN_NAMING_TEMPLATES)
def test_builtin_logical_entries_protected_but_copyable(item):
    library = NamingLibrary()
    assert library.templates == ()
    assert library.resolve_template(item.id) is item
    assert_error("protected_template", lambda: library.edit_template(item.id, template="{title}"))
    assert_error("protected_template", lambda: library.edit_template(item.id, display_name="Changed"))
    assert_error("protected_template", lambda: library.delete_template(item.id))
    copied = library.copy_template(item.id, new_id="custom.copy", display_name="Copy")
    assert copied.templates == (TemplateDefinition("custom.copy", "Copy", item.template),)
    assert copied.resolve_template(item.id) is item
    assert json.loads(serialize_naming_library(copied))["templates"][0]["id"] == "custom.copy"


def test_default_selection_and_delete_semantics():
    library = NamingLibrary().add_template(definition())
    assert library.resolve_template().id == MUSIC_RENAMER_TEMPLATE_ID
    assert library.resolve_template(DOWNLOADER_TEMPLATE_ID).template == "{artist} - {title} [{youtube_id}]"
    assert library.resolve_template("custom.song").id == "custom.song"
    assert_error("missing_template", lambda: library.resolve_template("missing"))
    assert_error("missing_template", lambda: replace(library, default_template_id="missing"))
    library = replace(library, default_template_id="custom.song")
    assert_error("default_replacement_required", lambda: library.delete_template("custom.song"))
    assert_error("missing_template", lambda: library.delete_template("custom.song", replacement_default_id="custom.song"))
    assert library.delete_template("custom.song", replacement_default_id=DOWNLOADER_TEMPLATE_ID).resolve_template().id == DOWNLOADER_TEMPLATE_ID


def test_crud_revalidates_and_two_callers_can_select_independently():
    library = NamingLibrary().add_template(definition())
    renamer = library.resolve_template(MUSIC_RENAMER_TEMPLATE_ID)
    downloader = library.resolve_template(DOWNLOADER_TEMPLATE_ID)
    assert renamer.template == "{artist} - {title}"
    assert downloader.template == "{artist} - {title} [{youtube_id}]"
    assert library.default_template_id == MUSIC_RENAMER_TEMPLATE_ID
    assert_error("invalid_template", lambda: library.edit_template("custom.song", template="{bad}"))
    assert_error("duplicate_template_name", lambda: library.edit_template("custom.song", display_name="Downloader"))
    assert_error("duplicate_template_id", lambda: library.copy_template(MUSIC_RENAMER_TEMPLATE_ID, new_id="custom.song", display_name="Copy"))
    assert_error("unexpected_default_replacement", lambda: library.delete_template("custom.song", replacement_default_id=DOWNLOADER_TEMPLATE_ID))
    assert library.templates == (definition(),)


@pytest.mark.parametrize("template", ["{unknown}", "{title", "literal", "{title:>3}", "{title!r}", "{title.name}", "{title[0]}", "{% optional %}{title}{% endoptional %}"])
def test_core_validation_errors_preserved(template):
    error = assert_error("invalid_template", lambda: definition(template=template))
    assert error.issues


@pytest.mark.parametrize("template", ["【{artist}】 {title}", "{title}{% optional %} [{album}]{% endoptional %}", "{version}", "{{literal}} {title} []", "  {title}  "])
def test_syntax_and_literals_preserved(template):
    library = NamingLibrary(templates=(definition(template=template),))
    assert parse_naming_library(serialize_naming_library(library)) == library
    assert library.templates[0].template == template


def test_library_validation_does_not_render_required_metadata():
    library = NamingLibrary(templates=(definition(template="{album}"),))
    with pytest.raises(MissingTemplateValueError):
        FilenameTemplate(library.resolve_template("custom.song").template).render(TrackMetadata(title="Song"))
    assert FilenameTemplate("{title}{% optional %} [{album}]{% endoptional %}").render(TrackMetadata(title="Song")) == "Song"


@pytest.mark.parametrize("rules,code", [
    ((ArtistAliasRule("A", "B"), ArtistAliasRule("A", "C")), "duplicate_source"),
    ((ArtistAliasRule("A", "B"), ArtistAliasRule("B", "C")), "alias_chain"),
    ((ArtistAliasRule("A", "B"), ArtistAliasRule("B", "A")), "alias_cycle"),
    ((ArtistAliasRule("A", "A"),), "self_alias"),
])
def test_alias_semantics_reuse_core(rules, code):
    error = assert_error("invalid_artist_aliases", lambda: NamingLibrary(artist_aliases=rules))
    assert code in {issue.code for issue in error.issues}


@pytest.mark.parametrize("rules", [(ArtistAliasRule(" \t", "A"),), (ArtistAliasRule("A", " \t"),)])
def test_shared_whitespace_boundary_does_not_change_core(rules):
    assert validate_artist_alias_rules(rules).is_valid
    assert_error("invalid_text", lambda: NamingLibrary(artist_aliases=rules))


def test_alias_nfc_exact_duplicate_and_raw_roundtrip():
    rules = (ArtistAliasRule("Cafe\u0301", "Target"), ArtistAliasRule("Café", "Target"))
    library = NamingLibrary(artist_aliases=rules)
    assert parse_naming_library(serialize_naming_library(library)).artist_aliases == rules
    normalizer = ArtistAliasNormalizer(library.artist_aliases)
    assert normalizer.resolve(TrackMetadata(artist="Café")).effective_metadata.artist == "Target"
    assert normalizer.resolve(TrackMetadata(artist="CAFÉ")).effective_metadata.artist == "CAFÉ"


def test_cleanup_order_text_nfc_and_validation():
    rules = (TitleCleanupRule(TitleCleanupRuleKind.REMOVE_SUFFIX, " Café "),
             TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, " Cafe\u0301 "))
    library = NamingLibrary(title_cleanup_rules=rules)
    assert parse_naming_library(serialize_naming_library(library)).title_cleanup_rules == rules
    assert_error("invalid_title_cleanup_rules", lambda: NamingLibrary(title_cleanup_rules=(rules[0], rules[0])))
    same = tuple(TitleCleanupRule(kind, "same") for kind in TitleCleanupRuleKind)
    assert NamingLibrary(title_cleanup_rules=same).title_cleanup_rules == same


@pytest.mark.parametrize("text", ["", " \t"])
def test_empty_cleanup(text):
    assert_error("invalid_title_cleanup_rules", lambda: NamingLibrary(title_cleanup_rules=(TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, text),)))


@pytest.mark.parametrize("text,code", [
    ("{", "malformed_json"), ("[]", "invalid_type"),
    ('{"schema_version":1,"schema_version":1}', "duplicate_json_key"),
    ('{"a":{"x":1,"x":2}}', "duplicate_json_key"),
    ('{"a":NaN}', "malformed_json"), ('{"a":Infinity}', "malformed_json"),
])
def test_strict_json(text, code):
    assert_error(code, lambda: parse_naming_library(text))


@pytest.mark.parametrize("field,value,code", [
    ("selected_template_id", "x", "invalid_fields"),
    ("schema_version", 2, "unsupported_schema_version"),
    ("revision", True, "invalid_revision"),
    ("artist_aliases", {}, "invalid_type"),
    ("templates", None, "invalid_type"),
    ("default_template_id", "missing", "missing_template"),
])
def test_strict_root(field, value, code):
    data = document(); data[field] = value
    assert_error(code, lambda: parse_naming_library(json.dumps(data)))


@pytest.mark.parametrize("section,item", [
    ("artist_aliases", {"source":"A", "target":"B", "extra":1}),
    ("title_cleanup_rules", {"type":"remove_prefix", "text":"x"}),
    ("templates", {"id":"x", "display_name":"X", "template":"{title}", "is_builtin":False}),
])
def test_nested_unknown_fields(section, item):
    data = document(); data[section] = [item]
    assert_error("invalid_fields", lambda: parse_naming_library(json.dumps(data)))


@pytest.mark.parametrize("field", list(document()))
def test_missing_root_fields(field):
    data = document(); del data[field]
    assert_error("invalid_fields", lambda: parse_naming_library(json.dumps(data)))


@pytest.mark.parametrize("section,item,code", [
    ("artist_aliases", {"source":123, "target":"B"}, "invalid_text"),
    ("title_cleanup_rules", {"kind":[], "text":"x"}, "invalid_type"),
    ("title_cleanup_rules", {"kind":"remove_prefix", "text":None}, "invalid_type"),
    ("templates", {"id":"x", "display_name":"X", "template":None}, "invalid_type"),
    ("templates", {"id":MUSIC_RENAMER_TEMPLATE_ID, "display_name":"Fake", "template":"{title}"}, "protected_template"),
])
def test_nested_types_and_spoofing(section, item, code):
    data = document(); data[section] = [item]
    assert_error(code, lambda: parse_naming_library(json.dumps(data)))


def test_deterministic_serialization_and_no_io(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Pure contract must not open files")
    monkeypatch.setattr("builtins.open", forbidden)
    library = NamingLibrary(templates=(definition(),))
    text = serialize_naming_library(library)
    assert text == serialize_naming_library(library)
    assert serialize_naming_library(parse_naming_library(text)) == text
    assert "【" in text


def legacy(source, version=1):
    data = {"schema_version": version, "artist_aliases": [{"source":"Raw", "target":"Target"}]}
    cleanup = [{"kind" if source is LegacyNamingSource.DOWNLOADER else "type":"remove_suffix", "text":" (official)"}]
    extraction = {"artist_quoted_title":True, "title_slash_artist":False}
    if source is LegacyNamingSource.DOWNLOADER:
        data.update(enabled=True, warning_acknowledged=True, template="  【{artist}】 {title} [{youtube_id}]  ", title_cleanup_rules=cleanup, extraction=extraction)
    else:
        if version >= 2: data["title_cleanup_rules"] = cleanup
        if version == 3: data["extraction_rules"] = extraction
    return data


@pytest.mark.parametrize("source,version", [(LegacyNamingSource.DOWNLOADER, 1), *[(LegacyNamingSource.MUSIC_RENAMER, version) for version in (1,2,3)]])
def test_explicit_legacy_conversion_no_loss(source, version):
    data = legacy(source, version); text = json.dumps(data, ensure_ascii=False)
    result = convert_legacy_naming_settings(text, source)
    assert isinstance(result, LegacyNamingConversion)
    assert result.library.artist_aliases == (ArtistAliasRule("Raw", "Target"),)
    if source is LegacyNamingSource.DOWNLOADER:
        assert result.library.resolve_template().template == data["template"]
        assert json.loads(result.retained_application_json) == {key:data[key] for key in ("schema_version", "enabled", "warning_acknowledged", "extraction")}
    else:
        assert result.library.templates == ()  # No invented historical session template.
        assert result.library.resolve_template().template == "{artist} - {title}"
        retained = {key:value for key,value in data.items() if key not in ("artist_aliases", "title_cleanup_rules")}
        assert json.loads(result.retained_application_json) == retained
    if "title_cleanup_rules" in data:
        assert result.library.title_cleanup_rules[0].text == " (official)"
        assert json.loads(serialize_naming_library(result.library))["title_cleanup_rules"][0]["kind"] == "remove_suffix"
    assert parse_naming_library(serialize_naming_library(result.library)) == result.library


def test_legacy_preserves_multiple_cleanup_entries_and_alias_unicode(monkeypatch):
    data = legacy(LegacyNamingSource.MUSIC_RENAMER, 3)
    data["artist_aliases"] = [{"source":"Cafe\u0301", "target":"正式名"}]
    data["title_cleanup_rules"].append({"type":"remove_prefix", "text":"【Official】 "})
    def forbidden(*args, **kwargs):
        raise AssertionError("Conversion must not access files")
    monkeypatch.setattr("builtins.open", forbidden)
    result = convert_legacy_naming_settings(json.dumps(data), LegacyNamingSource.MUSIC_RENAMER)
    assert result.library.artist_aliases[0].source == "Cafe\u0301"
    assert [item.text for item in result.library.title_cleanup_rules] == [" (official)", "【Official】 "]
    assert [item.kind for item in result.library.title_cleanup_rules] == [TitleCleanupRuleKind.REMOVE_SUFFIX, TitleCleanupRuleKind.REMOVE_PREFIX]


@pytest.mark.parametrize("source", list(LegacyNamingSource))
@pytest.mark.parametrize("change", ["missing", "nested_unknown", "bool_schema", "wrong_cleanup_shape", "duplicate_keys"])
def test_strict_legacy_shapes(source, change):
    data = legacy(source, 1 if source is LegacyNamingSource.DOWNLOADER else 3)
    if change == "missing": del data["artist_aliases"]
    if change == "nested_unknown": data["artist_aliases"][0]["extra"] = 1
    if change == "bool_schema": data["schema_version"] = True
    if change == "wrong_cleanup_shape": data["title_cleanup_rules"] = {}
    text = json.dumps(data)
    if change == "duplicate_keys": text = text[:-1] + ', "schema_version":1}'
    with pytest.raises(NamingLibraryError):
        convert_legacy_naming_settings(text, source)


@pytest.mark.parametrize("source", list(LegacyNamingSource))
@pytest.mark.parametrize("change", ["future", "unknown", "bad_toggle", "bad_alias", "wrong_kind"])
def test_legacy_invalid_documents_never_partially_import(source, change):
    data = legacy(source, 1 if source is LegacyNamingSource.DOWNLOADER else 3)
    if change == "future": data["schema_version"] = 99
    if change == "unknown": data["future"] = "must not discard"
    if change == "bad_toggle": data["extraction" if source is LegacyNamingSource.DOWNLOADER else "extraction_rules"]["title_slash_artist"] = 1
    if change == "bad_alias": data["artist_aliases"][0]["source"] = " "
    if change == "wrong_kind": data["title_cleanup_rules"][0]["kind" if source is LegacyNamingSource.DOWNLOADER else "type"] = "regex"
    with pytest.raises(NamingLibraryError):
        convert_legacy_naming_settings(json.dumps(data), source)
