"""Closed Russian given-name → hypocoristic table and ambiguous-form abstention.

NFC first; lookup casefolds after NFC. Literal ``е`` and ``ё`` stay distinct.
Forms that collide across given names live only in ``AMBIGUOUS_FORMS``.
Case expansion uses pymorphy3 plus a vocative stem. Wave 4/5 abstain on
ambiguous forms unless a participant's display or observed name equals the
surface after NFC.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache

import pymorphy3

CASES = ("nomn", "gent", "datv", "accs", "ablt", "loct")

# Canonical given name → unique hypocoristics. Ambiguous surfaces are absent.
HYPOCORISTICS: dict[str, tuple[str, ...]] = {
    "Александр": ("Саня", "Шурик", "Санёк", "Санька"),
    "Алексей": ("Лёша", "Алёша", "Лёшка", "Лёха", "Алёшка"),
    "Анастасия": ("Настя", "Настёна", "Ася", "Стася"),
    "Анатолий": ("Толя", "Толик", "Толян"),
    "Андрей": ("Андрюша", "Андрюха", "Дюша"),
    "Анна": ("Аня", "Анюта", "Нюра", "Аннушка"),
    "Антон": ("Антоша", "Антоха", "Тоша"),
    "Борис": ("Боря", "Борька"),
    "Вадим": ("Вадик", "Вадимка"),
    "Валентин": ("Валентинчик",),
    "Валентина": ("Валентинка",),
    "Василий": ("Вася", "Васёк", "Василёк"),
    "Вера": ("Верочка", "Веруня"),
    "Виктор": ("Витя", "Витёк", "Витька"),
    "Виктория": ("Вика", "Викуся", "Викуля"),
    "Владимир": ("Вова", "Володя", "Вовчик", "Вован"),
    "Галина": ("Галя", "Галочка", "Галка"),
    "Геннадий": ("Гена", "Геша"),
    "Георгий": ("Гоша", "Жора", "Гога"),
    "Григорий": ("Гриша", "Гришка"),
    "Дарья": ("Даша", "Дашенька", "Дашка"),
    "Денис": ("Дениска",),
    "Дмитрий": ("Дима", "Митя", "Димон", "Митька"),
    "Евгений": ("Жека", "Евгеша"),
    "Евгения": ("Женечка",),
    "Екатерина": ("Катя", "Катюша", "Катерина", "Катька"),
    "Елена": ("Лена", "Алёна", "Ленка", "Еленка"),
    "Иван": ("Ваня", "Ванюша", "Ивашка"),
    "Игорь": ("Игорёк", "Гарик"),
    "Ирина": ("Ира", "Ириша", "Ирка"),
    "Кирилл": ("Кирюша", "Киря"),
    "Константин": ("Костя", "Костик"),
    "Ксения": ("Ксюша", "Ксюня"),
    "Лариса": ("Лара", "Лариска"),
    "Леонид": ("Лёня", "Лёнька"),
    "Лидия": ("Лида", "Лидочка"),
    "Любовь": ("Люба", "Любаша", "Любка"),
    "Людмила": ("Люда", "Люся", "Мила"),
    "Максим": ("Макс", "Максимка"),
    "Маргарита": ("Рита", "Марго", "Ритуля"),
    "Марина": ("Маринка", "Мариша"),
    "Мария": ("Маша", "Маруся", "Маня", "Машенька"),
    "Михаил": ("Миша", "Мишаня", "Мишка"),
    "Надежда": ("Надя", "Надюша", "Надька"),
    "Наталья": ("Наташа", "Ната", "Наталка"),
    "Николай": ("Коля", "Колян", "Николаша"),
    "Нина": ("Ниночка", "Нинуля"),
    "Олег": ("Олежка", "Олежек"),
    "Ольга": ("Оля", "Олечка", "Олька"),
    "Павел": ("Паша", "Павлик", "Пашка"),
    "Пётр": ("Петя", "Петруша", "Петька"),
    "Полина": ("Поля", "Полиша"),
    "Роман": ("Рома", "Ромка", "Ромчик"),
    "Светлана": ("Света", "Светик", "Лана"),
    "Сергей": ("Серёжа", "Серж", "Серёга"),
    "София": ("Соня", "Софа", "Сонечка"),
    "Тамара": ("Тома", "Тамарка"),
    "Татьяна": ("Таня", "Танюша", "Татьянка"),
    "Фёдор": ("Федя", "Федька"),
    "Юлия": ("Юля", "Юленька", "Юлька"),
    "Юрий": ("Юра", "Юрец", "Юрка"),
    "Яна": ("Янка", "Яночка"),
}

# Living-Russian collisions. Not listed under any canonical name.
AMBIGUOUS_FORMS: frozenset[str] = frozenset(
    {
        "Саша",
        "Сашенька",
        "Сашка",
        "Шура",
        "Женя",
        "Валя",
        "Слава",
    }
)

# Ambiguous surface → candidate canonicals (candidate generator for CPIE).
AMBIGUOUS_CANDIDATES: dict[str, tuple[str, ...]] = {
    "Саша": ("Александр", "Александра"),
    "Сашенька": ("Александр", "Александра"),
    "Сашка": ("Александр", "Александра"),
    "Шура": ("Александр", "Александра"),
    "Женя": ("Евгений", "Евгения"),
    "Валя": ("Валентин", "Валентина", "Валерий", "Валерия"),
    "Слава": ("Вячеслав", "Ярослав", "Станислав", "Святослав", "Мстислав"),
}

_MORPH = pymorphy3.MorphAnalyzer()

# Nominative canonicals, including gendered pairs absent from HYPOCORISTICS keys.
CANONICAL_NOMINATIVES: frozenset[str] = frozenset(HYPOCORISTICS) | frozenset(
    {
        "Александра",
        "Валерий",
        "Валерия",
        "Вячеслав",
        "Ярослав",
        "Станислав",
        "Святослав",
        "Мстислав",
    }
)


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def lookup_key(text: str) -> str:
    """NFC then casefold. ``е`` and ``ё`` remain distinct."""
    return nfc(text).casefold()


_CANONICAL_NOMINATIVE_KEYS = frozenset(lookup_key(name) for name in CANONICAL_NOMINATIVES)


def _title_like(original: str, inflected: str) -> str:
    source = nfc(original)
    form = nfc(inflected)
    if source[:1].isupper():
        return form[:1].upper() + form[1:]
    return form


def is_canonical_nominative(surface: str) -> bool:
    return lookup_key(surface) in _CANONICAL_NOMINATIVE_KEYS


def _gender_of(tag: object) -> str | None:
    grammemes = getattr(tag, "grammemes", tag)
    text = str(grammemes)
    if "femn" in text:
        return "femn"
    if "masc" in text:
        return "masc"
    return None


def _best_name_parse(surface: str):
    """Prefer a singular Name parse whose nominative equals the surface."""
    parses = _MORPH.parse(surface)
    source_key = lookup_key(surface)
    nomn_hits = []
    sing_hits = []
    for parsed in parses:
        tag = parsed.tag
        if "Name" not in tag or "sing" not in tag:
            continue
        sing_hits.append(parsed)
        nomn = parsed.inflect({"nomn"})
        if nomn is None:
            continue
        titled = _title_like(surface, nomn.word)
        if lookup_key(titled) == source_key and "nomn" in tag:
            nomn_hits.append(parsed)
    pool = nomn_hits or sing_hits
    if not pool:
        return parses[0] if parses else None
    for parsed in pool:
        if lookup_key(parsed.normal_form) == source_key:
            return parsed
    return pool[0]


def nominative_form(surface: str) -> str:
    """Gender-locked singular nominative of a name surface."""
    parsed = _best_name_parse(nfc(surface))
    if parsed is None:
        return nfc(surface)
    nomn = parsed.inflect({"nomn"})
    if nomn is None:
        return nfc(surface)
    return _title_like(surface, nomn.word)


def vocative_stem(form: str) -> str:
    """Closed vocative truncation: Ваня → Вань, Саша → Саш, Лёша → Лёш."""
    surface = nfc(form)
    if len(surface) < 2:
        return surface
    last = surface[-1]
    if last == "я":
        return surface[:-1] + "ь"
    if last in {"а", "я"}:
        return surface[:-1]
    if last in {"й", "ь"}:
        return surface
    return surface


@lru_cache(maxsize=512)
def inflect_cases(form: str) -> tuple[str, ...]:
    """Six grammatical cases plus the vocative stem, NFC, original capitalisation."""
    surface = nfc(form)
    if not surface:
        return ()
    best = _best_name_parse(surface)
    found: list[str] = [surface]
    source_yo = "ё" in lookup_key(surface)
    source_gender = _gender_of(best.tag) if best is not None else None
    if best is not None:
        for case in CASES:
            inflected = best.inflect({case})
            if inflected is None:
                continue
            if "sing" not in inflected.tag:
                continue
            inflected_gender = _gender_of(inflected.tag)
            if source_gender and inflected_gender and inflected_gender != source_gender:
                continue
            titled = _title_like(surface, inflected.word)
            # pymorphy3 may rewrite Леша → Лёша; keep the query's е/ё spelling.
            if ("ё" in lookup_key(titled)) != source_yo:
                continue
            # Drop a case form that is another canonical nominative (Евгений/Евгения).
            source_nomn = nominative_form(surface)
            if is_canonical_nominative(titled) and lookup_key(titled) not in {
                lookup_key(surface),
                lookup_key(source_nomn),
            }:
                continue
            found.append(titled)
    stem = vocative_stem(surface)
    source_nomn = nominative_form(surface)
    stem_collides = is_canonical_nominative(stem) and lookup_key(stem) not in {
        lookup_key(surface),
        lookup_key(source_nomn),
    }
    if ("ё" in lookup_key(stem)) == source_yo and not stem_collides:
        found.append(stem)
    # Preserve order, drop duplicates after NFC.
    unique: list[str] = []
    seen: set[str] = set()
    for item in found:
        key = nfc(item)
        if key and key not in seen:
            seen.add(key)
            unique.append(key)
    return tuple(unique)


def _index_unique_forms() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for canonical, forms in HYPOCORISTICS.items():
        mapping[lookup_key(canonical)] = canonical
        for form in forms:
            mapping[lookup_key(form)] = canonical
            for inflected in inflect_cases(form):
                if is_canonical_nominative(inflected) and lookup_key(inflected) != lookup_key(
                    canonical
                ):
                    continue
                mapping.setdefault(lookup_key(inflected), canonical)
        for inflected in inflect_cases(canonical):
            if is_canonical_nominative(inflected) and lookup_key(inflected) != lookup_key(
                canonical
            ):
                continue
            mapping.setdefault(lookup_key(inflected), canonical)
    return mapping


def _index_ambiguous() -> dict[str, tuple[str, ...]]:
    mapping: dict[str, tuple[str, ...]] = {}
    for form, canonicals in AMBIGUOUS_CANDIDATES.items():
        mapping[lookup_key(form)] = canonicals
        for inflected in inflect_cases(form):
            mapping.setdefault(lookup_key(inflected), canonicals)
    return mapping


_UNIQUE_INDEX = _index_unique_forms()
_AMBIGUOUS_INDEX = _index_ambiguous()
_AMBIGUOUS_KEYS = frozenset(lookup_key(form) for form in AMBIGUOUS_FORMS) | frozenset(
    _AMBIGUOUS_INDEX
)


def is_ambiguous_form(surface: str) -> bool:
    return lookup_key(surface) in _AMBIGUOUS_KEYS


def canonical_for_unique_form(surface: str) -> str | None:
    """Return the unique canonical, or None when unknown or ambiguous."""
    key = lookup_key(surface)
    if key in _AMBIGUOUS_KEYS:
        return None
    return _UNIQUE_INDEX.get(key)


def candidates_for_form(surface: str) -> tuple[str, ...]:
    """Candidate generator: unique form → one canonical; ambiguous → several."""
    key = lookup_key(surface)
    if key in _AMBIGUOUS_INDEX:
        return _AMBIGUOUS_INDEX[key]
    canonical = _UNIQUE_INDEX.get(key)
    if canonical is None:
        return ()
    return (canonical,)


def hypocoristics_for_canonical(canonical: str) -> tuple[str, ...]:
    key = lookup_key(canonical)
    for name, forms in HYPOCORISTICS.items():
        if lookup_key(name) == key:
            return forms
    return ()


def licensed_surfaces(canonical_or_display: str) -> frozenset[str]:
    """All unique hypocoristic and case surfaces licensed by a given name."""
    canonical = canonical_for_unique_form(canonical_or_display)
    if canonical is None:
        # Display may itself be a canonical even if case-inflected.
        for name in HYPOCORISTICS:
            if lookup_key(name) == lookup_key(canonical_or_display):
                canonical = name
                break
            if lookup_key(canonical_or_display) in {
                lookup_key(item) for item in inflect_cases(name)
            }:
                canonical = name
                break
    if canonical is None:
        return frozenset()
    surfaces: set[str] = set()
    for form in (canonical, *HYPOCORISTICS[canonical]):
        for item in inflect_cases(form):
            if is_canonical_nominative(item) and lookup_key(item) != lookup_key(canonical):
                continue
            surfaces.add(item)
        surfaces.add(nfc(form))
    return frozenset(surfaces)


def listed_forms() -> frozenset[str]:
    forms: set[str] = set()
    for canonical, hypos in HYPOCORISTICS.items():
        forms.add(nfc(canonical))
        forms.update(nfc(item) for item in hypos)
    forms.update(nfc(item) for item in AMBIGUOUS_FORMS)
    return frozenset(forms)


def assert_table_invariants() -> None:
    """QF-3: listed forms unique under NFC; е/ё stay distinct."""
    seen: dict[str, str] = {}
    for canonical, hypos in HYPOCORISTICS.items():
        for form in (canonical, *hypos):
            key = nfc(form)
            if key in seen:
                raise AssertionError(f"duplicate hypocoristic form {key}")
            seen[key] = canonical
    for form in AMBIGUOUS_FORMS:
        key = nfc(form)
        if key in seen:
            raise AssertionError(f"ambiguous form listed as unique: {key}")
        seen[key] = "AMBIGUOUS"
    if nfc("Лёша") == nfc("Леша"):
        raise AssertionError("е/ё collapsed")
    if nfc("Алёна") == nfc("Алена"):
        raise AssertionError("е/ё collapsed")
    if lookup_key("Лёша") == lookup_key("Леша"):
        raise AssertionError("е/ё collapsed after casefold")


__all__ = [
    "AMBIGUOUS_CANDIDATES",
    "AMBIGUOUS_FORMS",
    "CANONICAL_NOMINATIVES",
    "CASES",
    "HYPOCORISTICS",
    "assert_table_invariants",
    "canonical_for_unique_form",
    "candidates_for_form",
    "hypocoristics_for_canonical",
    "inflect_cases",
    "is_ambiguous_form",
    "is_canonical_nominative",
    "licensed_surfaces",
    "listed_forms",
    "lookup_key",
    "nfc",
    "nominative_form",
    "vocative_stem",
]
