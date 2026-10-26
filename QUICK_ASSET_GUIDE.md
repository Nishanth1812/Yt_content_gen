# Quick Asset Download Guide

## You're Already Set Up! ✅

**Current Status:**

- ✅ **31 video files** in `assets/visuals/` - MORE than enough!
- ⚠️ **0 music files** in `assets/music/` - Optional, pipeline works without it
- ⚠️ **0 audio SFX** in `assets/audio/` - Optional, pipeline works without it

## Can I Run the Pipeline Now?

**YES!** You can run it right now:

```bash
python run_pipeline.py --mode long
```

The pipeline will work perfectly with just your 31 video files. You'll see warnings about missing music/SFX, but the video will still generate successfully!

## Want to Add Background Music? (Optional - 5 Minutes)

### Option 1: Manual Download (Easiest)

1. **Visit YouTube Audio Library**:
   - Go to: https://studio.youtube.com/channel/UC/music
   - Click "Audio Library" in the left sidebar
   - Filter by Mood: "Dark" or "Suspenseful"

2. **Download 3-5 tracks**:
   - Click download icon next to any track
   - Save to: `H:\Personal\Yt videos\Yt_content_gen\assets\music\`

3. **Done!** Run the pipeline again and music will auto-mix

### Option 2: Quick Free Sources

**Pixabay Music** (No account needed):

- https://pixabay.com/music/search/mood/dark/
- Download any "Dark" or "Suspense" tracks
- Place in `assets/music/`

**Incompetech** (Free, attribution):

- https://incompetech.com/music/royalty-free/music.html
- Search for "Suspense" or "Dark"
- Download and place in `assets/music/`

### Recommended Free Tracks:

Search for these on YouTube Audio Library or Pixabay:

- "Dark Fog"
- "Creepy Background"
- "Tension Rising"
- "Ambient Drone"
- "Suspenseful Piano"

## Audio SFX (Optional - Advanced Users Only)

Only add if you want extra polish. Not needed for long-form videos.

**Where to get**:

- Freesound.org (free, account required)
- Zapsplat.com (free tier available)

**What to download**:

- Door slam / impact sounds → save as `impact.wav`
- Tension riser → save as `tension_riser.wav`
- Ambient drone → save as `ambient_drone.wav`

Place in: `H:\Personal\Yt videos\Yt_content_gen\assets\audio\`

## Summary

**Right Now:**

```bash
# This works perfectly:
python run_pipeline.py --mode long

# Output: 6-7 minute video with:
# ✅ AI-generated story
# ✅ Professional voiceover
# ✅ 3+ different video clips
# ✅ Like/subscribe overlays
# ✅ Cinema-quality encoding
# ⚠️ No background music (shows warning, still works)
```

**After Adding Music:**

```bash
# Same command, but now with:
# ✅ Everything above
# ✅ Background music auto-mixed at 15% volume
# ✅ Music ducked during speech
# ✅ Professional fade in/out
```

**My Recommendation:**

1. **Test now** without music to see the pipeline work
2. **Add 3-5 music tracks** if you like the result
3. **Skip audio SFX** unless you're a perfectionist

The pipeline is designed to work gracefully without optional assets!

---

**Quick Links:**

- [YouTube Audio Library](https://studio.youtube.com/channel/UC/music) - Best for YouTube
- [Pixabay Music](https://pixabay.com/music/) - No account needed
- [Incompetech](https://incompetech.com/music/) - Huge library

**Need Help?**

- Check `assets/music/README.md` for detailed music guide
- Check `ASSET_STATUS.md` for current asset status
