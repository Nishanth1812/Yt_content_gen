# Sideplot Remotion preview renderer

This package is an opt-in, fixed-component preview renderer. The legacy FFmpeg
pipeline remains the default. The Remotion composition accepts JSON props only;
it does not load generated TSX or install per-production dependencies.

Use the pinned dependencies in `package-lock.json`:

```powershell
npm ci
npm run build
npm run lint
```

`SideplotVertical` renders 1080×1920 at 30 fps for up to 45 seconds. Scene
images and narration audio must be copied into `public/` and referenced by a
relative path. Remote URLs, path traversal, invalid timing and excessive
duration are rejected. Measured caption timing is supplied as frame intervals.

Example preview command:

```powershell
npm run render:preview -- preview.mp4 --props=preview-props.json --scale=0.5 --is-production=false
```

The renderer is not yet wired into Sideplot's production runner. Remotion
license eligibility and OS level network isolation remain unverified; do not
use this package for production exports until both are resolved. FFmpeg remains
the production renderer and rollback path.
