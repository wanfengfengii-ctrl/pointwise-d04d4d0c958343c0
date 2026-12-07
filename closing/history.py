import json


def get_statement(db, statement_id):
    row = db.execute('SELECT content FROM statements WHERE statement_id = ?', (statement_id,)).fetchone()
    return json.loads(row['content']) if row else None
