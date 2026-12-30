"""Russian texts the owner must read and approve before the bot starts (SAFE-09..12, SAFE-14).

Placeholders stay as written: [имя владельца] and [дата]. No real names belong here.
"""

OWNER_NAME = "[имя владельца]"
ANNOUNCEMENT_DATE = "[дата]"
PLACEHOLDERS = (OWNER_NAME, ANNOUNCEMENT_DATE)

ANNOUNCEMENT = (
    "Всем привет! Хочу добавить в чат бота. Его веду я.\n"
    "**Что он делает:** по команде /missed коротко показывает, что вы пропустили. "
    "Ответ видите только вы.\n"
    "**Что он видит:** новые сообщения этого чата. Он держит их в памяти до 14 дней "
    "и не записывает на диск. Старую историю он не видит.\n"
    "**Чего он не делает:** не пишет сам, не составляет портреты и не пользуется "
    "облачными нейросетями.\n"
    "**Если не хотите:** команда /stop — и бот не будет хранить и показывать ваши "
    "сообщения. /forget_me — удалит ваши сообщения из памяти и записи о вас.\n"
    "**Если вы удалили сообщение:** Telegram не говорит об этом боту. Ответьте на своё "
    "сообщение командой /hide до удаления или напишите мне.\n"
    "**Отдельно:** у меня на компьютере есть личная копия истории чата. Я смотрю по ней, "
    "как идёт общение: кто кому отвечает, как встречают новых людей. В ней могут "
    "оставаться и сообщения, которые потом удалили. Никому её не показываю. Если вы "
    "против, напишите мне, и я уберу ваши сообщения.\n"
    "Если есть возражения против бота, напишите до [дата].\n"
)

ANNOUNCEMENT_DESK = (
    "Если вопрос остаётся без ответа, бот может прислать мне отрывок вопроса, ссылку на него "
    "и имена тех, кто недавно писал, чтобы я позвал кого-нибудь. На диске он хранит номер "
    "вопроса, номер автора и номера этих людей до 180 дней. /stop — и вас в этом не будет."
)

PRIVACY = (
    "Я бот, меня ведёт [имя владельца]. Я читаю новые сообщения этого чата и держу их "
    "в оперативной памяти до 14 дней, чтобы ответить на /missed. На диск тексты не пишу. "
    "На диске хранятся только номера: кто нажал /stop, отметка помощника, до какого "
    "сообщения вам показана сводка и время сводки, время отправленных сводок за сутки, "
    "когда вы вошли в чат (14 дней), когда вы пользовались командой (90 дней), просьба "
    "об удалении (90 дней после выполнения), скрытые авторы, номера вопросов и ответов "
    "стола, номер этого чата, обработанные обновления и отложенные удаления коротких "
    "ответов в чате. Тексты никому, кроме "
    "участников чата, не показываю. Если вы удалили сообщение, Telegram мне об этом не "
    "сообщает: оно может оставаться в памяти до 14 дней. Чтобы убрать его сразу, ответьте "
    "на него командой /hide до удаления; если уже удалили, напишите владельцу или отправьте "
    "/forget_me. /stop — не хранить мои сообщения. /resume — снова разрешить. /forget_me — "
    "удалить мои сообщения из памяти и записи обо мне; остаются просьба к владельцу, "
    "отметка /stop и до 14 дней дата входа в чат. "
    + ANNOUNCEMENT_DESK
)

PROFILE = "Бот чата. Показывает, что вы пропустили. Ведёт [имя владельца]. Что я храню: /privacy"

ANNOUNCEMENT_PUBLIC = (
    "Иногда бот сам ответит на такой вопрос и позовёт тех, кто записался командой "
    "/helper_on. Каждое такое сообщение я сначала проверяю."
)


def _usable(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned in PLACEHOLDERS:
        return None
    return cleaned


def fill_text(text: str, *, owner_name: str | None, announcement_date: str | None) -> str:
    filled = text
    name = _usable(owner_name)
    date = _usable(announcement_date)
    if name is not None:
        filled = filled.replace(OWNER_NAME, name)
    if date is not None:
        filled = filled.replace(ANNOUNCEMENT_DATE, date)
    return filled


def filled_privacy(*, owner_name: str | None, announcement_date: str | None) -> str:
    return fill_text(
        PRIVACY, owner_name=owner_name, announcement_date=announcement_date
    )


def unfilled_member_texts(
    *, owner_name: str | None, announcement_date: str | None
) -> list[str]:
    texts = {
        "privacy": filled_privacy(
            owner_name=owner_name, announcement_date=announcement_date
        ),
        "profile": fill_text(
            PROFILE, owner_name=owner_name, announcement_date=announcement_date
        ),
        "announcement": fill_text(
            ANNOUNCEMENT, owner_name=owner_name, announcement_date=announcement_date
        ),
    }
    leftover: list[str] = []
    for label, text in texts.items():
        if any(placeholder in text for placeholder in PLACEHOLDERS):
            leftover.append(label)
    return leftover
