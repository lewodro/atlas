from __future__ import annotations
import os
from types import SimpleNamespace
from unittest.mock import patch

from tests.test_personal_store import PersonalStore
import personal_retrieval as retrieval
import personal_store as store


class Retrieval(PersonalStore):
    def test_semantic_retrieval_is_owner_scoped_and_keyword_falls_back(self):
        first,_=store.save_memory(self.a,'I am learning geometry')
        store.save_memory(self.b,'I am learning geometry in secret')
        with patch.dict(os.environ,{'ATLAS_PERSONAL_EMBED_MODEL':'local-embedding'}), \
             patch.object(retrieval.models,'load',return_value={'base_url':'http://127.0.0.1:1/v1','api_key':'local'}), \
             patch.object(retrieval,'_vectors',return_value=[[1,0],[1,0]]) as embed:
            found=retrieval.retrieve(self.a,'shapes')
            self.assertEqual(found[0]['id'],first['id'])
            self.assertNotIn('secret',str(embed.call_args))
            with store.connect() as c:
                self.assertEqual(c.execute('SELECT COUNT(*) FROM personal_vectors WHERE owner=?',(self.a,)).fetchone()[0],1)
            store.forget_memory(self.a,first['id'])
            with store.connect() as c:
                self.assertEqual(c.execute('SELECT COUNT(*) FROM personal_vectors').fetchone()[0],0)
        store.save_memory(self.a,'I prefer geometry')
        with patch.dict(os.environ,{'ATLAS_PERSONAL_EMBED_MODEL':'local-embedding'}), \
             patch.object(retrieval.models,'load',return_value={'base_url':'http://127.0.0.1:1/v1','api_key':'local'}), \
             patch.object(retrieval,'_vectors',side_effect=TimeoutError):
            self.assertEqual(len(retrieval.retrieve(self.a,'geometry')),1)

    def test_embedding_never_sends_memories_to_an_unannounced_host(self):
        store.save_memory(self.a,'Private fact')
        with patch.dict(os.environ,{'ATLAS_PERSONAL_EMBED_MODEL':'embedding'}), \
             patch.object(retrieval.models,'load',return_value={'base_url':'https://remote.example/v1','api_key':'secret'}), \
             patch.object(retrieval,'_vectors') as embed:
            retrieval.retrieve(self.a,'Private')
            embed.assert_not_called()

    def test_branch_preserves_original_and_searches_message_bodies(self):
        cid=store.create_conversation(self.a)
        store.append_message(self.a,cid,'user','first question')
        store.append_message(self.a,cid,'assistant','Unique answer about topology')
        mid=store.append_message(self.a,cid,'user','second question')
        branch=store.branch(self.a,cid,mid)
        self.assertEqual(len(store.conversation(self.a,branch)['messages']),2)
        self.assertEqual(len(store.conversation(self.a,cid)['messages']),3)
        self.assertEqual(len(store.search_conversations(self.a,'topology')),2)
        self.assertEqual(store.search_conversations(self.b,'topology'),[])

    def test_attachment_roundtrip_and_deletion(self):
        with store.connect() as c:
            c.execute('INSERT INTO attachments VALUES (?,?,?,?,?,?)',('file',self.a,'file.txt','text/plain','original content',0))
        cid=store.create_conversation(self.a)
        store.append_message(self.a,cid,'user','Read my file',attachments=['file'])
        message=store.conversation(self.a,cid)['messages'][0]
        self.assertEqual(message['attachments'][0]['name'],'file.txt')
        self.assertEqual(store.export(self.a)['attachments'][0]['content'],'original content')
        self.assertEqual(store.export(self.b)['attachments'],[])
        with self.assertRaises(LookupError):
            store.append_message(self.b,store.create_conversation(self.b),'user','stolen',attachments=['file'])
        store.delete_account(self.a)
        with store.connect() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM message_attachments').fetchone()[0],0)

if __name__=='__main__':
    import unittest
    unittest.main()
