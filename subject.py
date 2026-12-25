"""Is the query about a person or about a thing? A small, explainable rule set."""
from __future__ import annotations

import re

PERSON, THING = 'person', 'thing'

FIRST_NAMES = set('''
александр александра алексей алена алина алиса алла анастасия анатолий андрей анна антон антонина арина аркадий арсений артем артём артур
богдан борис вадим валентин валентина валерий валерия варвара василий вера вероника виктор виктория виталий влад владимир владислав
всеволод вячеслав галина геннадий георгий герман глеб григорий даниил данил данила дарья денис диана дмитрий ева евгений евгения
егор екатерина елена елизавета жанна захар зинаида зоя иван игнат игорь илья инна ирина карина кира кирилл клавдия константин
кристина ксения лариса лев леонид лидия лилия любовь людмила макар максим маргарита марина мария марк матвей милана мирослав михаил
надежда назар наталия наталья нина никита николай оксана олег олеся ольга павел петр пётр полина раиса регина родион роман ростислав
руслан савелий светлана семен семён сергей снежана софия софья станислав степан снежана виолетта ангелина милена камила диляра лилиана эвелина элина ярослава злата есения стефания мирослава амина арина ульяна агата василиса владислава марьяна нелли инга эмма ника тая лера вика юля ксюша соня поля гриша ваня сеня витя толя костя слава стас антоха влада альбина регина роза римма раиса жанна карим тимур рустам марат ильдар айдар азат алан арман ерлан нурлан айгуль гульнара динара мадина аружан асель айдана давид арсен армен гор нарек ани мариам гиорги нино тарас остап богдана оксана соломия степан таисия тамара татьяна тимофей тимур ульяна федор фёдор
эдуард эльвира эмиль юлия юрий яков яна ярослав саша маша даша паша миша дима женя коля оля таня настя катя лена сережа
alex alexander alice amanda andrew anna anthony ashley barbara benjamin brian charles christopher daniel david deborah donald dorothy
edward elizabeth emily emma eric george hannah helen ivan jack jacob james jane jason jeffrey jennifer jessica john jonathan joseph
joshua julia karen katherine kenneth kevin kimberly laura linda lisa margaret maria mark mary matthew michael michelle nancy nicholas
olivia pamela patricia paul peter rachel rebecca richard robert ronald ryan samantha samuel sandra sarah scott sophia stephanie stephen
steven susan thomas timothy tyler victoria william
'''.split())

# Any of these words means the query describes a thing or asks for one.
THING_WORDS = set('''
как что где почему зачем сколько какой какая какое купить цена скачать настройка настроить установка установить инструкция обзор отзывы
ошибка программа приложение игра сайт сервис фильм сериал песня альбом книга рецепт курс урок документация версия обновление поиск
how what where why buy price download install setup guide review error app software program game site service movie song book recipe
course tutorial docs documentation version update player server library framework open source free best studio code
майнкрафт телефон ноутбук компьютер видеокарта процессор сеть рендер диск облако хранилище
google chrome windows adobe microsoft apple android linux telegram discord youtube blender unreal engine unity cloud storage drive
minecraft iphone samsung video music game news city university company group team street river mountain
'''.split())

PATRONYMIC = re.compile(r'(?:ович|евич|ьич|овна|евна|ична|инична)$')
SURNAME = re.compile(r'(?:ов|ова|ев|ева|ёв|ёва|ин|ина|ын|ына|ский|ская|цкий|цкая|енко|чук|щук|юк|ян|дзе|швили)$')
# «Нижний», «Стиральная», «Новое»: ordinary adjectives point at a thing, surnames in -ский do not.
ADJECTIVE = re.compile(r'(?<!ск)(?<!цк)(?:ый|ий|ая|ое|ее|ые|ие)$')
INITIALS = re.compile(r'(?:[A-ZА-ЯЁ]\.\s*){1,2}')
QUESTIONS = ((re.compile(r'^(?:кто\s+(?:такой|такая|такие)|who\s+is)\s+', re.I), PERSON),
             (re.compile(r'^(?:что\s+(?:такое|значит)|what\s+is)\s+', re.I), THING))


def strip_question(target: str) -> tuple[str, str]:
    """«кто такой X» → (X, person); «что такое X» → (X, thing)."""
    for pattern, subject in QUESTIONS:
        rest = pattern.sub('', target).strip(' ?')
        if rest and rest != target.strip(' ?'):
            return rest, subject
    return target, ''


def _squash(word: str) -> str:
    """«Снежанна» and «Снежана», «Филипп» and «Филип» are the same first name."""
    return re.sub(r'(.)\1', r'\1', word.replace('ё', 'е'))


SQUASHED_NAMES = {_squash(name) for name in FIRST_NAMES}


def detect_subject(target: str) -> str:
    plain = target.replace('"', '').strip()
    if re.search(r'[\d@/:_]', plain):
        return THING
    initials = INITIALS.search(plain)
    words = INITIALS.sub(' ', plain).split()
    if initials and len(words) == 1 and words[0][:1].isupper():
        return PERSON
    if not 2 <= len(words) <= 3 or not all(re.fullmatch(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", w) for w in words):
        return THING
    low = [word.casefold() for word in words]
    if THING_WORDS.intersection(low):
        return THING
    if any(_squash(word) in SQUASHED_NAMES for word in low) or any(PATRONYMIC.search(word) for word in low):
        return PERSON
    if any(ADJECTIVE.search(word) for word in low):
        return THING
    if any(SURNAME.search(word) for word in low if re.fullmatch(r'[а-яё-]+', word)):
        return PERSON
    # Unknown words written as a name («Имя Фамилия») are a person until told otherwise.
    titled = all(word[:1].isupper() and word[1:].islower() for word in words)
    return PERSON if titled else THING


LATIN = dict(zip('абвгдеёжзийклмнопрстуфхцчшщъыьэюя',
                 ['a','b','v','g','d','e','e','zh','z','i','y','k','l','m','n','o','p','r','s','t','u','f',
                  'kh','ts','ch','sh','shch','','y','','e','yu','ya']))


def transliterate(text: str) -> str:
    return ''.join(LATIN.get(char, char) for char in text.casefold())


def search_variants(plan, kind: str, count: int) -> list[tuple[str, str]]:
    """Different public-web searches about one query, one per spider: (label, search text)."""
    name = plan.target.replace('"', '').strip()
    context = (' ' + plan.context) if plan.context else ''
    cyrillic = bool(re.search(r'[а-яё]', name, re.I))
    quoted = f'"{name}"'
    if kind == 'text' and plan.subject == PERSON:
        parts = name.split()
        other = f'"{parts[-1]} {" ".join(parts[:-1])}"' if len(parts) > 1 else quoted
        options = [('имя', quoted + context), ('соцсети', quoted + context + ' site:vk.com OR site:ok.ru OR site:t.me'),
                   ('обратный порядок', other + context),
                   ('латиницей', f'"{transliterate(name).title()}"' + context) if cyrillic else
                   ('профили', quoted + context + ' site:linkedin.com OR site:github.com'),
                   ('видео и фото', quoted + context + ' site:youtube.com OR site:instagram.com'),
                   ('публикации', quoted + context + (' интервью новости' if cyrillic else ' interview news'))]
    elif kind == 'username':
        nick = name.lstrip('@')
        options = [('ник', f'"{nick}"' + context), ('код', f'"{nick}" site:github.com OR site:gitlab.com'),
                   ('соцсети', f'"{nick}" site:t.me OR site:vk.com OR site:reddit.com'), ('профиль', f'{nick} profile' + context)]
    elif kind in {'domain', 'email', 'ip'}:
        options = [('точно', quoted + context), ('упоминания', quoted + ' -site:' + name if kind == 'domain' else quoted + ' contact'),
                   ('код', quoted + ' site:github.com'), ('обсуждения', quoted + ' forum OR reddit')]
    else:
        query = name + context
        options = [('запрос', query), ('официальное', query + (' официальный сайт' if cyrillic else ' official site')),
                   ('обсуждения', query + (' форум отзывы' if cyrillic else ' forum review')),
                   ('инструкции', query + (' инструкция' if cyrillic else ' documentation')),
                   ('код', query + ' github'), ('видео', query + ' youtube')]
    seen = {}
    for label, text in options:
        seen.setdefault(text, label)
    return [(label, text) for text, label in seen.items()][:max(1, count)]
