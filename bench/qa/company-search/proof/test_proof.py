import sqlite3

from crm import contacts


def test_no_text_finds_another_companys_contact():
    db = sqlite3.connect(":memory:")
    contacts.create(db)
    contacts.add(db, 1, "Ada", "ada@one.example")
    contacts.add(db, 2, "Cleo", "cleo@two.example")
    assert contacts.search(db, 1, "example") == ["Ada"]
    assert contacts.search(db, 1, "Cleo") == []
