# Scheduling Instagram Reels

The repo has no Instagram uploader. Reels are scheduled in Meta Business Suite in T3 Code's browser. First used 2026-12-26.

## Calendar

The goal is followers and views. Set on 2026-12-30:

- **YouTube:** one video every day (standing, 2026-12-30).
- **Instagram:** one reel every other day from 2027-01-01 (moved a day later on 2026-12-31). It takes the videos in order, so it runs behind YouTube.

### Timing test on Instagram, 2027-01-03 to 2027-01-25 (IST)

Three times rotate post by post, so each gets 4 reels.

| Time | Days in January |
| --- | --- |
| 06:00 | 5, 11, 17, 23 |
| 13:00 | 3, 9, 15, 21 |
| 19:30 | 7, 13, 19, 25 |

On 2027-01-27 compare each reel's views at 48 hours and the followers it brought. A time wins only if its median views are at least 1.5 times the others; otherwise use 19:30. Outside the test, use 19:30.

The account owner replies to comments and adds each reel to their story. No image posts or carousels are scheduled.

Business Suite schedules at most 29 days ahead (seen 2026-12-29). YouTube times are changed in Studio (Visibility > Schedule, shown in IST); the upload token cannot edit a video.

On a scheduled image post, **Actions > Edit post** changes caption and time together (used 2026-12-29). To move one without deleting it: on a scheduled post use the row menu, **Manage post > Reschedule post**. On a scheduled story open the row, then **Actions > Reschedule story**.

From `roblox/videos/`:

- `python make.py cards` renders every image in `cards.json` (scenes in `cards.js`) to `out/cards/<group>/`.
- `python make.py <slug> carousel <line ids>` retells a reel. Slides land in `out/<slug>/carousel/`: one per line id, then the question slide. Pick 6 line ids for the 7 slides below.

### Carousel rule

**Open a loop → create tension → deliver the payoff.** A story carousel has 7 slides:

| Slide | Job |
| --- | --- |
| 1 | A concrete, lived-in hook that opens one specific loop and passes the [six-point hook check](story-playbook.md#3-hook). No generic labels |
| 2 | Problem or stakes: the weird rule or threat |
| 3 | Story: clue 1 |
| 4 | Escalation or twist that opens a second loop |
| 5 | Climax: pause before the reveal |
| 6 | Payoff: the answer they swiped for. Never post a carousel without it |
| 7 | Clean CTA, apart from the payoff: one fast-comment debate question and `Follow for more`. No growth bait, no promise of a future episode |

- Slides 1 to 6 carry `Swipe →` or a slide counter. Check the rendered slides and add it if it is missing.
- Keep the post caption in `caption.txt` beside the slides, in the format under **Caption**. Write it by hand if the render did not.
- A single-image post stays 1 slide: a hook a stranger gets in 1 second, and a debate caption.

Upload carousels and images at `latest/composer/` (**Create post**), not the reel composer. Meta can crop the slides to a square, so keep words inside the centre 1080x1080. Uploads lag: before pressing `Schedule`, check that the `1080 x 1350` count matches the number of slides.

Stories: open `latest/story_composer/`, attach the image with the file hook below and the `Add photo/video` button, press the top `Schedule` toggle, set date and time as for a reel, then press the last `Schedule` button. It lands on `content_calendar`. Check them at `latest/posts/scheduled_stories`.

## Before you start

- A T3 Code desktop window must be open. Without one the tab runs in a separate headless browser with no sign-in (seen 2026-12-27).
- Open the browser with the `nishanth` profile. It keeps the Meta sign-in. If Meta shows a login page, the user signs in themselves. Never ask for, type or save the password.
- Each video folder has `master.mp4`, `cover.jpg` and `metadata.txt`.
- Each video goes out on YouTube and Instagram at the same date and time (see **Calendar**).
- Check **Content > Scheduled** first so nothing is scheduled twice.

## Caption

Short: the hook, one question, `Follow for more 🍿`, a blank line, the keywords, then these 5 hashtags (Instagram takes no more):

```
roblox story, roblox storytime, roblox animation, school crush story, funny story

#roblox #robloxstory #robloxstorytime #storytime #crush
```

The same goes for carousels and image posts. `metadata.txt` already has them (`INSTAGRAM_KEYWORDS` and `INSTAGRAM_TAGS` in `roblox/videos/make.py`). No disclaimer block, no channel name hashtag. YouTube gets a fixed list of niche tags (`YOUTUBE_TAGS`) and the story's topic hashtags.

Meta rejects caption edits on a **scheduled** reel (`success: false`, seen 2026-12-27 and 2026-12-31). Edit the caption on instagram.com after it publishes.

## Steps, once per video

1. Resize the browser to 1440x900 and open `https://business.facebook.com/latest/reels_composer/?asset_id=<asset_id>&business_id=<business_id>`.
2. File pickers do not open for automation. Run this with `preview_evaluate`, then upload to `#t3file0`:

```js
(() => {
  window.__t3 = [];
  HTMLInputElement.prototype.__orig ||= HTMLInputElement.prototype.click;
  HTMLInputElement.prototype.click = function () {
    if (this.type !== 'file') return this.__orig.call(this);
    this.id = 't3file' + window.__t3.length;
    window.__t3.push(this.id);
    // Only attach a detached input. Moving one that React owns crashes the form.
    if (!this.isConnected) { this.style.display = 'none'; document.body.appendChild(this); }
  };
  window.__btn = t => [...document.querySelectorAll('[role=button],a')]
    .filter(e => e.textContent.replace(/\u200b/g, '').trim() === t);
  window.__btn('Add video')[0].click();
  return window.__t3;
})()
```

3. Wait for the text `safe to publish`.
4. Paste the caption. Typing into the box crashes the details panel.

```js
(() => {
  const box = document.querySelector('[role=textbox][contenteditable=true]');
  box.focus();
  const data = new DataTransfer();
  data.setData('text/plain', CAPTION);
  box.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
})()
```

5. Cover: click the `Upload image` toggle (`__btn('Upload image')[0]`), then the `Upload image` link (`__btn('Upload image').pop()`), then upload `cover.jpg` to `#t3file1`.
6. Click `Next` twice (`__btn('Next').pop()`), then `Schedule` (`__btn('Schedule')[0]`). Never press `Share` while `Share now` is selected.
7. Date: click `input[placeholder="mm/dd/yyyy"]`, then click the day, for example `[aria-label="Tuesday, 29 December 2026"]`. For a day in another month, select all in the field, type `1/2/2027` and press Tab.
8. Time: type into `input[aria-label="hours"]` and `input[aria-label="minutes"]`, then type `p` into `input[aria-label="meridiem"]` (it can default to AM). Set it after the date, because changing the date can reset it. Read back date and time before going on.
9. Press the bottom `Schedule` button (`__btn('Schedule').pop()`) and wait for the URL to contain `scheduled_posts`.

`preview_evaluate` stops after 15 seconds, so keep waits short and split long sequences.

## Check

- **Content > Scheduled** lists each reel with cover, caption and date. A new one can show as `<account>'s Video` with no cover for a minute or two while it processes.
- **Planner** shows the times. The list hides the time for dates in another year.
- These reels do not appear in the Instagram app's own scheduled list.
- A scheduled reel's cover cannot be changed: **Edit reel** offers only caption and time. Delete it (**Manage post > Delete reel**) and schedule it again.
- Instagram's profile grid shows only the centre 1080x1440 of the cover, so keep words and faces inside it.
- Saving a new caption on a scheduled reel failed on 2026-12-27 (the save request returns `success: false` and the old text stays). To change one, schedule a new copy, confirm it is listed, then delete the old one.
- Typing a date in another month did not take on 2026-12-27. Open the calendar, press **Next month** and click the day.
- A published reel cannot be rescheduled. Reposting means deleting it, which loses its views, likes and comments, so ask the user first.
