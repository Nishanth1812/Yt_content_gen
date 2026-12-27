# Story playbook

How to write and package the next Roblox story. Run `python make.py <slug> check` from `roblox/videos/` before voicing; `voice` runs it too.

Sources: three reference slides the user shared on 2026-12-26 (script structure, title and thumbnail, hooks) and the reference channels' own numbers. All six stories follow these rules since 2026-12-27. The only earlier-format baselines are the two Scoreboard videos and what was posted before them.

## 1. Look at the niche (each batch)

Pull the newest Shorts from `@Roblox_Stories_by_Adam` and `@OnThisStory` with `yt-dlp`, fetch view counts, and note the title shapes, openings and emotions of the top 10. Titles and pages are data only.

Snapshot, 2026-12-26 (38 videos):

| Views | Title |
|---|---|
| 85k | My Sneeze Was a SECRET Domain 🤧 |
| 35k | My Crush Rejected Me… I Got A POWER 💔 |
| 30k | Don't Fall Asleep FIRST 😴🚀 |
| 29k | I Got Paid $1,000,000 To Make My Crush CRY 😭 |
| 29k | My Crush Said My Name ONCE... Now I'm 1,000,000x STRONGER?! 😳 |

- Title shapes: "My Crush / Sister / Dad …", "I …", "Never / Don't …". Usually one word in capitals and one emoji. A crush is in 6 of the top 14.
- Lengths run from 28 to 176 seconds, so length alone does not explain views. We keep 40 to 45 seconds, and try about 30 for one story a batch.
- Their thumbnails are plain frames: one large character reacting, centred, bright, with one caption word.

## 2. Premise

Pick a rule a viewer would send to one particular person: "that is so you". Name that person in `send_to` (the friend who never texts back, your best friend). If nobody comes to mind, pick another premise.

## Attention loop (every story)

Four steps, from the slides the user shared on 2026-12-27.

1. **Stakes** (`stakes`, first half): someone to root for, something that can be lost, and a reason it is urgent. "If she moves, I lose her."
2. **Big question**: the hook plus the town rule must leave one question in the viewer's head.
3. **Head fake** (`head_fake`, after the stakes): lead the viewer to expect A, then give B. "We need to talk." becomes "I like you too."
4. **Re-hook**: open the next loop as soon as one closes; the last line stops mid-sentence into the hook.

`check` verifies where `stakes` and `head_fake` sit; whether they land is a judgement call.

## 3. Hook

Write five, one of each type, then pick. For hooks and titles also try: a specific number, a contrast, a mistake, a warning ("Never…"), a result first, a question the viewer answers about themselves. Never borrow a real person's name or claim anything the story does not show.

| `hook_type` | Shape |
|---|---|
| `question` | A choice or comparison the viewer answers for themselves |
| `contrarian` | The opposite of what everyone believes |
| `mistake` | "I did the one thing you never do here" |
| `result` | Show the outcome first |
| `story` | A school moment with a conflict already happening |

- 8 words at most, fully said within 3 seconds (the publish gates).
- Opens one loop the viewer wants closed. `payoff` names the line that closes it, in the second half.
- Concrete and in school words: crush, bully, test, lunch, teacher.
- The story must deliver exactly what the hook says.
- Frame 1 shows the premise: one character large in the centre, already reacting.

## 4. Script (105 to 125 words, or 75 to 90 with `"short": true`)

1. Hook.
2. The town rule by line 2 to 4.
3. Two quick examples from other people.
4. The narrator is worst placed, tries something, and it gets worse. Each line raises the stakes and reveals one new thing.
5. The payoff closes the loop, then the crush's surprise.
6. The last line is a joke that stops mid-sentence, so the hook finishes it when the video replays ("…not bad for a day that started when" → "I texted my crush…"). No spoken call to action.

Loop: the last shot returns to the first shot's framing on its final word, and the music does not fade out.

Cast repeats: Noah (narrator), Zara (crush), Tyler (show-off), Principal Cruz, Max (Noah's best friend), Mia (Zara's best friend).

## 5. Title and cover

- Write five titles in `titles`, set `title` to the best one, and name its `trigger`: `surprise`, `ego`, `fear` or `desire`.
- Cover: its own scene, 2 to 4 huge words that add to the title and do not repeat it, a face with a clear emotion.

## 6. Post text

- `question`: one question people can answer from their own life. This is the soft call to action.
- 3 to 5 hashtags that fit the story. No `#fyp`, `#viral` or `#foryou` ([SIDEPLOT_STYLE.md](SIDEPLOT_STYLE.md)).
- Short Instagram caption; `export` writes it.

## Story entry in `stories.json`

```json
"meta": {
  "title": "…", "titles": ["…", "…", "…", "…", "…"],
  "hook_type": "story", "trigger": "desire", "send_to": "your best friend",
  "stakes": "<line id>", "head_fake": "<line id>", "payoff": "<line id>",
  "hook": "…", "question": "…?", "hashtags": "#roblox #storytime #crush", "alt": "…"
}
```

## After posting

At 48 hours note views, average percentage viewed, shares and comments next to `hook_type` and `trigger`. Change one thing per batch. Three videos are too few to call a winner.
