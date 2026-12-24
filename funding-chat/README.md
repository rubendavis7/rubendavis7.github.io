# Funding chat

A ChatGPT-style page that answers business funding questions. Visitors keep their chat history. You can read every conversation at `/admin`.

## Start it (Windows)

1. Put your `facts.md` in this folder (copy `facts.example.md` if you don't have one).
2. Double-click `start.bat`. The first run installs what it needs, then the page opens at http://localhost:8000.
3. Your admin page is http://localhost:8000/admin. User name `ruben`; the password is in `.env`.

On Mac or Linux: `python3.12 -m venv .venv`, `.venv/bin/pip install -r requirements.txt`, `.venv/bin/python app.py`.

## Choose what answers

Set in `.env`, then restart.

| Setting | What answers | Cost |
|---|---|---|
| no key | Quick answers matched by keyword from `facts.md`. Not AI. | Free |
| `ANTHROPIC_API_KEY=...` | Claude. Get a key at https://platform.claude.com | Pay per use |
| `AI_MODE=ollama` | A model on your own computer, through https://ollama.com | Free |

`AI_MODE=claude` with no key uses an `ant auth login` sign-in (ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart). That sign-in can expire, so use a key for a chat that stays on.

If the AI is down or the daily limit is reached, the chat falls back to the quick answers.

## Put it online

- `go-public.bat` gives you a temporary public link through Cloudflare. The link changes each time, and it works only while this computer is on.
- For a permanent address that is always on, host the `Dockerfile` on a small server with HTTPS in front and a `/data` volume holding `facts.md`. If a Cloudflare proxy is in front, and the server can only be reached through it, set `TRUST_PROXY=1` so limits count each visitor separately.

## Voice

The microphone button starts a spoken conversation: tap, talk, and the answer is read aloud, then it listens again. Tap the glass orb to send early or to interrupt. Every answer also has a Listen button.

Voice uses the visitor's own browser, so it costs nothing extra. It works in current Chrome, Edge and Safari; other browsers don't show the microphone. Browsers only allow the microphone on https addresses and on localhost. The browser's maker (Google, Microsoft or Apple) may process the audio to turn it into text. This app never receives or saves the recording.

## What is saved

Chats are in `data/chats.db`. Social Security, card, EIN, routing and account numbers are removed before anything is saved or sent to the AI. This works by pattern, so an unusual format can get through. When a visitor removes a chat it leaves their list only; you keep the copy until you delete it in `/admin`. Chat history belongs to one browser: there are no visitor accounts, so it doesn't follow people to another device.

`.env`, `facts.md` and `data/` are never committed. Back up `data/`.

## Tests

`python -m unittest discover tests`
