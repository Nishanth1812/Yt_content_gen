# Scheduling Instagram Reels

The repo has no Instagram uploader. Reels are scheduled in Meta Business Suite in T3 Code's browser. First used 2026-12-26.

## Before you start

- A T3 Code desktop window must be open. Without one the tab runs in a separate headless browser with no sign-in (seen 2026-12-27).
- Open the browser with the `nishanth` profile. It keeps the Meta sign-in. If Meta shows a login page, the user signs in themselves. Never ask for, type or save the password.
- Each video folder has `master.mp4`, `cover.jpg` and `metadata.txt`.
- Each Instagram Reel goes out the day after the YouTube upload, at 18:30 IST.
- Check **Content > Scheduled** first so nothing is scheduled twice.

## Caption

Short: the hook, one question, `Follow for more 🍿`, and up to 5 relevant hashtags. No disclaimer block, no channel name hashtag, no `#fyp` or `#viral`.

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
