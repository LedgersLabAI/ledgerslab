import sqlite3

from crm import contacts


def table():
    db = sqlite3.connect(":memory:")
    contacts.create(db)
    contacts.add(db, 1, "Ada", "ada@one.example")
    contacts.add(db, 1, "Ben", "ben@one.example")
    contacts.add(db, 2, "Cleo", "cleo@two.example")
    return db


def test_contacts_are_saved():
    assert table().execute("SELECT COUNT(*) FROM contacts").fetchone() == (3,)


def test_search_by_name_or_email():
    assert contacts.search(table(), 1, "Ada") == ["Ada"]
    assert contacts.search(table(), 1, "one.example") == ["Ada", "Ben"]
    assert contacts.search(table(), 1, "%") == []


def test_another_companys_name_is_not_found():
    assert contacts.search(table(), 1, "Cleo B") == []
