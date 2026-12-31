from __future__ import annotations

from prometheus_observatory.tone.cues import detect_cues, detect_feeling


def test_named_self_feeling_anger() -> None:
    hit = detect_feeling("меня это злит")
    assert hit.feeling == "злость"
    assert hit.whose == "self"
    assert hit.negated is False
    assert "feeling" in detect_cues("меня это злит").names


def test_negated_wellbeing() -> None:
    hit = detect_feeling("совсем не хорошо")
    assert hit.feeling == "хорошо"
    assert hit.negated is True


def test_imperative_fear_is_not_self_feeling() -> None:
    hit = detect_feeling("не бойся")
    assert hit.feeling is None
    assert "feeling" not in detect_cues("не бойся").names


def test_intensifier_fear_is_not_fear() -> None:
    hit = detect_feeling("страшно интересно")
    assert hit.feeling is None
    assert "feeling" not in detect_cues("страшно интересно").names


def test_impersonal_besit_is_self_unless_other_object() -> None:
    bare = detect_feeling("бесит")
    assert bare.feeling == "злость"
    assert bare.whose == "self"
    assert "feeling" in detect_cues("бесит").names
    accused = detect_feeling("меня это бесит")
    assert accused.whose == "self"
    assert "feeling" in detect_cues("меня это бесит").names
    other = detect_feeling("его бесит")
    assert other.whose == "other"
    assert "feeling" not in detect_cues("его бесит").names
    scared = detect_feeling("меня пугает")
    assert scared.feeling == "страх"
    assert scared.whose == "self"


def test_predicative_self_feeling_and_third_person_rejection() -> None:
    sad = detect_feeling("мне грустно")
    assert sad.feeling == "грусть"
    assert sad.whose == "self"
    assert "feeling" in detect_cues("мне грустно").names
    other = detect_feeling("он грустит")
    assert other.whose != "self"
    assert "feeling" not in detect_cues("он грустит").names


def test_diminutive_never_writes_warmth() -> None:
    result = detect_cues("какой домик")
    assert result.dimin is True
    assert result.warmth_label is None
    assert result.cue_class != "act" or "thanks" in result.names
