"""Durable conversation state.

STATE_BACKEND=firestore (Cloud Run): each thread is a Firestore document `threads/{thread_id}` with a `turns`
subcollection (one document per turn: user message, answer, plan, routing, trace, citations, usage). It survives
Cloud Run instance recycling and scale-out, so turn N+1 on a new instance still sees turn N.
STATE_BACKEND=memory (local dev / tests): same interface, in-process only - never claimed as durable.
"""
from __future__ import annotations

import os
import time
import uuid


class MemoryStore:
    backend = "memory"

    def __init__(self):
        self.threads: dict[str, list[dict]] = {}

    def new_thread(self) -> str:
        return uuid.uuid4().hex[:16]

    def history(self, thread_id: str, n: int = 6) -> list[dict]:
        out = []
        for t in self.threads.get(thread_id, [])[-n:]:
            out += [{"role": "user", "content": t["query"]},
                    {"role": "assistant", "content": t["answer"], "citations": t.get("citations") or []}]   # follow-ups: "the second one"
        return out

    def save_turn(self, thread_id: str, turn: dict) -> None:
        self.threads.setdefault(thread_id, []).append({**turn, "ts": time.time()})

    def turns(self, thread_id: str) -> list[dict]:
        return self.threads.get(thread_id, [])


class FirestoreStore(MemoryStore):
    backend = "firestore"

    def __init__(self, project: str | None = None):
        from google.cloud import firestore
        self.db = firestore.Client(project=project or os.environ.get("FIRESTORE_PROJECT_ID") or None)
        self.col = os.environ.get("FIRESTORE_COLLECTION", "jarvis_threads")

    def history(self, thread_id: str, n: int = 6) -> list[dict]:
        q = (self.db.collection(self.col).document(thread_id).collection("turns")
             .order_by("ts", direction="DESCENDING").limit(n))
        out = []
        for d in reversed(list(q.stream())):
            t = d.to_dict()
            out += [{"role": "user", "content": t.get("query", "")},
                    {"role": "assistant", "content": t.get("answer", ""), "citations": t.get("citations") or []}]
        return out

    def save_turn(self, thread_id: str, turn: dict) -> None:
        ref = self.db.collection(self.col).document(thread_id)
        ref.set({"updated": time.time()}, merge=True)
        ref.collection("turns").add({**turn, "ts": time.time()})

    def turns(self, thread_id: str) -> list[dict]:
        q = self.db.collection(self.col).document(thread_id).collection("turns").order_by("ts")
        return [d.to_dict() for d in q.stream()]


def make_store():
    if os.environ.get("STATE_BACKEND", "memory") == "firestore":
        try:
            return FirestoreStore()
        except Exception as e:      # misconfigured Firestore must not take the app down; it is reported in /health
            s = MemoryStore()
            s.error = f"firestore unavailable: {type(e).__name__}"
            return s
    return MemoryStore()
