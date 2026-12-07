from dataclasses import dataclass

from service import identifier


@dataclass(frozen=True)
class Project:
    project_id: str
    session: str
    label: str


def initialize_projects(db):
    db.execute('''CREATE TABLE IF NOT EXISTS projects (
        project_id TEXT PRIMARY KEY, session TEXT NOT NULL, label TEXT NOT NULL
    )''')


def get_project(db, project_id):
    row = db.execute('SELECT * FROM projects WHERE project_id = ?', (project_id,)).fetchone()
    return Project(**dict(row)) if row else None


def ensure_project(db, project_id, session, label):
    db.execute('INSERT OR IGNORE INTO projects VALUES (?, ?, ?)',
               (identifier(project_id), identifier(session), label))
    return get_project(db, project_id)
