# english-gate

A Claude Code plugin that makes you practice English: while it's on, Claude only carries out your request once your message, typed or spoken through [voicemode](https://github.com/mbailey/voicemode), sounds like something a native speaker would say.

## Install

```
/plugin marketplace add pedro-h-magalhaes/english-gate
/plugin install english-gate@english-gate
```

## Use

| Command | What it does |
| --- | --- |
| `/en` | Turns the gate on, right away, in the current session |
| `/pt` | Turns the gate off |
| `skip: <message>` | Lets one chat message through without being judged |

The gate stays on or off across sessions until you switch it.

## How it judges

- A message fails when a native speaker would phrase it differently: Portuguese calques, wrong collocations, unnatural word choice, register too formal for chat.
- Typos, capitalization, punctuation, contractions and speech-to-text errors never count.
- One-word messages, pasted text and slash commands are not judged.

## When you fail

In chat, Claude shows the 1 to 3 snippets that hurt naturalness the most, and waits for you to write them correctly:

```
⚠️ Unnatural phrasing

❌ I have doubt about this
✅ I'm not sure about this

Calque of "tenho dúvida".

Write the correct phrases so we can get to your request.
```

By voice, Claude corrects one short snippet and waits for you to say it:

```
You said: I have doubt about this. Better would be: I'm not sure about this.
Repeat after me: I'm not sure about this.
```

If Claude can't tell what you meant, it doesn't guess. It asks about the unclear part only, and you can answer in Portuguese:

```
❓ Unclear

❌ [the unclear snippet]

What did you mean by this? You can write it in Portuguese.
```

Then it shows the native version of that part, plus any other corrections, and waits for you to rewrite it.

Portuguese messages get only the English version back. There is no `skip:` by voice.

Once you repeat the snippets naturally, Claude carries out your original request. If you `skip:` 3 times in a row, or 5 times in a session, Claude suggests turning the gate off.

## How it works

Hooks, not an output style, so switching takes effect immediately:

- `UserPromptSubmit` answers `/en` and `/pt`, handles `skip:`, and injects [the rules](rules/gate.md) into each chat message while the gate is on. The rules say they apply to that message only.
- `PreToolUse` and `PostToolUse` on voicemode's `converse` tool inject the same rules for your spoken words, which never pass through `UserPromptSubmit`. The `PreToolUse` copy covers replies that arrive later, when `converse` runs in the background.
- After `/pt`, the next message in a gated session carries a one-time notice that the gate is off.
- While the gate is off, a `Stop` hook blocks any reply that still uses the correction format, so Claude can't stay stuck in the gate.

State lives in the plugin's data folder (`$CLAUDE_PLUGIN_DATA/state.json`).

## Tests

```
python3 -m unittest discover -s tests
```
