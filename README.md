# Anki Voice Coach

Practice your Anki cards in spoken conversation with Claude. Claude pulls your **due reviews and new cards**, works them into normal conversation, and grades each one **Again / Hard / Good / Easy** based on how well you actually recalled it. Grades sync to AnkiWeb, so AnkiDroid's schedule (FSRS or SM‑2) stays correct.

```
Claude voice chat ──(custom connector)──► this server ──(AnkiWeb sync)──► AnkiWeb ◄──► AnkiDroid
```

AnkiDroid itself is untouched: nothing is decompiled or modified. The server keeps its own copy of your collection and syncs it through AnkiWeb, the same way a second device would.

## Safety on your phone

- Termux is a normal, sandboxed Android app, and `proot-distro` is not root. Nothing here can touch other apps or system files.
- The server only reads and writes its own collection copy in `~/anki-voice-coach/data`.
- It never does a full **upload** to AnkiWeb. If AnkiWeb ever asks for one, it refuses, so your phone's data can't be overwritten from here.
- The connector URL contains a long random secret. Anyone with the URL can see and grade your cards, so don't share it.
- Your AnkiWeb password is only needed for the first login. After that, a session key is stored and you can delete the password from `.env`.

## Setup (Termux)

**1. Install apps.** Install [Termux](https://github.com/termux/termux-app#installation) and [Termux:API](https://github.com/termux/termux-api#installation) from F‑Droid or their GitHub releases (the Play Store builds are outdated; both must come from the same source). In Android settings, set Termux's battery usage to **Unrestricted**.

**2. Get the project and install.** In Termux:
```bash
pkg install -y git
git clone https://github.com/Solaerum/Anki-AI ~/anki-voice-coach
bash ~/anki-voice-coach/termux/install.sh
```
This installs a Debian userland and Python, Anki's official library, and Cloudflare's tunnel tool. It takes several minutes and about 1 GB of storage.

**3. Configure.** `nano ~/anki-voice-coach/.env`: fill in `ANKIWEB_USER` and `ANKIWEB_PASS`.

**4. Sync AnkiDroid first**, so AnkiWeb has your latest reviews.

**5. Start it:**
```bash
bash ~/anki-voice-coach/termux/start.sh
```
On first start it downloads your collection from AnkiWeb. It then opens a free Cloudflare quick tunnel (no account), prints your **Connector URL**, copies it to the clipboard and shows a notification. Leave Termux running while you practice.

The quick tunnel's address is random and **changes each time you start**, so paste the new URL into the connector each time (step 6). Cloudflare offers quick tunnels for testing, with no uptime guarantee.

**6. Connect Claude.** In claude.ai, go to **Settings → Connectors → Add custom connector** and paste the Connector URL. On later starts, update that connector's URL with the newly copied one (or remove it and add it again). Then create a Project and paste in [CLAUDE_PROJECT_INSTRUCTIONS.md](CLAUDE_PROJECT_INSTRUCTIONS.md). Start your conversations, voice included, in that Project, with the connector turned on.

**7. After practicing,** sync AnkiDroid. The cards you got right in conversation won't be due anymore; the ones you missed will be.

## Daily routine

1. Sync AnkiDroid and do your normal kanji reviews if you like (writing and recognition).
2. `bash ~/anki-voice-coach/termux/start.sh`, then paste the copied URL into the Claude connector
3. Open the Claude Project, start voice, say "let's practice".
4. Say you're done when you finish, so Claude syncs. If the call just ends, the server syncs on its own after 5 quiet minutes.
5. Sync AnkiDroid.

**Avoid reviewing in AnkiDroid while a voice session is in progress.** The same card graded in both places before a sync keeps only the later grade. Normal before/after syncing is fine.

## Tools Claude gets

| Tool | What it does |
|---|---|
| `start_practice(deck, cards)` | Syncs, then returns the next due + new cards (front, back, fields) |
| `grade_card(card_id, rating)` | Again / Hard / Good / Easy, using Anki's real scheduler. Returns the next interval |
| `undo_last_grade()` | Takes back the last grade if you object |
| `more_cards(cards)` | Next batch, including failed cards coming back from relearning |
| `search_cards(query)` | Anki search, e.g. "is this word in my deck?" |
| `list_decks()` | Decks with today's counts |
| `finish_practice()` | Syncs to AnkiWeb + session summary |

Daily new-card and review limits come from your deck options, exactly as in AnkiDroid.

## Alternative: always-on host

If keeping Termux running is a hassle, the `Dockerfile` runs the same server on any host with a persistent volume at `/data` (Fly.io, Render, a home server). Set `ANKIWEB_USER`, `ANKIWEB_PASS` and `MCP_SECRET` as secrets, then use `https://<your-host>/<MCP_SECRET>/mcp` as the connector URL. No tunnel is needed there, and the URL stays the same.

## Testing

`python tests/e2e_test.py` runs Anki's bundled sync server in place of AnkiWeb. It uploads a sample "phone" Japanese deck, then drives this server through a real MCP client: start, grade with all four ratings, undo, more cards, search, finish. Finally it checks that the phone sees the reviews after syncing.
