import json
import sqlite3
from contextlib import closing
from account import data_dir
from qa import portable


def db():
    conn = sqlite3.connect(data_dir() / "problems.sqlite", timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS problems
        (slug TEXT PRIMARY KEY, title TEXT, tags TEXT, difficulty TEXT, lesson TEXT, content TEXT, pid INTEGER)""")
    columns = {r[1] for r in conn.execute("PRAGMA table_info(problems)")}
    if "link" not in columns:  # Polygon problem URL, e.g. https://polygon.codeforces.com/<token>/<owner>/<name>
        conn.execute("ALTER TABLE problems ADD COLUMN link TEXT")
        conn.commit()
    return conn


def put(path, difficulty="", lesson=""):
    data = portable(path)
    with closing(db()) as conn, conn:
        conn.execute("""INSERT INTO problems(slug,title,tags,difficulty,lesson,content,pid) VALUES(?,?,?,?,?,?,NULL)
            ON CONFLICT(slug) DO UPDATE SET title=excluded.title,tags=excluded.tags,content=excluded.content""",
            (data["name"], data["statement"]["title"], ", ".join(data.get("tags", [])), difficulty,
             lesson, json.dumps(data, ensure_ascii=False)))
    return data["name"]


def rows(query=""):
    with closing(db()) as conn:
        records = conn.execute("SELECT slug,title,tags,difficulty,lesson,pid,link FROM problems ORDER BY lesson,title")
        return [dict(r) for r in records if query.casefold() in " ".join(str(x or "") for x in r).casefold()]


def manifest(slug):
    with closing(db()) as conn:
        return conn.execute("SELECT content FROM problems WHERE slug=?", (slug,)).fetchone()[0]


def classify(slug, difficulty, lesson):
    with closing(db()) as conn, conn:
        conn.execute("UPDATE problems SET difficulty=?,lesson=? WHERE slug=?", (difficulty,lesson,slug))


def bind(slug, pid):
    with closing(db()) as conn, conn:
        conn.execute("UPDATE problems SET link=CASE WHEN pid IS ? THEN link ELSE NULL END, pid=? WHERE slug=?", (pid, pid, slug))


def set_link(slug, link):
    with closing(db()) as conn, conn:
        conn.execute("UPDATE problems SET link=? WHERE slug=?", (link, slug))

