"""Participant mention indexing, verbatim quote verification, and speaker attribution checks."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from .grounding import _get_morph, _ru_normal_forms
from .packer import FactSkeleton
from .session_state import ObservatorySessionState, ParticipantAliasBinding

RawIssue = tuple[str, Literal["error", "warning"], str, str]

ALIAS_RE = re.compile(r"@([MPTHD]\d+)(?![A-Za-zА-Яа-яЁё0-9])", re.U)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?\n])\s+")
QUOTED_SPAN_RE = re.compile(
    r"«([^»]{6,})»|"
    r"\"([^\"]{6,})\"|"
    r"“([^”]{6,})”|"
    r"„([^“”\"]{6,})[“”\"]|"
    r"‹([^›]{6,})›|"
    r"'(?=[^'\n]*\s)([^'\n]{12,})'"
)
_ANAPHORIC_START_RE = re.compile(
    r"^\s*(?:это|он|она|его|её|та|тот|именно\s+это|речь\s+про)\b", re.I | re.U
)

# Context-aware Russian abbreviation masking for quote attribution (R5-4..R9-3):
ABBR_NEVER_FINAL_RE = re.compile(
    r"\b(?:т\.\s*е\.|т\.\s*к\.|т\.\s*н\.|т\.\s*наз\.|т\.\s*ч\.|напр\.|ср\.|"
    r"пос\.|ул\.|проф\.|акад\.|доц\.|ст\.|стр\.|рис\.|табл\.)",
    re.I | re.U,
)
ABBR_SENT_END_RE = re.compile(
    r"\b(?i:и\s+т\.\s*д\.|и\s+т\.\s*п\.|и\s+др\.|т\.\s*д\.|т\.\s*п\.|п\.\s*п\.|гг\.)"
    r"(?!\s+[А-ЯЁA-Z])",
    re.U,
)
ABBR_G_OR_SM_RE = re.compile(r"\b(?:г|см)\.", re.I | re.U)
INITIAL_OR_ELLIPSIS_RE = re.compile(r"\b[А-ЯЁA-Z]\.|\.{2,}", re.U)

_STANCE_CONJ = r"(?:(?:А|Но|Однако|При\s+этом|Впрочем|а|но|однако|при\s+этом|впрочем)\s+)?"
_STANCE_SUBJ_CAP = (
    r"(?P<subj>@P\d+|"
    r"[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z0-9_-]*(?:\s+[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z0-9_-]*)?)"
)
_OWNER_HEAD_PREFIX_RE = re.compile(
    r"^(?:(?:а|но|однако|и)\s+)?(?:(?:это|вот|эт(?:у|а|от|и))\s+)?(?:[а-яё]+\s+){0,2}"
    r"(?:"
    r"мысл(?:ь|и)|слова|слово|тезис(?:ы)?|реплик(?:а|у|и)|цитат(?:а|у|ы)|"
    r"мнени(?:е|я)|позици(?:я|ю|и)|иде(?:я|ю|и)|высказывани(?:е|я)|"
    r"пост(?:ы)?|сообщени(?:е|я)|фраз(?:а|у|ы)|комментари(?:й|и)|ответ(?:ы)?"
    r")\b",
    re.I | re.U,
)
_OWNER_STOP_PREP_RE = re.compile(
    r"^(?:на|от|о|об|про|для|к|с|со|из|по|в|во|у|без|при|после|перед|до|через|против)$",
    re.I | re.U,
)
_PRE_QUOTE_SPEECH_ATTR_RE = re.compile(
    r"\b(?:написал\w*|писал\w*|пишет|сказал\w*|ответил\w*|отвеча\w*|спросил\w*|"
    r"заявил\w*|отметил\w*|подчеркнул\w*|подчёркива\w*|сообщил\w*|добавил\w*|"
    r"уточнил\w*|заметил\w*|указал\w*|пояснил\w*)\s*:\s*$",
    re.I | re.U,
)
# Case-sensitive immediate 'от <Name>' check (NO re.I — prevents lowercase nouns like
# 'от апреля Анна' from consuming 'апреля' as part of the name — R18-3!).
_EXPLICIT_FROM_IMMEDIATE_RE = re.compile(
    r"^(?:от|От)[ \t]+(@P\d+|[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z0-9_-]+"
    r"(?:[ \t]+[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z0-9_-]+)?)",
    re.U,
)
_QUOTE_DASH_CHARS = "—–―‒−"
_MD_EMPHASIS_STRIP_RE = re.compile(
    r"(?<![^\W_])(?<![*_])[*_]+|(?<![*_])[*_]+(?![^\W_])(?![*_])",
    re.U,
)
_EXEMPT_NOISE_NAMES = frozenset({"^_^", "->>"})
_PROSE_PUNCT_ONLY_RE = re.compile(
    r"^[\s*_.,!?:;\-—–―‒−…«»\"'„“‘’¡¿！？。，、；：‼⁈⁉]+$"
)
_HSPACE_CLS = r"[ \t\u00a0\u2007\u2009\u202f]"
_SAME_LINE_TRUTHFUL_CONTINUATION_RE = re.compile(
    r"^(?:не\s+заставил\w*|появил\w*|после\s+этого\s+не\b|"
    r"по\s+этому\s+поводу\s+был\w*|это\s+не\s+изменил\w*|"
    r"он[аи]?\s+процитировал\w*|(?:её|ее|его|их)\s+не\s+убедил\w*|"
    r"на\s+(?:её|ее|его)\s+вопрос\b)",
    re.I | re.U,
)
_STANCE_INTRO = r"(?:,\s*(?:однако|напротив|наоборот|кстати),)?\s+"
_STANCE_PRE_MOD = (
    r"(?:(?:с\s+этим|с\s+ним|с\s+ней|этого|это|об\s+этом|тоже|также|позже|в\s+ответ|"
    r"впрочем|уже|всё\s+ещё|все\s+еще)\s+){0,2}"
)
_STANCE_PRED_FULL = (
    r"(?:"
    r"(?:не\s+был[аои]?\s+|не\s+)?соглас(?:ен|на|ны|ил(?:ся|ась|ись))"
    r"(?:\s+(?:с\s+этим|с\s+ним|с\s+ней))?|"
    r"(?:тоже\s+)?против(?:\s+(?:этого|такого\s+подхода))?|"
    r"того\s+же\s+мнения|разделя(?:ет|ют|л|ла|ли)\s+эт(?:о|у)\s+(?:мнение|позицию|мысль)|"
    r"не\s+(?:говорил[аои]?|писал[аои]?|утверждал[аои]?)(?:\s+(?:этого|об\s+этом|такого))?|"
    r"(?:не\s+)?(?:поддержал[аои]?|поддержива(?:ет|ют|л|ла|ли)|оспорил[аои]?|"
    r"оспарива(?:ет|ют|л|ла|ли)|опроверга(?:ет|ют|л|ла|ли)|опроверг(?:ла|ли|ло)?|"
    r"критиковал[аои]?)"
    r"(?:\s+(?:эт(?:у|о|от|и)\s+(?:мысль|идею|позицию|подход|тезис|мнение|выводы)|это))?|"
    r"возразил[аои]?|возража(?:ет|ют|л|ла|ли)|спорил[аои]?|спорит|сомнева(?:ет|ют)ся|"
    r"счита(?:ет|ют|л|ла|ли)\s+(?:иначе|это\s+(?:спорн\w+|ошибочн\w+|неверн\w+|верн\w+|правильн\w+))|"
    r"предложил[аои]?\s+друг(?:ой|ую|ое|ие)\s+(?:подход|вариант|решение|идею)"
    r")"
)
_POST_QUOTE_STANCE_COMMENTARY_RE = re.compile(
    rf"^{_STANCE_CONJ}{_STANCE_SUBJ_CAP}{_STANCE_INTRO}{_STANCE_PRE_MOD}{_STANCE_PRED_FULL}[.!?…]*$",
    re.U,
)
_PAREN_SIGNATURE_RE = re.compile(
    r"^[ \t]*(?:\r?\n[ \t]*){1,2}(?:>[ \t]*)?\([ \t]*"
    r"[*_]*(?:@P\d+|[А-ЯЁA-Z][а-яёa-z-]+(?:[ \t]+[А-ЯЁA-Z][а-яёa-z-]+){0,2})[*_]*"
    r"(?:,[ \t]*[^)\n]{1,30})?[ \t]*\)[ \t.,!?;:]*(?:\r?\n|$)"
)
_EXPLICIT_TWO_PARTY_REPLY_RE = re.compile(
    r"(->|→|ответил\w*|отвечает|адресован\w*|обратил\w*|replied\s+to)",
    re.I | re.U,
)
_GAP_TOKEN_RE = re.compile(
    r"@P\d+|[А-ЯЁа-яёA-Za-z0-9_*]+(?:-[А-ЯЁа-яёA-Za-z0-9_*]+)*",
    re.U,
)


def is_meaningful_display_name(dn: str) -> bool:
    s = dn.strip()
    if not s or s in _EXEMPT_NOISE_NAMES:
        return False
    return _PROSE_PUNCT_ONLY_RE.match(s) is None


def strip_emphasis_preserving_names(text: str, display_names: list[str]) -> str:
    """Mask bound display names containing '*'/'_' (skipping marker/punctuation-only names),
    strip word-edge Markdown emphasis, and restore exact display names (R22-2..R27-2!)."""
    if "*" not in text and "_" not in text:
        return text
    placeholders: list[tuple[str, str]] = []
    masked = text
    special_names = sorted(
        {
            dn.strip()
            for dn in display_names
            if dn and ("*" in dn or "_" in dn) and is_meaningful_display_name(dn)
        },
        key=len,
        reverse=True,
    )
    for idx, dn in enumerate(special_names):
        ph = f"\x00DN{idx}\x00"
        replaced, count = re.subn(re.escape(dn), ph, masked, flags=re.I | re.U)
        if count:
            masked = replaced
            placeholders.append((ph, dn))
    stripped = _MD_EMPHASIS_STRIP_RE.sub("", masked)
    for ph, dn in placeholders:
        stripped = stripped.replace(ph, dn)
    return stripped


def normalize_for_quote_match(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").casefold().split())


_SENT_START_WORD = rf"(?:[А-ЯЁA-Z][а-яёa-z]|[АВИКОСУЯ](?={_HSPACE_CLS}+[а-яё]))"
_BARE_GEOX_APPOSITIVE_RE = re.compile(
    rf"^(?:[^\w\r\n,/&#@(\[—–\-→:;]|_)*{_HSPACE_CLS}+[*_`~«\"'„“]*"
    r"([А-ЯЁ][а-яё]{2,})"
    rf"(?:,?{_HSPACE_CLS}+(?i:писал\w*|написал\w*|пишет|сказал\w*|ответил\w*|"
    r"отвеча\w*|спросил\w*|заявил\w*|отметил\w*|сообщил\w*|добавил\w*|"
    rf"уточнил\w*|заметил\w*|указал\w*|пояснил\w*)|{_HSPACE_CLS}*:)",
    re.U,
)


def _is_bare_geox_appositive(tail: str) -> bool:
    """Return True for bare city appositives like 'Москва, писал:' or 'Москва писал:'."""
    m = _BARE_GEOX_APPOSITIVE_RE.match(tail)
    if m is None:
        return False
    word = m.group(1).casefold()
    return any("Geox" in p.tag for p in _get_morph().parse(word)[:2])


def _is_cyrillic_genitive_word(word: str) -> bool:
    parses = _get_morph().parse(word.casefold())[:4]
    if not parses:
        return False
    top = parses[0].tag
    if (
        str(top.POS) == "NOUN"
        and "Fixd" not in top
        and ("nomn" in top or "datv" in top)
        and "gent" not in top
    ):
        return False
    return any(str(p.tag.POS) == "NOUN" and "gent" in p.tag for p in parses)


def _is_cyrillic_dative_only_word(word: str) -> bool:
    parses = _get_morph().parse(word.casefold())[:4]
    if not parses:
        return False
    top = parses[0].tag
    return (
        str(top.POS) == "NOUN"
        and "datv" in top
        and not any(str(p.tag.POS) == "NOUN" and "gent" in p.tag for p in parses)
    )


def _is_genitive_owner_token(tok: str) -> bool:
    """Return True iff tok is @P*, a non-declining Latin/symbol/nickname token,
    or a Cyrillic name in genitive case (NEVER dative 'Диме' or nominative 'Дима' — R23-3)."""
    if tok.startswith("@P"):
        return True
    if not re.search(r"[А-ЯЁа-яё]", tok):
        return True
    if "*" in tok or re.search(r"\d", tok):
        return True
    if re.search(r"[^А-ЯЁа-яёA-Za-z\s-]", tok):
        cyr_parts = list(re.findall(r"[А-ЯЁа-яё]{2,}", tok, re.U))
        return not any(_is_cyrillic_dative_only_word(part) for part in cyr_parts)
    return _is_cyrillic_genitive_word(tok)


def _compile_name_re(dn_raw: str, *, allow_underscore_edge: bool) -> re.Pattern[str]:
    edge = r"[А-ЯЁа-яёA-Za-z0-9]" if allow_underscore_edge else r"[А-ЯЁа-яёA-Za-z0-9_]"
    prefix_b = rf"(?<!{edge})" if re.match(r"[А-ЯЁа-яёA-Za-z0-9]", dn_raw) else ""
    suffix_b = rf"(?!{edge})" if re.search(r"[А-ЯЁа-яёA-Za-z0-9]$", dn_raw) else ""
    parts = re.split(rf"{_HSPACE_CLS}+|(?<=\.)(?=[А-ЯЁа-яёA-Za-z])", dn_raw)
    if len(parts) > 1:
        pieces = [re.escape(parts[0])]
        for prev_p, cur_p in zip(parts, parts[1:], strict=False):
            sep = f"{_HSPACE_CLS}*" if prev_p.endswith(".") else f"{_HSPACE_CLS}+"
            pieces.append(sep + re.escape(cur_p))
        body = "".join(pieces)
    else:
        body = re.escape(dn_raw)
    return re.compile(prefix_b + body + suffix_b, re.I | re.U)


@dataclass(frozen=True, slots=True)
class ParticipantIndex:
    """Session-bound participant lookup tables shared across attribution and policy checks."""

    session_state: ObservatorySessionState
    all_participants: tuple[ParticipantAliasBinding, ...]
    all_display_names: tuple[str, ...]
    pid_to_name: dict[str, str]
    dn_to_pids: dict[str, set[str]]
    sorted_raw_dns: tuple[tuple[str, str], ...]
    punct_name_regexes: tuple[tuple[str, str, re.Pattern[str]], ...]
    owner_name_regexes: tuple[tuple[str, str, re.Pattern[str]], ...]
    token_to_pids: dict[str, set[str]]

    @classmethod
    def build(cls, session_state: ObservatorySessionState) -> ParticipantIndex:
        all_participants = tuple(session_state.list_participants())
        all_display_names = tuple(p.display_name for p in all_participants if p.display_name)
        pid_to_name = {p.participant_id: p.display_name for p in all_participants}
        dn_to_pids: dict[str, set[str]] = {}
        raw_dn_to_key: dict[str, str] = {}
        for p in all_participants:
            dn_clean = (p.display_name or "").strip()
            if len(dn_clean) >= 3 and is_meaningful_display_name(dn_clean):
                dn_key = dn_clean.casefold()
                dn_to_pids.setdefault(dn_key, set()).add(p.participant_id)
                raw_dn_to_key[dn_clean] = dn_key
        sorted_raw_dns = tuple(
            sorted(raw_dn_to_key.items(), key=lambda kv: len(kv[0]), reverse=True)
        )
        punct_name_regexes = tuple(
            (dn_raw, dn_key, _compile_name_re(dn_raw, allow_underscore_edge=True))
            for dn_raw, dn_key in sorted_raw_dns
            if any(ch in dn_raw for ch in ".!?")
        )
        owner_name_regexes = tuple(
            (dn_raw, dn_key, _compile_name_re(dn_raw, allow_underscore_edge=False))
            for dn_raw, dn_key in sorted_raw_dns
        )
        token_to_pids: dict[str, set[str]] = {}
        for p in all_participants:
            for tok in re.findall(r"[а-яёa-z]{3,}", (p.display_name or "").casefold(), re.U):
                for nf in _ru_normal_forms(tok):
                    token_to_pids.setdefault(nf, set()).add(p.participant_id)
        return cls(
            session_state=session_state,
            all_participants=all_participants,
            all_display_names=all_display_names,
            pid_to_name=pid_to_name,
            dn_to_pids=dn_to_pids,
            sorted_raw_dns=sorted_raw_dns,
            punct_name_regexes=punct_name_regexes,
            owner_name_regexes=owner_name_regexes,
            token_to_pids=token_to_pids,
        )

    def extract_mentioned_pids(self, fragment: str) -> set[str]:
        found: set[str] = set()
        for pm in ALIAS_RE.finditer(fragment):
            if pm.group(1).startswith("P"):
                pb = self.session_state.get_participant(f"@{pm.group(1)}")
                if pb is not None:
                    found.add(pb.participant_id)
        f_low = fragment.casefold()
        f_low_ws = re.sub(rf"{_HSPACE_CLS}+", " ", f_low)
        for p in self.all_participants:
            dn = (p.display_name or "").strip().casefold()
            if (
                len(dn) >= 3
                and is_meaningful_display_name(dn)
                and (dn in f_low or dn in f_low_ws)
            ):
                found.add(p.participant_id)
        for _dn_raw, dn_key, pat_re in self.punct_name_regexes:
            if pat_re.search(fragment):
                found.update(self.dn_to_pids[dn_key])
        for tok in re.findall(r"[а-яёa-z]{3,}", f_low, re.U):
            for nf in _ru_normal_forms(tok):
                pids = self.token_to_pids.get(nf)
                if pids and len(pids) == 1:
                    found.update(pids)
        if "*" in f_low or "_" in f_low:
            # Also check emphasis-stripped views so intraword Markdown ('Ди**ма**',
            # '**Д**има', '__Ди__ма', 'Ди_ма_', 'iv**an**_petrov', 'Пётр_Сем**ёнов**')
            # never hides a participant mention in composite or speaker checks (R24-1/R24-2!).
            alt_views: list[tuple[str, bool]] = []
            if "*" in f_low:
                alt_views.append((re.sub(r"\*+", "", f_low), True))
            alt_views.append((re.sub(r"[*_]+", "", f_low), False))
            for alt_low, keep_underscore in alt_views:
                for p in self.all_participants:
                    dn = (p.display_name or "").strip().casefold()
                    if len(dn) < 3 or not is_meaningful_display_name(dn):
                        continue
                    if "*" in dn or (not keep_underscore and "_" in dn):
                        continue
                    bound = r"[а-яёa-z0-9_]" if keep_underscore else r"[а-яёa-z0-9]"
                    if re.search(rf"(?<!{bound}){re.escape(dn)}(?!{bound})", alt_low, re.U):
                        found.add(p.participant_id)
                for tok in re.findall(r"[а-яёa-z]{3,}", alt_low, re.U):
                    for nf in _ru_normal_forms(tok):
                        pids = self.token_to_pids.get(nf)
                        if pids and len(pids) == 1:
                            found.update(pids)
        return found

    def mask_context_abbrs(
        self,
        raw_s: str,
        *,
        trailing_mode: Literal["unsplit", "split", "unres"],
    ) -> tuple[str, set[int]]:
        s1 = ABBR_NEVER_FINAL_RE.sub(lambda m: " " * len(m.group(0)), raw_s)
        s2 = ABBR_SENT_END_RE.sub(lambda m: " " * len(m.group(0)), s1)
        chars_s = list(s2)
        for gm in ABBR_G_OR_SM_RE.finditer(s2):
            tok_low = gm.group(0).casefold()
            after_g = s2[gm.end() :]
            before_g = s2[: gm.start()]
            nxt = re.match(r"^[ \t]+([А-ЯЁA-Z][а-яёa-z-]+)", after_g)
            is_sentence_break = False
            if nxt is not None:
                nxt_word = nxt.group(1)
                if self.extract_mentioned_pids(nxt_word) or (
                    tok_low == "г." and re.search(r"\d\s*$", before_g)
                ):
                    is_sentence_break = True
            if not is_sentence_break:
                for idx_c in range(gm.start(), gm.end()):
                    chars_s[idx_c] = " "
        trailing_name_punct_ends: set[int] = set()
        for _dn_raw, _dn_key, pat_re in self.punct_name_regexes:
            for bm in pat_re.finditer(raw_s):
                for idx_c in range(bm.start(), bm.end()):
                    if raw_s[idx_c] not in ".!?":
                        continue
                    if idx_c == bm.end() - 1 and trailing_mode != "unsplit":
                        tail = raw_s[bm.end() :]
                        if trailing_mode == "split":
                            if re.match(
                                r"^(?:[^\w\r\n(\[—–\-→,/:;&@#]|_)*?"
                                r"(?:[А-ЯЁA-Z]|@P\d+)",
                                tail,
                            ):
                                # Preserve sentence-initial two-party reply clauses like
                                # "Дима К. @P1 ответил: «q»" (R35-3), while still splitting
                                # "Тему поднял Дима К. @P1 писала: «q»" (R34-1).
                                is_init_alias_reply = bool(
                                    re.match(
                                        rf"^{_HSPACE_CLS}+@P\d+{_HSPACE_CLS}+", tail
                                    )
                                    and _EXPLICIT_TWO_PARTY_REPLY_RE.search(
                                        re.split(r"[\r\n.!?]", tail, maxsplit=1)[0]
                                    )
                                    and re.search(
                                        r"(?:^|[\n.!?])[ \t*_`~«\"'„“]*$",
                                        raw_s[: bm.start()],
                                    )
                                )
                                keep_break = not is_init_alias_reply
                            else:
                                keep_break = bool(
                                    re.match(
                                        rf"^(?:[*_`~])*?{_HSPACE_CLS}*"
                                        rf"(?:\([^)\r\n]{{1,40}}\)|\[[^\]\r\n]{{1,40}}\])"
                                        rf"{_HSPACE_CLS}+[*_`~«\"'„“]*(?:[А-ЯЁA-Z]|@P\d+)",
                                        tail,
                                    )
                                    or re.match(
                                        rf"^(?:[*_`~])*?{_HSPACE_CLS}*[—–-]{_HSPACE_CLS}+"
                                        r"(?![^—–\r\n]*[—–])[*_`~«\"'„“]*(?:[А-ЯЁA-Z]|@P\d+)",
                                        tail,
                                    )
                                )
                        else:
                            keep_break = bool(
                                (
                                    re.match(
                                        rf"^(?:[^\w\r\n,/&#@(\[—–\-→:;]|_)*"
                                        rf"{_HSPACE_CLS}+[*_`~«\"'„“]*{_SENT_START_WORD}",
                                        tail,
                                    )
                                    and not _is_bare_geox_appositive(tail)
                                )
                                or re.match(
                                    rf"^(?:[*_`~])*?{_HSPACE_CLS}*"
                                    rf"(?:\([^)\r\n]{{1,40}}\)|\[[^\]\r\n]{{1,40}}\])"
                                    rf"{_HSPACE_CLS}+[*_`~«\"'„“]*{_SENT_START_WORD}",
                                    tail,
                                )
                                or re.match(
                                    rf"^(?:[*_`~])*?{_HSPACE_CLS}*[—–-]{_HSPACE_CLS}+"
                                    r"(?![^—–\r\n]*[—–])"
                                    rf"(?:[А-ЯЁ][а-яё]|[АВИКОСУЯ](?={_HSPACE_CLS}+[а-яё]))",
                                    tail,
                                )
                            )
                        if keep_break:
                            trailing_name_punct_ends.add(idx_c)
                            continue
                    chars_s[idx_c] = " "
        return "".join(chars_s), trailing_name_punct_ends

    def is_genitive_owner_for_pids(self, tok: str, pids: set[str]) -> bool:
        has_star_name = any("*" in (self.pid_to_name.get(pid) or "") for pid in pids)
        has_under_name = any("_" in (self.pid_to_name.get(pid) or "") for pid in pids)
        check_tok = tok
        if not has_star_name:
            check_tok = check_tok.replace("*", "")
        if not has_under_name:
            check_tok = check_tok.replace("_", "")
        return _is_genitive_owner_token(check_tok)

    def extract_owner_lead(self, lead_text: str) -> tuple[str, set[str], str] | None:
        """Match '<owner noun> [up to 3 modifier/role words] <owner participant>'."""
        clean_lead = strip_emphasis_preserving_names(lead_text, list(self.all_display_names))
        m_head = _OWNER_HEAD_PREFIX_RE.match(clean_lead)
        if m_head is not None:
            head_end = m_head.end()
        elif "*" in clean_lead or "_" in clean_lead:
            orig_indices = [i for i, ch in enumerate(clean_lead) if ch not in "*_"]
            flat_lead = "".join(clean_lead[i] for i in orig_indices)
            m_head_flat = _OWNER_HEAD_PREFIX_RE.match(flat_lead)
            if m_head_flat is None:
                return None
            head_end = (
                orig_indices[m_head_flat.end()]
                if m_head_flat.end() < len(orig_indices)
                else len(clean_lead)
            )
        else:
            return None
        rest_after_head = clean_lead[head_end:]
        if not re.match(r"^[ \t]+", rest_after_head):
            return None
        line_rest = re.split(r"[\r\n]", rest_after_head, maxsplit=1)[0]

        bound_spans: list[tuple[int, int, str, set[str]]] = []
        for _dn_raw, dn_key, pat_re in self.owner_name_regexes:
            for bm in pat_re.finditer(line_rest):
                bs, be = bm.start(), bm.end()
                if any(not (be <= s or bs >= e) for s, e, _, _ in bound_spans):
                    continue
                bound_spans.append((bs, be, bm.group(0), self.dn_to_pids[dn_key]))

        clause_end = len(line_rest)
        for idx_ch, ch in enumerate(line_rest):
            if ch in ".,!?;:" and not any(s <= idx_ch < e for s, e, _, _ in bound_spans):
                clause_end = idx_ch
                break
        bound_in_seg = sorted(
            (sp for sp in bound_spans if sp[1] <= clause_end), key=lambda x: x[0]
        )

        tokens: list[tuple[int, int, str, set[str] | None]] = []
        cursor = 0
        for bs, be, btxt, bpids in bound_in_seg:
            for gm in _GAP_TOKEN_RE.finditer(line_rest, cursor, bs):
                tokens.append((gm.start(), gm.end(), gm.group(0), None))
            tokens.append((bs, be, btxt, bpids))
            cursor = be
        for gm in _GAP_TOKEN_RE.finditer(line_rest, cursor, clause_end):
            tokens.append((gm.start(), gm.end(), gm.group(0), None))

        exact_dn_set = set(self.dn_to_pids)
        for idx_t, (t_start, t_end, tok, exact_pids) in enumerate(tokens[:4]):
            if exact_pids is None and _OWNER_STOP_PREP_RE.match(tok):
                break
            if exact_pids is not None:
                if not self.is_genitive_owner_for_pids(tok, exact_pids):
                    return None
                return (tok, exact_pids, clean_lead[head_end + t_end :].lstrip())
            if idx_t + 1 < len(tokens) and tokens[idx_t + 1][3] is None:
                t2_end = tokens[idx_t + 1][1]
                span2 = line_rest[t_start:t2_end]
                pids2 = self.extract_mentioned_pids(span2)
                if pids2 and (
                    span2.casefold() in exact_dn_set
                    or re.sub(r"[*_]+", "", span2).casefold() in exact_dn_set
                ):
                    if not self.is_genitive_owner_for_pids(span2, pids2):
                        return None
                    return (span2, pids2, clean_lead[head_end + t2_end :].lstrip())
            pids = self.extract_mentioned_pids(tok)
            if pids:
                if not self.is_genitive_owner_for_pids(tok, pids):
                    return None
                return (tok, pids, clean_lead[head_end + t_end :].lstrip())
        return None

    def has_explicit_true_from(
        self, after_owner_text: str, sids: set[str | None]
    ) -> bool:
        m_from = _EXPLICIT_FROM_IMMEDIATE_RE.match(after_owner_text)
        if m_from and (self.extract_mentioned_pids(m_from.group(1)) & sids):
            return True
        m_ot = re.match(r"^от[ \t]+", after_owner_text, re.I)
        if m_ot is not None:
            after_ot = after_owner_text[m_ot.end() :]
            for sid in sids:
                if sid is None:
                    continue
                dn = (self.pid_to_name.get(sid) or "").strip()
                if dn and re.match(
                    rf"^{re.escape(dn)}(?![А-ЯЁа-яёA-Za-z0-9_])",
                    after_ot,
                    re.I | re.U,
                ):
                    return True
        return False

    def is_paren_signature(self, right_raw: str, right_s_base: str) -> bool:
        if _PAREN_SIGNATURE_RE.match(right_s_base):
            return True
        m_paren_line = re.match(
            r"^[ \t]*(?:\r?\n[ \t]*){1,2}(?:>[ \t]*)?\([ \t]*([^\r\n]+?)[ \t]*\)"
            r"[ \t.,!?;:]*(?:\r?\n|$)",
            right_raw,
        )
        if m_paren_line is None:
            return False
        paren_body = strip_emphasis_preserving_names(
            m_paren_line.group(1).strip(), list(self.all_display_names)
        ).strip()
        paren_cands = [paren_body]
        if "," in paren_body:
            head_c, tail_c = paren_body.split(",", 1)
            if len(tail_c.strip()) <= 30:
                paren_cands.append(head_c.strip())
        return any(
            (
                re.fullmatch(r"@P\d+", cand)
                and self.session_state.get_participant(cand) is not None
            )
            or re.sub(rf"{_HSPACE_CLS}+", " ", cand).casefold() in self.dn_to_pids
            or any(
                pat_re.fullmatch(cand) is not None
                for _dn_raw, _dn_key, pat_re in self.punct_name_regexes
            )
            or any(cand.lower() == dn_raw.lower() for dn_raw, _ in self.sorted_raw_dns)
            for cand in paren_cands
        )

    def is_stance_commentary(self, line_body: str) -> bool:
        m_stance = _POST_QUOTE_STANCE_COMMENTARY_RE.match(line_body)
        if m_stance is None:
            return False
        subj_str = m_stance.group("subj").strip()
        exact_p_names = {
            (p.display_name or "").strip().casefold() for p in self.all_participants
        }
        if subj_str.casefold() in exact_p_names:
            return True
        subj_tokens = subj_str.split()
        return bool(subj_tokens) and all(
            (
                self.session_state.get_participant(st) is not None
                if st.startswith("@P")
                else all(
                    any(nf in self.token_to_pids for nf in _ru_normal_forms(part))
                    for part in re.findall(r"[а-яёa-z0-9]{2,}", st.casefold(), re.U)
                )
                and bool(re.findall(r"[а-яёa-z0-9]{2,}", st.casefold(), re.U))
            )
            for st in subj_tokens
        )


def _build_quote_window(
    clean_draft: str,
    p_index: ParticipantIndex,
    *,
    left_raw: str,
    right_raw: str,
    right_s_base: str,
    do_bridge: bool,
    q_start: int,
    q_end: int,
    trailing_mode: Literal["unsplit", "split", "unres"],
) -> tuple[str, int]:
    left_m, _ = p_index.mask_context_abbrs(left_raw, trailing_mode=trailing_mode)
    stripped_tail = re.sub(r"(?:[>\-*•\s]|[*_])+$", "", left_m)
    if stripped_tail and (
        stripped_tail[-1] in (":", "—", "–")
        or re.search(r"\bследующ\w*$", stripped_tail, re.I | re.U)
    ):
        bridge_pos = len(stripped_tail)
        left_m = (
            left_m[:bridge_pos]
            + left_m[bridge_pos:].replace("\n", " ").replace("\r", " ")
        )
    w_start = max(
        left_m.rfind("\n"),
        left_m.rfind("."),
        left_m.rfind("!"),
        left_m.rfind("?"),
    )
    right_m, r_trailing = (
        (right_s_base, set())
        if trailing_mode == "unsplit"
        else p_index.mask_context_abbrs(right_raw, trailing_mode=trailing_mode)
    )
    if do_bridge:
        m_nl = re.match(r"^([ \t]*(?:\r?\n[ \t]*(?:>[ \t]*)?){1,2})", right_m)
        if m_nl:
            span_len = len(m_nl.group(1))
            right_m = (
                right_m[:span_len].replace("\n", " ").replace("\r", " ")
                + right_m[span_len:]
            )
    r_cuts = [
        pos
        for pos in (
            right_m.find("\n"),
            right_m.find("."),
            right_m.find("!"),
            right_m.find("?"),
        )
        if pos != -1
    ]
    if r_cuts:
        first_cut = min(r_cuts)
        if first_cut in r_trailing:
            first_cut += 1
        w_end = q_end + first_cut
    else:
        w_end = q_end + len(right_raw)
    return clean_draft[w_start + 1 : q_start] + " " + clean_draft[q_end:w_end], w_start


def verify_quotes_and_attribution(
    clean_draft: str,
    skeleton: FactSkeleton,
    p_index: ParticipantIndex,
    verified_aliases: list[str],
) -> tuple[str, list[str], list[RawIssue]]:
    """Verify verbatim quotes strictly against archive excerpts + quote-level speaker attribution.

    Returns (draft_unquoted, speaker_mismatches, raw_issues).
    """
    session_state = p_index.session_state
    quote_sources: list[tuple[str, str | None, str]] = []
    seen_q_src: set[tuple[str, str | None]] = set()
    for card in skeleton.excerpts:
        mb = session_state.get_message(card.alias)
        sid = mb.sender_id if mb is not None else None
        sname = mb.sender_name if mb is not None else card.sender_label
        norm_src = normalize_for_quote_match(card.text)
        if norm_src and (norm_src, sid) not in seen_q_src:
            seen_q_src.add((norm_src, sid))
            quote_sources.append((norm_src, sid, sname))
    for alias in verified_aliases:
        if alias.startswith("@M"):
            mb = session_state.get_message(alias)
            if mb is not None:
                norm_src = normalize_for_quote_match(mb.excerpt)
                if norm_src and (norm_src, mb.sender_id) not in seen_q_src:
                    seen_q_src.add((norm_src, mb.sender_id))
                    quote_sources.append((norm_src, mb.sender_id, mb.sender_name))

    verified_quote_spans: list[tuple[int, int]] = []
    speaker_mismatches: list[str] = []
    raw_issues: list[RawIssue] = []

    for qm in QUOTED_SPAN_RE.finditer(clean_draft):
        quote_raw = next(g for g in qm.groups() if g is not None)
        quote_norm = normalize_for_quote_match(quote_raw)
        if not quote_norm:
            continue
        matched_sources = [
            (sid, sname) for src, sid, sname in quote_sources if quote_norm in src
        ]
        if not matched_sources:
            raw_issues.append(
                (
                    "fabricated_quote",
                    "error",
                    "Quoted text in draft does not appear verbatim in verified excerpts.",
                    quote_raw[:100],
                )
            )
            continue

        verified_quote_spans.append((qm.start(), qm.end()))
        left_raw = clean_draft[: qm.start()]
        right_raw = clean_draft[qm.end() :]
        right_s_base, _ = p_index.mask_context_abbrs(right_raw, trailing_mode="unsplit")

        bridge_right = p_index.is_paren_signature(right_raw, right_s_base)
        post_quote_dash_body: str | None = None
        if not bridge_right:
            dash_line_m = re.match(
                rf"^([ \t]*(?:\r?\n[ \t]*(?:>[ \t]*)?){{1,2}})[*_]*"
                rf"([{_QUOTE_DASH_CHARS}~]|--|-)[ \t]*([^\r\n]+)",
                right_s_base,
            )
            if dash_line_m is not None:
                dash_sym = dash_line_m.group(2)
                line_body = right_raw[dash_line_m.start(3) : dash_line_m.end(3)].strip()
                after_line = right_s_base[dash_line_m.end() :]
                is_multi_bullet = dash_sym == "-" and bool(
                    re.match(r"^[ \t]*\r?\n[ \t]*-[ \t]+\S", after_line)
                )
                if not is_multi_bullet and not p_index.is_stance_commentary(line_body):
                    bridge_right = True
                    post_quote_dash_body = line_body

        win_unsplit, s_start_unsplit = _build_quote_window(
            clean_draft,
            p_index,
            left_raw=left_raw,
            right_raw=right_raw,
            right_s_base=right_s_base,
            do_bridge=bridge_right,
            q_start=qm.start(),
            q_end=qm.end(),
            trailing_mode="unsplit",
        )
        if p_index.punct_name_regexes:
            win_split, s_start_split = _build_quote_window(
                clean_draft,
                p_index,
                left_raw=left_raw,
                right_raw=right_raw,
                right_s_base=right_s_base,
                do_bridge=bridge_right,
                q_start=qm.start(),
                q_end=qm.end(),
                trailing_mode="split",
            )
        else:
            win_split, s_start_split = win_unsplit, s_start_unsplit
        s_start = s_start_split
        win_text = win_unsplit

        matched_sids = {sid for sid, _sname in matched_sources}
        quote_flagged_mismatch = False
        if matched_sids == {None}:
            win_unres = (
                _build_quote_window(
                    clean_draft,
                    p_index,
                    left_raw=left_raw,
                    right_raw=right_raw,
                    right_s_base=right_s_base,
                    do_bridge=bridge_right,
                    q_start=qm.start(),
                    q_end=qm.end(),
                    trailing_mode="unres",
                )[0]
                if p_index.punct_name_regexes
                else win_unsplit
            )
            q_pids_unres = p_index.extract_mentioned_pids(win_unres)
            if q_pids_unres:
                wrong_pid = next(iter(q_pids_unres))
                wrong_name = p_index.pid_to_name.get(wrong_pid, wrong_pid)
                mismatch = (
                    "Verbatim quote comes from an unresolved sender (sender_id IS NULL), "
                    f"but draft attributes it to '{wrong_name}'"
                )
                speaker_mismatches.append(mismatch)
                quote_flagged_mismatch = True
                raw_issues.append(
                    (
                        "unresolved_sender_misattributed",
                        "error",
                        mismatch,
                        win_unres.strip()[:120],
                    )
                )
        else:
            win_unres = (
                _build_quote_window(
                    clean_draft,
                    p_index,
                    left_raw=left_raw,
                    right_raw=right_raw,
                    right_s_base=right_s_base,
                    do_bridge=bridge_right,
                    q_start=qm.start(),
                    q_end=qm.end(),
                    trailing_mode="unres",
                )[0]
                if p_index.punct_name_regexes
                else win_unsplit
            )
            q_pids_split = p_index.extract_mentioned_pids(win_split)
            q_pids_fb = (
                p_index.extract_mentioned_pids(win_unres)
                if win_unres != win_split
                else q_pids_split
            )
            q_pids = (
                p_index.extract_mentioned_pids(win_unsplit)
                if win_unsplit != win_split
                else q_pids_split
            )
            bad_q_pids: set[str] | None = None
            bad_win = win_text
            if q_pids_split and not (q_pids_split & matched_sids):
                bad_q_pids = q_pids_split
                bad_win = win_split
            elif q_pids_fb and not (q_pids_fb & matched_sids):
                bad_q_pids = q_pids_fb
                bad_win = win_unres
            if bad_q_pids:
                wrong_pid = next(iter(bad_q_pids))
                wrong_name = p_index.pid_to_name.get(wrong_pid, wrong_pid)
                actual_name = matched_sources[0][1]
                mismatch = (
                    f"Verbatim quote attributed to '{wrong_name}', "
                    f"actual sender: '{actual_name}'"
                )
                speaker_mismatches.append(mismatch)
                quote_flagged_mismatch = True
                raw_issues.append(
                    (
                        "speaker_attribution_mismatch",
                        "error",
                        mismatch,
                        bad_win.strip()[:120],
                    )
                )
            elif len(q_pids) > 1 and post_quote_dash_body:
                own_hit = p_index.extract_owner_lead(post_quote_dash_body)
                if own_hit is not None:
                    _tok, owner_pids, after_owner = own_hit
                    if (
                        not p_index.has_explicit_true_from(after_owner, matched_sids)
                        and owner_pids
                        and not (owner_pids & matched_sids)
                    ):
                        wrong_pid = next(iter(owner_pids))
                        wrong_name = p_index.pid_to_name.get(wrong_pid, wrong_pid)
                        actual_name = matched_sources[0][1]
                        mismatch = (
                            f"Verbatim quote attributed to '{wrong_name}', "
                            f"actual sender: '{actual_name}'"
                        )
                        speaker_mismatches.append(mismatch)
                        quote_flagged_mismatch = True
                        raw_issues.append(
                            (
                                "speaker_attribution_mismatch",
                                "error",
                                mismatch,
                                win_text.strip()[:120],
                            )
                        )

        # Same-line dash/parenthetical owner attribution check (R16-1 + R17-2 + R19-3!)
        if (
            not quote_flagged_mismatch
            and matched_sids != {None}
            and not post_quote_dash_body
        ):
            m_same_dash = re.match(
                rf"^[ \t]*[.,]?[ \t]*(?:[{_QUOTE_DASH_CHARS}]|-{{1,2}})[ \t]*([^\r\n]+)",
                right_raw,
            )
            same_body: str | None = None
            if m_same_dash is not None:
                same_body = m_same_dash.group(1).strip()
            else:
                m_same_paren = re.match(r"^[ \t]*\([ \t]*([^\r\n]+)\)", right_raw, re.U)
                if m_same_paren is not None:
                    same_body = m_same_paren.group(1).strip()
            if same_body:
                own_same = p_index.extract_owner_lead(same_body)
                if own_same is not None:
                    _tok_s, owner_pids, after_owner = own_same
                    pre_quote_str = clean_draft[s_start + 1 : qm.start()]
                    pre_quote_pids = p_index.extract_mentioned_pids(pre_quote_str)
                    is_truthful_cont = bool(
                        (pre_quote_pids & matched_sids)
                        and _PRE_QUOTE_SPEECH_ATTR_RE.search(pre_quote_str)
                        and _SAME_LINE_TRUTHFUL_CONTINUATION_RE.match(after_owner)
                    )
                    if (
                        not is_truthful_cont
                        and not p_index.has_explicit_true_from(after_owner, matched_sids)
                        and owner_pids
                        and not (owner_pids & matched_sids)
                    ):
                        wrong_pid = next(iter(owner_pids))
                        wrong_name = p_index.pid_to_name.get(wrong_pid, wrong_pid)
                        actual_name = matched_sources[0][1]
                        mismatch = (
                            f"Verbatim quote attributed to '{wrong_name}', "
                            f"actual sender: '{actual_name}'"
                        )
                        speaker_mismatches.append(mismatch)
                        raw_issues.append(
                            (
                                "speaker_attribution_mismatch",
                                "error",
                                mismatch,
                                same_body[:120],
                            )
                        )

    if verified_quote_spans:
        chars = list(clean_draft)
        for s_idx, e_idx in verified_quote_spans:
            for pos in range(s_idx, e_idx):
                chars[pos] = " "
        draft_unquoted = "".join(chars)
    else:
        draft_unquoted = clean_draft
    return draft_unquoted, speaker_mismatches, raw_issues


def verify_alias_speaker_attribution(
    draft_unquoted_kept: str,
    p_index: ParticipantIndex,
) -> tuple[list[str], list[RawIssue]]:
    """Verify @M* alias speaker consistency, unresolved-sender isolation, and anaphora."""
    speaker_mismatches: list[str] = []
    raw_issues: list[RawIssue] = []
    session_state = p_index.session_state

    prev_sentence_pids: set[str] = set()
    for sentence in SENTENCE_SPLIT_RE.split(draft_unquoted_kept):
        m_aliases = [
            f"@{m.group(1)}"
            for m in ALIAS_RE.finditer(sentence)
            if m.group(1).startswith("M")
        ]
        mentioned_pids = p_index.extract_mentioned_pids(sentence)
        effective_pids = mentioned_pids
        if (
            m_aliases
            and not effective_pids
            and prev_sentence_pids
            and _ANAPHORIC_START_RE.match(sentence)
        ):
            effective_pids = set(prev_sentence_pids)
        prev_sentence_pids = set(mentioned_pids) if mentioned_pids else set()

        if not m_aliases or not effective_pids:
            continue

        for m_alias in m_aliases:
            mb = session_state.get_message(m_alias)
            if mb is None:
                continue

            if mb.sender_id is None:
                wrong_pid = next(iter(effective_pids))
                wrong_name = p_index.pid_to_name.get(wrong_pid, wrong_pid)
                mismatch = (
                    f"{m_alias} has unresolved sender (sender_id IS NULL), "
                    f"but draft attributes it to '{wrong_name}'"
                )
                speaker_mismatches.append(mismatch)
                raw_issues.append(
                    (
                        "unresolved_sender_misattributed",
                        "error",
                        mismatch,
                        sentence[:120],
                    )
                )
                continue

            if (
                mb.sender_id in effective_pids
                and len(effective_pids) >= 2
                and _EXPLICIT_TWO_PARTY_REPLY_RE.search(sentence)
            ):
                continue

            if mb.sender_id not in effective_pids:
                wrong_pid = next(iter(effective_pids))
                wrong_name = p_index.pid_to_name.get(wrong_pid, wrong_pid)
                mismatch = (
                    f"{m_alias} attributed to '{wrong_name}', "
                    f"actual sender: '{mb.sender_name}'"
                )
                speaker_mismatches.append(mismatch)
                raw_issues.append(
                    (
                        "speaker_attribution_mismatch",
                        "error",
                        mismatch,
                        sentence[:120],
                    )
                )
    return speaker_mismatches, raw_issues
