import pytest

from ost_find import Finding
from search_quality import analyse, parse_query
from subject import detect_subject, search_variants


@pytest.mark.parametrize('query', ['Иван Петров', 'иван петров', 'Петрова Анна Сергеевна', 'Смирнов А.В.', 'John Smith'])
def test_people_are_recognised(query):
    assert detect_subject(query) == 'person'


@pytest.mark.parametrize('query', ['настройка Blender', 'Visual Studio Code', 'open source video player',
                                   'как установить python', 'Нижний Новгород', 'iphone 15', 'example.com'])
def test_things_are_not_people(query):
    assert detect_subject(query) == 'thing'


def test_questions_set_the_subject_and_drop_the_question_words():
    person = parse_query('кто такой Линус Торвальдс?')
    assert (person.target, person.subject) == ('Линус Торвальдс', 'person')
    thing = parse_query('что такое Иван Купала')
    assert (thing.target, thing.subject) == ('Иван Купала', 'thing')


def test_the_owner_can_override_the_guess():
    assert parse_query('Visual Studio', 'person').subject == 'person'
    assert parse_query('Иван Петров', 'thing').subject == 'thing'


def test_full_name_outranks_a_namesake_with_half_of_it():
    rows = analyse('Иван Петров', [
        Finding('Bing', 'Петров: история фамилии', 'https://a.example/1', 'Петров'),
        Finding('Bing', 'Иван Петров, инженер', 'https://b.example/2', 'Иван Петров'),
    ])['results']
    assert rows[0]['url'].startswith('https://b.example')
    assert any('часть имени' in warning for warning in rows[1]['warnings'])


@pytest.mark.parametrize('query', ['Милана Мормыш', 'милана мормыш', 'Эвелинна Кравец', 'Zyta Kwiek', 'Тарас Бульбаш'])
def test_unusual_surnames_and_spellings_are_still_people(query):
    assert detect_subject(query) == 'person'


@pytest.mark.parametrize('query', ['Красная Площадь', 'Google Chrome', 'стиральная машина'])
def test_ordinary_names_of_things_stay_things(query):
    assert detect_subject(query) == 'thing'


def test_spiders_get_different_searches():
    variants = search_variants(parse_query('Милана Мормыш'), 'text', 6)
    texts = [text for _, text in variants]
    assert len(texts) == len(set(texts)) == 6
    assert '"Milana Mormysh"' in texts and '"Мормыш Милана"' in texts
    assert len(search_variants(parse_query('python'), 'text', 1)) == 1


def test_latin_spelling_counts_as_the_same_person():
    rows = analyse('Милана Мормыш', [Finding('Bing', 'Milana Mormysh — profile', 'https://c.example/3', '')])['results']
    assert rows[0]['relevance'] == 100
