"""Real HTTP tests: cookies, ownership, CSRF, tool boundaries and provider failures."""
from __future__ import annotations
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import personal_api as api
import personal_store as store
import server


class PersonalHTTP(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = patch.object(store,'DB',Path(self.tmp.name)/'personal.db'); self.db.start(); store.migrate()
        api.RATE.clear(); api.RUNS.clear(); api.WORKSPACE_SESSIONS.clear()
        self.provider = patch.object(api.models,'load',return_value={'model':'test-model','base_url':'http://127.0.0.1:1/v1','api_key':'secret-not-for-client'}); self.provider.start()
        self.models = patch.object(api,'available_models',return_value=['test-model','other-model']); self.models.start()
        self.http = server.AtlasHTTPServer(('127.0.0.1',0),server.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever,daemon=True); self.thread.start()
        self.a = self.register('alice'); self.b = self.register('bobby')

    def tearDown(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join()
        self.models.stop(); self.provider.stop(); self.db.stop(); self.tmp.cleanup()

    def request(self,path,method='GET',data=None,cookie='',headers=None):
        conn = http.client.HTTPConnection(*self.http.server_address,timeout=5)
        hdr={'Cookie':cookie,'Content-Type':'application/json',**(headers or {})}
        conn.request(method,path,None if data is None else json.dumps(data),hdr)
        response=conn.getresponse(); raw=response.read().decode(); status=response.status; cookies=response.getheader('Set-Cookie'); conn.close()
        try: result=json.loads(raw)
        except ValueError: result=raw
        return status,result,cookies

    def register(self,name):
        status,_,cookie=self.request('/api/personal/register','POST',{'name':name,'login':name,'password':'secure password 123'})
        self.assertEqual(status,200)
        self.assertIn('HttpOnly',cookie); self.assertIn('SameSite=Strict',cookie)
        return cookie.split(';')[0]

    def test_unauthorized_and_legacy_boundary(self):
        self.assertEqual(self.request('/api/personal/me')[0],401)
        self.assertEqual(self.request('/api/profiles',cookie=self.a)[0],403)
        self.assertEqual(self.request('/api/terminals','POST',{},self.a)[0],403)
        self.assertEqual(self.request('/api/personal/workspace','POST',{'key':'wrong'},self.a)[0],403)
        _,me,_=self.request('/api/personal/me',cookie=self.a)
        self.assertNotIn('secret-not-for-client',json.dumps(me))
        self.assertFalse(me['workspace'])

    def test_host_origin_content_type_and_remote_headers(self):
        for headers in ({'Origin':'https://evil.test'},{'Host':'evil.test'},{'Content-Type':'text/plain'}):
            self.assertEqual(self.request('/api/personal/memories','POST',{'content':'x'},self.a,headers)[0],403)
        with patch.dict('os.environ',{'ATLAS_TRUST_PROXY':'1','ATLAS_PUBLIC_ORIGIN':'https://atlas.example'}):
            status,_,_=self.request('/api/personal/me',cookie=self.a,headers={'X-Forwarded-Proto':'https','Host':'atlas.example'})
            self.assertEqual(status,200)
            self.assertFalse(api.secure(SimpleNamespace(client_address=('203.0.113.5',1),headers={'X-Forwarded-Proto':'https'})))

    def test_two_user_ownership_through_http(self):
        _,created,_=self.request('/api/personal/memories','POST',{'content':'Alice learns topology','kind':'project','project':'Geometry'},self.a)
        mid=created['memory']['id']
        self.assertEqual(self.request('/api/personal/memories',cookie=self.b)[1]['memories'],[])
        self.assertEqual(self.request('/api/personal/memories/'+mid,'PATCH',{'content':'stolen'},self.b)[0],404)
        self.request('/api/personal/memories/'+mid,'DELETE',{},self.b)
        self.assertEqual(len(self.request('/api/personal/memories',cookie=self.a)[1]['memories']),1)
        _,created,_=self.request('/api/personal/conversations','POST',{},self.a)
        cid=created['id']
        self.assertEqual(self.request('/api/personal/conversations/'+cid,cookie=self.b)[0],404)
        self.assertEqual(self.request('/api/personal/chat','POST',{'conversation_id':cid,'message':'steal'},self.b)[0],404)
        self.assertEqual(self.request('/api/personal/export',cookie=self.b)[1]['memories'],[])

    def test_stream_context_matches_actual_request_and_survives_model_switch(self):
        self.request('/api/personal/memories','POST',{'content':'I study topology'},self.a)
        _,created,_=self.request('/api/personal/conversations','POST',{},self.a); cid=created['id']
        def upstream(messages,**options):
            options['emit']('A grounded answer.')
        with patch.object(api.llm,'stream_cancellable',side_effect=upstream) as infer:
            status,raw,_=self.request('/api/personal/chat','POST',{'conversation_id':cid,'message':'Help with topology','request_id':'one','model':'other-model'},self.a)
        self.assertEqual(status,200); self.assertIn('event: context',raw); self.assertIn('A grounded answer.',raw)
        self.assertEqual(infer.call_args.kwargs['model'],'other-model')
        self.assertNotIn('tools',infer.call_args.kwargs)
        self.assertIn('I study topology',json.dumps(infer.call_args.args[0]))
        messages=self.request('/api/personal/conversations/'+cid,cookie=self.a)[1]['messages']
        self.assertEqual(messages[-1]['context'][0]['content'],'I study topology')
        self.assertEqual(len(messages),2)

    def test_temporary_and_upstream_failure_do_not_leak_credentials(self):
        with patch.object(api.llm,'stream_cancellable',side_effect=lambda messages,**options:options['emit']('Temporary answer')) as infer:
            status,_,_=self.request('/api/personal/chat','POST',{'temporary':True,'message':'Temporary thought','history':[]},self.a)
        self.assertEqual(status,200)
        self.assertEqual(self.request('/api/personal/conversations',cookie=self.a)[1]['conversations'],[])
        self.assertNotIn('secret-not-for-client',json.dumps(infer.call_args.args[0]))
        with patch.object(api.llm,'stream_cancellable',side_effect=RuntimeError('sk-private-secret')):
            _,result,_=self.request('/api/personal/chat','POST',{'temporary':True,'message':'Hello'},self.a)
        self.assertNotIn('sk-private-secret',result); self.assertIn('event: error',result)

    def test_attachment_owner_and_validation(self):
        _,a,_=self.request('/api/personal/attachment','POST',{'name':'../notes.md','mime':'text/plain','content':'File knowledge'},self.a)
        self.assertEqual(a['name'],'notes.md')
        _,c,_=self.request('/api/personal/conversations','POST',{},self.b)
        status,_,_=self.request('/api/personal/chat','POST',{'conversation_id':c['id'],'message':'read','attachments':[a['id']]},self.b)
        self.assertEqual(status,404)
        self.assertEqual(self.request('/api/personal/attachment','POST',{'name':'x','mime':'text/html','content':'<script>x</script>'},self.a)[0],400)
        self.assertEqual(self.request('/api/personal/attachment','POST',{'name':'x','mime':'text/plain','content':'password=secret'},self.a)[0],400)

    def test_read_only_web_context_is_opt_in_untrusted_and_not_globally_cached(self):
        with patch('webtools.search',return_value=[{
            'url':'https://example.org/reference','title':'Reference','snippet':'A real returned snippet'}]) as search, \
             patch.object(api.llm,'stream_cancellable',side_effect=lambda messages,**options:options['emit']('Answer')) as infer:
            status,raw,_=self.request('/api/personal/chat','POST',{'temporary':True,'message':'Find a reference','web_search':True},self.a)
            self.assertEqual(status,200)
            self.assertIn('https://example.org/reference',raw)
            self.assertFalse(search.call_args.kwargs['cache'])
            messages=infer.call_args.args[0]
            self.assertNotIn('A real returned snippet',messages[0]['content'])
            self.assertIn('A real returned snippet',messages[1]['content'])

    def test_workspace_grant_is_local_owned_and_handoff_is_explicit(self):
        _,created,_=self.request('/api/personal/conversations','POST',{},self.a)
        cid=created['id']
        owner=store.authenticate(self.a.split('=',1)[1])
        store.append_message(owner,cid,'user','Bring my project context')
        self.assertEqual(self.request('/api/personal/handoff','POST',{'conversation_id':cid},self.a)[0],403)
        status,_,grant=self.request('/api/personal/workspace','POST',{'key':api.WORKSPACE_KEY},self.a)
        self.assertEqual(status,200)
        operator_cookie=self.a+'; '+grant.split(';')[0]
        self.assertEqual(self.request('/api/profiles',cookie=operator_cookie)[0],200)
        stolen=self.b+'; '+grant.split(';')[0]
        self.assertEqual(self.request('/api/profiles',cookie=stolen)[0],403)
        with patch.object(server.memory,'create_session',return_value='handoff-id'), \
             patch.object(server.memory,'update_session') as rename, \
             patch.object(server.memory,'log_turn') as log:
            status,result,_=self.request('/api/personal/handoff','POST',{'conversation_id':cid},operator_cookie)
            self.assertEqual(status,201)
            self.assertEqual(result['session_id'],'handoff-id')
            self.assertIn('Bring my project context',str(log.call_args))
        self.assertEqual(self.request('/protocol',cookie=self.b)[0],403)

    def test_logout_revokes_and_account_deletion_requires_password(self):
        self.assertEqual(self.request('/api/personal/account','DELETE',{'password':'wrong'},self.a)[0],400)
        self.assertEqual(self.request('/api/personal/account','DELETE',{'password':'secure password 123'},self.a)[0],200)
        self.assertEqual(self.request('/api/personal/me',cookie=self.a)[0],401)
        self.assertEqual(self.request('/api/personal/me',cookie=self.b)[0],200)
        self.request('/api/personal/logout','POST',{},self.b)
        self.assertEqual(self.request('/api/personal/me',cookie=self.b)[0],401)

if __name__=='__main__': unittest.main()
