# Long-Form Video Mode - Quick Start Guide

## Overview

The PlotFlicks pipeline now supports **TWO MODES**:

1. **SHORT-FORM** (default): 15-60 second YouTube Shorts
2. **LONG-FORM** (new): 3-10 minute monetization-ready videos

## Running Long-Form Mode

### Method 1: Using the Wrapper Script (Easiest)

```bash
python run_longform_pipeline.py
```

### Method 2: Using Command-Line Arguments

```bash
python run_pipeline.py --mode long
```

### Method 3: Custom Duration

```bash
python run_pipeline.py --mode long --duration 420  # 7 minutes
```

## What's Different in Long-Form Mode?

### Content Generation

- **Multi-chapter stories** (Setup → Rising Tension → Climax → Resolution)
- **400-1200 words** (vs 80 words for shorts)
- **Natural pacing** with moments of tension and relief
- **Strategic cliffhangers** at 30%, 60%, 90% marks

### Audio Enhancement

- **Background music** automatically mixed with voiceover
- **Volume ducking** during speech
- **Mood-based track selection**
- **Professional audio mixing**

### Visual Quality

- **Cinema preset** encoding (60fps, CRF 10, 25Mbps)
- **5-10 different video clips** per video
- **Smooth transitions** between segments
- **Chapter-based editing**

### Engagement Features (Monetization-Focused)

- **Like button prompts** at 2min, 5min, 8min
- **Subscribe prompts** at 3min, 7min
- **Comment prompts** near the end
- **Animated overlays** with fade effects
- **Non-intrusive positioning** (bottom-right corner)

## Output

Long-form videos will be saved to:

```
H:\Personal\Yt videos\PlotFlicks\content\<video_title>_<timestamp>\
├── <video_title>.mp4          # Main video file (50-200MB)
├── <video_title>_thumbnail.jpg # Thumbnail
└── metadata.txt                # Title, description, tags, script
```

## Processing Time

- **Short-form**: 1-3 minutes
- **Long-form**: 5-15 minutes (due to higher quality encoding)

## Configuration

Edit `core/config.py` to customize:

### LongFormConfig

- `target_duration`: Default video length (300s = 5min)
- `video_preset`: "cinema" for max quality
- `use_background_music`: Enable/disable music
- `include_engagement_overlays`: Enable/disable CTAs
- `num_clip_segments`: Number of different clips (5-10)

### EngagementConfig

- `like_timings`: When to show like prompts
- `subscribe_timings`: When to show subscribe prompts
- `position`: Where to place overlays
- `opacity`: Overlay transparency

## Tips for Best Results

1. **Music Library**: Add background music files to `assets/music/` for better variety
2. **Video Assets**: Ensure you have enough high-quality video clips in your assets folder
3. **Duration**: Start with 3-5 minutes for best engagement
4. **Testing**: Generate a few videos and adjust engagement timing based on analytics

## Troubleshooting

**"No background music available"**

- Add .mp3/.wav files to `assets/music/` directory
- Pipeline will work without music, just won't have background audio

**"Failed to process clip"**

- Ensure video assets are high quality and not corrupted
- Check that assets folder has enough variety

**Processing takes too long**

- Lower `video_preset` from "cinema" to "ultra" or "quality"
- Reduce `num_clip_segments` from 7 to 5

## Example Usage

```bash
# Generate a 5-minute long-form video (default)
python run_longform_pipeline.py

# Generate a 3-minute video
python run_pipeline.py --mode long --duration 180

# Generate a 10-minute video
python run_pipeline.py --mode long --duration 600

# Still want shorts? Just use the normal command
python run_pipeline.py  # or python run_pipeline.py --mode short
```

## What Gets Added to Long-Form Videos?

1. **Opening Hook** (0-3s): Immediate attention grabber
2. **Background Music** (throughout): Mood-appropriate ambient audio
3. **Like Prompt** (2min): "👍 Enjoying this? Hit that like button!"
4. **Subscribe Prompt** (3min): "🔔 Subscribe for more horror stories!"
5. **Like Prompt** (5min): Another engagement reminder
6. **Subscribe Prompt** (7min): Final subscribe push
7. **Like Prompt** (8min): Last engagement before end
8. **Comment Prompt** (9min): "💬 What did you think? Comment below!"

All prompts are **animated**, **non-intrusive**, and **strategically timed** to maximize engagement without annoying viewers.

## Ready to Monetize!

Long-form videos are optimized for:

- ✅ Watch time (3-10 minutes)
- ✅ Engagement (like/subscribe prompts)
- ✅ Retention (cliffhangers, pacing)
- ✅ Quality (cinema-grade encoding)
- ✅ Algorithm (hooks, CTAs, comments)

Start generating and get monetized faster! 🚀
