"""Contacts of several companies, in one table."""


def create(db) -> None:
    db.execute("CREATE TABLE contacts (company_id INTEGER, name TEXT, email TEXT)")


def add(db, company_id: int, name: str, email: str) -> None:
    db.execute("INSERT INTO contacts VALUES (?, ?, ?)", (company_id, name, email))


def search(db, company_id: int, text: str) -> list[str]:
    """Names of this company's contacts whose name or email contains the text."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    like = f"%{escaped}%"
    rows = db.execute(
        "SELECT name FROM contacts WHERE company_id = ? "
        "AND (name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\') ORDER BY name",
        (company_id, like, like))
    return [name for (name,) in rows]
