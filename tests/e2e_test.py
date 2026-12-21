"""End-to-end test using Anki's bundled sync server in place of AnkiWeb.

1. A "phone" collection with a Japanese deck is uploaded to the sync server.
2. server.py starts, logs in, downloads it.
3. An MCP client (standing in for Claude) starts practice, grades cards, finishes.
4. The phone collection syncs and must see the new review log entries.

Run:  python tests/e2e_test.py   (needs: anki, mcp, uvicorn)
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from anki.collection import Collection
from anki.sync import SyncOutput

ROOT = Path(__file__).resolve().parents[1]
work = Path(tempfile.mkdtemp(prefix="avc-test-"))


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_http(url: str, timeout=30):
    import urllib.request

    end = time.time() + timeout
    while time.time() < end:
        try:
            return urllib.request.urlopen(url, timeout=2).read().decode()
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"{url} never came up")


# ---- 1. fake AnkiWeb ----
sync_port = free_port()
endpoint = f"http://127.0.0.1:{sync_port}/"
syncsrv = subprocess.Popen(
    [sys.executable, "-m", "anki.syncserver"],
    env={**os.environ, "SYNC_USER1": "me:pw", "SYNC_BASE": str(work / "syncbase"),
         "SYNC_HOST": "127.0.0.1", "SYNC_PORT": str(sync_port)},
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
procs = [syncsrv]
try:
    time.sleep(2)

    # ---- phone collection ----
    phone = Collection(str(work / "phone.anki2"))
    did = phone.decks.id("Japanese::Kanji")
    basic = phone.models.by_name("Basic")
    words = [("食べる", "to eat (たべる)"), ("飲む", "to drink (のむ)"), ("見る", "to see (みる)"),
             ("行く", "to go (いく)"), ("学校", "school (がっこう)"), ("電車", "train (でんしゃ)")]
    for front, back in words:
        n = phone.new_note(basic)
        n["Front"], n["Back"] = front, back
        phone.add_note(n, did)
    # make two cards "review" cards that are due today
    cids = phone.find_cards("deck:Japanese::Kanji")
    phone.sched.set_due_date(cids[:2], "0")
    phone.decks.select(did)
    auth = phone.sync_login("me", "pw", endpoint)
    out = phone.sync_collection(auth, False)
    assert out.required in (SyncOutput.FULL_UPLOAD, SyncOutput.FULL_SYNC), out
    phone.close_for_full_sync()
    phone.full_upload_or_download(auth=auth, server_usn=None, upload=True)
    phone.reopen(after_full_sync=True)
    print("phone uploaded", len(cids), "cards")

    # ---- 2. our server ----
    port = free_port()
    secret = "test-secret-0123456789"
    srv = subprocess.Popen(
        [sys.executable, str(ROOT / "server.py")],
        env={**os.environ, "ANKIWEB_USER": "me", "ANKIWEB_PASS": "pw",
             "ANKI_SYNC_ENDPOINT": endpoint, "DATA_DIR": str(work / "server-data"),
             "MCP_SECRET": secret, "PORT": str(port)},
        stdout=open(work / "server.log", "w"), stderr=subprocess.STDOUT,
    )
    procs.append(srv)
    print("health:", wait_http(f"http://127.0.0.1:{port}/health"))

    # ---- 3. act as Claude ----
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    def payload(res):
        if res.is_error:
            raise RuntimeError(res.content)
        if res.structured_content is not None:
            sc = res.structured_content
            return sc.get("result", sc) if isinstance(sc, dict) else sc
        return json.loads(res.content[0].text)

    async def claude():
        url = f"http://127.0.0.1:{port}/{secret}/mcp"
        async with streamable_http_client(url) as (r, w, *_):
            async with ClientSession(r, w) as s:
                init = await s.initialize()
                print("instructions present:", bool(init.instructions))
                tools = [t.name for t in (await s.list_tools()).tools]
                print("tools:", tools)
                print("decks:", payload(await s.call_tool("list_decks", {})))
                start = payload(await s.call_tool("start_practice",
                                                  {"deck": "Japanese::Kanji", "cards": 4}))
                print("sync:", start["sync"], "| remaining:", start["remaining_today"])
                for c in start["cards"]:
                    print(f"  {c['kind']:8} {c['prompt']} -> {c['answer']}")
                ratings = ["good", "again", "hard", "easy"]
                for c, r in zip(start["cards"], ratings):
                    print("  graded:", payload(await s.call_tool(
                        "grade_card", {"card_id": c["card_id"], "rating": r})))
                print("undo:", payload(await s.call_tool("undo_last_grade", {})))
                more = payload(await s.call_tool("more_cards", {"cards": 5}))
                print("more:", [c["prompt"] for c in more["cards"]])
                print("search:", [c["prompt"] for c in payload(
                    await s.call_tool("search_cards", {"query": "電車"}))])
                fin = payload(await s.call_tool("finish_practice", {}))
                print("finish:", fin["sync"], fin["counts"])
                return fin

    fin = asyncio.run(claude())

    # ---- 4. phone syncs and sees the reviews ----
    before = phone.db.scalar("select count() from revlog")
    out = phone.sync_collection(auth, False)
    after = phone.db.scalar("select count() from revlog")
    print(f"phone revlog entries: {before} -> {after} (sync: {out.required})")
    assert after - before == len(fin["graded"]) == 3, (before, after, fin["graded"])
    print("\nE2E PASS")
finally:
    for p in procs:
        p.terminate()
