import datetime
import shutil
import sqlite3

import backend
from conftest import DATA

UTC = datetime.timezone.utc


def use(data_dir, name):
    """Install a test file as the current schedule."""
    shutil.copy(DATA / name, data_dir / "schedule.xml")


def db_rows(data_dir, sql):
    con = sqlite3.connect(str(data_dir / "saved.db"))
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def snapshot(data_dir):
    backend.get_days()
    return (
        db_rows(data_dir, "SELECT * FROM schedule_events ORDER BY id"),
        db_rows(data_dir, "SELECT * FROM schedule_links ORDER BY event_id, position"),
    )


def test_json_and_xml_give_same_rows(tmp_path, data_dir):
    use(data_dir, "small.xml")
    from_xml = snapshot(data_dir)
    use(data_dir, "small.json")
    from_json = snapshot(data_dir)

    assert from_json == from_xml
    assert len(from_json[0]) == 5


def test_real_2027_schedule(data_dir):
    use(data_dir, "fosdem2027-sample.json")

    assert backend.get_days() == [{"date": "2027-01-30"}]
    [welcome] = backend.search("welcome to fosdem 2027")
    assert welcome["id"] == 13562
    assert welcome["room"] == "Janson"
    assert welcome["track"] == "Main Track"
    assert welcome["persons"] == "FOSDEM Staff"
    assert (welcome["start"], welcome["end"]) == ("09:30", "09:50")
    assert welcome["datetime_start"] == datetime.datetime(2027, 1, 30, 8, 30, tzinfo=UTC)
    assert welcome["description"] == ""
    assert db_rows(data_dir, "SELECT value FROM schedule_meta WHERE key='time_zone_name'") == [("Europe/Brussels",)]


def test_real_2027_links(data_dir):
    use(data_dir, "fosdem2027-sample.json")

    kinds = [link["kind"] for link in backend.get_links(11396)]
    assert kinds == ["event", "attachment", "link", "feedback"]
    attachment = backend.get_links(11396)[1]
    assert attachment["href"].startswith("https://pretalx.fosdem.org/media/fosdem-2027/")
    assert len([link for link in backend.get_links(11365) if link["kind"] == "link"]) == 3


def test_now_works_with_json(data_dir):
    use(data_dir, "fosdem2027-sample.json")

    now = datetime.datetime(2027, 1, 30, 8, 40, tzinfo=UTC)
    assert [e["id"] for e in backend.get_current_lectures(now=now)] == [13562]


def test_check_schedule(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"schedule": {}}')
    broken = tmp_path / "broken.json"
    broken.write_text('{"schedule": ')

    assert backend.check_schedule(str(DATA / "small.json")) == ""
    assert backend.check_schedule(str(DATA / "small.xml")) == ""
    assert "schedule" in backend.check_schedule(str(bad))
    assert "JSON" in backend.check_schedule(str(broken))


def test_download_json(data_dir):
    url = (DATA / "fosdem2027-sample.json").resolve().as_uri()

    assert backend.download_file(url) == ""
    assert backend.get_days() == [{"date": "2027-01-30"}]


def test_fallback_when_first_url_fails(data_dir, tmp_path):
    missing = (tmp_path / "missing.json").resolve().as_uri()
    xml = (DATA / "small.xml").resolve().as_uri()

    assert backend.download_file(missing, xml) == ""
    assert len(backend.get_days()) == 2


def test_fallback_not_used_when_first_url_works(data_dir):
    json_url = (DATA / "fosdem2027-sample.json").resolve().as_uri()
    xml = (DATA / "small.xml").resolve().as_uri()

    assert backend.download_file(json_url, xml) == ""
    assert backend.get_days() == [{"date": "2027-01-30"}]


def test_both_urls_fail_keeps_old_schedule(schedule, tmp_path):
    old = schedule.read_text()
    missing = (tmp_path / "a.json").resolve().as_uri()
    also_missing = (tmp_path / "b.xml").resolve().as_uri()

    assert backend.download_file(missing, also_missing)
    assert schedule.read_text() == old


def test_fosdem_year():
    # FOSDEM is early February; its schedule is published in the autumn before
    assert backend.fosdem_year(datetime.date(2026, 12, 18)) == 2027
    assert backend.fosdem_year(datetime.date(2027, 1, 20)) == 2027
    assert backend.fosdem_year(datetime.date(2027, 8, 31)) == 2027
    assert backend.fosdem_year(datetime.date(2027, 9, 1)) == 2028


def test_default_urls():
    assert backend.default_schedule_urls(2027) == [
        "https://pretalx.fosdem.org/fosdem-2027/p/schedule.json",
        "https://fosdem.org/2027/schedule/xml",
    ]
