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
