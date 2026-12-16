"""Optional local semantic retrieval with a deterministic structured fallback.

Only the server's configured local inference runtime can receive embedding input.
The operator must opt in by setting ATLAS_PERSONAL_EMBED_MODEL. Vectors are
owner-scoped and cascade with memory deletion; a failed runtime is never required
for keyword retrieval to work.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import urllib.request
from urllib.parse import urlparse

import models
import personal_store as store


def _vectors(texts, current, model):
    request = urllib.request.Request(current['base_url'].rstrip('/')+'/embeddings',
        data=json.dumps({'model':model,'input':texts}).encode(),
        headers={'Content-Type':'application/json','Authorization':'Bearer '+current['api_key']})
    with urllib.request.urlopen(request,timeout=3) as response:
        raw=response.read(4_000_001)
        if len(raw)>4_000_000:
            raise ValueError('Embedding response too large')
        rows=json.loads(raw)['data']
    rows=sorted(rows,key=lambda r:r['index'])
    vectors=[r['embedding'] for r in rows]
    if len(vectors)!=len(texts) or any(not isinstance(v,list) or not 1<=len(v)<=8192 or
        any(not isinstance(n,(float,int)) or not math.isfinite(n) for n in v) for v in vectors):
        raise ValueError('Invalid embedding response')
    return vectors


def scores(owner, query):
    model=os.getenv('ATLAS_PERSONAL_EMBED_MODEL','').strip()
    if not model:
        return {}
    current=models.load()
    if urlparse(current['base_url']).hostname not in {'localhost','127.0.0.1','::1'}:
        return {}
    memories=[m for m in store.memories(owner) if m['active'] and m['confirmed'] and not m['conflict']][:256]
    if not memories:
        return {}
    try:
        pending=[]; vectors={}
        # Include endpoint, model and content in the cache fingerprint.
        for memory in memories:
            fingerprint=hashlib.sha256((current['base_url']+model+memory['content']).encode()).hexdigest()
            with store.connect() as c:
                row=c.execute('SELECT vector FROM personal_vectors WHERE owner=? AND memory=? AND fingerprint=?',
                              (owner,memory['id'],fingerprint)).fetchone()
            if row:
                vectors[memory['id']]=json.loads(row['vector'])
            else:
                pending.append((memory,fingerprint))
        # Bound work so a large vault never blocks a conversation on embedding.
        pending=pending[:32]
        embedded=_vectors([query[:8000]]+[m['content'] for m,_ in pending],current,model)
        query_vector=embedded[0]
        for (memory,fingerprint),vector in zip(pending,embedded[1:]):
            vectors[memory['id']]=vector
            with store.connect() as c:
                c.execute('INSERT OR REPLACE INTO personal_vectors VALUES (?,?,?,?)',
                          (owner,memory['id'],fingerprint,json.dumps(vector)))
        result={}
        qnorm=math.sqrt(sum(x*x for x in query_vector))
        for mid,vector in vectors.items():
            if len(vector)!=len(query_vector):
                continue
            denominator=qnorm*math.sqrt(sum(x*x for x in vector))
            if denominator:
                result[mid]=sum(a*b for a,b in zip(query_vector,vector))/denominator
        return result
    except Exception:
        return {}


def retrieve(owner,query,budget=4800):
    if not store.account(owner)['memory_enabled']:
        return []
    return store.retrieve(owner,query,budget,semantic_scores=scores(owner,query))
