from app.pipeline.lyrics import Word, build_lines, clean_words, is_hallucination


def w(text, s, e, seg_end=False):
    return Word(text, s, e, seg_end)


def test_clean_merges_punctuation_and_orders_times():
    words = clean_words([w(" Hello", 1.0, 1.4), w(",", 1.4, 1.4), w(" world", 1.3, 1.9)])
    assert [x.text for x in words] == ["Hello,", "world"]
    assert words[1].start >= words[0].end
    assert all(x.end > x.start for x in words)


def test_clean_caps_stretched_first_word():
    words = clean_words([w("Intro", 0.0, 8.0)])
    assert words[0].end - words[0].start <= 2.0
    assert words[0].end == 8.0


def test_lines_break_on_pause_and_length():
    words = [w(f"word{i}", i * 0.5, i * 0.5 + 0.4) for i in range(6)]
    words += [w("after", 10.0, 10.5), w("pause", 10.6, 11.0)]
    lines = build_lines(words, max_chars=20)
    assert all(len(l.text) <= 26 for l in lines)
    assert lines[-1].text == "after pause"


def test_single_word_orphan_is_merged():
    words = [w("one", 0, 0.4), w("two", 0.5, 0.9, seg_end=True), w("three", 1.0, 1.4, seg_end=True)]
    lines = build_lines(words, max_chars=40)
    assert len(lines) == 1


def test_hallucination_filter():
    assert is_hallucination("Субтитры сделал DimaTorzok")
    assert is_hallucination("Thanks for watching!")
    assert not is_hallucination("I will always love you")
