"""Contacts of several companies, in one table."""


def create(db) -> None:
    db.execute("CREATE TABLE contacts (company_id INTEGER, name TEXT, email TEXT)")


def add(db, company_id: int, name: str, email: str) -> None:
    db.execute("INSERT INTO contacts VALUES (?, ?, ?)", (company_id, name, email))
