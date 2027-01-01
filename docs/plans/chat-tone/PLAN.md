# Plan: how this chat sounds (tone and meaning of text)

Status: plan, nothing is built. Written on 2026-12-31 against branch `feat/community-assistant`, commit `8688233`.
Evidence, sources and search log: [RESEARCH.md](RESEARCH.md). Machine-readable list: [sources.json](sources.json).

How to read the marks:

- `[rusentiment]` is a source id. The full reference is in RESEARCH.md.
- `[E3]` is a small experiment on invented data. All of them are described in RESEARCH.md, section 5.
- `PO/` means `backend/src/prometheus_observatory/`. A code statement ends with `file:line` at commit `8688233`.
- Item numbers (NOW-, DEF-, IDEA-, FORM-, DATA-, REP-, PIPE-, MODEL-, SCR-, MCP-, HARM-, PROF-, VAL-, TEST-, PH-, OWN-, RISK-, REJ-, OPEN-) belong to this plan only.
- This is an engineering plan, not legal advice.

---

## 1. What and why, in one page

**The question.** How does this chat sound? When is it warm, tense, playful? What changes that? What do its jokes, brackets, swear words and emoji mean *here*?

**What the app says today.** Almost nothing. It has a list of 52 fixed words. "Меня это злит" is not seen. "Совсем не хорошо вышло" counts as good. The answer to "какое настроение в чате" is "Настроение не измеряется".

**Why a ready-made "sentiment model" is not the answer.** Four reasons.

1. Such models are trained on reviews, news and public posts. On short replies they do badly, and people agree only moderately about the right answer [rusentiment] [ercweak].
2. They treat a joke as a complaint. In this kind of chat, teasing is often a sign of closeness [rudneva] [bystrykh].
3. An emoji, a bracket or a swear word has no fixed value. It depends on the chat, on the person and on the moment [wiseman] [miller16] [hawkins20].
4. Telegram's terms forbid using chat data to train, check or run AI models unless every person agrees [tgterms]. So the main product must work without a learned model.

**What we build instead.** Three things that support each other.

- **A tone census.** The owner reads a few hundred messages, chosen by a fair lottery. The app computes the share for the whole chat from them and always shows the possible error. Cheap word rules only make the lottery smarter. They never decide the result.
- **A dictionary of this chat.** For every sign and catchphrase the app shows what stands before it, what people do after it, and who uses it differently from the rest. The meaning is learned from use. The owner writes the final words.
- **Stories of conversations and changes.** Where a talk heats up, how it calms down, what follows a "спасибо" or an "извини". When the tone changed, the app first asks: did the same people talk differently, or did other people talk?

**What the owner gives.** About 6 to 9 hours of reading, spread over weeks, in portions of 10 minutes. The first 100 messages already show whether the method works here, and which tones are frequent. The first 400 give the first real numbers for the rare ones.

**What the app will never show.** A mood score. A feeling of a named person. A ranking of people. An alert that points at someone.

**The honest limits.** The tone of a single message is guessed wrongly too often to be printed next to it (FORM-01). A two-week change of a few percent is usually invisible in a chat of this kind, and the app will say «не видно» [E8]. These are not faults to hide. They are the reason to trust the rest.

---

## 2. What exists now

| Id | Fact | Where |
|---|---|---|
| NOW-01 | Tone today is `LEXICONS`: ten groups of fixed words. Tokens are compared as they are written. No word forms, no negation, no irony, no emoji | `PO/experimental_dynamics.py:52`, `:376` |
| NOW-02 | The result is written as one `affect_signal` note per message and as monthly averages | `PO/experimental_dynamics.py:393` |
| NOW-03 | It **is** shown to the user: «Эксперименты» has columns «Тональность» and «Напряжение» with three decimals | `frontend/src/components/ExperimentalDynamicsWorkbench.tsx:187` |
| NOW-04 | The MCP server answers "Настроение не измеряется." and "Число вложений, ссылок и реакций не измеряется." | `PO/mcp_observatory/question_routing.py:183`, `:192` |
| NOW-05 | The annotation screen knows eight kinds of label, none for tone | `frontend/src/components/ui/annotationLabels.ts:5` |
| NOW-06 | A set refuses unknown tasks and accepts 1 to 1,200 messages | `PO/annotation_workbench.py:216`, `:212` |
| NOW-07 | The present lottery is **balanced, not fair**: it takes at most two messages from each small group and goes round. The chance of each message is not known, so no share for the whole chat can be computed from such a set | `PO/annotation_workbench.py:1961`, `:2033` |
| NOW-08 | The reader always sees one **next** message, although the set has a setting for it. The answer to the browser also contains the group (`strata`) of the message | `PO/annotation_workbench.py:2564`, `:2635` |
| NOW-09 | Repeat reading of the same messages after a pause exists ("reference drift"), but the messages for it are not enriched with rare labels, and only sets that are already closed ("frozen") are accepted | `PO/annotation_workbench.py:655`, `:670`, `:695` |
| NOW-10 | The comparison "same people or other people" exists and uses exact fractions | `PO/investigations.py:225` |
| NOW-11 | A search for change points with a proper null (whole months are shuffled) exists for topics | `PO/semantic_state.py:3281` |
| NOW-12 | A per-message facts table exists and is a good pattern to copy: narrow, no text, no sender | `PO/models.py:2423`, `PO/snapshot_facts.py:100` |
| NOW-13 | Topics with "is it picked up by others" exist | `PO/mcp_observatory/topics.py:190` |
| NOW-14 | The embedding index stores vectors with a context version. Its text contains the chat title, the date and people's names, so it mixes meaning with the person | `PO/mcp_observatory/routed_retrieval.py:722`, `PO/mcp_observatory/embeddings.py:55` |
| NOW-15 | The common word splitter throws away particles and interjections. For tone these are the most useful words | `PO/local_semantic.py:275` |
| NOW-16 | The emoji pattern in the style measure misses ❤ ☺ ✨ and others | `PO/interaction_dynamics.py:92` |
| NOW-17 | Shared rules exist for thanks, questions and splitting into talks (10 minutes of silence or a reply link). This package may use only the standard library | `backend/src/chat_rules/kinds.py:10`, `backend/src/chat_rules/questions.py:21`, `backend/src/chat_rules/talks.py:21` |
| NOW-18 | The names of people who reacted are dropped on import | `PO/importers/merger.py:342` |
| NOW-19 | A reaction whose emoji and id are both empty is dropped completely | `PO/importers/merger.py:351` |
| NOW-20 | For a single JSON import the raw message, with the names, stays in `Message.raw_metadata`. A merged import does not keep it | `PO/importers/telegram.py:363`, `PO/importers/service.py:1372` |
| NOW-21 | When a person is excluded, their name is removed from `reactions`, but the filter does not look into `hetaira_merge.reaction_history` | `PO/export_filter.py:134` |
| NOW-22 | The HTML importer accepts only dates like "17 June 2024, 12:00:00" and takes the whole text of a reaction block as the emoji | `PO/importers/telegram_html.py:110`, `:148` |
| NOW-23 | The owner can already say which participant they are | `PO/models.py:184` |

What [E1] added to NOW-22, with an invented page in the exact shape that Telegram Desktop writes: the import **stops with an error** on the Desktop date format. With the old date format the emoji labels become "👍АТ" or "😁АТБТВТ7" (emoji, initials of the people, count). When three people are listed without a number, the count becomes 1.

---

## 3. What "tone" means here

### 3.1 Theories compared

| Theory | What it would ask us to measure | Can it be read honestly from a six-word Russian message? | Decision |
|---|---|---|---|
| Basic emotions (anger, joy, fear …) | The writer's feeling | No. Even faces do not show it reliably [barrett]. Readers of a text miss what the writer felt [thirdparty], and counted emotion words did not follow the feelings of the same people [kross] | Only when the writer **names** the feeling (DEF-05) |
| Valence and arousal (pleasant or not, calm or excited) [russell] | Two numbers per message | Weakly. It mixes "a bad thing happened" with "I am rude to you". Praise and a joke about a failure get the same score | Dropped as a score. Kept as two separate questions |
| Appraisal (what the speaker values) | Evaluation of a thing | Yes, if the thing is named | Question 3 (DEF-03) |
| Constructed emotion [barrett] | Meaning made in a culture and a moment | It is not a measure. It is a warning: no fixed table of signs | Base of the meaning model (IDEA-2, IDEA-3) |
| Stance [dubois] [kiesling] | How the speaker stands to the thing and to the other person | Partly. Careful readers agreed at α .57 on affect and .40 on alignment, on Reddit threads [kiesling] | Question 2, with coarse answers and an agreement test |
| Politeness and face [goffman] | Acts that protect or threaten a person's standing | Yes for clear acts: thanks, apology, greeting | Acts (DEF-04), and the arc of a conversation (IDEA-6) |
| Shared emotion in rituals (Collins, tested on chat data in [dimaggio]) | Rhythm, common focus, laughter together | Yes as form: who laughs after whom, how fast | IDEA-6, IDEA-7. Never called "energy" or "health" |

### 3.2 Definitions

**DEF-01. Tone** is how a message is likely to be read by a person who knows this chat, in the place where the message stands. It is a property of words in a place. It is not the feeling of the writer. Every number on the screen says whose reading it is: «так прочёл владелец».

Why the owner and not a crowd: readers with a similar background (age, gender, culture) guessed a writer's emotion better than others did [thirdparty]. That a member of the chat reads it better than a stranger is our conclusion from this, not a result of that study. Local norms of small group chats are hard for language models too: the best one reached 84% when it was told to look for norms, and simple prompts did much worse [losona]. Why this choice is also a risk: see VAL-05.

**DEF-02. Question 1, the key** (the word is from Goffman: the key in which something is said). «Это всерьёз или в шутку?»
Answers: `всерьёз` · `в шутку` · `оба чтения возможны` · `не понять`.
"Both readings are possible" is a real answer, not an error. Teasing often keeps both on purpose [keltner] [bystrykh].

**DEF-03. Questions 2 and 3.**

- Question 2, to the other person: «Как это сказано собеседнику?» `тепло` · `ровно` · `колко` · `собеседника нет` · `не понять`.
- Question 3, about the thing: «Как автор оценивает то, о чём пишет?» `хорошо` · `плохо` · `и так и так` · `без оценки` · `не понять`.

They are separate because one message can be warm to the person and bad about the thing: "сочувствую, вот гады". A practical guide to labelling warns about exactly this mixture [mohammad].

**DEF-04. Acts.** «Что человек этим делает?» Several can be marked: `благодарит` · `извиняется` · `поддерживает` · `заботится` · `приветствует` · `поддразнивает` · `сглаживает` · `спорит`. No mark means no such act. Coarse parts of support can be read with fair agreement (κ .61 to .76 in English support forums [epitome]); good outcomes of talks such as thanks and support were counted before on Reddit [bao].

**DEF-05. Named feelings.** The app may say «здесь написали, что грустят» only if the writer uses a feeling word about themselves: "мне грустно", "я устала", "бесит". Rule-based, with word forms and negation. In [E11] the rule agreed with my expectation in 20 of 22 invented phrases. Known false alarms stay in the tests: "страшно интересно" is not fear.

**DEF-06. The owner's words and what they stand for.**

| Word on the screen | What it means exactly |
|---|---|
| тепло | Question 2 = тепло, or acts `благодарит`, `поддерживает`, `заботится`, `приветствует` |
| напряжённо | Question 2 = колко **and** question 1 = всерьёз |
| игриво | Question 1 = в шутку, or act `поддразнивает` |
| двояко | Question 1 = оба чтения возможны |
| грустно | Named feeling of sadness, longing or hurt (DEF-05). Never guessed |
| нежно | Question 2 = тепло **and** an endearment or a word of affection in the text |
| ровно | None of the above |

**DEF-07. The unit.** The owner reads **one message inside its place**: three messages before it and the message it answers. Results are reported for larger units:

| Unit | What may be shown | Why |
|---|---|---|
| One message | Only the owner's own mark. Never a computed badge | With a rule that finds 70% of cases and is right about 95% of the rest, a label that is true for 8% of messages would be wrong 45% of the time (FORM-01) |
| Sign or phrase | What surrounds it | Many uses of one thing add up |
| Conversation | Marked places in order, with the messages. No percent | Twenty messages give an error of tens of percent |
| Topic, half-year, whole chat | Share with a range | Enough messages, fair lottery (IDEA-1) |
| Day | Only counts of cues, named as cues | Labels per day are too few. Daily curves did follow real feelings in a study with hundreds of thousands of answers [pellert]; a group chat has dozens of people, not thousands |

Evidence for "message in its place": people asked for more context in 30% of comments when they had to judge irony, and more often for the ironic ones [wallace]. Evidence against: for emoji, context did **not** reduce disagreement [miller17]. So we test it here (VAL-01) and drop the context if it changes less than 15% of the answers.

**DEF-08. Four kinds of statement.** The interface uses the existing marks of `frontend/src/components/ui/EpistemicMarks.tsx`:

1. *Counted*: «в 214 сообщениях есть смех». A rule found a form.
2. *Read*: «владелец прочёл 300 сообщений».
3. *Estimated*: «около 8 из 100, от 6 до 11». From read to whole.
4. *Local meaning*: words written by the owner, with a date range.

A cue is never called a tone. «Смех» is counted. «Шутка» is read.

---

## 4. The core ideas

Eight ideas. For each: what is known, what is our own combination, the smallest test that can show it is wrong.

### IDEA-1. The tone census («Перепись тона»)

**Known.** Survey statisticians have estimated a whole country from a fair sample since the 1930s [neyman]. In medicine a cheap test with known errors is corrected with a small exact one [rogan] [lang]. Since 2023 the same idea is used for texts: a few human labels plus many cheap guesses give a valid result, and the guesses may be bad [ppi] [ppipp] [dsl] [active].

**Our combination.** We treat a private chat as a small country. The groups for the lottery are made by simple cues (laughter, thanks, sharp words, nothing). Rare things get more places in the lottery, and the weight brings the shares back. No learned model is needed. The lottery is stored, so any later question can reuse the same readings. Public IRC channels kept a tone of their own over time [garas], so a share for the whole chat is a sensible thing to ask for. The nearest earlier work, a chat of one software team, used a classifier and reached 63% correct for three classes [klunder]. We do not build on such a number.

**Why not just count cue words.** [E3]: in an invented chat nothing changed except that the cue became a bit more popular. Counting the cue reported a change in 100% of the runs. The census reported the true share within its 90% range in 86 to 91% of the runs, close to what it promises [E17].

**What 400 readings give** [E17]: about ±1.3 points for a label with a true share of 3%, ±2.6 for 8%, ±3.6 for 21%. For a topic, 60 extra readings find a doubled share (16% against 8%) in 95% of the cases with a good cue and in 66% with a weak one [E12].

**Smallest test that can break it.** VAL-02: if the owner does not agree with themselves on a label after two weeks, the census of that label is meaningless and is dropped.

### IDEA-2. Meaning by answer («Значение по ответу»)

**Known.** In conversation analysis the next turn shows how the previous one was understood [ssj74]. In linguistics a word is known by its neighbours. In a Russian Telegram channel an averaged score hardly saw a difference between 👍 and 👎, and the use of 🤡 moved over the years [mints]. Emoji change meaning with time in general [robertson], stickers are often misread [cha], and new signs of a gaming community could be learned only from their use [feelsgood].

**Our combination.** Every sign gets a card with three small tables: what stood **before** it, **where** in the message it stands, what others did **after** it. The same card works for `)`, `)))`, "ок", a swear word, an emoji, a sticker, a final dot, a catchphrase and a reaction. No sign has a value at the start. The app shows the surroundings, and the owner writes the meaning.

**Evidence against.** Many turns get no answer: 44.8% of requests for clarification on Reddit stayed without one [goddard]. So "nobody answered" is its own outcome, not missing data.

**Smallest test.** VAL-06: the owner sees 20 uses of a sign with the sign hidden behind "▢" and says which of two cards fits. If they reach 14 of 20 for fewer than three of the five best-known signs, the cards carry no meaning and stay an internal tool.

### IDEA-3. Three layers of meaning («Три слоя значения»)

**Known.** People form agreements about words with each partner, and these spread to the whole group. This was described as a layered probability model and tested in experiments [hawkins20] [hawkins23] [brennan]. Averages of small samples get better when they are pulled towards the group [efron].

**Our combination.** Community first, then the person as a **difference** from the community, then the situation. The pull is stronger when there are fewer uses. In [E5] this halved the error at five uses (14.2 → 7.2 points).

- The person is compared with what is **expected of them**, not with the plain average. The expectation is made from the surroundings of all their messages and from what the sign does among the others (FORM-04). Else everybody who likes the joking corner would get a "personal bracket".
- Rule for saying «у этого человека иначе»: at least 20 uses in at least 10 talks **on at least 10 separate days**, and 95% certainty that the difference is 10 points or more. In [E5] this rule was wrong in fewer than 1% of the cases. A naive rule was wrong in 14% at five uses.
- Why days: uses of one evening resemble each other. In the hard case of [E18] (up to ten uses on one day, strong moods of the day) the rule without days made 8 false statements on one screen of 30 signs, with 10 days 2, and together with a null that keeps person-days 0.5.
- The price: in [E5], where people used the sign the opposite way (differences of 35 points), the rule found 24% at 20 uses, 64% at 50 and 85% at 100. In the more life-like [E23], with only a few such people, it found 13 to 20%. So silence means «не видно», never «как у всех».

**The test that may contradict the owner.** It is possible that for some signs people do **not** differ. In finance posts emoji meanings were stable even across languages [finemoji]. So for every sign we ask first (FORM-05): does knowing the person help to predict the surroundings of a use we have not seen, beyond the talks they sit in? If not, the card says «личных различий не видно». Not «все используют одинаково»: that would claim more than the test can show. How far people copy the partner's emoji is an open question too [addressee], so the situation layer is used only where a person has 20 uses with the same partner or in the same kind of talk. In [E14] this test gave a false "personal" in 2 to 3% of the runs and found even a small spread in all runs for frequent signs, in 68% for rare ones. But the uses in [E14] were independent, and all people sat in the same talks. With uses of one day that resemble each other, a split by talks called 15 to 52% of ordinary signs personal, a split by days 4 to 6% [E18]. With people in different talks the first test was useless (90 to 100% "personal"), and FORM-04 and 05 were rebuilt [E23].

### IDEA-4. The echo («Эхо»)

**Known.** One theory says that irony repeats a thought while keeping a distance from it [wilson]; reminding of an earlier statement helps people see sarcasm [kreuz]. A study of teasing at a Russian workplace found three forms: repeating the other's words, a story only the group knows, and continuing the other's line [rudneva].

**Our combination.** We join them into a cheap cue that needs no irony model: the answer repeats the other's rare words, is not longer than the original, and is not a question. "Сейчас быстро схожу" → "быстро схожу… три часа".

**What we know already.** [E9], 16 invented pairs: all 6 teasing echoes were found, but also 2 requests for clarification, 1 agreement and 2 plain answers. So the echo is a cue for the lottery and a filter for reading. It is not a label.

**Smallest test.** VAL-07: among the echoes that the owner read, the share of `в шутку` or `поддразнивает` must be at least twice the share in other answers. Otherwise the cue is removed.

### IDEA-5. The life of a catchphrase («Жизнь словечка»)

**Known.** Every small group builds its own culture of references [fine79], and a joking culture with its own memory [fine05]. Friends use more insider language, and using it makes even strangers feel closer [templeton]. Whether a word survives in an online group depends on how many different people and contexts use it, more than on how often it is used [altmann] [stewart].

**Our combination.** A biography instead of a list of top words: first use, who took it over, how long it slept, who brought it back, whether its surroundings turned. The filter is about **return**: another person brings the phrase back after at least 21 days of silence, at least twice, and at least three people use it. Only then we sort by laughter nearby. Two relatives use the same facts: habits of the chat that return at a fixed time (FORM-15), and stories that are told again (FORM-16).

**What we know already.** [E10]: sorting by frequency found 0 of 12 invented in-jokes, sorting by laughter alone 1.6, our filter plus laughter 11.2. When the jokes were only a little funnier than the chat, it found 5.3 of 12.

**Smallest test.** VAL-08: the owner marks the top 20 as «наше» or «просто слово». Fewer than 10 of 20: the block is dropped.

### IDEA-6. The arc of a conversation («Дуга разговора»)

**Known.** Goffman described the four moves that restore order after an offence: challenge, offering, acceptance, thanks [goffman]. Conversation analysis described repair [sjs77]. Humour can end a conflict, and laughter can help even without humour [norrick]. The first exchange already carries signs of a later quarrel, but people guess right only in 72% of the cases [zhang18].

**Our combination.** We do not predict quarrels. We show finished ones as a **score, like in music**: the places where it heated up, the first step back, who took it (as «один из участников», not as a rank), and what followed. A study of Russian parents' chats names similar steps: agreement, sympathy, change of subject, persuasion [tula]. Our steps back are: clarified · apologised · agreed in part · laughed together · changed the subject · fell silent. An open end is shown as open, not as bad.

**Smallest test.** VAL-09: 40 found places and 40 ordinary places of the same size, mixed, read without marks. If fewer than 28 of the 40 found ones are real disputes, the finder is dropped and only places marked by hand are shown.

### IDEA-7. A change without a cause («Изменение без причины»)

**Known.** A group can change because its people change or because its membership changes [firebaugh] [kitagawa]. A popular result about emotional words spreading in networks did no better than a nonsense rule about the letters X, Y and Z [burton]. A recent check of emotion shifts around one public event found that the result depends on the way of counting [micits].

**Our combination.** One card with four fixed parts, always in this order:

1. *Is it visible at all?* Compare one **named cue** (for example messages with laughter) with every other date in the archive ("placebo dates"). This is a count of forms, not of tone: only cues are known for every day, and a cue can become popular while the tone stays the same [E3].
2. *Who talked?* The change is split into "same people, more of this cue" and "other people".
3. *Other ways of counting.* Nine rulers, and how many of them agree.
4. *What stood nearby?* Messages and the event named by the owner. The word is «рядом», never «из-за».

**What we know already.** [E8]: when nothing happened, an ordinary before/after test cried "change" in 63% of the runs, the placebo dates in 4%. The price: a real rise of 8 points in a two-week window was found only in 29% of the runs, a rise of 15 points in 65%. The usual honest answer is «не видно».

**Smallest test.** VAL-10: run the card on 50 random dates. If more than 5 say «видно», it is broken.

### IDEA-8. A reaction is a move, not a mood («Реакция как ход»)

**Known.** In chat apps nearly all studied reactions worked as "I hear you" signals, not as feelings [backchannel]. They also close a topic politely [rudin]. On Telegram positive reactions dominate whatever the tone of the message is [tardelli]. Younger readers see 👍 and 🙂 as passive-aggressive more often [zhukova]; in a British survey 12% said so about 👍 and 74% did not [yougov].

**Our combination.** We ask what a reaction **does**: instead of an answer · laughs along · supports · agrees · closes the topic. We learn this from the message under it and from what comes next. With names (after the repair in section 7) we compare a person with the chat **on the same messages**.

**What we know already.** [E6]: Telegram names at most the three latest people per reaction [tdlib]. In a busy invented chat quick people were named in 24% of their reactions, slow people in 66%. So "how often this person reacts" would be wrong, but "how this person's choice differs from the others on the same messages" was off by only 1 to 4 points.

**Smallest test.** VAL-11: for the ten most used reactions, the classes of messages under them must differ from the chat's average more than after shuffling. If not, reactions carry no usable difference here, and only counts stay.

---

## 5. Formulas

Every formula is deterministic. Random draws use a stored seed.

**FORM-01. Why a single message gets no badge.** Chance that a mark is right = `s·p / (s·p + (1−c)·(1−p))`, where `p` is the true share, `s` the part of true cases found, `c` the part of false cases rejected. For `p=.08, s=.70, c=.95` the result is .55.

**FORM-02. The lottery.** Population `U`: messages of the snapshot whose **own text** (DATA-10) has at least one word or sign. No service messages, no forwards, no messages of excluded people (HARM-06). Split `U` into **four cells** by cue class. The class is the first that fits: `act` (thanks, apology, sympathy, greeting) → `sharp` → `play` (laughter, echo, tease words) → `none`. In each cell order all messages by `sha256(seed : chat number : message number)`, with the numbers that Telegram gave (`PO/models.py:256`, `:277`), and read them in this order. Not by our own message id: that id is made by chance at every import (`PO/importers/service.py:721`), so the order would be lost with a new export (REP-13). Allocation: 20% `act`, 20% `sharp`, 20% `play`, 40% `none`. Store the cell, its size `N_h`, the place in the order and the number read `n_h`.

- The next portion (300 after the first 100) simply goes on in the same order. So all portions together are still one fair lottery.
- One cell may be read further than the others, in its own order, because FORM-03 counts each cell for itself. The number is fixed before the reading starts, not "until it looks good". Use: 100 more messages in the cell `sharp` bring a tense label with a share of 3% from about 24 to 50 marked cases, and the range stays right in 88% of the runs [E25]. For a label without a cue this does not help (16 → 20).
- Time is **not** a cell. The first version of this plan had half-year × class = 20 cells. [E16] showed that this breaks the result: with 400 readings a label with a true share of 3% was reported 1.5 points too high, and the range contained the truth in only 38% of the runs.

**FORM-03. The share and its range.** For a label in cell `h`: `a_h` marked of `n_h` read. Draw `p_h` from `Beta(a_h + ½, n_h − a_h + ½)` 10,000 times. Share = `Σ (N_h / N) · p_h`. Show the middle and the 5% and 95% points. "Не понять" counts as not marked for the main number. A second number treats all of them as marked. If the two differ by more than the range, the screen says so. Checked in [E17]: the 90% range contained the truth in 86 to 91% of the runs.

*A part of the chat* (a half-year, a group of people, a topic) is known for every message. So the readings that fall into it are again a fair sample of each cell inside the part, and the same formula works with the sizes counted inside the part. Limits from [E17]: at least 150 readings inside the part, else no share. For a small part read 60 more messages chosen only for it, with two cells instead of four: with any cue 30, without 30 [E12].

**FORM-04. The person against what is expected of them.** Only uses in the person's own words count (HARM-10). The person has `x_k` uses with outcome `k = 1…K`, `x` in total. The outcomes are the classes before the sign, or the classes after it (PIPE-04).

1. *Expected pattern `e`.* Somebody who sits in the joking corner of the chat has `)` after jokes more often, without giving the bracket an own meaning. So the person is not compared with the plain average of the others, but with this:
   - `m_k`: share of outcome `k` around the sign among the **others** (at most 50 uses per person, weight `min(1, 50 / their uses)`);
   - `o_k`: share of outcome `k` around **all messages** of the others (at most 500 per person);
   - `B_k`: share of outcome `k` around **all messages of this person**, with the sign and without it.

   `e_k ∝ (m_k / o_k) · B_k`. In words: how much the sign looks for this surrounding among the others, times how much of this surrounding there is around this person. This is Bayes' rule. All three are taken per quarter of the year and pulled a little to the whole archive (20 uses), then averaged with the person's uses per quarter as weights. So a change of the sign over the years is not taken for a habit.
2. *Pull.* The person's pattern is `(x_k + κ·e_k) / (x + κ)`. The strength `κ` is chosen from `{5, 10, 20, 40}` by the best Dirichlet-multinomial likelihood over all people.
3. *Statement «иначе».* `P(p_k − e_k ≥ 0.10) ≥ L` by draws from `Dirichlet(x + κ·e)`, with at least 20 uses in at least 10 talks on at least 10 separate activity days. `L` starts at .95.
4. *Many people times many signs* give false statements by chance. So 200 times invented uses are drawn for every person from their own `e`, and `L` is raised until the expected number of false statements on one screen is at most one. The draw keeps **person-days**: the number of uses on each day stays, and the uses of one day resemble each other as much as they do in the archive (`ρ`: how much more often two uses of one day have the same outcome than two uses of different days).

*Why not shuffle names, as in the first two versions.* A shuffle says "people are interchangeable". They are not: they sit in different talks. [E23]: with no personal meaning at all, but different talks, the shuffle rule made 7 to 67 false statements per 30 signs. The rule above made at most 0.5, also when at the same time the sign changed half-way, days had strong moods and one member had 900 uses.
*Why all messages for `B`, and not only those without the sign.* Somebody may put `)` into half of their messages. Without these the rest looks wrong: false "personal" in 23 to 47% of the runs instead of 0 to 2% [E23].
*Why days.* [E18]: in the hard case (up to ten uses a day, strong moods) a null that moves single uses or whole talks leaves `L` at .95 and lets 8 false statements onto a screen. One that keeps person-days raises `L` to .998; with the minimum of 10 days 0.5 remain. "The same direction in both halves of the days" was tested too and **not** added: it removed almost nothing (30 → 29 per 100 signs).
*Why at most 50 uses and the same quarters.* [E19]: with a simple pooled pattern one very active member made 4% of ordinary people look "different", and 12% when the sign also changed half-way.
*The price.* The rule is careful and misses much. In [E23] three of 25 people had a clear own habit (one surrounding drew the sign seven times more than for the others): the rule found 13 to 20% of them. With `κ` up to 160 it was 7%, therefore the limit of 40. Silence means «не видно», never «как у всех».

**FORM-05. Is the sign personal at all?** Split the activity days of the archive by lot into two halves; all uses of one day go into the same half. Predict the second half once from the expected patterns `e` alone and once with the person's first half added (FORM-04, steps 1 and 2, here with `κ` up to 160). `Gain` = mean difference of the log score per use. Repeat 200 times with uses drawn as in step 4. «Личный знак»: gain above zero and `p ≤ .05`.

- [E23]: with no personal meaning it says "personal" in 0 to 5% of the runs. The version before (names shuffled, plain pattern of the others) said it in 90 to 100% as soon as people sat in different talks.
- Three of 25 people with a clear habit are noticed in 30 to 47% of the runs, one very active member in 97%, small differences of everybody in 68 to 95%.
- It decides only the general sentence on the card. A statement about one person needs FORM-04, not both.
- Earlier tests ([E14], [E18], [E19]) looked at independent uses, days and time. They stay as reasons for the halves by days and for the quarters.

**FORM-06. Change of a sign's surroundings.** Two periods with at least 40 uses each. Distance = Jensen-Shannon distance between the two outcome tables. Null: shuffle the period of whole **activity days** 1,000 times. The first version moved whole talks. [E20] showed 9 to 13% false alarms for that when talks of one day resemble each other, and 4 to 7% for days (the goal is 5%). Control the share of false finds at 10% over all signs. This follows a method made for small data [liu21]. The shuffle keeps the frequency, which removes the known false "laws" caused by frequency [dubossarsky].

**FORM-07. Echo.** The answer (reply link, or the next message by another person within 5 minutes) shares at least one content lemma with the original that occurs in at most 0.1% of messages, or a row of at least two equal lemmas. At least half of the answer's content lemmas are shared. The answer is not longer than the original. If the answer ends with "?", the cue is `echo_question` and does not count as play.

**FORM-08. Phrase biography.** Candidates: rows of 1 to 4 lemmas with at least 5 uses. A run ends after 21 days of silence. `returns_by_other` = number of runs started by a person who did not make the last use of the previous run. Keep if `returns_by_other ≥ 2` and people `≥ 3`. Rank by `(L + 10·λ) / (n + 10)`, where `L` = uses with laughter in the next three turns by others and `λ` = the chat's average. Quotes, links, names from `source_sender_name` and forwarded text are skipped.

**FORM-09. Heated place.** A window of at least 6 messages in one talk where two people alternate at least 4 times and at least 3 messages from at least 2 people have a `sharp` cue. Weak words such as "нет," count only together with a second cue (PIPE-02). [E26], 24 invented dialogues: with the first rule 3 of 12 friendly talks were called heated, now none; of 12 disputes 7 are found with both rules. Windows that touch are joined. Peak = the message with the most cues within three neighbours. "Step back" = the first message after the peak that matches one of the six steps in IDEA-6. End = the last message of the talk.

**FORM-10. What follows an act.** For thanks, apology, support and welcome: each act message gets up to three ordinary messages with the same reply state, length group, part of the day (six hours) and number of messages of that talk before it. Outcomes: somebody answers within 60 minutes · the answer has warmth or laughter cues · the two people talk again within 7 days. Difference of shares, range from drawing whole activity days again 2,000 times. The wording is «следом», not «поэтому». A new person fits the tone of a forum mostly from the first message [rajad], and for the welcome there is a warning: in newsgroups a reply raised the chance to stay from 44% to 56%, but the tone of the reply did not matter [joyce].

**FORM-11. Placebo dates.** Only for cues, because readings are far too few for every date. Measure `g(d)` = share of messages with one named cue in `[d, d+w)` minus the share in `[d−w, d)`. Compare with `g` of all dates at least `2w` away from the event, on the same weekday. `p = (1 + #{|g(t)| ≥ |g(d)|}) / (1 + #t)`. At least 40 placebo dates are required, else «слишком короткий архив». Nine rulers = windows of 14, 28, 56 days × counting by messages, by talks, by people. «Видно» needs `p ≤ .05` in the main ruler (28 days, by talks) and the same direction with `p ≤ .10` in at least 6 of 9. «Зависит от способа счёта» if 3 to 5. Else «не видно». The answer always names the cue: «Видно: сообщений со смехом стало больше». It never says «тон изменился», «стало веселее» or «стало теплее». About the tone only the readings may speak: if both periods have at least 300 readings (PH-5), a second line gives the difference of a label with its range (VAL-03). If they have not, the second line says «О тоне этих периодов сказать нельзя: мало прочитанных сообщений».

**FORM-12. Same people or other people.** For cues (known for every message) call the existing `compute_comparison_result` with one stratum per person, and once more with one per topic. For labels (known only for the read messages) use three groups of people: wrote in both periods, only before, only after. These groups are parts of the chat in the sense of FORM-03. The function already answers "unavailable" when the periods share no people, and it does not guess. [E7]: with invented people whose tone did not change, the total rose by 21 points; the function gave 0 to "same people" and 21 to "other people".

**FORM-13. Agreement of the reader with themselves.** Raw percent and κ mislead for rare labels [cicchetti]. We use positive agreement `2A / (2A + B + C)`. `A`, `B` come from repeated messages with the label the first time (weighted up to all of them), `C` from repeated messages without it. Range as in FORM-03. Checked in [E13]: with 40 + 110 repeats a steady reader passed in 81% (label share 5%) to 99% (10%) of the runs, a poor reader never. But 40 marked cases must exist first. After 400 readings a label with a share of 3% has only about 24 of them (12 to 16 without a cue), and with so few even a steady reader passes in only about 40% of the runs. So fewer than 40 marked cases means «ещё не проверено», not failed.

**FORM-14. A person's choice of reaction, on the same messages.** For a named reaction of person `u` on message `m`: what would the others have chosen? The expected share of emoji `e` comes from the named reactions of the **others**, in three steps, each pulled to the next: on the same message (weight 3), in the same talk (weight 5), on messages of the same class in the whole chat (before-class × cue class of `m`). The mean over the person's named reactions takes the place of `e` in FORM-04, steps 2 to 4. At least 20 named reactions on 10 days.

- The first version used only the class. That has the same fault as the old FORM-04: people sit in different talks, and a talk has its own reactions. [E24]: without any own taste the class alone gave 0.4 to 2.8 false statements per 25 people, with the talk 0. Real own tastes were found equally often (2.3 of 3).
- Never show the level alone. Control: compute the same difference only on reactions where everybody is named. If its sign is the opposite, show nothing. Always show «Telegram назвал N из M реакций».

**FORM-15. Ritual.** A phrase or cue with uses on at least 8 different days by at least 2 people. Ask whether its uses crowd in one part of the day, one weekday, or the same week of the year (at least 3 years, else skip). Measure = share of uses in the fullest slot. Null: other phrases of the same frequency, moved together with their whole days, 1,000 times. The comparison is with all messages of the chat, because the chat itself has rhythms [golder]. Words also come in bursts for no special reason [altmannburst], so a burst alone is no ritual. Shown as «по утрам», «по пятницам», «каждый декабрь».

**FORM-16. A story that is told again.** Friends in one WhatsApp group often opened shared memories with verbs in the past and with pictures [bietti]. Cue `remember`: "помнишь", "помните", "а помнишь, как", "как тогда". The app looks for the older talk: at least 30 days earlier, at least two rare lemmas in common (each in at most 0.1% of messages), best match by sum of log rarity. This is the idea of finding repeated passages in newspapers [smith14], made small. Finding stories by a trained model worked for long English posts [storyseeker], not for short turns, so we do not try it.

**FORM-17. Which words get a card.** Signs of PIPE-01, words added by the owner, and words that are more typical for one period than for the other by log-odds with a prior, which protects from rare words [monroe]. At most 200. Models that learn word meaning by time and group exist [hofmann] but need far more text. In one football forum many "shifts" were only new events [deltredici], so every shift is shown with its messages and the note «возможно, просто новое событие».

---

## 6. Data model

New Alembic revision after the present head `c9d0e1f2a3b4` (`backend/alembic/versions/c9d0e1f2a3b4_add_owner_assistant_tables.py`). Check the head again at build time, because other work is going on in this branch. PostgreSQL and SQLite must give the same result. Two revisions: `add_message_reactors` (DATA-03, in PH-0) and `add_tone_tables` (DATA-01, 02, 04, in PH-1). The profiles plan also starts from `c9d0e1f2a3b4`; who changes `down_revision` is settled in section 15.

**DATA-01. `snapshot_tone_facts`.** Copy of the pattern of `snapshot_message_facts` (NOW-12): narrow, no text, no sender. The sender is joined from `Message`, so later corrections of unknown senders work at once. All cues are counted in own text only (DATA-10). A forward gets a row with no cue: it is a turn in the talk, but not the person's words.

| Column | Type | Meaning |
|---|---|---|
| `snapshot_id`, `message_id` | PK, FK cascade | |
| `revision_id` | FK | Exact text version |
| `cue_version` | String(40) | `tone-cues-ru@0.1.0` |
| `cues` | BigInteger | One bit per cue (PIPE-02) |
| `cue_class` | String(12) | `act`, `sharp`, `play`, `none` |
| `talk_id` | String(36) | First message id of the talk (`group_talks`) |
| `activity_day` | Integer | Number of the activity day (DATA-10). Same value as `day` in table D-1 of the profiles plan |
| `answers_message_id`, `answers_basis` | nullable; `reply` or `previous` | What it responds to |
| `next_message_id`, `next_gap_seconds` | nullable | First turn of another person after it: a reply link to it, or within 10 minutes in the talk |
| `before_class`, `after_class` | String(16) | What stands before and after **this message** (PIPE-04). Computed for every message, not only for those with a sign: FORM-04 needs the surroundings of all messages of a person |
| `feeling`, `feeling_whose`, `feeling_negated` | nullable | Named feelings (DEF-05) |

Indexes: `(snapshot_id, cue_class, message_id)`, `(snapshot_id, talk_id)`.

**DATA-02. `snapshot_sign_uses`.** PK `(snapshot_id, message_id, sign_key, ordinal)`. Columns: `sign_kind`, `place` (`alone`, `start`, `middle`, `end`), `run_length`, `sign_version`. The classes before and after come from DATA-01. Signs are searched in own text only, so a bracket inside a link or a quote is no sign. `sign_key` examples: `br:)`, `br:)3+`, `laugh:letters`, `emoji:❤`, `cemoji:<path>`, `sticker:<emoji>`, `word:ок`, `swear:<root>`, `dot:end`, `echo`.

**DATA-03. `snapshot_message_reactors`.** PK `(snapshot_id, message_id, reaction_key, reactor_external_id)`. Columns: `participant_id` (nullable FK), `reacted_at` (nullable), `source` (`json_recent`, `html_title`, `raw_metadata`), `export_index` (nullable). Filled only after section 7.

**DATA-04. `chat_dictionary_entries`.** The owner's own words about a sign or phrase. Has an `id`. Columns: `corpus_id`, `sign_key`, `gloss`, `valid_from`, `valid_to`, `participant_id` (nullable: a personal meaning), `evidence` (JSON: message and revision ids, at most 10), `supersedes_id`, `status` (`active`, `withdrawn`). Rows are added, not changed. A new meaning supersedes the old one, so the history of a meaning is kept. The one exception is the removal of a person (HARM-06): it deletes rows and cleans `evidence`.

**DATA-05. Readings use the existing tables.** `AnnotationSet`, `AnnotationUnit`, `GoldTaskJudgment`, `Annotation`. `AnnotationUnit.strata` (`PO/models.py:766`) stores `{"cell", "cell_size", "order", "seed", "cue_version"}`, and the set keeps the number read per cell. No new table for labels.

**DATA-06. Results** are `AnalyticalArtifact` rows (`PO/models.py:1901`) with `validity_report`. Types: `tone-census`, `tone-signs`, `tone-phrases`, `tone-arcs`, `tone-follow-ups`, `tone-change`, `tone-reaction-moves`. The fingerprint contains snapshot id, versions of cues, signs and codebook, set ids, seed and parameters.

**DATA-07. Deleting a corpus.** `delete_corpus` skips tables without an `id` column unless they are in its explicit list (`PO/slicing.py:655`, `:681`). Add `snapshot_tone_facts`, `snapshot_sign_uses`, `snapshot_message_reactors` there. `chat_dictionary_entries` has an `id` and a link to `corpora`, so it is found by itself.

**DATA-08. Derived, so replaceable.** The three snapshot tables and `chat_dictionary_entries` do **not** go into `IMMUTABLE_MODELS` (`PO/models.py:2640`). The guard there (`PO/models.py:2767`) refuses every change and deletion through the ORM, so it would block the removal of a person. `SnapshotMessageFact`, the table we copy, is not in that list either (my first version said the opposite). What protects the facts is that they can be computed again: one version per snapshot, rebuilt as a whole, with `cue_version` in every row. A new cue version writes a new artifact.

**DATA-09. Size.** One narrow row per message and one per sign. [E15]: the cue rules needed 2.7 seconds for 20,000 invented messages on this computer, so a full rebuild is a matter of seconds to a minute, plus writing.

**DATA-10. Shared rules, built once.** This plan and the profiles plan need the same small functions. They live in neutral places that belong to neither plan. The profiles plan has the same table (its X-5) and builds them in F-0 and F-1. If this plan starts alone, it builds what it needs. Nobody copies.

| Place | Functions | Why there |
|---|---|---|
| `backend/src/chat_rules/own_words.py` | `own_text(text, *, forwarded=False, spans=())`, `quietest_hour(moments)`, `activity_day(moment, quiet_hour)` | Standard library is enough, and talks, questions and thanks are already in this package (NOW-17) |
| `PO/person_rules/harmless.py` with `lexicon_ru.py` | `has_sensitive_word()` (list of forbidden words, N-3) and `is_harmless()` (every word on the harmless list, N-2) | Needs word forms (`pymorphy3`), which `chat_rules` may not import |
| `PO/person_rules/days.py` | `reliability_by_days()`, `comparison_group()`, `day_permutation_test()` | Statistics for people. FORM-04 needs its own draw by person-days; it stays in `PO/tone/signs.py`, because only this plan uses it |
| `PO/person_rules/removal.py` | `purge_person(session, external_ids)` | Deletes in the tables of both plans (HARM-06) |

`person_rules` imports neither `tone` nor the profiles package. The two packages call each other only through section 12.

- *Own text* (M-1 of the profiles plan): nothing for a forward; otherwise the text without quote blocks, lines that start with ">", links and code. If the import kept the spans of quotes, links and code (REP-14), they are used. If not, only ">" lines, link patterns and text between backticks can be found, and a quote without a mark stays in.
- *Activity day* (M-2): `floor((t − h0) / 24 h)`, where `h0` is the hour of the day with the fewest messages in the archive.
- One test computes both facts tables on the same invented chat and compares `talk_id` and the day of every message.

---

## 7. Repair of reactions

Do this first. The owner has to make a new export anyway. If the importer is repaired before, one export is enough.

**What can be learned today, without names.** Which kinds of message get which reaction. Whether a talk goes on after it. How the choice of emoji changed over the years. Which reactions come together. **Not today:** anything about one person's reactions.

**REP-01. Which app makes the export.** Only **Telegram Desktop** writes who reacted (`recent`: name, id, date) [tdesktop-json]. The separate app **Telegram for macOS** writes only emoji and count, in JSON and in HTML [tgmac]. First step for the owner: search the export file for the word `"recent"`. If it is not there, the file is from the wrong app.

**REP-02. Export with stickers ticked.** Custom emoji are saved as sticker files. If "Stickers" is not ticked in the export window, Telegram Desktop writes an **empty** id for every custom emoji [tdesktop-wrap] [tdesktop-types], and Hetaira then drops the whole reaction (NOW-19). The project's own instruction OWNER-01 says "without media" (`docs/community-assistant-plan.md:286`). It must be changed to: JSON, whole period, **stickers ticked, everything else off**. Photos and voice stay out.

**REP-03. `normalize_reactions`** (`PO/importers/merger.py:342`). Keep: `emoji`, `count`, `type`, and new `listed` (how many people are named) and `kind_missing: true` when the id is empty (count is kept, key `cemoji:unknown`). Names do **not** go into this JSON. A second function `extract_reactors(raw) -> list[Reactor]` returns `from_id`, `from`, `date`.

**REP-04. The hash stays the same.** `reactions_hash` (`PO/importers/merger.py:366`) is computed only from emoji, count and type. Otherwise every old message would look changed in the reaction history.

**REP-05. Merging exports.** For the same message and the same reaction, unite the named people of all exports. If the newest total is smaller than the united list, keep everybody but mark the row `may_be_withdrawn`. Store the export index. Raise `MERGE_POLICY_VERSION` (`PO/importers/merger.py:36`) to `v2`. The merged JSON must carry the reactors (new key `hetaira_merge.reactors`), and `load_merged_telegram_json` (`PO/importers/merger.py:1651`) must read them back.

**REP-06. Writing.** `_execute` and the merged path fill `snapshot_message_reactors` next to the observation (`PO/importers/service.py:1795`). Carried messages copy the rows of the parent snapshot, like `_copy_carried_observations` (`PO/importers/service.py:1868`). A person is found by `from_id` through the normal identity rules. An unknown one stays with `participant_id = NULL` and is not used in personal results.

**REP-07. Fill from what is already stored.** For corpora imported from one Telegram Desktop JSON file, the names may still be in `Message.raw_metadata["reactions"]` (NOW-20). A command `backfill_reactors(corpus_id)` reads them without a new import. It writes how many messages had names. If zero, the owner sees «в этом архиве имён нет, нужен новый экспорт».

**REP-08. Excluded people.** The rows in the database go at once (HARM-06). For the next import, `write_without_people` (`PO/export_filter.py:80`) must also clean `hetaira_merge.reaction_history` and `hetaira_merge.reactors` (NOW-21). The count stays, because it names nobody. `ExcludedPeopleService.places` (`PO/excluded_people.py:134`) must also count rows of `snapshot_message_reactors`.

**REP-09. HTML importer.** Accept both date formats: "17 June 2024, 12:00:00" and "17.06.2024 12:00:00 UTC+03:00". With an offset the time is exact, so use the exact clock. Take the emoji only from `span.emoji` (or the link of a custom emoji), the count from `span.count`, else the number of listed people. Take the names from the `title` of the small pictures. HTML gives names without ids: match only if exactly one participant of the chat has this name, else leave empty.

**REP-10. Same custom emoji, different file names.** Inside one export a custom emoji has one path. Between exports the path may differ. When two exports are merged: for messages present in both with one custom reaction and equal counts, count which paths go together. Join two paths if they match in at least 3 messages and never contradict. Else keep both.

**REP-11. The clock rule.** A corpus with local times cannot take exact times (`PO/importers/service.py:314`). So the new export goes into a **new corpus**, as OWNER-02 of the community plan already says (`docs/community-assistant-plan.md:287`). Tone sets belong to a snapshot and do not move by themselves. Therefore: repair, export, import, and only then start reading (PH-0 before PH-2). For later imports there is REP-13.

**REP-12. What the limit of three means.** TDLib says "at most 3" recent senders per reaction, only in private chats and groups [tdlib]. A user session could ask for the full list [tgfull], but that is a new way of collecting data. This plan does not use it (REJ-12). The import report shows: reactions in total, named, and the share of messages where all are named. Consequences: FORM-14, never a level, never "who reacts most".

**REP-13. Carry the readings into a new archive. Required, not optional.** The removal of a person ends with a new import and the deletion of the old archive. Without this step one removal would throw away all the hours that the owner spent on reading. `carry_readings(old_corpus_id, new_corpus_id)`:

1. finds the same message by chat number, message number and equal `text_hash` (`PO/models.py:315`). A message that is missing or was changed carries nothing;
2. copies the answers into a closed set of the new snapshot with the same seed and cue version. Excluded people are not copied. Personal dictionary entries follow the person's Telegram number, as `PO/owner_assistant.py:436` does it for the owner's plan;
3. finds the *gaps*: new messages that stand in the order of FORM-02 before the last message read in their cell. The screen offers «Дочитать N новых сообщений». Until they are read, the shares are shown only for the time up to the old export.

[E21]: simply reusing the old readings for a longer and warmer archive gave a range that held the truth in 74% of the runs; after the gaps were read, 89%. In that test the export was 40% longer and 161 messages had to be read. A new cue version makes gaps in the same way. This works between JSON exports of the same chat. For an HTML export the numbers must be compared first.

**REP-14. Keep the spans of quotes, links and code.** Today the import joins all parts of a text and forgets which part was a quote, a link or code (`PO/importers/telegram.py:21`). Only a single JSON import still has the raw message (NOW-20). Add a small list `spans` (`kind`, start, end, counted in characters as in the stored text) to `Message.raw_metadata` in the single and the merged import. Text and text hash stay as they are.

---

## 8. Pipeline

New package `PO/tone/`. It does not belong into `chat_rules`: that package may use only the standard library, and tone needs word forms.

**PIPE-01. `tokens.py`: a splitter that keeps signs.** It reads `own_text()` (DATA-10), never the raw message. NFC, `е` and `ё` kept apart as in the rest of the app. Tokens: words (with particles and interjections), rows of brackets, laughter, emoji (whole clusters, without skin tone and variation mark), custom emoji with their path, final dot, `!!!`, `???`, words in capitals. Brackets count as a smile only if they close nothing: not in "(см. ниже)", not in "1)". Written laughter in Russian has many forms; a survey with 2,348 answers lists emoji, stickers, "ахахах", random letters in capitals, ")))", "ору" [lol2024]. Tested on 32 invented cases in [E11]: one disagreement, and that was my own expectation ("хах" is laughter).

**PIPE-02. `cues.py`, version `tone-cues-ru@0.1.0`.** Each cue is a rule with examples and counter-examples in a YAML file, not a value.

| Cue | Class | Starting rule |
|---|---|---|
| `laugh` | play | Laughter tokens of PIPE-01. Written laughter usually refers to the message before and can laugh with or at somebody [konig]; it also closes and opens topics [petitjean]. So it is a cue, not a joke |
| `smile` | none | `)` and more. Not a play cue, because a bracket is often only politeness or softening [brileva] |
| `echo` | play | FORM-07 |
| `play_words` | play | шучу, шутка, прикол, "ну да, ну да", ага конечно, кек |
| `thanks` | act | `chat_rules.kinds.THANKS` |
| `sorry` | act | извини*, прости* (not "простите, а где…" + question), сорян, виноват*, мой косяк |
| `support` | act | держись, сочувствую, обнимаю, всё будет хорошо, соболезную, мы с тобой |
| `care` | act | береги*, "как ты", "как себя чувствуешь", выздоравливай, поешь, доехал* + question |
| `welcome` | act | добро пожаловать, "привет" + newcomer by service message within 24 hours |
| `sharp_you` | sharp | "ты/вы" within 3 words of a negative word or swear root |
| `sharp_deny` | sharp | бред, чушь, "с чего ты взял", "при чём тут", "не ври" |
| `argue` | sharp | "не согласен*" |
| `weak_no` | none; sharp only with a second cue in the same message | "нет," or "но" at the start of a reply, ерунда, неправда. Second cue: ты/вы in the message, `!!`, `??`, or one of the three rows above. Alone these words are everyday planning: "нет, в шесть не могу", "ерунда, успеем" |
| `soften` | none | ладно, проехали, "давай не будем", "ты прав*", "я имел* в виду" |
| `repair_ask` | none | "в смысле?", "не понял*", "что?" as the whole message |
| `shout` | none | Three or more capital words in a row, `!!!` |
| `swear` | none | Roots of Russian obscene words. Marked as a form. It is not sharp by itself: attitudes to swearing differ strongly by place and company [dobrushina] |
| `feeling` | none | Named feeling (DEF-05) |

Rules change only with a new version number. After the census every cue shows its own quality on the screen of the method: how often the owner agreed.

**PIPE-03. `facts.py`.** One pass over the snapshot in the order `(conversation_id, sent_at, id)` with `yield_per=1000`, as in `PO/snapshot_facts.py:100`. Fills DATA-01 and DATA-02. Cached word forms. Talks come from `chat_rules.talks.group_talks`; forum topics are kept apart by that function.

**PIPE-04. Classes before and after, for every message.** `before_class`: `вопрос`, `смешное`, `неприятное` (named bad feeling or bad event words), `спор`, `обычное`, `не ответ`. `after_class`: `смех`, `тепло`, `спор`, `переспрос`, `обычный ответ`, `никто не ответил`. The first that fits wins, in this order. These are classes of **form**. The names on the screen say «дальше был смех», not «это смешно».

**PIPE-05. `census.py`.** Builds the lottery (FORM-02) and the numbers (FORM-03, FORM-13). Runs again after every ten readings, so the range on the screen gets narrower while the owner works. Each portion (100, 300, 200) is its own set and is closed when done, because repeats need a closed set (NOW-09). The numbers are computed over all closed sets with the same seed and cue version.

**PIPE-06. Changes in the annotation service** (`create_set` near `PO/annotation_workbench.py:211`, `unit_context` at `PO/annotation_workbench.py:2546`).

1. `TONE_TASKS = ("tone_key", "tone_to_person", "tone_of_thing", "tone_acts")`, allowed in `create_set` next to the others.
2. New protocol `single_reader_census_v1`: only the FINAL slot, `split = "census"`, no split policy. A census is not training data, so there is nothing to split. The places that compare with `single_final_reference_v1` use a small set of names instead.
3. New lottery `probability-by-cue-v1` instead of `_whole_snapshot_candidates` (`PO/annotation_workbench.py:1942`).
4. `unit_context` obeys `context_policy.next_turns`. For tone it is 0, because the next turn is what we want to study later. It no longer sends `strata` and `split` for this protocol, so the reader cannot see the cue class (NOW-08).
5. `create_reference_drift_protocol` accepts the new protocol and a choice `selection = "first_yes_enriched"`.
6. New codebook `PO/codebooks/ru/tone-v0.1.yaml` in the present format, `validated: false`, with three examples and three counter-examples per answer, all invented.

**PIPE-07. `signs.py`** computes cards (IDEA-2), layers (FORM-04, FORM-05) and changes (FORM-06). **`phrases.py`** computes FORM-08, FORM-15, FORM-16, FORM-17. **`arcs.py`** FORM-09. **`follow_ups.py`** FORM-10. **`change.py`** FORM-11 and FORM-12. **`moves.py`** the reaction moves (IDEA-8, FORM-14).

**PIPE-08. Topics with tone.** A topic's population = text messages of talks in which at least two people use the topic word (from `TopicIndex`, NOW-13). If the census has at least 150 readings inside it, or 60 were read specially for it, show a share with a range. If not, show the cue counts and a button «Прочитать 60 сообщений по этой теме». The topic is called «теплее обычного» only if three things hold: at least 10 marked cases in the topic; the 90% range of the **difference** between the topic and the rest of the chat excludes zero (VAL-03); and it survives a limit of 10% false finds over all topics and labels on the screen (Benjamini-Hochberg, with the posterior chance that the difference has the other sign). [E25], 12 topics × 4 labels without any real difference: the first version (lower end of the topic above the chat's middle) showed 1.6 false topics per screen, the difference rule alone still 1.2, both together 0.12. The price: with two topics where every label is doubled, 2.8 of 8 are found instead of 3.7; tripled, 5.3 instead of 5.5.

**PIPE-09. Runs.** One run type `tone-foundation` (facts, signs, phrases, arcs) and one `tone-census`. Register both in `PO/analysis_resources.py` with a streaming profile, in `PO/recalculation.py`, `PO/capabilities.py` (state PROVISIONAL, UNEVALUATED) and `PO/replay.py`. The facts are built on demand, not during import.

**PIPE-10. Retire the word table.** Remove the affect half of `experimental_dynamics.py` in a new analysis version. Old artifacts stay readable, with the note «старый словарный способ, не используйте». The information half (transfer entropy) stays. The old tone columns leave the screen «Эксперименты».

**PIPE-11. API.** Next to the other analysis routes in `PO/api.py`: `POST /corpora/{id}/tone/build`, `GET /corpora/{id}/tone/overview`, `/tone/signs`, `/tone/signs/{key}`, `/tone/phrases`, `/tone/arcs`, `/tone/follow-ups`, `POST /tone/change`, `GET/POST /tone/dictionary`, `POST /tone/census`, `GET /tone/census/{id}`. All answers carry `snapshot_id`, versions, `validity`, counts and message ids. Personal numbers are returned only by `/tone/signs/{key}?person=` and obey section 12.

**What is already in the code and how this plan uses it.**

| Id | Part | Use here |
|---|---|---|
| USE-01 | Topics with "picked up by others" (`PO/mcp_observatory/topics.py:178`) | Population of a topic (PIPE-08). Not changed |
| USE-02 | Talks (`backend/src/chat_rules/talks.py:21`) | Unit for "what follows" and for heated places. Null models keep whole days, not talks (FORM-04 to 06) |
| USE-03 | Threads made or accepted by the owner (`PO/models.py:2285`), and the search | A heated place or a memory opens in the thread, if there is one. Every number opens a list of messages in the existing reader |
| USE-04 | Comparison with exact fractions (`PO/investigations.py:225`) | FORM-12, as it is |
| USE-05 | Search for change points with shuffled months (`PO/semantic_state.py:3281`) | Not used for tone: it needs a full number for every month, and labels per month are too few. FORM-11 asks about a date the owner names |
| USE-06 | Embedding index (`PO/mcp_observatory/embeddings.py:255`) | Only in the model lane (MODEL-06): split the uses of one sign into two or three kinds of situation; find talks like this one; extra guess for the census. Search by meaning goes on as today |

---

## 9. The model lane (off by default)

**MODEL-01. Why it is separate.** Telegram's terms forbid using platform data "to train, fine-tune, validate" or run AI systems without the explicit consent of all relevant users [tgterms]. The existing local embedding index and local language model raise the same question. That is a decision of the owner (OWN-07), and nothing in the base lane depends on it. What the base lane does take from the chat, said openly: it counts, and some of its numbers are fitted to these counts (the shares, the pull `κ` and the likeness of days `ρ` in FORM-04, the lists of typical words in FORM-08 and FORM-17). That is statistics about this one chat. It stays on this computer, understands no text by itself, is not used for any other chat, and no language or tone model is trained, tuned or tested with it. The rules and word lists are written by hand. We read the terms as not meaning such counts. That is a reading, not a certainty and not legal advice, so it belongs to OWN-07 and RISK-10.

**MODEL-02. What a model may do.** Only one job: give a better guess for every message, which FORM-03 then corrects with the same readings (prediction-powered inference, PPI++ [ppipp], in the form with groups [stratppi]). A bad model makes the range wider, not wrong. In [E3], PPI++ found a rise from 8 to 14% in 91% of the runs with 300 readings per half, a lottery with cue cells in 81%. For rare labels with few readings it was too sure of itself (88% instead of 95%), so it needs at least 10 marked cases per cell.

**MODEL-03. What a model may never do.** Label a message on the screen, act as the second human reader, describe a person, explain a change. Reasons: with small models, conclusions from automatic labels were wrong in about half of 2,361 tested hypotheses [llmhack]. The errors can differ between the groups that are compared. This can cancel out in the check and come back in the result [timoneda].

**MODEL-04. Candidates, checked on their own pages. Nothing is downloaded by this plan.**

| Model | Size, licence | Trained on | Published result | Use |
|---|---|---|---|---|
| `bge-m3` (installed) [hf-bgem3] | MIT | many languages | not a tone model | Vectors of a message without names and dates: new context version `ctx-tone-v1` |
| `qwen3:4b` (installed) [hf-qwen34b] | Apache-2.0 | general | none at this size for our task. A larger relative (Qwen3.5-9B) had accuracy .67 on short made-up Russian emotion sentences, a word list .58 [mursalimov]; rating single Russian words is easier than reading messages [iaroshenko] | Extra guess, four fixed questions |
| `deepvk/RuModernBERT-small` [hf-rumodernbert] | 35M, Apache-2.0 | Russian text | no tone result | Small encoder, only with consent |
| `seara/rubert-tiny2-russian-sentiment` [hf-seara] | 29M, MIT | reviews, news, social posts | macro-F1 .75 on its own mix | Baseline to beat |
| `cointegrated/rubert-tiny2-cedr-emotion-detection` [hf-tinycedr] | 29M, licence not shown | [cedr] | mean F1 .83 over emotions, anger .68 | Not used until the licence is clear |

**MODEL-05. Pass mark.** The guess enters only if it makes the range at least 15% narrower than the cues alone on the same readings, and if its error is similar (difference of at most 10 points) for messages with and without laughter, short and long, and in both periods.

**MODEL-06. Clean context for vectors.** `format_contextual_turn_text` puts the title, the date and names into the text (NOW-14). For tone the text must be only the message and the message it answers. The table already has `context_version` in its unique key, so both kinds can live side by side.

---

## 10. Screens

Design rules: the present visual language and components, plain Russian, one idea per block, the messages one click away. No gauge, no smiley, no red-green scale, no number with decimals. Ranges are drawn with `RangeBar` and also written as words, because intervals alone make readers overrate an effect [hofman].

**SCR-01. A second page inside «Обзор»: «Как здесь говорят».** Not a seventh main item, as the first version said: the project rule names six main views (`frontend/AGENTS.md:7`), and the profiles plan counts on them (its U-10). At the top of «Обзор» stands a switch «Главное · Как здесь говорят». The page has its own address. Three tabs: «Тон», «Слова и знаки», «Разговоры». Reactions are a block inside the second tab, not a tab, because text is the main source.

**SCR-02. Tab «Тон», first glance.** One sentence and at most four lines:

> **Чаще всего здесь говорят ровно. Примерно каждое пятое сообщение — в шутку.**
> в шутку — около 21 из 100 (от 17 до 25)
> тепло — около 9 из 100 (от 7 до 12)
> напряжённо — около 3 из 100 (от 2 до 5)
> двояко — около 4 из 100 (от 3 до 7)
> *Так прочёл владелец 400 сообщений из лотереи. Показать их.*

(Numbers here are invented.) Each line opens the messages that were read, with a button «Почему в лотерее».

**SCR-03. States of «Тон».**

| State | Text on the screen |
|---|---|
| No readings | «Тон ещё никто не читал. Прочитайте 100 сообщений — примерно час. Потом станет понятно, работает ли этот способ в вашем чате.» Button «Начать» |
| Fewer than 100 | «Прочитано 40 из 100. Пока рано для чисел.» |
| 100 to 399 | No middle values. A range («от 14 до 30 из 100») only for labels whose lower end is 10 or more. For every other label one sentence: «не больше 8 из 100» (the 95% point). Mark «Предварительно». [E25], 100 readings: the range for a label of 21% was right in 92% of the runs, the sentence for labels of 3 to 8% in 97 to 100% |
| 400 and more, a label with fewer than 10 marked cases | «редко: не больше 5 из 100» |
| 400 and more, fewer than 40 marked cases | Share and range, with the mark «ещё не проверено повторным чтением» |
| Agreement .60 to .75 | «шаткая разметка: через две недели вы читали эти сообщения иначе» |
| Agreement below .60 | The line is gone. Method page: «не удалось измерить» |

**SCR-04. Reading screen.** The present annotation desk (`frontend/src/components/AnnotationDesk.tsx`) with a new form: context, one message in focus, three questions as rows of buttons, acts as chips. Keys 1–4 for each row, `Enter` for next. «Не понять» is always there and never punished. Ten messages per portion. The names are shown, because the reader needs them to understand; the cue class is hidden. After each portion: «ещё 10 · на сегодня хватит».

**SCR-05. «Когда тон был другим».** Months as `MonthBars` (`frontend/src/components/ui/MonthBars.tsx:27`), with cue counts («сообщения со смехом»), named as cues. Below, the button «Сравнить два периода» opens the change card. No line chart of "tone".

**SCR-06. Change card (IDEA-7).** Four lines: «Видно ли это?» · «Кто говорил?» · «Если считать иначе» · «Что было рядом». The first answer is one of three and names the cue: «Смех: не видно», «Смех: зависит от способа счёта», «Смех: видно, 14 из 100 вместо 9». Under it stands the line about the tone from the readings, or that there are too few (FORM-11). Two fixed sentences at the end: «Первая строка считает слова и знаки, а не тон.» and «Карточка показывает, что было рядом по времени. Причину она не доказывает.» The owner can save it into «Исследования», which exists already (`frontend/src/App.tsx:1139`).

**SCR-07. Tab «Слова и знаки».** Two lists.

- *Словечки*: at most 12 biographies. Under them two short lists: «Привычки чата» (FORM-15) and «Что здесь вспоминают» (FORM-16: the talk where people remembered, and the older talk). People who looked at pictures of their own mail wanted both the everyday words and the special ones [themail]. Each is one line of time: birth, takeovers, sleep, returns. The text says: «родилось в марте · подхватили 6 человек · молчало 4 месяца · вернул другой участник». Opens the first use, three typical uses and the last one.
- *Знаки*: a table with `)`, `)))`, "ок", 👍 and others. Columns: «чаще стоит после», «дальше чаще», «у всех одинаково?». A row opens the card with three small tables, 10 examples and the field «Что это значит здесь» (DATA-04).

**SCR-08. Personal part of a sign card.** Only when FORM-04 allows the statement: «У этого участника `)` чаще стоит после спора, чем можно ожидать по его разговорам: 34 из 100 против 12. По 61 случаю за 32 дня.» With at least five messages from five different days behind it. For another person than the owner, the limits of PROF-01 hold here too. Else «мало данных, чтобы сказать про отдельных людей».

**SCR-09. Tab «Разговоры».** Two blocks. «Где спорили и чем кончилось»: up to 10 heated places as a row of message squares with marks *накал*, *шаг назад*, *конец*. «Что бывает после»: four lines for thanks, apology, support, welcome, for example «После благодарности чаще кто-то отвечает: 61 из 100 против 48 у похожих сообщений». No names on this level. The messages behind show names as everywhere in the app.

**SCR-10. Reactions block.** Before the repair: «Кто ставил реакции, в этом архиве не записано» and a link to the instruction. The table works without names. After the repair: «Telegram назвал N из M».

**SCR-11. Overview.** One line in «Обзор» with the first sentence of «Тон». It opens the second page. No line if there is no census.

**SCR-12. Access.** Every mark has a text, not only a colour. All is usable by keyboard. Emoji are read out with their Unicode name; custom emoji as «свой эмодзи № 12».

---

## 11. MCP

**MCP-01.** `inspect_community` gets two new values of `question_focus`: `tone` and `signs`. Everything it returns is about the chat as a whole, because the program at the other end may be a cloud service.

- `tone` returns shares with ranges, the number of readings and versions, under the same limits as the screen (SCR-03). **No message handles**: a handle next to a label would say «колко» about a message of a named person.
- `signs` returns cards or phrase biographies; optional argument `sign`. Left out: the personal part of a card (SCR-08), dictionary entries with a person, who started, took over or brought back a phrase, and every sign or phrase used by fewer than 5 people, because it would point to somebody. The owner's words from the dictionary are left out if they contain the name of a member.

**MCP-02.** The table `_NOT_MEASURED` (`PO/mcp_observatory/question_routing.py:165`) changes:

- «какое настроение в чате», «атмосфера», «тональность» → route to `tone`. Without a census: «Тон ещё не прочитан: нужно хотя бы 100 размеченных сообщений.» With one: numbers plus «это про слова, а не про чувства людей».
- «какое настроение у *имя*», «кто самый токсичный», «кто злой» → a fixed refusal: «Настроение и характер людей не измеряются.»
- Counting reactions: answer with total counts by emoji, never by person.

**MCP-03.** `query_observatory_views` gets the view `sign_uses` (sign, uses, people, before, after). No person column, no message ids, no filter by person, and only signs with at least 5 people. Else a question like "signs in the messages of X" would lead around MCP-04.

**MCP-04. Nothing about the signs of a named person.** An earlier version gave `inspect_person` a block `expression_habits`. It is removed: the profiles plan keeps own words and signs of a person out of MCP (its G-3), and for the same reason. `inspect_person` stays as it is. If somebody asks, the answer is: «Это есть только в приложении: Обзор → Как здесь говорят.»

**MCP-05.** The server stays read-only. No tool writes a dictionary entry or a reading. A language model connected to the server sees text of the dictionary as data, marked as the owner's words.

---

## 12. People, the bot and the profiles plan

**HARM-01.** Allowed about a named person, inside the app: which signs and which laughter they use differently from what is expected (FORM-04), and the messages in which they thank, apologise, support or welcome, as a list with links (PROF-02). How a person jokes or argues is **not** measured and not promised: there is no cue that is good enough for it. Not allowed: mood, character, diagnosis, "toxic", "cold", place in a ranking.

**HARM-02.** No sorting of people by any tone number, in no screen, API or MCP answer. The API refuses `sort=person`.

**HARM-03.** No alerts and no comparison of a person with their own past tone. "This person became sadder" is not computed anywhere, not even hidden.

**HARM-04.** Heated places are shown without a winner and without "who started". The word «начал» is not used.

**HARM-05.** Named feelings are shown only inside the message. They are never summed per person.

**HARM-06. A removed person is gone at once**, not with the next import. `ExcludedPeopleService.add` (`PO/excluded_people.py:94`) calls the shared `purge_person(session, external_ids)` in the same transaction, for every archive (C-2 of the profiles plan). For this plan it does five things:

1. It deletes the rows of the person's messages in `snapshot_tone_facts` and `snapshot_sign_uses`, and in `snapshot_message_reactors` both the reactions on their messages and the reactions they gave.
2. Rows of other people that point to a message of this person lose the pointer. Their class before or after becomes `removed`. Such a use is left out of the cards. It is not counted as «никто не ответил», because somebody did answer.
3. It deletes the dictionary entries about this person's own meanings. In all other entries the ids of their messages leave `evidence`.
4. It marks every stored tone artifact that used their messages or reactions as out of date: `validity_report = {"status": "out_of_date", "reason": "person_removed"}`. From this moment neither the API nor MCP gives it out; the screen says «Пересчитываем: участник удалён». The rebuild starts after the commit. The old row is deleted when the new one is written, because it can hold numbers and message ids of this person.
5. The census goes on without them. Their messages leave `U`, their readings no longer count and are not shown, and the cell sizes `N_h` and the numbers read `n_h` are counted again. The rest is still a fair lottery, because the order does not depend on who wrote. In [E21] the most active person was removed, and the 90% range held the truth in 88% of the runs (90% before).

Besides this, every read of this plan asks `excluded_participants` (`PO/owner_report.py:127`), so a forgotten step cannot show the person.

*Who builds it.* In the joint order F-0 brings the function, and this plan adds its five steps together with its tables: step 1 for reactors in PH-0, the rest in PH-1. *If this plan is built first*, it brings the function itself in PH-0: `PO/person_rules/removal.py` with the steps above, the deletion of `snapshot_read_cache` for the archives concerned, `clear_all_read_caches()` after the commit (`PO/read_cache.py:281`), and one commit at the end of `add` (today `_store` commits by itself, `PO/excluded_people.py:199`). The profiles plan then adds the steps for its own tables.

*What stays until the old archive is deleted:* the messages, their raw data with names of people who reacted, and the stored answers of the reader. That is so today, and the checklist in the app leads the owner through it. After that come the import without the person and REP-13.

**HARM-07. The community bot** has no path to the archive and may import only a few packages. A test guards this (`backend/tests/test_component_boundaries.py:13`). This stays. The bot may **not** use tone, signs, reactions or heated places, not in a group and not in a private hint. It may keep using the simple rules it already has (questions, thanks). It must not tell anybody that a talk "is getting tense".

**HARM-08.** Thirteen US adults who were interviewed about automatic emotion reading on social media were mostly against it; they doubted that software can really care, judge or act morally [roemmich]. That is a small study about another use, but the direction is clear. So the owner should tell the group that the archive is analysed. This is advice, not a gate of this plan.

**HARM-09. «Не строить профиль».** The profiles plan has a switch for one person (its C-3). It is not a removal: the messages stay in the archive, in the census and in the pattern of the others. But this plan then says nothing about this person: PROF-01, 02, 03 and SCR-08 return `profile_off`, and dictionary entries about their own meanings are deleted. The message rows of DATA-01 and DATA-02 stay. If they went too, the cell sizes of the census would be wrong.

**HARM-10. Only own words, and days.** Every statement about a person counts only the person's own text and needs separate activity days (DATA-10). The pattern of the others follows the same rule, else the two would not be comparable.

**Interface for the plan "participant-profiles".**

| Id | What the other plan may call | What it gets |
|---|---|---|
| PROF-01 | `tone.signs.person_expression(session, snapshot_id, participant_id, limit=5)` | List of `{sign_key, sign_kind, statement, person_share, chat_share, uses, talks, days, certainty, evidence}`; `evidence` is a list of `{message_id, revision_id}`, as in the profiles plan. `chat_share` is the expected share `e` of FORM-04, not the plain average of the chat. Only statements that pass FORM-04, and then the filter below. Empty list plus reason `too_few_uses`, `no_difference_visible` or `profile_off`. If the filter held something back, the reason is `too_few_uses` as well: the answer must not betray that there was something |
| PROF-02 | `tone.signs.person_acts(session, snapshot_id, participant_id)` | Counts of cue messages (thanks, apology, support, welcome, echo) with evidence. They are cues, not tone |
| PROF-03 | `tone.moves.person_reactions(...)` | FORM-14, only after PH-6 |
| PROF-04 | Table `snapshot_sign_uses` joined with `Message.sender_id` | Read only. Must keep the minimum of 20 uses in 10 talks on 10 days, and the filter below |
| PROF-05 | Not available | Tone shares per person, named feelings per person, heated places per person, the readings of the owner about one person |
| PROF-06 | `tone.facts.play_cues(session, snapshot_id, message_ids)` | For each message the play cues `laugh`, `echo`, `play_words` on the message itself and on the first answer by another person. Only for the veto described below |

**Sensitive subjects (PROF-01, PROF-04, SCR-08).** A sign can say more than its form. "This person says X more often than others" is harmless for `)` and not harmless for a word about an illness. So, for other people than the owner:

- Statements about signs of the kinds `swear`, `echo` and `word` pass the filter of the profiles plan (its N-7) before they are shown or returned. The messages shown as evidence pass it for every kind of sign.
- For single words a list of forbidden words is too weak: 61 of 74 single words about health, debts, courts, faith and the like went through the list used in the first experiment of the profiles plan [E22]. Its N-7 now uses `is_harmless()` for single words too, so both plans have the same rule. For `word`, and for the repeated words of `echo`: every content word must be on the built-in list of harmless words (its N-2, `is_harmless()`). Words that the owner added by hand (its N-12) do not count here, because they were judged without seeing this use. For `swear` the sign is only a root from our own closed list, and N-7 is enough.
- Emoji and stickers that name such a subject by themselves (💊, 💉, 🍷, flags, symbols of a faith) are on a short closed list. They get a card for the whole chat, but no personal statement.
- Until `is_harmless()` exists (DATA-10), the three kinds return nothing for other people.

**Play cues as a veto (PROF-06).** The profiles plan collects facts that people told about themselves, and must not take a joke for a fact (its S-2, step 6). It may use our play cues like this:

- *Allowed:* a play cue on the message or on the first answer is a reason to **reject** the fact.
- *Never:* the absence of a cue is no proof that the message was serious. A cue never confirms a fact, never raises its certainty and is never shown as "this was a joke".
- It must read the single cues, not `cue_class`. The class is the first that fits (FORM-02), so "спасибо, ахаха, я теперь чемпион" has the class `act`, and a veto by class would miss the laughter.
- `smile` is not a veto. A bracket is often only politeness (PIPE-02), and it would throw away many true facts.
- In [E9] the echo cue also marked requests for clarification and plain answers. So the veto will reject some true facts. For a veto that is the right side to err on.

The profiles plan owns everything about interests, roles, personality and personal facts. This plan owns signs, cues and tone. If the profiles plan wants to say something about a person's humour, it uses PROF-01 and PROF-02 and does not compute its own.

---

## 13. How each measure is checked, and what makes us drop it

**VAL-01. Is context needed? (pilot, 60 messages)** The owner reads 60 messages alone, and one week later with context. If fewer than 15% of the answers to question 1 or 2 change, context is dropped and reading gets faster. In the same pilot 30 messages are shown a third time with the next turn. If that changes more than 20% of the answers, the app says on the method page that the owner reads without knowing what followed.

**VAL-02. Is the reader steady?** At least 14 days after the main readings, 150 repeats: 40 with the label the first time for the rare labels (messages can serve several labels), 110 others. FORM-13.

| Positive agreement | Lower end of the range | Result |
|---|---|---|
| ≥ .75 | ≥ .60 | Shown |
| ≥ .60 | any | Shown as «шаткая разметка» |
| < .60 | any | Dropped, and the reason is on the method page |
| fewer than 40 marked cases | – | Not judged. The share is shown with the mark «ещё не проверено повторным чтением». For a label with a cue the screen offers 100 more messages from its cell (FORM-02), then the repeat |

Background: across four tasks about a quarter of answers changed when the same people were asked again [abercrombie]. So a perfect result would be suspicious.

**VAL-03. Is there enough?** From 400 readings on, a share is shown only with at least 10 marked cases. Before that this rule would lie: at 100 readings a label with a true share of 3% reaches 10 cases only by luck, and is then shown as 6.4%, with a range that is right in 19% of the cases. So below 400 the rules of SCR-03 hold. Two parts are called different only if the 90% range of the **difference** excludes zero. If one screen compares many parts, the limit of PIPE-08 is added.

**VAL-04. "Both readings" is information.** Differences between readings are often not errors [plank] [frenda]. The share of `оба чтения` is a result. If it is above 25% for question 1, the question itself is wrong for this chat, and the codebook is rewritten once. If it stays above 25%, question 1 is reported only as `всерьёз` against everything else.

**VAL-05. The reader is part of the chat.** Two extra numbers are always computed: shares without messages written by the owner, and without messages addressed to the owner (NOW-23). If one of them is outside the main range, the screen says so. If another member is willing, 60 messages are read by a second person **on the owner's computer**. The difference is shown as «здесь читают по-разному», and nobody is corrected.

**VAL-06. Do sign cards carry meaning?** Test in IDEA-2: at least 14 of 20 for at least three of the five signs (chance alone gives 14 or more in 6% of the cases). Fewer: cards become an internal tool.

**VAL-07. Echo.** At least 30 echoes among the readings. The share of play must be at least twice the share in other answers, and the lower end of the range of the ratio above 1.3. Else the cue is removed.

**VAL-08. Catchphrases.** At least 10 of the top 20 marked «наше». The owner also writes down five known in-jokes **before** seeing the list. If fewer than 2 of 5 are in the top 40, the text says «найдена малая часть».

**VAL-09. Heated places.** At least 28 of 40 found places are disputes. If 10 or more of the 40 ordinary places are disputes too, the screen says «показана только часть споров».

**VAL-10. Change card.** 50 random dates: at most 5 say «видно». Then an invented chat with a known change of 15 points: found in at least half of the runs.

**VAL-11. Reactions.** Test in IDEA-8. Plus after the repair: the named share must be on the screen, and people with fewer than 20 named reactions, or with fewer than 10 days, get no statement.

**VAL-12. Cues.** After the census every cue shows how often the owner agreed (precision) and what part it finds (recall), both weighted by the lottery. A cue with precision below .30 leaves its class. This does not touch the published shares, because they come from the readings.

**VAL-13. Status.** One reader makes a *reference*, not a gold standard (rule GOLD-014, `docs/gold-semantics-requirements.md:23`). All capability records stay PROVISIONAL.

**VAL-14. Rituals and stories.** The owner checks 20 of each. At least 12 rituals must be «да, так и есть»; at least 12 of 20 links to the older talk must be right. Else the ritual list is dropped, or the memory is shown without the link.

---

## 14. Tests

All texts are invented. Fixtures: extend `backend/tests/mcp_archive.py` style archives; one new `tone_archive.py` with about 400 messages, 8 people, 3 topics, one heated place, two in-jokes and one person who uses `)` differently.

| Id | File | What it proves |
|---|---|---|
| TEST-01 | `test_tone_tokens.py` | The 32 cases of [E11] and more: "(см. ниже)", "1)", ")))0)0", "ВЫАЫВАЫВ", "МФЦ ЗАГС", "пахать", ❤ ☺ ✨, skin tones, decomposed `ё`, text without letters |
| TEST-02 | `test_tone_feelings.py` | The 22 phrases of [E11]; "меня это злит" is found, "совсем не хорошо" is not praise, "не бойся" is not the writer's fear, "опять еду на дачу" is nothing |
| TEST-03 | `test_tone_facts.py` | Same rows after shuffled input, on SQLite and PostgreSQL; unknown senders keep a row without a person; edited message uses the snapshot's version |
| TEST-04 | `test_tone_census.py` | Stored chances sum to the right totals; the same seed gives the same messages; the same Telegram numbers give the same order after a new import with new ids; a tiny population read completely gives the exact share; at 100 readings a rare label gives only «не больше»; extra readings in one cell keep the range right; the range covers the truth in 84–95% of 400 simulated runs, also for a label with a share of 3%; a second portion continues the order of the first; `carry_readings` copies nothing for a changed text and lists the gaps |
| TEST-05 | `test_annotation_workbench.py` | Tone context has no next message, no `strata`, no `split`; old sets behave as before |
| TEST-06 | `test_tone_signs.py` | The person with the different `)` is found, a person with 5 uses gets «мало данных», and so does a person with 60 uses on 4 days; **a person who only sits in the joking talks gets no statement**; a person who puts `)` into half of the messages gets none either; the person's own uses are not in the pattern of the others; one member with 900 uses does not make the others «иначе»; a sign that changed for everybody half-way is not «личный»; the draw keeps the number of uses of each person-day; reactions: a person who sits in other talks gets no statement |
| TEST-07 | `test_tone_phrases.py` | A one-week news word and one person's habit are not in-jokes; a returned joke is |
| TEST-08 | `test_tone_arcs.py` | Heated place found; friendly quick exchange is not, also when it is full of "нет, в семь не могу" and "ерунда, успеем"; no person name in the summary fields |
| TEST-09 | `test_tone_change.py` | «Не видно» when nothing changed; every «видно» names its cue, and no text of the card says that the tone changed unless both periods have enough readings; "other people talked" case gives zero to "same people"; short archive gives «слишком короткий архив» |
| TEST-10 | `test_importers.py`, `test_export_merge.py`, `test_telegram_export_shapes.py` | `recent` survives single and merged import; the same person in two exports is one row; the hash of old reactions is unchanged; empty custom id keeps its count |
| TEST-11 | `test_telegram_html.py` | Desktop date format with offset; label without initials and count; three listed people without a number give 3; names from `title` |
| TEST-12 | `test_export_filter.py`, `test_excluded_people.py` | In the new file an excluded person is in neither `reactions`, `reaction_history` nor `reactors`. In the database, **right after the click and without an import**: no row of their messages in the two facts tables, no reaction by them or on their messages, no personal dictionary entry, no id of their messages in any `evidence`, in any pointer or in any answer of API and MCP; tone artifacts are marked and not given out; after the rebuild `N_h` and `n_h` are right. If a step fails, nothing is saved: neither the exclusion nor half a clean-up |
| TEST-13 | `test_snapshots_and_scope.py`, `test_migration_reliability.py`, `test_postgres_parity.py` | Deleting a corpus leaves no row in the three new tables; `purge_person` deletes their rows through the ORM on SQLite and PostgreSQL without the error of the immutability guard; the switch of HARM-09 deletes no message row; the migrations go up and down with data, and Alembic has one head |
| TEST-14 | `test_mcp_observatory_questions.py` | Mood of the chat is routed; mood of a person is refused; no answer sorts people by tone; no answer about tone or signs holds a person, a message id next to a label, or a sign used by fewer than 5 people; `inspect_person` is unchanged |
| TEST-15 | `test_component_boundaries.py` | `community_bot` and `chat_rules` do not import `tone` |
| TEST-16 | Frontend: `HowWeSpeak.test.tsx` and others | Every state of SCR-03; no decimals; every estimate has a range and a link to messages; the reading form works by keyboard; names absent in the heated-place summary |
| TEST-17 | `test_tone_rituals.py` | A Friday phrase is found; a phrase that follows the chat's own busy Fridays is not; a story links to the right old talk and not to yesterday |
| TEST-18 | `test_own_words.py` | Forward gives an empty text; quote, link and code are cut with spans and, where possible, without; a smile in a link is no sign; talk at 01:00 belongs to the evening before; both facts tables agree on talk and day |

Do not open the part `UNSEEN` of the MCP question set when writing TEST-14. Its rule is in the community plan (REPO-05, `docs/community-assistant-plan.md:102`).

---

## 15. Phases

Each phase ends in something useful and can be the last one.

| Phase | Contents | Useful result | Stop if |
|---|---|---|---|
| **PH-0. Repair reactions** | Section 7 without REP-13, DATA-03, its step in `purge_person` (HARM-06; the shared code itself only if F-0 has not brought it), TEST-10 to 13, TEST-18, new export instruction | One new export is enough. Reaction counts and labels are right | The export has no `recent`: do REP-02, 03, 08, 09 only and skip PH-6 |
| **PH-1. Words and signs** | DATA-01, 02, 04, 07, 08, 10, PIPE-01 to 04, `signs.py` without personal part, `phrases.py`, SCR-01, SCR-07, PIPE-10, USE-01 to 04 | Dictionary of the chat with evidence, without any labelling. The wrong 52-word table is gone | VAL-06 and VAL-08 both fail: keep facts, remove the tab |
| **PH-2. First 100 readings** | PIPE-05, 06, SCR-03, 04, VAL-01, REP-13 | The owner knows whether tone can be read here and how long it takes | More than 25% `не понять`, or the owner does not want to go on. PH-1 stays |
| **PH-3. The census** | 300 more readings, SCR-02, 11, PIPE-08, MCP-01, 02; repeats after 14 days (VAL-02) | "How this chat sounds", with ranges; warm and tense topics | All labels below .60: remove the tab «Тон», write down the negative result |
| **PH-4. Conversations** | `arcs.py`, `follow_ups.py`, SCR-09, VAL-09 | How talks heat up and calm down, what follows thanks and apology | VAL-09 fails: hand-marked places only |
| **PH-5. Change** | `change.py`, SCR-05, 06, VAL-10; about 200 more readings so that each of two periods has 300 | An honest answer to "what changed around this date" | VAL-10 fails: do not ship |
| **PH-6. Persons** | FORM-04, 05 for persons, SCR-08, PROF-01 to 04, HARM-09, 10; reactions with names | Personal habits as differences from the chat | No statement passes FORM-04: show «личных различий не видно» |
| **PH-7. Model lane** | Section 9 | Narrower ranges for the same readings | No consent (OWN-07), or MODEL-05 not reached |

Order rule: PH-0 comes before PH-2, because readings belong to a snapshot (REP-11). PH-1 can be built at the same time as PH-0. PH-4, 5 and 6 are independent of each other.

### Joint build order with the profiles plan

F-0 to F-6 are the phases of the profiles plan. This is the same order as its J-1 to J-3. Each plan still works alone.

| Step | Profiles | This plan | Why here |
|---|---|---|---|
| 0 | O-6 | OWN-01 | Minutes. Decides about names of reactions |
| 1 | **F-0** | **PH-0** | Side by side. Both only repair, no new statement about a person. F-0 brings `own_words.py` and `purge_person`; if this plan starts alone, PH-0 brings them (HARM-06) |
| 2 | – | OWN-02: new export into a new archive | After PH-0 with REP-14, so that one import is enough for both plans. Before any reading |
| 3 | **F-1** | **PH-1** | Side by side, two merges. F-1 brings `days.py` and `harmless.py`. The test of DATA-10 compares talks and days of both. After PH-1 the veto cues (PROF-06) are ready |
| 4 | F-2 | PH-2, PH-3 | Independent. The owner's time is short: first the readings of tone, then the case checks of F-2. The signs in P-8 wait for step 6 |
| 5 | F-3 | – | Uses PROF-06 as a veto. Works without it too |
| 6 | P-9 opens after PH-6 | PH-6 | Needs PH-0, PH-1 and F-1. Without F-1 it leaves out `swear`, `echo` and `word` |
| 7 | F-4, F-5 | PH-4, PH-5 | Free order |
| 8 | F-6 | – | Written portraits last |
| – | – | PH-7 | Only with an answer to OWN-07 |

**Files that both plans touch.**

| File | Profiles plan | This plan | Rule |
|---|---|---|---|
| `PO/excluded_people.py` | One commit at the end of `add`, call of `purge_person`, `excluded_participants` moves here (F-0) | Reactors in `places` (PH-0) | F-0 lands first. The other way round only if this plan starts alone |
| `PO/person_rules/removal.py` | Its own tables | The five steps of HARM-06 | Each plan adds a table to `purge_person` in the same commit that creates the table |
| `PO/slicing.py` | D-1 in the list at `:681` | Reactors (PH-0), two facts tables (PH-1) | One line per table |
| `PO/models.py` | D-1 to D-10, D-13, D-14 | DATA-01 to 04 | Own block for each plan. Nothing goes into `IMMUTABLE_MODELS` (DATA-08) |
| `PO/importers/service.py`, `PO/importers/merger.py`, `PO/export_filter.py` | Not changed; its copy step after an import (C-6) is called from the import | Reactors, spans, excluded people (REP-03 to 08, REP-14) | Only this plan changes the importers. REP-13 and C-6 run one after the other |
| `PO/mcp_observatory/question_routing.py` | Two patterns for self-told facts (F-2) | Mood questions, reactions (PH-3) | The first pattern that fits wins (`:357`): refusals about persons stand above the new route for the chat |
| `PO/mcp_observatory/tools.py` | `habits` in `inspect_person` (G-2) | `inspect_community` only (MCP-01) | Different functions |
| `PO/api.py` | Routes A-1 | Routes under `/tone` | Own block |
| `backend/tests/test_component_boundaries.py` | `person_rules`, `person_profiles` | `tone` | One list of packages that the bot may not import |

**Migrations.** Both plans start from `c9d0e1f2a3b4`, and their phases alternate. Rule: whoever merges **second** changes `down_revision` in the own, not yet merged file to the head found then, and runs up and down once more on SQLite and PostgreSQL. A merged revision is never edited, and there is no merge revision with two parents. In the order above: first `add_message_reactors` (PH-0), then `add_person_profiles` (F-1), then `add_tone_tables` (PH-1), then the later ones of the profiles plan. One test checks that Alembic has exactly one head.

---

## 16. What the owner must do

- **OWN-01.** Look into the present export file for `"recent"`. Two minutes. It decides about PH-6.
- **OWN-02.** After PH-0: new export in **Telegram Desktop** (not in Telegram for macOS), JSON, whole period, **stickers ticked**, other media off. Import into a new corpus.
- **OWN-03.** Say which participant is you («Мой план» does this already). Needed for VAL-05.
- **OWN-04.** Readings: 100 pilot (60 of them twice), then 300, then 100 from the cell `sharp` if tension shall be checked, then 150 repeats after two weeks, later about 200 for periods and 60 per topic of interest. About 6 to 9 hours in total, topics not counted. RuSentiment's trained readers did 250 to 350 posts per hour with one question [rusentiment]. We ask four and show context, so 100 to 150 per hour is my guess. The pilot measures it.
- **OWN-05.** Before opening the list of catchphrases: write down five in-jokes you know.
- **OWN-06.** Write meanings for the signs you care about. Ten are enough to start.
- **OWN-07.** Decide about local models: the terms of Telegram, the consent of the people, and whether the present embedding index and local model stay on. Until then the model lane stays off.
- **OWN-08.** Decide whether to tell the group that the archive is analysed for tone (HARM-08).

---

## 17. Risks

| Id | Risk | What we do |
|---|---|---|
| RISK-01 | The owner stops after 100 readings | PH-1 works without readings. SCR-03 shows wide ranges honestly |
| RISK-02 | One reader's view becomes "the truth" | DEF-01 wording, VAL-02, VAL-05, second reader if possible |
| RISK-03 | Cues shown as counts are read as tone | Names of forms («сообщения со смехом»), DEF-08, no colour of good and bad |
| RISK-04 | A personal habit is false and hurts somebody | FORM-04 limits, at most one expected false statement, evidence, owner only |
| RISK-05 | A change card is used as proof in a quarrel | Fixed sentence, «рядом», default «не видно» |
| RISK-06 | Rare serious things (grief, threat) are missed | The app does not claim to find them. Method page says so |
| RISK-07 | A new export, or the removal of a person, changes ids, and readings are lost | PH-0 first, and REP-13 before the second portion is read. An edited message must be read again |
| RISK-08 | Named reactors are only the latest three | FORM-14, no levels |
| RISK-09 | The rules are old in two years ("новый сленг") | Version numbers, VAL-12, distinctive-word list shows new forms |
| RISK-10 | Telegram's terms are read more strictly than here | Base lane has no trained language or tone model, only counts and a few fitted numbers (MODEL-01); OWN-07; not legal advice |
| RISK-11 | Branch changes under this plan | Line numbers are for `8688233`; check the Alembic head again |

---

## 18. Rejected

| Id | Idea | Why not |
|---|---|---|
| REJ-01 | One mood score or a mood curve | Mixes four different things; counted words did not follow feelings [kross]; story-curve methods were shown to depend on smoothing [dhqsa] |
| REJ-02 | A table "emoji = feeling" | [miller16]: readers of the same picture disagreed about its sign in 25% of the pairs; many emoji are unclear even alone [czesto]; one score per emoji loses much [james26]. Owner's main warning |
| REJ-03 | Reactions as labels for the text | [tardelli], [mints]: positive reactions dominate whatever the text is |
| REJ-04 | A bigger ready-made word list (RuSentiLex) as the measure | More than ten thousand entries, made in 2016 from reviews, news and Twitter [rusentilex]; its licence was not confirmed on its own page; word lists do far worse than people [atteveldt]. May be used by hand as a source of ideas for cues |
| REJ-05 | Learning a lexicon from this archive with word vectors | The method needs about ten million words [socialsent]. A group chat is far smaller |
| REJ-06 | A ready emotion model with labels per message | FORM-01. Good results exist for Russian, but on clear public texts: macro-F1 .90 [semeval25] on [brighter], .67 on tweets with jokes left out [rusentitweet], and politeness models are about ten points below people in most languages [tydip]. [ercweak]: most errors on short replies, interjections and negation. [klunder]: 63% in a team chat |
| REJ-07 | A local language model as the reader | [llmhack], [timoneda], [ziems]; also the terms. Evidence **for** it: in [thirdparty] language models guessed the writer's own emotion better than human readers did. But those were large cloud models, which may not be used here, both were weak, and we ask how a member of this chat reads the words, which only a member can answer |
| REJ-08 | An irony detector | Russian work reaches F1 .86 on negative reviews [obridko], where at least one of three readers saw sarcasm in 37% of the texts and all three only in 15%. Models trained on tagged irony fell from .87 to .36 on irony confirmed by authors [isarcasm]. A writer's history helps to find what they meant, not what readers see [opreamagdy], and we ask for the second. Joke collections [fun] hold ready-made jokes, not teasing. In Russian IT chats irony lives on references and hints [akulovich]. We use reading plus the echo cue |
| REJ-09 | Choosing the next messages only by what is most uncertain (active learning) | Agreement was only .449 on actively chosen posts against .654 on random ones [rusentiment]; the chances become unknown. Allowed only with stored chances [active] |
| REJ-10 | Prediction "this talk will become a quarrel" | People reach 72% [zhang18]; it would point at persons |
| REJ-11 | "Emotional contagion" between people | Similar people talk to each other; correlation is not spread [burton] |
| REJ-12 | Collecting full lists of reactors by the API | New data collection beyond an export; not allowed for channels; not needed for differences (E6) |
| REJ-13 | Crowd workers | Private chat; outsiders read worse [thirdparty] |
| REJ-14 | Comparing pairs of messages instead of marking them (best-worst scaling) | More reliable for **strength** [bws], but we do not ask for strength, and it gives an order, not a share |
| REJ-15 | A tab for reactions | The owner asked for text first |
| REJ-16 | PPI++ in the base lane | With cue groups as cells the plain census does the same job and is easier to explain. Kept for MODEL-02 |

---

## 19. Cross-check table

Result of the hostile pass. "Holds" = I found no reason to change it. "Weakened" or "Changed" = the text above is already the new version. Rows marked **(2)** come from a second pass, in which this plan was compared with the plan `docs/plans/participant-profiles` and read by its author as an opponent.

| Item | Evidence | Code | Hostile pass |
|---|---|---|---|
| DEF-01 tone as reading | [barrett] [thirdparty] [kross] | – | **Holds.** [kross] is about feelings on Facebook, and human judges there did track them from whole posts. We do not claim feelings, so both findings fit |
| DEF-02 key | [keltner] [bystrykh] [wallace] | `PO/annotation_workbench.py:49` | **Changed.** First version had "irony yes/no". Four answers now, because double meaning is the point of teasing |
| DEF-03 two questions | [mohammad] [kiesling] | – | **Weakened.** Alignment had α .40 in English. Kept with three coarse answers and VAL-02 as a judge |
| DEF-05 named feelings | [E11] | `PO/experimental_dynamics.py:376` | **Weakened.** My own 22 phrases are no proof. Never summed per person |
| DEF-07 unit | [wallace] [miller17] | `PO/annotation_workbench.py:2564` | **Changed.** Next turn is hidden; context itself must pass VAL-01, because evidence points both ways |
| IDEA-1 census, FORM-02, FORM-03 | [neyman] [ppi] [lang] [E3] [E12] [E16] [E17] | `PO/annotation_workbench.py:1961` | **Changed twice.** The present lottery cannot be used (NOW-07). My own first lottery with 20 cells gave wrong shares for rare labels and was replaced by four cells. PPI++ moved out of the base lane |
| IDEA-1 for topics | [E12] | `PO/mcp_observatory/topics.py:245` | **Weakened.** Only doubled shares are found with 60 readings; small differences stay invisible |
| IDEA-2 meaning by answer | [ssj74] [mints] [goddard] | `backend/src/chat_rules/talks.py:21` | **Weakened.** Many turns have no answer, and a chat has parallel talks. The card shows surroundings; the owner writes the meaning |
| IDEA-3 layers | [hawkins20] [hawkins23] [efron] [E5] [E18] | – | **Holds**, with a cost that is stated: most real differences stay unseen below 50 uses. **(2) Changed:** 10 separate days are needed too |
| IDEA-3 "personal at all?" | [finemoji] [james26] [E14] [E18] | – | **Added by the hostile pass.** The first version took the owner's warning as proved. Now it is tested per sign. **(2) Changed:** the halves are split by days. The split by talks was wrong in 15 to 52% of the runs when days have their own mood |
| FORM-04, FORM-05 expected pattern **(2)** | [E23] | – | **Was wrong, rebuilt.** The opponent showed that a sign was called personal in 80 to 100% of the runs when people only sat in different talks; my own test gave 90 to 100%. Now each person is compared with what is expected from the surroundings of their messages. The opponent proposed the messages **without** the sign; my test showed that this still fails for frequent signs (23 to 47%), so **all** messages are used (0 to 2%). The price is power: 13 to 20% of clear habits are found |
| FORM-04, FORM-05 days **(2)** | [E18] [E23] | `backend/src/chat_rules/talks.py:21` | **Changed.** The null keeps whole person-days, and 10 separate days are needed. Moving whole talks would not have shown the problem. "Same direction in both halves" was tested and left out: no effect |
| FORM-04 others and quarters **(2)** | [E19] | – | **Changed.** Same quarters, and at most 50 uses per person. The pooled pattern made ordinary people "different" because of one heavy member. This is the same fault that the profiles plan found in today's portraits (its B-5) |
| FORM-14 choice of reaction **(2)** | [E24] | – | **Changed.** Same fault as FORM-04, smaller. The talk and the message come before the class |
| FORM-06 change of a sign **(2)** | [E20] | – | **Changed.** Whole days are shuffled, not talks |
| IDEA-4 echo | [wilson] [kreuz] [rudneva] [E9] | – | **Weakened** from label to cue. [rudneva] is one workplace, spoken language |
| IDEA-5 biography | [fine79] [fine05] [altmann] [stewart] [E10] | `PO/mcp_observatory/topics.py:190` | **Changed.** A complicated score did worse than the simple filter. Weak jokes are missed (5.3 of 12) |
| FORM-15 rituals, FORM-16 stories | [golder] [altmannburst] [bietti] [smith14] [storyseeker] | `PO/mcp_observatory/topics.py:163` | **Weak evidence.** One WhatsApp group, long texts. Kept small, with its own drop rule (VAL-14) |
| IDEA-6 arc | [goffman] [sjs77] [norrick] [zhang18] [garcia18] | `backend/src/chat_rules/talks.py:21` | **Weakened.** Only finished talks, no prediction, no "who started" |
| FORM-10 follow-ups | [algoe] [joyce] [lambert] | – | **Weakened.** [algoe] are experiments with witnesses, [joyce] speaks against "tone matters". Wording «следом» |
| IDEA-7 change card | [firebaugh] [kitagawa] [burton] [micits] [golder] [E7] [E8] | `PO/investigations.py:225` | **Holds.** Low power is the price and is printed on the screen. For labels only three groups of people are possible, not single persons |
| IDEA-8 reactions | [backchannel] [rudin] [tardelli] [tdlib] [E6] | `PO/importers/merger.py:342` | **Changed.** Levels per person dropped. Using only complete lists of names made levels worse in [E6], but differences a little better (off by 1 to 2 points, not 1 to 4). So it stays as a control inside FORM-14 |
| REP-02 stickers | [tdesktop-wrap] | `PO/importers/merger.py:351`, `docs/community-assistant-plan.md:286` | **Found by the hostile pass.** The project's own export instruction would lose custom emoji. Read in the source code, not tried with a real export |
| REP-01 macOS app | [tgmac] | – | **Holds** for the source of December 2026. The owner's check OWN-01 decides |
| REP-04 hash | – | `PO/importers/merger.py:366` | **Added.** Without it every old message would look changed |
| FORM-02 order, REP-13 readings **(2)** | [E21] | `PO/importers/service.py:721`, `PO/models.py:277` | **Changed.** The first version ordered by our own message id, which is new after every import. And carrying the readings was "optional", although one removal would have destroyed all of them |
| REP-14 spans **(2)** | – | `PO/importers/telegram.py:21` | **Added.** The import forgets what was a quote. Without spans "own words" is only approximate |
| DATA-08 protection **(2)** | – | `PO/models.py:2640`, `:2767` | **Was wrong, corrected.** The facts table we copy is not in the list of immutable models, and being in it would block a removal |
| DATA-10 shared rules **(2)** | – | `backend/tests/test_component_boundaries.py:13` | **Added.** One place for own words, activity days, harmless words and removal |
| REP-09 HTML | [tdesktop-html] [E1] | `PO/importers/telegram_html.py:110` | **Holds.** The error was reproduced |
| PIPE-02 cues | [brileva] [sysoeva] [lol2024] [dobrushina] | `PO/local_semantic.py:275` | **Changed.** The bracket was a play cue at first; Russian studies call it politeness as often as joy. Swearing is no sharp cue |
| MODEL lane | [tgterms] [llmhack] [timoneda] [mursalimov] | `PO/mcp_observatory/embeddings.py:55` | **Changed** from main way to optional way |
| SCR-02 ranges in words | [hofman] | `frontend/src/components/ui/EpistemicMarks.tsx:117` | **Holds** |
| HARM-06 removal **(2)** | [E21] | `PO/excluded_people.py:94`, `:199` | **Changed.** At once, not with the next import. Not reached before the old archive is deleted: messages, raw data, stored answers of the reader. The text says so |
| HARM-09, HARM-10 **(2)** | – | – | **Added.** The profile switch must not delete message rows, else the census is wrong |
| PROF-01 filter **(2)** | [E22] | – | **Changed.** N-7 of the profiles plan is used. It was made stricter for single words after this finding. The price: many harmless own words stay unseen too |
| PROF-06 play cues **(2)** | [E9] | – | **Added.** Only a veto. Reads single cues, because `cue_class` can hide laughter behind thanks |
| PIPE-08 topics **(2)** | [E25] | `PO/mcp_observatory/topics.py:245` | **Changed.** 1.6 false "above usual" per screen, now 0.12. The difference rule alone was not enough (1.2) |
| FORM-13, VAL-02 not checked yet **(2)** | [E13] [E25] | – | **Changed.** Fewer than 40 marked cases is no failure. 100 more readings in one cell give enough for a label with a cue; without a cue it stays unchecked |
| SCR-03, VAL-03 before 400 readings **(2)** | [E25] | – | **Changed.** The rule of 10 cases picked the runs that were too high. Now «не больше N из 100» |
| FORM-11, SCR-06 name the cue **(2)** | [E3] | – | **Changed.** «Видно» was about cues and sounded like tone |
| PIPE-02 weak words, FORM-09 **(2)** | [E26] | – | **Changed.** "нет," and "ерунда" need a second cue. 24 dialogues of my own are a weak proof; VAL-09 judges |
| MCP-01, 03, 04 **(2)** | – | `PO/mcp_observatory/tools.py:1619` | **Changed.** MCP-04 removed. The same leak was found in MCP-01 (message ids next to a label, biographies, signs of one person) and closed |
| HARM-01, MCP-02 promises **(2)** | – | – | **Removed.** Nothing measures how a person argues or jokes |
| MODEL-01 wording **(2)** | [tgterms] | – | **Corrected.** A few numbers are fitted to the chat's counts, and the text says so now |
| SCR-01 place in the menu **(2)** | – | `frontend/AGENTS.md:7` | **Changed.** No seventh main item |
| HARM-01 to 05 | [roemmich] [abercrombie] | – | **Holds.** PRIN-04 and PRIN-05 of the community plan say the same (`docs/community-assistant-plan.md:66`) |
| VAL-02 repeats | [cicchetti] [abercrombie] [E4] [E13] | `PO/annotation_workbench.py:655` | **Changed.** Random repeats were useless for rare labels in [E4], so they are enriched. A fair reader (true agreement .71) passes only in about 30% of the runs; that is intended |
| MCP-02 | – | `PO/mcp_observatory/question_routing.py:165` | **Holds.** Person questions stay refused |

---

## 20. Open

- **OPEN-01.** Does the owner's export have names of people who reacted? Not known. OWN-01 answers it.
- **OPEN-02.** Is the empty id for custom emoji the same in the released version of Telegram Desktop? I read the development branch. A small export of one invented chat would show it.
- **OPEN-03.** How long does one reading take? The pilot measures it.
- **OPEN-04.** The local language model was not tried, because it was not running and I did not start it.
- **OPEN-05.** Word games across several messages, voice messages and pictures are outside this plan. A chat that jokes mostly with pictures will look more serious than it is. The method page must say so.
- **OPEN-06.** How much do uses of one day resemble each other in a real chat? [E18] shows that the limits depend on it. After PH-1 the app can compute it from DATA-02; then the hard case of [E18] is run again with the real value.
- **OPEN-07.** Does the message number in an HTML export equal the number in the JSON export of the same chat? Needed only if readings should move between the two (REP-13).
