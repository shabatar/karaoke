import pytest

from app.pipeline.download import clean_title, extract_url
from app.storage import SettingsError, Storage


def test_settings_validation(tmp_path):
    s = Storage(tmp_path / "db.sqlite")
    assert s.get_settings()["video_height"] == 720
    s.update_settings({"video_height": 1080, "highlight_color": "#00ff00", "allowed_user_ids": "1, 2"})
    got = s.get_settings()
    assert got["video_height"] == 1080 and got["allowed_user_ids"] == "1,2"
    for bad in ({"video_height": 721}, {"highlight_color": "red"}, {"max_duration_sec": 5}, {"nope": 1}):
        with pytest.raises(SettingsError):
            s.update_settings(bad)


def test_stats_are_aggregate_only(tmp_path):
    s = Storage(tmp_path / "db.sqlite")
    s.record_job("ok", proc_sec=60, audio_sec=180)
    s.record_job("failed", failure_kind="download")
    st = s.stats()
    assert st["total_ok"] == 1 and st["total_failed"] == 1 and st["avg_processing_sec"] == 60
    assert st["failures"] == [{"kind": "download", "count": 1}]


@pytest.mark.parametrize("text,ok", [
    ("look https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10", True),
    ("youtu.be/dQw4w9WgXcQ", True),
    ("https://music.youtube.com/watch?v=dQw4w9WgXcQ", True),
    ("https://youtube.com/shorts/dQw4w9WgXcQ", True),
    ("https://vimeo.com/123", False),
    ("hello", False),
])
def test_extract_url(text, ok):
    assert (extract_url(text) is not None) == ok


def test_clean_title():
    assert clean_title("Song Name (Official Music Video)") == "Song Name"
    assert clean_title("Песня [Клип]") == "Песня"
    assert clean_title("Never Gonna Give You Up (4K Remaster)") == "Never Gonna Give You Up"
    assert clean_title("Song (Remastered 2011)") == "Song"


@pytest.mark.parametrize("msg,key", [
    ("ERROR: [youtube] dQw4w9WgXcQ: Sign in to confirm you’re not a bot. Use --cookies-from-browser", "bot_check"),
    ("ERROR: [youtube] dQw4w9WgXcQ: Sign in to confirm your age. This video may be inappropriate", "age_restricted"),
    ("ERROR: [youtube] dQw4w9WgXcQ: Private video. Sign in if you've been granted access", "private"),
    ("ERROR: [youtube] dQw4w9WgXcQ: The uploader has not made this video available in your country", "region"),
    ("ERROR: [youtube] dQw4w9WgXcQ: Video unavailable", "unavailable"),
    ("ERROR: something odd", "download"),
])
def test_classify_download_error(msg, key):
    from app.pipeline.download import classify_download_error

    got_key, reason = classify_download_error(msg)
    assert got_key == key and "dQw4w9WgXcQ" not in reason


def test_guess_track_artist():
    from app.pipeline.download import guess_track_artist

    assert guess_track_artist({"track": "Song", "artist": "A, B"}) == ("Song", "A")
    assert guess_track_artist({"title": "Artist - Song (Official Video)"}) == ("Song", "Artist")
    assert guess_track_artist({"title": "Song ft. Someone", "uploader": "BandVEVO"}) == ("Song", "Band")
