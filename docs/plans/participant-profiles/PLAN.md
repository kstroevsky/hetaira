# Many-sided profiles of the people in a chat

Status: plan, nothing is built yet. Written against branch `feat/community-assistant`, commit `8688233`.
Evidence: [RESEARCH.md](RESEARCH.md). Source list for machines: [sources.json](sources.json).
Marks such as [PARK15] point to a source in RESEARCH.md. Marks such as E1 point to our own small simulation (RESEARCH.md, section 4). B-1, M-1 and so on (with a hyphen) are numbered items of this plan.
Code paths without a folder are under `backend/src/prometheus_observatory/`.

---

## 1. What and why, on one page

**The wish.** Today a portrait shows how often a person writes, asks and gets replies. The owner wants to know much more: what part each person plays, how they talk and explain, with whom and about what they come alive, what others ask them about, what they told the chat about themselves, how all this changed, and, where it is sound, something psychological.

**The main finding.** Most of the wish can be met, but not with personality labels.

- A chat shows **what a person does in a given situation**. In Reddit posts about three quarters of the variation of psychological scores is inside the same person, not between people [STATE26].
- **Personality read from text is weak.** The best known result needs at least 1,000 words per person, a model trained on tens of thousands of people, and reaches a correlation of about .38 with a questionnaire [PARK15]. New language models reach about .18 to .31 [MAREN25]. That is too weak to say anything about one person.
- **Language models invent people.** In a test of 12 models, 35–49% of the statements about a user went further than the data [MIRA26].

**So the profile is built from four kinds of statement.**

1. *Habits*: "Usually answers questions with a long explanation", with messages that show it and messages that do not.
2. *If – then*: "In talks about bicycles asks clearly more often than elsewhere, and more than the topic makes others ask."
3. *Said about self*: "Said on 12 March 2025: is learning to play the drums", with a link, and with an expiry date.
4. *Path*: when the person came, whom they met first, how their part changed.

**What is new here** (section 4): counting days instead of words, if–then patterns that are compared with what the same situation does to the others, seeing a person from the side of different partners, a "said on this date" record that keeps out jokes, quotes and other people's words, a filter that holds an item back unless *every word* is known to be harmless, and a recognition test that a written portrait must pass before it is shown.

**An honest warning.** Many people will have a short profile. The rules ask for 20, 40 or 80 separate active days, depending on how rare a behaviour is. A few dozen people in a large chat pass the main limits. If–then patterns will exist for even fewer. The screen says "too little data" instead of guessing.

**First useful step.** Phase 0 (section 18) repairs errors in today's portraits. It needs no new tables.

---

## 2. What exists now

| № | What the code does today | Where | Verdict |
|---|---|---|---|
| B-1 | The portrait counts messages, questions, long messages, replies, partners, disputes, and picks example messages | `portraits.py:2427`, `portraits.py:2889` | Keep and extend |
| B-2 | Forwarded texts count as the person's own words: `portraits.py` never looks at the "forwarded" mark, and its light message records have no such field | `portraits.py:184` | **Wrong.** Repair in phase 0 |
| B-3 | The new assistant already reads the mark | `owner_report.py:469` | Reuse |
| B-4 | A question is any text with "?", also inside a link | `portraits.py:169`, `snapshot_facts.py:64` | Weak. `chat_rules/questions.py:21` is better |
| B-5 | "Average of the other participants" is in fact pooled over all *messages* of the others, so heavy writers dominate it | `portraits.py:2530`; caption `ParticipantPortraitPanel.tsx:599` | **Misleading.** In E7 the pooled value differed from the median person by 12% in a typical chat and by 32% in one chat of ten |
| B-6 | Accounts linked only as "suspected" are joined too, when the reader opens the joined view | `portraits.py:2456`, `identity.py:41` | Wrong for person-level statements. `owner_report.py:193` uses only confirmed links |
| B-7 | People on the "excluded" list stay visible in portraits of archives that were imported earlier: no portrait code reads the list | list used in `owner_report.py:127` and `importers/service.py:240`; not in `portraits.py` | **Gap.** Closed by C-1 and C-2 |
| B-8 | "Typical" examples are the most answered and the longest messages. "Contrast" examples are the longest unanswered and the shortest one | `portraits.py:2562`, `portraits.py:2617` | Weak: neither is typical nor a counter-example |
| B-9 | Slice comparison (period, partner, topic, purpose) compares only the share of answered messages | `portraits.py:76`, `portraits.py:3619` | Keep; P-12 and P-13 do the rest |
| B-10 | "Roles in the exchange" are given by quartile: the top quarter always becomes "structural mediator" and so on | `observatory.py:1004`, `observatory.py:1018`; shown at `ObservatoryOverview.tsx:454` | **Misleading.** In E5 a chat with no real roles still had 25% "mediators", and the measure followed the number of messages (rank correlation .93) |
| B-11 | Computed for each person but not shown: unanswered examples, messages too recent to judge, list of conversations | `portraits.py:2773`, `portraits.py:2944`, `portraits.py:2902` | Use in P-1 and evidence |
| B-12 | The private assistant computes nine measures for *every* person, but shows only the owner's | `owner_report.py:547`, `owner_report.py:624` | Best base for P-2 to P-5 |
| B-13 | Shared rules for questions, talks, kinds of message, thanks | `chat_rules/questions.py:21`, `chat_rules/talks.py:21`, `chat_rules/kinds.py:10`, `chat_rules/kinds.py:13` | Reuse |
| B-14 | Topics are nouns that other people pick up. There is a one-person mode | `mcp_observatory/topics.py:178`, `mcp_observatory/topics.py:245`, `mcp_observatory/period_dossiers.py:458` | Reuse, but it has no filter for sensitive subjects |
| B-15 | Copying the owner's data to a newly imported archive matches people by their Telegram number | `owner_assistant.py:436`, `owner_assistant.py:587` | Reuse for C-6 |
| B-16 | Saved portrait answers, with message excerpts, are stored compressed in the database | `portraits.py:2403`, `read_cache.py:760`, `models.py:2462` | Removal must clear them (C-2) |
| B-17 | The MCP server refuses rankings of influence, "psychological portrait", "personality type", diagnoses, "who lies" | `mcp_observatory/profiles.py:804`, `mcp_observatory/profiles.py:756` | Stays as it is |
| B-18 | Agreement and dispute come from short word patterns | `analyzer.py:41` | Too weak for a person; wait for the tone plan |
| B-19 | Rewording by `qwen3:4b` is off: of 114 accepted texts read by hand, 10 said something false | `docs/adaptive-mcp-observatory.md:95` | Written portraits use templates only (section 10) |
| B-20 | After a plain JSON import, the names of people who reacted survive in the stored raw data (if the export had them). Merged imports lose them | `importers/telegram.py:363`, `importers/service.py:733`, `importers/merger.py:342`, `importers/merger.py:1608` | Important for the tone plan (X-2) |
| B-21 | The annotation manual forbids inferring traits, influence and power | `docs/annotation-manual-ru.md:10` | This plan keeps to it |

---

## 3. Rules that hold for every statement about a person

**M-1. Only own words count.** `own(m)` is the text of message *m* without forwarded messages, lines that start with ">", quote blocks, links and code. Forwards and quotes are somebody else's words, the person only passes them on [GOFF79]. In an earlier tool forwarded mail filled people's portraits with words that were not theirs [THEM06].
*Limit until the import is repaired.* The import joins all parts of a text and forgets which part was a quote, a link or code (`importers/telegram.py:21`). Only a single JSON import still keeps the raw message. After a merged or an HTML import `own_text()` finds only ">" lines, link patterns and text between backticks; a quote block without such a sign counts as the person's own words. For habits this is a small error. For P-17 it is a false fact (somebody else's «я играю на гитаре»), and for P-8 a false word. So for merged and HTML archives P-8 and P-17 are `off` until the spans are stored (REP-14 of the tone plan) and the archive is imported again.

**M-2. Activity day.** A new day starts at the quietest hour of the chat, not at midnight, so one evening talk is not split in two. `day(t) = floor((t − h0) / 24 h)`, where `h0` is the hour with the fewest messages in the archive.

**M-3. Value and its range.** On active day *d* a person has `n_d` cases and `k_d` hits. The value is `Σk_d / Σn_d`. The range comes from drawing whole days with replacement 1,000 times and taking the middle 90%. The random seed is made from run, person and measure, so a repeat gives the same numbers. For "differs" (M-6) the middle 99% of 2,000 draws is used.

**M-4. Enough data?** Messages of one day are alike. Two hundred messages on 4 days say much less than two on each of 100 days. In E1, 200 messages on 4 days repeated themselves with r = .39; on 50 days r = .79. A random split of messages would have reported .94 and .86, far too good.
There are two questions, and they need two gates.

*Gate 1, for a plain statement about one person* ("usually answers with a long text"). The question is: is the value known well enough? Needed: the floor of days below, **and** a narrow range (M-3): half of its width is at most 10 percentage points, and the upper end is at most 2.5 times the lower end. Then the word follows from the range: «обычно» if the lower end is 50% or more, «часто» if it is 20% or more, «редко» if the upper end is 10% or less (here the second condition of width is dropped). Else no line. «Редко» is not used for P-3 to P-5, it would sound like a reproach. If the value lies inside the middle half of the group, the line adds «как и большинство здесь». Measures that are no shares (days per week, median words) get a rounded number instead of a word, if the upper end is at most 1.5 times the lower.

*Gate 2, for "differs from similar people"* (M-6). The question is: does the measure tell people apart? Needed: the same floor and reliability `R(D) ≥ 0.70`:
- One-day agreement `ρ1`: how much of the variation of day values lies between people (intraclass correlation, one-way, people with at least 10 active days).
- Reliability after *D* days: `R(D) = D·ρ1 / (1 + (D−1)·ρ1)`. This is the Spearman–Brown rule [SPEA10].
- Days needed for reliability .70: `D* = 0.70·(1−ρ1) / (0.30·ρ1)`.

The floors:

| How often the behaviour happens | Floor | What E1 gave at the floor |
|---|---|---|
| Often (25% of cases or more) | 20 active days | .68–.76 |
| Usual (5–25%) | 40 active days | .72–.83 |
| Rare (under 5%) | 80 active days | .73–.84 |

- *Why two gates.* The first version of this plan asked for `R(D) ≥ 0.70` everywhere. Reliability compares people, so it is near zero when all people do the same. In E18 everybody answered at length in 60% of cases: `R` was .00–.12, and nobody would have got a line, although after 40 days 82% of the people had a narrow range, no word was wrong, and in a second sample the word held for 99%.
- The width is the stricter gate for few days: with 20 days only 6–32% of people pass it, with 40 days 78–96% (values of 30% and 60%).
- For the archive as a whole: odd against even days, corrected by the same rule, over at least 20 people. Under .60 the measure gives no "differs" lines to anybody. Plain statements stay; V-19 checks them.
- The same order of size comes from published data. Serbian speakers and writers had one-occasion agreement of .13 and .16 [SERB20], which gives about 16 and 12 occasions for .70.
- An effect that is solid for a group can still be useless for telling people apart [HEDG18]. So the reliability check is done for people, not for the chat.

**M-5. A fair comparison group.** Not the average. The group is people with 0.5 to 2 times as many own messages who were active in at least half of the same months. If that gives fewer than 10 people, use 0.33 to 3 times. If still fewer, there is no comparison. Show the median and the middle half. Reason: averages over unlike people can even reverse the picture [BARB16].

**M-6. "Differs from similar people"** needs gate 2 of M-4 and both of these: the whole **99%** range lies above the upper quartile (or below the lower one), **and** the value is at least 1.5 times the median (or 1.5 times smaller). Why 99%: a profile has about seven habits. With the 90% range of the first version one habit marked 5% of people when nobody really differed (E9; quartile labels: 51%), and 16% of profiles had at least one false "differs" (E17). With 99% it is 4%. The price: of real twofold differences 58–61% are found instead of 72–87%.

**M-7. Many tests.** Inside one run all if–then tests, and separately all tests of pairs (P-13), are corrected together (Benjamini–Hochberg, 10%) [BENJ95]. For "differs" the 99% range of M-6 does this work: it is close to 10% divided by seven habits. Correcting all people and habits together gives almost the same result (E17: 1% false when nobody differs, 58–62% found), but then the line of one person would depend on the data of all others.

**M-8. Counter-examples are required.** Each statement carries 3 messages that fit, from 3 different days and near the person's usual length, and 1–2 from the same situation that do not fit. Without a counter-example the screen says «Обратных примеров не нашлось». A link opens the message with its surroundings, because the same act can mean different things in different scenes, as a twitch and a wink do [GEER73]. Looking for cases against one's own reading is a basic rule of qualitative research [LINC85].

**M-9. Five states, never a bare zero:** `shown`, `little_data`, `unstable`, `no_group`, `off`.

**M-10. No ranking, by construction.** The API returns one person or one pair. No route returns people sorted by a measure. Test Q-7 guards this.

---

## 4. The eight ideas

Each has: what is known, what is our own combination, and the smallest test that could kill it.

### I-1. Count days, not words
- **Known.** People ask "how many words are enough?" and get 1,000 [PARK15], or 2,500–5,000 for literary style [EDER15]. Split-half reliability is old [SPEA10].
- **Ours.** The unit is a separate day. Each archive computes its own limit, for each behaviour.
- **Kill test.** Cut the archive in two by time. If statements with `R ≥ .70` agree with the later half less than r = .50, the gate does not work for this chat and the limit goes up, or the measure goes off.

### I-2. If – then instead of traits
- **Known.** People are stable in *patterns*: the same child is calm with peers and angry with adults [SHOD94], [MISC95]. One person covers almost the whole range of a trait within weeks [FLEE01], although people's averages stay stable [FLEE09]. In the camp study each score was first standardised inside its situation, so that what a situation does to everybody is gone. Even then the patterns of one child repeated themselves only moderately: on average .47 for verbal aggression, .19 for friendly talk [MISC95].
- **Ours.** Situations are taken from a chat: partner, topic, purpose, size of the talk. Acts are countable. The test shuffles whole days, so a single lively evening cannot create a pattern. And it compares the person's difference with the difference of the others in the same situation: if a topic makes everybody ask, that is a property of the topic, not of the person.
- **Numbers from E2 and E15.** A naive test gives 32–60% false patterns. The day test alone (first version of this plan) had a second fault: with one topic that makes everybody ask more, it wrote a "personal" line about 28 of 40 people (30 days inside, 90 outside) or 35 of 40 (60 and 120). With the comparison it writes 0 to 0.2 of 40. Of patterns that are really personal (three times the odds, one in ten) it finds 16% with 30 and 90 days, 68% with 60 and 120, and 4–11% of the shown lines are false. So near the minimum five of six strong patterns stay unseen. That is the price.
- **Kill test.** Patterns found in the first half of the archive must keep their direction in the second half in at least 80% of cases.

### I-3. The same person from the side of different partners
- **Known.** In first-date talks the number of questions depended about one third on the person, one sixth on the partner, one third on the pair [QUES19]. In friendships support depended 13–22% on the giver and 34–62% on the pair [SRMF26]. The method is the Social Relations Model [KENN84]. That people adapt their speech to the listener is an old finding [BELL84]; students texted 12–13% slang to friends and partners and 8% to others [HOLT11]. In one person's archive with 104 partners the kind of relation could partly be read from the language [LOOK19].
- **Ours.** The model is applied to one chat with very uneven data, and its result decides *what may be said*. If a habit belongs mostly to pairs, the profile must not present it as a property of the person.
- **Numbers from E6.** With about 4,000 directed replies the shares are useless (error ±.3). With 12,000 the estimates scatter by about .13, with 40,000 by .05 (one standard deviation, 6 repeats each, so rough). Single pairs become readable (r ≈ .8 with the truth) only after 30 days of exchange.
- **Numbers from E19.** How exact a share is depends on the number of *people*, not of messages. When whole people are drawn again, the 95% range is right in 96–100% of cases, but it is wide: ±.31 with 40 people, still ±.16 with 150 people and 6,000 pairs. So the plan shows words, not shares. The most useful word works well even in a small chat: a habit that belongs to the partners and pairs (true share of the person .05) is recognised in 98–100% of cases, and a real habit of the person (.30 or .42) was never taken for one.

### I-4. "Said on this date" instead of "is"
- **Known.** Historians who build databases of people store *what a source says*, not what is true [BRAD05], [FACTOI]. Doctors' notes are read by an algorithm that checks: denied? long ago? only possible? about somebody else? [CONT09]. Sociology separates the one who speaks from the one whose words they are [GOFF79].
- **Ours.** These three fit together. Their questions are exactly the errors of a chat: "I do not play", "used to play", "if I played", "my friend plays", "he wrote: I play". Added: an expiry date and a closed list of allowed subjects. A recent scheme for personal facts in English dialogues also stores referent, time and validity; two people agreed on all three about equally well: kappa .68, .75 and .67 (315 examples) [FACT26]. So these labels can be read by people with fair agreement, and a check by one careful reader (S-5) makes sense. About one answer in ten still differed, so the check needs clear rules for "who" and "when".
- **Numbers from E3** (143 invented Russian messages, written before the rules): with a list of known hobbies 37 of 50 true items found, 4 wrong objects, none of 93 traps accepted. Without the list 23 wrong answers.
- **Warning from research.** A Dutch copy of the clinical algorithm did well on denial and on "somebody else", but poorly on "long ago" (F .26–.54) and "only possible" (F 0–.44) [CONT14]. So past and plans need their own Russian rules and their own check.

### I-6. What only this person brought
- **Known.** Groups build their own small culture [FINE79], and shared rituals can work in online threads too [DIMA18]. Whether a new word lives depends on how many different people use it [ALTM11]; later studies find that social spread matters less than the contexts of a word [STEW18], and that new words take hold better when members with strong ties adopt them [TRED18]. Key people in a network can be found by removing them [BORG06].

### I-7. Path in the chat, against people who came at the same time
- **Known.** On two beer sites newcomers first took over the group's language and later stopped following it [DANE13]. But on Wikipedia the active editors were active from the first day [PANC09], and on Reddit an average curve said the opposite of the curves of each entry group [BARB16].

### I-8. A portrait must be recognisable
- **Known.** People accept a vague text as an exact portrait of themselves: 4.26 of 5 points in the classic class experiment [FORE49]. Profiles look alike because all people resemble the average [FURR08]. A real chart can be tested by hiding it among false ones [WICK10]. Portraits drawn from data have a long history [DONA10], [PEOP99], but they were rarely tested in this way.

---

## 5. The profile: dimensions

Common to all: own words (M-1), range (M-3), gate (M-4), group (M-5), "differs" (M-6), examples (M-8), sensitive filter N-7. Only deviations are named below. Harm for each dimension is in section 20.

**Stability** for every dimension is reported in two ways: over time (first against second half of the person's days) and across partners (I-3).

### Place in the chat

**P-1. Участие (taking part).**
Definition: on how many days the person writes. Formula: active days per calendar week, by month. Unit: days per week. Minimum: 8 weeks between first and last message. Range: resample weeks. Group: people who arrived in the same half-year. Misleads: gaps in the export; second accounts. Check: must equal a direct count on a test chat. **Hours of the day are not shown**: they reveal sleep and time zone.

**P-2. Начинает разговоры (starts talks).**
A talk is a chain with gaps of at most 10 minutes or explicit replies (`chat_rules/talks.py:21`). Formula: talks started by the person in which at least two other people wrote ÷ all talks started by the person. Also the plain number per active week. Unit: share, count. Minimum: 20 started talks on 20 days. Misleads: a talk in a busy hour looks like a continuation of the previous one. Check: the owner marks 50 talk starts; under 80% right, the measure goes off.

**P-3. Отвечает на вопросы (answers questions).**
Formula: own turns that are an explicit reply to a question of somebody else ÷ all own turns. A turn is a row of own messages with gaps under 2 minutes (as in P-6), so that nobody looks less helpful by splitting a thought. Unit: share. Minimum: usual-behaviour floor (40 days). Misleads: answers without the reply button are not seen; joking replies count. The first version divided by the *questions of others*. That measures how much somebody writes: with one and the same habit for all, 18% of people "differed", and the value followed the messages per day (rank correlation .85). Divided by own turns: 2% and .03 (E16). Check: 100 pairs read by hand, at least 80% real answers.

**P-4. Встречает новых (meets newcomers).**
A newcomer message is one of the first five messages of a person who first appears more than 90 days after the start of the archive (same limit as `portraits.py:91`). Formula: newcomers whose first reply came from this person, as a count with dates. Unit: count. Minimum: 5 newcomers on 5 days. No share, no comparison. Misleads: old members with new accounts. Why it is worth showing: in six newsgroups newcomers who got a reply came back more often [JOYC06].

**P-5. Благодарит, получает благодарность (gives and receives thanks).**
Formula: explicit replies with a thanks word (`chat_rules/kinds.py:10`), given and received, per 100 replies. Minimum: rare floor (80 days). Misleads: people often feel thanks and do not write it [GRAT19]; "спасибо" can be sarcastic (needs X-3). The tone plan gives no irony mark, so only received thanks after an answer are shown.

### How the person writes

**P-6. Объясняет подробно (explains).**
Formula: replies to questions with at least 30 own words ÷ all replies to questions. Second line: median own words per message. Minimum: 40 days. Misleads: a few people split one thought into five messages, so messages by the same person within 2 minutes are joined first.

**P-7. Спрашивает (asks).**
Formula: own messages that are questions by `chat_rules/questions.py:21` ÷ own messages. Minimum: 40 days. Check: 100 messages, at least 85% right. Misleads: rhetorical questions. The form of a sentence does not decide whether somebody wants to know something [HERI12].

**P-8. Свои слова и знаки (own words and signs).**
Definition: expressions this person uses clearly more often than similar people. Formula: log-odds with a prior taken from the whole chat [MONR08], counted once per day, so a single evening cannot create a habit. Shown: at most 8, each used on at least 10 days, with z ≥ 3 in both halves. Russian linguistics has a name for this kind of description: a speech portrait [ESIP24]. Emoji, brackets and their personal meaning come from the tone plan (X-1). Never offered as a way to recognise a person elsewhere: writing style can identify people [ZHUJ21]. Style signals of literary texts need thousands of words [EDER15], sometimes under 2,000 [EDER17]; the day rule is stricter for one word. Misleads: words of a topic. Therefore nouns of the person's main topics are removed first, and names and nicknames of members too.

**P-9. Шутит (jokes).** and **P-10. Возражает (objects).**
P-9 shows only what the tone plan can say about signs («смеётся скобками, а не “ахах”»), see X-1. No share of jokes. P-10 is `off`: there is no reliable mark for objections, and word patterns are too weak (B-18). It opens only if such a mark reaches a precision of at least .80 on Russian chat messages. The four "humour styles" are not used: in three of the four scales humour is not the main source of the differences between people [RUCH17]. If P-10 ever opens, objection is described as an act ("gives a reason", "asks what was meant"), never as "conflict person".

### With whom and about what

**P-11. Главные темы (main topics).**
Topics come from `mcp_observatory/topics.py:178` and pass N-7 word by word. Formula: number of separate talks in which the person used the topic. Shown: up to 5 topics that occur in at least 2 talks in *each* half of the person's days. Minimum: 20 talks. E8: with 20 talks this shows 1–2 topics, 90% of them right; with 40 talks 2–3, 86% right. A line by month shows interest that rises and fades. On Reddit half of the active users changed their field at least once in 7 months [EVIN19], while the reading interests of one group held for a year or more [READ26]. So a topic without a mention for 180 days moves to «Раньше».

**P-12. Если – то (if – then).**
Acts: asks, explains, thanks, shares a link; later jokes. Situations: up to 5 main topics, up to 5 partners, reply to a question, newcomer in the talk, two people against five or more.
Statistic:
1. `p1`, `p0`: mean over the person's days of `k_d/n_d` in X and outside X.
2. `θ`: what the situation does to the others. For each other person with at least 10 days in X and 30 outside, take `logit(p1) − logit(p0)` (half a case added); `θ` is the median, `s` its standard error. At least 5 such people, else `no_group`.
3. `e = expit(logit(p0) + θ) − p0`: the difference that the situation alone would make for this person.
4. `T = (p1 − p0 − e) / √(v1/D1 + v0/D0 + s_e²)`, where `v` is the variance between days and `s_e = s·m(1−m)` with `m = p0 + e`.

Test: subtract `e` from the days in X, then shuffle the labels between days; on a day that has both, swap the two values. The statistic is divided by its own error in every shuffle, because busy situations also vary more. First 600 shuffles, then 20,000 if p < .02.
Shown if: at least 30 days in X, 60 outside; M-7 passed; `p1` is at least 1.5 times `p0` **and** at least 1.5 times `p0 + e` (or as much smaller); same direction in both halves, with and without `e`. For partners only lines with "more" are shown, never "less" (as in P-13).
Text: «В разговорах про X спрашивает заметно чаще, чем обычно». **No factor.** Only strong results pass the test, so the found factor is too large: a true 1.8 appears as 2.6 at 30 and 90 days, as 2.1 at 60 and 120 (E15). The help window shows both shares with their ranges and says: «Найденная разница обычно больше настоящей». Known error among shown lines: up to about one in ten.
If `θ` itself is large, that is a finding about the chat («В разговорах про X все спрашивают чаще»). It belongs to the topic's page, without names.

**P-13. С кем оживает (with whom they come alive).**
Model: `logit(y_ij) = μ + a_i + b_j + r_ij + e_ij`. Here *i* writes to *j*, `a` belongs to the writer, `b` to the partner, `r` to the pair. The size of `e_ij` is known from the number of cases. Fit by REML on pairs with at least 3 days of exchange. Acts: long replies, questions, length of the talk.
Shown for the chat: words, no shares. The ranges come from drawing whole *people* again (500 draws, quick moment estimates; REML is used only for single pairs). Drawing pairs is wrong, because pairs of one person are alike: such a 95% range held the truth in 75% of cases. «Больше зависит от самого человека, чем от собеседника» (or the reverse) if the 90% range of the difference lies on one side of zero. If the upper end of the person's share is under .20, this act is not a habit of persons: its lines disappear from all profiles, and P-12 with partners stays.
Shown for a pair: only `r_ij > 0`, at least 30 days, and the test of P-12 with "writes to *j*" as the situation (so what *j* does to everybody is taken off); M-7 passed. **Negative pair effects are never shown.** "Colder with X" would be read as a verdict about a relationship.

### Knowledge and contribution

**P-14. О чём спрашивают (what they are asked about).**
Formula per topic: at least 5 questions addressed to the person by at least 3 people on at least 5 days, and the person answered at least 3 of them. "Addressed" means a reply, or a mention that carries the member's number if the export has it. A plain @name cannot be matched safely. Order inside one person: `z = (a − q) / √(a + q)`, where *a* is how many questions on the topic the person answered and *q* how many they asked. On a Java forum this simple measure matched human judges slightly better than PageRank-like ones [ZHAN07]. In Usenet groups "answer people" could be seen from their reply patterns [WELS07]. Text: «Сюда приходят с вопросами про X: 9 вопросов от 5 человек». Never "expert", never "knows best". Misleads: a question in a reply can be about the last joke and not about knowledge; being asked is not being right. Check: 50 questions read by hand, at least 80% really about the topic.

**P-15. Что принёс только этот человек (contributions).** See I-6.
(a) Questions of others with exactly one answering person: count, topics, examples. (b) Words: not in the dictionary of `pymorphy3`, first own use by this person, later used by at least 3 others on at least 3 later days, not present earlier in a forward. Label: «Впервые в архиве встретилось здесь». Not "invented". Such a word is on no built-in list, so it needs a yes in N-13. Heavy writers will be first by luck: in E7 three people wrote 38% of all messages. So the count is shown only next to the number expected from their share of messages.

### Path and what was told

**P-16. Путь в чате (path).** Four facts with dates.
Arrival: first message, who replied first. Learning: distance of the person's language from the chat's language in the same 28 days, `H = −(1/N) Σ log2 P_others(w)`, with fixed samples of 500 words, minus the median of old members; only windows with 500 own words. Centre: share of active people with whom the person exchanged replies in that window. Leaving: last message, said only if silence is over 60 days and over 3 times the person's longest usual pause. **No forecast of leaving**: published models are barely better than a coin on this [ROWE13]. Nothing is shown for people already present in the first 90 days except the centre line.

**P-17. Сказано о себе (said about self).** Section 7.

**P-18. Рассказы (stories).**
Everyday small stories are where people show who they are [GEOR13]. Rule: own messages within 5 minutes, together at least 40 words, at least three past-tense verbs with "я" or a first-person context, not forwarded, passed by N-7. Shown: only a list of dates and links «Рассказы: 6», no summary. Minimum: 3. Check: 50 found, at least 80% are stories about something that happened to the writer; otherwise off.

---

## 6. Psychological typologies: what we do with each

Class 1: becomes a plain description of behaviour. Class 2: an estimate.

| № | Typology and claim | What research says about reading it from text | Class and reason |
|---|---|---|---|
| T-1 | **Big Five**: five broad trait dimensions. The best supported model of personality | Word counts: strongest links with self-report .08–.14, with observers .18–.39 (31 samples, 85,724 people, English) [KOUT22]. Trained model on Facebook .35–.43 [PARK15]. Meta-analyses of computer models: .30 [HINDS24], .26–.30 for written language [MORE21]. Early large studies: largest link .23 with about 115,000 words per person [YARK10], and weak links in student essays [PENN99]. Only about 20% of 220 studies tested on properly separate data [NOVI21]. Language models: at most .27 from interviews [INTER25], .18–.31 from two years of Italian posts [MAREN25]. A model trained on one text type falls from .21 to .09 on another [BERG23]. People who know somebody well judge better than strangers [CONN10], and strangers judge openness best from essays [BORK16]. | **2**, by questionnaire. **1** for the acts behind it |
| T-2 | Big Five in Russian | VKontakte, about 630–1,020 people, only high against low groups: 62–74% right, where guessing gives about 50% [STAN19]. A large open set exists without published prediction results [RUAD22] | As T-1. No text model |
| T-3 | **HEXACO**: adds Honesty–Humility | Honesty–Humility and words of fairness: odds ratio 1.08, other links not significant (n = 901) [HONE23] | **3.** The extra scale judges honesty, which is forbidden for others |
| T-4 | **Schwartz values** | Dictionary against questionnaire: r .10–.16 on Facebook, .12–.31 in essays [PONI20] | **3** as a trait. What people talk about is P-11 |
| T-5 | **Motives** (achievement, affiliation, power) | Coding by model equals human coders, but on stories written for a picture test [MOTI25]. Nothing for chat | **3** |
| T-6 | **Attachment style** | Word counts explain 36–54% of expert codes, but in a one-hour interview about childhood [WATE16] | **3.** Wrong material, and close to clinical use |
| T-7 | **Interpersonal circle** (dominant–submissive, warm–cold) | Dominance in chat coded with kappa .75 in work groups [DOMI20] | **1**: starts, answers, thanks, objects (P-2 to P-10). No position on the circle |
| T-8 | **Humour styles** | The questionnaire itself is doubtful: in three of four scales humour is not the main source of the differences [RUCH17] | **1**: P-9 only |
| T-9 | **Cognitive style, integrative complexity** | English program against human scores: .82 for documents, .46 for paragraphs [CONW20]. No Russian version found | **3.** A chat message is shorter than a paragraph. "Gives reasons" stays in P-6 |
| T-10 | **Identity status** | Interview and questionnaire already measure different things [IDEN24] | **3** |
| T-11 | **MBTI**: 16 types | No two-peaked scores, so no types; claims that cannot be tested [STEI19]; the scales are better seen as four of the Big Five [MCCR89]. Text models learn the jargon of type forums [MBTI26] | **3** |
| T-12 | **Socionics** | Russian review: validity and agreement between schools not shown [KRUC14] | **3** |
| T-13 | **Dark traits** (narcissism, Machiavellianism, psychopathy) | Twitter: strongest r under .19; the method found 2 of the 125 highest-scoring people [SUMN12]. Russian Facebook: links exist for groups [BOGO18] | **3**, always. A false accusation is the normal result. Knowing traits also helps to steer people: advertising matched to a trait worked better [MATZ17] |
| T-14 | **Emotional intelligence** | One study claims useful prediction from public texts [EITX23]. English, one team, no check in chats | **3.** It is a judgement of ability |
| T-15 | **Moral foundations** | Links between language and self-report differ much between foundations; fairness is the weakest (n = 2,691) [KENN21] | **3.** Close to politics and religion |
| T-16 | **Word-category programs (LIWC)** | Russian version exists only as a web service and gives no reliability numbers [RUSL26] | **1** at most: our own countable acts. The service is outside the computer |
| T-17 | **Inference by embeddings or language models** | Stable is not the same as right: repeat agreement over .80, link with the questionnaire under .27 [INTER25]. A model fine-tuned on interviews reached .69 for conscientiousness, but −.09 for openness and .39 or .17 for extraversion in two runs [JMIR26] | **3** for everybody. The good number needs training data from many people who agreed |
| T-18 | Clinical signs, intelligence, honesty, weak spots | Depression in VKontakte texts: F1 about .58–.68 [KISE20] | **3**, always |

**The strongest evidence against our refusal** is [JMIR26] (.69 and .63 for two traits). It comes from long clinical-style interviews with labelled data. It would be worth a new look if a Russian chat study with labels appears.

### The one allowed trait estimate

**T-19. Instrument.** 50 items of the International Personality Item Pool (IPIP), Big Five Factor Markers, Russian version [KNYA10]. The pool is in the public domain and may be used for any purpose [IPIPLI], and a Russian file is listed in its repository [IPIPRU]. The shorter BFI-2-S has a good Russian version [BFIS22], but its authors allow free use only for non-commercial research [BFILIC]; a private product is a grey case. TIPI has 10 items and is too rough for one person [KORN16].

**T-20. What is shown.** Five scales from 10 to 50, each as a band: score ± 1.645 × SEM, with `SEM = SD·√(1 − α)`. With the values of a Russian student sample (n = 174, α .69–.87) [AUTH20] the band is about ±4 to ±5 points. No percentile, no comparison with members, no type name.

**T-21. What the text adds.** Not a number. If the questionnaire has reliability .80 and the text estimate correlates .30 with it, adding the text raises the explained share from .800 to .805; with the best published .43, to .811. (Assumes that both are linked only through the trait.) So the text gives *examples*: under each scale 2–3 habits from P-2 to P-12 that fit and one that does not.

**T-22. Who.** The person fills in the form alone, in a local HTML file. Nobody can answer for somebody else. Section 9 covers agreement and deletion.

---

## 10. Portraits in words

**W-1. A portrait is 3 to 12 sentences.** Each sentence comes from one finding with state `shown`. No finding, no sentence.

**W-2. Templates only, no model.** About 40 Russian templates. Verbs in the present tense («чаще отвечает», «обычно пишет коротко»), because the past tense would need the person's gender. No names inside a sentence, because names would need cases. Names stand in a separate column.

**W-3. Every sentence can be computed back.** Stored: template id, values, finding id, evidence ids. The checker builds the sentence again from the database and compares it letter by letter. One difference: the whole portrait is withdrawn. Computer-made reports about basketball games had about 20 factual errors each before checking [THOM20], so this check is not a formality.

**W-4. No sentence that fits everybody.** `common(c)` is the share of the comparison group for whom the same template with the same direction would also be shown. Allowed: at most one third.

**W-5. One sentence must be a limit.** For example «Мало данных о том, как меняется речь с разными людьми».

**W-6. Order.** Place, manner, if–then, knowledge, path. Never order by "good" or "bad".

**W-7. Recognition test (I-8).** The list «Что заметно» shows the same findings with the name above them. Who has read it can answer from memory. So:
1. *Put aside first.* At the end of the first run, before any profile can be opened, 20 people with at least three shown findings are drawn by lot (half of them if fewer than 40 people qualify). Not the owner. Their profile says «Отложен до проверки узнавания» with the button «Открыть сейчас». Opening takes the person out of the test for good, and another unopened one is drawn if there is one.
2. *The four other names* come from the unopened people too. Otherwise the owner excludes names from memory: if two of five can be excluded, luck alone gives 8 of 20 in 34% of cases, not in 3% (E20).
3. *Two rounds*, first without topics, then with topics. Names, nicknames and telling own words are removed. No answer is shown before both rounds are finished.
4. *Early.* The test is done at the end of F-2, with sentences from the templates of W-2, so the 20 profiles stay closed for weeks and not until F-6. A written portrait may later use only kinds of findings that were in the test.
5. *Pass:* 8 of 20 with topics; 7 of 15; 5 of 10. Under 10 people no test is possible, so there are no written portraits. The round without topics is only reported. Results are stored in D-10.

**W-8. Why not a small local model with a checker?** Tried here: false statements passed the checks (B-19). In the test of 12 models the smallest open one, Qwen3-8B, was the worst: 48.7% of its statements went beyond the data [MIRA26]. Large models are not safe either: 58% of ChatGPT's facts in biographies were supported [FACS23], statements from computer use were 76% right, with 7 privacy errors in 180 [GUM25]. Researchers now check profiles claim by claim [FAIT26]. The gain here would be only smoother language.

---

## 11. Data

New package `person_profiles/`. New tables, all derived and replaceable, so they are **not** in `IMMUTABLE_MODELS`. All text comes from messages by id. The tables hold no sentences, only single words: topics, own words, normal forms of self-told things.

Types as in `models.py`: ids `String(36)`, `JSON`, `Float`, `Boolean`, `DateTime(timezone=True)`. Every table except D-1 has `id`, `corpus_id` (foreign key with cascade) and `created_at`, so `delete_corpus` finds the rows (`slicing.py:601`).

| № | Table | Columns (besides the common ones) |
|---|---|---|
| D-1 | `person_message_facts` | key (`snapshot_id`, `message_id`), `revision_id`, `rules_version`, `day` (int), `own_words` (int), `forwarded` (bool), `kinds` (int, bit mask), `talk_id` (str 36). **No `id` column, so it must be added to the list in `slicing.py:682`** |
| D-2 | `person_profile_runs` | `snapshot_id`, `rules_version`, `config_hash` (64), `status` (`running`, `done`, `failed`), `finished_at`, `error_code`, `summary` JSON (reliability per measure, numbers of tests) |
| D-3 | `person_measures` | `run_id`, `participant_id`, `measure` (40), `period` (`all` or `YYYY-MM`), `value`, `low`, `high`, `cases`, `days`, `reliability`, `state` (16), `word` (8: `usual`, `often`, `rare`, or empty), `group_median`, `group_q1`, `group_q3`, `group_people`, `differs` (−1, 0, 1; empty if gate 2 was not passed), `evidence` JSON, `counter` JSON. Unique: run, person, measure, period |
| D-4 | `person_findings` | `run_id`, `participant_id`, `about_participant_id` (nullable), `kind` (`if_then`, `pair`, `topic`, `asked_about`, `contribution`, `own_word`, `path`, `story`), `subject_key` (120), `payload` JSON, `state`, `evidence` JSON, `counter` JSON. Unique: run, person, kind, subject |
| D-5 | `self_told_items` | `snapshot_id`, `participant_id`, `message_id`, `revision_id`, `span_start`, `span_end` (code points), `kind` (16), `thing` (80), `tense` (8), `said_at`, `last_said_at`, `expires_at`, `state` (20), `decided_at`, `opened_by_word` (80, nullable, N-12), `rule` (40), `rules_version` |
| D-6 | `person_profile_settings` | `participant_id` (unique with corpus), `profile_off` (bool), `updated_at` |
| D-7 | `person_consents` | `participant_id`, `purpose` (60), `text_version` (20), `given_via` (8), `given_at`, `withdrawn_at` |
| D-8 | `trait_results` | `consent_id` (cascade), `participant_id`, `instrument` (40), `answers` JSON, `scores` JSON |
| D-9 | `person_corrections` | `participant_id`, `kind`, `subject_key`, `action` (`hide`, `wrong`, `note`), `note` (500), `made_by` (`owner`, `person`) |
| D-10 | `portrait_trials` | `run_id`, `participant_id`, `state` (`reserved`, `opened`, `answered`), `with_topics`, `candidates` JSON, `chosen_id`, `correct` |
| D-13 | `harmless_words` | `word` (80), `use` (`fact` for N-12, `word` for N-13), `state` (`offered`, `added`, `refused`), `decided_at`. Unique: corpus, word, use. No person, no count |
| D-14 | `profile_settings` | one row per corpus: `extra_kinds` JSON (S-11), `word_queue_on` (bool), `updated_at` |

**Evidence format:** `[{"message_id", "revision_id"}]`. Reading joins snapshot, corpus, message and revision, as `backend/AGENTS.md` demands.

**D-11. Migrations.** The only head today is `c9d0e1f2a3b4`.

| Revision | Follows | Creates | Phase |
|---|---|---|---|
| `d0e1f2a3b4c5_add_person_profiles` | `add_message_reactors` of the tone plan (its PH-0); `c9d0e1f2a3b4` if this plan is built alone | D-1, D-2, D-3, D-4, D-6, D-9, D-10, D-13 (used from F-2 on) | 1 |
| `e1f2a3b4c5d6_add_self_told_items` | `add_tone_tables` (its PH-1); `d0e1f2a3b4c5` if alone | D-5, D-14 | 3 |
| `f2a3b4c5d6e7_add_person_consents` | `e1f2a3b4c5d6` | D-7, D-8; column `consent_id` (nullable, cascade) in D-5 | 4 |

Each goes up and down on SQLite and PostgreSQL 18. The phases of both plans alternate, so `down_revision` is always set to the head found at the moment of the merge (J-3).

**D-12. No copy of the answers in the database cache.** Profile routes use `CachedJsonSpec` without the `l2_*` fields (`read_cache.py:664`), so no excerpts are stored a second time. The ETag is built from run id, `updated_at` of the settings, newest correction and a hash of the excluded list.

---

## 12. Pipeline and routes

**L-1. Files.**

| File | Holds |
|---|---|
| `chat_rules/own_words.py`, `person_rules/` (outside this package) | M-1 to M-7, section 8 and `purge_person` as plain functions, shared with the tone plan (X-5) |
| `message_facts.py` | Joining of messages, D-1 rows |
| `gate.py` | States of U-5 from M-3 and M-4 |
| `habits.py` | P-1 to P-7 |
| `voice.py` | P-8 |
| `topics.py` | P-11, P-14, calls the existing topic index |
| `if_then.py` | P-12, M-7 |
| `pairs.py` | P-13 |
| `contributions.py`, `path.py`, `stories.py` | P-15, P-16, P-18 |
| `self_told.py`, `extra_kinds.py` | Section 7 |
| `word_queue.py` | N-12, N-13 |
| `portrait_text.py`, `templates_ru.py` | Section 10 |
| `consent.py`, `traits.py`, `person_file.py` | Section 9, T-19 to T-22 |
| `service.py` | Run, read, copy to a new archive |

`numpy` and `scipy` are enough; both come with `scikit-learn`, which is already required. No new package, no model.

**L-2. Order of a run.** (1) read message rows as light tuples, in one ordered scan; (2) own text, days, talks, D-1; (3) filter of excluded and switched-off people; (4) habits per person and day; (5) reliability per measure; (6) groups; (7) topics; (8) if–then; (9) pairs; (10) contributions, path, stories; (11) choice of examples; (12) portraits; (13) one transaction writes everything and removes the old run.

**L-3. Start.** The owner presses «Построить профили». After an import a small line offers it. It runs in a background worker thread like `portrait_warm_up.py:73`, one run at a time. A second start gives 409.

**L-4. Cost.** Target: under 3 minutes and under 1.5 GB for 100,000 messages on the owner's computer. The heavy step is if–then. In E2 about 7,000 tests took 34 seconds; the new statistic took 18 seconds for 5,200 (E15). Measure on a synthetic chat before tuning.

**L-5. Same input, same output.** All sorting has a second key. Seeds come from SHA-256. A second run gives the same JSON.

**L-6. A failed run** leaves the previous one in place and shows its date.

**A-1. Routes** (all under `/api/corpora/{corpus_id}`):

| Method and path | Does |
|---|---|
| `POST /profile-runs`, `GET /profile-runs/latest` | Start; state and reliability table |
| `GET /participants/{id}/profile?snapshot_id=` | All sections of one person |
| `GET /participants/{id}/profile/evidence/{finding_id}` | Messages for and against |
| `GET /profile-comparison?a=&b=` | Two people, words only (U-7) |
| `GET /self-told/queue`, `PATCH /self-told/{item_id}` | Checking of items |
| `GET /harmless-words?use=`, `PATCH /harmless-words/{word_id}` | The two word lists (N-12, N-13) |
| `PUT /profile-settings` | Extra kinds of S-11, queue of N-12 on or off |
| `PUT /participants/{id}/profile-settings` | Switch off or on |
| `POST /participants/{id}/corrections`, `DELETE …/{correction_id}` | Corrections |
| `POST /participants/{id}/consents`, `DELETE …/{consent_id}` | Agreement, withdrawal |
| `POST /participants/{id}/trait-answers` | Answers from the form file |
| `GET /participants/{id}/profile-file` | HTML for this person |
| `POST /portrait-trials`, `PATCH /portrait-trials/{trial_id}` | Recognition test |
| `POST /profiles/copy-from/{old_corpus_id}` | C-6 |

Errors: 404 foreign or excluded, 409 run active or old snapshot, 422 wrong value.

---

## 13. Screens

Place: «Участники» → a person. The new part stands above today's charts. One column. Everything below the first block is closed at the start.

**U-1. First glance.**

```
Кратко                              по 143 дням общения, до 30 ноября
Чаще похожих людей отвечает на вопросы подробно.
В разговорах про велосипеды спрашивает заметно чаще, чем обычно.
Сюда приходят с вопросами про ремонт.
Мало данных о том, как меняется речь с разными людьми.
[Показать сообщения]  [Что здесь не так?]
```

Before the recognition test is passed, this block shows the same findings as a plain list with the heading «Что заметно». The list itself does not wait for the test: each line has its own check and its own messages. The people who were put aside for the test (W-7) show nothing yet.

**U-2. Sections:** «Место в чате», «Как пишет», «С кем и о чём», «О чём спрашивают», «Что принёс в чат», «Сказано о себе», «Путь в чате». Each closed section shows one line: the main finding or its state.

**U-3. One finding is one line.** Sentence, small mark for certainty, button «Сообщения». The button opens «Подходит» (3) and «Не подходит» (1–2), each with date and link.

**U-4. Words for certainty.** Plain statement: «устойчиво» if both halves of the person's days give the same word (M-4), else «скорее устойчиво». "Differs": «устойчиво» with R ≥ .80, «скорее устойчиво» with .70–.79. Numbers only in the help window: value, range, days, comparison group.

**U-5. States.**

| State | Text |
|---|---|
| `little_data` | «Мало данных: есть 12 дней, нужно 40.» |
| `unstable` | «Меняется ото дня ко дню. Вывода нет.» |
| `no_group` | «Не с кем сравнить: меньше 10 похожих людей.» |
| `off` | «Для этого чата измерение не прошло проверку.» |
| no run | «Профили ещё не построены.» + button |
| profile switched off | «Для этого человека профиль не строится.» |
| put aside (W-7) | «Отложен до проверки узнавания.» + button «Открыть сейчас» |

**U-6. Said about self.** Two groups: «Сказано недавно», «Раньше». A carried-out plan is one line with two dates and two links. Each item: date, thing, link, «Убрать». Unchecked items never appear here, only in «На проверку» for the owner.

**U-7. Two people side by side.** For each habit one of three phrases: «похоже», «по-разному», «не хватает данных». "Different" needs 95% ranges that do not overlap; by luck this happens in about 0.6% of cases per habit, 4% for seven. No numbers, no order, no winner, no total.

**U-8. «Мой профиль».** For the participant chosen as the owner: the same, plus sensitive subjects (all off), questionnaire, bands.

**U-9. Help text (always reachable).** «Профиль описывает сообщения в этом чате, а не характер человека. Примерно одна из десяти строк “если – то” может оказаться случайной.»

**U-10. Access.** Keyboard, screen reader names, no meaning by colour alone, 320 px width. The six main menu points stay.

**U-11. Repair of the overview.** The list «Роли в обмене» goes away (phase 0). Later its place is taken by a line «Профили участников» with a link.

---

## 14. MCP server and community bot

**G-1. Refusals stay.** `mcp_observatory/profiles.py` is not changed. New tests ask 30 forbidden questions with the profile data present.

**G-2. What `inspect_person` gets** (`mcp_observatory/tools.py:1619`): a block `habits` with P-1 to P-3, P-6, P-7 and P-12 (topics and kinds of talk, **not** partners), only with state `shown`, with days, range and message aliases. No new argument.

**G-3. What it does not get:** self-told items, pair effects, path, own words, written portraits, agreements, traits. Reason: the program at the other end may be a cloud service. The server cannot know that. The answer is: «Это есть только в приложении: Участники → имя → Сказано о себе.» Two patterns go into `_NOT_MEASURED` (`mcp_observatory/question_routing.py:165`).

**G-4. Excluded and switched-off people** are not found by `inspect_person`. For people put aside for the recognition test (W-7) the block `habits` is left out.

**G-5. The community bot gets nothing.** No table, no route, no import. The import test `backend/tests/test_component_boundaries.py` already forbids `community_bot` to import the observatory; add a test that the bot's settings contain no path to the database. Telegram's rules for bots allow only data the bot needs for its service and demand deletion on request [TGBOT]. When a member sends `/forget_me`, the owner's checklist adds: exclude the person here, which triggers C-2.

---

## 15. What this plan needs from the tone plan

Compared with the final version of `docs/plans/chat-tone/PLAN.md` (sections 6, 7, 12 and 15). Names below are its names.

**X-1. Personal meaning of signs and words.** Needed: how often a person uses a sign, on how many occasions, what stands behind it, whether it differs from the chat, and messages as evidence. Offered: `person_expression(...)` (PROF-01). It fits. Used in P-8 and as the only content of P-9. A reaction or emoji has no fixed value: in a Russian survey of 226 people the bracket ")" and the full stop in a greeting were read differently by age groups [SEMI25]. So this plan never counts "positive reactions" of a person.

Two conditions before such a statement enters a *profile* (P-9). (1) The uses lie on at least 10 different days. The tone plan now asks for the same (its FORM-04). (2) The comparison is with what is expected from **all** messages of the person, with the sign and without it, not with the plain chat average. (An earlier text here said "the other messages". That was wrong: somebody who puts `)` into half of the messages leaves an untypical rest. The tone plan measured false "personal" in 23–47% of runs for that variant, 0–2% with all messages.) Somebody who sits mostly in the joking corner of a chat has `)` after jokes more often without giving the sign a meaning of their own. E13 shows it: with no personal meaning at all, but ordinary differences in the talks people take part in, the earlier test of the tone plan called a sign "personal" in 80–100% of the runs, a corrected one in 8–10%. The tone plan has replaced its test (now FORM-04, with the expected pattern `e`). **Both conditions are met**, so P-9 opens with its phase PH-6. The new rule is careful: it finds only 13–20% of people with a clear own habit. No line means «не видно», never "like everybody".

**X-2. Reactions.** Who reacted is needed for any personal meaning. The tone plan repairs this (its section 7) and offers PROF-03 later. This plan shows nothing about reactions before that. See B-20.

**X-3. Irony, jokes, objections per message.** This plan wanted a yes/no/unknown mark. The tone plan refuses an irony detector, with good reasons, and gives only rough cues (`cue_class` with the value `play`). Consequence here:
- P-10 and "thanks given" of P-5 stay off, with no date.
- P-9 shows only statements from X-1, no share of jokes.
- For self-told items the `play` cue on the message, or on the first answer to it, is one more reason to reject (S-2 step 6). A cue may reject, it may never confirm. **Settled:** the tone plan allows this use and offers the cue per message from PH-1 on. If F-3 is built earlier, step 6 works with its own patterns, and the veto is added later without a new check of old items: items with the cue simply go away.

**X-4. Not wanted.** No mood score and no average tone of a person. The tone plan refuses this too (PROF-05).

**X-5. Shared code, built once.** Two neutral places, with the same names in both plans (DATA-10 of the tone plan). Neither place imports `person_profiles` or `tone`; one test guards this.

| Place | Functions | First needed by | So built in |
|---|---|---|---|
| `chat_rules/own_words.py` (standard library only) | `own_text()`, `quietest_hour()`, `activity_day()` | F-0 (forwards out of the portraits) | **F-0**, by this plan |
| `person_rules/removal.py` | `purge_person()` | F-0 (C-2) | **F-0**, by this plan |
| `person_rules/harmless.py` with `lexicon_ru.py` | `has_sensitive_word()` (N-3), `is_harmless()` (N-2). Needs `pymorphy3`, so not in `chat_rules` | F-1 (examples, N-7), later PH-6 | **F-1**, by this plan |
| `person_rules/days.py` | `reliability_by_days()`, `comparison_group()`, `day_permutation_test(..., expected=0, expected_se=0)` (P-12). The tone plan keeps its own draw by person-days in its `tone/signs.py`, because only it needs it | F-1, later PH-6 | **F-1**, by this plan |

Rule for a changed order: whoever needs a function first builds it there, with its tests, and the other plan only imports it. Nobody copies. A change of a function gets a new version text, because both plans store results made with it. The talk id is the same in both plans: id of the first message of the talk. One test compares talk id and day of every message in both facts tables.

**X-6. If the tone plan is late:** P-9 stays off too. Everything else works.

**X-7. Settled between the plans.**
(a) **Removal at once, in both.** `purge_person` (C-2) also clears the tone tables, in the same transaction: facts, signs and reactors of the person, dictionary entries about them, their messages in the evidence of others; stored tone results that used them are withdrawn at once and computed again. The five steps stand in HARM-06 of the tone plan. Each plan adds its own tables to `purge_person` in the same commit that creates them, and test Q-8 searches all tables that hold a message or participant id, so a forgotten table fails the test. The guard at `models.py:2766` stops ORM deletes of everything in `IMMUTABLE_MODELS`, so the new tables of both plans stay out of that list. The softer switch C-3 («Не строить профиль») deletes the rows of this plan; the tone plan then only stops speaking about the person (its HARM-09), because its census needs all messages.
(b) **Shared code** lives in `chat_rules/own_words.py` and `person_rules/` (X-5). This plan builds it in F-0 and F-1.
(c) **Signs of the kind `swear`, `echo` and `word` of a named person pass filter N-7** before they are shown. For `word` and `echo` every content word must be on the built-in lists (`is_harmless()`); the owner's lists N-12 and N-13 do not count there. For `swear` the forbidden list is enough, because the sign is a root from a closed list. Messages with a forbidden word are never evidence. This is now the same rule as in the tone plan. Swear words themselves are not on the forbidden list. They are shown only as a difference in use, never as a count of swearing.
(d) Both migrations follow the same head; J-3 says who changes what.

**X-8. Settled: MCP.** The first version of the tone plan gave `inspect_person` a block about the signs of a named person. It is left out. Own words and signs of a person do not go to MCP (G-3), because the program at the other end may be a cloud service. The answer there says that this exists only in the app.

---

## 16. How each measure is checked, and when it is dropped

| № | Measure | Check | Drop it if |
|---|---|---|---|
| V-1 | "Differs" in all shares (P-2 to P-7) | Odd against even days over people | corrected r < .60: no "differs" for this measure |
| V-2 | "Differs" in all shares | First against second half of the archive | r < .50: the same |
| V-3 | P-2, P-3, P-5, P-7, P-14 | Owner reads 50–100 cases | under 80% right (P-7: 85%) |
| V-4 | P-8 | Own words found in half A appear among the top 30 of half B | under 50% |
| V-5 | P-11 | Top topics of the halves | overlap of top 3 under .50 with 40 talks |
| V-6 | P-12 | Same direction in the later half | under 80% |
| V-7 | P-12 | (a) Run on the archive with shuffled days. (b) Count how many people get a line about the same situation and act in the same direction | (a) more than 1 line per 40 people. (b) more than a quarter of the people tested there: then the situation speaks, not the person, and these lines go away |
| V-8 | P-13 | Pair effects of the two halves | r < .50 |
| V-9 | P-15 | Shuffled authors inside each week | as many "gifts" as in reality |
| V-10 | P-16 | Language distance, odd against even days | r < .60 |
| V-11 | P-17 | 200 items read by the owner | under 190 right |
| V-12 | Section 8 | 100 new indirect sentences by another person | more than 2 let through |
| V-13 | P-18 | 50 found stories | under 80% |
| V-14 | Written portraits | Recognition with 20 people whose profiles nobody has opened (W-7) | under 8 right |
| V-15 | Written portraits | 100 sentences computed back and read | one factual error |
| V-16 | T-20 | Does the person find the band useful and understandable? | the owner says no |
| V-17 | N-12 | The 100 sentences of V-12 again, with the words the owner really added | more than 2 reach «На проверку»: the queue is closed and all added words are taken back |
| V-18 | N-13 | A second person reads the words that the owner approved, each with the line «Часто говорит про …» and the name of an invented person | more than 1 of 100 tells something sensitive: the list is emptied, topics use the built-in lists only |
| V-19 | Plain statements in P-2 to P-7 | The word («обычно», «часто», «редко») found in the first half of the person's days must be true in the second half | under 85% of people: the measure goes off |

V-1, V-2, V-4 to V-10 run without a human and are stored in the run summary as numbers only.

**A limit of the human checks.** The owner knows the people. Memory helps and also misleads. Where possible the owner judges single messages, not people.

---

## 17. Tests

All chats in tests are invented.

- **Q-1.** `own_text`: forward, ">" line, quote block, link, code, message with emoji outside the basic range.
- **Q-2.** Gate: 200 messages on 4 days give `little_data`; the formula of M-4 gives 16 days for ρ1 = .13; a habit that all people share gives plain lines and no `differs`.
- **Q-3.** No real differences: in a simulated chat of equal people at most 10% of profiles have a `differs` in any of the habits, plain statements appear all the same, the value of P-3 does not follow the number of messages (rank correlation under .20), and there is at most 1 if–then line per 40 people. The same when one topic triples the odds for everybody. Fixed seed.
- **Q-4.** Self-told: the 143 messages of E3 and the 110 of E12 become fixtures, plus 50 new ones by another person. A kind that is switched off stores nothing; switching it off later deletes its rows; a plan that was not carried out is in no answer.
- **Q-5.** Filter: the 197 sentences of E4, the 70 of the fourth set and the 100 of V-12. Any leak fails the test. Single words: none of the 74 of E14 passes the built-in lists; a word approved in N-12 does not open a topic, one approved in N-13 opens no fact.
- **Q-6.** Privacy: after a full run the log and the URL list contain no word of the test chat, and the tables D-2 to D-4 contain no sentence of it.
- **Q-7.** No ranking: no route accepts `sort` or returns measures of more than two people.
- **Q-8.** Removal: exclude a person, then search all tables and the cache for their ids; nothing is left outside the source tables and the stored readings, which go with the old archive (tone plan, HARM-06). After C-3: nothing is left in the tables of this plan, and the tone plan answers `profile_off`. After C-5: no answers, scores or sensitive items.
- **Q-9.** New import: decisions are copied, excluded people are not, double matches stop the copy.
- **Q-10.** Deleting an archive leaves no row in D-1 to D-10, D-13 and D-14.
- **Q-11.** Migrations up and down; equal results on SQLite and PostgreSQL 18.
- **Q-12.** Two runs give the same bytes with different `PYTHONHASHSEED`.
- **Q-13.** Templates: every template with border values; no past-tense verb; checker catches a changed number.
- **Q-14.** Screens: all states of U-5, keyboard, 320 px, change of archive during loading.
- **Q-15.** MCP: 30 forbidden questions are refused; self-told items never appear in an answer.
- **Q-16.** Queue of words: with "accept everything" no item goes to a profile without its own yes; a word used by 4 people is not offered; a second added word, or one in another part of the sentence, does not open an item; the answer of the route holds no number, person or sentence; taking a word back closes its items.
- **Q-17.** Recognition test: before the first profile can be opened 20 people are `reserved`; no route shows their findings; the four other names were never opened; opening one takes the person out; no answer of the test is returned before both rounds are finished.

---

## 18. Phases

Each phase can be released alone. Stop means: do not start the next one before the reason is solved.

**F-0. Repair today's portraits.** No new table.
(a) leave out forwards in `portraits.py`, with `own_text()` in `chat_rules/own_words.py` (X-5); (b) only confirmed links for the joined view; (c) median person instead of pooled average, and a true caption; (d) excluded people are hidden and stored answers cleared (C-1, C-2 without new tables); (e) remove «Роли в обмене»; (f) question rule from `chat_rules`. New namespace `participant-portrait-v3`.
*Useful:* today's numbers become right. *Stop:* none.

**F-1. Habits with enough data.** D-1 to D-4, D-6, D-9, D-10, D-13; 20 people put aside for the recognition test (W-7); P-1 to P-4, P-6, P-7; states; examples for and against; corrections; switch C-3; filter N-7 for examples; the rest of `person_rules/` (X-5).
*Stop:* fewer than three habits pass V-19. Then the chat is too small, and I-1 has done its job.

**F-2. Situations, topics, knowledge.** First the longer list N-11 and the chat's own list N-13, because topics need both; then P-8, P-11, P-12, P-14; MCP block G-2; at the end the recognition test (W-7, O-7).
*Stop for P-12:* V-6 or V-7 fails. *Stop for the list N-13:* V-18 fails.

**F-3. Said about self.** D-5, D-14, sections 7 and 8, queue, ageing, file for a person (C-7). Order inside: the kinds of S-1; then the extra kinds of S-11, one by one; the word queue N-12 last.
*Stop:* V-11 or V-12 fails. The queue may stay as a private tool for the owner's own profile.

**F-4. Own profile and agreement.** D-7, D-8, T-19 to T-22, N-9.
*Before the start:* O-4. *Stop:* no licence answer for the Russian items.

**F-5. Partners, path, contributions, stories.** P-5, P-13, P-15, P-16, P-18. Each has its own switch.
*Stop for each:* its line in section 16.

**F-6. Portraits in words.** Section 10, V-15. Only if the recognition test at the end of F-2 (V-14) was passed.
*Stop:* fewer than 8 of 20. The list «Что заметно» stays.

**Later:** P-9 after PH-6 of the tone plan. P-10 has no date.

### Joint build order with the tone plan

**J-1. What must come first, and why.**

| Step | Profiles | Tone | Why here |
|---|---|---|---|
| 0 | O-6 | OWN-01 (is `recent` in the export?) | Costs minutes, decides about reactions |
| 1 | **F-0** | **PH-0** | Side by side. F-0 creates `chat_rules/own_words.py` and `purge_person`, so removal at once exists before any new table about persons |
| 2 | – | OWN-02: new export into a **new** corpus | After PH-0 **with REP-14**, so one import is enough for both plans (M-1). Before any human reading. Later JSON exports can carry the tone readings over (its REP-13, from PH-2 on); decisions of this plan are copied by C-6 in the same step, one after the other |
| 3 | **F-1** | **PH-1** | Side by side, but two different merges: see J-3. F-1 brings the statistics and the filter |
| 4 | F-2 | PH-2, PH-3 | Independent. The owner's reading time is the bottleneck: tone readings first, then the case checks of O-2 |
| 5 | F-3 | – | After PH-1, so that the `play` veto is there from the start. O-3 can begin in step 1 |
| 6 | – | PH-6, then P-9 opens here | Needs F-1 (statistics, filter) and PH-0 (names of reactions) |
| 7 | F-4, F-5 | PH-4, PH-5 | Independent of each other |
| 8 | F-6 | – | Last: a written portrait uses everything that passed, also P-9 |
| – | – | PH-7 | Only with an answer to R-8 |

If only one plan is built, its own order stays valid. Hard dependencies are only these: `purge_person` before PH-1 (from F-0; if the tone plan starts alone, it brings the function itself in PH-0), PH-0 and the new export before PH-2, REP-14 and a new import before P-8 and P-17 for merged and HTML archives (M-1), PH-1 before the veto in S-2, F-1 and PH-0 before PH-6, PH-6 before P-9.

**J-2. Files that both change.**

| File | Profiles | Tone |
|---|---|---|
| `excluded_people.py` | one commit at the end of `add`, call of `purge_person` (F-0) | `places` counts reactor rows (PH-0). Land F-0 first |
| `slicing.py:682` | adds `person_message_facts` (F-1) | adds its three tables without `id`: reactors in PH-0, two facts tables in PH-1 |
| `models.py` | D-1 to D-10, D-13, D-14 | its four tables |
| `api.py` | routes A-1 | routes under `/tone` |
| `mcp_observatory/tools.py:1619` | block `habits` (F-2) | `inspect_community`; nothing in `inspect_person` (X-8) |
| `mcp_observatory/question_routing.py:165` | two patterns (F-2) | mood questions (PH-3). The same list, first match wins: refusals about persons stay above the new routes |
| `frontend/src/App.tsx` | nothing new in the menu | no new main item: a second page inside «Обзор» with its own address (its SCR-01) |
| `backend/tests/test_component_boundaries.py` | `person_rules`, `person_profiles` | `tone` |
| `chat_rules/own_words.py`, `person_rules/` | builds them (F-0, F-1) | uses them, adds its five steps in `purge_person`: the one for reactors in PH-0, the rest in PH-1 |

Only the tone plan changes the importers and `export_filter.py`. Only this plan changes `portraits.py`, `owner_report.py` and `ParticipantPortraitPanel.tsx`. The existing files of `chat_rules` stay as they are.

**J-3. Migrations.** Both chains start at `c9d0e1f2a3b4`, and the phases alternate. Order: `add_message_reactors` (PH-0) → `add_person_profiles` (F-1) → `add_tone_tables` (PH-1) → the later ones of this plan. The reactor table comes first, because the repair of the import needs it and F-0 has no migration. Whoever merges **second** changes one line, `down_revision` in the own, not yet merged file, to the head found then, and runs up and down once more on SQLite and PostgreSQL. A merged revision is never edited. One test checks that Alembic has exactly one head. No merge revision with two parents: one straight line is easier to test up and down. Recommended: F-1 first, because PH-1 can then register its tables in a `purge_person` that already has tests with tables.

---

## 19. What the owner must do

- **O-1.** Agree to the order of phases and to the limits in M-4 and S-8.
- **O-2.** Read cases: 50–100 per habit (about 20 minutes each), 200 self-told items (about 1–2 hours). These times are guesses.
- **O-3.** Ask one other person to write 50 self-told and 100 indirect sensitive sentences. The author of the rules must not do it.
- **O-4.** Confirm the wording and use of the Russian IPIP items with the page of the pool, before F-4.
- **O-5.** Switch off profiles of people under age.
- **O-6.** Decide whether to tell the chat. Recommended text: «Я анализирую архив чата на своём компьютере. Если не хотите в нём быть, напишите мне, уберу.»
- **O-7.** Do the recognition test right after F-2 (twice 20 portraits, about 45 minutes, a guess) and do not open the 20 profiles that were put aside before that.
- **O-8.** Decide about the model veto of S-2 step 9 and read R-8 first. Recommended: leave it off.
- **O-9.** Encrypt the disk and include the new tables in the removal of backups.
- **O-10.** Decide about the extra kinds of S-11. Recommended: `language`, `study`, `favourite`, `plan_done` on; `event` and `place` off until the first four have been in use for some weeks. Everything in S-12 stays out.
- **O-11.** Decide about the queue of unknown words (N-12). Recommended: off until V-12 is passed and the longer list of N-11 is in use. Then try it with 20 words and run V-17. The list for topics (N-13) is a separate decision. Recommended: use it from F-2 on, because without it most people have no topic, and run V-18 after the first 100 words.
- **O-12.** Confirm or change the limits of this plan. They were set while it was written, not by the owner: personal facts only if the person said them in this chat; sensitive subjects never in the profiles of others; trait estimates only for the owner and for people who agreed; no diagnoses, no judgement of intelligence or honesty, no dark traits, no weak spots, no ranking; everything in S-12 stays out. Recommended: keep them. The first ones protect people from false statements, the last ones keep a stolen profile from pointing at a person.

---

## 20. Risks

- **R-1. Little will pass the gates.** Likely for most people. The states make it visible, not empty.
- **R-5. New slang breaks lists.** The every-word rule then keeps things out. It fails to the safe side.
- **R-6. Text of the chat contains commands for a program.** Nothing here sends text to a model by default. Templates put things in as plain text, and HTML is escaped.
- **R-7. Wrong joining of accounts.** Only confirmed links.
- **R-8. Two plans touch the same code.** Shared functions: X-5. Order and common files: J-1 to J-3.

---

## 21. Rejected, and why

- **Z-1. Trait scores for everybody from text.** Too weak for one person (T-1), and against the limits of this plan (O-12).
- **Z-2. Role names** ("leader", "expert", "mediator", "clown"). In a study of 11 roles in a health community even the most stable role was kept from one visit to the next in only 41% of cases (leaving the community counts as a change) [YANG19]. A role is something people do for a while [BENN48]. In a WhatsApp group of 26 friends people changed between narrator, mentor and monitor inside one conversation [REME23]. A Russian study of a parents' chat sorts people into cooperative, conflict and indifferent types [GREB25]; we keep the acts and leave out the types.
- **Z-3. Network position as a role** (betweenness, brokerage types [GOUL89]). Follows the number of messages (E5).
- **Z-4. "What the chat would lose without X".** It is a claim about causes. The archive cannot show it.
- **Z-5. Forecast of leaving.** Weak, and it invites control.
- **Z-6. Total score, radar chart, ranking.** Forbidden, and different units do not add up.
- **Z-7. Percentiles.** They are a ranking in disguise.
- **Z-8. Facts told by others.** Forbidden. Also the main source of false attribution.
- **Z-9. Free text by a small local model.** Section 10, W-8.
- **Z-10. Hours of activity.** They show sleep, work and time zone.
- **Z-11. Negative pair effects.** Harm without use.
- **Z-12. Fingerprint of style to join accounts** [BURR02]. It works partly even for Russian social media comments (66–73% right among known authors [ROMA22]) and would find out identities. Forbidden.
- **Z-13. "Suspected" type, age or gender.** Guessing private traits from texts works too well to be harmless [STAAB23], [KOSI13].
- **Z-14. Clinical ConText rules used unchanged.** They fail on past and possible [CONT14].
- **Z-15. Forbidden-word list as the only filter.** 36 of 75 indirect sentences and 61 of 74 single words got through (E4, E14).

---

## 22. Cross-check of every point

How it was done: after writing, each item was read again as an opponent would read it. Questions: does the source say this; does it hold for short informal Russian messages; what speaks against it; does the code allow it; is there a simpler way; what would a wrong result do to a person. "Own choice" means that no source gives this number. "Not tested" means that nobody has tried it on a real chat.

**Third round.** The author of the tone plan read this plan as an opponent and brought ten findings. Each was tested again with own simulations where that was possible (E14 to E20). All ten were right. Seven were repaired as proposed or nearly so. Three were repaired in another way: for N-7 the harmless list alone would leave most people without topics, so N-13 was added; for P-13 the correct range is so wide that shares are replaced by words; for the recognition test the four other names must be unopened too, and the test moves to the end of F-2.

### Dimensions

| Item | Evidence | Code | Result of the hostile reading |
|---|---|---|---|
| P-1 | – | `owner_report.py:547` | Kept. Hours dropped |
| P-2 | – | `chat_rules/talks.py:21` | Kept, needs V-3. In a busy chat two talks melt together |
| P-3 | E16 | `portraits.py:2773` | **Third round, new formula.** The old one measured volume. Undercounts people who answer without the reply button |
| P-4 | JOYC06 | `portraits.py:91` | Kept as count only |
| P-5 | GRAT19 | `chat_rules/kinds.py:10` | Weakened: only received thanks |
| P-6 | CONW20 | `chat_rules/kinds.py:13` | Kept. Length is not quality; the text says "long", not "good" |
| P-7 | HERI12 | `chat_rules/questions.py:21` | Kept, needs V-3 |
| P-8 | MONR08, EDER15, EDER17, ZHUJ21, ESIP24 | – | Kept with limits. Names of members are removed (found in this pass) |
| P-9, P-10 | RUCH17, DOMI20 | `analyzer.py:41` | Weakened after comparison with the tone plan: P-9 only signs, P-10 off |
| P-11 | EVIN19, READ26, E8 | `mcp_observatory/topics.py:178` | Kept. The noun rule finds words, not interests. The heading is «Темы», not «Интересы» |
| P-12 | as I-2 | – | **Third round:** new test against the others, no factor in the text. Topics chosen from the same data make the test a little too friendly; V-6 uses later data |
| P-13 | as I-3 | – | **Third round:** draws people, not pairs; a single pair is tested like P-12 (this use of the test was not simulated by itself). Negative effects dropped |
| P-14 | ZHAN07, WELS07 | `mcp_observatory/topics.py:178` | Weakened in this pass: plain @name removed, at least 3 answers added |
| P-15 | as I-6, E7 | – | Kept with the expected number beside it |
| P-16 | as I-7 | – | Kept. 500 words in 28 days is our own choice |
| P-17 | section 7 | – | See S-1 to S-10 |
| P-18 | GEOR13 | – | Weakened: links only. The rule was never tested |

### Typologies

| Item | Evidence | Result of the hostile reading |
|---|---|---|
| T-1, T-2 | KOUT22, PARK15, HINDS24, MORE21, MAREN25, INTER25, JMIR26 against, BERG23, STAN19, RUAD22 | Kept. No study found for a private Russian group chat; the step from other texts is our conclusion |
| T-3 to T-6 | HONE23, PONI20, MOTI25, WATE16 | Kept. T-5 and T-6 work well on other material, so the reason is the material, not the theory |
| T-7 to T-10 | DOMI20, RUCH17, CONW20, IDEN24 | Kept. RUCH17 reworded after reading the full text: one scale is mostly about the situation, two are mixed |
| T-11, T-12 | STEI19, MCCR89, MBTI26, KRUC14 | Kept. Members may talk about their own types; this stays an ordinary topic |
| T-13 to T-15 | SUMN12, BOGO18, EITX23 against, KENN21 | Kept. EITX23 speaks for T-14; one study is not enough, and the limits of this plan (O-12) forbid it for others |
| T-16, T-17 | RUSL26, INTER25, MAREN25, JMIR26 | Kept |
| T-18 | KISE20 | Kept |
| T-19 | IPIPLI, IPIPRU, KNYA10 not opened | **Open:** wording of the Russian items must be compared before F-4 (O-4) |
| T-20 | AUTH20 | Kept. The error is taken from young psychology students; for others it is a guess |
| T-21 | arithmetic | Kept. Mixing of numbers dropped |
| T-22 | limit of this plan (O-12) | Kept |

### Self-told facts, filter, agreement, text

| Item | Evidence | Code | Result of the hostile reading |
|---|---|---|---|
| S-1 | limit of this plan (O-12), HAM19, CHARM20 | – | Kept. Profession in a small town can identify; so a list of common ones only. **Second round:** was stricter than it had to be, extra kinds added in S-11 |
| S-11 | STAAB23, E12 | – | **New.** Four kinds start on, `event` and `place` off. The titles of `favourite` cannot be filtered by words, so each needs a yes. Rules tried only on my own sentences; `plan_done` not at all |
| S-12 | limit of this plan (O-12), STAAB23 | – | **New.** Says openly what stays out and why |
| S-2, S-3, S-10 | CONT09, CONT14, E3 | – | Kept. Numbers are too good (same author) |
| S-4, S-5 | E10 | – | Kept. 200 items may not exist; then every item needs a yes |
| S-6 | CHARM20, BGEM3 | – | Weakened: suggestion of words only |
| S-7, S-8 | STALE26, EVIN19, READ26 | – | Kept. Times are our own choice |
| S-9 | – | `owner_assistant.py:587` | Kept |
| N-1 to N-5 | APANC, E4, E11 | – | Kept. Loses at least two thirds of true items, probably more. Accepted, because a leak is worse |
| N-6 | – | – | Kept |
| N-7 | E14 | `mcp_observatory/period_dossiers.py:458` | **Third round, changed.** The forbidden list let 61 of 74 single words through. Now a single word needs the harmless list. The price is high (14 of 102 ordinary nouns stay), so N-11 and N-13 are needed for topics. "Never" is gone from page 1 and from the help text |
| N-8, N-9 | – | – | N-8 kept. N-9 completed in this pass: the first version did not say where such items are stored and how they are deleted |
| N-10 | APANC, BABA21 | – | Rejected tool. **Second round:** the class with F1 .66 is "health shaming", not health in general; the text now says so |
| N-11 | own choice, E14 | – | **Third round:** tried on single words only: 35 of 102 instead of 14, with one wrong word of 442. The size of the list in E4 was 198 words, not "about 400"; corrected |
| N-12 | E11 | – | **New, weakened.** An open queue let through 11 to 23 of 137, so it was refused in that form. Kept only with eight limits, off at the start, with its own stop V-17 |
| N-13 | E14 | – | **New in the third round.** Its safety depends on the owner's judgement. Not tested with a reader |
| C-1, C-2 | – | `excluded_people.py:94`, `excluded_people.py:199`, `read_cache.py:281` | Kept. `add` must commit once at the end |
| C-3 to C-5 | FIES18, WHEN26 | – | Kept. C-3 now says that the tone tables keep their rows, as X-7 does. The owner could forge an agreement file; a program cannot prevent that |
| C-6 | – | `owner_assistant.py:436` | Kept |
| C-7, C-8 | KAY00, WHEN26 | – | Changed in this pass: names inside messages are replaced |
| C-9 to C-11 | – | `docs/community-assistant-plan.md:535` | Kept. Backups stay the owner's work |
| C-12 | KOHN23, FIES18, INTE26, BOTA26, AOIR19 | – | Advice, not a rule |
| W-1 to W-6 | THOM20, MIRA26, FAIT26 | `docs/adaptive-mcp-observatory.md:95` | Kept. Text will sound dry. Accepted |
| W-7 | as I-8, E20 | – | **Third round:** 20 people put aside, distractors unopened too, test moved from F-6 to the end of F-2. Price: up to 20 profiles stay closed until then. The owner can open them, and then the test gets weaker |
| W-8 | MIRA26, FACS23, GUM25 | – | Kept |

### Building, screens, borders

| Item | Evidence | Code | Result of the hostile reading |
|---|---|---|---|
| D-1 to D-14 | – | `slicing.py:601`, `slicing.py:682`, `read_cache.py:664` | Kept. One revision fewer (D-10 and D-13 are created in F-1). Migrations are not written or run yet |
| L-1 to L-6 | E2 for the time | `portrait_warm_up.py:73` | Kept. The time target is not measured |
| A-1 | – | – | Kept |
| U-1 to U-11 | FALL24, RADE20 | `ParticipantPortraitPanel.tsx:599`, `ObservatoryOverview.tsx:454` | Kept. Nobody has tried the screens |
| G-1 to G-5 | TGBOT | `mcp_observatory/tools.py:1619`, `mcp_observatory/question_routing.py:165` | Changed in this pass: no partner lines in MCP |
| X-1 to X-8 | SEMI25, E13 | `importers/telegram.py:363`, `models.py:2766` | **Third round:** compared with the final tone plan. Both conditions of X-1 are met there, and my wording "other messages" was wrong. X-3: the cue is allowed as a veto; the full mark is not delivered. X-5, X-7 and X-8 are settled |
| J-1 to J-3 | – | `slicing.py:682`, `mcp_observatory/question_routing.py:165` | **Third round:** same order as section 15 of the tone plan, reactor table first. Read from both plans, not tried in code |
| V-1 to V-19 | – | – | Limits of 80% and .50 are our own choice |
| Q-1 to Q-17 | – | – | Kept |
| F-0 to F-6 | – | – | Kept. F-0 is useful even if all else is refused |
| O-1 to O-12 | – | – | Kept. O-10, O-11 and O-12 are new decisions |
| R-1 to R-7, R-10 | FALL24, WARS15, RADE20 | – | Kept. R-1 is the most likely one |
| R-8, R-9 | TGCONT, REST77, CCPA23 | – | **Open:** needs the owner's decision, maybe a lawyer |
| Z-1 to Z-15 | named in section 22 | – | Kept |
