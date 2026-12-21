"""
Anki Voice Coach: an MCP server that lets Claude use your Anki due/new cards
inside a normal spoken conversation, and grade them (Again/Hard/Good/Easy)
based on how well you actually recalled them.

It keeps its own copy of your collection and syncs it with AnkiWeb, the same
way AnkiDroid does, so reviews done in conversation show up on your phone after
AnkiDroid syncs.

Environment variables:
  ANKIWEB_USER, ANKIWEB_PASS  AnkiWeb login (password only needed until the
                              first successful login; a session key is stored)
  MCP_SECRET                  Random string that becomes part of the URL.
                              Anyone with the URL can grade your cards, so
                              keep it long and private.
  DATA_DIR                    Where the collection copy lives (default ./data)
  PORT                        HTTP port (default 8765)
  ANKI_SYNC_ENDPOINT          Optional: self-hosted sync server URL instead of
                              AnkiWeb (used by the tests)
  IDLE_SYNC_MINUTES           Auto-sync this long after the last grade, in
                              case the conversation ends without "finish"
                              (default 5)
"""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from anki.collection import Collection
from anki.scheduler.v3 import CardAnswer
from anki.sync import SyncAuth, SyncOutput

DATA_DIR = Path(os.environ.get("DATA_DIR", "./data")).resolve()
COL_PATH = DATA_DIR / "collection.anki2"
AUTH_PATH = DATA_DIR / "sync_auth.json"
IDLE_SYNC_SECONDS = float(os.environ.get("IDLE_SYNC_MINUTES", "5")) * 60

RATINGS = {
    "again": CardAnswer.AGAIN,
    "hard": CardAnswer.HARD,
    "good": CardAnswer.GOOD,
    "easy": CardAnswer.EASY,
}
QUEUE_NAMES = {0: "new", 1: "learning", 2: "review", 3: "relearning"}


# --------------------------------------------------------------------------
# Text helpers: turn card HTML into something Claude can say out loud
# --------------------------------------------------------------------------

_STYLE_RE = re.compile(r"<(style|script)[^>]*>.*?</\1>", re.S | re.I)
_BR_RE = re.compile(r"<br\s*/?>|</div>|</p>|</li>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_SOUND_RE = re.compile(r"\[sound:[^\]]+\]|\[anki:[^\]]+\].*?\[/anki:[^\]]+\]", re.S)
_FURIGANA_RE = re.compile(r" ?([^ >\[]+?)\[([^\]]+)\]")  # 漢字[かんじ] -> 漢字(かんじ)


def clean(text: str) -> str:
    text = _STYLE_RE.sub("", text)
    text = _SOUND_RE.sub("", text)
    text = _BR_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = _FURIGANA_RE.sub(r"\1(\2)", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


# --------------------------------------------------------------------------
# Collection + sync wrapper (all access goes through one lock: the Anki
# collection is not thread-safe)
# --------------------------------------------------------------------------


@dataclass
class Session:
    deck: str | None = None
    served: dict[int, float] = field(default_factory=dict)  # card id -> time shown
    graded: list[dict] = field(default_factory=list)
    last_activity: float = 0.0
    dirty: bool = False  # graded since last sync


class Anki:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.col: Collection | None = None
        self.session = Session()
        self.last_sync_msg = "not synced yet"

    # ---- collection lifecycle ----
    def open(self) -> Collection:
        if self.col is None:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            self.col = Collection(str(COL_PATH))
        return self.col

    # ---- AnkiWeb auth ----
    def _auth(self) -> SyncAuth:
        endpoint = os.environ.get("ANKI_SYNC_ENDPOINT") or None
        if AUTH_PATH.exists():
            saved = json.loads(AUTH_PATH.read_text())
            return SyncAuth(hkey=saved["hkey"], endpoint=saved.get("endpoint") or endpoint)
        user = os.environ.get("ANKIWEB_USER")
        pw = os.environ.get("ANKIWEB_PASS")
        if not (user and pw):
            raise RuntimeError(
                "Not logged in to AnkiWeb: set ANKIWEB_USER and ANKIWEB_PASS and restart."
            )
        auth = self.open().sync_login(username=user, password=pw, endpoint=endpoint)
        self._save_auth(auth)
        return auth

    def _save_auth(self, auth: SyncAuth) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        AUTH_PATH.write_text(json.dumps({"hkey": auth.hkey, "endpoint": auth.endpoint or ""}))
        try:
            AUTH_PATH.chmod(0o600)
        except OSError:
            pass

    # ---- sync ----
    def sync(self) -> str:
        """Two-way sync with AnkiWeb. Never overwrites AnkiWeb with a full upload."""
        with self.lock:
            col = self.open()
            auth = self._auth()
            out: SyncOutput = col.sync_collection(auth=auth, sync_media=False)
            if out.new_endpoint:
                auth = SyncAuth(hkey=auth.hkey, endpoint=out.new_endpoint)
                self._save_auth(auth)
            req = out.required
            if req in (SyncOutput.NO_CHANGES, SyncOutput.NORMAL_SYNC):
                msg = "synced"
            elif req in (SyncOutput.FULL_DOWNLOAD, SyncOutput.FULL_SYNC):
                # Our copy is only a mirror: AnkiWeb (i.e. your phone) is the
                # source of truth, so always download.
                lost = self.session.dirty and req == SyncOutput.FULL_SYNC
                col.close_for_full_sync()
                col.full_upload_or_download(
                    auth=auth, server_usn=out.server_media_usn, upload=False
                )
                col.reopen(after_full_sync=True)
                msg = "downloaded full collection from AnkiWeb"
                if lost:
                    msg += (
                        " (AnkiWeb required a full sync, so grades made here since the"
                        " last sync were discarded)"
                    )
            else:  # FULL_UPLOAD: AnkiWeb is empty / wants ours. Refuse.
                msg = (
                    "AnkiWeb asked for a full UPLOAD from this server. Refusing, to protect"
                    " your phone's data. Sync AnkiDroid first, then try again."
                )
            if out.server_message:
                msg += f". AnkiWeb says: {out.server_message}"
            self.session.dirty = False
            self.last_sync_msg = f"{msg} at {time.strftime('%H:%M:%S')}"
            return msg

    # ---- card description ----
    def describe(self, cid: int) -> dict:
        col = self.open()
        card = col.get_card(cid)
        note = card.note()
        question = clean(card.question())
        answer_html = card.answer()
        # Drop the repeated front side ({{FrontSide}}<hr id=answer>) if present
        parts = re.split(r"<hr[^>]*id=['\"]?answer['\"]?[^>]*>", answer_html, maxsplit=1)
        answer = clean(parts[-1])
        return {
            "card_id": card.id,
            "kind": QUEUE_NAMES.get(card.queue, "other"),
            "deck": col.decks.name(card.did),
            "prompt": question,
            "answer": answer,
            "fields": {k: clean(v) for k, v in note.items() if clean(v)},
            "tags": note.tags,
            "reviews_so_far": card.reps,
            "lapses": card.lapses,
        }

    # ---- queue ----
    def queue(self, deck: str | None, limit: int) -> dict:
        with self.lock:
            col = self.open()
            if deck:
                did = col.decks.id_for_name(deck)
                if not did:
                    names = [d.name for d in col.decks.all_names_and_ids()]
                    raise ValueError(f"No deck named {deck!r}. Decks: {names}")
                col.decks.select(did)
            q = col.sched.get_queued_cards(fetch_limit=limit)
            cards = []
            now = time.time()
            for qc in q.cards:
                info = self.describe(qc.card.id)
                if any(g["card_id"] == qc.card.id for g in self.session.graded):
                    info["seen_this_session"] = True  # relearning: space it out
                cards.append(info)
                self.session.served.setdefault(qc.card.id, now)
            return {
                "deck": col.decks.name(col.decks.get_current_id()),
                "remaining_today": {
                    "new": q.new_count,
                    "learning": q.learning_count,
                    "review": q.review_count,
                },
                "cards": cards,
            }

    # ---- grading ----
    def grade(self, cid: int, rating: str) -> dict:
        with self.lock:
            col = self.open()
            card = col.get_card(cid)
            states = col._backend.get_scheduling_states(cid)
            labels = col.sched.describe_next_states(states)  # again/hard/good/easy intervals
            new_state = getattr(states, rating)
            shown = self.session.served.get(cid, time.time() - 20)
            taken_ms = int(min(max(time.time() - shown, 1), 60) * 1000)
            col.sched.answer_card(
                CardAnswer(
                    card_id=cid,
                    current_state=states.current,
                    new_state=new_state,
                    rating=RATINGS[rating],
                    answered_at_millis=int(time.time() * 1000),
                    milliseconds_taken=taken_ms,
                )
            )
            idx = list(RATINGS).index(rating)
            front = clean(card.question())[:60]
            self.session.graded.append({"card_id": cid, "front": front, "rating": rating})
            self.session.dirty = True
            self.session.last_activity = time.time()
            due_in = re.sub(r"[\u2066-\u2069]", "", labels[idx])
            return {"card_id": cid, "front": front, "rating": rating, "next_due_in": due_in}


anki = Anki()


# --------------------------------------------------------------------------
# MCP tools
# --------------------------------------------------------------------------

from mcp.server.mcpserver import MCPServer  # noqa: E402

INSTRUCTIONS = """\
You are a conversation partner who also runs the user's Anki reviews.
Call start_practice at the start of a study conversation. Weave the returned cards
into natural conversation (questions, scenarios, asking the user to use or read a
word) rather than quizzing like a flashcard app. Don't reveal the answer before the
user has had a fair try. As soon as you can judge a card, call grade_card:
  again = couldn't recall it or got it wrong, even after a hint
  hard  = got there, but only with a hint, a long pause, or a partly wrong answer
  good  = recalled correctly with normal effort
  easy  = instant and effortless, used naturally without prompting
Grade each card once. Briefly tell the user what you marked so they can object, and
use undo_last_grade if they do. When cards run low, call more_cards. Call
finish_practice when the user wraps up, so the grades sync to AnkiWeb.
"""

mcp = MCPServer(name="Anki Voice Coach", instructions=INSTRUCTIONS)


def _sync_safely() -> str:
    try:
        return anki.sync()
    except Exception as e:  # keep working offline; report why
        anki.last_sync_msg = f"sync failed at {time.strftime('%H:%M:%S')}: {e}"
        return f"sync failed: {e}"


@mcp.tool()
async def list_decks() -> list[dict]:
    """List decks with how many new/learning/review cards are due today."""

    def run():
        with anki.lock:
            col = anki.open()
            out = []
            for d in col.sched.deck_due_tree().children:
                stack = [d]
                while stack:
                    n = stack.pop()
                    out.append(
                        {
                            "deck": col.decks.name(n.deck_id),
                            "new": n.new_count,
                            "learning": n.learn_count,
                            "review": n.review_count,
                        }
                    )
                    stack.extend(n.children)
            return out

    return await asyncio.to_thread(run)


@mcp.tool()
async def start_practice(deck: str | None = None, cards: int = 10) -> dict:
    """Sync with AnkiWeb, then return the next due and new cards to use in conversation.

    deck: full deck name such as "Japanese::Kanji" (omit to use the last-used deck).
    cards: how many cards to fetch now (more can be fetched later with more_cards).
    Each card has a prompt (front), answer (back) and the note's raw fields.
    """

    def run():
        anki.session = Session(deck=deck, last_activity=time.time())
        sync_msg = _sync_safely()
        result = anki.queue(deck, max(1, min(cards, 50)))
        result["sync"] = sync_msg
        return result

    return await asyncio.to_thread(run)


@mcp.tool()
async def more_cards(cards: int = 10) -> dict:
    """Fetch the next cards still due, skipping ones already handed out and not yet graded.

    Learning cards that were just failed come back here when they are due again."""

    def run():
        graded = {g["card_id"] for g in anki.session.graded}
        pending = set(anki.session.served) - graded
        res = anki.queue(anki.session.deck, max(1, min(cards, 50)) + len(pending))
        res["cards"] = [c for c in res["cards"] if c["card_id"] not in pending][:cards]
        return res

    return await asyncio.to_thread(run)


@mcp.tool()
async def grade_card(
    card_id: int, rating: Literal["again", "hard", "good", "easy"]
) -> dict:
    """Record how well the user recalled a card in conversation (FSRS/SM-2 rating).

    again: forgot / wrong. hard: recalled with a hint or real struggle.
    good: recalled correctly. easy: instant and effortless."""
    return await asyncio.to_thread(anki.grade, card_id, rating)


@mcp.tool()
async def undo_last_grade() -> dict:
    """Undo the most recent grade (e.g. if the user says that was wrong)."""

    def run():
        with anki.lock:
            col = anki.open()
            if not anki.session.graded:
                return {"undone": None, "note": "nothing graded this session"}
            col.undo()
            g = anki.session.graded.pop()
            anki.session.dirty = True
            return {"undone": g}

    return await asyncio.to_thread(run)


@mcp.tool()
async def search_cards(query: str, limit: int = 5) -> list[dict]:
    """Find cards with Anki search syntax, e.g. "食べる", "deck:Japanese tag:N5", "Kanji:食".

    Useful when the user brings up a word and you want to know if it is in their deck."""

    def run():
        with anki.lock:
            col = anki.open()
            ids = col.find_cards(query)[: max(1, min(limit, 20))]
            return [anki.describe(cid) for cid in ids]

    return await asyncio.to_thread(run)


@mcp.tool()
async def finish_practice() -> dict:
    """Sync grades to AnkiWeb and return a summary of the session."""

    def run():
        msg = _sync_safely()
        counts: dict[str, int] = {}
        for g in anki.session.graded:
            counts[g["rating"]] = counts.get(g["rating"], 0) + 1
        return {"sync": msg, "graded": anki.session.graded, "counts": counts}

    return await asyncio.to_thread(run)


# --------------------------------------------------------------------------
# Background: sync after a quiet period, in case the call just ends
# --------------------------------------------------------------------------


def _idle_sync_loop() -> None:
    while True:
        time.sleep(30)
        s = anki.session
        if s.dirty and time.time() - s.last_activity > IDLE_SYNC_SECONDS:
            print("idle sync:", _sync_safely(), flush=True)


def main() -> None:
    import uvicorn
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    secret = os.environ.get("MCP_SECRET", "")
    if len(secret) < 16:
        raise SystemExit("Set MCP_SECRET to a random string of at least 16 characters.")

    # Log in and sync once at startup so problems show up immediately.
    print("startup sync:", _sync_safely(), flush=True)
    threading.Thread(target=_idle_sync_loop, daemon=True).start()

    app = mcp.streamable_http_app(
        streamable_http_path=f"/{secret}/mcp",
        stateless_http=True,
        # The public hostname comes from a tunnel / host, so skip Host checks;
        # the secret path is what protects the endpoint.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        host="0.0.0.0",
    )
    app.router.routes.append(
        Route("/health", lambda req: PlainTextResponse(f"ok; {anki.last_sync_msg}"))
    )
    uvicorn.run(app, host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8765")))


if __name__ == "__main__":
    main()
