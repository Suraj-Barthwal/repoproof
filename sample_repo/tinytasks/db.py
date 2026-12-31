import sqlite3

connection = sqlite3.connect("tasks.db", check_same_thread=False)
connection.execute("CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, title TEXT)")
connection.execute("CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, salt BLOB, hash BLOB)")


def insert_task(title: str) -> int:
    with connection:
        return connection.execute("INSERT INTO tasks(title) VALUES (?)", (title,)).lastrowid


def all_tasks() -> list[tuple]:
    return connection.execute("SELECT id, title FROM tasks").fetchall()


def delete_task(task_id: int) -> None:
    with connection:
        connection.execute("DELETE FROM tasks WHERE id = ?", (task_id,))


def insert_user(name: str, salt: bytes, digest: bytes) -> None:
    with connection:
        connection.execute("INSERT INTO users VALUES (?, ?, ?)", (name, salt, digest))


def get_user(name: str):
    return connection.execute("SELECT salt, hash FROM users WHERE name = ?", (name,)).fetchone()
