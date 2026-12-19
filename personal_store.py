"""Authenticated personal data. Independent of the operator's legacy vault.

Every object operation requires an owner. SQLite transactions enforce quotas and
writes; retrieval is deterministic and offline, with keyword ranking and optional owner-scoped embedding scores.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
import uuid

import config
from profiles import SENSITIVE

DB = config.ROOT_DATA / 'personal.db'
TYPES = {'semantic', 'episodic', 'project', 'behavioral'}


@contextlib.contextmanager
def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def migrate():
    with connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS accounts (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, login TEXT UNIQUE NOT NULL,
          salt TEXT NOT NULL, password TEXT NOT NULL, memory_enabled INTEGER NOT NULL DEFAULT 1,
          created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS auth_sessions (
          token TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
          expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS conversations (
          id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
          title TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS personal_conversations_owner ON conversations(owner, updated);
        CREATE TABLE IF NOT EXISTS messages (
          id TEXT PRIMARY KEY, conversation TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
          owner TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, role TEXT NOT NULL,
          content TEXT NOT NULL, context TEXT NOT NULL DEFAULT '[]', created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS personal_memories (
          id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
          kind TEXT NOT NULL, content TEXT NOT NULL, source TEXT NOT NULL,
          project TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1,
          confirmed INTEGER NOT NULL DEFAULT 1, confidence REAL NOT NULL DEFAULT 1,
          conflict TEXT, created REAL NOT NULL, updated REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS personal_memories_owner ON personal_memories(owner, active);
        CREATE TABLE IF NOT EXISTS personal_vectors (
          owner TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
          memory TEXT PRIMARY KEY REFERENCES personal_memories(id) ON DELETE CASCADE,
          fingerprint TEXT NOT NULL, vector TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS attachments (
          id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
          name TEXT NOT NULL, mime TEXT NOT NULL, content TEXT NOT NULL, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS message_attachments (
          message TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
          attachment TEXT NOT NULL REFERENCES attachments(id) ON DELETE CASCADE,
          owner TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
          PRIMARY KEY(message,attachment));
        CREATE TABLE IF NOT EXISTS usage (
          owner TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, day TEXT NOT NULL,
          requests INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(owner, day));
        ''')
    try:
        DB.chmod(0o600)
    except OSError:
        pass


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


def register(name, login, password):
    name, login = str(name).strip(), str(login).strip().casefold()
    if not 1 <= len(name) <= 60 or not re.fullmatch(r'[a-z0-9@._+-]{3,120}', login):
        raise ValueError('Use a name and an account ID with at least 3 letters or numbers.')
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError('Choose a password between 12 and 256 characters.')
    uid, salt = uuid.uuid4().hex, secrets.token_hex(16)
    with connect() as c:
        try:
            c.execute('INSERT INTO accounts (id,name,login,salt,password,created) VALUES (?,?,?,?,?,?)',
                      (uid, name, login, salt, password_hash(password, salt), time.time()))
        except sqlite3.IntegrityError:
            raise ValueError('That account ID is unavailable.') from None
    return uid


def login(login, password):
    with connect() as c:
        row = c.execute('SELECT * FROM accounts WHERE login=?', (str(login).casefold().strip(),)).fetchone()
    # Equal-cost failure for unknown accounts.
    actual = password_hash(str(password)[:256], row['salt'] if row else '00' * 16)
    if not row or not hmac.compare_digest(actual, row['password']):
        raise ValueError('Account ID or password is incorrect.')
    return row['id']


def new_session(owner):
    token = secrets.token_urlsafe(40)
    with connect() as c:
        c.execute('DELETE FROM auth_sessions WHERE expires < ?', (time.time(),))
        c.execute('INSERT INTO auth_sessions VALUES (?,?,?)', (digest(token), owner, time.time() + 30*86400))
    return token


def authenticate(token):
    with connect() as c:
        row = c.execute('SELECT owner FROM auth_sessions WHERE token=? AND expires>?',
                        (digest(token), time.time())).fetchone()
    return row['owner'] if row else None


def account(owner):
    with connect() as c:
        row = c.execute('SELECT id,name,login,memory_enabled FROM accounts WHERE id=?', (owner,)).fetchone()
    return dict(row) if row else None


def settings(owner, enabled):
    if not isinstance(enabled, bool):
        raise ValueError('memory_enabled must be true or false')
    with connect() as c:
        c.execute('UPDATE accounts SET memory_enabled=? WHERE id=?', (enabled, owner))


def revoke(token):
    with connect() as c:
        c.execute('DELETE FROM auth_sessions WHERE token=?', (digest(token),))


def delete_account(owner):
    with connect() as c:
        c.execute('DELETE FROM accounts WHERE id=?', (owner,))


def words(text):
    stop = {'the','and','for','that','with','this','what','about','your','you','are','please','have','from','how','can','tell','does'}
    return set(re.findall(r'[^\W_]{2,}', text.casefold())) - stop


def memories(owner):
    with connect() as c:
        return [dict(r) for r in c.execute('SELECT * FROM personal_memories WHERE owner=? ORDER BY updated DESC', (owner,))]


def save_memory(owner, content, kind='semantic', source='Explicitly saved', project='', confirmed=True):
    content, project = str(content).strip(), str(project).strip()[:120]
    if kind not in TYPES or not 1 <= len(content) <= 4000:
        raise ValueError('Choose a memory type and write between 1 and 4,000 characters.')
    if SENSITIVE.search(content):
        raise ValueError('Remove credentials and secrets before saving a memory.')
    if not isinstance(confirmed, bool):
        raise ValueError('Confirmation must be true or false.')
    wanted, conflict = words(content), None
    canonical = lambda value: ' '.join(value.casefold().split()).rstrip('.')
    mid, now = uuid.uuid4().hex, time.time()
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        existing = c.execute('SELECT * FROM personal_memories WHERE owner=?',(owner,)).fetchall()
        for row in existing:
            m = dict(row)
            if canonical(content) == canonical(m['content']):
                return m, 'known'
            overlap = len(wanted & words(m['content'])) / max(1,len(wanted | words(m['content'])))
            if overlap >= .55 and m['kind'] == kind:
                conflict = m['id']
        c.execute('''INSERT INTO personal_memories
          (id,owner,kind,content,source,project,active,confirmed,confidence,conflict,created,updated)
          VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
          (mid,owner,kind,content,str(source)[:200],project,confirmed and not bool(conflict),confirmed,
           1.0 if confirmed else .5,conflict,now,now))
        result = dict(c.execute('SELECT * FROM personal_memories WHERE id=? AND owner=?',(mid,owner)).fetchone())
    return result, 'review' if conflict else 'saved'


def update_memory(owner, mid, data):
    current = next((m for m in memories(owner) if m['id'] == mid), None)
    if not current:
        raise LookupError('Memory not found.')
    content = str(data.get('content', current['content'])).strip()
    kind = data.get('kind', current['kind'])
    if not 1 <= len(content) <= 4000 or SENSITIVE.search(content) or kind not in TYPES:
        raise ValueError('Invalid memory or sensitive content.')
    active = data.get('active', bool(current['active']))
    confirmed = data.get('confirmed', bool(current['confirmed']))
    if not isinstance(active, bool) or not isinstance(confirmed, bool):
        raise ValueError('Activity and confirmation must be true or false.')
    with connect() as c:
        c.execute('''UPDATE personal_memories SET content=?,kind=?,active=?,confirmed=?,confidence=?,
          project=?,conflict=NULL,updated=? WHERE id=? AND owner=?''',
          (content, kind, active, confirmed, 1 if confirmed else .5,
           str(data.get('project', current['project']))[:120], time.time(), mid, owner))
        scrub_context(c, owner, mid)
        c.execute('DELETE FROM personal_vectors WHERE owner=? AND memory=?', (owner,mid))


def scrub_context(c, owner, mid):
    # Remove snapshots as well as retrieval records when a memory is changed/deleted.
    for row in c.execute("SELECT id,context FROM messages WHERE owner=? AND context!='[]'", (owner,)).fetchall():
        items = [m for m in json.loads(row['context']) if m.get('id') != mid]
        c.execute('UPDATE messages SET context=? WHERE id=? AND owner=?', (json.dumps(items), row['id'], owner))


def forget_memory(owner, mid):
    with connect() as c:
        c.execute('DELETE FROM personal_memories WHERE id=? AND owner=?', (mid, owner))
        c.execute('UPDATE personal_memories SET conflict=NULL WHERE conflict=? AND owner=?', (mid, owner))
        scrub_context(c, owner, mid)


def retrieve(owner, query, budget=4800, semantic_scores=None):
    if not account(owner)['memory_enabled']:
        return []
    wanted = words(query)
    ranked = []
    for m in memories(owner):
        if not m['active'] or not m['confirmed'] or m['conflict']:
            continue
        overlap = len(wanted & words(m['content'] + ' ' + m['project']))
        semantic = max(-1,min(1,float((semantic_scores or {}).get(m['id'], 0))))
        if not overlap and semantic < .55 and m['kind'] != 'behavioral':
            continue
        m['relevance'] = semantic * 3 + overlap * 2 + m['confidence'] + (1 if m['kind'] == 'behavioral' else 0)
        ranked.append(m)
    ranked.sort(key=lambda m: (-m['relevance'], -m['updated']))
    result, used = [], 0
    for m in ranked[:8]:
        size = len(m['content']) + len(m['source']) + 100
        if used + size > budget:
            continue
        result.append(m)
        used += size
    return result


def conversations(owner):
    with connect() as c:
        return [dict(r) for r in c.execute('SELECT * FROM conversations WHERE owner=? ORDER BY updated DESC', (owner,))]


def create_conversation(owner, title='New conversation'):
    cid, now = uuid.uuid4().hex, time.time()
    with connect() as c:
        c.execute('INSERT INTO conversations VALUES (?,?,?,?,?)', (cid, owner, title[:100], now, now))
    return cid


def conversation(owner, cid):
    with connect() as c:
        row = c.execute('SELECT * FROM conversations WHERE id=? AND owner=?', (cid, owner)).fetchone()
        if not row:
            raise LookupError('Conversation not found.')
        messages = [dict(r) for r in c.execute('SELECT * FROM messages WHERE conversation=? AND owner=? ORDER BY created,id', (cid, owner))]
    for m in messages:
        m['context'] = json.loads(m['context'])
        with connect() as c:
            m['attachments'] = [dict(r) for r in c.execute('''SELECT a.id,a.name,a.mime FROM attachments a
                JOIN message_attachments ma ON ma.attachment=a.id WHERE ma.message=? AND ma.owner=? AND a.owner=?''',
                (m['id'],owner,owner))]
    return {**dict(row), 'messages': messages}


def append_message(owner, cid, role, content, context=None, attachments=None):
    conversation(owner, cid)
    mid, now = uuid.uuid4().hex, time.time()
    with connect() as c:
        c.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?)', (mid, cid, owner, role, content, json.dumps(context or []), now))
        for aid in attachments or []:
            row = c.execute('SELECT id FROM attachments WHERE id=? AND owner=?',(aid,owner)).fetchone()
            if not row:
                raise LookupError('Attachment not found.')
            c.execute('INSERT INTO message_attachments VALUES (?,?,?)',(mid,aid,owner))
        c.execute('UPDATE conversations SET updated=? WHERE id=? AND owner=?', (now, cid, owner))
        if role == 'user':
            c.execute("UPDATE conversations SET title=? WHERE id=? AND owner=? AND title='New conversation'", (content[:80], cid, owner))
    return mid


def delete_conversation(owner, cid):
    with connect() as c:
        files = [r[0] for r in c.execute('''SELECT ma.attachment FROM message_attachments ma
            JOIN messages m ON m.id=ma.message WHERE m.conversation=? AND ma.owner=?''',(cid,owner))]
        c.execute('DELETE FROM conversations WHERE id=? AND owner=?', (cid, owner))
        for aid in files:
            in_use=c.execute('SELECT 1 FROM message_attachments WHERE attachment=? AND owner=?',(aid,owner)).fetchone()
            if not in_use:
                c.execute('DELETE FROM attachments WHERE id=? AND owner=?',(aid,owner))
                scrub_context(c,owner,aid)


def truncate(owner, cid, mid):
    data = conversation(owner, cid)
    target = next((m for m in data['messages'] if m['id'] == mid), None)
    if not target:
        raise LookupError('Message not found.')
    ids = [m['id'] for m in data['messages'][data['messages'].index(target):]]
    with connect() as c:
        c.executemany('DELETE FROM messages WHERE id=? AND owner=?', [(i, owner) for i in ids])


def reserve_usage(owner, limit):
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        day = time.strftime('%Y-%m-%d', time.gmtime())
        c.execute('INSERT OR IGNORE INTO usage VALUES (?,?,0)', (owner, day))
        row = c.execute('SELECT requests FROM usage WHERE owner=? AND day=?', (owner, day)).fetchone()
        if row[0] >= limit:
            raise ValueError('Daily conversation limit reached. Try again tomorrow.')
        c.execute('UPDATE usage SET requests=requests+1 WHERE owner=? AND day=?', (owner, day))


def search_conversations(owner, query):
    query = str(query).strip()[:200]
    wanted = words(query)
    if not wanted:
        return conversations(owner)
    with connect() as c:
        rows = c.execute('''SELECT c.*, group_concat(m.content, ' ') AS body FROM conversations c
            LEFT JOIN messages m ON m.conversation=c.id AND m.owner=c.owner
            WHERE c.owner=? GROUP BY c.id ORDER BY c.updated DESC''', (owner,)).fetchall()
    return [{k:r[k] for k in ('id','owner','title','created','updated')} for r in rows
            if wanted.issubset(words(r['title']+' '+(r['body'] or '')))]


def branch(owner, cid, mid):
    data = conversation(owner, cid)
    target = next((m for m in data['messages'] if m['id']==mid and m['role']=='user'), None)
    if not target:
        raise LookupError('Message not found.')
    new_id = create_conversation(owner, data['title']+' · branch')
    for m in data['messages'][:data['messages'].index(target)]:
        append_message(owner, new_id, m['role'], m['content'], m['context'], [a['id'] for a in m['attachments']])
    return new_id


def export(owner):
    return {'format': 'atlas-personal', 'version': 1, 'account': account(owner),
            'memories': memories(owner), 'conversations': [conversation(owner, c['id']) for c in conversations(owner)],
            'attachments': export_attachments(owner)}


def export_attachments(owner):
    with connect() as c:
        return [dict(r) for r in c.execute('SELECT * FROM attachments WHERE owner=?', (owner,))]


def prune_attachments(owner):
    with connect() as c:
        c.execute('''DELETE FROM attachments WHERE owner=? AND created<? AND NOT EXISTS
            (SELECT 1 FROM message_attachments ma WHERE ma.attachment=attachments.id AND ma.owner=?)''',
            (owner,time.time()-86400,owner))
