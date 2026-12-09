from app.pipeline.align import align
from app.pipeline.lyrics import Word
from app.pipeline.lyrics_lookup import RefLine, parse_lrc, parse_plain
from app.pipeline.run import choose_lyrics
from app.pipeline.lyrics_lookup import Candidate


def asr(text, start=10.0, step=0.5):
    return [Word(w, start + i * step, start + i * step + 0.4) for i, w in enumerate(text.split())]


REF = [RefLine("Under the silver light we sing"), RefLine("Every word is yours tonight"),
       RefLine("Hold my hand and never let me go")]


def test_reference_fixes_misheard_words_and_keeps_timing():
    heard = asr("under the silva light we sing every word is yours tonite hold my hand and never let me go")
    a = align(heard, REF, duration=60)
    texts = [ln.text for ln in a.lines]
    assert texts == ["Under the silver light we sing", "Every word is yours tonight", "Hold my hand and never let me go"]
    assert a.score > 0.85
    silver = a.lines[0].words[2]
    assert silver.text == "silver" and abs(silver.start - heard[2].start) < 1e-6  # timing from recognition


def test_missed_words_are_interpolated_between_neighbours():
    heard = asr("under the silver light we sing every word") + asr("hold my hand and never let me go", start=16)
    a = align(heard, REF, duration=60)
    second = a.lines[1]
    assert second.text == "Every word is yours tonight"
    times = [w.start for ln in a.lines for w in ln.words]
    assert times == sorted(times)
    assert heard[7].end <= second.words[2].start < 16  # "is" placed after "word", before "hold"


def test_synced_lyrics_place_lines_whisper_missed():
    ref = [RefLine("first line here now", 5.0), RefLine("totally unheard words appear", 9.0),
           RefLine("third line comes next", 14.0), RefLine("and the fourth one", 18.0)]
    # recording is offset by +2s vs the LRC file; second line not recognized at all
    heard = asr("first line here now", 7.0, 0.6) + asr("third line comes next", 16.0, 0.6) + asr("and the fourth one", 20.0, 0.6)
    a = align(heard, ref, duration=40)
    unheard = a.lines[1]
    assert unheard.text == "totally unheard words appear"
    assert 10.5 <= unheard.start <= 11.5  # 9.0 + 2.0 offset


def test_repeated_chorus_uses_reference_text():
    ref = [RefLine("Hold me close tonight"), RefLine("verse words go here now"), RefLine("then something else")]
    # the chorus is sung again at the end, but the lyrics site wrote it once
    heard = asr("hold me close tonight verse words go here now then something else") + asr("hold mi clothes tonite", start=40)
    a = align(heard, ref, duration=60)
    last = a.lines[-1]
    assert last.text == "Hold me close tonight"  # reference spelling, not the misheard words
    assert last.start >= 40


def test_short_unmatched_mishearing_is_dropped_long_passage_kept():
    ref = [RefLine("la la love you"), RefLine("we go on and on")]
    heard = (asr("la la love you we go on and on") + asr("uh huh yeah", start=20)
             + asr("a whole new verse that the lyrics site forgot to include here", start=30))
    texts = " / ".join(ln.text for ln in align(heard, ref, duration=60).lines)
    assert "huh" not in texts  # trusted reference wins over short fragments
    assert "forgot" in texts  # but a long sung passage is not thrown away


def test_matches_contradicting_synced_times_are_discarded():
    ref = [RefLine("alpha beta gamma", 10.0), RefLine("delta epsilon zeta", 15.0), RefLine("eta theta iota", 20.0),
           RefLine("kappa lambda mu", 25.0), RefLine("alpha beta gamma", 50.0)]
    heard = (asr("alpha beta gamma", 10.0) + asr("delta epsilon zeta", 15.0) + asr("eta theta iota", 20.0)
             + asr("kappa lambda mu", 25.0) + asr("alpha beta gamma", 50.0))
    a = align(heard, ref, duration=70)
    starts = [ln.start for ln in a.lines]
    assert abs(starts[0] - 10.0) < 0.01 and abs(starts[-1] - 50.0) < 0.01


def test_global_alignment_survives_garbled_recognition():
    ref = [RefLine("Тёмный, мрачный коридор"), RefLine("Я на цыпочках, как вор")]
    heard = asr("темный мрачный каридор я на цыпачках как вор")
    a = align(heard, ref, duration=30)
    assert [ln.text for ln in a.lines] == ["Тёмный, мрачный коридор", "Я на цыпочках, как вор"]
    assert a.matched >= 6


def test_choose_lyrics_rejects_wrong_song():
    heard = asr("completely different song about the sea and boats sailing far away tonight")
    wrong = Candidate(track="x", artist="y", duration=60, synced=False, lines=REF)
    lines, source = choose_lyrics(heard, [wrong], duration=60, max_chars=32)
    assert source == "recognized" and "sea" in " ".join(ln.text for ln in lines)


def test_parse_lrc_and_plain():
    lrc = "[00:12.50]Hello there\n[00:15.00][01:15.00]Chorus line x2\n[00:20.00]\n[00:21.00][Chorus]"
    lines = parse_lrc(lrc)
    assert [(ln.text, ln.start) for ln in lines] == [("Hello there", 12.5), ("Chorus line", 15.0), ("Chorus line", 75.0)]
    assert [ln.text for ln in parse_plain("[Verse 1]\nOne\n\n(Chorus)\nTwo")] == ["One", "Two"]


def test_reference_lines_are_kept_whole_unless_much_too_long():
    ref = [RefLine("And if you ask me how I'm feeling"),
           RefLine("This line is definitely far far too long to fit on one karaoke screen line")]
    heard = asr("and if you ask me how i'm feeling this line is definitely far far too long to fit on one karaoke screen line")
    texts = [ln.text for ln in align(heard, ref, duration=60, max_chars=32).lines]
    assert texts[0] == "And if you ask me how I'm feeling"
    assert len(texts) == 3 and all(len(t) <= 42 for t in texts)
