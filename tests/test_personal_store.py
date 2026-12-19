from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import personal_store as s


class PersonalStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(s, 'DB', Path(self.tmp.name) / 'personal.db')
        self.patch.start()
        s.migrate()
        self.a = s.register('Ada', 'ada', 'strong password 123')
        self.b = s.register('Lin', 'lin', 'another password 123')

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_clean_accounts_and_sessions(self):
        self.assertEqual(s.memories(self.a), [])
        self.assertEqual(s.conversations(self.b), [])
        token = s.new_session(self.a)
        self.assertEqual(s.authenticate(token), self.a)
        self.assertIsNone(s.authenticate('invented'))
        self.assertEqual(s.login('ADA', 'strong password 123'), self.a)
        with self.assertRaises(ValueError):
            s.login('ada', 'wrong password')
        s.revoke(token)
        self.assertIsNone(s.authenticate(token))

    def test_memory_isolation_and_dedupe(self):
        m, status = s.save_memory(self.a, 'I am studying mathematics', 'semantic')
        self.assertEqual(status, 'saved')
        self.assertEqual(s.save_memory(self.a, m['content'])[1], 'known')
        self.assertEqual(s.retrieve(self.b, 'mathematics'), [])
        with self.assertRaises(LookupError):
            s.update_memory(self.b, m['id'], {'content':'stolen'})
        s.forget_memory(self.b, m['id'])
        self.assertEqual(len(s.memories(self.a)), 1)
        s.update_memory(self.a, m['id'], {'active':False})
        self.assertEqual(s.retrieve(self.a,'mathematics'), [])

    def test_contradictions_are_inactive_and_require_review(self):
        s.save_memory(self.a, 'My preferred language for programming is Python')
        m, state = s.save_memory(self.a, 'My preferred language for programming is Rust')
        self.assertEqual(state, 'review')
        self.assertFalse(m['active'])
        self.assertTrue(m['conflict'])
        self.assertNotIn(m['id'], [r['id'] for r in s.retrieve(self.a,'programming')])

    def test_context_deletion_scrubs_snapshots(self):
        m, _ = s.save_memory(self.a,'Learning topology')
        cid = s.create_conversation(self.a)
        s.append_message(self.a,cid,'assistant','Here is a lesson',[m])
        s.forget_memory(self.a,m['id'])
        self.assertEqual(s.conversation(self.a,cid)['messages'][0]['context'],[])
        self.assertEqual(s.retrieve(self.a,'topology'),[])

    def test_conversations_cannot_cross_accounts(self):
        cid = s.create_conversation(self.a)
        mid = s.append_message(self.a,cid,'user','Private project')
        for fn in (lambda:s.conversation(self.b,cid),
                   lambda:s.append_message(self.b,cid,'user','attack'),
                   lambda:s.truncate(self.b,cid,mid)):
            with self.assertRaises(LookupError):
                fn()
        s.delete_conversation(self.b,cid)
        self.assertEqual(len(s.conversation(self.a,cid)['messages']),1)

    def test_uncertain_sensitive_and_budget_rules(self):
        s.save_memory(self.a,'Possible preference for concise answers', 'behavioral', confirmed=False)
        self.assertEqual(s.retrieve(self.a,'answers'),[])
        with self.assertRaises(ValueError):
            s.save_memory(self.a,'password=please-do-not-save')
        s.save_memory(self.a,'I study topology')
        self.assertEqual(s.retrieve(self.a,'topology',budget=5),[])
        s.settings(self.a,False)
        self.assertEqual(s.retrieve(self.a,'topology'),[])

    def test_quota_is_atomic(self):
        successes = []
        def attempt():
            try:
                s.reserve_usage(self.a,2)
                successes.append(True)
            except ValueError:
                pass
        threads = [threading.Thread(target=attempt) for _ in range(8)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(len(successes),2)

    def test_memory_deduplication_is_atomic(self):
        results=[]
        def save():
            results.append(s.save_memory(self.a,'I learn best from worked examples')[1])
        threads=[threading.Thread(target=save) for _ in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(len(s.memories(self.a)),1)
        self.assertEqual(results.count('saved'),1)
        self.assertEqual(results.count('known'),7)

    def test_account_deletion_cascades_and_preserves_other_user(self):
        s.save_memory(self.a,'Private fact')
        s.save_memory(self.b,'Separate fact')
        s.append_message(self.a,s.create_conversation(self.a),'user','Hello')
        token = s.new_session(self.a)
        s.delete_account(self.a)
        self.assertIsNone(s.authenticate(token))
        self.assertEqual(s.memories(self.a),[])
        self.assertEqual(s.conversations(self.a),[])
        self.assertEqual(len(s.memories(self.b)),1)


if __name__ == '__main__':
    unittest.main()
