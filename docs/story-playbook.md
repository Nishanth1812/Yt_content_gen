# Story playbook

How to write and package the next Roblox story. Run `python make.py <slug> check` from `roblox/videos/` before voicing; `voice` runs it too.

Sources: three reference slides the user shared on 2026-12-26 (script structure, title and thumbnail, hooks) and the reference channels' own numbers. All six stories follow these rules since 2026-12-27. The only earlier-format baselines are the two Scoreboard videos and what was posted before them.

## Four rules (owner, 2026-12-30)

1. **One lane.** Crush stories in the weird-rules town. Nothing outside it.
2. **Open on the problem.** Line 1 is the trouble itself, before any setup.
3. **First line = them.** The hook is about the viewer ("Your crush is at one percent."), and the story keeps saying "you".
4. **Keep it moving.** One short sentence per shot, no setup or side beat that can be cut, gaps at 0 to 0.1 s.

## Channel rules (owner, 2026-12-30, standing)

These win over anything older in this file or in [SIDEPLOT_STYLE.md](SIDEPLOT_STYLE.md).

- **Only Roblox school stories.** No more mystery or noir Shorts.
- **First second:** line 1 says the rule ("In this town, …") and `townRule()` shows it from frame 0, with captions from the first frame. The rule carries the problem and the "you".
- **Daily posting** on YouTube.
- **Parts:** every part makes sense to someone who has not seen the last one.
- **Comments:** none from the owner's other accounts. Pin one real question per Short, posted by the channel once it is public.
- **Titles:** an emoji and one capitalized word.
- **Audience:** not made for kids, so comments stay on.

`make.py <slug> check` enforces the first line and the title for any story without `"posted": true`.

## Write for strangers

Assume this test order on Instagram: **first test (a 1–2 s stop) → retention → rewatches → early engagement (saves, shares, fast comments) → wider reach**. A post that fails the first test dies. This is a working model, not a documented rule.

- The viewer does not know Sideplot or the cast (Noah, Zara, Tyler, Max, Mia) and decides in 1 second.
- Never open on a bare "he" or "she" or an unexplained name. Say the role first: "my crush", "the bully", "my best friend".
- Clarity beats cleverness.
- Cut every slow moment and all dead air, keep a question open to the end, hold a steady visual rhythm, and never show a payoff before its line lands.

Every reel and carousel is built to earn all four:

| Signal | How |
|---|---|
| Watch time / swipes | LOOP (below) or the 7-slide carousel |
| Rewatches | A seamless loop plus a clue or twist worth checking again |
| Fast comments | A short question that is easy to have an opinion on |
| Shares / saves | A relatable "send this to your crush / best friend" moment |

**Signature series:** "Weird Town Rules" (Noah and Zara's town) is the recurring world for the daily video ([calendar](instagram-scheduling.md)). Reels are for reach, carousels for saves and swipes, single posts for fast comments. Start with premises that are clear at once and move to bolder ones as reach grows.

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
- Lengths run from 28 to 176 seconds, so length alone does not explain views. Roblox shorts target about 28–32 seconds (75 to 90 words, `"short": true`); the noir lane targets under 25 ([SIDEPLOT_STYLE.md](SIDEPLOT_STYLE.md)). Longer cuts are experiments only.
- Their thumbnails are plain frames: one large character reacting, centred, bright, with one caption word.

## 2. Premise

Pick a rule a viewer would send to one particular person: "that is so you". Name that person in `send_to` (the friend who never texts back, your best friend). If nobody comes to mind, pick another premise.

## LOOP (every reel and story)

- **L: leave a question.** Open an unanswered question in the first 2 seconds, so a stranger wants to know what happens next. The hook plus the town rule must leave one question in the viewer's head.
- **O: offer clues.** Reveal it bit by bit through specific things said and shown. Do not dump the whole premise at once. Give the viewer someone to root for, something that can be lost and a reason it is urgent (`stakes`, first half): "If she moves, I lose her."
- **O: open new loops.** Mid-video, add a second question, an escalation or a head fake, so retention spikes and there is a fresh reason to stay. Head fake (`head_fake`, after the stakes): lead the viewer to expect A, then give B. "We need to talk." becomes "I like you too." Open the next loop as soon as one closes.
- **P: payoff.** Deliver the twist they waited for, then loop back into line 1 in both words and picture, with a detail that makes them replay the start.

`check` verifies where `stakes` and `head_fake` sit; whether they land is a judgement call.

## 3. Hook

Frame 1 of a reel and slide 1 of a carousel pass all six checks, in 2 to 3 seconds:

1. One main idea.
2. Specific words, no vague terms.
3. Natural phrasing.
4. Makes sense on its own, with no prior context.
5. Sets a clear expectation.
6. Relevant to the audience.

No generic advice or listicle templates ("8 rules for…", "bad advice we all believed"). Take their concrete, lived-in detail and put it in a Sideplot story world.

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

## 4. Script (75 to 90 words with `"short": true`; 105 to 125 only for a longer experiment)

1. Hook: the town rule, "In this town, …" (8 words at most).
2. The trouble it causes you, right now.
3. Two quick examples from other people.
4. The narrator is worst placed, tries something, and it gets worse. Each line raises the stakes and reveals one new thing.
5. The payoff closes the loop, then the crush's surprise.
6. The last line is a joke that stops mid-sentence, so the hook finishes it when the video replays ("…not bad for a day that started when" → "I texted my crush…"). No spoken call to action; `engine.js` shows "Follow for more" on screen during this line.

Loop: the last shot returns to the first shot's framing on its final word, and the music does not fade out.

Cast repeats: Noah (narrator), Zara (crush), Tyler (show-off), Principal Cruz, Max (Noah's best friend), Mia (Zara's best friend).

## 5. Title and cover

- Write five titles in `titles`, set `title` to the best one, and name its `trigger`: `surprise`, `ego`, `fear` or `desire`.
- Cover: its own scene, 2 to 4 huge words that add to the title and do not repeat it, a face with a clear emotion.

## 6. Post text

- `question`: one question people can answer from their own life. This is the soft call to action.
- `hashtags`: 3 to 5 topic tags that fit the story, used on YouTube. No `#fyp`, `#viral` or `#foryou` there ([SIDEPLOT_STYLE.md](SIDEPLOT_STYLE.md)).
- Instagram uses the owner's fixed 5 tags instead (`#roblox #robloxstory #robloxstorytime #storytime #crush`, since 2026-12-31; [instagram-scheduling.md](instagram-scheduling.md)).
- Carousels follow the 7-slide arc in [instagram-scheduling.md](instagram-scheduling.md). A single-image post is one slide: a hook a stranger gets in 1 second, and a debate caption.
- Never promise an episode or date that is not made yet.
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
