import re
from pathlib import Path

import pytest

PO = Path(__file__).parent.parent / "po"
LANGUAGES = sorted(p.stem for p in PO.glob("*.po"))


def unquote(line):
    return line[line.index('"') + 1:line.rindex('"')].encode().decode("unicode_escape").encode("latin-1").decode()


def entries(path):
    """(msgid, msgstr) pairs of a .po/.pot file, without the header and
    obsolete entries."""
    result = []
    msgid = msgstr = None
    current = None
    for line in path.read_text(encoding="utf-8").splitlines() + [""]:
        if line.startswith("msgid "):
            msgid, msgstr, current = unquote(line), None, "msgid"
        elif line.startswith("msgstr "):
            msgstr, current = unquote(line), "msgstr"
        elif line.startswith('"') and current == "msgid":
            msgid += unquote(line)
        elif line.startswith('"') and current == "msgstr":
            msgstr += unquote(line)
        else:
            if msgid and msgstr is not None:
                result.append((msgid, msgstr))
            msgid = msgstr = current = None
    return result


def markers(text):
    """Placeholders (%1) and HTML tags; they must survive translation."""
    return sorted(re.findall(r"%\d|</?\w+[^>]*>", text))


@pytest.mark.parametrize("lang", LANGUAGES)
def test_placeholders_and_tags_kept(lang):
    bad = [
        (msgid, msgstr) for msgid, msgstr in entries(PO / (lang + ".po"))
        if msgstr and markers(msgid) != markers(msgstr)
    ]
    assert bad == []


@pytest.mark.parametrize("lang", LANGUAGES)
def test_complete(lang):
    template = {msgid for msgid, _ in entries(PO / "fosdem-qml.delijati.pot")}
    translated = {msgid for msgid, msgstr in entries(PO / (lang + ".po")) if msgstr}

    assert sorted(template - translated) == []


@pytest.mark.parametrize("lang", LANGUAGES)
def test_no_double_encoded_utf8(lang):
    # "verfÃ¼gbar" is "verfügbar" encoded twice
    bad = [msgstr for _, msgstr in entries(PO / (lang + ".po")) if re.search("[\u00c2\u00c3][\u0080-\u00bf]", msgstr)]
    assert bad == []


def test_languages():
    assert LANGUAGES == ["ca", "de", "es", "fr", "nl"]
